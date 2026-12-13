"""发行唯一汇总入口。阈值由各生产者在转为显示小数前判定。"""

from collections.abc import Sequence
from math import isfinite

from aimud.contracts import issues as codes
from aimud.contracts.archetypes.investigation import key_knowledge
from aimud.contracts.config import (
    MEDIUM_SCALE,
    SMALL_SCALE,
    MetricsConfig,
    ScaleConfig,
    release_metrics_config,
)
from aimud.contracts.enums import ScaleTier, Severity
from aimud.contracts.issues import Issue, Report
from aimud.contracts.meta import DEFAULT_META_CONFIG, Catalog, MetaConfig
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.sim.matrix import run_matrix, verify_matrix
from aimud.sim.metrics import SIM_METRICS, evaluate_metrics
from aimud.validator import InvestigationPlugin, check_menu_plan, validate
from aimud.validator.metrics import M2_METRICS
from aimud.validator.text_checks import text_checks


def _error(code: str, message: str, *refs: str) -> Issue:
    return Issue(
        code=code,
        message=message,
        refs=list(refs),
        severity=Severity.error,
        layer="LOAD" if code in (codes.E_SCHEMA, codes.E_METRIC_UNKNOWN) else "RELEASE",
    )


_COUNTS = frozenset(
    {
        "state_count",
        "transition_count",
        "fault_branch_count",
        "synthetic_state_count",
        "edge_count",
        "synthetic_edge_count",
        "synthetic_fault_count",
    }
)


def _known(name: str, producer: str) -> bool:
    if producer == "M3":
        return name in SIM_METRICS or name.startswith("sim.")
    return (
        name in M2_METRICS
        or name in _COUNTS
        or (
            name.startswith("AT_")
            and name.partition(".")[2]
            in {"states", "edges", "faults", "synthetic", "synthetic_edges", "synthetic_faults"}
        )
    )


def combine_reports(
    m2: Report,
    m3: Report,
    metrics: MetricsConfig,
    *,
    menu: Sequence[Issue] | None,
    text: Sequence[Issue] | None,
    full_text: bool = True,
) -> Report:
    """保留所有生产者错误。None 表示没跑过，空列表才表示通过。"""
    issues = [*m2.issues, *m3.issues]
    registry = {t.name: t for t in metrics.thresholds}
    stats: list[tuple[str, float]] = []
    missing: dict[str, str] = {}
    names: set[str] = set()
    if m2.scenario_id != m3.scenario_id:
        issues.append(_error(codes.E_SCHEMA, "报告来自不同剧本"))
    debug = metrics.technical or metrics.tier == ScaleTier.acts_test
    if not debug and (
        metrics.difficulty is None
        or not metrics.rules_version
        or metrics
        != release_metrics_config(metrics.tier, metrics.difficulty, metrics.rules_version)
    ):
        issues.append(_error(codes.E_SCHEMA, "发行注册表已被覆盖"))
    for producer, r in (("M2", m2), ("M3", m3)):
        for name, value in r.stats:
            threshold = registry.get(name)
            if not _known(name, producer):
                issues.append(_error(codes.E_METRIC_UNKNOWN, "未注册的指标或错误的来源", name))
                continue
            if name in names or name in missing or not isfinite(value):
                issues.append(_error(codes.E_SCHEMA, "统计值冲突或非有限", name))
                continue
            if threshold and not debug and threshold.producer != producer:
                issues.append(_error(codes.E_SCHEMA, "指标生产者不符", name))
                continue
            if threshold and not full_text and threshold.stage == "G6":
                issues.append(_error(codes.E_SCHEMA, "提前提交全文指标", name))
                continue
            names.add(name)
            stats.append((name, value))
        for name, reason in r.stats_missing:
            if not _known(name, producer):
                issues.append(_error(codes.E_METRIC_UNKNOWN, "未注册的缺值指标", name))
            elif name in names or name in missing or not reason.strip():
                issues.append(_error(codes.E_SCHEMA, "缺值说明冲突或为空", name))
            else:
                missing[name] = reason
    for name, t in registry.items():
        if name in names:
            continue
        if not full_text and t.stage == "G6":
            missing[name] = "未到阶段"
        elif t.kind == "hard":
            issues.append(_error(codes.E_METRIC_MISSING, "硬指标缺失", name))
        else:
            missing.setdefault(name, "无可用样本")
    if full_text:
        if menu is None:
            issues.append(_error(codes.E_NO_MENU_PLAN, "缺少最终菜单保底判决"))
        else:
            issues.extend(menu)
        if text is None:
            issues.append(_error(codes.E_METRIC_MISSING, "缺少全文检查结果", "TEXT"))
        else:
            issues.extend(text)
    # 调试输出和结构校验即使无错误也不构成发行通过。
    ok = not any(i.severity == Severity.error for i in issues)
    stats.extend([("debug", int(debug)), ("release_eligible", int(full_text and not debug and ok))])
    return Report(
        scenario_id=m2.scenario_id, issues=issues, stats=stats, stats_missing=list(missing.items())
    )


