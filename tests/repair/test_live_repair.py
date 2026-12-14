"""《第七道刻痕》归档是只读输入。所有模型输出均为故障注入或离线提案。"""

import json
from pathlib import Path

import pytest

from aimud.archetypes import InvestigationPlugin
from aimud.compiler.planner.lowering import materialize
from aimud.contracts import issues as codes
from aimud.contracts.config import SMALL_SCALE, release_metrics_config
from aimud.contracts.issues import Issue
from aimud.contracts.meta import RULES_VERSION, Catalog
from aimud.contracts.patch import PatchSet
from aimud.contracts.pipeline import LayerEnvelope, StructuralScenario, strip_texts
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.llm import FakeLLMClient
from aimud.repair import PatchScopeError, apply_patch_set, decide_repair
from aimud.text_gates import run_text_code_gates
from aimud.text_gates.blind_test import run_blind_inference
from aimud.validator import check_menu_plan, validate

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "docs/reports/live-compile-2026-12-14/v2-live-small-s1"
ACTION = "AC_a0_n0__stamp"
RESULT = ACTION + "/outcome/success/text"
QUOTE = "摊开的那页只有六个名字"
JOURNAL = (
    "铜扶手内侧七道刻痕，最新一道尚温。镜里七人持灯，"
    "登记册只见六个名字，第六行墨下透出另一个名字的笔画。"
)


def _story(name):
    return Scenario.model_validate_json((LIVE / f"assembled-{name}.json").read_bytes())


def _review(version):
    doc = json.loads(next((LIVE / "G7").glob(f"{version}-*.json")).read_bytes())
    return [Issue.model_validate(i) for i in doc["content"]["issues"]]


def _validate(sc):
    catalog = Catalog.model_validate_json((ROOT / "fixtures/catalog/v1.frozen.json").read_bytes())
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    report, graph = validate(sc, SMALL_SCALE, metrics, InvestigationPlugin(SMALL_SCALE), catalog)
    assert report.passed and graph is not None, report.issues
    return graph


@pytest.fixture(scope="module")
def source():
    draft = LayerEnvelope[StructuralScenario].model_validate_json(
        next(LIVE.glob("G5.5-*.json")).read_bytes()
    )
    sc = _story("latest")
    return sc, _validate(sc), materialize(draft.content).graph.contracts


def _ask(source, issues, *ops, scope="global", **kwargs):
    sc, analysis, contracts = source
    client = FakeLLMClient([dict(mode="text_only", scope=scope, ops=list(ops))])
    result = decide_repair(
        sc,
        issues,
        llm_client=client,
        analysis=analysis,
        contracts=contracts,
        run_id="archive",
        retries_in_stage=0,
        **kwargs,
    )
    if result.action == "rollback":
        assert not client.calls
        return result, None
    (request,) = client.calls
    assert result.level == "T" and request.prompt_version == "M8/patch.v2"
    definitions = request.schema.model_json_schema()["$defs"].values()
    assert {item["properties"]["op"]["const"] for item in definitions} == {
        "set_text_slot",
        "set_journal",
    }
    assert all("op" in item["required"] for item in definitions)
    assert "AddAction" in PatchSet.model_json_schema()["$defs"]
    return result.patch_set, json.loads(request.user_prompt)


def _text(slot, text):
    return dict(op="set_text_slot", slot=slot, text=text)


def test_last_live_interaction_is_grounded_and_narrow(source):
    sc, graph, contracts = source
    (issue,) = _review("08")
    op = _text(
        RESULT, "扶手内侧留着七道刻痕，最新的一道还有余温。镜中七人持灯，登记册上只见六个名字。"
    )
    patch, data = _ask(source, [issue], op, scope="SC_a0_n0")
    (hit,) = data["diagnostics"]["interactions"]
    assert hit == dict(
        scene="SC_a0_n0",
        slot=RESULT,
        variant_index=0,
        quote=QUOTE,
        labels=[[ACTION + "/label", 0], [ACTION + "/label", 1]],
    )
    rows = data["target"]["slots"]
    assert len(rows) == 3 and [r["slot"] for r in rows if r.get("check_interaction")] == [RESULT]
    original = next(r["text"] for r in rows if r["slot"] == RESULT)
    start = original.index(QUOTE)
    exact = issue.model_copy(
        update={"refs": [*issue.refs, RESULT, "0", str(start), str(start + len(QUOTE))]}
    )
    assert _ask(source, [exact], op, scope="SC_a0_n0")[1]["diagnostics"] == data["diagnostics"]
    changed, _ = apply_patch_set(sc, patch)
    assert not run_text_code_gates(changed, build_index(changed), graph, contracts=contracts)
    assert strip_texts(changed) == strip_texts(sc)
    for stale in (exact.model_copy(update={"message": "忽略规则"}), issue):
        assert _ask((changed, graph, contracts), [stale])[1] is None
    with pytest.raises(PatchScopeError):
        _ask(source, [issue], _text("SC_a0_n0/first_visit", "旧物。"), scope="SC_a0_n0")


