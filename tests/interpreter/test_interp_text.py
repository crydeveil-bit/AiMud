"""C0 第 7、11.2 节：变体选择、渲染、resolve_text、叠加段落。"""

from __future__ import annotations

import gc
import weakref

import interp_helpers as h
import pytest

import aimud.interpreter as interp
from aimud.contracts.conditions import CondClockCmp
from aimud.contracts.enums import Outcome
from aimud.contracts.freeze import freeze
from aimud.contracts.play import project_for_play
from aimud.contracts.scenario import RunnableScenario
from aimud.contracts.state import ScenarioIndex, build_index
from aimud.contracts.text import TextRef, TextVariant, text_slot_id

A = "AC_a__x"
VARS = h.vlist(
    (h.c_has("KN_a"), "甲"),
    (h.c_has("KN_b"), "乙"),
    (None, "默认"),
)


def ref(slot: str, i: int = 0) -> TextRef:
    return TextRef(slot=slot, variant_index=i)


def test_select_variant_first_match_and_default() -> None:
    sc, idx = h.build(h.base())
    s0 = interp.initial_state(sc, idx)
    vs = [TextVariant.model_validate(v) for v in VARS]
    assert interp.select_variant(sc, idx, s0, vs) == 2
    only_b = h.with_state(s0, knowledge=h.mask(idx, "KN_b"))
    assert interp.select_variant(sc, idx, only_b, vs) == 1
    both = h.with_state(s0, knowledge=h.mask(idx, "KN_a", "KN_b"))
    assert interp.select_variant(sc, idx, both, vs) == 0  # first-match


def test_outcome_text_uses_state_before_effects() -> None:
    d = h.base()
    h.add_actions(d, "SC_a", h.action(A, effects=[h.e_grant("KN_a")], text=VARS))
    p = h.play(d, A)
    assert p.log.rendered[0] == ref(text_slot_id("outcome", A, Outcome.success), 2)
    assert interp.resolve_text(p.sc, p.log.rendered[0]) == "默认"
    # 效果授予的知识在步后成立，但不影响所选变体
    vs = p.sc.scenes[0].actions[0].outcomes[0][1].text
    assert interp.select_variant(p.sc, p.idx, p.s, vs) == 0
    # 步前已持有知识时选中变体 0
    p2 = h.play(d, A, mutate=lambda sc, idx, s: h.with_state(s, knowledge=h.mask(idx, "KN_a")))
    assert p2.log.rendered[0].variant_index == 0


def test_outcome_text_selected_after_check() -> None:
    d = h.base()
    h.add_actions(
        d,
        "SC_a",
        h.action(
            A,
            check=["success", "failure"],
            outcomes={"failure": h.block(text=VARS)},
        ),
    )
    p = h.play(d, A, h.ScriptedOracle({A: Outcome.failure}))
    assert p.log.rendered[0] == ref(text_slot_id("outcome", A, Outcome.failure), 2)


def test_event_text_uses_state_before_that_event() -> None:
    d = h.base()
    h.add_actions(d, "SC_a", h.action(A, effects=[h.e_grant("KN_a")]))
    h.add_events(
        d,
        h.event(
            "EV_e1",
            when=h.c_has("KN_a"),
            effects=[h.e_grant("KN_b")],
            text=h.vlist((h.c_has("KN_b"), "已知b"), (None, "未知b")),
        ),
        h.event(
            "EV_e2",
            when=h.c_has("KN_b"),
            text=h.vlist((h.c_has("KN_b"), "已知b"), (None, "未知b")),
        ),
    )
    p = h.play(d, A)
    assert p.log.rendered[1] == ref("EV_e1/text", 1)  # e1 自己的效果尚未发生
    assert p.log.rendered[2] == ref("EV_e2/text", 0)  # e2 执行前 e1 的效果已生效
    assert p.log.rendered[0].slot == text_slot_id("outcome", A, Outcome.success)


def test_render_opening() -> None:
    d = h.base()
    h.set_scene_text(d, "SC_a", first=h.vlist((h.c_has("KN_a"), "有"), (None, "开场")))
    h.add_overlay(d, "OV_a__late", "SC_a", h.TRUE, 5, "后")
    h.add_overlay(d, "OV_a__early", "SC_a", h.TRUE, 1, "先")
    h.add_overlay(d, "OV_a__hidden", "SC_a", h.c_has("KN_a"), 0, "隐")
    h.add_overlay(d, "OV_b__other", "SC_b", h.TRUE, 0, "他处")
    sc, idx = h.build(d)
    out = interp.render_opening(sc, idx, interp.initial_state(sc, idx))
    assert out == [ref("SC_a/first_visit", 1), ref("OV_a__early"), ref("OV_a__late")]
    assert [interp.resolve_text(sc, r) for r in out] == ["开场", "先", "后"]


