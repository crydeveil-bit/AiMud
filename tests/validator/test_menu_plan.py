"""发行门禁只能根据可观察历史选择菜单位置（C0-v2 §6.3）。"""

from types import SimpleNamespace

import pytest
import vcore_helpers as h

from aimud.contracts.enums import Severity
from aimud.contracts.issues import E_NO_MENU_PLAN, Issue
from aimud.validator.menu_plan import check_menu_plan
from aimud.validator.properties import compute_properties


def _check(data: h.D) -> list[Issue]:
    graph = h.run_search(data)
    view = graph.view
    # 只提供公开协议的图，不依赖 properties 阶段的内部 DP 扩展。
    analysis = SimpleNamespace(
        entry_keys=view.entry_keys,
        keys=view.keys,
        state=view.state,
        menu=view.menu,
        edges=view.edges,
    )
    reference = check_menu_plan(graph.sc, graph.idx, analysis)
    compute_properties(graph)
    result = check_menu_plan(graph.sc, graph.idx, view)
    assert result == reference
    return result


def _exit(scene: str, label: str, safe: bool) -> h.D:
    side = "left" if label == "左" else "right"
    a = h.action(f"AC_{scene}__{side}", effects=[h.e_end("ED_safe" if safe else "ED_fail")])
    a["label"] = h.variants(label)
    return a


def _split(*, hint: bool = False, extra_turn: bool = False) -> h.D:
    split = h.action(
        "AC_a__enter",
        check=["success", "failure"],
        outcomes={"success": [h.e_move("SC_b")], "failure": [h.e_move("SC_c")]},
    )
    if hint:
        split["outcomes"][0][1]["text"] = h.variants("脚下有水。")
    scenes = {"SC_a": [split]}
    for slug, target, left_safe in (("b", "d", True), ("c", "e", False)):
        if extra_turn:
            forward = h.action(f"AC_{slug}__go", effects=[h.e_move(f"SC_{target}")])
            forward["label"] = h.variants("继续")
            scenes[f"SC_{slug}"] = [forward]
        room = target if extra_turn else slug
        scenes[f"SC_{room}"] = [_exit(room, "左", left_safe), _exit(room, "右", not left_safe)]
    data = h.mk(scenes, ticks=6)
    for scene in data["scenes"][1:]:
        scene["text"]["first_visit"] = h.variants("岔路。")
    return data


def test_indistinguishable_outcomes_have_replayable_conflict() -> None:
    (issue,) = _check(_split(extra_turn=True))
    assert (issue.layer, issue.code, issue.severity) == ("RELEASE", E_NO_MENU_PLAN, Severity.error)
    assert all(s in issue.message for s in ("第 3 回合", "岔路", "左", "右", "success", "failure"))
    assert issue.refs == ["SC_d", "SC_e"]
    assert issue.trace is not None
    assert [step.action for step in issue.trace] == ["AC_a__enter", "AC_b__go"]
    assert issue.trace[0].entry_context is not None
    assert issue.trace[1].entry_context is None


@pytest.mark.parametrize("extra_turn", [False, True])
def test_result_text_alone_splits_and_histories_never_merge(extra_turn: bool) -> None:
    assert _check(_split(hint=True, extra_turn=extra_turn)) == []


def test_different_actions_same_safe_position() -> None:
    data = _split()
    data["scenes"][2]["actions"] = [_exit("c", "左", True), _exit("c", "右", False)]
    assert _check(data) == []


def test_menu_enabled_bits_also_split_histories() -> None:
    data = _split()
    data["scenes"][1]["actions"][1]["enabled_when"] = h.c_has("KN_a")
    assert _check(data) == []


def test_display_grey_and_fault_leaves_cannot_prove_safety() -> None:
    grey = _exit("a", "左", True)
    grey["enabled_when"] = h.c_has("KN_a")
    gamble = h.action(
        "AC_a__gamble",
        check=["success", "failure"],
        outcomes={
            "success": [h.e_end("ED_safe")],
            "failure": [{"type": "take_item", "var": "IT_key", "count": 1}],
        },
    )
    data = h.mk({"SC_a": [h.display("AC_a__look"), grey, gamble]})
    data["qualities"]["items"] = [
        dict(id="IT_key", act="AT_one", initial=0, max=1, name="钥匙", note="钥匙")
    ]
    (issue,) = _check(data)
    assert issue.code == E_NO_MENU_PLAN and issue.trace == []


def test_worst_turns_then_first_position_without_backtracking() -> None:
    data = _split()
    opening = data["scenes"][0]["actions"]
    alternate = h.action("AC_a__detour", effects=[h.e_move("SC_f")])
    opening.append(alternate)
    data["scenes"].append(
        {
            "id": "SC_f",
            "act": "AT_one",
            "kind": "normal",
            "text": {"first_visit": h.variants("出口"), "revisit": h.variants("出口")},
            "actions": [_exit("f", "左", True)],
        }
    )
    # 两条路线在完全信息下最坏都是两回合。第一项缺少读者能看到的提示。
    assert _check(data)[0].code == E_NO_MENU_PLAN
    opening.reverse()
    assert _check(data) == []
    opening.reverse()
    opening.append(_exit("a", "右", True))
    assert _check(data) == []  # 一回合的最后一项优先。


def test_openings_by_visible_text_not_entry_context() -> None:
    low = dict(op="tier_cmp", var="CS_mind", cmp="eq", value=0)
    actions = []
    for suffix, condition, safe in (("low", low, True), ("high", dict(op="not", arg=low), False)):
        for label, win in (("左", safe), ("右", not safe)):
            action = _exit("a", label, win)
            action["id"] += "_" + suffix
            action["visible_when"] = condition
            actions.append(action)
    data = h.mk({"SC_a": actions})
    data["qualities"]["tiered"] = [
        dict(
            id="CS_mind",
            kind="cost",
            cost_class="CC_mind",
            entry_binding="erosion",
            tiers=[{"index": i, "name": str(i)} for i in range(3)],
            initial=0,
            note="侵蚀",
        )
    ]
    (issue,) = _check(data)
    assert issue.code == E_NO_MENU_PLAN
    assert all(f"band={i}" in issue.message for i in range(3))
    data["scenes"][0]["text"]["first_visit"].insert(0, {"when": low, "text": "风向变了。"})
    assert _check(data) == []
