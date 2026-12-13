"""§0.1 升版后的独立判据。技术样板保留空阈值表，正式样板按 D2。"""

import hashlib
import inspect
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from aimud.contracts import issues
from aimud.contracts.analysis import Analysis
from aimud.contracts.archetypes.investigation import derivable
from aimud.contracts.config import SMALL_SCALE, release_metrics_config
from aimud.contracts.constants import CONTRACTS_VERSION, SCHEMA_VERSION
from aimud.contracts.enums import Difficulty, EndingType, ScaleTier, Severity
from aimud.contracts.freeze import ScenarioLoadError, freeze, load_frozen
from aimud.contracts.meta import RULES_VERSION
from aimud.contracts.migrations import MigrationResult, migrate_v1_to_v2
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index, has_knowledge, knowledge_set
from aimud.validator import check_menu_plan, text_checks

from ._golden import ROOT
from ._migration_cases import Sample

V2_SHA256 = {
    "micro": "56213d4200f84bbf373cad74fe646027b9849ab05a8cc1b5db1312df7f02a7bc",
    "handwritten": "56b2ae35d949c2dcb0bf8e3566d16e3d0f342638a41ad856075fdc253b847829",
}


def test_migration_signature() -> None:
    args = inspect.signature(migrate_v1_to_v2).parameters
    assert tuple(args) == (
        "frozen_or_raw_v1",
        "supplement",
        "supplement_bytes",
        "old_scale",
        "old_metrics",
        "validator_version",
        "migrated_at",
    )
    assert all(p.kind == inspect.Parameter.KEYWORD_ONLY for p in list(args.values())[3:])


def test_validated_roundtrip(migrated_graph: Sample, tmp_path: Path) -> None:
    name, m, report, _ = migrated_graph
    assert report.passed, report.issues
    assert m.provenance.contracts_version == CONTRACTS_VERSION == "2.0.0"
    assert m.scenario.meta.schema_version == SCHEMA_VERSION == "2.0"
    raw = (ROOT / "fixtures" / name / "migration_v2.json").read_bytes()
    assert m.provenance.migrations[0].supplement_sha256 == hashlib.sha256(raw).hexdigest()
    path = tmp_path / "migration.json"
    path.write_text(m.model_dump_json(by_alias=True), encoding="utf-8")
    restored = MigrationResult.model_validate_json(path.read_bytes())
    assert restored == m
    frozen = freeze(restored.scenario, restored.provenance)
    assert frozen.sha256 == V2_SHA256[name] != json.loads(raw)["source_sha256"]
    assert load_frozen(frozen.model_dump_json(by_alias=True)) == frozen
    bad = frozen.model_copy(update={"sha256": json.loads(raw)["source_sha256"]})
    with pytest.raises(ScenarioLoadError) as ex:
        load_frozen(bad.model_dump_json(by_alias=True))
    assert ex.value.code == issues.E_HASH_MISMATCH


def test_mismatched_source_rejected(migrated_graph: Sample) -> None:
    name, _, _, _ = migrated_graph
    folder = ROOT / "fixtures" / name
    data = json.loads((folder / "migration_v2.json").read_bytes())
    data["source_sha256"] = "0" * 64
    with pytest.raises(ValidationError) as error:
        migrate_v1_to_v2(
            (folder / "scenario.json").read_bytes(),
            data,
            json.dumps(data).encode(),
            old_scale=None,
            old_metrics=None,
            validator_version="2.0.0",
            migrated_at="2026-12-13T00:00:00Z",
        )
    assert [(e["type"], e["loc"]) for e in error.value.errors()] == [
        (issues.E_SCHEMA, ("source_sha256",))
    ]


def test_config_and_text_caps(migrated_graph: Sample) -> None:
    name, m, report, analysis = migrated_graph
    sc = m.scenario
    assert report.passed, report.issues
    assert len(sc.structure.acts) == 1 and not m.scale.requires_cross_act_cp
    assert text_checks(sc, build_index(sc), analysis, lengths_only=True) == []
    if name == "micro":
        act = sc.structure.acts[0]
        assert sc.meta.difficulty == Difficulty.D1
        assert (act.time.ticks, act.total_steps) == (4, 8)
        assert m.metrics.technical and not m.metrics.thresholds
        assert m.scale.ticks_per_act == (4, 4) and m.scale.max_steps_per_act == 8
        assert m.scale.max_effectful_once == 16 and m.scale.max_hooks == SMALL_SCALE.max_hooks
        assert (m.metrics.sim_runs, m.metrics.sim_seed) == (500, 20261211)
    else:
        assert sc.meta.difficulty == Difficulty.D2 and m.scale == SMALL_SCALE
        assert m.metrics == release_metrics_config(ScaleTier.small, Difficulty.D2, RULES_VERSION)
        assert issues.W_ACT_STATES in [issue.code for issue in report.issues]
        _assert_historical_overlay_unreachable(sc, analysis)


