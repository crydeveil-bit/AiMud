"""《回印楼的空相》单表作者格式、旧稿重验及三段实盘拒稿的离线变异。"""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from aimud.compiler.common import GateError
from aimud.compiler.planner.capacity import capacity_options
from aimud.compiler.planner.criteria import journal_criteria, journal_evidence
from aimud.compiler.planner.draft import Table, TableStory
from aimud.compiler.planner.evidence import covers_evidence, observation_evidence
from aimud.compiler.planner.intent import IntentError, validate_intent
from aimud.compiler.planner.semantic import (
    Semantic,
    TableInput,
    bind_semantic,
    generate_semantic,
    load_module,
)
from aimud.contracts import issues
from aimud.contracts.pipeline import GenSpec, LayerEnvelope, SeedCard, content_digest
from aimud.llm import FakeLLMClient

from .test_engine import CAT

LIVE = (
    Path(__file__).resolve().parents[2]
    / "docs/reports/live-compile-2026-12-14/v4-live-medium-s1-probe"
)
SPEC = GenSpec(scale="medium", difficulty="D2", seed=1, catalog_version=CAT.version)
CARD = LayerEnvelope[SeedCard].model_validate_json((LIVE / "G0-2f7f4e8813f7.json").read_bytes())
SAMPLES = {
    "KN_holes": "左孔起毛",
    "KN_seam": "底缝双道",
    "KN_cuff": "右袖磨白",
    "KN_mirror": "扣位偏上",
    # 这是新写入的正向标准。原稿“值簿末行缺签”本身推不出“守灯连签”。
    "KN_duties": "守灯连签",
    "KN_hand": "右拇压印",
}


def _original():
    return json.loads((LIVE / "G1-314ac0353f60.json").read_bytes())["content"]


def _authored():
    raw = _original()
    facts = {f["id"]: f for f in raw["truth"]["facts"]}
    for question in raw["intent"]["questions"]:
        assert question.pop("joint") == []
        tables = []
        for obs in question["observations"]:
            (key,) = obs["facts"]
            fact = facts.pop(key)
            tables.append(
                dict(
                    knowledge=obs["knowledge"],
                    sample=SAMPLES[obs["knowledge"]],
                    cells={k: v["detail"] for k, v in obs["cells"].items()},
                    **{k: fact[k] for k in ("entity", "attr", "time", "spoiler_terms")},
                )
            )
        question["observations"] = tables
    raw["truth"]["facts"] = list(facts.values())
    return raw


def _generate(raw):
    module = load_module(SPEC)
    options = capacity_options(SPEC, CARD.content, CAT, acts=3)
    fake = FakeLLMClient([raw])
    env = generate_semantic(SPEC, CARD, module, options, llm_client=fake, run_id="table")
    (call,) = fake.calls
    assert env.content_hash == content_digest(env.content)
    assert isinstance(env.content, Semantic)
    return env.content, call


def test_table_is_the_only_advertised_shape_and_reconstructs_a_complete_semantic():
    raw = _authored()
    story, call = _generate(raw)
    brief = json.loads(call.user_prompt)
    assert brief["observation_format"] == "table"
    assert set(brief["fact_ids"]) == {f["id"] for f in raw["truth"]["facts"]}
    schema = call.schema.model_json_schema()["$defs"]
    assert "Table" in schema and "Semantic" not in schema
    assert "sample" in schema["Table"]["required"]
    assert not {"criterion", "claim", "reason", "relation"} & schema["Table"]["properties"].keys()
    bound = bind_semantic(load_module(SPEC), story, SPEC, CARD.content)
    proofs = validate_intent(story.intent, bound)
    assert {p.cp for p in proofs} == {"CP_bag", "CP_crop", "CP_role"}
    assert all(len(p.ablations) == 2 for p in proofs)
    refs = {q["id"]: q["materials"] for q in brief["questions"]}
    facts = {f.id: f for f in story.truth.facts}
    for question in story.intent.questions:
        for obs in question.observations:
            (ref,) = refs[question.id][obs.knowledge]
            sample = SAMPLES[obs.knowledge]
            assert obs.criterion == "留样" + sample
            assert obs.facts == (ref,)
            assert facts[ref].value == facts[ref].statement == obs.claim
            assert observation_evidence(obs, [facts[ref].statement], True)
            for name, cell in obs.cells.items():
                assert cell.reason.startswith(name + cell.detail)
                assert (cell.relation == "compatible") == (cell.detail == sample)


