"""RFC §2.1 五次正式矩阵复验。执行 uv run pytest tests/compiler/offline_g6_medium.py -q -s。"""

from pathlib import Path

import pytest

from aimud.compiler.common import GateError, envelope
from aimud.compiler.g6_budget import overlong_turns
from aimud.compiler.g6_render import bind_terms, check_part, combine_parts, render_jobs, split_part
from aimud.contracts import issues
from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.meta import RULES_VERSION
from aimud.contracts.pipeline import (
    BoundMacroRefs,
    G3Artifact,
    LayerEnvelope,
    SceneContract,
    assemble_scenario,
    content_digest,
    extract_text_bundle,
    materialize_structural_preview,
    strip_texts,
)
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.sim import check
from aimud.text_gates import run_text_code_gates
from aimud.text_gates.witness import build_witnesses
from aimud.validator import InvestigationPlugin, check_menu_plan, validate

from .sample import CATALOG

SOURCE = Path(__file__).parents[2] / "fixtures/handwritten_medium/scenario.json"


def _analysis(sc):
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    report, graph = validate(sc, MEDIUM_SCALE, metrics, InvestigationPlugin(MEDIUM_SCALE), CATALOG)
    assert report.passed and graph is not None, report.issues
    assert graph.state_count == 24812 and dict(report.stats)["edge_count"] == 118198
    return graph


def _jobs(sc):
    # 本实验用原件校准局部检查，不给模型发原文。为题组单独补齐语义种子与合成合同。
    draft = strip_texts(sc)
    contracts = []
    interactive = {"SC_window": "EN_bag", "SC_enlarger": "EN_film", "SC_type": "EN_mother"}
    aims = {
        "CP_bag": "对照袋样领取相袋",
        "CP_crop": "选择要放大的底片区段",
        "CP_role": "在合影背面补排孟芸的工种",
    }
    for cp in sc.structure.archetype_data.choice_points:
        scene = next(s for s in draft.scenes if s.id == cp.scene)
        seeds = {c.action: c.value for c in cp.candidates}
        for action in scene.actions:
            if action.id in seeds:
                action.label[:] = [
                    v.model_copy(update={"seed": f"{aims[cp.id]}，候选为{seeds[action.id]}"})
                    for v in action.label
                ]
        size = len(scene.actions)
        contracts.append(
            SceneContract.model_validate(
                dict(
                    scene=scene.id,
                    act=scene.act,
                    kind=scene.kind,
                    summary=aims[cp.id],
                    exits=[],
                    related_facts=[],
                    must_provide=[],
                    choice_points=[cp.id],
                    budgets=dict(
                        min_actions=size,
                        max_actions=size,
                        max_effectful_once=size,
                        max_local_knowledge=0,
                        max_local_flags=0,
                        max_time_cost=1,
                        allowed_tiered=[],
                    ),
                    interactables=[interactive[scene.id]],
                    expected_entry="先读已经取得的笔记",
                    tone_beat="reveal",
                )
            )
        )
    g3 = G3Artifact(
        contracts=contracts,
        bound_macro=BoundMacroRefs(entry_slot_bindings={}, bound_global_events=[]),
    )
    graph = LayerEnvelope[G3Artifact](
        layer="G3",
        content=g3,
        content_hash=content_digest(g3),
        parents=[],
        prompt_version="offline",
        model_id="fixture",
        created_at="2026-12-14T00:00:00Z",
    )
    preview = materialize_structural_preview(draft)
    jobs = render_jobs(envelope("G5.5", draft, []), graph, _analysis(preview), catalog=CATALOG)
    assert len(jobs) == 32 and jobs[0].joint
    assert len(jobs[0].payload["candidate_groups"]) == 3
    assert {"KN_holes", "KN_seam", "KN_index"} <= set(jobs[0].journal_ids)
    assert assemble_scenario(draft, extract_text_bundle(sc)).model_dump() == sc.model_dump()
    return jobs


def _mutant(sc, kind):
    if kind == "order":
        copy = sc.model_copy(deep=True)
        acts = next(s.actions for s in copy.scenes if s.id == "SC_stage")
        assert (acts[0].id, acts[5].id) == ("AC_stage__order", "AC_stage__test")
        acts[0], acts[5] = acts[5], acts[0]
        return copy
    part = extract_text_bundle(sc)
    if kind == "notes":
        part.journals.update(dict.fromkeys(part.journals, "纸上留着一行墨迹。"))
    if kind == "labels":
        ids = {
            c.action + "/label"
            for cp in sc.structure.archetype_data.choice_points
            for c in cp.candidates
        }
        part.variants[:] = [
            v.model_copy(update={"text": ""}) if v.slot in ids else v for v in part.variants
        ]
    if kind == "length":
        for i, v in enumerate(part.variants):
            if v.slot.endswith("/first_visit"):
                text = "云" * 220
            elif "/outcome/" in v.slot:
                text = "雾" * 120
            elif v.slot.startswith("EV_"):
                text = "雨" * 100
            else:
                continue
            part.variants[i] = v.model_copy(update={"text": text})
    result = assemble_scenario(strip_texts(sc), part)
    assert strip_texts(result) == strip_texts(sc)
    return result


def _check_parts(jobs, sc):
    bundle = extract_text_bundle(sc)
    parts = [split_part(j, bundle) for j in jobs]
    locked = combine_parts([p for j, p in zip(jobs, parts, strict=True) if j.joint])
    for job, part in zip(jobs, parts, strict=True):
        check_part(bind_terms(job, locked), part)
    assert assemble_scenario(strip_texts(sc), combine_parts(parts)).model_dump() == sc.model_dump()


def test_medium_faults():
    source = Scenario.model_validate_json(SOURCE.read_bytes())
    jobs = _jobs(source)
    original = None
    for kind, expected in (
        ("original", (1.0, 0.844, 0.844, 96, 1)),
        ("order", (0.338, 0.182, 0.182, 97, 0)),
        ("notes", (1.0, 0.844, 0.844, 96, 1)),
        ("labels", (1.0, 0.844, 0.844, 96, 1)),
        ("length", (1.0, 0.844, 0.844, 440, 0)),
    ):
        sc = _mutant(source, kind)
        analysis = _analysis(sc)
        idx = build_index(sc)
        witnesses = build_witnesses(sc, idx, analysis)
        if kind == "original":
            original = witnesses
        elif kind == "order":
            assert witnesses == original
        assert not run_text_code_gates(sc, idx, analysis)
        assert not check_menu_plan(sc, idx, analysis)
        if kind in {"labels", "notes"}:
            code = issues.E_TEXT_EMPTY if kind == "labels" else issues.E_RENDER_INCOMPLETE
            with pytest.raises(GateError, match=code):
                _check_parts(jobs, sc)
        elif kind != "order":
            _check_parts(jobs, sc)
        if kind == "length":
            rows = overlong_turns(sc, analysis, catalog=CATALOG)
            assert any(r["chars"] == 440 for r in rows)
            assert all(sum(s["budget"] for s in r["slots"]) <= 350 for r in rows)
            print(f"overlong={len(rows)} groups, {sum(r['count'] for r in rows)} turns")
        report = check(sc, catalog=CATALOG, scale=MEDIUM_SCALE, full_text=True)
        stats = dict(report.stats)
        got = tuple(
            stats[k]
            for k in (
                "informed_true_rate",
                "knowledge_gap",
                "strong_knowledge_gap",
                "turn_chars_p95",
                "release_eligible",
            )
        )
        print(kind, got, flush=True)
        assert got == pytest.approx(expected) and stats["debug"] == 0
