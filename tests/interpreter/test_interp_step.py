"""C0 11.1 step 的 8 个步骤逐步测试，以及 initial_state。"""

from __future__ import annotations

import interp_helpers as h
import pytest

import aimud.interpreter as interp
from aimud.contracts.enums import CostClass, Direction, DispClass, Outcome
from aimud.contracts.interpreter_api import IllegalAction, ScenarioFault
from aimud.contracts.issues import F_CASCADE_DEPTH
from aimud.contracts.oracle import AppliedModifier, CheckQuery, CostQuery, DispositionQuery
from aimud.contracts.state import get_progress, is_used, is_visited, logical_key
from aimud.contracts.text import text_slot_id

A = "AC_a__x"


def with_action(**kw: object) -> h.D:
    d = h.base()
    h.add_actions(d, "SC_a", h.action(A, **kw))  # type: ignore[arg-type]
    return d


def keys(o: h.ScriptedOracle) -> list[str]:
    return [type(q).__name__ for q in o.queries]


# ------------------------------------------------------------ initial_state


def test_initial_state_fields() -> None:
    d = with_action()
    h.add_events(d, h.event("EV_e", when=h.c_prog("PG_main", "ge", 1), mode="on_edge"))
    sc, idx = h.build(d)
    s = interp.initial_state(sc, idx)
    assert (s.scene, s.return_scene, s.step, s.ended) == ("SC_a", None, 0, None)
    assert s.knowledge == 0 and s.used == 0 and s.fired == 0
    assert s.progress == (0,) and s.items == (0,) and s.flags == (False, False)
    assert s.tiers == (0, 1, 2)
    assert s.edge_prev == (False,)
    assert is_visited(idx, s, "SC_a") and not is_visited(idx, s, "SC_b")


# ------------------------------------------------------------ 步骤 1


def test_illegal_ended() -> None:
    sc, idx = h.build(with_action())
    s = h.with_state(interp.initial_state(sc, idx), ended="ED_fail")
    o = h.ScriptedOracle()
    with pytest.raises(IllegalAction):
        interp.step(sc, idx, s, A, o)
    assert o.queries == []


def test_illegal_wrong_scene() -> None:
    d = with_action()
    h.add_actions(d, "SC_b", h.action("AC_b__y"))
    sc, idx = h.build(d)
    with pytest.raises(IllegalAction):
        interp.step(sc, idx, interp.initial_state(sc, idx), "AC_b__y", h.ScriptedOracle())


def test_illegal_unknown_id() -> None:
    sc, idx = h.build(with_action())
    with pytest.raises(IllegalAction):
        interp.step(sc, idx, interp.initial_state(sc, idx), "AC_a__nope", h.ScriptedOracle())


def test_illegal_not_visible() -> None:
    sc, idx = h.build(with_action(visible=h.c_has("KN_a")))
    with pytest.raises(IllegalAction):
        interp.step(sc, idx, interp.initial_state(sc, idx), A, h.ScriptedOracle())


def test_illegal_not_enabled_then_legal_after_knowledge() -> None:
    sc, idx = h.build(with_action(enabled=h.c_has("KN_a")))
    s0 = interp.initial_state(sc, idx)
    with pytest.raises(IllegalAction):
        interp.step(sc, idx, s0, A, h.ScriptedOracle())
    s1 = h.with_state(s0, knowledge=h.mask(idx, "KN_a"))
    assert interp.step(sc, idx, s1, A, h.ScriptedOracle()).state.step == 1


def test_illegal_once_already_used() -> None:
    sc, idx = h.build(with_action(once=True))
    s0 = interp.initial_state(sc, idx)
    s1 = interp.step(sc, idx, s0, A, h.ScriptedOracle()).state
    with pytest.raises(IllegalAction):
        interp.step(sc, idx, s1, A, h.ScriptedOracle())


# ------------------------------------------------------------ 步骤 2


