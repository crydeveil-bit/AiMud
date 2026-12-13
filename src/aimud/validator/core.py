"""校验器入口（C0 第 11.3 节）：``validate``、``load_and_validate`` 等。

流程：V3（核心 + 插件）→ 有 error 则 (report, None) → V4 搜索 → 死代码 → 性质 → 插件图检查 → 指标。
``Report.stats`` 不含任何耗时，保证同一剧本两次校验的报告逐字节相同。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pydantic

from aimud.contracts.analysis import Analysis
from aimud.contracts.archetypes import ArchetypePlugin
from aimud.contracts.config import (
    MEDIUM_SCALE,
    SMALL_SCALE,
    MetricsConfig,
    ScaleConfig,
    release_metrics_config,
)
from aimud.contracts.enums import Archetype, ScaleTier, Severity
from aimud.contracts.freeze import ScenarioLoadError, load_frozen
from aimud.contracts.issues import (
    E_DEAD_ACTION,
    E_DEAD_ENDING,
    E_DEAD_EVENT,
    E_DEAD_SCENE,
    E_GREY_FOREVER,
    E_NO_SAFE_ENDING,
    E_SCHEMA,
    E_TRUE_END_UNREACHABLE,
    V2_CODES,
    W_ACT_STATES,
    W_DEAD_DISPLAY,
    Issue,
    Report,
    TraceStep,
    issue_code_for,
)
from aimud.contracts.meta import Catalog
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.validator.metrics import compute_metrics, metric_issues
from aimud.validator.properties import compute_properties
from aimud.validator.search import BudgetExceeded, Graph, search
from aimud.validator.static import static_checks


def _issue(
    code: str,
    message: str,
    refs: list[str],
    *,
    error: bool = True,
    trace: list[TraceStep] | None = None,
) -> Issue:
    return Issue(
        code=code,
        severity=Severity.error if error else Severity.warning,
        message=message,
        refs=refs,
        trace=trace,
        layer="V4",
    )


def _dead_code_issues(g: Graph) -> list[Issue]:
    sc = g.sc
    out: list[Issue] = []
    for scene in sc.scenes:
        if scene.id not in g.scenes_seen:
            out.append(_issue(E_DEAD_SCENE, f"场景 {scene.id} 不可达", [scene.id]))
    for scene in sc.scenes:
        for a in scene.actions:
            info = g.tables.actions[a.id]
            if info.display:
                if a.id not in g.menu_seen:
                    out.append(
                        _issue(
                            W_DEAD_DISPLAY,
                            f"纯展示行为 {a.id} 在所有可达状态中都不出现在菜单里",
                            [a.id],
                            error=False,
                        )
                    )
            elif a.id not in g.menu_seen:
                out.append(
                    _issue(E_DEAD_ACTION, f"行为 {a.id} 在所有可达状态中都不出现在菜单里", [a.id])
                )
            elif a.id not in g.enabled_seen:
                out.append(_issue(E_GREY_FOREVER, f"行为 {a.id} 出现在菜单里，但从不可选", [a.id]))
    for ev in sc.events:
        if ev.id not in g.events_seen:
            out.append(_issue(E_DEAD_EVENT, f"事件 {ev.id} 在任何可达转移中都不执行", [ev.id]))
    for ed in sc.endings:
        if ed.id not in g.endings_seen:
            out.append(_issue(E_DEAD_ENDING, f"结局 {ed.id} 不可达", [ed.id]))
    return out


def _stats(g: Graph) -> list[tuple[str, float]]:
    counts = g.counts
    stats: list[tuple[str, float]] = [
        ("state_count", sum(c.states for c in counts)),
        ("transition_count", sum(c.edges - c.faults for c in counts)),
        ("fault_branch_count", sum(c.faults for c in counts)),
        ("synthetic_state_count", sum(c.synthetic for c in counts)),
        ("edge_count", sum(c.edges for c in counts)),
        ("synthetic_edge_count", sum(c.synthetic_edges for c in counts)),
        ("synthetic_fault_count", sum(c.synthetic_faults for c in counts)),
    ]
    for act, c in zip(g.acts, counts, strict=True):
        for name in (
            "states",
            "edges",
            "faults",
            "synthetic",
            "synthetic_edges",
            "synthetic_faults",
        ):
            stats.append((f"{act.id}.{name}", getattr(c, name)))
    return stats


def validate(
    sc: Scenario,
    scale: ScaleConfig,
    metrics: MetricsConfig,
    plugin: ArchetypePlugin,
    catalog: Catalog | None = None,
    *,
    timings: dict[str, float] | None = None,
    _projection: bool = True,
) -> tuple[Report, Analysis | None]:
    """纯校验。技术夹具显式标记 technical 或 acts_test，不能用作发行验收。"""
    if getattr(plugin, "scale", None) != scale:
        raise ValueError("插件的 scale 属性与传入 validate 的 scale 不一致")
    if not metrics.technical and metrics.tier != ScaleTier.acts_test:
        official = {ScaleTier.small: SMALL_SCALE, ScaleTier.medium: MEDIUM_SCALE}.get(sc.meta.scale)
        if scale != official or metrics != release_metrics_config(
            sc.meta.scale, sc.meta.difficulty, metrics.rules_version or ""
        ):
            raise ValueError("正式档规模与指标配置不可覆盖")
    tm = timings if timings is not None else {}
    sid = sc.meta.id
    t0 = time.perf_counter()
    issues = static_checks(sc, scale, catalog)
    issues.extend(plugin.static_checks(sc))
    tm["v3"] = time.perf_counter() - t0
    if any(i.severity == Severity.error for i in issues):
        return Report(scenario_id=sid, issues=issues, stats=[]), None
    idx = build_index(sc)
    g = Graph(sc, idx, scale, _projection)
    try:
        t0 = time.perf_counter()
        search(g, catalog)
        tm["search"] = time.perf_counter() - t0
        t0 = time.perf_counter()
        compute_properties(g)
        tm["properties"] = time.perf_counter() - t0
    except BudgetExceeded as exc:
        return Report(scenario_id=sid, issues=[*issues, exc.issue], stats=_stats(g)), None
    for act, c in zip(g.acts, g.counts, strict=True):
        for phase in ("forward", "reverse", "synth_time"):
            tm[f"{act.id}.{phase}"] = getattr(c, phase)
        if scale.act_state_target is not None and c.states > scale.act_state_target:
            issues.append(
                _issue(
                    W_ACT_STATES,
                    f"本幕真实状态数 {c.states} 超过目标 {scale.act_state_target}",
                    [act.id],
                    error=False,
                )
            )
    issues.extend(g.issues)
    issues.extend(_dead_code_issues(g))
    for ctx, k in g.entries:
        refs = [ctx.model_dump_json()]
        if g.view.dist_true(k) is None:
            issues.append(_issue(E_TRUE_END_UNREACHABLE, "开局无法到达真结局", refs))
        if g.view.safe_turns(k) is None:
            issues.append(_issue(E_NO_SAFE_ENDING, "对抗 oracle 下无法保证到达安全终点", refs))
    t0 = time.perf_counter()
    analysis = g.view
    issues.extend(plugin.graph_checks(sc, idx, analysis))
    tm["plugin_graph"] = time.perf_counter() - t0
    g.metrics = compute_metrics(g)
    issues.extend(metric_issues(g.metrics, metrics))
    stats = _stats(g)
    stats.extend((name, float(v)) for name, v in g.metrics.items() if v is not None)
    missing = [
        (
            name,
            "基线开局无真结局路径"
            if name in ("clock_pressure", "luck_dependency")
            else "无保底策略"
            if name == "safe_min_turns"
            else "分母为零",
        )
        for name, v in g.metrics.items()
        if v is None
    ]
    return Report(scenario_id=sid, issues=issues, stats=stats, stats_missing=missing), analysis


# ---------------------------------------------------------------- 加载与错误转换


def issues_from_validation_error(e: pydantic.ValidationError) -> list[Issue]:
    """Pydantic 错误 → Issue：code 取 ``issue_code_for(type)``，层按 V2_CODES 区分。"""
    out: list[Issue] = []
    for err in e.errors():
        code = issue_code_for(err["type"])
        out.append(
            Issue(
                code=code,
                severity=Severity.error,
                message=str(err["msg"]),
                refs=[".".join(str(p) for p in err["loc"])],
                layer="V2" if code in V2_CODES else "V1",
            )
        )
    return out


def _fail(sid: str, issues: list[Issue]) -> tuple[Report, Analysis | None]:
    return Report(scenario_id=sid, issues=issues, stats=[]), None


def _scenario_id(data: object, path: Path) -> str:
    if isinstance(data, dict):
        inner = data.get("scenario") if "scenario" in data and "sha256" in data else data
        if isinstance(inner, dict):
            meta = inner.get("meta")
            if isinstance(meta, dict) and isinstance(meta.get("id"), str):
                return str(meta["id"])
    return path.name


def _make_plugin(sc: Scenario, scale: ScaleConfig) -> ArchetypePlugin:
    if sc.meta.archetype == Archetype.investigation:
        from aimud.validator.plugins.investigation import InvestigationPlugin

        return InvestigationPlugin(scale)
    raise ValueError(f"未知原型：{sc.meta.archetype}")  # pragma: no cover


def load_and_validate(
    path: str | Path,
    scale: ScaleConfig,
    metrics: MetricsConfig | None,
    catalog: Catalog | None = None,
) -> tuple[Report, Analysis | None]:
    """读 JSON → Pydantic（错误转 Issue）→ ``validate``。

    顶层同时含 ``scenario`` 与 ``sha256`` 的按 ``FrozenScenario`` 加载并核对哈希。
    """
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as ex:
        return _fail(
            p.name,
            [
                Issue(
                    code=E_SCHEMA,
                    severity=Severity.error,
                    message=f"JSON 语法错误：{ex}",
                    refs=[],
                    layer="V1",
                )
            ],
        )
    sid = _scenario_id(data, p)
    try:
        if isinstance(data, dict) and "scenario" in data and "sha256" in data:
            sc = load_frozen(text, catalog=catalog).scenario
        else:
            sc = Scenario.model_validate_json(text)
    except pydantic.ValidationError as ex:
        return _fail(sid, issues_from_validation_error(ex))
    except ScenarioLoadError as ex:
        return _fail(
            sid,
            [
                Issue(
                    code=ex.code,
                    severity=Severity.error,
                    message=ex.message,
                    refs=[],
                    layer="LOAD",
                )
            ],
        )
    if metrics is None:
        metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, "2.0")
    return validate(sc, scale, metrics, _make_plugin(sc, scale), catalog)
