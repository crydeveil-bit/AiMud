"""手写三幕样本使用冻结目录和正式发行门槛，不用技术测试档。"""

from pathlib import Path

import pytest

from aimud.contracts import issues
from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.constants import CONTRACTS_VERSION
from aimud.contracts.enums import Difficulty, ScaleTier
from aimud.contracts.freeze import freeze
from aimud.contracts.meta import DEFAULT_META_CONFIG as CONFIG
from aimud.contracts.meta import Catalog, HeirSpec, World
from aimud.contracts.play import project_for_play
from aimud.contracts.scenario import Provenance, Scenario
from aimud.contracts.state import build_index, seen_knowledge_set
from aimud.meta import create_profile, equip, exchange, settle
from aimud.runtime.loader import load_scenario
from aimud.runtime.replay import advance, make_run_id, new_run, replay
from aimud.sim import check
from aimud.text_gates import run_text_code_gates
from aimud.validator import InvestigationPlugin, check_menu_plan, validate

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
NOW = "2026-12-13T00:00:00Z"


@pytest.fixture(scope="module")
def portrait():
    sc = Scenario.model_validate_json((FIXTURES / "handwritten_medium/scenario.json").read_bytes())
    catalog = Catalog.model_validate_json((FIXTURES / "catalog/v1.frozen.json").read_bytes())
    assert sc.meta.scale == ScaleTier.medium and sc.meta.difficulty == Difficulty.D2
    return sc, catalog


def test_full_graph_and_text_gates(portrait):
    sc, catalog = portrait
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, CONFIG.version)
    plugin = InvestigationPlugin(MEDIUM_SCALE)
    report, analysis = validate(sc, MEDIUM_SCALE, metrics, plugin, catalog)
    assert report.passed and analysis is not None, report.issues
    assert {i.code for i in report.issues} == {issues.W_HOOK_EXCLUSIVE}
    assert {tuple(i.refs) for i in report.issues} == {("AC_passage__unlock",)}
    assert len(sc.structure.acts) == 3 and len(sc.scenes) == 30
    assert sum(len(s.actions) for s in sc.scenes) == 210
    assert analysis.act_state_counts == (5354, 7674, 11784)
    assert [cp.stage for cp in sc.structure.archetype_data.choice_points] == ["mid", "mid", "final"]
    idx = build_index(sc)
    assert check_menu_plan(sc, idx, analysis) == []
    assert run_text_code_gates(sc, idx, analysis) == []


@pytest.mark.parametrize("difficulty", [Difficulty.D2, Difficulty.D3])
def test_official_release(portrait, difficulty):
    sc, catalog = portrait
    if difficulty != sc.meta.difficulty:
        sc = sc.model_copy(update={"meta": sc.meta.model_copy(update={"difficulty": difficulty})})
    report = check(sc, catalog=catalog, scale=MEDIUM_SCALE, full_text=True)
    assert report.passed, report.issues
    stats = dict(report.stats)
    assert stats["debug"] == 0 and stats["release_eligible"] == 1
    assert stats["turn_chars_p95"] <= 350


def test_playable_path_and_settlement(portrait, tmp_path):
    sc, catalog = portrait
    source = Provenance(
        layer_hashes=[],
        prompt_versions=[],
        model_ids=[],
        created_at=NOW,
        contracts_version=CONTRACTS_VERSION,
        validator_version=CONTRACTS_VERSION,
        catalog_version=catalog.version,
    )
    package = project_for_play(freeze(sc, source, catalog=catalog))
    path = tmp_path / "play.json"
    path.write_text(package.model_dump_json(), encoding="utf-8")
    package = load_scenario(path)
    world = World(
        rules_version=CONFIG.version,
        catalog_version=catalog.version,
        library_sha256="0" * 64,
        profiles=[],
    )
    heir = HeirSpec(profile_id="p", name="孟", created_at=NOW, proficiency=(2, 2, 2, 2, 1, 1, 1, 1))
    profile = create_profile(world, heir, CONFIG).profiles[0]
    world = world.model_copy(update={"profiles": [profile.model_copy(update={"points": 12})]})
    world = exchange(world, "p", "CI_key", catalog, CONFIG, instance_id="key")
    profile = equip(world, "p", ["key"], CONFIG).profiles[0]
    args = (package, catalog, CONFIG)
    save = new_run(profile, *args, run_id=make_run_id(package), oracle_seed=7, saved_at=NOW)
    for action in (
        "gate__passage",
        "passage__unlock",
        "supply__sample",
        "inspect__strip",
        "rack__batch",
        "window__blue",
        "red__chart",
        "mirror__proof",
        "frame__scale",
        "retouch__panels",
        "proof__strip",
        "ruler__sheet",
        "enlarger__left",
        "stage__order",
        "camera__duties",
        "bell__diagram",
        "coats__compare",
        "receipt__copy",
        "receipt__stub",
        "projector__still",
        "type__shutter",
    ):
        save = advance(save, *args, "AC_" + action, saved_at=NOW)
    session = replay(save, *args)
    assert session.state.ended == "ED_true"
    assert {"KN_index", "KN_mirror", "KN_cuff", "KN_duties", "KN_hand"} <= seen_knowledge_set(
        session.idx, session.state
    )
    locked = profile.model_copy(update={"active_run": save.run_id})
    world = world.model_copy(update={"profiles": [locked]})
    world, summary = settle(world, save, *args, abandon=False, settled_at=NOW, heir=None)
    assert summary.points_earned > 0
    assert {i.item: i.uses_left for i in world.profiles[0].inventory} == {"CI_key": 1, "CI_copy": 2}
    assert [entry.codex_id for entry in world.codex] == ["CX_register"]
