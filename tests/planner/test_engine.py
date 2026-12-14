"""路线 B 解绑定求解、A 预验整剧选择和同一开发种子的反事实。"""

from dataclasses import replace
from pathlib import Path

import pytest

from aimud.compiler.planner.engine import Request, build, certify, plan
from aimud.compiler.planner.fixtures import alternate_post, four_acts, load_intent
from aimud.compiler.planner.intent import Intent
from aimud.compiler.planner.layout import Layout
from aimud.compiler.planner.lowering import capture
from aimud.compiler.planner.program import assemble, decompose, solve
from aimud.contracts import issues
from aimud.contracts.meta import Catalog
from aimud.contracts.pipeline import GenSpec, StructuralScenario, content_digest, strip_texts
from aimud.contracts.scenario import Scenario

ROOT = Path(__file__).resolve().parents[2] / "fixtures"
CAT = Catalog.model_validate_json((ROOT / "catalog/v1.frozen.json").read_bytes())


def inputs(acts, seed=1):
    if acts == 1:
        sc = StructuralScenario.model_validate_json(
            (ROOT / "compiler_v2/postoffice.structural.json").read_bytes()
        )
    else:
        base = Scenario.model_validate_json(
            (ROOT / "handwritten_medium/scenario.json").read_bytes()
        )
        sc = strip_texts(four_acts(base) if acts == 4 else base)
    spec = GenSpec(
        scale=sc.meta.scale,
        difficulty=sc.meta.difficulty,
        seed=seed,
        catalog_version=CAT.version,
        world_anchors=sc.meta.world_anchors,
    )
    return sc, Request(spec, load_intent(acts), bool(sc.structure.entry_hooks))


@pytest.mark.parametrize("acts", [1, 3, 4])
def test_erased_bindings_need_no_original(acts):
    source, req = inputs(acts)
    program, fixed = decompose(source)
    assert assemble(program, fixed) == source
    assert "start_scene" not in program.body["structure"]
    assert not any("entry_scenes" in a for a in program.body["structure"]["acts"])
    assert len(fixed.grants) >= 3 and fixed.choices
    if acts > 1:
        assert fixed.windows
    before = content_digest(source)
    first = solve(program, req.intent, 1)
    fixed.grants.clear()
    fixed.choices.clear()
    fixed.windows.clear()
    fixed.starts.clear()
    fixed.transitions.clear()
    assert solve(program, req.intent, 1) == first
    assert assemble(program, first).truth == source.truth
    assert before == content_digest(source)


def test_name_control_and_new_puzzle_change_the_right_decisions():
    original, req = inputs(1)
    plan1, _ = decompose(original)
    settings = Layout("ring", False, 4, 3)
    a = build(plan1, req, settings)
    name = original.model_copy(deep=True)
    entity = name.truth.entities[0]
    name.truth.entities[0] = entity.model_copy(update={"name": "信局铜印"})
    b = build(decompose(name)[0], req, settings)
    assert a.truth != b.truth
    assert capture(a) == capture(b)
    counter, intent = alternate_post(original)
    assert capture(original) == capture(counter)
    c = build(decompose(counter)[0], replace(req, intent=intent), settings)
    assert capture(c).provisions != capture(a).provisions
    assert capture(c).routes != capture(a).routes
    assert (
        c.truth == counter.truth and c.structure.archetype_data == counter.structure.archetype_data
    )


@pytest.mark.parametrize("route", ["A", "B"])
@pytest.mark.parametrize("fault", ["answer", "advance", "citation"])
def test_incompatible_intent_fails_before_simulation(route, fault):
    source, req = inputs(1)
    raw = req.intent.model_dump(mode="json")
    q = raw["questions"][0]
    expected = issues.E_CP_CANDIDATES
    if fault == "advance":
        q["candidates"][0].update(outcome="advance", branch="investigate", target=None)
        expected = issues.E_ACT_ADVANCE
    if fault == "answer":
        q["answer"] = "west"
    if fault == "citation":
        q["observations"][0]["facts"] = ["FC_absent"]
        expected = issues.E_REF_MISSING
    result = plan(source, replace(req, intent=Intent.model_validate(raw)), CAT, route=route)
    assert not result.passed and result.stop == expected and not result.attempts


def test_prevalidated_bank_requires_exact_inputs_and_fresh_cold_gates():
    sc, request = inputs(1)
    item = certify(sc, request, CAT, "ring")
    result = plan(sc, request, CAT, route="A", bank=[item])
    assert result.passed and result.semantic
    assert result.attempts[0].measurements["stats"]["release_eligible"] == 0
    assert result.attempts[0].m3 == "pass"
    renamed = sc.model_copy(deep=True)
    renamed.truth.entities[0] = renamed.truth.entities[0].model_copy(update={"name": "新印章"})
    rebound = plan(renamed, request, CAT, route="A", bank=[item])
    assert rebound.passed and rebound.product.content.truth == renamed.truth
    assert capture(rebound.product.content) == capture(result.product.content)
    different = plan(sc, replace(request, hook=True), CAT, route="A", bank=[item])
    assert not different.passed and different.stop == "no_match"
    bad = plan(sc, request, CAT, route="A", bank=[replace(item, digest="0" * 64)])
    assert bad.stop == issues.E_HASH_MISMATCH and not bad.passed


def test_real_pressure_counterexample_replans_and_retains_failed_attempt():
    sc, request = inputs(1, 37)
    first = plan(sc, request, CAT, attempts=1)
    assert first.stop == "search_exhausted" and not first.passed
    row = first.attempts[0]
    assert row.decision == "clock" and issues.metric_code("clock_pressure", True) in row.codes
    second = plan(sc, request, CAT)
    assert second.passed and second.semantic
    assert row.digest == second.attempts[0].digest != second.attempts[-1].digest
    assert len(second.attempts) <= 3 and second.static_count <= 32
    assert second.attempts[-1].measurements["stats"]["clock_pressure"] >= 0.4


def test_joint_limits_and_timeout():
    sc, req = inputs(1)
    with pytest.raises(ValueError):
        plan(sc, req, CAT, attempts=4)
    stopped = plan(sc, req, CAT, seconds=1e-12)
    assert stopped.stop == "timeout" and not stopped.attempts


def test_cli_never_publishes_a_preview_or_reuses_a_previous_directory(tmp_path, capsys):
    import json

    from aimud.compiler.planner.__main__ import main
    from aimud.contracts.pipeline import LayerEnvelope

    output = tmp_path / "preview"
    args = [
        "--structure",
        str(ROOT / "compiler_v2/postoffice.structural.json"),
        "--catalog",
        str(ROOT / "catalog/v1.frozen.json"),
        "--intent",
        str(ROOT / "compiler_v2/post.json"),
        "--seed",
        "37",
        "--out",
        str(output),
    ]
    assert main(args) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["preview_pass"] and summary["attempts"] == 2
    assert {p.name for p in output.iterdir()} == {"G5.5.json", "diagnostics.json"}
    report = json.loads((output / "diagnostics.json").read_text())
    assert report["attempts"][0]["evidence"]["counterexamples"]
    document = LayerEnvelope[StructuralScenario].model_validate_json(
        (output / "G5.5.json").read_bytes()
    )
    assert document.content_hash == summary["digest"]
    assert main(args) == 2
