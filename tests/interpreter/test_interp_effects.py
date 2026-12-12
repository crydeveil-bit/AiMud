"""C0 第 6 节：每个效果原语的正常语义与每个运行时故障码。"""

from __future__ import annotations

import interp_helpers as h
import pytest

from aimud.contracts.enums import Outcome
from aimud.contracts.issues import (
    F_ACT_BACKWARD,
    F_CASCADE_DEPTH,
    F_FLAG_IRREVERSIBLE,
    F_ITEM_RANGE,
    F_MOVE_TO_INTERRUPT,
    F_NESTED_INTERRUPT,
    F_NOT_IN_INTERRUPT,
    F_NOT_INTERRUPT,
    F_ORACLE_CONTRACT,
    F_PROGRESS_RANGE,
)
from aimud.contracts.state import get_flag, get_item, get_progress, has_knowledge

A = "AC_a__x"
HINT = "把后一个打断改为在打断结束后由条件事件触发，或合并两个打断。"


def one(*effects: h.D, scene: str = "SC_a", **kw: object) -> h.D:
    d = h.base()
    h.add_actions(
        d, scene, h.action(A if scene == "SC_a" else f"AC_{scene[3:]}__x", effects=effects, **kw)
    )  # type: ignore[arg-type]
    return d


# ------------------------------------------------------------ 正常语义


def test_set_progress() -> None:
    p = h.play(one(h.e_set_prog("PG_main", 2)), A)
    assert get_progress(p.idx, p.s, "PG_main") == 2
    assert get_progress(p.idx, p.s0, "PG_main") == 0  # 入参不被修改


def test_add_progress_positive_and_negative() -> None:
    p = h.play(one(h.e_add_prog("PG_main", 3), h.e_add_prog("PG_main", -1)), A)
    assert get_progress(p.idx, p.s, "PG_main") == 2


def test_grant_knowledge_and_idempotent() -> None:
    p = h.play(one(h.e_grant("KN_a"), h.e_grant("KN_a")), A)
    assert has_knowledge(p.idx, p.s, "KN_a")
    assert p.s.knowledge == h.mask(p.idx, "KN_a")
    assert not has_knowledge(p.idx, p.s, "KN_b")


def test_give_and_take_item() -> None:
    p = h.play(one(h.e_give("IT_key", 2), h.e_take("IT_key", 1)), A)
    assert get_item(p.idx, p.s, "IT_key") == 1


def test_set_flag_both_directions_reversible() -> None:
    p = h.play(one(h.e_flag("FL_rev", True), h.e_flag("FL_rev", False)), A)
    assert get_flag(p.idx, p.s, "FL_rev") is False
    p = h.play(one(h.e_flag("FL_rev", True)), A)
    assert get_flag(p.idx, p.s, "FL_rev") is True


def test_set_flag_irreversible_legal_cases() -> None:
    # false -> true
    p = h.play(one(h.e_flag("FL_irr", True)), A)
    assert get_flag(p.idx, p.s, "FL_irr") is True
    # true -> true 合法
    p = h.play(one(h.e_flag("FL_irr", True), h.e_flag("FL_irr", True)), A)
    assert get_flag(p.idx, p.s, "FL_irr") is True
    # false -> false 合法
    p = h.play(one(h.e_flag("FL_irr", False)), A)
    assert get_flag(p.idx, p.s, "FL_irr") is False


def test_move_to_switches_scene() -> None:
    p = h.play(one(h.e_move("SC_b")), A)
    assert p.s.scene == "SC_b" and p.s.return_scene is None


def test_move_to_forward_act_ok() -> None:
    p = h.play(one(h.e_move("SC_c")), A)
    assert p.s.scene == "SC_c"


def test_move_to_from_interrupt_clears_return_scene() -> None:
    d = h.base()
    h.add_actions(d, "SC_i", h.action("AC_i__leave", effects=[h.e_move("SC_b")]))
    p = h.play(d, "AC_i__leave", mutate=h.in_interrupt("SC_i", "SC_a"))
    assert p.s.scene == "SC_b"
    assert p.s.return_scene is None


