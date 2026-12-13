"""迁移只读取 Phase 0 输入，发行包只保留运行字段。"""

import copy
import gc
import hashlib
import json
import weakref
from pathlib import Path

import pytest
import rfc8785
from pydantic import ValidationError

from aimud.contracts import issues
from aimud.contracts.config import SMALL_SCALE, release_metrics_config
from aimud.contracts.constants import SEED_MAX
from aimud.contracts.enums import Difficulty, ScaleTier
from aimud.contracts.freeze import ScenarioLoadError, freeze
from aimud.contracts.meta import RULES_VERSION
from aimud.contracts.migrations import MigrationResult, MigrationSupplement, migrate_v1_to_v2
from aimud.contracts.play import PlayPackage, load_play_package, project_for_play
from aimud.contracts.scenario import RunnableScenario, Scenario
from aimud.contracts.state import build_index

ROOT = Path(__file__).parents[2] / "fixtures"
NOW = "2026-12-13T00:00:00Z"


def inputs(name="handwritten"):
    d = ROOT / name
    return json.loads((d / "scenario.json").read_bytes()), json.loads(
        (d / "migration_v2.json").read_bytes()
    )


def migrate(source, s, raw=None, scale=None):
    return migrate_v1_to_v2(
        source,
        s,
        raw if raw is not None else json.dumps(s).encode(),
        old_scale=scale,
        old_metrics=None,
        validator_version="test",
        migrated_at=NOW,
    )


@pytest.mark.parametrize("name", ["micro", "handwritten"])
def test_reviewed(name, migrated, tmp_path):
    r = migrated[name]
    raw = (ROOT / name / "migration_v2.json").read_bytes()
    sup = MigrationSupplement.model_validate_json(raw)
    sc = r.scenario
    assert sc.meta.id == sup.scenario_id and sc.meta.difficulty == sup.difficulty
    assert sc.meta.schema_version == "2.0"
    assert [k.journal for k in sc.qualities.knowledge] == [
        sup.journal[k.id] for k in sc.qualities.knowledge
    ]
    assert len(sc.structure.acts) == 1
    act = sc.structure.acts[0]
    assert (act.order, act.id, act.interface_vars, act.entry_offset, act.goal_text) == (
        0,
        sup.merge_acts_into,
        [],
        None,
        "",
    )
    assert act.entry_scenes == [sc.structure.start_scene]
    assert all(scene.act == act.id for scene in sc.scenes)
    assert all(e.meta.reward_key == e.id for e in sc.endings)
    assert r.provenance.created_at == NOW and r.provenance.model_ids == []
    record = r.provenance.migrations[0]
    assert record.supplement_sha256 == hashlib.sha256(raw).hexdigest()
    assert (record.reviewed_by, record.reviewed_at) == (sup.reviewed_by, sup.reviewed_at)
    if name == "micro":
        assert r.scale.max_effectful_once == 16 and r.scale.max_steps_per_act == 8
        assert r.scale.max_hooks == 1 and not r.metrics.thresholds and r.metrics.technical
    else:
        assert r.scale == SMALL_SCALE
        assert r.metrics == release_metrics_config(ScaleTier.small, Difficulty.D2, RULES_VERSION)
        blocks = {
            f"{a.id}/outcome/{o}/text": b
            for scene in sc.scenes
            for a in scene.actions
            for o, b in a.outcomes
        }
        assert len(sup.text_overrides) == 2
        for change in sup.text_overrides:
            assert blocks[change.slot].text[change.variant_index].text == change.text
    path = tmp_path / "result.json"
    path.write_bytes(r.model_dump_json().encode())
    assert MigrationResult.model_validate_json(path.read_bytes()) == r


def test_frozen_input_and_provenance(migrated):
    d = ROOT / "handwritten"
    frozen = json.loads((d / "scenario.frozen.json").read_bytes())
    raw = (d / "migration_v2.json").read_bytes()
    original = copy.deepcopy(frozen)
    result = migrate(frozen, MigrationSupplement.model_validate_json(raw), raw)
    assert frozen == original
    assert result.scenario == migrated["handwritten"].scenario
    for key, v in frozen["provenance"].items():
        assert result.provenance.model_dump(mode="json")[key] == v
    frozen["sha256"] = "0" * 64
    with pytest.raises(ValidationError) as e:
        migrate(frozen, raw, raw)
    assert e.value.errors()[0]["loc"] == ("sha256",)


