"""M12a 逐文本位检查与 G3 合同的菜单覆盖。"""

import re
from pathlib import Path
from typing import Any

import pytest

from aimud.contracts import issues
from aimud.contracts.analysis import Analysis
from aimud.contracts.config import ACTS_TEST_SCALE, MetricsConfig
from aimud.contracts.enums import ScaleTier, Severity
from aimud.contracts.meta import Catalog
from aimud.contracts.migrations import migrate_v1_to_v2
from aimud.contracts.pipeline import (
    ContentPrefs,
    SceneContract,
    materialize_structural_preview,
    strip_texts,
)
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.text_gates.code_gates import FORBIDDEN_TERMS, _style_checks, run_text_code_gates
from aimud.validator import InvestigationPlugin, validate

ROOT = Path(__file__).resolve().parents[2]
ACTS = ROOT / "fixtures/acts"


def _analysis(sc: Scenario) -> Analysis:
    catalog = Catalog.model_validate_json((ACTS / "catalog.json").read_bytes())
    metrics = MetricsConfig(tier=ScaleTier.acts_test, thresholds=(), technical=True)
    report, analysis = validate(
        sc, ACTS_TEST_SCALE, metrics, InvestigationPlugin(ACTS_TEST_SCALE), catalog
    )
    assert report.passed and analysis is not None, report.issues
    return analysis


@pytest.fixture(scope="module")
def sample() -> tuple[Scenario, Analysis]:
    sc = Scenario.model_validate_json((ACTS / "positive_3acts.json").read_bytes())
    return sc, _analysis(sc)


@pytest.fixture
def data(sample: tuple[Scenario, Analysis]) -> dict[str, Any]:
    return sample[0].model_dump(mode="json")


def _contract(scene: str, *ids: str) -> SceneContract:
    return SceneContract.model_validate(
        dict(
            scene=scene,
            act="AT_a" if scene == "SC_a" else "AT_b",
            kind="normal",
            summary="沿岸看船。",
            exits=[],
            related_facts=[],
            must_provide=[],
            budgets=dict(
                min_actions=1,
                max_actions=10,
                max_effectful_once=2,
                max_local_knowledge=1,
                max_local_flags=1,
                max_time_cost=3,
                allowed_tiered=[],
            ),
            interactables=list(ids),
            expected_entry="岸边",
            tone_beat="setup",
        )
    )


def test_handwritten_town_passes_style_lint() -> None:
    folder = ROOT / "fixtures/handwritten"
    raw = (folder / "migration_v2.json").read_bytes()
    sc = migrate_v1_to_v2(
        (folder / "scenario.json").read_bytes(),
        raw,
        raw,
        old_scale=None,
        old_metrics=None,
        validator_version="2.0.0",
        migrated_at="2026-12-13T00:00:00Z",
    ).scenario
    # 历史样板有已知死叠加段，本项只验画风，不需要重建 72 万状态的图。
    assert sc.meta.title == "沉钟镇"
    assert list(_style_checks(sc, build_index(sc), None)) == []


def test_all_hard_terms_match_frozen_style_guide() -> None:
    guide = (ROOT / "docs/design/style-guide.md").read_text(encoding="utf-8")
    section = guide.split("### 2.1", 1)[1].split("### 2.2", 1)[0]
    rules = [row.split("|")[2] for row in section.splitlines() if row.startswith("| **")]
    assert tuple(re.findall(r"`([^`]+)`", "".join(rules))) == FORBIDDEN_TERMS


@pytest.mark.parametrize("term", FORBIDDEN_TERMS)
def test_lint_reports_every_hard_term(
    data: dict[str, Any], sample: tuple[Scenario, Analysis], term: str
) -> None:
    data["scenes"][0]["text"]["first_visit"][0]["text"] = f"上面写着「{term}」。"
    sc = Scenario.model_validate(data)
    (error,) = run_text_code_gates(sc, build_index(sc), sample[1])
    assert error.code == issues.E_STYLE_FORBIDDEN
    assert error.refs == ["SC_a/first_visit", "0"] and term in error.message
    assert error.severity == Severity.error and error.layer == "TEXT"


