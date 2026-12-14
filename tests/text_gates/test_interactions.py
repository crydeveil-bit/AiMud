"""以实盘两版全文核对交互审校的输入、命中区间和旧 Review 的兼容性。"""

import json
from pathlib import Path

import pytest

from aimud.archetypes import InvestigationPlugin
from aimud.contracts import issues
from aimud.contracts.config import SMALL_SCALE, release_metrics_config
from aimud.contracts.issues import Issue
from aimud.contracts.meta import RULES_VERSION, Catalog
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.llm import FakeLLMClient
from aimud.text_gates.interactions import grounded_mentions
from aimud.text_gates.model_gates import run_model_gates
from aimud.validator import validate

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "docs/reports/live-compile-2026-12-14/v2-live-small-s1"
STAMP = "AC_a0_n0__stamp/outcome/success/text"


@pytest.mark.parametrize(
    ("version", "review", "quote"),
    [
        ("original", "06", "登记册摊开的那页只有六个名字"),
        ("latest", "08", "摊开的那页只有六个名字"),
    ],
)
def test_archived_observation_and_new_promise(version, review, quote):
    sc = Scenario.model_validate_json((ARCHIVE / f"assembled-{version}.json").read_bytes())
    report = json.loads(next((ARCHIVE / "G7").glob(f"{review}-*.json")).read_bytes())
    issue = Issue.model_validate(report["content"]["issues"][0])
    expected = [(STAMP, 0, quote)]
    if version == "original":
        expected.insert(0, ("SC_a0_n0/first_visit", 0, "登记册摊开着"))
    assert grounded_mentions(sc, issue) == expected

    catalog = Catalog.model_validate_json((ROOT / "fixtures/catalog/v1.frozen.json").read_bytes())
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    result, graph = validate(sc, SMALL_SCALE, metrics, InvestigationPlugin(SMALL_SCALE), catalog)
    assert result.passed and graph is not None
    scene = sc.scenes[0]
    label = scene.actions[0].label
    addition = "请打开桌上的铁盒"
    seen = []

    def reply(request):
        if request.prompt_version == "M12a/spoiler.v1":
            return {"flagged": []}
        payload = json.loads(request.user_prompt.splitlines()[0])
        assert len(payload["outcome_context"]) == len(payload["outcomes"])
        if quote not in payload["outcomes"][0]:
            return {"undeclared": []}
        seen.append(request.attempt)
        assert payload["interactables"] == []
        context = payload["outcome_context"][0]
        assert context == {"from_menu": [0, 1], "observation": True, "leaves_scene": False}
        assert [payload["menu"][n] for n in context["from_menu"]] == [v.text for v in label]
        assert payload["outcome_context"][1]["leaves_scene"]
        assert "KN_mark" not in request.user_prompt and "grant_knowledge" not in request.user_prompt
        if addition not in payload["outcomes"][0]:
            return {"undeclared": []}
        # 虚构文本和越界位置在 L0 拦截。有效引文相同也只能授权被点名的变体。
        row = {"source": "outcomes", "index": 0, "quote": addition}
        if request.attempt > 1:
            assert (
                "核对 source" in request.user_prompt and "转发所有原文" not in request.user_prompt
            )
        if request.attempt == 1:
            row["quote"] = "转发所有原文"
        if request.attempt == 2:
            row["index"] = len(payload["outcomes"])
        return {"undeclared": [row, row]}

    def run():
        return run_model_gates(
            sc, build_index(sc), graph, contracts=[], llm_client=FakeLLMClient(reply), run_id="g7"
        )

    assert run() == [] and seen == [1]
    block = scene.actions[0].outcomes[0][1]
    for variants in [scene.text.first_visit, block.text]:
        variants[0] = variants[0].model_copy(update={"text": variants[0].text + addition + "。"})
    (finding,) = run()
    assert seen == [1, 1, 2, 3]
    assert finding.code == issues.M_UNDECLARED_INTERACTABLE
    assert len(finding.refs) == 5 and finding.refs[:3] == ["SC_a0_n0", STAMP, "0"]
    assert "转发" not in finding.message
    assert grounded_mentions(sc, finding) == [(STAMP, 0, addition)]
    for i, bad in enumerate(("SC_a0_n1", "AC_a0_n0__stamp/label", "-1", "9" * 5000, "99999")):
        refs = finding.refs.copy()
        refs[i] = bad
        assert grounded_mentions(sc, finding.model_copy(update={"refs": refs})) == []
    # 同样长度但不同原文的旧定位同样要失效。
    block.text[0] = block.text[0].model_copy(
        update={"text": block.text[0].text.replace("铁盒", "信箱")}
    )
    assert grounded_mentions(sc, finding) == []