def test_reordering_cell_keys_cannot_change_the_stored_story():
    raw = _authored()
    story, _ = _generate(raw)
    for question in raw["intent"]["questions"]:
        for row in question["observations"]:
            row["cells"] = dict(reversed(row["cells"].items()))
    reordered, _ = _generate(raw)
    assert story == reordered
    assert content_digest(story) == content_digest(reordered)


def test_bag_summary_requires_both_originals_including_their_samples():
    story, _ = _generate(_authored())
    sc = bind_semantic(load_module(SPEC), story, SPEC, CARD.content)
    rows = journal_evidence(story.intent, sc)
    criteria = journal_criteria(story.intent, sc)
    assert rows["KN_index"] == rows["KN_holes"] + rows["KN_seam"]
    assert criteria["KN_index"] == ["留样左孔起毛", "留样底缝双道"]
    claims = [o.claim for o in story.intent.questions[0].observations]
    combined = "".join(claims)
    args = rows["KN_index"], criteria["KN_index"]
    assert covers_evidence(combined, *args)
    for bad in (
        claims[0],
        claims[1],
        combined.replace("留样左孔起毛", ""),
        combined.replace("白袋右孔起毛", "白袋非右孔起毛"),
        "留样左孔起毛。留样底缝双道X",
    ):
        assert not covers_evidence(bad, *args)


@pytest.mark.parametrize(
    "index,sample", [(0, "有墨月牙"), (1, "左孔起毛"), (2, "三枚暗扣"), (3, "底缝红蜡")]
)
def test_segment_three_rejections_rebuild_the_full_visible_row(index, sample):
    # 归档每次仅存门禁命中的一行。沿用该行标的与属性，手工给出正向标准。
    rejected = json.loads((LIVE / "rejected-samples.json").read_bytes())[-4:]
    (obs,) = rejected[index]["rejected_s1_observations"]
    (fact,) = obs["facts"]
    template = next(
        t
        for q in _authored()["intent"]["questions"]
        for t in q["observations"]
        if t["knowledge"] == obs["knowledge"]
    )
    cells = {k: v["detail"] for k, v in obs["cells"].items()}
    assert not covers_evidence(obs["claim"], [cells])
    assert not covers_evidence(obs["facts"][fact], [cells])
    row, source = Table.model_validate({**template, "sample": sample, "cells": cells}).expand(fact)
    assert row.criterion == "留样" + sample
    assert observation_evidence(row, [source.statement], True) == cells
    assert covers_evidence(source.statement, [cells], [row.criterion])
    assert {k: v.relation for k, v in row.cells.items()} == {
        k: v["relation"] for k, v in obs["cells"].items()
    }


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("unknown_sample", issues.E_CP_UNINFERABLE),
        ("opposite_sample", issues.E_FACT_CONFLICT),
        ("missing_candidate", issues.E_CP_CANDIDATES),
        ("flip_polarity", issues.E_FACT_CONFLICT),
        ("swapped_subjects", issues.E_FACT_CONFLICT),
        ("ambiguous", issues.E_CP_UNINFERABLE),
        ("redundant_fact", issues.E_FACT_CONFLICT),
        ("foreign_observation", issues.E_REF_MISSING),
        ("summary_as_original", issues.E_REF_MISSING),
        ("missing_observation", issues.E_REF_MISSING),
    ],
)
def test_reject_invalid_tables_before_planning(change, code):
    raw = _authored()
    rows = raw["intent"]["questions"][0]["observations"]
    row = rows[0]
    if change == "unknown_sample":
        row["sample"] = "两孔光滑"
    elif change == "opposite_sample":
        row["sample"] = "右孔起毛"
    elif change == "missing_candidate":
        del row["cells"]["白袋"]
    elif change == "flip_polarity":
        row["cells"]["灰袋"] = "非左孔起毛"
    elif change == "swapped_subjects":
        cells = row["cells"]
        cells["灰袋"], cells["白袋"] = cells["白袋"], cells["灰袋"]
    elif change == "ambiguous":
        row["cells"]["白袋"] = row["sample"]
    elif change == "redundant_fact":
        fact = next(f for f in _original()["truth"]["facts"] if f["id"] == "FC_holes")
        raw["truth"]["facts"].append({**fact, "statement": "灰袋右孔起毛。"})
    elif change == "foreign_observation":
        row["knowledge"] = "KN_rule"
    elif change == "summary_as_original":
        row["knowledge"] = "KN_index"
    else:
        rows.pop()
    with pytest.raises(GateError) as exc:
        _generate(raw)
    assert exc.value.code == code
    if change == "missing_observation":
        assert exc.value.issues[0].refs == ["CP_bag", "KN_seam"]