def turn_dict() -> h.D:
    d = h.base()
    h.add_actions(
        d,
        "SC_a",
        h.action("AC_a__go", effects=[h.e_move("SC_b")]),
        h.action("AC_a__end", effects=[h.e_move("SC_b"), h.e_end("ED_true")]),
        h.action("AC_a__know", effects=[h.e_grant("KN_a")]),
        h.action(A),
        h.action("AC_a__in", effects=[h.e_enter("SC_i")]),
    )
    h.add_actions(d, "SC_b", h.action("AC_b__home", effects=[h.e_move("SC_a")]))
    h.set_scene_text(
        d,
        "SC_a",
        revisit=h.vlist((h.c_has("KN_a"), "甲再访知"), (None, "甲再访")),
    )
    h.set_ending_text(d, "ED_true", h.vlist((h.c_has("KN_a"), "真·知"), (None, "真")))
    h.add_overlay(d, "OV_a__smoke", "SC_a", h.c_has("KN_a"), 0, "烟")
    h.add_overlay(d, "OV_b__lamp", "SC_b", h.TRUE, 0, "灯")
    return d


def test_render_turn_ended_appends_ending_only() -> None:
    sc, idx = h.build(turn_dict())
    s0 = interp.initial_state(sc, idx)
    r = interp.step(sc, idx, s0, "AC_a__end", h.ScriptedOracle())
    assert r.log.entered_new_scene is True  # 进了 SC_b，但已结束：不追加场景文本
    out = interp.render_turn(sc, idx, s0, r)
    assert out == [*r.log.rendered, ref("ED_true/text", 1)]


def test_render_turn_ending_variant_by_final_state() -> None:
    d = turn_dict()
    h.add_actions(
        d, "SC_a", h.action("AC_a__kend", effects=[h.e_grant("KN_a"), h.e_end("ED_true")])
    )
    sc, idx = h.build(d)
    s0 = interp.initial_state(sc, idx)
    r = interp.step(sc, idx, s0, "AC_a__kend", h.ScriptedOracle())
    assert interp.render_turn(sc, idx, s0, r)[-1] == ref("ED_true/text", 0)


def test_render_turn_new_scene_first_visit_with_overlays() -> None:
    sc, idx = h.build(turn_dict())
    s0 = interp.initial_state(sc, idx)
    r = interp.step(sc, idx, s0, "AC_a__go", h.ScriptedOracle())
    assert interp.render_turn(sc, idx, s0, r) == [
        *r.log.rendered,
        ref("SC_b/first_visit"),
        ref("OV_b__lamp"),
    ]


def test_render_turn_revisit_variant_by_after_state_and_all_overlays() -> None:
    sc, idx = h.build(turn_dict())
    o = h.ScriptedOracle()
    s = interp.initial_state(sc, idx)
    s = interp.step(sc, idx, s, "AC_a__know", o).state
    s = interp.step(sc, idx, s, "AC_a__go", o).state
    r = interp.step(sc, idx, s, "AC_b__home", o)
    out = interp.render_turn(sc, idx, s, r)
    assert out == [*r.log.rendered, ref("SC_a/revisit", 0), ref("OV_a__smoke")]
    # 无知识时选 default 变体
    s = interp.initial_state(sc, idx)
    s = interp.step(sc, idx, s, "AC_a__go", o).state
    r = interp.step(sc, idx, s, "AC_b__home", o)
    assert interp.render_turn(sc, idx, s, r)[-1 - 0] == ref("SC_a/revisit", 1)


def test_render_turn_interrupt_entry_uses_first_visit_of_interrupt() -> None:
    sc, idx = h.build(turn_dict())
    s0 = interp.initial_state(sc, idx)
    r = interp.step(sc, idx, s0, "AC_a__in", h.ScriptedOracle())
    assert interp.render_turn(sc, idx, s0, r) == [*r.log.rendered, ref("SC_i/first_visit")]


def test_render_turn_stay_appends_only_newly_matched_overlays() -> None:
    sc, idx = h.build(turn_dict())
    o = h.ScriptedOracle()
    s0 = interp.initial_state(sc, idx)
    r = interp.step(sc, idx, s0, "AC_a__know", o)
    assert interp.render_turn(sc, idx, s0, r) == [*r.log.rendered, ref("OV_a__smoke")]
    # 叠加段落已经生效：再走一步不重复追加
    r2 = interp.step(sc, idx, r.state, A, o)
    assert interp.render_turn(sc, idx, r.state, r2) == r2.log.rendered
    # 无变化：只有结果文本
    r3 = interp.step(sc, idx, s0, A, o)
    assert interp.render_turn(sc, idx, s0, r3) == r3.log.rendered


