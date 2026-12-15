"""盲测补证只在送模时复用禁词表，逐槽权限与本地门禁保持不变。"""

import json
from pathlib import Path

from aimud.archetypes import InvestigationPlugin
from aimud.compiler.choice_targets import resolve_targets
from aimud.compiler.planner.lowering import materialize
from aimud.compiler.planner.semantic import Semantic
from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.meta import RULES_VERSION, Catalog
from aimud.contracts.pipeline import (
    LayerEnvelope,
    StructuralScenario,
    TextRenderBundle,
    assemble_scenario,
)
from aimud.llm import FakeLLMClient
from aimud.orchestrator.pipeline import Review
from aimud.repair import decide_repair
from aimud.repair.diagnostics import text_focus, text_target
from aimud.repair.router import _compact_terms
from aimud.validator import validate

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "docs/reports/live-compile-2026-12-14/v2-live-medium-s1-v2"


def read(prefix):
    (path,) = LIVE.glob(prefix + "-*.json")
    return path.read_bytes()


def wire(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def test_small_or_distinct_groups_stay_inline():
    for terms in ([[], []], [["甲"]] * 3, [["甲" * 900], ["乙" * 900]]):
        target = {"slots": [{"forbidden_terms": t} for t in terms]}
        assert _compact_terms(target) is target


def test_medium_blind_patch_is_lossless_and_preserves_authorizations():
    draft = LayerEnvelope[StructuralScenario].model_validate_json(read("G5.5")).content
    intent = LayerEnvelope[Semantic].model_validate_json(read("G1")).content.intent
    targets = resolve_targets(draft, intent)
    contracts = materialize(draft).graph.contracts
    text = LayerEnvelope[TextRenderBundle].model_validate_json(read("G6-04")).content
    review = LayerEnvelope[Review].model_validate_json(read("G7/04")).content
    patch = json.loads(read("patches/patch-04"))["patch"]
    sc = assemble_scenario(draft, text)
    catalog = Catalog.model_validate_json((ROOT / "fixtures/catalog/v1.frozen.json").read_bytes())
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    report, graph = validate(sc, MEDIUM_SCALE, metrics, InvestigationPlugin(MEDIUM_SCALE), catalog)
    assert report.passed and graph is not None
    focus = text_focus(sc, review.issues, graph, (), review.summaries, contracts, targets)
    assert focus is not None and len(focus.slots) == 11 and len(focus.linked) == 37
    assert focus.linked["EV_index/text", 0] == {"KN_index"}
    assert sum(s.startswith("AC_") for s, _ in focus.linked) == 36
    original, _ = text_target(sc, graph, contracts, focus, ())
    client = FakeLLMClient([patch])
    decision = decide_repair(
        sc,
        review.issues,
        llm_client=client,
        run_id="blind",
        retries_in_stage=0,
        analysis=graph,
        contracts=contracts,
        blind_summaries=review.summaries,
        choice_targets=targets,
    )
    assert decision.patch_set.model_dump(mode="json") == patch
    (call,) = client.calls
    request = json.loads(call.user_prompt)
    assert request["forbidden_terms"]
    packed = request["target"]
    assert len(wire(original)) - len(wire(packed)) > 13000
    groups = packed.pop("forbidden_groups")
    for row in packed["slots"]:
        if "forbidden_group" in row:
            assert "forbidden_terms" not in row
            row["forbidden_terms"] = groups[row.pop("forbidden_group")]
    assert packed == json.loads(wire(original))

    # 新 S1 指定的引文只随可写笔记下发，盲修不能借题外规则或终局材料。
    quotes = {
        "KN_holes": ["留样左孔起毛"],
        "KN_index": ["留样左孔起毛", "留样单线锁边"],
        "KN_hand": ["跑堂只收净手印"],
    }
    marked = FakeLLMClient([patch])
    decide_repair(
        sc,
        review.issues,
        llm_client=marked,
        run_id="marked",
        retries_in_stage=0,
        analysis=graph,
        contracts=contracts,
        blind_summaries=review.summaries,
        choice_targets=targets,
        criteria=quotes,
    )
    view = json.loads(marked.calls[0].user_prompt)["target"]
    assert {r["knowledge"]: r["criteria"] for r in view["slots"] if "criteria" in r} == {
        k: quotes[k] for k in ("KN_holes", "KN_index")
    }
    assert "FC_rule" not in view["facts"]
    assert "跑堂只收净手印" not in marked.calls[0].user_prompt