def test_enter_interrupt_sets_return_scene() -> None:
    p = h.play(one(h.e_enter("SC_i")), A)
    assert p.s.scene == "SC_i" and p.s.return_scene == "SC_a"


def test_exit_interrupt_returns_to_return_scene() -> None:
    d = h.base()
    h.add_actions(d, "SC_i", h.action("AC_i__out", effects=[h.e_exit()]))
    p = h.play(d, "AC_i__out", mutate=h.in_interrupt("SC_i", "SC_b"))
    assert p.s.scene == "SC_b"
    assert p.s.return_scene is None


def test_end_scenario_sets_ended() -> None:
    p = h.play(one(h.e_end("ED_true")), A)
    assert p.s.ended == "ED_true"


# ------------------------------------------------------------ F_PROGRESS_RANGE


def test_set_progress_out_of_range() -> None:
    f = h.fault_of(one(h.e_set_prog("PG_main", 4)), A)
    assert f.code == F_PROGRESS_RANGE
    assert "PG_main" in f.refs and A in f.refs


def test_add_progress_out_of_range_high() -> None:
    f = h.fault_of(one(h.e_add_prog("PG_main", 4)), A)
    assert f.code == F_PROGRESS_RANGE


def test_add_progress_out_of_range_low() -> None:
    f = h.fault_of(one(h.e_add_prog("PG_main", -1)), A)
    assert f.code == F_PROGRESS_RANGE


def test_progress_boundary_values_are_legal() -> None:
    p = h.play(one(h.e_set_prog("PG_main", 3), h.e_add_prog("PG_main", -3)), A)
    assert get_progress(p.idx, p.s, "PG_main") == 0


def test_fault_carries_trace() -> None:
    d = one(h.e_set_prog("PG_main", 9), check=["success", "failure"])
    f = h.fault_of(d, A, h.ScriptedOracle({A: Outcome.success}))
    assert f.code == F_PROGRESS_RANGE
    assert f.trace == ((f"check:{A}", Outcome.success),)
    assert f.message


# ------------------------------------------------------------ F_ITEM_RANGE


def test_give_item_over_max() -> None:
    f = h.fault_of(one(h.e_give("IT_key", 3)), A)
    assert f.code == F_ITEM_RANGE


def test_give_item_accumulates_over_max() -> None:
    f = h.fault_of(one(h.e_give("IT_key", 2), h.e_give("IT_key", 1)), A)
    assert f.code == F_ITEM_RANGE


def test_take_item_insufficient() -> None:
    f = h.fault_of(one(h.e_take("IT_key", 1)), A)
    assert f.code == F_ITEM_RANGE


# ------------------------------------------------------------ F_FLAG_IRREVERSIBLE


def test_irreversible_flag_true_to_false_in_same_step() -> None:
    f = h.fault_of(one(h.e_flag("FL_irr", True), h.e_flag("FL_irr", False)), A)
    assert f.code == F_FLAG_IRREVERSIBLE


def test_irreversible_flag_true_to_false_from_state() -> None:
    def m(sc: object, idx: object, s: object) -> object:
        pos = idx.flag_ids.index("FL_irr")  # type: ignore[attr-defined]
        fl = list(s.flags)  # type: ignore[attr-defined]
        fl[pos] = True
        return h.with_state(s, flags=tuple(fl))  # type: ignore[arg-type]

    f = h.fault_of(one(h.e_flag("FL_irr", False)), A, mutate=m)  # type: ignore[arg-type]
    assert f.code == F_FLAG_IRREVERSIBLE


# ------------------------------------------------------------ F_MOVE_TO_INTERRUPT / F_ACT_BACKWARD


def test_move_to_interrupt_scene() -> None:
    f = h.fault_of(one(h.e_move("SC_i")), A)
    assert f.code == F_MOVE_TO_INTERRUPT


def test_act_backward_plain() -> None:
    d = h.base()
    h.add_actions(d, "SC_c", h.action("AC_c__back", effects=[h.e_move("SC_a")]))
    f = h.fault_of(d, "AC_c__back", mutate=h.at_scene("SC_c"))
    assert f.code == F_ACT_BACKWARD


