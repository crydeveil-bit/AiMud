"""RFC §6.2 的反例使用真实 M1 路径和 M2 图。模型桩只提交提案。"""

import json
from pathlib import Path

import pytest

from aimud.contracts import issues as codes
from aimud.contracts.issues import Issue
from aimud.contracts.pipeline import BlindInferenceSummary, SceneContract, strip_texts
from aimud.contracts.scenario import Scenario
from aimud.llm import FakeLLMClient
from aimud.repair import apply_patch_set
from aimud.repair.patcher import PatchScopeError
from aimud.repair.router import decide_repair
from aimud.validator.menu_plan import check_menu_plan
from aimud.validator.properties import compute_properties


@pytest.fixture
def helpers(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "validator"))
    import test_menu_plan as menu
    import vcore_helpers as h

    return h, menu


def _graph(helpers, data):
    h, _ = helpers
    graph = h.run_search(data)
    compute_properties(graph)
    return graph


@pytest.fixture
def source(helpers):
    path = Path(__file__).parents[2] / "fixtures/acts/positive_3acts.json"
    return _graph(helpers, json.loads(path.read_bytes()))


def _issue(code, *refs):
    return Issue(code=code, severity="error", layer="MODEL", refs=list(refs), message="失败")


def _decide(graph, issues, client, *, attempts=0, **kwargs):
    return decide_repair(
        graph.sc,
        issues,
        llm_client=client,
        run_id="offline",
        retries_in_stage=attempts,
        analysis=graph.view,
        allow_rerender=True,
        **kwargs,
    )


def _text(*ops, scope="global"):
    return FakeLLMClient([dict(mode="text_only", scope=scope, ops=list(ops))])


def _label(slot="AC_a__stone/label", text="从石缆下船"):
    return dict(op="set_text_slot", slot=slot, variant_index=0, text=text)


def _journal(knowledge="KN_a"):
    return dict(op="set_journal", knowledge=knowledge, journal="船印刻在沉重的石质缆绳上。")


def test_blind_and_leak_prompt_has_real_notes_and_witness_labels(source):
    client = _text(_journal(), _label())
    issues = [
        _issue(codes.M_BLIND_INFERENCE_FAIL, "CP_mid"),
        _issue(codes.M_OPTION_LEAK, "CP_mid"),
    ]
    directive = _decide(source, issues, client)
    assert directive.level == "T"
    payload = json.loads(client.calls[0].user_prompt)
    (question,) = payload["diagnostics"]["questions"]
    assert question["actions"] == ["AC_a__inspect"]
    assert question["journals"] == {"KN_a": "船印只在石缆上。"}
    assert [r["text"] for r in question["labels"]] == ["沿石缆下船", "沿草缆下船", "沿纸缆下船"]
    assert "is_correct" not in client.calls[0].user_prompt
    assert set(payload["target"]["facts"]) == {"FC_a"}
    assert len(payload["target"]["slots"]) == 5
    assert (
        payload["diagnostics"]["grant_outcomes"][0]["slot"] == "AC_a__inspect/outcome/success/text"
    )
    updated, operations = apply_patch_set(source.sc, directive.patch_set)
    assert len(operations) == 2 and strip_texts(updated) == strip_texts(source.sc)


@pytest.mark.parametrize("reason", ["no_witness", "no_fact", "exhausted"])
def test_blind_escalates_without_pooling_unavailable_evidence(source, helpers, reason):
    data = source.sc.model_dump(mode="json", by_alias=True)
    conclusion = data["structure"]["archetype_data"]["conclusions"][0]
    if reason == "no_witness":
        conclusion["support_sets"] = [["KN_c"]]
    if reason == "no_fact":
        conclusion["fact_refs"] = ["FC_c"]
    graph = _graph(helpers, data)
    client = FakeLLMClient([])
    directive = _decide(
        graph,
        [_issue(codes.M_BLIND_INFERENCE_FAIL, "CP_mid")],
        client,
        attempts=3 if reason == "exhausted" else 0,
    )
    assert (directive.level, directive.target_layer) == ("L2", "G3")
    assert not client.calls