def test_once_marks_used_repeatable_does_not() -> None:
    p = h.play(with_action(once=True), A)
    assert is_used(p.idx, p.s, A)
    assert not is_used(p.idx, p.s0, A)
    p = h.play(with_action(), A)
    assert p.s.used == 0


# ------------------------------------------------------------ 步骤 3


def test_no_check_no_query() -> None:
    p = h.play(with_action(), A)
    assert p.oracle.queries == []
    assert p.log.outcome == Outcome.success and p.log.trace == ()


def test_check_query_contents_and_outcome_blocks() -> None:
    d = with_action(
        check=["success", "failure", "partial"],
        outcomes={"failure": h.block(effects=[h.e_grant("KN_b")])},
    )
    o = h.ScriptedOracle({A: Outcome.failure})
    p = h.play(d, A, o)
    (q,) = o.queries
    assert isinstance(q, CheckQuery)
    assert q.tag == "RQ_perception" and q.source == A
    assert q.allowed == (Outcome.success, Outcome.failure, Outcome.partial)
    assert q.actor.tiers == p.s0.tiers
    assert p.log.outcome == Outcome.failure
    assert p.s.knowledge == h.mask(p.idx, "KN_b")
    assert p.log.trace == ((f"check:{A}", Outcome.failure),)


# ------------------------------------------------------------ 步骤 4


def end_early_setup() -> h.D:
    d = with_action(
        effects=[h.e_grant("KN_a"), h.e_end("ED_true")],
        time=3,
        check=["success"],
    )
    h.add_events(d, h.tick_event("EV_t1", effects=[h.e_grant("KN_c")], cost=["CS_a"]))
    h.set_tick(d, 1, "EV_t1")
    h.add_events(d, h.event("EV_cond", when=h.c_has("KN_a"), effects=[h.e_grant("KN_b")]))
    return d


def test_end_scenario_in_action_counts_time_and_skips_rest() -> None:
    p = h.play(end_early_setup(), A)
    assert p.s.ended == "ED_true"
    assert p.s.step == 3  # time_cost 已计入
    assert keys(p.oracle) == ["CheckQuery"]  # tags 不处理
    assert p.s.tiers == p.s0.tiers
    assert p.log.events_fired == [] and p.s.fired == 0
    assert p.s.knowledge == h.mask(p.idx, "KN_a")  # 格事件 / 条件事件没执行
    assert p.log.ticks_crossed == []
    assert p.log.tier_crossings == []


def test_end_scenario_steplog_complete() -> None:
    p = h.play(end_early_setup(), A)
    lg = p.log
    assert lg.action == A and lg.outcome == Outcome.success
    assert lg.trace == ((f"check:{A}", Outcome.success),)
    assert lg.scene_before == lg.scene_after == "SC_a"
    assert lg.entered_new_scene is False
    assert lg.ended == "ED_true"
    assert lg.terminated_by == A and lg.act_advanced is None
    assert lg.rendered == [
        interp_ref(A, Outcome.success),
    ]
    assert lg.action_changed is True
    assert lg.knowledge_before_action == 0
    assert lg.knowledge_after_action == h.mask(p.idx, "KN_a")
    assert lg.event_knowledge_before == [] and lg.event_knowledge_after == []


def interp_ref(aid: str, o: Outcome, idx: int = 0) -> object:
    from aimud.contracts.text import TextRef

    return TextRef(slot=text_slot_id("outcome", aid, o), variant_index=idx)


# ------------------------------------------------------------ 步骤 5


def test_saturated_tier_still_asks_oracle() -> None:
    o = h.ScriptedOracle(default_cost=1)
    p = h.play(with_action(cost=["CS_s"]), A, o)
    (q,) = o.queries
    assert isinstance(q, CostQuery) and q.var == "CS_s" and q.source == A
    assert q.cost_class == CostClass.CC_body and q.saturated
    assert p.s.tiers[h.tier_pos(p.idx, "CS_s")] == 1  # 截断
    assert p.log.tier_crossings == []  # 截断不产生跨档
    assert p.log.trace == ((f"cost:CS_s@{A}", 1),)


