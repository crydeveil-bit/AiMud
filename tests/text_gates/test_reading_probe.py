"""读题接口只交付可见文字，分层按实际完整笔记计算。"""

from dataclasses import fields, replace
from pathlib import Path

import pytest

from aimud.archetypes import InvestigationPlugin
from aimud.contracts import issues
from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.freeze import load_frozen
from aimud.contracts.meta import DEFAULT_META_CONFIG, RULES_VERSION, Catalog, HeirSpec, World
from aimud.contracts.play import load_play_package
from aimud.contracts.state import build_index
from aimud.meta import create_profile
from aimud.text_gates.reading_probe import (
    Reading,
    compare_notes,
    measure_navigation,
    navigate,
    probe_reading,
)
from aimud.validator import validate

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "docs/reports/live-compile-2026-12-14/v2-live-medium-s1-v4-frozen"


@pytest.fixture(scope="module")
def live():
    catalog = Catalog.model_validate_json((ROOT / "fixtures/catalog/v1.frozen.json").read_bytes())
    sc = load_frozen((LIVE / "frozen.json").read_text("utf8"), catalog=catalog).scenario
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    report, graph = validate(sc, MEDIUM_SCALE, metrics, InvestigationPlugin(MEDIUM_SCALE), catalog)
    assert report.passed and graph is not None
    return sc, build_index(sc), graph


def test_no_author_data_and_no_ordinal_guess_when_evidence_missing():
    view = Reading(
        ("木架上横列三件展品。",),
        (
            "样本左孔起毛：紫盒、黑盒左孔起毛，红盒右孔起毛。",
            "样本缎面：紫盒、红盒缎面，黑盒绒面。",
        ),
        (("离开", True), ("选红盒", True), ("推门", False), ("选紫盒", True), ("选黑盒", True)),
    )
    assert [f.name for f in fields(view)] == ["paragraphs", "journals", "options"]
    assert compare_notes(view) == 3
    assert compare_notes(replace(view, options=tuple(reversed(view.options)))) == 2
    assert compare_notes(replace(view, journals=view.journals[:1])) is None
    assert compare_notes(replace(view, journals=())) is None


def test_real_entry_variants_current_projection_and_full_notebook_are_distinct(live):
    def reader(view):
        assert view.paragraphs and view.journals and view.options
        assert all(isinstance(text, str) for text in view.journals)
        return compare_notes(view)

    rows = list(probe_reading(*live, reader))
    assert all(r.correct and r.answered for r in rows)
    assert len({r.entry for r in rows}) == 2
    assert all(r.projected <= r.seen and all(p <= r.projected for p in r.proofs) for r in rows)
    stats = {}
    for cp in live[0].structure.archetype_data.choice_points:
        cases = [r for r in rows if r.question == cp.id]
        assert len(cases) == len({(r.entry, r.variants, r.projected, r.seen) for r in cases})
        stats[cp.id] = (
            len({(r.entry, r.variants, r.projected) for r in cases}),
            len(cases),
            min(len(r.seen) for r in cases),
            max(len(r.seen) for r in cases),
            sum(r.projected != r.seen for r in cases),
        )
    assert stats == {
        "CP_bag": (8, 8, 3, 5, 0),
        "CP_crop": (16, 128, 2, 9, 120),
        "CP_role": (16, 2048, 2, 13, 2032),
    }


def test_unanswered_is_not_success_and_incomplete_inventory_is_not_a_pass(live):
    first = next(probe_reading(*live, lambda _: None))
    assert not first.answered and not first.correct
    with pytest.raises(ValueError, match=issues.E_QUERY_LIMIT):
        list(probe_reading(*live, compare_notes, limit=1))
    with pytest.raises(ValueError, match="可选项"):
        next(probe_reading(*live, lambda _: -1))


def test_exploration_uses_visible_history_and_skips_disabled_choices():
    view = Reading(
        ("两扇门前有个木盒。",), (), (("推灰门", False), ("推白门", True), ("查看木盒", True))
    )
    assert navigate(view, (), 1) == 2
    assert navigate(view, ("查看木盒",), 1) == 1
    choices = replace(view, options=(("查看木盒", True), ("核对刻痕后前往柜台", True)))
    assert {navigate(choices, (), i) for i in range(32)} == {1, 2}
    assert {navigate(choices, (), i, prefer_movement=True) for i in range(32)} == {2}
    assert navigate(choices, ("核对刻痕后前往柜台",), 1, prefer_movement=True) == 1


def test_full_navigation_uses_the_release_package_and_counts_all_runs():
    config = DEFAULT_META_CONFIG
    catalog = Catalog.model_validate_json((ROOT / "fixtures/catalog/v1.frozen.json").read_bytes())
    package = load_play_package((LIVE / "play.json").read_text("utf8"), catalog=catalog)
    world = World(
        rules_version=config.version,
        catalog_version=catalog.version,
        library_sha256="0" * 64,
        profiles=[],
    )
    heir = HeirSpec(
        profile_id="reader",
        name="调查员",
        created_at="2026-12-14T00:00:00Z",
        proficiency=(2, 2, 2, 2, 1, 1, 1, 1),
    )
    profile = create_profile(world, heir, config).profiles[0]
    args = package, profile, catalog, config
    report = measure_navigation(*args, runs=32)
    assert report.runs == 32
    assert report.endings == ("ED_late",) * 32
    assert report.true_rate == report.proven_rate == 0
    assert measure_navigation(*args, runs=2).endings == report.endings[:2]
    with pytest.raises(ValueError, match=issues.E_QUERY_LIMIT):
        measure_navigation(*args, runs=1, max_steps=1)
