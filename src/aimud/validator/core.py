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
from aimud.contracts.config import MetricsConfig, ScaleConfig
from aimud.contracts.constants import DOOM_TURN_LIMIT
from aimud.contracts.enums import Archetype, Severity
from aimud.contracts.freeze import ScenarioLoadError, load_frozen
from aimud.contracts.issues import (
    E_DEAD_ACTION,
    E_DEAD_ENDING,
    E_DEAD_EVENT,
    E_DEAD_SCENE,
    E_DOOM_UNCONTROLLED,
    E_FAULT_REACHABLE,
    E_GREY_FOREVER,
    E_HASH_MISMATCH,
    E_NO_SAFE_ENDING,
    E_SCHEMA,
    E_STATE_BUDGET,
    E_TRUE_END_UNREACHABLE,
    V2_CODES,
    W_DEAD_DISPLAY,
    Issue,
    Report,
    TraceStep,
    issue_code_for,
)
from aimud.contracts.oracle import ChoiceTrace
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import LogicalKey, ScenarioIndex, build_index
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


def _trace(g: Graph, key: LogicalKey, action: str, answers: ChoiceTrace) -> list[TraceStep]:
    steps = [TraceStep(action=a, answers=tr) for a, tr in g.path_to(key)]
    steps.append(TraceStep(action=action, answers=answers))
    return steps


def _budget_issue(b: BudgetExceeded) -> Issue:
    return _issue(
        E_STATE_BUDGET,
        f"可达状态数（含合成状态）达到 {b.count}，超过预算 {b.budget}，搜索中止",
        [],
    )


def _fault_issues(g: Graph) -> list[Issue]:
    out: list[Issue] = []
    for f in g.faults:
        refs = [f.action, *[r for r in f.refs if r != f.action]]
        out.append(
            _issue(
                E_FAULT_REACHABLE,
                f"可达状态下执行 {f.action} 会产生故障 {f.code}：{f.message}",
                refs,
                trace=_trace(g, f.state, f.action, f.trace),
            )
        )
    return out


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


def validate(
    sc: Scenario,
    scale: ScaleConfig,
    metrics: MetricsConfig,
    plugin: ArchetypePlugin,
    timings: dict[str, float] | None = None,
) -> tuple[Report, Analysis | None]:
    """V3 → V4 → 指标。有 V3 error 或触发 ``E_STATE_BUDGET`` 时 Analysis 为 None。

    ``timings`` 若给出则写入各阶段耗时（秒），仅供基准脚本使用，不进入报告。
    """
    plugin_scale = getattr(plugin, "scale", None)
    if plugin_scale != scale:
        raise ValueError(
            "插件的 scale 属性与传入 validate 的 scale 不一致"
            "（插件缺少 scale 属性或阈值来源不同），拒绝校验以免阈值错位"
        )
    tm = timings if timings is not None else {}
    sid = sc.meta.id
    t0 = time.perf_counter()
    issues: list[Issue] = list(static_checks(sc, scale))
    issues.extend(plugin.static_checks(sc))
    tm["v3"] = time.perf_counter() - t0
    if any(i.severity == Severity.error for i in issues):
        return Report(scenario_id=sid, issues=issues, stats=[]), None

    idx: ScenarioIndex = build_index(sc)
    t0 = time.perf_counter()
    g = search(sc, idx, scale.state_budget)
    tm["search"] = time.perf_counter() - t0
    if isinstance(g, BudgetExceeded):
        issues.append(_budget_issue(g))
        return Report(scenario_id=sid, issues=issues, stats=[]), None

    issues.extend(_fault_issues(g))
    issues.extend(_dead_code_issues(g))
    t0 = time.perf_counter()
    props = compute_properties(g, scale.state_budget)
    tm["properties"] = time.perf_counter() - t0
    for k, v in props.timings.items() if not isinstance(props, BudgetExceeded) else []:
        tm[f"properties.{k}"] = v
    if isinstance(props, BudgetExceeded):
        issues.append(_budget_issue(props))
        return Report(scenario_id=sid, issues=issues, stats=[]), None

    if g.s0 not in props.dist_true:
        issues.append(_issue(E_TRUE_END_UNREACHABLE, "从初始状态无法到达任何 true_end 结局", []))
    if g.s0 not in props.safe_win:
        issues.append(
            _issue(E_NO_SAFE_ENDING, "保底可达不成立：无法保证（对抗 oracle 下）到达非失败结局", [])
        )
    for u in props.uncontrolled:
        issues.append(
            _issue(
                E_DOOM_UNCONTROLLED,
                f"行为 {u.edge.action} 使局面注定失败，但既无征兆，"
                f"也没有在 {DOOM_TURN_LIMIT} 个回合内结束",
                [u.edge.action],
                trace=_trace(g, u.state, u.edge.action, u.edge.trace),
            )
        )

    analysis = Analysis(
        state_count=len(g.states),
        s0=g.s0,
        states=g.states,
        edges=g.edges,
        menus=g.menus,
        dist_true=props.dist_true,
        dist_safe=props.dist_safe,
        reach_scenes=props.reach_scenes,
        reach_events=props.reach_events,
        text_usage=g.text_usage,
        path_usage=g.path_usage,
    )
    t0 = time.perf_counter()
    issues.extend(plugin.graph_checks(sc, idx, analysis))
    tm["plugin_graph"] = time.perf_counter() - t0

    values = compute_metrics(g, props)
    issues.extend(metric_issues(values, props, metrics))
    stats: list[tuple[str, float]] = [
        ("state_count", float(len(g.states))),
        ("transition_count", float(g.transition_count)),
        ("fault_branch_count", float(g.fault_branch_count)),
        ("synthetic_state_count", float(props.doom.synthetic_count)),
    ]
    stats.extend((n, v) for n, v in values if v is not None)
    return Report(scenario_id=sid, issues=issues, stats=stats), analysis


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
    path: str | Path, scale: ScaleConfig, metrics: MetricsConfig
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
            sc = load_frozen(text).scenario
        else:
            sc = Scenario.model_validate_json(text)
    except pydantic.ValidationError as ex:
        return _fail(sid, issues_from_validation_error(ex))
    except ScenarioLoadError as ex:
        return _fail(
            sid,
            [
                Issue(
                    code=E_HASH_MISMATCH,
                    severity=Severity.error,
                    message=ex.message,
                    refs=[],
                    layer="LOAD",
                )
            ],
        )
    return validate(sc, scale, metrics, _make_plugin(sc, scale))