def test_move_to_same_act_is_legal() -> None:
    d = h.base()
    h.add_actions(d, "SC_c", h.action("AC_c__stay", effects=[h.e_move("SC_c")]))
    p = h.play(d, "AC_c__stay", mutate=h.at_scene("SC_c"))
    assert p.s.scene == "SC_c"


def test_act_backward_uses_return_scene_act_not_interrupt_act() -> None:
    # 打断场景 SC_i 的 act 字段是 AT_one（order 0），但返回点 SC_c 在 AT_two（order 1）。
    # move_to SC_a（AT_one）：若错用打断场景的幕则合法；按返回点幕则是回退。
    d = h.base()
    assert h.scene_of(d, "SC_i")["act"] == "AT_one"
    h.add_actions(d, "SC_i", h.action("AC_i__leave", effects=[h.e_move("SC_a")]))
    f = h.fault_of(d, "AC_i__leave", mutate=h.in_interrupt("SC_i", "SC_c"))
    assert f.code == F_ACT_BACKWARD


def test_move_forward_from_interrupt_uses_return_scene_act() -> None:
    # 反向例子：打断场景的 act 字段是 AT_three（order 2），返回点 SC_a 在 AT_one。
    # move_to SC_c（AT_two，order 1）：按返回点幕是前进（合法）；若错用打断场景的幕则回退。
    d = h.base()
    h.scene_of(d, "SC_i")["act"] = "AT_three"
    h.add_actions(d, "SC_i", h.action("AC_i__leave", effects=[h.e_move("SC_c")]))
    p = h.play(d, "AC_i__leave", mutate=h.in_interrupt("SC_i", "SC_a"))
    assert p.s.scene == "SC_c" and p.s.return_scene is None


# ------------------------------------------------------------ F_NOT_INTERRUPT


def test_enter_non_interrupt_scene() -> None:
    f = h.fault_of(one(h.e_enter("SC_b")), A)
    assert f.code == F_NOT_INTERRUPT


# ------------------------------------------------------------ F_NESTED_INTERRUPT


def test_nested_interrupt_when_already_in_interrupt() -> None:
    d = h.base()
    h.add_actions(d, "SC_i", h.action("AC_i__deeper", effects=[h.e_enter("SC_j")]))
    f = h.fault_of(d, "AC_i__deeper", mutate=h.in_interrupt("SC_i", "SC_a"))
    assert f.code == F_NESTED_INTERRUPT
    assert HINT in f.message


def test_nested_interrupt_action_then_tick_event() -> None:
    d = h.base()
    h.add_actions(d, "SC_a", h.action(A, effects=[h.e_enter("SC_i")], time=3))
    h.add_events(d, h.tick_event("EV_t1", effects=[h.e_enter("SC_j")]))
    h.set_tick(d, 1, "EV_t1")
    f = h.fault_of(d, A)
    assert f.code == F_NESTED_INTERRUPT
    assert HINT in f.message
    assert "EV_t1" in f.refs


def test_nested_interrupt_action_then_conditional_event() -> None:
    d = h.base()
    h.add_actions(d, "SC_a", h.action(A, effects=[h.e_grant("KN_a"), h.e_enter("SC_i")]))
    h.add_events(d, h.event("EV_c1", when=h.c_has("KN_a"), effects=[h.e_enter("SC_j")]))
    f = h.fault_of(d, A)
    assert f.code == F_NESTED_INTERRUPT
    assert HINT in f.message


def test_nested_interrupt_even_if_first_already_exited_in_same_step() -> None:
    # C0 6：同一步内先后两次执行 enter_interrupt，即使第一个打断已被 exit_interrupt 退出。
    d = h.base()
    h.add_actions(d, "SC_a", h.action(A, effects=[h.e_enter("SC_i"), h.e_exit()], time=3))
    h.add_events(d, h.tick_event("EV_t1", effects=[h.e_enter("SC_j")]))
    h.set_tick(d, 1, "EV_t1")
    f = h.fault_of(d, A)
    assert f.code == F_NESTED_INTERRUPT
    assert HINT in f.message