@pytest.mark.parametrize(
    ("mutate", "path"),
    [
        (lambda s: s.update(unexpected=1), ("unexpected",)),
        (lambda s: s["tiered"]["CS_lost"].update(extra=0), ("tiered", "CS_lost", "extra")),
        (lambda s: s["tiered"].pop("CS_lost"), ("tiered", "CS_lost")),
        (lambda s: s["tiered"]["DP_wary"].pop("polarity"), ("tiered", "DP_wary", "polarity")),
        (
            lambda s: s["hidden_endings"].update(
                ED_new={"outcome": "dead", "reward_class": "none"}
            ),
            ("hidden_endings", "ED_new"),
        ),
        (lambda s: s["journal"].pop("KN_where"), ("journal", "KN_where")),
        (lambda s: s["journal"].update(KN_extra="x"), ("journal", "KN_extra")),
        (lambda s: s.update(scenario_id="other"), ("scenario_id",)),
        (lambda s: s.update(source_sha256="a" * 64), ("source_sha256",)),
        (
            lambda s: s["text_overrides"].append(s["text_overrides"][0]),
            ("text_overrides", 2, "variant_index"),
        ),
        (
            lambda s: s["text_overrides"][0].update(variant_index=99),
            ("text_overrides", 0, "variant_index"),
        ),
        (
            lambda s: s["text_overrides"][0].update(variant_index=False),
            ("text_overrides", 0, "variant_index"),
        ),
        (lambda s: s["text_overrides"][0].update(slot="unknown"), ("text_overrides", 0, "slot")),
    ],
)
def test_supplement_rejected(mutate, path):
    sc, s = inputs()
    mutate(s)
    with pytest.raises(ValidationError) as exc:
        migrate(sc, s)
    assert [(e["type"], e["loc"]) for e in exc.value.errors()] == [(issues.E_SCHEMA, path)]


def test_duplicate_json_key_and_multiple_errors():
    sc, s = inputs()
    raw = json.dumps(s).replace('"cost_class":', '"cost_class":"CC_body","cost_class":').encode()
    with pytest.raises(ValidationError) as error:
        migrate(sc, s, raw)
    assert error.value.errors()[0]["loc"] == ("tiered", "CS_lost", "cost_class")
    s["journal"].clear()
    s["scenario_id"] = "x"
    with pytest.raises(ValidationError) as error:
        migrate(sc, s)
    assert len(error.value.errors()) == 9
    assert all(e["type"] == issues.E_SCHEMA for e in error.value.errors())


@pytest.mark.parametrize("case", ["seed", "large", "missing_act", "limit", "scale", "mismatch"])
def test_unmigratable(case):
    sc, s = inputs()
    if case == "seed":
        sc["meta"]["seed"] = SEED_MAX + 1
    if case == "large":
        sc["meta"]["scale"] = "large"
    if case == "missing_act":
        sc["structure"]["acts"] = []
    if case == "limit":
        sc["time"]["ticks"] = 7
    if case != "seed":
        s["source_sha256"] = hashlib.sha256(rfc8785.dumps(sc)).hexdigest()
    before = copy.deepcopy(sc)
    with pytest.raises(ValidationError) as exc:
        migrate(
            sc,
            s,
            raw=b"{}" if case == "mismatch" else None,
            scale={"tier": "large"} if case == "scale" else None,
        )
    assert exc.value.errors()[0]["type"] == issues.E_SCHEMA
    assert sc == before


def test_hidden_and_slim():
    sc, s = inputs()
    sc["endings"][0]["type"] = "hidden"
    eid = sc["endings"][0]["id"]
    s["hidden_endings"][eid] = {"outcome": "lost", "reward_class": "none"}
    s["source_sha256"] = hashlib.sha256(rfc8785.dumps(sc)).hexdigest()
    for scene in sc["scenes"]:
        for a in scene["actions"]:
            if a["check"] is None:
                del a["check"]
    result = migrate(sc, s)
    assert result.scenario.endings[0].meta.reward_key == eid
    assert result.scenario.endings[0].meta.outcome == "lost"