def check(
    sc: Scenario,
    *,
    catalog: Catalog | None = None,
    config: MetaConfig = DEFAULT_META_CONFIG,
    full_text: bool = True,
    scale: ScaleConfig | None = None,
    metrics: MetricsConfig | None = None,
    timings: dict[str, float] | None = None,
) -> Report:
    """正式档从冻结难度、档位、规则版本取得唯一配置。技术档显式标记。"""
    import time

    sid = sc.meta.id

    def fail(message: str) -> Report:
        return Report(scenario_id=sid, issues=[_error(codes.E_SCHEMA, message)], stats=[])

    official = {ScaleTier.small: SMALL_SCALE, ScaleTier.medium: MEDIUM_SCALE}.get(sc.meta.scale)
    debug = metrics is not None and (metrics.technical or metrics.tier == ScaleTier.acts_test)
    if not debug:
        if official is None:
            return fail("测试档不得发行")
        frozen = release_metrics_config(sc.meta.scale, sc.meta.difficulty, config.version)
        if (scale is not None and scale != official) or (metrics is not None and metrics != frozen):
            return fail("正式档注册表、档位或规则版本不匹配")
        scale, metrics = official, frozen
    if (
        metrics is None
        or scale is None
        or metrics.tier != scale.tier
        or scale.tier != sc.meta.scale
    ):
        return fail("请提供与剧本档位一致的配置")
    plugin = InvestigationPlugin(scale)
    t0 = time.perf_counter()
    m2, analysis = validate(sc, scale, metrics, plugin, catalog)
    if timings is not None:
        timings["validate"] = time.perf_counter() - t0
    if analysis is None or not m2.passed:
        return m2.model_copy(
            update={"stats": [*m2.stats, ("debug", int(debug)), ("release_eligible", 0)]}
        )
    idx = build_index(sc)
    active = catalog or Catalog(version=config.version, items=[])
    t0 = time.perf_counter()
    records = run_matrix(
        sc, idx, analysis, plugin, catalog=active, n=metrics.sim_runs, seed=metrics.sim_seed
    )
    keys = key_knowledge(sc)
    scoring = tuple(k.id for k in sc.qualities.knowledge if k.id in keys and not k.summary_of)
    try:
        verify_matrix(
            sc,
            records,
            catalog=active,
            n=metrics.sim_runs,
            seed=metrics.sim_seed,
            full_text=full_text,
        )
        m3 = evaluate_metrics(
            sc, idx, records, metrics, config=config, key_knowledge_ids=scoring, full_text=full_text
        )
    except ValueError as exc:
        return fail(str(exc))
    if timings is not None:
        timings["simulate"] = time.perf_counter() - t0
    return combine_reports(
        m2,
        m3,
        metrics,
        full_text=full_text,
        menu=check_menu_plan(sc, idx, analysis) if full_text else None,
        text=text_checks(sc, idx, analysis, lengths_only=debug and sid == "micro_f1")
        if full_text
        else None,
    )
