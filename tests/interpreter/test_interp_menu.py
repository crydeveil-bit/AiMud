"""菜单（任务书验收标准 6）与公共函数签名核对。"""

from __future__ import annotations

import inspect
from typing import get_type_hints

import interp_helpers as h

import aimud.interpreter as interp
from aimud.contracts.interpreter_api import InterpreterModule, MenuItem
from aimud.contracts.scenario import RunnableScenario

FUNCS = [
    "initial_state",
    "menu",
    "step",
    "successors",
    "eval_condition",
    "select_variant",
    "active_overlays",
    "render_opening",
    "render_turn",
    "resolve_text",
]


def menu_dict() -> h.D:
    d = h.base()
    h.add_actions(
        d,
        "SC_a",
        h.action("AC_a__once", once=True, label="一次"),
        h.action("AC_a__rep", label="重复"),
        h.action("AC_a__grey", enabled=h.c_has("KN_a"), label="灰"),
        h.action("AC_a__hidden", visible=h.c_has("KN_b"), label="隐"),
        h.action("AC_a__learn", effects=[h.e_grant("KN_a")], label="学"),
        h.action("AC_a__end", effects=[h.e_end("ED_true")], label="终"),
        h.action(
            "AC_a__var",
            label=h.vlist((h.c_has("KN_a"), "新名"), (None, "旧名")),
        ),
    )
    h.add_actions(d, "SC_b", h.action("AC_b__only", label="乙"))
    return d


def test_menu_order_visibility_and_only_current_scene() -> None:
    sc, idx = h.build(menu_dict())
    m = interp.menu(sc, idx, interp.initial_state(sc, idx))
    assert [i.action for i in m] == [
        "AC_a__once",
        "AC_a__rep",
        "AC_a__grey",
        "AC_a__learn",
        "AC_a__end",
        "AC_a__var",
    ]
    assert all(isinstance(i, MenuItem) for i in m)


def test_once_action_disappears_after_use() -> None:
    sc, idx = h.build(menu_dict())
    o = h.ScriptedOracle()
    s0 = interp.initial_state(sc, idx)
    s1 = interp.step(sc, idx, s0, "AC_a__once", o).state
    ids = [i.action for i in interp.menu(sc, idx, s1)]
    assert "AC_a__once" not in ids and "AC_a__rep" in ids
    s2 = interp.step(sc, idx, s1, "AC_a__rep", o).state
    assert "AC_a__rep" in [i.action for i in interp.menu(sc, idx, s2)]


def test_enabled_when_false_is_greyed_not_hidden() -> None:
    sc, idx = h.build(menu_dict())
    o = h.ScriptedOracle()
    s0 = interp.initial_state(sc, idx)
    by = {i.action: i for i in interp.menu(sc, idx, s0)}
    assert by["AC_a__grey"].enabled is False and by["AC_a__grey"].label == "灰"
    assert by["AC_a__rep"].enabled is True
    s1 = interp.step(sc, idx, s0, "AC_a__learn", o).state
    by = {i.action: i for i in interp.menu(sc, idx, s1)}
    assert by["AC_a__grey"].enabled is True


def test_visible_when_shows_item_when_true() -> None:
    sc, idx = h.build(menu_dict())
    s = h.with_state(interp.initial_state(sc, idx), knowledge=h.mask(idx, "KN_b"))
    assert "AC_a__hidden" in [i.action for i in interp.menu(sc, idx, s)]


def test_menu_empty_when_ended() -> None:
    sc, idx = h.build(menu_dict())
    s0 = interp.initial_state(sc, idx)
    r = interp.step(sc, idx, s0, "AC_a__end", h.ScriptedOracle())
    assert r.state.ended == "ED_true"
    assert interp.menu(sc, idx, r.state) == []


def test_label_variant_chosen_at_display_state() -> None:
    sc, idx = h.build(menu_dict())
    s0 = interp.initial_state(sc, idx)
    lab = {i.action: i.label for i in interp.menu(sc, idx, s0)}
    assert lab["AC_a__var"] == "旧名"
    s1 = interp.step(sc, idx, s0, "AC_a__learn", h.ScriptedOracle()).state
    lab = {i.action: i.label for i in interp.menu(sc, idx, s1)}
    assert lab["AC_a__var"] == "新名"


def test_menu_in_interrupt_shows_interrupt_actions() -> None:
    d = menu_dict()
    h.add_actions(d, "SC_i", h.action("AC_i__out", effects=[h.e_exit()], label="出"))
    sc, idx = h.build(d)
    s = h.with_state(interp.initial_state(sc, idx), scene="SC_i", return_scene="SC_a")
    assert [i.action for i in interp.menu(sc, idx, s)] == ["AC_i__out"]


def test_public_function_signatures_match_contract() -> None:
    for name in FUNCS:
        fn = getattr(interp, name)
        assert get_type_hints(fn)["sc"] is RunnableScenario
        params = dict(inspect.signature(fn).parameters)
        if name in ("step", "successors"):
            switch = params.pop("_projection")
            assert switch.kind == inspect.Parameter.KEYWORD_ONLY and switch.default is True
        spec = list(inspect.signature(getattr(InterpreterModule, name)).parameters.values())[1:]
        assert list(params) == [p.name for p in spec]
        for p in spec:
            assert params[p.name].kind == p.kind and params[p.name].default == p.default