def test_resolve_text_every_slot() -> None:
    d = h.base()
    h.add_actions(
        d,
        "SC_a",
        h.action(
            A,
            label=h.vlist((h.c_has("KN_a"), "标签甲"), (None, "标签默认")),
            text="结果成功",
            check=["success", "failure"],
            outcomes={"failure": h.block(text="结果失败")},
        ),
    )
    h.add_events(d, h.tick_event("EV_t", text=h.vlist((h.c_has("KN_a"), "事甲"), (None, "事默"))))
    h.set_scene_text(d, "SC_b", first=h.vlist((None, "乙首访")), revisit=h.vlist((None, "乙重访")))
    h.add_overlay(d, "OV_b__o", "SC_b", h.TRUE, 0, "叠加文")
    sc, _ = h.build(d)
    cases = [
        (text_slot_id("label", A), 0, "标签甲"),
        (text_slot_id("label", A), 1, "标签默认"),
        (text_slot_id("outcome", A, Outcome.success), 0, "结果成功"),
        (text_slot_id("outcome", A, Outcome.failure), 0, "结果失败"),
        (text_slot_id("event", "EV_t"), 1, "事默"),
        (text_slot_id("first_visit", "SC_b"), 0, "乙首访"),
        (text_slot_id("revisit", "SC_b"), 0, "乙重访"),
        (text_slot_id("overlay", "OV_b__o"), 0, "叠加文"),
        (text_slot_id("ending", "ED_fail"), 0, "失败。"),
    ]
    for slot, i, expect in cases:
        assert interp.resolve_text(sc, ref(slot, i)) == expect
    with pytest.raises(KeyError):
        interp.resolve_text(sc, ref("AC_a__nope/label"))


def test_active_overlays_sorted_by_order_then_id() -> None:
    d = h.base()
    h.add_overlay(d, "OV_a__b", "SC_a", h.TRUE, 1, "b")
    h.add_overlay(d, "OV_a__a", "SC_a", h.TRUE, 1, "a")
    h.add_overlay(d, "OV_a__z", "SC_a", h.TRUE, 0, "z")
    h.add_overlay(d, "OV_a__off", "SC_a", h.c_has("KN_a"), 0, "off")
    h.add_overlay(d, "OV_b__q", "SC_b", h.TRUE, 0, "q")
    sc, idx = h.build(d)
    s0 = interp.initial_state(sc, idx)
    assert interp.active_overlays(sc, idx, s0) == ["OV_a__z", "OV_a__a", "OV_a__b"]
    s1 = h.with_state(s0, knowledge=h.mask(idx, "KN_a"))
    assert interp.active_overlays(sc, idx, s1) == ["OV_a__off", "OV_a__z", "OV_a__a", "OV_a__b"]
    s2 = h.with_state(s0, scene="SC_b")
    assert interp.active_overlays(sc, idx, s2) == ["OV_b__q"]


def _exercise(sc: RunnableScenario, idx: ScenarioIndex) -> tuple[object, ...]:
    """同时走过解释器的十个入口，包括动态编译的时钟条件和文本缓存。"""
    s = interp.initial_state(sc, idx)
    assert interp.eval_condition(sc, idx, s, CondClockCmp(op="clock_cmp", cmp="eq", value=0))
    opening = interp.render_opening(sc, idx, s)
    assert (
        interp.select_variant(sc, idx, s, sc.scenes[idx.pos(s.scene)].text.first_visit)
        == opening[0].variant_index
    )
    menu = interp.menu(sc, idx, s)
    aid = next(m.action for m in menu if m.enabled)
    result = interp.step(sc, idx, s, aid, h.ScriptedOracle())
    assert result in [b.result for b in interp.successors(sc, idx, s, aid)]
    texts = [interp.resolve_text(sc, r) for r in opening + interp.render_turn(sc, idx, s, result)]
    return menu, result, texts, interp.active_overlays(sc, idx, result.state)


def test_run_full_and_published_scenario_identically() -> None:
    source = h.micro()
    package = project_for_play(freeze(source.scenario, source.provenance))
    assert _exercise(source.scenario, build_index(source.scenario)) == _exercise(
        package.play, build_index(package.play)
    )


@pytest.mark.parametrize("published", [False, True], ids=["Scenario", "PlayScenario"])
def test_interpreter_caches_release_index_and_scenario(published: bool) -> None:
    refs = []
    for _ in range(10):
        source = h.micro()
        sc = (
            project_for_play(freeze(source.scenario, source.provenance)).play
            if published
            else source.scenario
        )
        del source
        idx = build_index(sc)
        _exercise(sc, idx)
        scenario_ref = weakref.ref(sc)
        refs.extend((scenario_ref, weakref.ref(idx)))
        del sc
        # 契约明确索引本身强引用剧本。
        assert scenario_ref() is idx.scenario
        del idx
    gc.collect()
    assert sum(r() is not None for r in refs) == 0
