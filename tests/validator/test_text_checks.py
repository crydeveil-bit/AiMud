"""D1 文本取样、剧透词许可、去空白计字和抉择候选长度。"""

from copy import deepcopy
from types import SimpleNamespace

import pytest
import vcore_helpers as h
from pydantic import ValidationError

from aimud.contracts import issues
from aimud.contracts.analysis import TextUsage
from aimud.contracts.issues import Issue
from aimud.validator.text_checks import text_checks


def _check(data: h.D) -> list[Issue]:
    g = h.run_search(data)
    return text_checks(g.sc, g.idx, g.view)


def _slots(errors: list[Issue], code: str) -> list[str]:
    assert all(e.layer == "TEXT" for e in errors)
    return [e.refs[0] for e in errors if e.code == code]


def _variant(k: str, yes: str, no: str) -> list[h.D]:
    return [{"when": h.c_has(k), "text": yes}, *h.variants(no)]


def test_labels_use_before_and_result_event_after_their_own_effects() -> None:
    grant = h.action("AC_a__read", effects=[h.e_grant("KN_a")], once=True)
    grant["label"] = h.variants("已死")
    grant["outcomes"][0][1]["text"] = _variant("KN_a", "不应选中", "已死")
    grey = h.action("AC_a__grey", enabled=h.c_has("KN_b"))
    grey["label"] = _variant("KN_a", "已死", "已死")
    event = dict(
        id="EV_grant",
        kind="tick",
        effects=[h.e_grant("KN_b")],
        narration_seed="授予",
        text=_variant("KN_b", "不应选中", "埋葬"),
    )
    data = h.mk({"SC_a": [grant, grey]}, events=[event], tick_events={1: ["EV_grant"]})
    data["truth"]["facts"].append(
        dict(data["truth"]["facts"][0], id="FC_b", spoiler_terms=["埋葬"])
    )
    data["qualities"]["knowledge"][1]["fact_refs"] = ["FC_b"]
    errors = _check(data)
    assert _slots(errors, issues.E_SPOILER_TERM) == ["AC_a__read/label", "AC_a__grey/label"]
    assert [
        e.refs
        for e in errors
        if e.code == issues.E_TEXT_DEAD_VARIANT
        and e.refs[0] in ("AC_a__read/outcome/success/text", "EV_grant/text")
    ] == [["AC_a__read/outcome/success/text", "0"], ["EV_grant/text", "0"]]
    grant["outcomes"][0][1]["text"] = h.variants("埋葬")
    assert "AC_a__read/outcome/success/text" in _slots(_check(data), issues.E_SPOILER_TERM)


def test_revisit_exemption_and_arrival_overapproximation() -> None:
    move = h.action("AC_a__move", effects=[h.e_move("SC_b")])
    data = h.mk({"SC_a": [move], "SC_b": [h.action("AC_b__end", effects=[h.e_end("ED_true")])]})
    for scene in data["scenes"]:
        scene["text"]["revisit"] = _variant("KN_b", "封闭", "已死")
    view = h.run_search(data).view
    sampled = {u.slot: u for u in view.text_usage}
    assert "SC_a/revisit" not in sampled
    assert sampled["SC_b/revisit"].first_visit_overapprox
    errors = _check(data)
    assert "SC_a/revisit" not in _slots(errors, issues.E_TEXT_DEAD_VARIANT)
    assert "SC_b/revisit" in _slots(errors, issues.E_TEXT_DEAD_VARIANT)
    assert _slots(errors, issues.E_SPOILER_TERM) == ["SC_b/revisit"]


