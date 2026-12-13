"""多开局的真实并集和逐来源注定分类。轨迹从记录的开局交给 M1 重放。"""

from fractions import Fraction

import pytest
import vcore_helpers as h
from vcore_helpers import D, action, c_has, e_end, e_grant, e_move
from vstatic_helpers import event

from aimud.contracts import issues as codes
from aimud.contracts.entry import EntryContext
from aimud.contracts.enums import Outcome, Severity
from aimud.contracts.issues import Issue
from aimud.contracts.meta import Catalog
from aimud.contracts.state import LogicalKey, logical_key
from aimud.contracts.text import text_slot_id
from aimud.interpreter import initial_state, successors
from aimud.validator.core import validate
from aimud.validator.metrics import compute_metrics
from aimud.validator.properties import compute_properties, export_proof_details
from aimud.validator.search import Graph, search
from aimud.validator.static import static_checks

C0 = EntryContext()
C1 = EntryContext(hooks=frozenset({"HK_key"}))
HAS_ITEM = {"op": "item_cmp", "var": "IT_key", "cmp": "ge", "value": 1}
EMPTY = {"op": "item_cmp", "var": "IT_key", "cmp": "eq", "value": 0}
CATALOG = Catalog.model_validate(
    {
        "version": "v1",
        "items": [
            {
                "id": "CI_key",
                "name": "钥匙",
                "description": "开门",
                "kind": "passive",
                "tags": ["TG_key"],
                "price": 1,
                "rarity": "common",
                "numeric": [],
            }
        ],
    }
)


def _hook(d: D) -> None:
    d["qualities"]["items"].append(
        {"id": "IT_key", "act": "AT_one", "max": 1, "initial": 0, "name": "钥匙", "note": "钥匙"}
    )
    d["structure"]["entry_hooks"] = [
        {"id": "HK_key", "grants_item": "IT_key", "requires_tag": "TG_key", "consume_on_use": True}
    ]


def _graph(d: D) -> Graph:
    sc, idx = h.build(d)
    assert static_checks(sc, h.PERMISSIVE_SCALE, CATALOG) == []
    g = Graph(sc, idx, h.PERMISSIVE_SCALE)
    search(g, CATALOG)
    compute_properties(g)
    return g


def _replay(g: Graph, issue: Issue, entry: EntryContext) -> LogicalKey:
    assert issue.trace and issue.trace[0].entry_context == entry
    assert all(t.entry_context is None for t in issue.trace[1:])
    s = initial_state(g.sc, g.idx, entry)
    for t in issue.trace:
        (branch,) = [b for b in successors(g.sc, g.idx, s, t.action) if b.trace == t.answers]
        assert branch.result and not branch.fault
        s = branch.result.state
    return logical_key(s)


def _two_acts(early: EntryContext, *, omen: bool = False) -> D:
    """两个开局在第 2 步汇合。只有指定开局可以提前到第二幕。

    基线直达门口，带钩子者绕行并消耗钥匙后到达同一逻辑状态。
    从门口换幕会携带 1 步入口偏移。末幕只有 6 步，前往出口要 5 步，
    因此晚到者会在抵达出口的同一步超时，等待则最多还可执行 5 回合。
    """
    jump = {"type": "advance_act", "act": "AT_two", "entry": "SC_b"}
    d = h.mk(
        {
            "SC_a": [
                action("AC_a__fast", visible=HAS_ITEM if early == C1 else EMPTY, effects=[jump]),
                action("AC_a__direct", visible=EMPTY, time=2, effects=[e_move("SC_gate")]),
                action("AC_a__detour", visible=HAS_ITEM, effects=[e_move("SC_side")]),
                action("AC_a__true", effects=[e_end("ED_true")]),
            ],
            "SC_side": [
                action(
                    "AC_side__join",
                    effects=[{"type": "take_item", "var": "IT_key", "count": 1}, e_move("SC_gate")],
                )
            ],
            "SC_gate": [
                action(
                    "AC_gate__late",
                    check=["success", "failure"],
                    omen=omen,
                    outcomes={"success": [e_end("ED_safe")], "failure": [jump]},
                ),
            ],
            "SC_b": [
                action("AC_b__wait"),
                action("AC_b__run", time=5, effects=[e_grant("KN_a"), e_move("SC_exit")]),
            ],
            "SC_exit": [
                action("AC_exit__stay", visible=c_has("KN_a"), effects=[e_move("SC_exit")]),
                action("AC_exit__win", effects=[e_end("ED_true")]),
            ],
        },
        ticks=1,
        sps=5,
        omen_last=True,
    )
    _hook(d)
    d["qualities"]["knowledge"][0]["act"] = "AT_two"
    for scene in d["scenes"][-2:]:
        scene["act"] = "AT_two"
    d["structure"]["acts"].append(
        {
            "id": "AT_two",
            "order": 1,
            "interface_vars": [],
            "entry_scenes": ["SC_b"],
            "time": {"ticks": 1, "steps_per_tick": 6},
            "entry_offset": {"thresholds": [3], "offsets": [0, 1]},
            "clock": {"ticks": [{"tick": 1, "events": ["EV_final"]}]},
        }
    )
    d["events"].append(event("EV_final", kind="tick", omen=True, effects=[e_end("ED_fail")]))
    return d


