"""三幕反例采用增量数据，保留正例的控制流、目录与规模档。"""

import json
from copy import deepcopy

import pytest
from fixture_data import METRICS, ROOT, action, catalog, data, event
from parity_support import walk

from aimud.contracts import issues
from aimud.contracts.config import ACTS_TEST_SCALE as SCALE
from aimud.contracts.entry import EntryContext
from aimud.contracts.issues import TraceStep
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index, knowledge_mask, logical_key
from aimud.interpreter import eval_condition, initial_state, successors
from aimud.validator import InvestigationPlugin, export_proof_details, validate

PATCH = json.loads((ROOT / "negative.json").read_bytes())


def check(d, expected=None):
    sc = Scenario.model_validate(d)
    report, graph = validate(sc, SCALE, METRICS, InvestigationPlugin(SCALE), catalog())
    if expected is None:
        assert report.passed, report.issues
    else:
        assert any(e.code == expected for e in report.issues), report.issues
    return sc, build_index(sc), report, graph


def risk(a):
    # 抉择点消耗等前序效果不变。多出的 failure 必须是唯一一条叶。
    a["check"] = PATCH["risk"]
    failure = deepcopy(a["outcomes"][0][1])
    failure["effects"] = [e for e in failure["effects"] if e["type"] == "set_flag"]
    failure["effects"].append(PATCH["hidden"])
    a["outcomes"].append(["failure", failure])


def test_only_hidden_death_is_guaranteed():
    d = data()
    for name in PATCH["unsafe"]:
        risk(action(d, name))
    sc, idx, report, graph = check(d, issues.E_NO_SAFE_ENDING)
    assert graph
    rejected = [e for e in report.issues if e.code == issues.E_NO_SAFE_ENDING]
    assert len(rejected) == len(graph.entry_keys)
    for ctx, k in graph.entry_keys:
        assert graph.dist_true(k) is not None and graph.safe_turns(k) is None
        # 无保底是全称判决，不能为其伪造一条故障路径。另验这个必达的隐藏死亡。
        trace = [TraceStep(action="AC_a__paper", answers=(), entry_context=ctx)]
        assert walk(sc, idx, trace, projection=True)[0].result.state.ended == "ED_hidden"


def test_final_variant_only_visible_in_one_of_three_acts():
    d = data()
    ending = next(e for e in d["endings"] if e["id"] == "ED_safe")
    ending["text"].insert(0, PATCH["out_of_scope"])
    _, _, report, graph = check(d, issues.E_ACT_SCOPE)
    assert graph is None
    assert {tuple(e.refs) for e in report.issues if e.code == issues.E_ACT_SCOPE} == {
        ("ED_safe", "KN_a", "AT_b"),
        ("ED_safe", "KN_a", "AT_c"),
    }


def test_unmarked_cross_act_loss_is_structural_for_the_empty_entry():
    d = data()
    name = PATCH["unmarked"]
    action(d, name)["outcomes"][0][1]["is_doom_omen"] = False
    sc, idx, report, graph = check(d, issues.E_DOOM_UNCONTROLLED)
    issue = next(
        e for e in report.issues if e.code == issues.E_DOOM_UNCONTROLLED and name in e.refs
    )
    assert issue.trace[0].entry_context == EntryContext()
    assert issue.trace[-1].action == name
    target = walk(sc, idx, issue.trace, projection=True)[-1].result.state
    assert target.scene == "SC_trap"
    assert logical_key(target) in export_proof_details(graph).doomed


def test_pending_at_entry():
    d = data()
    event(d, "EV_edge")["when"] = PATCH["pending"]
    sc, idx, report, _ = check(d, issues.E_EVENT_AT_ENTRY)
    issue = next(e for e in report.issues if e.code == issues.E_EVENT_AT_ENTRY)
    entry = walk(sc, idx, issue.trace, projection=True)[-1].result
    assert entry.log.act_advanced and entry.state.scene == "SC_b"
    condition = next(e.when for e in sc.events if e.id == issue.refs[0])
    assert eval_condition(sc, idx, entry.state, condition)


def test_exactly_256_then_one_more():
    d = data()
    d["qualities"]["tiered"].append(PATCH["overflow"])
    d["events"].extend(PATCH["queries"] | {"id": eid} for eid in ("EV_left", "EV_right"))
    sc, idx, _, graph = check(d)
    assert graph
    name = "AC_a__inspect"
    start = initial_state(sc, idx)
    branches = successors(sc, idx, start, name)
    assert len(branches) == len({b.trace for b in branches}) == SCALE.max_step_branches == 256
    assert len({logical_key(b.result.state) for b in branches}) == 1

    risk(action(d, name))
    sc, idx, report, graph = check(d, issues.E_BRANCH_BUDGET)
    assert graph is None
    issue = next(e for e in report.issues if e.code == issues.E_BRANCH_BUDGET)
    all_leaves = successors(sc, idx, initial_state(sc, idx), name)
    assert len(all_leaves) == 257
    assert issue.trace[-1].answers == all_leaves[-1].trace
    assert walk(sc, idx, issue.trace, projection=True)[-1].result.state.ended == "ED_hidden"


def test_last_material_cannot_skip_the_summary_event():
    d = data()
    action(d, "AC_b__collect")["outcomes"][0][1]["effects"].append(PATCH["premature"])
    sc, idx, report, _ = check(d, issues.E_SUMMARY_UNDELIVERED)
    issue = next(e for e in report.issues if e.code == issues.E_SUMMARY_UNDELIVERED)
    assert issue.refs == ["KN_sum", "AC_b__collect"]
    for projection in (True, False):
        step = walk(sc, idx, issue.trace, projection=projection)[-1].result
        assert step.state.scene == "SC_c"
        materials = knowledge_mask(idx, ("KN_x", "KN_y"))
        assert step.log.knowledge_after_action & materials == materials
        assert not step.log.knowledge_after_action & knowledge_mask(idx, ("KN_sum",))


@pytest.mark.parametrize(
    ("route", "direction", "fault"),
    [
        (["AC_a__next"], "forward", issues.F_ACT_SCOPE),
        (["AC_a__next", "AC_b__next"], "back", issues.F_ACT_BACKWARD),
    ],
)
def test_illegal_spatial_move_static_and_replayed(route, direction, fault):
    d = data()
    action(d, route[-1])["outcomes"][0][1]["effects"] = [PATCH[direction]]
    sc, idx, report, graph = check(d, issues.E_ACT_SCOPE)
    assert graph is None
    assert any(e.code == issues.E_ACT_SCOPE and route[-1] in e.refs for e in report.issues)
    trace = [
        TraceStep(action=a, answers=(), entry_context=None if i else EntryContext())
        for i, a in enumerate(route)
    ]
    for projection in (True, False):
        assert walk(sc, idx, trace, projection=projection)[-1].fault.code == fault