def test_whitelist_and_index(migrated):
    r = migrated["handwritten"]
    raw = r.scenario.model_dump()
    raw["codex_entries"] = [
        dict(
            id="CX_card",
            title="题",
            text="文",
            world_anchors=[],
            unlock_on=["ED_true"],
            fact_refs=["FC_a"],
        )
    ]
    source = Scenario.model_validate(raw)
    package = project_for_play(freeze(source, r.provenance))
    assert isinstance(package.play, RunnableScenario) and isinstance(source, RunnableScenario)
    assert build_index(package.play) == build_index(source)
    assert package.play.codex_entries[0].text == "文"
    assert load_play_package(package.model_dump_json()) == package

    def inspect(node):
        if isinstance(node, dict):
            assert not node.keys() & {
                "truth",
                "archetype_data",
                "narration_seed",
                "note",
                "spoiler_terms",
                "fact_refs",
                "is_correct",
            }
            for v in node.values():
                inspect(v)
        if isinstance(node, list):
            for v in node:
                inspect(v)

    inspect(package.model_dump(mode="json"))
    for obj in [source, package.play]:

        def make_index(original):
            duplicate = original.model_copy(deep=True)
            return weakref.ref(duplicate), build_index(duplicate)

        ref, index = make_index(obj)
        gc.collect()
        assert ref() is not None
        del index
        gc.collect()
        assert ref() is None


@pytest.mark.parametrize(
    "tamper", ["empty", "subset", "reverse", "duplicate", "unknown", "source", "catalog", "play"]
)
def test_package_integrity(migrated, tamper):
    r = migrated["micro"]
    package = project_for_play(freeze(r.scenario, r.provenance))
    payload = package.model_dump(mode="json")
    ids = payload["key_knowledge_ids"]
    alternatives = {
        "empty": [],
        "subset": ids[:-1],
        "reverse": ids[::-1],
        "duplicate": ids + ids[:1],
        "unknown": ["KN_other"],
    }
    if tamper in alternatives:
        payload["key_knowledge_ids"] = alternatives[tamper]
        del payload["sha256"]
        payload["sha256"] = hashlib.sha256(rfc8785.dumps(payload)).hexdigest()
    elif tamper == "source":
        payload["source_sha256"] = "1" * 64
    elif tamper == "catalog":
        payload["catalog_version"] = "other"
    else:
        payload["play"]["meta"]["title"] = "篡改"
    with pytest.raises(ScenarioLoadError) as exc:
        load_play_package(json.dumps(payload))
    assert exc.value.code == (issues.E_SCHEMA if tamper in alternatives else issues.E_HASH_MISMATCH)
    payload["play"]["truth"] = {}
    with pytest.raises(ValidationError):
        PlayPackage.model_validate(payload)


def test_legacy_fields_cannot_be_overwritten():
    sc, s = inputs()
    sc["meta"]["difficulty"] = "D4"
    sc["structure"]["entry_hooks"] = []
    sc["qualities"]["knowledge"][0]["journal"] = "伪补录"
    with pytest.raises(ValidationError) as exc:
        migrate(sc, s)
    assert {e["loc"] for e in exc.value.errors()} == {
        ("meta", "difficulty"),
        ("structure", "entry_hooks"),
        ("qualities", "knowledge", 0, "journal"),
    }


def test_supplement_roundtrip_and_paths():
    _, s = inputs()
    sup = MigrationSupplement.model_validate(s)
    assert MigrationSupplement.model_validate_json(sup.model_dump_json()) == sup
    del s["reviewed_at"], s["journal"]
    with pytest.raises(ValidationError) as exc:
        MigrationSupplement.model_validate(s)
    assert {e["loc"] for e in exc.value.errors()} == {("reviewed_at",), ("journal",)}
    assert all(e["type"] == issues.E_SCHEMA for e in exc.value.errors())