@pytest.mark.parametrize(
    "verb,count,code",
    [
        ("认领 ", 1, issues.E_CP_CANDIDATES),
        ("去认领这只", 1, issues.E_CP_ASYMMETRIC),
        ("拿" * 23, 3, issues.E_CP_ASYMMETRIC),
    ],
)
def test_unrenderable_locked_propositions_fail_at_authoring(verb, count, code):
    raw = _authored()
    choices = raw["intent"]["questions"][0]["candidates"]
    for c in choices[:count]:
        c["proposition"] = verb + c["value"]
    with pytest.raises(IntentError) as exc:
        _generate(raw)
    assert exc.value.code == code


@pytest.mark.parametrize(
    "patch",
    [
        {"sample": "左"},
        {"sample": "左孔起毛X"},
        {"cells": {"灰袋": "左", "蓝袋": "左孔起毛", "白袋": "右孔起毛"}},
        {"claim": "白袋左孔起毛。"},
        {"facts": ["FC_rule"]},
        {"criterion": "留样右孔起毛"},
        {"relation": "compatible"},
    ],
)
def test_no_implicit_mix_of_old_and_new_or_single_character_evidence(patch):
    raw = _authored()
    raw["intent"]["questions"][0]["observations"][0].update(patch)
    with pytest.raises(ValidationError):
        TableInput.model_validate(raw)


@pytest.mark.parametrize("alias", ["灰袋 ", " 灰袋", "灰袋　"])
def test_candidate_keys_cannot_overwrite_a_conflict_after_whitespace_normalization(alias):
    raw = _authored()
    row = raw["intent"]["questions"][0]["observations"][0]
    row["cells"] = {alias: "右孔起毛", **row["cells"]}
    with pytest.raises(ValidationError):
        TableInput.model_validate(raw)


def test_shared_or_multi_fact_materials_cannot_be_overwritten_by_tables():
    raw = _authored()
    tables = TableStory.model_validate(raw)
    for extra in (
        {"KN_holes": ["FC_mirror"]},
        {"KN_mirror": ["FC_holes"]},
        {"KN_mirror": []},
        {"KN_mirror": ["FC_mirror", "FC_rule"]},
    ):
        with pytest.raises(IntentError, match=issues.E_FACT_CONFLICT):
            tables.expand({"CP_bag": {"KN_holes": ["FC_holes"]}, "CP_crop": extra})


@pytest.mark.parametrize("corrupt", [None, "claim", "statement", "reason", "relation"])
def test_legacy_full_answer_is_revalidated_without_overwriting_conflicts(corrupt):
    raw = _original()
    if corrupt is None:
        story, _ = _generate(raw)
        assert story == Semantic.model_validate(raw)
        return
    row = raw["intent"]["questions"][0]["observations"][0]
    if corrupt == "claim":
        row["claim"] = "留样左孔起毛。灰袋、蓝袋袋口左孔起毛，白袋袋口右孔起毛。"
    elif corrupt == "statement":
        raw["truth"]["facts"][0]["statement"] = "留样左孔起毛。灰袋左孔起毛。"
    elif corrupt == "reason":
        row["cells"]["白袋"]["reason"] += "依照 FC_rule。"
    else:
        row["cells"]["灰袋"]["relation"] = "contradiction"
    with pytest.raises(IntentError) as exc:
        _generate(raw)
    assert exc.value.code in {issues.E_FACT_CONFLICT, issues.E_CP_UNINFERABLE}


def test_schema_repair_only_requests_the_missing_table_field():
    from aimud.llm.client import _parse

    raw = _authored()
    del raw["intent"]["questions"][0]["observations"][0]["sample"]
    assert TableInput.model_json_schema()["type"] == "object"
    parsed, error = _parse(TableInput, raw)
    assert parsed is None and "sample:missing" in error
    assert "extra_forbidden" not in error and "facts" not in error and "claim" not in error


@pytest.mark.parametrize(
    ("verb", "code"),
    [("认领！", issues.E_STYLE_FORBIDDEN), ("确认右袖磨白", issues.E_SPOILER_TERM)],
)
def test_locked_propositions_are_checked_before_rendering(verb, code):
    raw = _authored()
    for c in raw["intent"]["questions"][0]["candidates"]:
        c["proposition"] = verb + c["value"]
    with pytest.raises(IntentError, match=code):
        _generate(raw)
