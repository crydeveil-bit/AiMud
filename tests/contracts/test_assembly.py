"""G5.5 与 G6 共用同一组稳定文本位。"""

import pytest
from pydantic import ValidationError

from aimud.contracts import issues
from aimud.contracts.freeze import ScenarioLoadError, freeze
from aimud.contracts.pipeline import (
    StructuralScenario,
    TextRenderBundle,
    assemble_scenario,
    extract_text_bundle,
    materialize_structural_preview,
    strip_texts,
)
from aimud.contracts.play import project_for_play
from aimud.contracts.scenario import FrozenScenario, Scenario
from aimud.contracts.state import build_index


@pytest.fixture
def source(scenario_dict):
    data = scenario_dict()
    data["codex_entries"] = [
        dict(
            id="CX_a",
            title="传单",
            text="传单背面有一幅地图。",
            world_anchors=[],
            fact_refs=["FC_a"],
            unlock_on=["ED_safe"],
        )
    ]
    data["scenes"][0]["text"]["first_visit"].insert(0, dict(when={"op": "true"}, text="门前。"))
    return Scenario.model_validate(data)


@pytest.mark.parametrize("name", ["micro", "handwritten"])
def test_preview(migrated, name):
    old = migrated[name]
    draft = strip_texts(old.scenario)
    preview = materialize_structural_preview(draft)
    assert preview == materialize_structural_preview(draft)
    assert strip_texts(preview) == draft
    assert build_index(preview) == build_index(old.scenario)
    assert all(v.text.startswith("[DRAFT:") for v in extract_text_bundle(preview).variants)
    for sc in (draft, preview):
        with pytest.raises(ScenarioLoadError) as exc:
            freeze(sc, old.provenance)
        assert exc.value.code == issues.E_DRAFT_TEXT
    for obj in (
        draft,
        FrozenScenario(scenario=preview, sha256="0" * 64, provenance=old.provenance),
    ):
        with pytest.raises(ScenarioLoadError) as exc:
            project_for_play(obj)
        assert exc.value.code == issues.E_DRAFT_TEXT


def test_render(source):
    data = strip_texts(source).model_dump(mode="json", by_alias=True)
    data["scenes"][0]["actions"][0]["label"][0]["seed"] = "调查窗户"
    data["structure"]["acts"][0]["goal_seed"] = "信纸"
    draft = StructuralScenario.model_validate(data)
    bundle = extract_text_bundle(source)
    bundle.variants.reverse()
    sc = assemble_scenario(draft, bundle)
    assert sc == source and sc.model_dump_json() == source.model_dump_json()
    assert strip_texts(sc) == draft
    sc.scenes[0].actions.reverse()
    assert strip_texts(sc) != draft
    assert draft.model_dump(mode="json", by_alias=True) == data


@pytest.mark.parametrize("name", ["variants", "journals", "codex", "act_goals"])
@pytest.mark.parametrize("extra", [False, True])
def test_incomplete(source, name, extra):
    bundle = extract_text_bundle(source).model_dump(mode="json")
    group = bundle[name]
    if isinstance(group, list):
        if extra:
            group.append(group[0])
        else:
            group.pop()
    elif extra:
        group["KN_extra" if name == "journals" else "AT_extra"] = "临时"
    else:
        group.popitem()
    with pytest.raises(ValueError, match=issues.E_RENDER_INCOMPLETE):
        assemble_scenario(strip_texts(source), TextRenderBundle.model_validate(bundle))


@pytest.mark.parametrize(
    "bad",
    [
        [{"seed": " "}],
        [{"seed": "有", "when": {"op": "true"}}],
        [{"seed": "前"}, {"seed": "后"}],
        [{"text": "正文"}],
        [],
    ],
)
def test_draft_defaults(source, bad):
    data = strip_texts(source).model_dump(mode="json", by_alias=True)
    data["scenes"][0]["actions"][0]["label"] = bad
    with pytest.raises(ValidationError):
        StructuralScenario.model_validate(data)