def test_exact_match_shared_term_fixed_permissions_and_endings() -> None:
    data = h.mk({"SC_a": [h.action("AC_a__end", effects=[h.e_end("ED_true")])]})
    data["truth"]["facts"].append(dict(data["truth"]["facts"][0], id="FC_b"))
    data["scenes"][0]["text"]["first_visit"] = h.variants("已 死")
    data["structure"]["acts"][0]["goal_text"] = "已死"
    data["endings"][0]["text"] = h.variants("已死")
    data["qualities"]["knowledge"][0]["journal"] = "已死"
    data["codex_entries"] = [
        dict(
            id="CX_a",
            title="已死",
            text="已死",
            fact_refs=["FC_a"],
            world_anchors=[],
            unlock_on=["ED_true"],
        )
    ]
    errors = _check(data)
    assert _slots(errors, issues.E_SPOILER_TERM) == [
        "KN_a/journal",
        "AT_one/goal_text",
        "CX_a/title",
        "CX_a/text",
    ]
    data["qualities"]["knowledge"][0]["fact_refs"].append("FC_b")
    data["codex_entries"][0]["fact_refs"].append("FC_b")
    assert _slots(_check(data), issues.E_SPOILER_TERM) == ["AT_one/goal_text"]
    data["truth"]["facts"][0]["spoiler_terms"].append("")
    assert _slots(_check(data), issues.E_SPOILER_TERM)[0] == "FC_a"
    data["qualities"]["knowledge"][0]["journal"] = "　\n"
    with pytest.raises(ValidationError) as exc:
        h.build(data)
    assert exc.value.errors()[0]["type"] == issues.E_TEXT_EMPTY


def _second_act(data: h.D) -> None:
    second = deepcopy(data["structure"]["acts"][0])
    second.update(id="AT_two", order=1, entry_scenes=["SC_b"])
    for tick in second["clock"]["ticks"]:
        tick["events"] = ["EV_final"] if tick["tick"] == second["time"]["ticks"] else []
    data["events"].append(dict(data["events"][0], id="EV_final"))
    data["structure"]["acts"].append(second)
    data["scenes"][1]["act"] = "AT_two"


def test_tier_cross_intersects_visible_ids_before_mapping_facts() -> None:
    event = dict(
        id="EV_up", kind="tier_cross", effects=[], narration_seed="跨档", text=h.variants("已死")
    )
    data = h.mk({"SC_a": [], "SC_b": []}, events=[event])
    _second_act(data)
    data["qualities"]["knowledge"][1]["act"] = "AT_two"
    data["scenes"][1]["text"]["first_visit"] = h.variants("已死")
    samples = SimpleNamespace(
        text_usage=[
            TextUsage(name, 0, 1, frozenset({"KN_a"}), False)
            for name in ("SC_b/first_visit", "EV_up/text")
        ]
    )
    assert _slots(text_checks(*h.build(data), samples), issues.E_SPOILER_TERM) == ["EV_up/text"]
    data["structure"]["acts"][0]["interface_vars"] = ["KN_a"]
    assert not _slots(text_checks(*h.build(data), samples), issues.E_SPOILER_TERM)
    data["qualities"]["knowledge"][1]["fact_refs"] = ["FC_b"]
    data["structure"]["acts"][0]["interface_vars"] = []
    assert _slots(text_checks(*h.build(data), samples), issues.E_SPOILER_TERM) == [
        "SC_b/first_visit",
        "EV_up/text",
    ]


def test_limits_all_variants_whitespace_and_codepoints() -> None:
    a = h.action("AC_a__end", effects=[h.e_end("ED_true")])
    a["label"] = _variant("KN_a", "字" * 25, "🙂 \n　" * 24)
    a["outcomes"][0][1]["text"] = h.variants("字" * 121)
    data = h.mk(
        {"SC_a": [a]},
        overlays=[dict(id="OV_a", scene="SC_a", when=h.TRUE, order=0, text="字" * 81)],
    )
    data["scenes"][0]["text"] = dict(
        first_visit=h.variants("字" * 221), revisit=h.variants("字" * 81)
    )
    data["events"][0]["text"] = h.variants("字" * 101)
    data["endings"][0]["text"] = h.variants("字" * 601)
    sc, idx = h.build(data)
    errors = text_checks(sc, idx, h.run_search(data).view, lengths_only=True)
    assert len(errors) == 7
    assert _slots(errors, issues.E_TEXT_LENGTH) == [
        "SC_a/first_visit",
        "SC_a/revisit",
        "AC_a__end/label",
        "AC_a__end/outcome/success/text",
        "EV_last/text",
        "OV_a",
        "ED_true/text",
    ]


