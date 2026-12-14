"""实测结构反例。全程复用 M1、M2、M3、调查插件与原补丁翻译，不合成 Issue。"""

import pytest

from aimud.compiler.common import GateError
from aimud.compiler.planner.counterexamples import classify, diagnose, revisions
from aimud.compiler.preflight import check_sources
from aimud.contracts import issues as c
from aimud.contracts.config import ACTS_TEST_SCALE, release_metrics_config
from aimud.contracts.enums import Severity
from aimud.contracts.meta import RULES_VERSION
from aimud.contracts.patch import PatchSet, SetField
from aimud.contracts.pipeline import content_digest, materialize_structural_preview
from aimud.contracts.state import build_index
from aimud.interpreter import initial_state, successors
from aimud.sim import check
from aimud.validator import InvestigationPlugin, text_checks, validate

from .cases import CAT, LAMP, MARK, MID, post_cases, tidal_cases

CASES = dict([*post_cases(), *tidal_cases()])
GROUPS = {
    "capacity": ("edge",),
    "delivery": ("summary", "end", "timeout"),
    "guard": ("hidden", "reset"),
    "clock": ("pressure", "units"),
    "consequence": ("mid", "bypass", "doom"),
    "evidence": ("preempt", "queue", "clique", "exclusive", "spine"),
    "entry": ("offset", "hook", "pending"),
    "cost": ("cost",),
    "variant": ("variant",),
    "menu": ("density",),
}


def _validate(case, draft):
    sc = materialize_structural_preview(draft)
    metrics = case.metrics or release_metrics_config(
        sc.meta.scale, sc.meta.difficulty, RULES_VERSION
    )
    catalog = CAT if case.scale == ACTS_TEST_SCALE else None
    report, graph = validate(sc, case.scale, metrics, InvestigationPlugin(case.scale), catalog)
    # 负例即使在预检被拒，也单独复现其 M2 判决，确认没有依赖字符串匹配。
    failures = [i for i in report.issues if i.severity == Severity.error]
    if graph is not None:
        failures.extend(text_checks(sc, build_index(sc), graph))
    return sc, graph, failures, dict(report.stats)