def _assert_historical_overlay_unreachable(sc: Scenario, view: Analysis) -> None:
    """原稿保留 KN_where（与样板设计 §14 所称 KN_bound 不符）。完整 TEXT 门仍须拒绝。"""
    source = json.loads((ROOT / "fixtures" / "handwritten" / "scenario.json").read_bytes())
    slot = "OV_bridge__bowls"
    before = next(ov for ov in source["overlays"] if ov["id"] == slot)
    after = next(ov for ov in sc.overlays if ov.id == slot)
    assert before["scene"] == after.scene == "SC_bridge"
    assert before["when"] == after.when.model_dump() == {"op": "has", "k": "KN_where"}
    # 1.0 只在后幕下埠授予。用迁移后的完整逻辑图核实合幕后仍不能带线索回到石桥。
    grants = {
        (scene["id"], action["id"])
        for scene in source["scenes"]
        for action in scene["actions"]
        for _, block in action["outcomes"]
        for effect in block["effects"]
        if effect.get("k") == "KN_where"
    }
    assert grants == {("SC_oldquay", "AC_oldquay__house"), ("SC_oldquay", "AC_oldquay__call")}
    assert not any(
        effect.get("k") == "KN_where" for ev in source["events"] for effect in ev["effects"]
    )
    idx = build_index(sc)
    bridge = knows = False
    keys = view.keys()
    for key in keys:
        state = view.state(key)
        if state.ended is not None:
            continue
        where = has_knowledge(idx, state, "KN_where")
        if state.scene == after.scene:
            bridge = True
            assert not where, key
        knows |= where
    assert bridge and knows
    errors = text_checks(sc, idx, view)
    assert [(e.code, e.refs, e.severity) for e in errors] == [
        (issues.E_TEXT_DEAD_VARIANT, [slot, "0"], Severity.error)
    ]


def test_menu_plan(migrated_graph: Sample) -> None:
    _, migration, _, analysis = migrated_graph
    sc = migration.scenario
    assert check_menu_plan(sc, build_index(sc), analysis) == []


def test_final_decisions_and_no_bypass(migrated_graph: Sample) -> None:
    """独立找同一状态中答对可赢、答错不可赢的见证。再只沿可能抵达真结局的边查绕过。"""
    _, migration, _, view = migrated_graph
    sc = migration.scenario
    idx = build_index(sc)
    data = sc.structure.archetype_data
    final = {cp.id: cp for cp in data.choice_points if cp.stage == "final"}
    assert final
    answers = {c.action for cp in final.values() for c in cp.candidates if c.is_correct}
    keys = view.keys()
    for key in keys:
        if not final:
            break
        if view.dist_true(key) is None or not view.in_baseline(key):
            continue
        state = view.state(key)
        for cp in tuple(final.values()):
            if state.scene != cp.scene or state.ended:
                continue
            enabled = {m.action for m in view.menu(key) if m.enabled}
            if not all(c.action in enabled for c in cp.candidates):
                continue
            if not set(cp.infer_from) <= derivable(data, knowledge_set(idx, state)):
                continue
            winning = {
                e.action
                for e in view.edges(key)
                if e.target is not None and view.dist_true(e.target) is not None
            }
            if all((c.action in winning) == c.is_correct for c in cp.candidates):
                del final[cp.id]
    assert not final, final.keys()

    targets = {e.id for e in sc.endings if e.type == EndingType.true_end}
    todo = [k for _, k in view.entry_keys]
    seen = set(todo)
    while todo:
        k = todo.pop()
        assert view.state(k).ended not in targets
        for edge in view.edges(k):
            t = edge.target
            if (
                edge.action not in answers
                and t is not None
                and t not in seen
                and view.dist_true(t) is not None
            ):
                todo.append(t)
                seen.add(t)