@pytest.mark.parametrize(("early", "late"), [(C0, C1), (C1, C0)])
def test_doom_requires_same_entry_evidence_and_replayable_trace(
    early: EntryContext, late: EntryContext
) -> None:
    g = _graph(_two_acts(early))
    a = g.view
    assert tuple(ctx for ctx, _ in a.entry_keys) == (C0, C1)
    gate = h.find(g, scene="SC_gate", step=2)
    assert a.sources(gate) == {C0, C1}
    safe_end = h.find(g, scene="SC_gate", step=3, ended="ED_safe")
    assert a.sources(safe_end) == {C0, C1}
    keys = list(a.keys())
    assert keys == sorted(g.nodes, key=lambda k: (g.act[k[0]], k[2]))
    assert keys != g.nodes
    # FIFO 先从 c0 到达门口，c1 多走一步才汇合。所有后继都要接受第二来源。
    b0 = h.find(g, scene="SC_b", step=0)
    b1 = h.find(g, scene="SC_b", step=1)
    assert a.sources(b0) == {early}
    assert a.sources(b1) == {C0, C1}
    assert a.in_baseline(b0) == (early == C0)
    assert a.sources(h.find(g, scene="SC_b", step=4)) == {C0, C1}
    assert a.dist_safe(b0) == 6 and a.dist_safe(b1) is None
    assert a.dist_safe(gate) == 1
    details = export_proof_details(a)
    assert details.maxturns[b1] == 5
    assert b1 in details.doomed
    edges = a.edges(gate)
    assert [e.outcome for e in edges] == [Outcome.success, Outcome.failure]
    assert edges[1].advanced and edges[1].target == b1
    key = (gate, "AC_gate__late", edges[1].trace)
    assert details.doom_transitions[*key, early] == "timeout"
    assert details.doom_transitions[*key, late] == "structural"
    (issue,) = [i for i in g.issues if i.code == codes.E_DOOM_UNCONTROLLED]
    assert issue.trace and issue.trace[-1].answers == edges[1].trace
    assert _replay(g, issue, late) == b1
    # 文本取样按真实边计数，不因共享来源翻倍。
    slot = text_slot_id("outcome", "AC_gate__late", Outcome.failure)
    (usage,) = [u for u in a.text_usage if u.slot == slot]
    assert usage.state_count == 1
    assert g.timeout_silent == 4


def test_omen_does_not_erase_structural_classification() -> None:
    g = _graph(_two_acts(C1, omen=True))
    transitions = export_proof_details(g.view).doom_transitions
    assert any(v == "structural" and k[1] == "AC_gate__late" for k, v in transitions.items())
    assert not any(i.code == codes.E_DOOM_UNCONTROLLED for i in g.issues)


def test_new_act_true_event_rejected_with_entry_witness() -> None:
    d = _two_acts(C1, omen=True)
    d["events"].append(
        event("EV_entry", when={"op": "at_scene", "scene": "SC_b"}) | {"act": "AT_two"}
    )
    g = _graph(d)
    (issue,) = [i for i in g.issues if i.code == codes.E_EVENT_AT_ENTRY]
    assert issue.refs == ["EV_entry", "AC_a__fast"]
    assert _replay(g, issue, C1) == h.find(g, scene="SC_b", step=0)


def test_hook_exclusive_and_baseline_paths_and_meaningful_ratio() -> None:
    d = h.mk(
        {
            "SC_a": [
                action("AC_a__find", effects=[e_grant("KN_a")]),
                action("AC_a__go", visible=c_has("KN_a"), effects=[e_move("SC_b")]),
                h.display("AC_a__display", visible=HAS_ITEM),
                action("AC_a__blocked", visible=HAS_ITEM, enabled=h.c_clock("ge", 1)),
                action("AC_a__use", enabled=HAS_ITEM, effects=[e_grant("KN_a")]),
            ],
            "SC_b": [action("AC_b__win", effects=[e_end("ED_true")])],
        },
        ticks=1,
        sps=4,
        omen_last=True,
    )
    _hook(d)
    d["events"].append(
        event(
            "EV_hook",
            when={"op": "all", "args": [HAS_ITEM, c_has("KN_a")]},
            effects=[e_grant("KN_b")],
        )
    )
    g = _graph(d)
    warnings = [i for i in g.issues if i.code == codes.W_HOOK_EXCLUSIVE]
    assert all(i.severity == Severity.warning for i in warnings)
    assert [i.refs for i in warnings] == [
        ["AC_a__blocked", "AC_a__display"],
        ["AC_a__display", "AC_a__use"],
        ["AC_a__use"],
        ["EV_hook"],
    ]
    assert g.meaningful == {"AC_a__find"}
    assert compute_metrics(g)["meaningful_ratio"] == Fraction(1, 5)
    assert {(p.src, p.knowledge, p.effective) for p in g.view.path_usage} == {
        ("AC_a__find", "KN_a", True),
        ("AC_a__use", "KN_a", False),
        ("EV_hook", "KN_b", False),
    }
    assert "EV_hook" in g.view.reach_events(g.view.entry_keys[1][1])
    assert "EV_hook" not in g.view.reach_events(g.view.entry_keys[0][1])
    report, analysis = validate(g.sc, h.PERMISSIVE_SCALE, h.NO_METRICS, h.NULL_PLUGIN, CATALOG)
    assert analysis is not None and analysis.entry_keys == g.view.entry_keys
    assert dict(report.stats)["meaningful_ratio"] == 0.2


