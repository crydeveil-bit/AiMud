"""C0-v2 §3.3、§4、§10：分幕、开局、首个终止效果与参照语义。"""

import interp_helpers as h
import pytest

import aimud.interpreter as interp
from aimud.contracts.conditions import CondClockCmp
from aimud.contracts.entry import EntryContext
from aimud.contracts.issues import F_ACT_ADVANCE, F_ACT_BACKWARD, F_ACT_SCOPE
from aimud.contracts.state import (
    completed_ticks,
    get_export_bank,
    get_item,
    is_hook_spent,
    is_visited,
    knowledge_set,
    logical_key,
    seen_knowledge_set,
)

A = "AC_a__leave"
C = "AC_c__leave"


def with_hook() -> h.D:
    d = h.base()
    d["structure"]["entry_hooks"] = [
        {"id": "HK_key", "requires_tag": "TG_key", "grants_item": "IT_key", "consume_on_use": True}
    ]
    d["qualities"]["items"][0]["max"] = 1
    return d


@pytest.mark.parametrize("hook", [False, True])
@pytest.mark.parametrize("band", [0, 1, 2])
def test_display_at_each_opening_and_after_advance(hook: bool, band: int) -> None:
    d = with_hook()
    d["qualities"]["tiered"][0].update(entry_binding="erosion", initial=1)
    d["structure"]["acts"][0]["interface_vars"] = ["FL_rev"]
    h.add_actions(d, "SC_a", h.display("AC_a__see"), h.action(A, effects=[h.e_advance()]))
    h.add_actions(
        d, "SC_c", h.display("AC_c__see"), h.action("AC_c__on", effects=[h.e_flag("FL_rev", True)])
    )
    h.add_events(
        d,
        h.event("EV_old", when=h.c_flag("FL_rev"), mode="on_edge"),
        h.event("EV_c__new", when=h.c_flag("FL_rev"), mode="on_edge"),
    )
    sc, idx = h.build(d)
    ctx = EntryContext(hooks=frozenset(["HK_key"] if hook else []), erosion_band=band)
    s = interp.initial_state(sc, idx, ctx)
    assert get_item(idx, s, "IT_key") == int(hook)
    assert s.tiers == (band, 1, 2)
    assert s.seen_knowledge == s.hook_spent == 0
    assert s.edge_prev == (False, False)
    if not hook and not band:
        assert s == interp.initial_state(sc, idx)
    o = h.ScriptedOracle()
    look = interp.step(sc, idx, s, "AC_a__see", o)
    assert logical_key(look.state) == logical_key(s)
    entry = interp.step(sc, idx, look.state, A, o)
    assert not entry.log.action_changed
    assert get_item(idx, entry.state, "IT_key") == 0
    assert not is_hook_spent(idx, entry.state, "HK_key")
    look = interp.step(sc, idx, entry.state, "AC_c__see", o)
    assert logical_key(look.state) == logical_key(entry.state)
    flipped = interp.step(sc, idx, look.state, "AC_c__on", o)
    assert flipped.log.events_fired == ["EV_c__new"]
    assert flipped.state.edge_prev == (False, True)


def test_no_prescan_even_if_entry_conditions_are_already_true() -> None:
    # 绕过 V3/V4 的入口约束，区分「未预扫」和「预扫结果恰为 False」。
    d = h.base()
    h.add_events(
        d,
        h.event("EV_pre", when=h.TRUE, mode="on_edge"),
        h.event("EV_next", act="AT_two", when=h.TRUE, mode="on_edge"),
    )
    h.add_actions(d, "SC_a", h.action(A, effects=[h.e_advance()]))
    h.add_actions(d, "SC_c", h.action("AC_c__go"))
    p = h.play(d, A)
    assert p.s0.edge_prev == p.s.edge_prev == (False, False)
    assert p.log.events_fired == []
    assert interp.step(p.sc, p.idx, p.s, "AC_c__go", p.oracle).log.events_fired == ["EV_next"]


def test_second_entry_and_offset_match_reference_when_acts_are_unordered() -> None:
    d = h.base()
    h.scene_of(d, "SC_b")["act"] = "AT_two"
    acts = d["structure"]["acts"]
    acts[1].update(
        entry_scenes=["SC_b", "SC_c"], entry_offset={"thresholds": [2], "offsets": [0, 1]}
    )
    acts.reverse()
    h.add_actions(d, "SC_a", h.action(A, time=11, effects=[h.e_advance(entry="SC_c")]))
    p = h.play(d, A)
    ref = interp.step(p.sc, p.idx, p.s0, A, p.oracle, _projection=False)
    assert ref == p.res
    assert ref.log.act_advanced == ("AT_one", "AT_two", "SC_c", 1)
    assert ref.state.step == 1 and is_visited(p.idx, ref.state, "SC_c")