def test_second_tag_sees_live_tiers() -> None:
    o = h.ScriptedOracle(default_cost=1)
    p = h.play(with_action(cost=["CS_a", "CS_a"]), A, o)
    pos = h.tier_pos(p.idx, "CS_a")
    q1, q2 = o.queries
    assert q1.actor.tiers[pos] == 0
    assert q2.actor.tiers[pos] == 1
    assert isinstance(q1, CostQuery) and q1.cost_class == CostClass.CC_mind and not q1.saturated
    assert p.s.tiers[pos] == 2


def test_cost_before_disposition_and_live_tiers_across() -> None:
    o = h.ScriptedOracle(default_cost=1, default_disp=1)
    p = h.play(with_action(cost=["CS_a"], disp=[("DP_a", "up")]), A, o)
    q1, q2 = o.queries
    assert isinstance(q1, CostQuery) and isinstance(q2, DispositionQuery)
    assert q2.actor.tiers[h.tier_pos(p.idx, "CS_a")] == 1  # cost 已应用
    assert q2.direction == Direction.up
    assert [k for k, _ in p.log.trace] == [f"cost:CS_a@{A}", f"disp:DP_a@{A}"]


@pytest.mark.parametrize(("direction", "level"), [("up", 3), ("down", 1)])
@pytest.mark.parametrize("polarity", ["positive_up", "negative_up"])
def test_disposition_query_uses_polarity_and_live_saturation(
    direction: str, level: int, polarity: str
) -> None:
    d = with_action(time=3, disp=[("DP_a", direction)])
    d["qualities"]["tiered"][2].update(polarity=polarity, initial=level)
    h.add_events(d, h.tick_event("EV_again", disp=[("DP_a", direction)]))
    h.set_tick(d, 1, "EV_again")
    o = h.ScriptedOracle(default_disp=1)
    h.play(d, A, o)
    first, second = o.of_type(DispositionQuery)
    assert (first.source, second.source) == (A, "EV_again")
    assert not first.saturated and second.saturated
    assert first.disp_class == second.disp_class == DispClass.DC_folk
    expected = (direction, polarity) in {("up", "positive_up"), ("down", "negative_up")}
    assert first.beneficial == second.beneficial == expected


def test_modifiers_drained_once_on_success_fault_and_no_query() -> None:
    class RecordingOracle(h.ScriptedOracle):
        def __init__(self) -> None:
            super().__init__()
            self.calls = 0
            self.pending: list[AppliedModifier] = []

        def cost(self, q: CostQuery) -> int:
            self.pending.append(
                AppliedModifier("item", 0, f"cost:{q.var}@{q.source}", len(self.pending), 1, None)
            )
            return 0

        def applied(self) -> tuple[AppliedModifier, ...]:
            self.calls += 1
            result = tuple(self.pending)
            self.pending.clear()
            return result

    d = with_action(cost=["CS_a", "CS_a"])
    h.add_actions(d, "SC_a", h.action("AC_a__bad", time=3, cost=["CS_a"]), h.display("AC_a__look"))
    h.add_events(d, h.tick_event("EV_bad", effects=[h.e_take("IT_key")]))
    h.set_tick(d, 1, "EV_bad")
    sc, idx = h.build(d)
    s = interp.initial_state(sc, idx)
    o = RecordingOracle()
    result = interp.step(sc, idx, s, A, o)
    assert o.calls == 1
    assert result.log.modifiers_applied == [
        AppliedModifier("item", 0, f"cost:CS_a@{A}", n, 1, None) for n in (0, 1)
    ]
    with pytest.raises(ScenarioFault):
        interp.step(sc, idx, s, "AC_a__bad", o)
    assert o.calls == 2 and not o.pending
    assert interp.step(sc, idx, s, "AC_a__look", o).log.modifiers_applied == []
    assert o.calls == 3


