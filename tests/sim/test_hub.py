"""对照实验（Gemini 审核 K4 回归）：枢纽结构下贪心型不会盲目抢答，知情型显著更优。"""

from __future__ import annotations

import pytest
from pydantic import TypeAdapter
from sim_helpers import CATALOG, F1_METRICS, F1_SCALE, LOADOUT, hub_dict

from aimud.contracts.analysis import Analysis
from aimud.contracts.enums import EndingType
from aimud.contracts.interpreter_api import StepLog
from aimud.contracts.scenario import Scenario
from aimud.contracts.simulation import RunRecord
from aimud.contracts.state import ScenarioIndex, build_index
from aimud.oracle import oracle_factory
from aimud.sim.policies import GreedyExplorerPolicy, InformedPolicy
from aimud.sim.runner import simulate
from aimud.validator import validate
from aimud.validator.plugins.investigation import InvestigationPlugin

RUNS = 200
SEED = 20261211
FINAL_CANDS = {
    "AC_platform__call_stationmaster",
    "AC_platform__call_child",
    "AC_platform__call_self",
}


@pytest.fixture(scope="module")
def hub() -> tuple[Scenario, ScenarioIndex, Analysis, InvestigationPlugin]:
    sc = Scenario.model_validate(hub_dict())
    plugin = InvestigationPlugin(F1_SCALE)
    report, analysis = validate(sc, F1_SCALE, F1_METRICS, plugin)
    assert analysis is not None, report
    assert not [i for i in report.issues if i.severity == "error"], report
    return sc, build_index(sc), analysis, plugin


def _true_rate(sc: Scenario, recs: list[RunRecord]) -> float:
    types = {e.id: e.type for e in sc.endings}
    return sum(1 for r in recs if r.ending and types[r.ending] == EndingType.true_end) / len(recs)


def test_hub_knowledge_gap(
    hub: tuple[Scenario, ScenarioIndex, Analysis, InvestigationPlugin],
) -> None:
    sc, idx, analysis, plugin = hub
    greedy = simulate(
        sc,
        idx,
        GreedyExplorerPolicy(),
        oracle_factory,
        RUNS,
        SEED,
        analysis,
        plugin,
        loadout=LOADOUT,
        catalog=CATALOG,
    )
    informed = simulate(
        sc,
        idx,
        InformedPolicy(),
        oracle_factory,
        RUNS,
        SEED,
        analysis,
        plugin,
        loadout=LOADOUT,
        catalog=CATALOG,
    )
    # 两者都不会在第 1 回合（尚无任何线索）作答
    for recs in (greedy, informed):
        assert all(r.logs[0].action not in FINAL_CANDS for r in recs)
    gap = _true_rate(sc, informed) - _true_rate(sc, greedy)
    assert gap >= 0.4, gap

    # 同局号两路随机流配对。直到第一次不同的抉择，两者连 oracle 答案都相同。
    codec = TypeAdapter(list[StepLog])
    groups = [{c.action for c in cp.candidates} for cp in sc.structure.archetype_data.choice_points]
    differences = 0
    for blind, knowing in zip(greedy, informed, strict=True):
        assert blind.seed == knowing.seed
        for i, (one, two) in enumerate(zip(blind.logs, knowing.logs, strict=False)):
            if one.action != two.action:
                assert any(one.action in group and two.action in group for group in groups)
                assert codec.dump_json(blind.logs[:i]) == codec.dump_json(knowing.logs[:i])
                differences += 1
                break
        else:
            assert codec.dump_json(blind.logs) == codec.dump_json(knowing.logs)
    assert differences
