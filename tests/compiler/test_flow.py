from random import Random

import pytest

from aimud.archetypes import InvestigationPlugin
from aimud.compiler import (
    GateError,
    generate_g3,
    generate_macro,
    generate_overlay,
    generate_scene,
    generate_truth,
    merge_structural,
    render_bundle,
    render_jobs,
    render_part,
)
from aimud.contracts.config import SMALL_SCALE, release_metrics_config
from aimud.contracts.hashing import stable_hash
from aimud.contracts.issues import E_RENDER_INCOMPLETE
from aimud.contracts.meta import RULES_VERSION
from aimud.contracts.pipeline import (
    DraftEvent,
    assemble_scenario,
    content_digest,
    materialize_structural_preview,
    strip_texts,
)
from aimud.contracts.qualities import FlagDef
from aimud.contracts.state import build_index
from aimud.llm import FakeLLMClient
from aimud.seeder import sample_seed_card
from aimud.sim import check
from aimud.text_gates import run_text_code_gates
from aimud.validator import validate

from .sample import CATALOG, SPEC, respond


def layers():
    kw = dict(llm_client=FakeLLMClient(respond), run_id="test")
    card = sample_seed_card(SPEC)
    truth = generate_truth(SPEC, card, **kw)
    macro = generate_macro(SPEC, card, truth, CATALOG, SMALL_SCALE, **kw)
    graph = generate_g3(SPEC, card, truth, macro, SMALL_SCALE, **kw)
    parts = [generate_scene(c.scene, truth, macro, graph, **kw) for c in graph.content.contracts]
    overlay = generate_overlay(macro, graph, parts, **kw)
    return card, truth, macro, graph, parts, overlay


def analyzed(sc):
    r, a = validate(
        sc,
        SMALL_SCALE,
        release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION),
        InvestigationPlugin(SMALL_SCALE),
        CATALOG,
    )
    assert r.passed and a is not None, r.issues
    return a


def test_pipeline():
    card, t, m, g, parts, o = layers()
    draft = merge_structural(SPEC, card, t, m, g, parts, o)
    assert draft == merge_structural(SPEC, card, t, m, g, parts[::-1], o)
    assert [v.seed for v in draft.content.scenes[0].actions[0].label] == [
        "灯下查看邮戳",
        "查看邮戳",
    ]
    assert len(parts[0].content.actions[0].label) == 1
    for cp in draft.content.structure.archetype_data.choice_points:
        source = next(e.content for e in parts if e.content.scene == cp.scene)
        before = [a.id for a in source.actions]
        after = [a.id for a in next(s for s in draft.content.scenes if s.id == cp.scene).actions]
        positions = [i for i, k in enumerate(before) if k in {c.action for c in cp.candidates}]
        expected = [before[i] for i in positions]
        Random(stable_hash(SPEC.seed, cp.id)).shuffle(expected)
        for i, k in zip(positions, expected, strict=True):
            before[i] = k
        assert before == after
    analysis = analyzed(materialize_structural_preview(draft.content))
    client = FakeLLMClient(respond)
    rendered = render_bundle(draft, g, analysis, llm_client=client, run_id="test")
    assert len(client.calls) == len(parts) + 2
    assert client.calls[0].prompt_version == "G6/joint.v1"
    assert all(req.prompt_version == "G6/render.v2" for req in client.calls[1:])
    assert all(
        "感叹号" in req.user_prompt and "重复动作" in req.system_prompt for req in client.calls
    )
    sc = assemble_scenario(draft.content, rendered.content)
    assert strip_texts(sc) == draft.content
    assert not run_text_code_gates(sc, build_index(sc), analyzed(sc), contracts=g.content.contracts)
    assert dict(check(sc, catalog=CATALOG).stats)["release_eligible"] == 1
    job = render_jobs(draft, g, analysis)[0]
    with pytest.raises(GateError, match=E_RENDER_INCOMPLETE):
        render_part(
            job,
            llm_client=FakeLLMClient([dict(variants=[], journals={}, act_goals={})]),
            run_id="test",
        )


