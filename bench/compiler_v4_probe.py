"""只读 V4 实盘归档。uv run python bench/compiler_v4_probe.py

复核请求字节和首幕可见导航。只重排已知证据，不补全文字，不模拟真人或估算费用。
"""

import json
from collections import Counter
from pathlib import Path
from statistics import mean

from pydantic_core import to_jsonable_python

from aimud.compiler.choice_targets import resolve_targets
from aimud.compiler.common import envelope
from aimud.compiler.g6_render import bind_terms, check_part, combine_parts, render_jobs
from aimud.compiler.inscriptions import question_text, writing_view
from aimud.compiler.planner.capacity import capacity_options
from aimud.compiler.planner.criteria import journal_criteria, journal_evidence
from aimud.compiler.planner.lowering import materialize
from aimud.compiler.planner.semantic import Semantic, generate_semantic, load_module
from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.meta import RULES_VERSION, Catalog
from aimud.contracts.pipeline import (
    GenSpec,
    LayerEnvelope,
    SeedCard,
    StructuralScenario,
    TextRenderBundle,
    materialize_structural_preview,
)
from aimud.contracts.state import build_index
from aimud.interpreter import initial_state, menu, select_variant, step
from aimud.llm import FakeLLMClient, load_prompt
from aimud.oracle import ReferenceOracle
from aimud.text_gates.reading_probe import Reading, navigate
from aimud.validator import InvestigationPlugin, validate

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "docs/reports/live-compile-2026-12-14/v4-live-medium-s1-probe"


def load(name, model):
    (path,) = ARCHIVE.glob(name + "-*.json")
    return LayerEnvelope[model].model_validate_json(path.read_bytes())


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def size(system, user, model):
    return sum(len(x.encode("utf-8")) for x in (system, user, compact(model.model_json_schema())))


def first_act(sc, text):
    """只走有真实菜单的第一幕。策略拿不到 ID、真相、后果或地图。"""
    labels = {(v.slot, v.variant_index): v.text for v in text.variants}
    idx = build_index(sc)
    actions = {a.id: a.label for scene in sc.scenes for a in scene.actions}
    first = sc.structure.acts[0].id
    rooms = {s.id for s in sc.scenes if s.act == first}
    (question,) = [cp for cp in sc.structure.archetype_data.choice_points if cp.scene in rooms]
    outcomes = Counter()
    reached = 0
    for seed in range(1, 33):
        state = initial_state(sc, idx)
        oracle = ReferenceOracle(seed)
        notes, tried = [], []
        seen = False
        while not state.ended and state.scene in rooms:
            seen |= state.scene == question.scene
            items = menu(sc, idx, state)
            options = []
            for item in items:
                index = select_variant(sc, idx, state, actions[item.action])
                options.append((labels[item.action + "/label", index], item.enabled))
            view = Reading((), tuple(notes), tuple(options))
            i = navigate(view, tuple(tried), seed) - 1
            tried.append([v for v, enabled in options if enabled][i])
            action = [item for item in items if item.enabled][i].action
            turn = step(sc, idx, state, action, oracle)
            state = turn.state
            notes.extend(text.journals[k] for k in turn.log.knowledge_granted if k in text.journals)
        reached += seen
        outcomes[state.ended or state.scene] += 1
    return dict(reached=reached, outcomes=outcomes)


def measure():
    card = load("G0", SeedCard)
    story = load("G1", Semantic)
    draft = load("G5.5", StructuralScenario)
    catalog = Catalog.model_validate_json((ROOT / "fixtures/catalog/v1.frozen.json").read_bytes())
    spec = GenSpec(scale="medium", difficulty="D2", seed=1, catalog_version=catalog.version)
    author = FakeLLMClient([story.content])
    generate_semantic(
        spec,
        card,
        load_module(spec),
        capacity_options(spec, card.content, catalog, acts=3),
        llm_client=author,
        run_id="offline",
    )
    (call,) = author.calls
    sc = materialize_structural_preview(draft.content)
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    report, graph = validate(sc, MEDIUM_SCALE, metrics, InvestigationPlugin(MEDIUM_SCALE), catalog)
    if not report.passed or graph is None:
        raise ValueError(report.issues)
    intent = story.content.intent
    jobs = render_jobs(
        draft,
        envelope("G5.5", materialize(draft.content).graph, [draft.content_hash]),
        graph,
        catalog=catalog,
        choice_targets=resolve_targets(draft.content, intent),
        criteria=journal_criteria(intent, draft.content),
        evidence=journal_evidence(intent, draft.content),
    )
    passed = json.loads((ARCHIVE / "passed-g6-samples.json").read_bytes())
    parts = [TextRenderBundle.model_validate(r["content"]) for r in passed]
    questions = [p for p in parts if p.journals]
    original = combine_parts(questions)
    local = []
    sizes = []
    fixed = mixed = slots = 0
    _, prompt = load_prompt("G6", "render", 2)
    for job in jobs:
        if job.joint:
            part = question_text(job.payload)
            if part is None:
                raise ValueError(job.scope)
            check_part(job, part, align_groups=[g["id"] for g in job.payload["candidate_groups"]])
            local.append(part)
            continue
        # 同一批已通过的笔记和标签，隔离作者文风和正文长度差异。
        payload = to_jsonable_python(bind_terms(job, original).payload, by_alias=True)
        fixed += len(writing_view(payload))
        mixed += sum("recorded_before" in r for r in payload["slots"])
        if job.scope != "global":
            slots += len(payload["slots"])
            sizes.append(size(prompt, compact(payload), TextRenderBundle))
    return dict(
        states=graph.state_count,
        rooms=len(sizes),
        s1_bytes=size(call.system_prompt, call.user_prompt, call.schema),
        scene_mean_bytes=mean(sizes),
        scene_writable_variants=slots,
        local_questions=len(local),
        locked_results=fixed,
        locked_prefixes=mixed,
        original=first_act(sc, combine_parts(parts)),
        typeset=first_act(sc, combine_parts([*local, *(p for p in parts if not p.journals)])),
    )


if __name__ == "__main__":
    print(json.dumps(measure(), ensure_ascii=False, indent=2))
