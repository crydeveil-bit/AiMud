"""用三幕真实图验证前缀选择、询问重放、首次授予顺序和作答前菜单。"""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from aimud.archetypes import InvestigationPlugin
from aimud.contracts import issues
from aimud.contracts.config import ACTS_TEST_SCALE, MetricsConfig
from aimud.contracts.meta import Catalog
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.text_gates.witness import Witness, build_witnesses
from aimud.validator import validate

_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "acts"
_CATALOG = Catalog.model_validate_json((_ROOT / "catalog.json").read_bytes())
_METRICS = MetricsConfig(tier=ACTS_TEST_SCALE.tier, thresholds=(), technical=True)


@pytest.fixture
def raw():
    return json.loads((_ROOT / "positive_3acts.json").read_bytes())


def _action(raw, name):
    return next(a for scene in raw["scenes"] for a in scene["actions"] if a["id"] == name)


def _graph(raw, *, negative=False):
    sc = Scenario.model_validate(raw)
    report, analysis = validate(
        sc, ACTS_TEST_SCALE, _METRICS, InvestigationPlugin(ACTS_TEST_SCALE), _CATALOG
    )
    assert analysis is not None, report.issues
    if not negative:
        assert report.passed, report.issues
    return sc, build_index(sc), analysis


def test_shortest_playable_prefix_does_not_pool_other_routes(raw):
    # c0 直达终局只需登船、进值班室、检定擦亮罗盘。绕路调查所得不得混入笔记。
    sc, idx, analysis = _graph(raw)
    witnesses = build_witnesses(sc, idx, analysis)
    assert witnesses == {
        "CP_mid": Witness(("船印只在石缆上。",), ("沿石缆下船", "沿草缆下船", "沿纸缆下船")),
        "CP_final": Witness(("活水在东。",), ("推开东窗", "推开西窗", "推开北窗")),
    }
    assert build_witnesses(sc, idx, analysis) == witnesses


def test_final_requires_winning_consequence_at_the_same_state(raw):
    # 最短的可推理路径未获得摘要，选对仍无法取胜；旁路在 B 幕收集两项材料。
    east = _action(raw, "AC_c__east")
    east["outcomes"][0][1]["effects"].pop()
    raw["events"].append(
        dict(
            id="EV_win",
            kind="conditional",
            act="AT_c",
            trigger_mode="once",
            when={
                "op": "all",
                "args": [
                    {"op": "flag", "var": "FL_final", "value": True},
                    {"op": "has", "k": "KN_sum"},
                ],
            },
            effects=[{"type": "end_scenario", "ending": "ED_true"}],
            text=[{"text": "潮声平息。"}],
            narration_seed="潮声",
        )
    )
    # 材料授予顺序与定义顺序相反。重复授予不应记第二遍。
    grants = _action(raw, "AC_b__collect")["outcomes"][0][1]["effects"]
    grants.reverse()
    grants.append(grants[0])
    east["label"].insert(0, {"when": {"op": "has", "k": "KN_sum"}, "text": "拉开东窗"})
    candidates = raw["structure"]["archetype_data"]["choice_points"][1]["candidates"]
    candidates.reverse()
    candidates[-1]["value"] = "内部值"
    final = build_witnesses(*_graph(raw))["CP_final"]
    assert final.notes == (
        "航标曾经漂移。",
        "潮向被改过。",
        "潮向和漂移的航标连成新航线。",
        "活水在东。",
    )
    assert final.labels == ("推开北窗", "推开西窗", "拉开东窗")


def test_cross_act_prefers_live_branches_to_a_doomed_detour(raw):
    # 同为一步可推理，先发现的慢查使错选到达的 SC_trap 已经注定失败。
    raw["meta"]["scale"] = "medium"
    slow = deepcopy(_action(raw, "AC_a__inspect"))
    slow.update(id="AC_a__slow", time_cost=3)
    slow["outcomes"][0][1]["effects"] = [{"type": "grant_knowledge", "k": "KN_a"}]
    raw["scenes"][0]["actions"].insert(0, slow)
    rope = _action(raw, "AC_a__rope")["outcomes"][0][1]
    rope["effects"][-1]["entry"] = "SC_trap"
    rope["is_doom_omen"] = True
    _action(raw, "AC_a__next")["outcomes"][0][1]["effects"][-1]["entry"] = "SC_quay"
    _action(raw, "AC_a__stone")["label"].insert(
        0, {"when": {"op": "clock_cmp", "cmp": "ge", "value": 1}, "text": "沿湿缆下船"}
    )
    assert build_witnesses(*_graph(raw))["CP_mid"].labels[0] == "沿石缆下船"


def test_hook_only_knowledge_is_not_a_baseline_proof(raw):
    _action(raw, "AC_a__inspect")["visible_when"] = {
        "op": "item_cmp",
        "var": "IT_key",
        "cmp": "ge",
        "value": 1,
    }
    with pytest.raises(ValueError, match=issues.E_CP_UNINFERABLE):
        build_witnesses(*_graph(raw, negative=True))


def test_final_wrong_answer_also_wins(raw):
    _action(raw, "AC_c__west")["outcomes"][0][1]["effects"][-1]["ending"] = "ED_true"
    with pytest.raises(ValueError, match=issues.E_CP_FINAL_NO_EFFECT):
        build_witnesses(*_graph(raw, negative=True))


def test_medium_cannot_use_an_ordinary_mid_proof_instead(raw):
    raw["meta"]["scale"] = "medium"
    _action(raw, "AC_a__rope")["outcomes"][0][1]["effects"][-1]["entry"] = "SC_b"
    with pytest.raises(ValueError, match=issues.E_CP_CROSS_ACT):
        build_witnesses(*_graph(raw, negative=True))


def test_replay_must_match_graph_even_when_menu_is_unchanged(raw):
    _, _, analysis = _graph(raw)
    _action(raw, "AC_a__inspect")["time_cost"] = 2
    changed = Scenario.model_validate(raw)
    with pytest.raises(ValueError, match=issues.E_REPLAY_DIVERGED):
        build_witnesses(changed, build_index(changed), analysis)