def test_merge_order():
    card, t, m, g, parts, o = layers()
    for i, part in enumerate(parts[:2]):
        local = part.content.model_copy(deep=True)
        slug = local.scene[3:]
        local.local_qualities.flags.append(
            FlagDef(id=f"FL_{slug}__test", reversible=True, note="试验")
        )
        local.local_events.append(
            DraftEvent.model_validate(
                dict(
                    id=f"EV_{slug}__test",
                    kind="conditional",
                    when={"op": "true"},
                    trigger_mode="once",
                    effects=[],
                    narration_seed="试验",
                    text=[{"seed": "试验"}],
                )
            )
        )
        parts[i] = part.model_copy(update={"content": local, "content_hash": content_digest(local)})
    draft = merge_structural(SPEC, card, t, m, g, parts[::-1], o).content
    assert [f.id for f in draft.qualities.flags] == [
        "FL_mid",
        "FL_final",
        "FL_a0_n0__test",
        "FL_a0_n1__test",
    ]
    assert [e.id for e in draft.events] == [e.id for e in m.content.global_events] + [
        "EV_a0_n0__test",
        "EV_a0_n1__test",
    ]


def test_merge_uses_act_order_for_start_scene():
    card, truth, macro, graph, parts, overlay = layers()
    plan = macro.content.model_copy(deep=True)
    later = plan.acts[0].model_copy(deep=True, update={"id": "AT_later", "order": 1})
    later.entry_slots[0] = later.entry_slots[0].model_copy(update={"slot_id": "later"})
    plan.acts.insert(0, later)
    topology = graph.content.model_copy(deep=True)
    topology.bound_macro.entry_slot_bindings["later"] = "SC_a0_n1"
    macro = macro.model_copy(update={"content": plan, "content_hash": content_digest(plan)})
    graph = graph.model_copy(update={"content": topology, "content_hash": content_digest(topology)})
    structure = merge_structural(SPEC, card, truth, macro, graph, parts, overlay).content.structure
    assert [a.id for a in structure.acts] == ["AT_hall", "AT_later"]
    assert structure.start_scene == "SC_a0_n0"
    assert plan.acts[0].id == "AT_later"


def test_merge_binds_nested_ending_scene():
    card, truth, macro, graph, parts, overlay = layers()
    data = macro.content.model_dump()
    data["endings"][0]["text_variants"].insert(
        0, dict(when=dict(op="all", args=[dict(op="at_scene", scene="SC_lobby")]), seed="门口")
    )
    macro = macro.model_copy(update={"content": type(macro.content).model_validate(data)})
    sc = merge_structural(SPEC, card, truth, macro, graph, parts, overlay).content
    assert (
        sc.endings[0].text[0].when.args[0].scene
        == graph.content.bound_macro.entry_slot_bindings["lobby"]
    )


def test_render_guidance_and_global_completeness():
    from pydantic_core import to_jsonable_python

    from aimud.text_gates.code_gates import FORBIDDEN_TERMS

    from .sample import render

    card, t, m, g, parts, o = layers()
    draft = merge_structural(SPEC, card, t, m, g, parts, o)
    analysis = analyzed(materialize_structural_preview(draft.content))
    jobs = render_jobs(draft, g, analysis)
    assert all(job.payload["forbidden_terms"] == FORBIDDEN_TERMS for job in jobs)
    groups = [group for job in jobs for group in job.payload["candidate_groups"]]
    assert {group["id"] for group in groups} == {"CP_mid", "CP_final"}
    for job in jobs:
        for row in job.payload["slots"]:
            assert row["limit"] > 0 and "allowed_facts" in row and "forbidden_terms" in row
            if row["slot"].endswith("/label"):
                assert row["limit"] == 24
    for job, field, slot in [
        (jobs[0], "journals", "KN_mark/journal"),
        (jobs[-1], "act_goals", "AT_hall/goal_text"),
    ]:
        limits = {row["slot"]: row["limit"] for row in job.payload["fixed_slots"]}
        assert limits[slot] == 60
        output = render(to_jsonable_python(job.payload))
        output[field].pop(slot.split("/")[0])
        with pytest.raises(GateError, match=slot):
            render_part(job, llm_client=FakeLLMClient([output]), run_id="r")
