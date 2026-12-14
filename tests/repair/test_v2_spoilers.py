"""《环廊取印夜》原始剧透批次与三份补丁。离线复核写作材料与授权，不代替审校。"""

import json
from itertools import batched
from pathlib import Path

import pytest

from aimud.archetypes import InvestigationPlugin
from aimud.compiler.common import envelope
from aimud.compiler.g6_render import render_jobs
from aimud.compiler.planner.lowering import materialize
from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.issues import M_SEMANTIC_SPOILER
from aimud.contracts.meta import RULES_VERSION, Catalog
from aimud.contracts.pipeline import (
    LayerEnvelope,
    StructuralScenario,
    TextRenderBundle,
    assemble_scenario,
    content_digest,
)
from aimud.contracts.scenario import Scenario
from aimud.llm import FakeLLMClient
from aimud.orchestrator.pipeline import Review
from aimud.repair import decide_repair
from aimud.repair.diagnostics import TextFocus, text_target
from aimud.text_gates.guidance import slot_rules
from aimud.validator import validate

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "docs/reports/live-compile-2026-12-14/v2-live-medium-s1-v2"


def read(prefix):
    (path,) = LIVE.glob(prefix + "-*.json")
    return path.read_bytes()


@pytest.fixture(scope="module")
def archive():
    draft = LayerEnvelope[StructuralScenario].model_validate_json(read("G5.5"))
    g3 = envelope("G5.5", materialize(draft.content).graph, [draft.content_hash])
    sc = Scenario.model_validate_json((LIVE / "assembled-final.json").read_bytes())
    catalog = Catalog.model_validate_json((ROOT / "fixtures/catalog/v1.frozen.json").read_bytes())
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    report, graph = validate(sc, MEDIUM_SCALE, metrics, InvestigationPlugin(MEDIUM_SCALE), catalog)
    assert report.passed and graph is not None
    return draft, g3, sc, graph, catalog


def test_only_supplementary_grants_are_marked_and_do_not_duplicate_the_rule(archive):
    draft, g3, sc, graph, catalog = archive
    jobs = render_jobs(draft, g3, graph, catalog=catalog)
    rows = {
        (r["slot"], r["variant_index"]): r
        for j in jobs
        for r in j.payload["slots"]
        if r.get("grants_knowledge")
    }
    final = next(j.payload for j in jobs if j.scope == "global")
    endings = {r["slot"]: r for r in final["slots"] if r["slot"].startswith("ED_")}
    assert endings["ED_portrait/text"]["ending_outcome"] == "escaped_wounded"
    assert not endings["ED_portrait/text"]["common_only"]
    assert endings["ED_late/text"]["common_only"]
    assert set(endings["ED_late/text"]["timeout_acts"]) == {"AT_counter", "AT_darkroom", "AT_hall"}
    assert {e.get("action") for e in final["entrances"]["ED_late"]} == {None, "AC_type__shutter"}
    hits = LayerEnvelope[Review].model_validate_json(read("G7/01")).content.issues
    for issue in hits:
        row = rows[issue.refs[0], int(issue.refs[1])]
        assert row["supplementary"] == row["grants_knowledge"]
        assert "narration_seed" not in row and "调查KN_" not in row["seed"]

    # KN_index 的两条原材料即使通过摘要参与证明，也必须完整保留。
    materials = {"KN_holes", "KN_seam"}
    evidence = {k for k, r in rows.items() if materials.intersection(r["grants_knowledge"])}
    assert evidence and all("supplementary" not in rows[k] for k in evidence)
    rule = next(k for k, r in rows.items() if r.get("supplementary") == ["KN_rule"])
    focus = TextFocus(slots=evidence | {rule}, spoilers=evidence | {rule})
    blocked = [c.model_copy(update={"must_not_reveal": ["FC_rule"]}) for c in g3.content.contracts]
    target, _ = text_target(sc, graph, blocked, focus, [])
    assert set(target["grant_journals"]) == materials
    assert all("supplementary" not in row for row in target["slots"])


def test_each_spoiler_patch_covers_the_actual_batch_hits_without_unlocking_notes(archive):
    draft, g3, sc, graph, _ = archive
    groups = {}
    for key, row in slot_rules(sc, graph).items():
        if row["sampled"] and row["allowed_facts"] is not None:
            groups.setdefault(tuple(row["allowed_facts"]), []).append(key)
    scopes = {
        e["scope"]
        for line in (LIVE / "events.jsonl").read_bytes().splitlines()
        if (e := json.loads(line))["event"] == "request" and e["prompt"] == "M12a/spoiler.v1"
    }
    assert len(scopes) == 47
    assert scopes == {
        "spoiler/" + content_digest(chunk)
        for keys in groups.values()
        for chunk in batched(keys, 12)
    }
    for n, (worker_hits, rule_hits) in enumerate([(5, 4), (0, 4), (0, 4), (0, 0)], start=1):
        review = LayerEnvelope[Review].model_validate_json(read(f"G7/{n:02}")).content
        hits = {(i.refs[0], int(i.refs[1])) for i in review.issues if i.code == M_SEMANTIC_SPOILER}
        assert len(hits) == worker_hits + rule_hits
        assert len(hits.intersection(groups["FC_worker",])) == worker_hits
        assert len(hits.intersection(groups["FC_rule",])) == rule_hits
        if not hits:
            break
        initial = LayerEnvelope[TextRenderBundle].model_validate_json(read(f"G6-{n:02}")).content
        patch = json.loads(read(f"patches/patch-{n:02}"))["patch"]
        client = FakeLLMClient([patch])
        decide_repair(
            assemble_scenario(draft.content, initial),
            review.issues,
            llm_client=client,
            run_id="spoilers",
            retries_in_stage=n - 1,
            analysis=graph,
            contracts=g3.content.contracts,
        )
        target = json.loads(client.calls[0].user_prompt)["target"]
        assert set(target["grant_journals"]) == (
            {"KN_worker", "KN_rule"} if worker_hits else {"KN_rule"}
        )
        assert {(r["slot"], r["variant_index"]) for r in target["slots"]} == hits
        changes = {(op["slot"], op["variant_index"]): op["text"] for op in patch["ops"]}
        assert hits == changes.keys()
        for row in target["slots"]:
            assert changes[row["slot"], row["variant_index"]] != row["text"]
            assert row["supplementary"] == row["grants_knowledge"]
            assert set(row["do_not_reveal"]) == {f.id for f in sc.truth.facts} - set(
                row["allowed_facts"]
            )