@pytest.mark.parametrize("name", CASES)
def test_parent_decision_and_revalidation(name):
    case = CASES[name]
    sc, graph, failures, stats = _validate(case, case.source)
    if name in ("cost", "hidden", "reset", "end"):
        with pytest.raises(GateError) as exc:
            check_sources(case.source, preview=sc)
        assert exc.value.code == (c.E_DEAD_EVENT if name == "end" else case.code)
    else:
        check_sources(case.source, preview=sc)

    if name == "density":
        assert not failures
        report = check(sc, full_text=False)
        failures = report.issues
        assert dict(report.stats)["option_density"] == 8
    issue = next(i for i in failures if i.code == case.code)
    cause = diagnose(sc, issue, graph)
    assert name in GROUPS[cause.decision]
    assert case.owner in cause.owners
    assert cause.signature == content_digest(case.source)
    # 同一候选不重试，跨域提案也不能借首个合法目标夹带无关的第二个写入。
    wrong = SetField(target="SC_other", field="kind", value="normal")
    unrelated = PatchSet(scope="global", mode="structural", ops=[*case.patch.ops, wrong])
    (fixed,) = revisions(case.source, cause, [unrelated, case.patch, case.patch])
    assert content_digest(fixed) != cause.signature
    with pytest.raises(ValueError, match=c.E_HASH_MISMATCH):
        next(revisions(fixed, cause, [case.patch]))
    assert case.source.truth == fixed.truth
    assert case.source.structure.archetype_data == fixed.structure.archetype_data

    check_sources(fixed)
    after, view, remaining, new_stats = _validate(case, fixed)
    assert not remaining and view is not None, remaining
    # 技术三幕只作机制定位，不计入发行分母。小档另走正式结构矩阵，含紧预算示例。
    report = (
        check(after, catalog=CAT, full_text=False, scale=case.scale, metrics=case.metrics)
        if case.scale == ACTS_TEST_SCALE
        else check(after, full_text=False)
    )
    assert report.passed, report.issues
    assert dict(report.stats)["release_eligible"] == 0
    assert dict(report.stats)["debug"] == int(case.scale == ACTS_TEST_SCALE)
    print(
        f"{name} {issue.code} -> {cause.decision} {case.owner} "
        f"states={stats.get('state_count', '-')}->{new_stats['state_count']} "
        f"edges={stats.get('edge_count', '-')}->{new_stats['edge_count']} "
        f"synthetic_edges={new_stats['synthetic_edge_count']} debug={dict(report.stats)['debug']}"
    )
    if name == "edge":
        limit = case.scale.edge_budget_per_act
        assert stats["edge_count"] == limit + 1
        assert new_stats["edge_count"] + new_stats["synthetic_edge_count"] <= limit
        assert cause.trace
    if name == "pressure":
        assert stats["clock_pressure"] == 5 / 15 and new_stats["clock_pressure"] == 0.5
    if name == "density":
        assert dict(report.stats)["option_density"] == 6
        assert [len(s.actions) for s in sc.scenes] == [len(s.actions) for s in after.scenes]
    if name in ("summary", "end", "timeout"):
        assert cause.trace[-1] == "AC_b__collect" and "KN_sum" in cause.owners
    if name == "hidden":
        assert {MID, MARK, "FL_mid", "CP_final"} <= set(cause.owners)
        # 写到同一题也不允许篡改已核准的候选答案。
        cp = sc.structure.archetype_data.choice_points[-1]
        changed = [x.model_dump(mode="json") for x in cp.candidates]
        for row in changed:
            row["is_correct"] = not row["is_correct"]
        rewrite = SetField(target=cp.id, field="candidates", value=changed)
        swapped = PatchSet(scope="global", mode="structural", ops=[rewrite])
        assert not list(revisions(case.source, cause, [swapped]))
    if name == "preempt":
        assert {b.source: (b.first, b.step) for b in cause.blocked} == {
            "AC_a0_n2__stamp": ("EV_t1", 3),
            "AC_a0_n3__stamp": ("EV_t1", 4),
        }
        assert sum(p.effective for p in cause.sources) == 2
        assert sum(p.effective for p in view.path_usage if p.knowledge == MARK) == 4
    if name == "queue":
        (lost,) = cause.blocked
        assert lost.step == 5 and lost.first == "EV_t2"
        for scenario, step in ((sc, 5), (after, 4)):
            idx = build_index(scenario)
            state = initial_state(scenario, idx)
            for action in lost.trace:
                (branch,) = successors(scenario, idx, state, action)
                state = branch.result.state
            assert state.step == step
            log = branch.result.log
            assert ("EV_t2" in log.events_fired) == (step == 4)
            assert (MARK in log.knowledge_granted) == (step == 4)
    if name == "clique":
        assert len(cause.sources) == 3 and all(p.effective for p in cause.sources)
        assert cause.coupled == ((LAMP, "AC_a0_n0__lamp5", "PG_lamp"),)
    if name == "spine":
        assert {case.owner, "KN_glass", LAMP} <= set(cause.owners)
    if name == "exclusive":
        assert set(cause.observations) == {(), ("KN_c",), ("KN_reverse",)}
        assert all(p.effective for p in cause.sources)
    if name == "hook":
        arrivals = {(a.action, a.hooks, a.offset, a.reachable_safe) for a in cause.arrivals}
        assert ("AC_a__quick", ("HK_key",), 0, True) in arrivals
        assert ("AC_a__late", (), 2, False) in arrivals
    if name == "offset":
        assert {a.offset for a in cause.arrivals if not a.hooks} == {1, 2}
        assert "AT_b" in cause.owners


def test_warning_does_not_override_hard_decision():
    assert classify([c.W_HOOK_EXCLUSIVE, c.E_REDUNDANCY]) == "evidence"
    assert classify([c.E_REDUNDANCY, c.E_EDGE_BUDGET]) == "capacity"
    assert classify([c.E_STRUCTURE]) == "topology"
    assert classify([c.E_CP_MID_NO_EFFECT]) == "consequence"
    assert classify([c.metric_code("informed_true_rate", True)]) == "menu"