@pytest.mark.parametrize("extra", [_label("AC_a__inspect/label"), _journal("KN_c"), _journal()])
def test_joint_scope_denies_unrelated_and_duplicate_writes(source, extra):
    client = _text(_journal(), extra)
    with pytest.raises(PatchScopeError):
        _decide(source, [_issue(codes.M_BLIND_INFERENCE_FAIL, "CP_mid")], client)


def test_leak_alone_only_allows_candidate_labels(source):
    leak = _issue(codes.M_OPTION_LEAK, "CP_mid")
    client = _text(_label(), scope="SC_a")
    assert _decide(source, [leak], client).level == "T"
    assert len(json.loads(client.calls[0].user_prompt)["target"]["slots"]) == 3
    with pytest.raises(PatchScopeError):
        _decide(source, [leak], _text(_label("AC_a__inspect/label"), scope="SC_a"))


def test_crop_leaks_stop_at_g7_but_missing_evidence_still_escalates():
    root = Path(__file__).parents[2] / "docs/reports/live-compile-2026-12-14/v2-live-medium-s1"
    sc = Scenario.model_validate_json((root / "assembled-clean-pre-crop-m8.json").read_bytes())
    client = FakeLLMClient([])

    def exhausted(issues, summaries):
        route = decide_repair(
            sc,
            issues,
            llm_client=client,
            run_id="crop",
            retries_in_stage=3,
            blind_summaries=summaries,
        )
        assert route.action == "rollback" and not client.calls
        return route.level, route.target_layer

    for index in range(3, 8):
        path = next((root / "G7").glob(f"{index:02}-*.json"))
        review = json.loads(path.read_bytes())["content"]
        issues = [Issue.model_validate(i) for i in review["issues"]]
        summaries = [BlindInferenceSummary.model_validate(s) for s in review["summaries"]]
        assert exhausted(issues, summaries) == ("T", "G7")
        # 双码必须证明有笔记组显著。不能把缺证或另一题的真实推理失败误诊成仅泄题。
        if len(issues) > 1:
            assert exhausted(issues, []) == ("L2", "G3")
        other = _issue(codes.M_BLIND_INFERENCE_FAIL, "CP_role")
        assert exhausted([*issues, other], summaries) == ("L2", "G3")


def _menu(graph):
    return check_menu_plan(graph.sc, graph.idx, graph.view)


def _bind(data):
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


def _bands():
    low = dict(op="tier_cmp", var="CS_mind", cmp="eq", value=0)
    return low, dict(op="not", arg=low)


def _check_menu_repair(graph, helpers, length):
    (issue,) = _menu(graph)
    assert issue.code == codes.E_NO_MENU_PLAN
    client = _text(_label("AC_a__enter/outcome/success/text", "脚下有水。"))
    directive = _decide(graph, [issue], client)
    assert directive.level == "T"
    payload = json.loads(client.calls[0].user_prompt)
    histories = payload["diagnostics"]["histories"]
    assert [h["safe_positions_worst_turns"] for h in histories] == [{"1": 1}, {"2": 1}]
    assert all(len(h["observed_slots"]) == length for h in histories)
    assert histories[0]["observations"] == histories[1]["observations"]
    assert all(s["slot"] != "SC_a/first_visit" for s in payload["target"]["slots"])
    updated, _ = apply_patch_set(graph.sc, directive.patch_set)
    assert strip_texts(updated) == strip_texts(graph.sc)
    assert not _menu(_graph(helpers, updated.model_dump(mode="json", by_alias=True)))
    stop = _decide(graph, [issue], FakeLLMClient([]), attempts=3)
    assert (stop.level, stop.target_layer) == ("L2", "G3")


def test_menu_history_can_be_distinguished_by_an_earlier_outcome(helpers):
    _, menu = helpers
    _check_menu_repair(_graph(helpers, menu._split(extra_turn=True)), helpers, 3)