def test_preferences_and_non_scene_fields(
    data: dict[str, Any], sample: tuple[Scenario, Analysis]
) -> None:
    data["qualities"]["knowledge"][0]["journal"] = "正午落雪。"
    data["structure"]["acts"][0]["goal_text"] = "查清冒名的事。"
    data["codex_entries"] = [
        dict(
            id="CX_log",
            title="落雪",
            text="纸上落雪。",
            world_anchors=[],
            unlock_on=["ED_true"],
            fact_refs=["FC_a"],
        )
    ]
    data["events"][0]["narration_seed"] = "此编译字段含禁用词！"
    data["events"][0]["text"][0]["text"] = "钟上落雪。"
    data["overlays"][0]["text"] = "落雪。"
    data["endings"][0]["text"][0]["text"] = "入夜落雪。"
    sc = Scenario.model_validate(data)
    assert run_text_code_gates(sc, build_index(sc), sample[1]) == []
    prefs = ContentPrefs(banned_elements=["落雪", "", "落雪"], banned_motifs=["冒名"])
    errors = run_text_code_gates(sc, build_index(sc), sample[1], content_prefs=prefs)
    assert all(e.code == issues.E_STYLE_FORBIDDEN for e in errors)
    assert [e.refs[0] for e in errors] == [
        f"{sc.events[0].id}/text",
        "OV_bell",
        f"{sc.endings[0].id}/text",
        "KN_a/journal",
        "AT_a/goal_text",
        "CX_log/title",
        "CX_log/text",
    ]


def test_draft_and_m2_findings_survive_combination(data: dict[str, Any]) -> None:
    data["truth"]["facts"][0]["spoiler_terms"] = ["船票"]
    data["scenes"][0]["text"]["first_visit"][0]["text"] = "船票" * 111
    actions = data["scenes"][0]["actions"]
    actions[1]["label"][0]["text"] = "沿石缆下船再找路"
    actions[0]["outcomes"][0][1]["text"][0]["text"] = "字迹[DRAFT:x]！"
    sc = Scenario.model_validate(data)
    errors = run_text_code_gates(sc, build_index(sc), _analysis(sc))
    assert [e.code for e in errors] == [
        issues.E_SPOILER_TERM,
        issues.E_CP_ASYMMETRIC,
        issues.E_TEXT_LENGTH,
        issues.E_STYLE_FORBIDDEN,
        issues.E_DRAFT_TEXT,
    ]
    assert errors[-1].layer == "RELEASE"
    assert errors[-1].refs == ["AC_a__inspect/outcome/success/text", "0"]


def test_preview_always_fails_release(sample: tuple[Scenario, Analysis]) -> None:
    sc = materialize_structural_preview(strip_texts(sample[0]))
    errors = run_text_code_gates(sc, build_index(sc), sample[1])
    slots = {e.refs[0] for e in errors if e.code == issues.E_DRAFT_TEXT}
    assert {"KN_a/journal", "AT_a/goal_text", "OV_bell", "AC_a__next/label"} <= slots


def test_menu_name_alias_and_scene_scope(
    data: dict[str, Any], sample: tuple[Scenario, Analysis]
) -> None:
    sc, analysis = sample
    contract = _contract("SC_a", "EN_boat")
    assert run_text_code_gates(sc, build_index(sc), analysis, contracts=[contract]) == []
    data["truth"]["entities"][0].update(name="夜航线", aliases=["渡船"])
    sc = Scenario.model_validate(data)
    assert not run_text_code_gates(sc, build_index(sc), analysis, contracts={"SC_a": contract})
    errors = run_text_code_gates(
        sc,
        build_index(sc),
        analysis,
        contracts=[_contract("SC_b", "EN_boat"), _contract("SC_a", "EN_missing")],
    )
    assert [e.refs for e in errors] == [["SC_b", "EN_boat"], ["SC_a", "EN_missing"]]
    assert all(e.code == issues.E_INTERACTABLE_UNCOVERED and e.layer == "TEXT" for e in errors)


def test_unreachable_label_cannot_cover_entity(data: dict[str, Any]) -> None:
    action = data["scenes"][0]["actions"][4]
    action["label"] = [
        {"when": {"op": "has", "k": "KN_a"}, "text": "登船"},
        {"when": {"op": "has", "k": "KN_a"}, "text": "登上渡船！"},
        {"text": "往前走"},
    ]
    sc = Scenario.model_validate(data)
    errors = run_text_code_gates(
        sc, build_index(sc), _analysis(sc), contracts=[_contract("SC_a", "EN_boat")]
    )
    assert [e.code for e in errors] == [
        issues.E_TEXT_DEAD_VARIANT,
        issues.E_INTERACTABLE_UNCOVERED,
        issues.E_STYLE_FORBIDDEN,
    ]
    assert errors[0].refs == errors[-1].refs == ["AC_a__next/label", "1"]
