"""C0-v2 §6.1：真实与合成图共用预算，故障叶、相同后继也逐叶计数。"""

from copy import deepcopy

import pytest
import vcore_helpers as h

from aimud.contracts import issues
from aimud.contracts.analysis import Analysis
from aimud.contracts.entry import EntryContext
from aimud.contracts.enums import Outcome, Severity
from aimud.contracts.issues import Issue, Report
from aimud.contracts.state import logical_key
from aimud.interpreter import initial_state, successors
from aimud.validator.core import validate
from aimud.validator.properties import export_proof_details


def _base(scenes: dict[str, list[h.D]]) -> h.D:
    data = h.mk(
        scenes,
        ticks=2,
        omen_last=True,
        events=[
            dict(
                id="EV_omen",
                kind="tick",
                effects=[],
                narration_seed="征兆",
                text=h.variants("征兆"),
                is_doom_omen=True,
            ),
        ],
        tick_events={1: ["EV_omen"]},
    )
    # 给 V3 提供结构性关键知识。这里从不授予 KN_b，不影响预算。
    data["scenes"][0]["actions"].append(
        h.action("AC_a__return", visible=h.c_has("KN_b"), effects=[h.e_move("SC_a")])
    )
    data["qualities"]["items"] = [
        dict(id="IT_key", act="AT_one", initial=0, max=1, name="钥匙", note="钥匙")
    ]
    return data


def _validate(data: h.D, **limits: int) -> tuple[Report, Analysis | None]:
    sc, _ = h.build(data)
    scale = h.PERMISSIVE_SCALE.model_copy(update=limits)
    result = validate(sc, scale, h.NO_METRICS, h.NullPlugin(scale))
    assert not [e for e in result[0].issues if e.layer == "V3"]
    return result


def _rejected(data: h.D, expected: str, **limits: int) -> Issue:
    report, analysis = _validate(data, **limits)
    assert analysis is None
    (issue,) = report.issues
    assert (issue.code, issue.layer, issue.severity) == (expected, "V4", Severity.error)
    assert issue.refs[0] == "AT_one"
    assert issue.refs[1].startswith("source=") and issue.refs[3].startswith("leaf=")
    assert issue.trace and issue.trace[0].entry_context == EntryContext()
    assert all(step.entry_context is None for step in issue.trace[1:])
    return issue


def _many_leaves(fault: bool) -> h.D:
    aid = "AC_a__probe"
    yes = [h.e_grant("KN_a"), h.e_move("SC_b")]
    no = [dict(type="take_item", var="IT_key", count=1)]
    probe = (
        h.action(aid, check=["success", "failure"], outcomes={"success": yes, "failure": no})
        if fault
        else h.action(aid, effects=yes)
    )
    data = _base(
        {"SC_a": [probe], "SC_b": [h.action("AC_b__finish", effects=[h.e_end("ED_true")])]}
    )
    # 此夹具含真实可达的关键知识门控和全部结局，能检验整个报告通过。
    data["scenes"][0]["actions"].pop()
    data["scenes"][1]["actions"].extend(
        [
            h.action(
                "AC_b__escape",
                visible=h.c_has("KN_a"),
                effects=[h.e_move("SC_b"), h.e_end("ED_safe")],
            ),
            h.action("AC_b__wait"),
        ]
    )
    data["qualities"]["tiered"] = [
        dict(
            id="CS_full",
            kind="cost",
            cost_class="CC_body",
            initial=1,
            note="已饱和",
            tiers=[dict(index=i, name=str(i)) for i in range(2)],
        )
    ]
    # 两个符合每块最多四次询问的条件事件，各有 2**4 条答案路径。
    for eid in ("EV_first", "EV_second"):
        data["events"].append(
            dict(
                id=eid,
                act="AT_one",
                kind="conditional",
                trigger_mode="once",
                when=h.c_has("KN_a"),
                effects=[],
                narration_seed="饱和",
                text=h.variants("饱和"),
                cost_tags=[dict(var="CS_full", intensity="mid")] * 4,
            )
        )
    return data