def test_distinct_opening_changes_tie_break_then_repair_restores_safety(helpers):
    # RFC §3.4 同文开局只能共同绕行，区分开局后第一档会优先走同分的进门。
    h, menu = helpers
    data = menu._split()
    _bind(data)
    low, high = _bands()
    actions = data["scenes"][0]["actions"]
    actions[0].update(visible_when=low, label=h.variants("进门"))
    other = h.action("AC_a__other", effects=[h.e_end("ED_fail")], visible=high)
    other.update(label=h.variants("进门"))
    actions.extend([other, h.action("AC_a__detour", effects=[h.e_move("SC_f")])])
    data["scenes"].append(
        dict(
            id="SC_f",
            act="AT_one",
            kind="normal",
            text=dict(first_visit=h.variants("出口"), revisit=h.variants("出口")),
            actions=[menu._exit("f", "左", True)],
        )
    )
    assert not _menu(_graph(helpers, data))
    data["scenes"][0]["text"]["first_visit"].insert(0, {"when": low, "text": "雨停了。"})
    _check_menu_repair(_graph(helpers, data), helpers, 2)


def test_no_differing_observed_slot_means_no_text_repair(helpers):
    h, _ = helpers
    low, high = _bands()
    scenes = {"SC_a": []}
    for name, win, lose in [("b", low, high), ("c", high, low)]:
        scenes["SC_a"].append(h.action(f"AC_a__{name}", effects=[h.e_move("SC_" + name)]))
        scenes["SC_" + name] = [
            h.action(f"AC_{name}__exit", visible=win, effects=[h.e_end("ED_safe")]),
            h.action(f"AC_{name}__fail", visible=lose, effects=[h.e_end("ED_fail")]),
        ]
    data = h.mk(scenes)
    _bind(data)
    graph = _graph(helpers, data)
    (issue,) = _menu(graph)
    assert issue.trace == [] and len(issue.refs) == 3
    directive = _decide(graph, [issue], FakeLLMClient([]))
    assert (directive.level, directive.target_layer) == ("L2", "G3")


def test_p95_allows_only_measured_combinations(source):
    issue = _issue(codes.metric_code("turn_chars_p95", True))
    slot = "AC_a__inspect/outcome/success/text"
    turns = [
        {
            "count": 500,
            "chars": 380,
            "slots": [
                {"slot": slot, "variant_index": 0, "chars": 120, "budget": 90},
                {"slot": "SC_a/first_visit", "variant_index": 0, "chars": 220, "budget": 210},
                {"slot": "SC_b/first_visit", "variant_index": 0, "chars": 40, "budget": 50},
            ],
        }
    ]
    client = _text(_label(slot, "船身轻晃。"))
    assert _decide(source, [issue], client, turn_feedback=turns).level == "T"
    payload = json.loads(client.calls[0].user_prompt)
    assert payload["diagnostics"]["overlong_turns"] == turns
    assert len(payload["target"]["slots"]) == 3
    with pytest.raises(PatchScopeError):
        _decide(source, [issue], _text(_label()), turn_feedback=turns)


def test_structural_repair_reads_contract_and_only_local_slice(source):
    scene = source.sc.scenes[0]
    contract = SceneContract(
        scene=scene.id,
        act=scene.act,
        kind=scene.kind,
        summary="上船",
        exits=[],
        related_facts=["FC_a"],
        must_provide=[],
        choice_points=["CP_mid"],
        budgets=dict(
            min_actions=1,
            max_actions=8,
            max_effectful_once=2,
            max_local_knowledge=1,
            max_local_flags=1,
            max_time_cost=1,
            allowed_tiered=[],
        ),
        interactables=[],
        expected_entry="岸边",
        tone_beat="setup",
    )
    client = FakeLLMClient(
        [
            dict(
                mode="structural",
                scope="SC_a",
                ops=[dict(op="set_field", target="AC_a__inspect", field="time_cost", value=1)],
            )
        ]
    )
    decide_repair(
        strip_texts(source.sc),
        [_issue(codes.E_DEAD_ACTION, "AC_a__inspect")],
        llm_client=client,
        run_id="offline",
        retries_in_stage=0,
        contracts=[contract],
    )
    payload = json.loads(client.calls[0].user_prompt)
    assert payload["contract"] == contract.model_dump(mode="json")
    assert [s["id"] for s in payload["target"]["scenes"]] == ["SC_a"]
    assert "truth" not in payload["target"] and "AC_c__east" not in client.calls[0].user_prompt