def test_check_asked_before_tags() -> None:
    o = h.ScriptedOracle()
    h.play(with_action(check=["success"], cost=["CS_a"]), A, o)
    assert keys(o) == ["CheckQuery", "CostQuery"]


def test_truncation_no_crossing_at_top_and_bottom() -> None:
    o = h.ScriptedOracle(default_cost=1, default_disp=1)
    d = with_action(cost=["CS_a"], disp=[("DP_a", "up")])
    p = h.play(d, A, o, mutate=lambda sc, idx, s: h.set_tiers(idx, s, CS_a=2, DP_a=4))
    assert p.s.tiers[h.tier_pos(p.idx, "CS_a")] == 2
    assert p.s.tiers[h.tier_pos(p.idx, "DP_a")] == 4
    assert p.log.tier_crossings == [] and p.log.events_fired == []
    d = with_action(disp=[("DP_a", "down")])
    p = h.play(
        d,
        A,
        h.ScriptedOracle(default_disp=1),
        mutate=lambda sc, idx, s: h.set_tiers(idx, s, DP_a=0),
    )
    assert p.s.tiers[h.tier_pos(p.idx, "DP_a")] == 0
    assert p.log.tier_crossings == []


def test_disposition_down_and_zero() -> None:
    d = with_action(disp=[("DP_a", "down")])
    p = h.play(d, A, h.ScriptedOracle(default_disp=1))
    assert p.s.tiers[h.tier_pos(p.idx, "DP_a")] == 1
    assert p.log.tier_crossings == [("DP_a", 1, Direction.down)]
    assert p.log.events_fired == ["EV_dp_dn1"]
    p = h.play(d, A, h.ScriptedOracle(default_disp=0))
    assert p.s.tiers == p.s0.tiers and p.log.tier_crossings == []


# ------------------------------------------------------------ 步骤 6


def multi_tick() -> h.D:
    d = with_action(time=7)
    h.add_events(
        d,
        h.tick_event("EV_t1a"),
        h.tick_event("EV_t1b"),
        h.tick_event("EV_t2"),
    )
    h.set_tick(d, 1, "EV_t1a", "EV_t1b")
    h.set_tick(d, 2, "EV_t2")
    return d


def test_multiple_ticks_in_one_step() -> None:
    p = h.play(multi_tick(), A)
    assert p.s.step == 7
    assert p.log.ticks_crossed == [1, 2]
    assert p.log.events_fired == ["EV_t1a", "EV_t1b", "EV_t2"]  # 格序号、格内列表序


def test_no_tick_crossed() -> None:
    p = h.play(with_action(time=2), A)
    assert p.log.ticks_crossed == [] and p.s.step == 2


def test_ticks_clamped_at_end_of_clock() -> None:
    d = with_action(time=3)
    sc, idx = h.build(d)
    s = h.with_state(interp.initial_state(sc, idx), step=12)  # 已在时钟终点
    r = interp.step(sc, idx, s, A, h.ScriptedOracle())
    assert r.log.ticks_crossed == [] and r.state.step == 15
    s = h.with_state(s, step=11)
    r = interp.step(sc, idx, s, A, h.ScriptedOracle())
    assert r.log.ticks_crossed == [4]


def test_display_action_no_time() -> None:
    d = h.base()
    h.add_actions(d, "SC_a", h.display(A))
    p = h.play(d, A)
    assert p.s.step == 0 and p.log.ticks_crossed == []


# ------------------------------------------------------------ 步骤 7


def test_cross_events_before_tick_events_before_scan() -> None:
    d = with_action(time=3, cost=["CS_a"], effects=[h.e_grant("KN_a")])
    h.add_events(d, h.tick_event("EV_t1"), h.event("EV_cond", when=h.c_has("KN_a")))
    h.set_tick(d, 1, "EV_t1")
    p = h.play(d, A, h.ScriptedOracle(default_cost=1))
    assert p.log.events_fired == ["EV_a_up1", "EV_t1", "EV_cond"]


