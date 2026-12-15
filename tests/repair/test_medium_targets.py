"""《回廊留影所》按真实绑定重放。离线答卷仅检验读写边界与统计路径。"""

import json
import re
from pathlib import Path

import pytest

from aimud.archetypes import InvestigationPlugin
from aimud.compiler.choice_targets import resolve_targets
from aimud.compiler.common import GateError, envelope
from aimud.compiler.g6_render import check_part, render_jobs, render_part, split_part
from aimud.compiler.planner.intent import Intent
from aimud.compiler.planner.lowering import materialize
from aimud.compiler.planner.semantic import Semantic
from aimud.contracts import issues
from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.meta import RULES_VERSION, Catalog
from aimud.contracts.patch import PatchSet
from aimud.contracts.pipeline import (
    LayerEnvelope,
    StructuralScenario,
    TextRenderBundle,
    assemble_scenario,
    extract_text_bundle,
)
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.llm import FakeLLMClient
from aimud.orchestrator.pipeline import Review
from aimud.repair import apply_patch_set, decide_repair
from aimud.text_gates.blind_test import run_paired_trials
from aimud.text_gates.witness import build_witnesses
from aimud.validator import validate

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "docs/reports/live-compile-2026-12-14/v2-live-medium-s1"
TARGETS = {
    "AC_enlarger__left": "第一张",
    "AC_enlarger__right": "第二张",
    "AC_enlarger__middle": "第三张",
}


def read(prefix):
    (path,) = LIVE.glob(prefix + "*.json")
    return path.read_bytes()


def test_binding_requires_agreement_not_the_answer_or_menu_order():
    draft = LayerEnvelope[StructuralScenario].model_validate_json(read("G5.5-")).content
    intent = LayerEnvelope[Semantic].model_validate_json(read("G1-")).content.intent
    assert resolve_targets(draft, intent) == {"CP_crop": TARGETS}
    assert not resolve_targets(draft, intent, ["第二张"])
    q = next(q for q in intent.questions if q.id == "CP_crop")
    cp = next(cp for cp in draft.structure.archetype_data.choice_points if cp.id == q.id)
    cp.candidates.reverse()
    # 中文短词也可能自泄物理特征。两条逐项的序号证据优先于原命题措辞。
    raw = json.dumps(
        [draft.model_dump(mode="json"), intent.model_dump(mode="json")], ensure_ascii=False
    )
    for c, name in zip(q.candidates, ("纸左镜右", "纸右镜右", "纸左镜左"), strict=True):
        raw = raw.replace(c.proposition, "取下" + name + "的相纸").replace(c.value, name)
    doc, story = json.loads(raw)
    draft = StructuralScenario.model_validate(doc)
    q = next(q for q in story["questions"] if q["id"] == "CP_crop")
    q["candidates"].reverse()
    q["answer"] = "纸左镜左"
    q["observations"][0]["claim"] += "三张依次纸左镜右、纸右镜右、纸左镜左。"
    assert resolve_targets(draft, Intent.model_validate(story)) == {"CP_crop": TARGETS}
    obs = q["observations"][0]
    obs["cells"]["纸左镜左"]["reason"] = "第二张与样片方向相反。"
    assert not resolve_targets(draft, Intent.model_validate(story))
    q["observations"].pop(0)
    assert not resolve_targets(draft, Intent.model_validate(story))


@pytest.fixture(scope="module")
def live():
    sc = Scenario.model_validate_json(read("assembled-clean"))
    draft = LayerEnvelope[StructuralScenario].model_validate_json(read("G5.5-"))
    intent = LayerEnvelope[Semantic].model_validate_json(read("G1-")).content.intent
    targets = resolve_targets(draft.content, intent)
    catalog = Catalog.model_validate_json((ROOT / "fixtures/catalog/v1.frozen.json").read_bytes())
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    report, graph = validate(sc, MEDIUM_SCALE, metrics, InvestigationPlugin(MEDIUM_SCALE), catalog)
    assert report.passed and graph is not None
    g3 = envelope("G5.5", materialize(draft.content).graph, [draft.content_hash])
    jobs = render_jobs(draft, g3, graph, catalog=catalog, choice_targets=targets)
    (joint,) = (job for job in jobs if job.scope == "questions-CP_crop")
    scene = next(job for job in jobs if job.scope == "SC_enlarger")
    assert {
        r["slot"].partition("/")[0]: r["subject"] for r in scene.payload["slots"] if "subject" in r
    } == TARGETS
    return sc, graph, targets, joint


def test_old_candidates_rejected_before_blind_and_new_labels_bind_by_action(live):
    sc, _, _, joint = live
    for i in range(3, 8):
        old = LayerEnvelope[TextRenderBundle].model_validate_json(read(f"G6-{i:02}-")).content
        with pytest.raises(GateError, match=issues.E_CP_CANDIDATES):
            check_part(joint, split_part(joint, old))
    part = split_part(joint, extract_text_bundle(sc))
    for i, v in enumerate(part.variants):
        if subject := TARGETS.get(v.slot.removesuffix("/label")):
            part.variants[i] = v.model_copy(update={"text": f"取下{subject}相纸"})
    client = FakeLLMClient([part.model_dump(mode="json")])
    render_part(joint, llm_client=client, run_id="medium")
    prompt = client.calls[0].user_prompt
    assert all(f'"{key}"' not in prompt for key in ("is_correct", "answer", "cells"))
    groups = json.loads(prompt)["candidate_groups"]
    assert [q["targets"] for q in groups if "targets" in q] == [TARGETS]
    index = next(i for i, v in enumerate(part.variants) if v.slot == "AC_enlarger__middle/label")
    marked = part.variants[index]
    for bad in ("取下第一张相纸", "取下第三张和第一张相纸"):
        part.variants[index] = marked.model_copy(update={"text": bad})
        with pytest.raises(GateError, match=issues.E_CP_CANDIDATES):
            check_part(joint, part)
    part.variants[index] = marked.model_copy(update={"text": "贴回第三张相纸"})
    with pytest.raises(GateError, match="相同句式"):
        check_part(joint, part, align_groups={"CP_crop"})
    # 单槽风格或剧透修复无权改写整题，标的仍须保持。
    part.variants[index] = marked.model_copy(update={"text": "取下第三张照片"})
    check_part(joint, part)