def test_seen_but_projected_knowledge_is_not_new_again() -> None:
    # 绕过作用域校验重新授予已投影掉的知识，验证日志以历史掩码去重。
    d = h.base()
    h.add_actions(d, "SC_a", h.action(A, effects=[h.e_grant("KN_a"), h.e_advance()]))
    h.add_actions(d, "SC_c", h.action("AC_c__again", effects=[h.e_grant("KN_a")]))
    p = h.play(d, A)
    again = interp.step(p.sc, p.idx, p.s, "AC_c__again", p.oracle)
    assert again.log.action_changed and again.state.knowledge == p.s.seen_knowledge
    assert again.log.action_granted == again.log.knowledge_granted == []


def test_hook_consumption_survives_advance_and_is_display_only() -> None:
    d = with_hook()
    h.add_actions(d, "SC_a", h.action(A, effects=[h.e_take("IT_key"), h.e_advance()]))
    sc, idx = h.build(d)
    s = interp.initial_state(sc, idx, EntryContext(hooks=frozenset({"HK_key"})))
    r = interp.step(sc, idx, s, A, h.ScriptedOracle())
    assert is_hook_spent(idx, r.state, "HK_key") and not is_hook_spent(idx, s, "HK_key")
    assert r.log.action_changed
    assert logical_key(r.state) == logical_key(h.with_state(r.state, hook_spent=0))


@pytest.mark.parametrize(
    ("remaining", "expected"), [(6, 0), (5, 0), (4, 1), (2, 1), (1, 2), (0, 2), (-1, 2)]
)
def test_action_advance_offset_skips_old_clock(remaining: int, expected: int) -> None:
    d = h.base()
    d["structure"]["acts"][1]["entry_offset"] = {"thresholds": [5, 2], "offsets": [0, 1, 2]}
    h.add_actions(d, "SC_a", h.action(A, time=3, effects=[h.e_grant("KN_a"), h.e_advance()]))
    h.add_events(
        d,
        h.tick_event("EV_fail", effects=[h.e_end("ED_fail")]),
        h.event("EV_wait", when=h.c_has("KN_a"), cost=["CS_a"]),
    )
    h.set_tick(d, 4, "EV_fail")
    p = h.play(d, A, mutate=lambda sc, idx, s: h.with_state(s, step=9 - remaining))
    assert p.s.step == expected and completed_ticks(p.idx, p.s) == 0
    assert p.log.act_advanced == ("AT_one", "AT_two", "SC_c", expected)
    assert p.log.terminated_by == A and p.s.ended is None
    assert p.log.ticks_crossed == p.log.events_fired == p.oracle.queries == []
    assert p.log.action_changed and p.log.knowledge_after_action == h.mask(p.idx, "KN_a")
    assert p.log.knowledge_granted == p.log.action_granted == ["KN_a"]
    assert p.s.knowledge == 0 and p.s.seen_knowledge == p.log.knowledge_after_action


@pytest.mark.parametrize("advance_first", [True, False])
def test_first_event_terminal_wins_and_keeps_collected_ticks(advance_first: bool) -> None:
    d = h.base()
    d["structure"]["acts"][1]["entry_offset"] = {"thresholds": [5, 2], "offsets": [0, 1, 2]}
    first, second = h.e_advance(), h.e_end("ED_fail")
    if not advance_first:
        first, second = second, first
    h.add_actions(d, "SC_a", h.action(A, time=9))
    h.add_events(
        d,
        h.tick_event("EV_first", effects=[h.e_grant("KN_b")]),
        h.tick_event("EV_stop", effects=[h.e_grant("KN_c"), first]),
        h.tick_event("EV_skip", effects=[second]),
        h.event("EV_cond", when=h.c_has("KN_b"), cost=["CS_a"]),
    )
    h.set_tick(d, 1, "EV_first", "EV_stop")
    h.set_tick(d, 2, "EV_skip")
    p = h.play(d, A)
    assert p.log.ticks_crossed == [1, 2, 3]
    assert p.log.events_fired == ["EV_first", "EV_stop"]
    assert len(p.log.rendered) == 3 and p.oracle.queries == []
    assert p.log.terminated_by == "EV_stop"
    assert not p.log.action_changed and p.log.action_granted == []
    assert p.log.knowledge_granted == ["KN_b", "KN_c"]
    assert p.log.event_knowledge_before == [0, h.mask(p.idx, "KN_b")]
    assert p.log.event_knowledge_after == [h.mask(p.idx, "KN_b"), h.mask(p.idx, "KN_b", "KN_c")]
    if advance_first:
        assert p.log.act_advanced == ("AT_one", "AT_two", "SC_c", 1)
        assert p.s.ended is None and p.s.knowledge == 0
    else:
        assert p.log.act_advanced is None and p.s.ended == "ED_fail" and p.s.step == 9