def test_tier_cross_event_up_order_by_production() -> None:
    d = with_action(disp=[("DP_a", "up"), ("DP_a", "up")])
    p = h.play(d, A, h.ScriptedOracle(default_disp=1))
    assert p.log.tier_crossings == [("DP_a", 3, Direction.up), ("DP_a", 4, Direction.up)]
    assert p.log.events_fired == ["EV_dp_up3", "EV_dp_up4"]


def test_tier_cross_event_down_high_to_low() -> None:
    d = with_action(disp=[("DP_a", "down"), ("DP_a", "down")])
    p = h.play(
        d,
        A,
        h.ScriptedOracle(default_disp=1),
        mutate=lambda sc, idx, s: h.set_tiers(idx, s, DP_a=3),
    )
    assert p.log.tier_crossings == [("DP_a", 2, Direction.down), ("DP_a", 1, Direction.down)]
    assert p.log.events_fired == ["EV_dp_dn2", "EV_dp_dn1"]


def test_cross_without_bound_event_still_logged() -> None:
    d = with_action(cost=["CS_a"])
    p = h.play(
        d,
        A,
        h.ScriptedOracle(default_cost=1),
        mutate=lambda sc, idx, s: h.set_tiers(idx, s, CS_a=1),
    )
    assert p.log.tier_crossings == [("CS_a", 2, Direction.up)]
    assert p.log.events_fired == []


def test_event_tags_new_crossing_enqueued_at_next_depth() -> None:
    d = with_action(time=3)
    h.add_events(d, h.tick_event("EV_t1", cost=["CS_a"]))
    h.set_tick(d, 1, "EV_t1")
    p = h.play(d, A, h.ScriptedOracle(default_cost=1))
    assert p.log.events_fired == ["EV_t1", "EV_a_up1"]
    assert p.log.tier_crossings == [("CS_a", 1, Direction.up)]
    assert p.log.trace == (("cost:CS_a@EV_t1", 1),)


def test_dedup_pending_before_depth_check() -> None:
    d = with_action(effects=[h.e_grant("KN_a")])
    h.add_events(
        d,
        h.event("EV_e1", when=h.c_has("KN_a"), effects=[h.e_grant("KN_b")]),
        h.event("EV_e2", when=h.c_has("KN_b"), effects=[h.e_grant("KN_c")]),
        h.event("EV_e3", when=h.c_has("KN_c"), effects=[h.e_set_prog("PG_main", 1)]),
        h.event("EV_x", when=h.c_has("KN_c")),
    )
    p = h.play(d, A)  # EV_x 在深度 3 与 EV_e3 同时入队；EV_e3 的 scan(4) 再次请求它：应被去重
    assert p.log.events_fired == ["EV_e1", "EV_e2", "EV_e3", "EV_x"]


def test_dedup_executed_before_depth_check() -> None:
    d = with_action(effects=[h.e_grant("KN_a"), h.e_flag("FL_rev", True)])
    h.add_events(
        d,
        h.event(
            "EV_y",
            when=h.c_flag("FL_rev", True),
            mode="on_edge",
            effects=[h.e_flag("FL_rev", False), h.e_add_prog("PG_main", 1)],
        ),
        h.event("EV_a", when=h.c_prog("PG_main", "ge", 1), effects=[h.e_add_prog("PG_main", 1)]),
        h.event("EV_b", when=h.c_prog("PG_main", "ge", 2), effects=[h.e_flag("FL_rev", True)]),
    )
    p = h.play(d, A)
    # EV_b（深度 3）使 EV_y 条件由假变真，scan(4) 再次请求已执行的 EV_y：被去重而非 F_CASCADE_DEPTH
    assert p.log.events_fired == ["EV_y", "EV_a", "EV_b"]
    assert p.s.edge_prev == (True,)