def test_256_equal_successors_count_as_256_edges_without_state_duplication() -> None:
    data = _many_leaves(False)
    report, view = _validate(
        data, max_step_branches=256, edge_budget_per_act=259, state_budget_per_act=5
    )
    assert report.passed, report.issues
    assert view and view.state_count == 5
    edges = view.edges(view.entry_keys[0][1])
    assert len(edges) == len({edge.trace for edge in edges}) == 256
    assert len({e.target for e in edges}) == 1
    assert dict(report.stats)["edge_count"] == 259
    issue = _rejected(data, issues.E_EDGE_BUDGET, edge_budget_per_act=255)
    assert issue.trace and issue.trace[0].answers == edges[-1].trace


def test_257th_fault_leaf_rejects_before_edge_or_state_limit() -> None:
    data = _many_leaves(True)
    sc, idx = h.build(data)
    start = initial_state(sc, idx)
    leaves = successors(sc, idx, start, "AC_a__probe")
    assert len(leaves) == 257
    assert leaves[-1].fault and leaves[-1].fault.code == issues.F_ITEM_RANGE
    issue = _rejected(
        data,
        issues.E_BRANCH_BUDGET,
        max_step_branches=256,
        edge_budget_per_act=1,
        state_budget_per_act=1,
    )
    assert issue.refs[1] == f"source={logical_key(start)!r}"
    assert issue.refs[2] == "AC_a__probe"
    assert issue.trace and issue.trace[0].answers == leaves[-1].trace
    # 放宽单步上限后仍要计入故障叶，且 Analysis 能区分故障和普通后继。
    report, view = _validate(data, max_step_branches=257, edge_budget_per_act=260)
    assert view and dict(report.stats)["fault_branch_count"] == 1
    edge = view.edges(view.entry_keys[0][1])[-1]
    assert edge.fault == issues.F_ITEM_RANGE and edge.target is None
    assert edge.trace == leaves[-1].trace
    assert any(e.code == issues.E_NO_SAFE_ENDING for e in report.issues)


def test_source_edges_precede_new_target_state_and_keep_witness() -> None:
    data = _many_leaves(False)
    for budget, expected in ((256, issues.E_EDGE_BUDGET), (257, issues.E_STATE_BUDGET)):
        issue = _rejected(data, expected, edge_budget_per_act=budget, state_budget_per_act=2)
        assert issue.trace and [step.action for step in issue.trace] == [
            "AC_a__probe",
            "AC_b__finish",
        ]
        assert len(issue.trace[0].answers) == 8 and issue.trace[1].answers == ()


def _synthetic() -> h.D:
    # 真实入口只剩后路，回拨到 0 之后首项已可救，第二项依然必须枚举到故障叶。
    early = h.c_clock("eq", 0)
    return _base(
        {
            "SC_a": [
                h.action("AC_a__win", effects=[h.e_end("ED_true")]),
                h.action("AC_a__late", effects=[h.e_move("SC_b")]),
            ],
            "SC_b": [
                h.action("AC_b__save", visible=early, effects=[h.e_end("ED_safe")]),
                h.action(
                    "AC_b__try",
                    visible=early,
                    check=["success", "failure"],
                    outcomes={
                        "success": [h.e_end("ED_safe")],
                        "failure": [dict(type="take_item", var="IT_key", count=1)],
                    },
                ),
                h.action("AC_b__lose", effects=[h.e_end("ED_fail")]),
            ],
        }
    )


def test_synthetic_rescue_exhausts_later_actions_without_polluting_real_graph() -> None:
    data = _synthetic()
    report, view = _validate(
        data, edge_budget_per_act=7, state_budget_per_act=7, act_state_target=4
    )
    assert view and view.state_count == 4 and view.act_synthetic_counts == (3,)
    stats = dict(report.stats)
    assert stats["synthetic_edge_count"] == 4 and stats["synthetic_fault_count"] == 1
    assert stats["edge_count"] == 3 and stats["fault_branch_count"] == 0
    codes = [e.code for e in report.issues]
    assert issues.E_FAULT_REACHABLE not in codes and issues.W_ACT_STATES not in codes
    assert "AC_b__save" in [e.refs[0] for e in report.issues if e.code == issues.E_DEAD_ACTION]
    assert not any(u.slot.startswith(("AC_b__save", "AC_b__try")) for u in view.text_usage)
    details = export_proof_details(view)
    assert list(details.doom_transitions.values()) == ["timeout"]
    assert len(tuple(view.keys())) == 4
    report, _ = _validate(data, act_state_target=3)
    (warning,) = [e for e in report.issues if e.code == issues.W_ACT_STATES]
    assert warning.refs == ["AT_one"] and warning.severity == Severity.warning