@pytest.mark.parametrize("round_number", [3, 4])
def test_m8_maps_only_leaking_labels_and_keeps_other_witnesses(live, round_number):
    sc, graph, targets, joint = live
    review = LayerEnvelope[Review].model_validate_json(read(f"G7/{round_number:02}-")).content
    if round_number == 4:
        sc, _ = apply_patch_set(
            sc, PatchSet.model_validate(json.loads(read("patches/patch-03-"))["patch"])
        )

    def respond(request):
        payload = json.loads(request.user_prompt)
        (q,) = payload["diagnostics"]["questions"]
        assert q["labels_only"] and q["targets"] == TARGETS
        assert len(q["journals"]) == 5
        assert {r["slot"] for r in payload["target"]["slots"]} == {a + "/label" for a in TARGETS}
        return dict(
            scope=payload["scope"],
            mode="text_only",
            ops=[
                dict(
                    op="set_text_slot",
                    slot=action + "/label",
                    variant_index=0,
                    text="取下" + subject + "相纸",
                )
                for action, subject in q["targets"].items()
            ],
        )

    decision = decide_repair(
        sc,
        review.issues,
        llm_client=FakeLLMClient(respond),
        run_id="crop",
        retries_in_stage=0,
        blind_summaries=review.summaries,
        analysis=graph,
        choice_targets=targets,
    )
    fixed, _ = apply_patch_set(sc, decision.patch_set)
    check_part(joint, split_part(joint, extract_text_bundle(fixed)), align_groups={"CP_crop"})
    before = build_witnesses(sc, build_index(sc), graph)
    after = build_witnesses(fixed, build_index(fixed), graph)
    assert sc.qualities == fixed.qualities and sc.structure == fixed.structure
    assert before["CP_crop"].notes == after["CP_crop"].notes
    assert all(before[k] == after[k] for k in ("CP_bag", "CP_role"))

    def pick(req):
        data = json.loads(req.user_prompt)
        assert set(data) <= {"options", "notes"}
        if "notes" not in data:
            return {"pick": 0}
        # 仅识别这份归档的两列观察，验证玩家可见材料能恢复唯一物件。没有向桩提供正确位。
        paper = next(t for t in data["notes"] if "显影夹三张相纸从左到右" in t)
        mirror = next(t for t in data["notes"] if "样片相纸侧" in t)
        (sample,) = re.findall(r"样片相纸侧在([左右])、镜中侧在([左右])", mirror)
        pairs = zip(
            re.findall(r"([左右])腕", paper), re.findall(r"([左右])腕", mirror), strict=True
        )
        (ordinal,) = [i for i, pair in zip("一二三", pairs, strict=True) if pair == sample]
        return {"pick": data["options"].index(f"取下第{ordinal}张相纸")}

    cp = next(cp for cp in sc.structure.archetype_data.choice_points if cp.id == "CP_crop")
    result = run_paired_trials(
        cp, after[cp.id], seed=sc.meta.seed, llm_client=FakeLLMClient(pick), run_id="crop"
    )
    (summary,) = result.summaries
    assert (summary.with_notes_hits, summary.options_only_hits) == (9, 3)
    assert not result.issues


def test_spoiler_repair_reads_only_granted_notes_and_deduplicates_forbidden_facts(live):
    _, graph, _, _ = live
    draft = LayerEnvelope[StructuralScenario].model_validate_json(read("G5.5-")).content
    initial = LayerEnvelope[TextRenderBundle].model_validate_json(read("G6-01-")).content
    sc = assemble_scenario(draft, initial)
    review = LayerEnvelope[Review].model_validate_json(read("G7/01-")).content
    patch = json.loads(read("patches/patch-01-"))["patch"]
    contracts = materialize(draft).graph.contracts

    def proposal(rules):
        client = FakeLLMClient([patch])
        decide_repair(
            sc,
            review.issues,
            llm_client=client,
            run_id="spoilers",
            retries_in_stage=0,
            analysis=graph,
            contracts=rules,
        )
        return json.loads(client.calls[0].user_prompt)["target"]

    target = proposal(contracts)
    forbidden = {f.id: f.statement for f in sc.truth.facts if f.id != "FC_duties"}
    assert target["forbidden_facts"] == forbidden
    assert target["grant_journals"] == {"KN_duties": initial.journals["KN_duties"]}
    assert len(target["slots"]) == 8
    for row in target["slots"]:
        assert row["op"] == "set_text_slot"
        assert row["do_not_reveal"] == list(forbidden)
        assert row["grants_knowledge"] == ["KN_duties"]
    # 场景合同禁止该事实时，即使行动授予也不能传给修复器作对照。
    blocked = proposal([c.model_copy(update={"must_not_reveal": ["FC_duties"]}) for c in contracts])
    assert "grant_journals" not in blocked
    assert all(
        "FC_duties" in r["do_not_reveal"] and "grants_knowledge" not in r for r in blocked["slots"]
    )