def test_returning_to_entry_by_move_is_not_an_early_advance() -> None:
    d = _two_acts(C1)
    # 空装可从另一入口步行到 SC_b，但这条边没有换幕，不能充当早到证据。
    second = d["structure"]["acts"][1]
    second["entry_offset"]["offsets"] = [0, 2]
    second["entry_scenes"].append("SC_hall")
    d["scenes"][3]["actions"][1]["time_cost"] = 4
    d["scenes"][0]["actions"].append(
        action(
            "AC_a__hall",
            visible=EMPTY,
            effects=[{"type": "advance_act", "act": "AT_two", "entry": "SC_hall"}],
        )
    )
    d["scenes"].append(
        d["scenes"][3]
        | {
            "id": "SC_hall",
            "actions": [action("AC_hall__walk", effects=[e_move("SC_b")])],
        }
    )
    g = _graph(d)
    walking = h.find(g, scene="SC_b", step=1)
    assert g.view.in_baseline(walking) and g.view.dist_safe(walking) == 5
    details = export_proof_details(g.view)
    assert [
        v for k, v in details.doom_transitions.items() if k[1] == "AC_gate__late" and k[3] == C0
    ] == ["structural"]
    (issue,) = [
        i for i in g.issues if i.code == codes.E_DOOM_UNCONTROLLED and i.refs == ["AC_gate__late"]
    ]
    assert _replay(g, issue, C0) == h.find(g, scene="SC_b", step=2)


def test_each_entry_requires_true_reachability_and_guaranteed_safety() -> None:
    d = _two_acts(C0, omen=True)
    d["scenes"][0]["actions"][-1]["visible_when"] = EMPTY
    d["scenes"][0]["actions"].append(action("AC_a__fail", effects=[e_end("ED_fail")]))
    g = _graph(d)
    report, analysis = validate(g.sc, h.PERMISSIVE_SCALE, h.NO_METRICS, h.NULL_PLUGIN, CATALOG)
    assert analysis is not None
    for code in (codes.E_NO_SAFE_ENDING, codes.E_TRUE_END_UNREACHABLE):
        (issue,) = [i for i in report.issues if i.code == code]
        assert issue.refs == [C1.model_dump_json()]
        assert issue.trace is None
    # 带钩子开局有机会幸存，仍无法面对所有答案保命。
    assert analysis.dist_safe(analysis.entry_keys[1][1]) == 3
    assert analysis.dist_true(analysis.entry_keys[1][1]) is None


def test_pressure_and_local_distance_use_true_reachable_exit_only() -> None:
    d = _two_acts(C0)
    d["scenes"][0]["actions"][-1] = action("AC_a__safe", effects=[e_end("ED_safe")])
    g = _graph(d)
    a = g.view
    start = a.entry_keys[0][1]
    assert a.dist_act_true(start) == 1 and a.dist_true(start) == 7
    assert a.dist_act_true(h.find(g, scene="SC_gate", step=2)) is None
    assert g.pressure == Fraction(6, 6)
    # 第二幕有一条更空闲但全路耗时仍大于首幕的路径。
    d["scenes"][3]["actions"][1]["time_cost"] = 3
    g = _graph(d)
    assert g.pressure == Fraction(4, 6)
    assert g.view.dist_act_true(start) == 1 and g.view.dist_true(start) == 5


def test_analysis_cannot_mutate_search_storage() -> None:
    g = _graph(_two_acts(C0))
    a = g.view
    key = a.entry_keys[0][1]
    for sequence in (a.entry_keys, a.menu(key), a.edges(key), a.text_usage, a.path_usage):
        with pytest.raises(TypeError):
            sequence[0] = None
    for obj, name in (
        (a, "state_count"),
        (a.state(key), "step"),
        (a.edges(key)[0], "action"),
        (a.menu(key)[0], "enabled"),
    ):
        with pytest.raises((AttributeError, TypeError)):
            setattr(obj, name, None)
    assert a.sources(key) == frozenset({C0})
    assert a.state(key).step == 0
