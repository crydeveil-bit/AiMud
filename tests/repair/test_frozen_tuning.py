"""《门厅刻痕》只读归档。复现审稿定位和写权限，不模拟模型质量。"""

import json
from itertools import batched
from pathlib import Path

import pytest

from aimud.archetypes import InvestigationPlugin
from aimud.contracts import issues as codes
from aimud.contracts.config import SMALL_SCALE, release_metrics_config
from aimud.contracts.issues import Issue
from aimud.contracts.meta import RULES_VERSION, Catalog
from aimud.contracts.patch import PatchSet
from aimud.contracts.pipeline import BlindInferenceSummary, content_digest
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.llm import FakeLLMClient
from aimud.repair import PatchScopeError, apply_patch_set, decide_repair
from aimud.text_gates.dispatch import site
from aimud.text_gates.guidance import slot_rules
from aimud.text_gates.model_gates import run_model_gates
from aimud.text_gates.witness import build_witnesses
from aimud.validator import validate

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "docs/reports/live-compile-2026-12-14/v2-live-small-s1-frozen"


def _read(prefix):
    return json.loads(next(LIVE.glob(prefix + "-*.json")).read_bytes())


@pytest.fixture(scope="module")
def frozen():
    sc = Scenario.model_validate(json.loads((LIVE / "frozen.json").read_bytes())["scenario"])
    catalog = Catalog.model_validate_json((ROOT / "fixtures/catalog/v1.frozen.json").read_bytes())
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    report, graph = validate(sc, SMALL_SCALE, metrics, InvestigationPlugin(SMALL_SCALE), catalog)
    assert report.passed and graph is not None
    return sc, graph


def test_spoiler_batches_map_all_archived_hits_to_m2_slots(frozen):
    # 归档只保存补丁后的正文，用原始命中位置注入故障，不推定误报率。
    sc, graph = frozen
    groups = {}
    for key, rule in slot_rules(sc, graph).items():
        if rule["sampled"] and rule["allowed_facts"] is not None:
            groups.setdefault(tuple(rule["allowed_facts"]), []).append(key)
    batches = {
        "spoiler/" + content_digest(chunk): (chunk, allowed)
        for allowed, keys in groups.items()
        for chunk in batched(keys, 12)
    }
    scopes = {
        e["scope"]
        for line in (LIVE / "events.jsonl").read_bytes().splitlines()
        if (e := json.loads(line))["event"] == "request" and e["prompt"] == "M12a/spoiler.v1"
    }
    assert scopes == batches.keys() and len(scopes) == 15
    assert {k: len(v) for k, v in groups.items()} == {(): 158, ("FC_mark",): 3}
    issues = [Issue.model_validate(row) for row in _read("G7/01")["content"]["issues"]]
    hits = {(i.refs[0], int(i.refs[1])) for i in issues}
    assert len(hits) == 28 and len(hits.intersection(groups[()])) == 25

    def review(request):
        if request.prompt_version == "M12a/interactables.v1":
            return {"undeclared": []}
        payload = json.loads(request.user_prompt)
        if site.get().scope not in batches:
            # 旧批次的最后一片可能与新纳入的固定槽共用授权，应按实际槽重建。
            return {
                "flagged": [
                    item["id"]
                    for item in payload["items"]
                    if (item["slot"], item["variant_index"]) in hits
                ]
            }
        rows, allowed = batches.pop(site.get().scope)
        assert payload["forbidden_facts"] == [
            f.statement for f in sc.truth.facts if f.id not in allowed
        ]
        assert len(rows) == len(payload["items"])
        return {"flagged": [i for i, key in enumerate(rows) if key in hits]}

    result = run_model_gates(
        sc, build_index(sc), graph, contracts=[], llm_client=FakeLLMClient(review), run_id="live"
    )
    assert result == [
        issue.model_copy(
            update={
                "message": (
                    "本槽允许复述许可事实，只去掉超出许可的推断、规律或反转，"
                    "保留原有授证和行动后果。"
                )
            }
        )
        if (issue.refs[0], int(issue.refs[1])) in groups[("FC_mark",)]
        else issue
        for issue in issues
    ]
    assert all(len(rows) < 12 for rows, _ in batches.values())


@pytest.fixture(scope="module")
def leak(frozen):
    # 回填第 5 轮候选。旧笔记未归档，保留冻结版笔记，仅复用真实盲测统计。
    sc, graph = frozen
    sc, _ = apply_patch_set(sc, PatchSet.model_validate(_read("patches/patch-05")["patch"]))
    data = _read("G7/07")["content"]
    issues = [Issue.model_validate(i) for i in data["issues"]]
    summaries = [BlindInferenceSummary.model_validate(s) for s in data["summaries"]]
    patch = _read("patches/patch-06")["patch"]
    return sc, graph, issues, summaries, patch["ops"]