@pytest.mark.parametrize(
    ("limit", "value", "expected", "action"),
    [
        ("max_step_branches", 1, issues.E_BRANCH_BUDGET, "AC_b__try"),
        ("edge_budget_per_act", 5, issues.E_EDGE_BUDGET, "AC_b__try"),
        ("state_budget_per_act", 6, issues.E_STATE_BUDGET, "AC_b__lose"),
    ],
)
def test_synthetic_budget_rejection_separates_real_and_restored_path(
    limit: str, value: int, expected: str, action: str
) -> None:
    issue = _rejected(_synthetic(), expected, **{limit: value})
    assert issue.trace and [s.action for s in issue.trace] == ["AC_a__late"]
    assert "restore_step=0" in issue.refs and any(r.startswith("synthetic=") for r in issue.refs)
    assert issue.refs[1].startswith("source=('SC_b', None, 0,")
    assert issue.refs[2] == action
    if action == "AC_b__try":
        assert Outcome.failure in issue.refs[3]


def test_hidden_death_alone_never_proves_safety() -> None:
    data = _base({"SC_a": [h.action("AC_a__exit", effects=[h.e_end("ED_hidden")])]})
    data["endings"].append(
        dict(
            id="ED_hidden",
            type="hidden",
            text=h.variants("结局"),
            meta=dict(outcome="dead", reward_class="none", reward_key="hidden"),
        )
    )
    report, view = _validate(data)
    assert view and view.dist_safe(view.entry_keys[0][1]) is None
    assert any(e.code == issues.E_NO_SAFE_ENDING for e in report.issues)
    assert not export_proof_details(view).safe_win
    data["endings"][-1]["meta"]["outcome"] = "escaped_wounded"
    report, view = _validate(data)
    assert view and view.dist_safe(view.entry_keys[0][1]) == 1
    assert not any(e.code == issues.E_NO_SAFE_ENDING for e in report.issues)


def test_advancing_charges_source_edges_before_target_states() -> None:
    data = _base(
        {
            "SC_a": [
                h.action(
                    f"AC_a__{s}", effects=[dict(type="advance_act", act="AT_two", entry=f"SC_{s}")]
                )
                for s in ("b", "c")
            ],
            "SC_b": [h.action("AC_b__exit", effects=[h.e_end("ED_true")])],
            "SC_c": [h.action("AC_c__exit", effects=[h.e_end("ED_true")])],
        }
    )
    second = deepcopy(data["structure"]["acts"][0])
    second.update(id="AT_two", order=1, entry_scenes=["SC_b", "SC_c"])
    for tick in second["clock"]["ticks"]:
        tick["events"] = [eid + "_next" for eid in tick["events"]]
    data["events"] += [dict(e, id=e["id"] + "_next") for e in data["events"]]
    data["structure"]["acts"].append(second)
    for scene in data["scenes"][1:]:
        scene["act"] = "AT_two"
    for budget, code, act in [
        (1, issues.E_EDGE_BUDGET, "AT_one"),
        (2, issues.E_STATE_BUDGET, "AT_two"),
    ]:
        report, view = _validate(data, edge_budget_per_act=budget, state_budget_per_act=1)
        assert view is None
        (error,) = report.issues
        assert error.code == code and error.refs[0] == act
        assert error.trace and error.trace[0].action == "AC_a__c"
    report, view = _validate(data, edge_budget_per_act=2, state_budget_per_act=4)
    assert view and view.act_state_counts == (1, 4)
    stats = dict(report.stats)
    assert stats["AT_one.edges"] == stats["AT_two.edges"] == 2


def test_overflow_at_entry_reports_context_without_inventing_a_step() -> None:
    data = _base({"SC_a": [h.action("AC_a__exit", effects=[h.e_end("ED_true")])]})
    data["qualities"]["tiered"] = [
        dict(
            id="CS_mind",
            kind="cost",
            cost_class="CC_mind",
            initial=0,
            note="侵蚀",
            entry_binding="erosion",
            tiers=[dict(index=i, name=str(i)) for i in range(3)],
        )
    ]
    report, view = _validate(data, state_budget_per_act=1, max_entry_bindings=1)
    assert view is None
    (error,) = report.issues
    assert error.code == issues.E_STATE_BUDGET and error.trace is None
    assert f"entry={EntryContext(erosion_band=1).model_dump_json()}" in error.refs
    assert dict(report.stats)["edge_count"] == 0