def test_cascade_depth_exceeded() -> None:
    d = with_action(effects=[h.e_grant("KN_a")])
    h.add_events(
        d,
        h.event("EV_e1", when=h.c_has("KN_a"), effects=[h.e_grant("KN_b")]),
        h.event("EV_e2", when=h.c_has("KN_b"), effects=[h.e_grant("KN_c")]),
        h.event("EV_e3", when=h.c_has("KN_c"), effects=[h.e_flag("FL_rev", True)]),
        h.event("EV_e4", when=h.c_flag("FL_rev", True)),
    )
    f = h.fault_of(d, A)
    assert f.code == F_CASCADE_DEPTH


def skip_setup() -> h.D:
    d = with_action(effects=[h.e_grant("KN_a")])
    h.add_events(
        d,
        h.event("EV_p", when=h.c_has("KN_a"), effects=[h.e_flag("FL_rev", True)]),
        h.event(
            "EV_q",
            when=h.c_all(h.c_has("KN_a"), h.c_flag("FL_rev", False)),
            effects=[h.e_grant("KN_b")],
        ),
    )
    h.add_actions(d, "SC_a", h.action("AC_a__reset", effects=[h.e_flag("FL_rev", False)]))
    return d


def test_dequeue_condition_false_skips_without_fired() -> None:
    p = h.play(skip_setup(), A)
    assert p.log.events_fired == ["EV_p"]
    assert p.log.rendered == [
        interp_ref(A, Outcome.success),
        __import__("aimud.contracts.text", fromlist=["TextRef"]).TextRef(
            slot="EV_p/text", variant_index=0
        ),
    ]
    assert len(p.log.event_knowledge_before) == len(p.log.event_knowledge_after) == 1
    assert p.s.knowledge == h.mask(p.idx, "KN_a")  # EV_q 的效果未发生
    # 未记 fired：EV_p 是 once（第 0 位），EV_q 是第 1 位
    assert p.s.fired == 1 << p.idx.pos("EV_p")
    # 之后条件再次成立时仍可触发
    r = interp.step(p.sc, p.idx, p.s, "AC_a__reset", h.ScriptedOracle())
    assert r.log.events_fired == ["EV_q"]


def test_on_edge_retriggers_only_on_false_to_true() -> None:
    d = h.base()
    h.add_actions(
        d,
        "SC_a",
        h.action("AC_a__on", effects=[h.e_flag("FL_rev", True)]),
        h.action("AC_a__off", effects=[h.e_flag("FL_rev", False)]),
        h.action(A),
    )
    h.add_events(
        d,
        h.event(
            "EV_edge",
            when=h.c_flag("FL_rev", True),
            mode="on_edge",
            effects=[h.e_add_prog("PG_main", 1)],
        ),
    )
    sc, idx = h.build(d)
    s = interp.initial_state(sc, idx)
    o = h.ScriptedOracle()
    assert s.edge_prev == (False,)

    def go(a: str) -> object:
        nonlocal s
        r = interp.step(sc, idx, s, a, o)
        s = r.state
        return r

    r = go("AC_a__on")
    assert r.log.events_fired == ["EV_edge"]  # type: ignore[attr-defined]
    assert s.edge_prev == (True,) and get_progress(idx, s, "PG_main") == 1
    r = go(A)  # 条件仍真：不再触发
    assert r.log.events_fired == []  # type: ignore[attr-defined]
    assert s.edge_prev == (True,)
    go("AC_a__off")  # 由真变假：edge_prev 更新，不触发
    assert s.edge_prev == (False,) and get_progress(idx, s, "PG_main") == 1
    r = go("AC_a__on")  # 假→真：再次触发
    assert r.log.events_fired == ["EV_edge"]  # type: ignore[attr-defined]
    assert get_progress(idx, s, "PG_main") == 2
    assert s.fired == 0  # on_edge 不进 fired