def test_single_enter_in_a_step_is_legal_and_separate_steps_reset_count() -> None:
    d = h.base()
    h.add_actions(
        d,
        "SC_a",
        h.action(A, effects=[h.e_enter("SC_i")]),
    )
    h.add_actions(d, "SC_i", h.action("AC_i__out", effects=[h.e_exit()]))
    p = h.play(d, A)
    import aimud.interpreter as interp

    p2 = interp.step(p.sc, p.idx, p.s, "AC_i__out", h.ScriptedOracle())
    p3 = interp.step(p.sc, p.idx, p2.state, A, h.ScriptedOracle())
    assert p3.state.scene == "SC_i" and p3.state.return_scene == "SC_a"


# ------------------------------------------------------------ F_NOT_IN_INTERRUPT


def test_exit_interrupt_outside_interrupt() -> None:
    f = h.fault_of(one(h.e_exit()), A)
    assert f.code == F_NOT_IN_INTERRUPT


# ------------------------------------------------------------ F_CASCADE_DEPTH


def _chain(n: int) -> h.D:
    """动作授予 KN_a；conditional 事件链 C1..Cn 依次由前一个的效果点燃（深度 1..n）。"""
    d = h.base()
    h.add_actions(d, "SC_a", h.action(A, effects=[h.e_grant("KN_a")]))
    conds = [
        h.c_has("KN_a"),
        h.c_has("KN_b"),
        h.c_has("KN_c"),
        h.c_flag("FL_rev", True),
    ]
    effs = [[h.e_grant("KN_b")], [h.e_grant("KN_c")], [h.e_flag("FL_rev", True)], []]
    for i in range(n):
        h.add_events(d, h.event(f"EV_c{i + 1}", when=conds[i], effects=effs[i]))
    return d


def test_cascade_depth_three_is_legal() -> None:
    p = h.play(_chain(3), A)
    assert p.log.events_fired == ["EV_c1", "EV_c2", "EV_c3"]


def test_cascade_depth_four_faults() -> None:
    f = h.fault_of(_chain(4), A)
    assert f.code == F_CASCADE_DEPTH
    assert "EV_c4" in f.refs


# ------------------------------------------------------------ F_ORACLE_CONTRACT


def test_oracle_check_answer_not_allowed() -> None:
    d = one(check=["success", "failure"])
    o = h.ScriptedOracle({A: Outcome.partial})
    f = h.fault_of(d, A, o)
    assert f.code == F_ORACLE_CONTRACT
    assert f.trace == ((f"check:{A}", Outcome.partial),)


@pytest.mark.parametrize("bad", [2, -1, True, 1.0, "1", None])
def test_oracle_cost_answer_invalid(bad: object) -> None:
    d = one(cost=["CS_a"])
    f = h.fault_of(d, A, h.ScriptedOracle(default_cost=bad))
    assert f.code == F_ORACLE_CONTRACT
    assert f.trace[-1][0] == f"cost:CS_a@{A}"


def test_oracle_cost_two_trace_includes_bad_answer() -> None:
    d = one(cost=["CS_a"], check=["success"])
    f = h.fault_of(d, A, h.ScriptedOracle(default_cost=2))
    assert f.code == F_ORACLE_CONTRACT
    assert f.trace == (
        (f"check:{A}", Outcome.success),
        (f"cost:CS_a@{A}", 2),
    )


@pytest.mark.parametrize("bad", [2, -1, True])
def test_oracle_disposition_answer_invalid(bad: object) -> None:
    d = one(disp=[("DP_a", "up")])
    f = h.fault_of(d, A, h.ScriptedOracle(default_disp=bad))
    assert f.code == F_ORACLE_CONTRACT
    assert f.trace[-1][0] == f"disp:DP_a@{A}"


def test_oracle_contract_fault_in_event_tags() -> None:
    d = h.base()
    h.add_actions(d, "SC_a", h.action(A, time=3))
    h.add_events(d, h.tick_event("EV_t1", cost=["CS_a"]))
    h.set_tick(d, 1, "EV_t1")
    f = h.fault_of(d, A, h.ScriptedOracle(default_cost=2))
    assert f.code == F_ORACLE_CONTRACT
    assert "EV_t1" in f.refs
    assert f.trace[-1] == ("cost:CS_a@EV_t1", 2)