def test_candidates_compare_only_co_displayed_labels_including_grey() -> None:
    first = h.action("AC_a__x", effects=[h.e_grant("KN_a")])
    second = h.action("AC_a__y", enabled=h.c_has("KN_b"))
    first["label"] = _variant("KN_a", "字" * 5, "字 " * 10)
    second["label"] = _variant("KN_a", "字" * 6, "字" * 13)
    data = h.mk({"SC_a": [first, second]})
    data["structure"]["archetype_data"]["choice_points"] = [
        dict(
            id="CP_a",
            scene="SC_a",
            stage="mid",
            infer_from=["CN_a"],
            consume_flag="FL_rev",
            candidates=[
                dict(action=a["id"], value=a["id"], is_correct=a is first) for a in (first, second)
            ],
        )
    ]
    assert not _slots(_check(data), issues.E_CP_ASYMMETRIC)
    second["label"][1]["text"] += "字"
    assert _slots(_check(data), issues.E_CP_ASYMMETRIC) == ["CP_a"]
    second["visible_when"] = h.c_has("KN_a")
    assert not _slots(_check(data), issues.E_CP_ASYMMETRIC)


def test_late_arrival_at_a_previously_expanded_key_is_still_sampled() -> None:
    # 同一逻辑键先由原地两步行为到达并展开，之后才发现离开再重入的路径。
    data = h.mk(
        {
            "SC_a": [
                h.action("AC_a__wait", time=2),
                h.action("AC_a__go", effects=[h.e_move("SC_b")]),
            ],
            "SC_b": [h.action("AC_b__back", effects=[h.e_move("SC_a")])],
        },
        ticks=3,
    )
    data["scenes"][0]["text"]["revisit"] = h.variants("已死")
    assert _slots(_check(data), issues.E_SPOILER_TERM) == ["SC_a/revisit"]


@pytest.mark.parametrize("advance", [False, True])
def test_summary_delivery_before_projection_including_terminal_steps(advance: bool) -> None:
    finish = dict(type="advance_act", act="AT_two", entry="SC_b") if advance else h.e_end("ED_true")
    grants = [h.e_grant("KN_a"), h.e_grant("KN_b")]
    read = h.action("AC_a__read", effects=[*grants, finish])
    read["outcomes"][0][1]["text"] = _variant("KN_a", "此前知晓", "已死")
    data = h.mk({"SC_a": [read], "SC_b": [h.action("AC_b__end", effects=[h.e_end("ED_true")])]})
    _second_act(data)
    data["scenes"][1]["text"]["first_visit"] = h.variants("已死")
    data["qualities"]["knowledge"].append(
        dict(data["qualities"]["knowledge"][0], id="KN_summary", summary_of=["KN_a", "KN_b"])
    )
    data["events"].append(
        dict(
            id="EV_summary",
            kind="conditional",
            act="AT_one",
            trigger_mode="once",
            when=dict(op="all", args=[h.c_has("KN_a"), h.c_has("KN_b")]),
            effects=[h.e_grant("KN_summary")],
            narration_seed="归纳",
            text=h.variants("汇总"),
        )
    )
    graph = h.run_search(data)
    (error,) = [e for e in graph.issues if e.code == issues.E_SUMMARY_UNDELIVERED]
    assert error.layer == "V4" and error.refs == ["KN_summary", "AC_a__read"]
    assert error.trace and error.trace[0].action == "AC_a__read"
    # 结果已获授权，换幕后下一幕未继承知识，不能显示。
    errors = text_checks(graph.sc, graph.idx, graph.view)
    assert _slots(errors, issues.E_SPOILER_TERM) == (["SC_b/first_visit"] if advance else [])
    # 材料提前一步，摘要条件事件能在结束前完成交付。
    read["outcomes"][0][1]["effects"] = grants
    data["scenes"][0]["actions"].append(
        h.action("AC_a__finish", effects=[finish], visible=h.c_has("KN_a"))
    )
    graph = h.run_search(data)
    assert "EV_summary" in graph.events_seen
    assert not any(e.code == issues.E_SUMMARY_UNDELIVERED for e in graph.issues)