def test_first_grants_in_execution_order_and_conditional_advance() -> None:
    d = h.base()
    h.add_actions(
        d,
        "SC_a",
        h.action("AC_a__learn", effects=[h.e_grant("KN_b")]),
        h.action(A, effects=[h.e_grant(k) for k in ("KN_c", "KN_b", "KN_c")]),
    )
    h.add_events(
        d,
        h.event(
            "EV_cond",
            when=h.c_has("KN_c"),
            effects=[h.e_grant("KN_c"), h.e_grant("KN_a"), h.e_advance()],
        ),
        h.event("EV_skip", when=h.c_has("KN_c"), effects=[h.e_end("ED_fail")]),
    )
    p = h.play(d, "AC_a__learn")
    r = interp.step(p.sc, p.idx, p.s, A, p.oracle)
    assert r.log.terminated_by == "EV_cond" and r.log.events_fired == ["EV_cond"]
    assert r.log.action_granted == ["KN_c"]
    assert r.log.knowledge_granted == ["KN_c", "KN_a"]
    assert r.log.knowledge_after_action == h.mask(p.idx, "KN_c", "KN_b")
    assert r.log.event_knowledge_before == [r.log.knowledge_after_action]
    assert r.log.event_knowledge_after == [r.state.seen_knowledge]
    assert seen_knowledge_set(p.idx, r.state) == {"KN_a", "KN_b", "KN_c"}
    assert not knowledge_set(p.idx, r.state)


def test_two_advances_project_only_outgoing_interface_and_render_entry() -> None:
    d = h.base()
    d["structure"]["acts"][0]["interface_vars"] = ["KN_b", "PG_main", "IT_key", "FL_rev"]
    d["structure"]["acts"][1]["interface_vars"] = ["KN_b"]
    q = d["qualities"]
    q["progress"][0]["initial"] = 1
    q["items"][0]["exportable"] = "CI_key"
    q["items"].extend(
        [
            {"id": "IT_other", "act": "AT_one", "name": "绳", "max": 2, "initial": 1, "note": "绳"},
            {
                "id": "IT_coin",
                "act": "AT_one",
                "name": "币",
                "max": 2,
                "initial": 0,
                "note": "币",
                "exportable": "CI_coin",
            },
        ]
    )
    h.add_actions(
        d,
        "SC_a",
        h.action(
            "AC_a__prepare",
            once=True,
            cost=["CS_a"],
            effects=[
                h.e_grant("KN_a"),
                h.e_grant("KN_b"),
                h.e_add_prog("PG_main", 1),
                h.e_give("IT_key", 2),
                h.e_take("IT_other"),
                h.e_give("IT_coin", 2),
                h.e_flag("FL_irr", True),
                h.e_flag("FL_rev", True),
                h.e_enter("SC_i"),
            ],
        ),
    )
    h.add_events(
        d,
        h.event("EV_once", when=h.c_flag("FL_rev")),
        h.event("EV_edge", mode="on_edge", when=h.c_flag("FL_rev")),
    )
    h.add_actions(d, "SC_i", h.action("AC_i__leave", effects=[h.e_advance()]))
    h.add_actions(
        d, "SC_c", h.action(C, effects=[h.e_take("IT_key"), h.e_advance("AT_three", "SC_d")])
    )
    h.set_scene_text(d, "SC_c", first=h.vlist((h.c_has("KN_b"), "抵达"), (None, "未知")))
    h.add_overlay(d, "OV_c__lamp", "SC_c", h.c_flag("FL_rev"), 0, "灯亮")
    p = h.play(d, "AC_a__prepare", h.ScriptedOracle(default_cost=1))
    sc, idx, s = p.sc, p.idx, p.s
    assert s.used and s.fired and s.edge_prev == (True,) and s.return_scene == "SC_a"
    assert s.export_bank == (0, 0)
    r = interp.step(sc, idx, s, "AC_i__leave", p.oracle)
    entry = r.state
    assert r.log.entered_new_scene and not r.log.action_changed
    assert entry.scene == "SC_c" and entry.return_scene is None and entry.step == 0
    assert entry.visited == s.visited | (1 << idx.pos("SC_c"))
    assert entry.used == entry.fired == 0 and entry.edge_prev == (False,)
    assert entry.tiers == s.tiers != p.s0.tiers
    assert knowledge_set(idx, entry) == {"KN_b"} and entry.seen_knowledge == s.knowledge
    assert entry.progress == (2,) and entry.flags == (False, True)
    assert entry.items == (2, 1, 0) and entry.export_bank == (0, 2)
    assert [interp.resolve_text(sc, ref) for ref in interp.render_turn(sc, idx, s, r)] == [
        "结果文本。",
        "抵达",
        "灯亮",
    ]

    ref = interp.step(sc, idx, s, "AC_i__leave", p.oracle, _projection=False)
    assert ref.state == h.with_state(
        s, scene="SC_c", return_scene=None, step=0, visited=entry.visited, edge_prev=(False,)
    )
    assert ref.log == r.log
    assert interp.successors(sc, idx, s, "AC_i__leave", _projection=False)[0].result == ref
    last = interp.step(sc, idx, entry, C, p.oracle).state
    history = interp.step(sc, idx, ref.state, C, p.oracle, _projection=False).state
    assert last.progress == (1,) and last.flags == (False, False)
    assert last.items == (0, 1, 0) and last.export_bank == (1, 2)
    assert is_visited(idx, last, "SC_d") and last.visited == history.visited
    for item in idx.exportable_item_ids:
        assert get_export_bank(idx, last, item) == get_item(idx, history, item)
    assert history.export_bank == (0, 0) and history.seen_knowledge == last.seen_knowledge