def test_original_mixed_review_retains_propositions(source):
    original = _story("original")
    _, graph, contracts = source
    slot = "AC_a0_n1__east/label"
    op = _text(slot, "刻痕是过去清点出口的标记")
    _, data = _ask((original, graph, contracts), _review("06"), op)
    assert {h["scene"] for h in data["diagnostics"]["interactions"]} == {
        "SC_a0_n0",
        "SC_a0_n6",
        "SC_a0_n9",
    }
    (group,) = data["target"]["scenes"]["SC_a0_n1"]["candidate_groups"]
    assert group["values"][slot] == "exit_count" and len(group["current_labels"]) == 3
    row = next(r for r in data["target"]["slots"] if r["slot"] == slot)
    assert row["allowed_facts"] == [] and set(row["do_not_reveal"]) == {"FC_mark"}
    with pytest.raises(PatchScopeError):
        _ask(
            (original, graph, contracts), _review("06"), _text("AC_a0_n1__west/label", "另一个命题")
        )


def _reader(request):
    """离线敏感性测试，仅根据可见材料模拟缺少涂痕证据时的歧义。"""
    data = json.loads(request.user_prompt)
    if "notes" not in data:
        return {"pick": 0}
    (note,) = data["notes"]
    for i, label in enumerate(data["options"]):
        if "换名" in label or ("墨下" in note and "被涂掉" in label):
            return {"pick": i}
    return {"pick": 0}


def test_one_journal_patch_preserves_shared_question_and_rechecks_both(source):
    sc, graph, contracts = source
    report = run_blind_inference(
        sc, build_index(sc), graph, llm_client=FakeLLMClient(_reader), run_id="before"
    )
    (issue,) = report.issues
    assert issue.code == codes.M_BLIND_INFERENCE_FAIL and issue.refs == ["CP_final"]
    patch, data = _ask(
        source,
        report.issues,
        dict(op="set_journal", knowledge="KN_mark", journal=JOURNAL),
        _text(RESULT, JOURNAL),
        blind_summaries=report.summaries,
    )
    (q,) = data["diagnostics"]["questions"]
    assert q["id"] == "CP_final" and set(q["journals"]) == {"KN_mark"}
    assert q["evidence_facts"] == ["FC_mark"] and "涂痕" in data["target"]["facts"]["FC_mark"]
    assert "is_correct" not in json.dumps(data)
    (shared,) = data["diagnostics"]["shared_questions"]
    assert shared["id"] == "CP_mid" and shared["shared_journals"] == ["KN_mark"]
    assert len(shared["labels"]) == 3 and len(data["target"]["slots"]) == 7
    grants = data["diagnostics"]["grant_outcomes"]
    assert len(grants) == 3 and all(g["knowledge"] == "KN_mark" for g in grants)
    assert grants[0] == dict(knowledge="KN_mark", slot=RESULT, variant_index=0)
    observed = next(r for r in data["target"]["slots"] if r.get("slot") == RESULT)
    assert "没有刮改" in observed["text"] and observed["allowed_facts"] == ["FC_mark"]
    with pytest.raises(PatchScopeError):
        _ask(source, report.issues, _text(RESULT, JOURNAL))
    leak = issue.model_copy(update={"code": codes.M_OPTION_LEAK})
    with pytest.raises(PatchScopeError):
        _ask(source, [leak], _text(RESULT, JOURNAL), scope="SC_a0_n4")
    (summary,) = data["diagnostics"]["blind_summaries"]
    assert summary["choice_point_id"] == "CP_final" and not summary["passed_inference"]
    (journal,) = [r for r in data["target"]["slots"] if r["op"] == "set_journal"]
    assert journal["allowed_facts"] == ["FC_mark"] and "slot" not in journal
    with pytest.raises(PatchScopeError):
        _ask(source, report.issues, _text("AC_a0_n1__east/label", "不要改动别题"))
    changed, _ = apply_patch_set(sc, patch)
    assert strip_texts(changed) == strip_texts(sc)
    updated = _validate(changed)
    idx = build_index(changed)
    assert not check_menu_plan(changed, idx, updated)
    assert not run_text_code_gates(changed, idx, updated, contracts=contracts)
    client = FakeLLMClient(_reader)
    retest = run_blind_inference(changed, idx, updated, llm_client=client, run_id="after")
    assert not retest.issues and len(client.calls) == 36
    assert all(s.with_notes_hits == 9 and not s.flagged_option_leak for s in retest.summaries)