def test_event_end_scenario_stops_queue() -> None:
    d = with_action(time=3)
    h.add_events(
        d,
        h.tick_event("EV_t1a", effects=[h.e_end("ED_fail")]),
        h.tick_event("EV_t1b", effects=[h.e_grant("KN_c")], cost=["CS_a"]),
        h.event("EV_cond", when=h.c_prog("PG_main", "ge", 0)),
    )
    h.set_tick(d, 1, "EV_t1a", "EV_t1b")
    p = h.play(d, A)
    assert p.s.ended == "ED_fail" and p.s.step == 3
    assert p.log.events_fired == ["EV_t1a"]
    assert p.s.knowledge == 0
    assert p.oracle.queries == []  # 后续事件的 tags 不处理
    assert p.log.terminated_by == "EV_t1a" and p.log.act_advanced is None
    assert len(p.log.event_knowledge_before) == len(p.log.event_knowledge_after) == 1
    assert p.log.ticks_crossed == [1]


# ------------------------------------------------------------ 步骤 8


def visit_dict() -> h.D:
    d = h.base()
    h.add_actions(
        d,
        "SC_a",
        h.action("AC_a__go", effects=[h.e_move("SC_b")]),
        h.action("AC_a__in", effects=[h.e_enter("SC_i")]),
        h.action("AC_a__inout", effects=[h.e_enter("SC_i"), h.e_exit()]),
        h.action(A),
    )
    h.add_actions(d, "SC_i", h.action("AC_i__out", effects=[h.e_exit()]))
    h.add_actions(d, "SC_b", h.action("AC_b__home", effects=[h.e_move("SC_a")]))
    return d


def test_visited_and_entered_new_scene() -> None:
    sc, idx = h.build(visit_dict())
    o = h.ScriptedOracle()
    s0 = interp.initial_state(sc, idx)
    r = interp.step(sc, idx, s0, A, o)
    assert r.log.entered_new_scene is False and r.state.visited == s0.visited
    r = interp.step(sc, idx, s0, "AC_a__go", o)
    assert r.log.entered_new_scene is True
    assert r.log.scene_before == "SC_a" and r.log.scene_after == "SC_b"
    assert is_visited(idx, r.state, "SC_b") and is_visited(idx, r.state, "SC_a")
    back = interp.step(sc, idx, r.state, "AC_b__home", o)  # 回到已访问场景：仍算进入
    assert back.log.entered_new_scene is True and back.state.visited == r.state.visited


def test_visited_through_interrupt_enter_and_exit() -> None:
    sc, idx = h.build(visit_dict())
    o = h.ScriptedOracle()
    s0 = interp.initial_state(sc, idx)
    r = interp.step(sc, idx, s0, "AC_a__in", o)
    assert r.log.entered_new_scene and is_visited(idx, r.state, "SC_i")
    out = interp.step(sc, idx, r.state, "AC_i__out", o)
    assert out.log.entered_new_scene and out.state.scene == "SC_a"


def test_enter_and_exit_same_step_is_not_new_scene() -> None:
    sc, idx = h.build(visit_dict())
    s0 = interp.initial_state(sc, idx)
    r = interp.step(sc, idx, s0, "AC_a__inout", h.ScriptedOracle())
    assert r.log.entered_new_scene is False
    assert not is_visited(idx, r.state, "SC_i")


def test_step_does_not_mutate_input_and_is_deterministic() -> None:
    sc, idx = h.build(visit_dict())
    s0 = interp.initial_state(sc, idx)
    before = logical_key(s0)
    a = interp.step(sc, idx, s0, "AC_a__go", h.ScriptedOracle())
    b = interp.step(sc, idx, s0, "AC_a__go", h.ScriptedOracle())
    assert logical_key(s0) == before
    assert a == b
