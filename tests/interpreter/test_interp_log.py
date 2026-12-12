"""StepLog 字段（任务书验收标准 3）。"""

from __future__ import annotations

import interp_helpers as h

from aimud.contracts.enums import Direction, Outcome
from aimud.contracts.text import TextRef, text_slot_id

A = "AC_a__x"


def with_action(**kw: object) -> h.D:
    d = h.base()
    h.add_actions(d, "SC_a", h.action(A, **kw))  # type: ignore[arg-type]
    return d


def test_action_changed_false_for_noop() -> None:
    assert h.play(with_action(), A).log.action_changed is False


def test_action_changed_true_for_each_variable_kind() -> None:
    for eff in (
        h.e_grant("KN_a"),
        h.e_add_prog("PG_main", 1),
        h.e_give("IT_key"),
        h.e_flag("FL_rev", True),
    ):
        assert h.play(with_action(effects=[eff]), A).log.action_changed is True


def test_action_changed_true_for_pure_tag_change() -> None:
    p = h.play(with_action(cost=["CS_a"]), A, h.ScriptedOracle(default_cost=1))
    assert p.log.action_changed is True
    assert p.s.knowledge == 0 and p.s.progress == p.s0.progress


def test_action_changed_false_when_tag_answer_is_zero_or_saturated() -> None:
    assert h.play(with_action(cost=["CS_a"]), A).log.action_changed is False
    p = h.play(with_action(cost=["CS_s"]), A, h.ScriptedOracle(default_cost=1))
    assert p.log.action_changed is False


def test_action_changed_ignores_scene_change_and_event_changes() -> None:
    assert h.play(with_action(effects=[h.e_move("SC_b")]), A).log.action_changed is False
    d = with_action(time=3)
    h.add_events(d, h.tick_event("EV_t1", effects=[h.e_grant("KN_a")]))
    h.set_tick(d, 1, "EV_t1")
    p = h.play(d, A)
    assert p.log.action_changed is False
    assert p.s.knowledge != 0


def test_knowledge_fields_exclude_event_grants() -> None:
    d = with_action(time=3, effects=[h.e_grant("KN_a")])
    h.add_events(
        d,
        h.tick_event("EV_t1", effects=[h.e_grant("KN_b")]),
        h.event("EV_c", when=h.c_has("KN_b"), effects=[h.e_grant("KN_c")]),
    )
    h.set_tick(d, 1, "EV_t1")
    p = h.play(d, A, mutate=lambda sc, idx, s: s)
    m = lambda *ks: h.mask(p.idx, *ks)  # noqa: E731
    assert p.log.knowledge_before_action == 0
    assert p.log.knowledge_after_action == m("KN_a")
    assert p.log.events_fired == ["EV_t1", "EV_c"]
    assert p.log.event_knowledge_before == [m("KN_a"), m("KN_a", "KN_b")]
    assert p.log.event_knowledge_after == [m("KN_a", "KN_b"), m("KN_a", "KN_b", "KN_c")]
    assert p.s.knowledge == m("KN_a", "KN_b", "KN_c")


def test_knowledge_before_uses_prior_state() -> None:
    d = with_action(effects=[h.e_grant("KN_b")])
    p = h.play(d, A, mutate=lambda sc, idx, s: h.with_state(s, knowledge=h.mask(idx, "KN_a")))
    assert p.log.knowledge_before_action == h.mask(p.idx, "KN_a")
    assert p.log.knowledge_after_action == h.mask(p.idx, "KN_a", "KN_b")


def test_tier_crossings_including_unbound_and_event_tags() -> None:
    d = with_action(time=3, cost=["CS_a", "CS_a"], disp=[("DP_a", "down")])
    h.add_events(d, h.tick_event("EV_t1", cost=["CS_a"]))
    h.set_tick(d, 1, "EV_t1")
    p = h.play(d, A, h.ScriptedOracle(default_cost=1, default_disp=1))
    # CS_a: 0->1（绑定 EV_a_up1）、1->2（无绑定）；DP_a: 2->1；事件 tags：CS_a 已 2 档，饱和
    assert p.log.tier_crossings == [
        ("CS_a", 1, Direction.up),
        ("CS_a", 2, Direction.up),
        ("DP_a", 1, Direction.down),
    ]
    assert p.log.events_fired == ["EV_a_up1", "EV_dp_dn1", "EV_t1"]


def test_ticks_crossed_field() -> None:
    d = with_action(time=6)
    p = h.play(d, A)
    assert p.log.ticks_crossed == [1, 2]


def test_entered_new_scene_field() -> None:
    assert h.play(with_action(effects=[h.e_move("SC_b")]), A).log.entered_new_scene is True
    assert h.play(with_action(), A).log.entered_new_scene is False


def test_rendered_field_order() -> None:
    d = with_action(time=3, check=["success", "failure"])
    h.add_events(d, h.tick_event("EV_t1"), h.tick_event("EV_t2"))
    h.set_tick(d, 1, "EV_t1", "EV_t2")
    p = h.play(d, A, h.ScriptedOracle({A: Outcome.success}))
    assert p.log.rendered == [
        TextRef(slot=text_slot_id("outcome", A, Outcome.success), variant_index=0),
        TextRef(slot="EV_t1/text", variant_index=0),
        TextRef(slot="EV_t2/text", variant_index=0),
    ]


def test_log_scene_and_action_fields() -> None:
    p = h.play(with_action(effects=[h.e_move("SC_b")]), A)
    assert p.log.action == A
    assert (p.log.scene_before, p.log.scene_after) == ("SC_a", "SC_b")
    assert p.log.ended is None