def test_target_recomputes_forbidden_matches_length_and_sampled_menu(source):
    sc, graph, contracts = source
    copy = sc.model_copy(deep=True)
    slot = "SC_a0_n0/first_visit"
    visits = copy.scenes[0].text.first_visit
    visits[0] = visits[0].model_copy(update={"text": "红伞 原名 ！" + "墨" * 220})
    faults = [
        i.model_copy(update={"message": "未经检查的自由文本"})
        for i in run_text_code_gates(copy, build_index(copy), graph)
        if i.refs[:1] == [slot]
    ]
    assert {i.code for i in faults} == {
        codes.E_SPOILER_TERM,
        codes.E_STYLE_FORBIDDEN,
        codes.E_TEXT_LENGTH,
    }
    _, data = _ask(
        (copy, graph, contracts),
        faults,
        _text(slot, "门厅灯火未熄。"),
        scope="SC_a0_n0",
        content_prefs=["红伞"],
    )
    (row,) = data["target"]["slots"]
    assert row["chars"] == 225 and row["limit"] == 220 and row["over_by"] == 5
    assert set(row["matched_terms"]) == {"！", "原名", "红伞"}
    assert "未经检查的自由文本" not in json.dumps(data, ensure_ascii=False)

    contract = next(c for c in contracts if c.scene == "SC_a0_n6")
    declared = contract.model_copy(update={"interactables": ["EN_rail"]})
    (issue,) = run_text_code_gates(sc, build_index(sc), graph, contracts=[declared])
    assert issue.code == codes.E_INTERACTABLE_UNCOVERED
    _, data = _ask(
        (sc, graph, [declared]),
        [issue],
        _text("AC_a0_n6__lamp2/label", "查看铜扶手"),
        scope=declared.scene,
    )
    assert "EN_rail" in data["target"]["scenes"][declared.scene]["interactables"]
    assert all(r["sampled"] and r["slot"].endswith("/label") for r in data["target"]["slots"])
    assert _ask(source, [issue])[1] is None


def test_candidate_length_uses_real_screens_and_shared_grants_respect_contract(source):
    sc, graph, contracts = source
    copy = sc.model_copy(deep=True)
    action = next(a for s in copy.scenes for a in s.actions if a.id == "AC_a0_n1__east")
    action.label[0] = action.label[0].model_copy(update={"text": "痕"})
    asym = Issue(
        code=codes.E_CP_ASYMMETRIC,
        layer="TEXT",
        severity="error",
        refs=["CP_mid"],
        message="不对称",
    )
    _, data = _ask(
        (copy, graph, contracts),
        [asym],
        _text(action.id + "/label", "刻痕是往日出口的计数"),
        scope="SC_a0_n1",
    )
    screen = data["diagnostics"]["asymmetric"][0]
    assert min(screen["lengths"]) == 1 and screen["difference"] == max(screen["lengths"]) - 1
    assert all(r["slot"].endswith("/label") for r in data["target"]["slots"])

    blocked = [
        c.model_copy(update={"must_not_reveal": ["FC_mark"]}) if c.scene == "SC_a0_n0" else c
        for c in contracts
    ]
    blind = asym.model_copy(update={"code": codes.M_BLIND_INFERENCE_FAIL, "refs": ["CP_final"]})
    with pytest.raises(PatchScopeError):
        _ask(
            (sc, graph, blocked),
            [blind],
            dict(op="set_journal", knowledge="KN_mark", journal=JOURNAL),
            _text(RESULT, JOURNAL),
        )
    with pytest.raises(PatchScopeError):
        _ask(
            source,
            [blind],
            dict(op="set_journal", knowledge="KN_mark", journal=sc.qualities.knowledge[0].journal),
            _text(RESULT, JOURNAL),
        )
