"""用离线结构化输出验证 M9 的引用过滤与只读边界。"""

import json
from pathlib import Path

import pytest

from aimud.contracts.pipeline import CriticReport
from aimud.contracts.scenario import Scenario
from aimud.critic import review_scenario, review_with_stats
from aimud.llm import FakeLLMClient, load_prompt

DIMENSIONS = ("weirdness", "novelty", "twist", "npc", "choice_tension", "prose")


@pytest.fixture
def scenario() -> Scenario:
    path = Path(__file__).resolve().parents[2] / "fixtures/acts/positive_3acts.json"
    return Scenario.model_validate_json(path.read_bytes())


def _issue(*refs: str, dimension: str = "prose", severity: str = "warning") -> dict[str, object]:
    return dict(
        dimension=dimension,
        severity=severity,
        refs=list(refs),
        message="两处笔记在同一时刻使用了不同称呼。",
        suggestion="核对登船前后的称呼。",
    )


def test_review_is_read_only_and_covers_all_dimensions(scenario: Scenario) -> None:
    before = scenario.model_dump_json(by_alias=True)
    refs = [
        "EN_boat",
        "FC_a",
        "SC_a",
        "AC_a__inspect",
        "EV_summary",
        "ED_true",
        "OV_bell",
        "KN_sum",
        "CN_mid",
        "CP_final",
        "AT_b",
    ]
    report = CriticReport.model_validate(
        dict(issues=[_issue(*refs, dimension=d) for d in DIMENSIONS], summary="检查完毕")
    )
    client = FakeLLMClient([report])
    assert review_scenario(scenario, llm_client=client, run_id="case") == report
    assert scenario.model_dump_json(by_alias=True) == before
    (req,) = client.calls
    version, prompt = load_prompt("M9", "critic", 1)
    assert (req.layer, req.tier, req.run_id, req.prompt_version) == (
        "G7",
        "strong",
        "case",
        version,
    )
    assert req.schema is CriticReport and req.system_prompt == prompt
    assert all(d in prompt for d in DIMENSIONS)
    assert all(s in prompt for s in ("形容词", "伪转折", "从头到脚", "推理总结"))
    assert json.loads(req.user_prompt) == json.loads(before)


def test_filter_preserves_order_and_counts_only_discarded_issues(scenario: Scenario) -> None:
    raw = CriticReport.model_validate(
        dict(
            issues=[
                _issue("SC_missing", "AC_a__inspect", "SC_a", "SC_a/first_visit", severity="error"),
                _issue("EN_unknown"),
                _issue("CI_shell", "ED_fake", scenario.meta.id),
                _issue("CP_final", "CN_final", "FC_c", dimension="choice_tension"),
            ],
            summary="保留原总评。",
        )
    )
    before = raw.model_dump_json()
    report, discarded = review_with_stats(
        scenario, llm_client=FakeLLMClient([raw]), run_id="filter"
    )
    assert discarded == 2
    assert report.summary == raw.summary
    assert report.issues == [
        raw.issues[0].model_copy(update={"refs": ["AC_a__inspect", "SC_a"]}),
        raw.issues[3],
    ]
    assert raw.model_dump_json() == before


@pytest.mark.parametrize("unfounded", [False, True])
def test_no_actionable_findings(scenario: Scenario, unfounded: bool) -> None:
    raw = dict(issues=[_issue("SC_ghost")] if unfounded else [], summary="未发现可定位问题")
    client = FakeLLMClient({("G7", "M9/critic.v1"): [raw]})
    report, discarded = review_with_stats(scenario, llm_client=client, run_id="empty")
    assert report == CriticReport(issues=[], summary="未发现可定位问题")
    assert discarded == int(unfounded)


def test_repeated_critic_evidence_counted_once(scenario):
    raw = dict(issues=[_issue("SC_a", "SC_a", "SC_missing")], summary="局部建议")
    report, dropped = review_with_stats(scenario, llm_client=FakeLLMClient([raw]), run_id="crit")
    assert dropped == 0 and report.issues[0].refs == ["SC_a"]