def _repair(leak, ops, **stats):
    sc, graph, issues, summaries, _ = leak
    client = FakeLLMClient([dict(mode="text_only", scope="global", ops=ops)])
    directive = decide_repair(
        sc,
        issues,
        llm_client=client,
        analysis=graph,
        blind_summaries=[summaries[0].model_copy(update=stats), summaries[1]],
        run_id="archive",
        retries_in_stage=0,
    )
    return directive.patch_set, json.loads(client.calls[0].user_prompt)


def test_option_leaks_read_witness_notes_without_exposing_truth_or_unlocking_journal(frozen):
    # 第 6 轮原文未归档，沿用冻结版文本和真实路径，注入当轮两题 9:7 统计。
    sc, graph = frozen
    report = _read("G7/06")["content"]
    issues = [Issue.model_validate(i) for i in report["issues"]]
    summaries = [BlindInferenceSummary.model_validate(s) for s in report["summaries"]]
    assert [i.code for i in issues] == [codes.M_OPTION_LEAK] * 2
    assert [(s.with_notes_hits, s.options_only_hits) for s in summaries] == [(9, 7)] * 2
    ops = _read("patches/patch-05")["patch"]["ops"]
    subject = sc, graph, issues, summaries, ops
    patch, data = _repair(subject, ops)
    assert patch.scope == "global"
    assert {row["slot"] for row in data["target"]["slots"]} == {op["slot"] for op in ops}
    witnesses = build_witnesses(sc, build_index(sc), graph)
    questions = data["diagnostics"]["questions"]
    assert {q["id"] for q in questions} == {"CP_mid", "CP_final"}
    for q in questions:
        witness = witnesses[q["id"]]
        assert set(q) == {"id", "labels", "labels_only", "journals"} and q["labels_only"]
        assert q["journals"] == dict(zip(witness.knowledge_ids, witness.notes, strict=True))
        assert tuple(label["text"] for label in q["labels"]) == witness.labels
    with pytest.raises(PatchScopeError):
        _repair(subject, [dict(op="set_journal", knowledge="KN_mark", journal="禁止修改")])


def test_gap_only_repair_keeps_shared_notes_and_final_blind_materials(leak):
    sc, graph, issues, summaries, ops = leak
    assert [i.code for i in issues] == [codes.M_BLIND_INFERENCE_FAIL, codes.M_OPTION_LEAK]
    assert (summaries[0].with_notes_hits, summaries[0].options_only_hits) == (9, 8)
    patch, data = _repair(leak, ops[:-1])
    (q,) = data["diagnostics"]["questions"]
    assert q["labels_only"] and q["id"] == "CP_mid"
    assert set(q["journals"]) == {"KN_mark"} and set(q["evidence"]) == {"FC_mark"}
    assert "grant_outcomes" not in data["diagnostics"]
    assert {row["slot"] for row in data["target"]["slots"]} == {op["slot"] for op in ops[:-1]}
    changed, _ = apply_patch_set(sc, patch)
    before = build_witnesses(sc, build_index(sc), graph)
    after = build_witnesses(changed, build_index(changed), graph)
    assert before["CP_final"] == after["CP_final"]
    assert before["CP_mid"].labels != after["CP_mid"].labels
    with pytest.raises(PatchScopeError):
        _repair(leak, ops)  # 归档原补丁最后一项越权重写共享笔记。
    with pytest.raises(PatchScopeError):
        _repair(leak, [dict(ops[0], slot="AC_a0_n4__north/label")])


@pytest.mark.parametrize(("n", "notes", "restricted"), [(9, 6, True), (9, 5, False), (8, 6, False)])
def test_labels_only_requires_significant_notes_in_full_trial(leak, n, notes, restricted):
    _, data = _repair(leak, leak[-1][:1], n_trials=n, with_notes_hits=notes, options_only_hits=6)
    writable = any(row.get("knowledge") == "KN_mark" for row in data["target"]["slots"])
    assert writable != restricted


def test_shared_note_is_writable_for_another_question_missing_evidence(leak):
    sc, graph, issues, summaries, ops = leak
    other = issues[0].model_copy(update={"refs": ["CP_final"]})
    poor = summaries[1].model_copy(
        update={"with_notes_hits": 5, "options_only_hits": 2, "passed_inference": False}
    )
    mixed = sc, graph, [*issues, other], [summaries[0], poor], ops
    _, data = _repair(mixed, ops)
    restricted = [q["id"] for q in data["diagnostics"]["questions"] if q.get("labels_only")]
    assert restricted == ["CP_mid"]
    assert any(row.get("knowledge") == "KN_mark" for row in data["target"]["slots"])