def test_current_act_clock_conditions_tick_events_and_clamping() -> None:
    d = h.base()
    act = d["structure"]["acts"][1]
    act["time"] = {"steps_per_tick": 2, "ticks": 2}
    act["clock"]["ticks"] = act["clock"]["ticks"][:2]
    cond = CondClockCmp(op="clock_cmp", cmp="eq", value=2)
    h.add_actions(d, "SC_a", h.action(A, effects=[h.e_advance()]))
    h.add_actions(d, "SC_c", h.action("AC_c__wait", time=5))
    h.add_events(
        d,
        h.tick_event("EV_one"),
        h.tick_event("EV_two"),
        h.event("EV_done", act="AT_two", when=cond.model_dump()),
    )
    h.set_tick(d, 1, "EV_one")
    h.set_tick(d, 1, "EV_two", act=1)
    p = h.play(d, A)
    r = interp.step(p.sc, p.idx, p.s, "AC_c__wait", p.oracle)
    assert r.log.ticks_crossed == [1, 2] and r.log.events_fired == ["EV_two", "EV_done"]
    assert r.state.step == 5 and completed_ticks(p.idx, r.state) == 2
    assert interp.eval_condition(p.sc, p.idx, r.state, cond)
    assert not interp.eval_condition(p.sc, p.idx, h.with_state(p.s0, step=5), cond)


@pytest.mark.parametrize(
    ("act", "entry"),
    [("AT_three", "SC_d"), ("AT_one", "SC_a"), ("AT_two", "SC_b"), ("AT_unknown", "SC_c")],
)
def test_invalid_advance(act: str, entry: str) -> None:
    d = h.base()
    h.add_actions(d, "SC_a", h.action(A, effects=[h.e_advance(act, entry)]))
    f = h.fault_of(d, A)
    assert f.code == F_ACT_ADVANCE and {act, entry, A} <= set(f.refs)


@pytest.mark.parametrize(
    ("source", "target", "code"),
    [("SC_a", "AT_two", F_ACT_SCOPE), ("SC_c", "AT_one", F_ACT_BACKWARD)],
)
def test_interrupt_scope(source: str, target: str, code: str) -> None:
    d = h.base()
    h.scene_of(d, "SC_i")["act"] = target
    aid = A if source == "SC_a" else C
    h.add_actions(d, source, h.action(aid, effects=[h.e_enter("SC_i")]))
    assert h.fault_of(d, aid, mutate=h.at_scene(source)).code == code
