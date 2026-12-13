"""simulate：F1 上五种策略的冒烟、确定性与随机流独立性。"""

from __future__ import annotations

import dataclasses

import pytest
from sim_helpers import CATALOG, F1_METRICS, F1_SCALE, LOADOUT, build, dump

import aimud.interpreter as interp
from aimud.contracts.analysis import Analysis
from aimud.contracts.entry import EntryContext
from aimud.contracts.oracle import BASELINE_PROFILE
from aimud.contracts.scenario import Scenario
from aimud.contracts.simulation import Policy
from aimud.contracts.state import ScenarioIndex, build_index
from aimud.oracle import oracle_factory
from aimud.sim.policies import (
    EvacuatePolicy,
    GreedyExplorerPolicy,
    InformedPolicy,
    RandomPolicy,
    SpeedrunnerPolicy,
    derive_seed,
)
from aimud.sim.runner import simulate
from aimud.validator import validate
from aimud.validator.plugins.investigation import InvestigationPlugin

SEED = 20261211
POLICIES: list[type[Policy]] = [
    RandomPolicy,
    GreedyExplorerPolicy,
    InformedPolicy,
    SpeedrunnerPolicy,
    EvacuatePolicy,
]


@pytest.fixture(scope="module")
def f1() -> tuple[Scenario, ScenarioIndex, Analysis, InvestigationPlugin]:
    sc = build()
    plugin = InvestigationPlugin(F1_SCALE)
    report, analysis = validate(sc, F1_SCALE, F1_METRICS, plugin)
    assert analysis is not None, report
    return sc, build_index(sc), analysis, plugin


def run(
    f1: tuple[Scenario, ScenarioIndex, Analysis, InvestigationPlugin],
    cls: type[Policy],
    n: int,
    seed: int = SEED,
) -> list:  # type: ignore[type-arg]
    sc, idx, analysis, plugin = f1
    return simulate(
        sc, idx, cls(), oracle_factory, n, seed, analysis, plugin, loadout=LOADOUT, catalog=CATALOG
    )


@pytest.mark.parametrize("cls", POLICIES)
def test_f1_runs_end_with_consistent_records(f1, cls) -> None:  # type: ignore[no-untyped-def]
    records = run(f1, cls, 20)
    assert len(records) == 20
    name = cls().name
    for i, r in enumerate(records):
        assert r.policy == name and r.run_index == i
        assert r.seed == derive_seed(SEED, name, i, "p")
        assert r.ending is not None
        assert r.profile == BASELINE_PROFILE and r.entry_context == EntryContext()
        assert r.new_knowledge == [bool(log.knowledge_granted) for log in r.logs]
        assert r.final_seen_knowledge == {k for log in r.logs for k in log.knowledge_granted}
        assert len(r.turn_chars) == len(r.logs) and all(count > 0 for count in r.turn_chars)
        assert r.logs and r.logs[-1].ended == r.ending
        assert len(r.option_counts) == len(r.new_knowledge) == len(r.logs)
        assert all(c >= 1 for c in r.option_counts)


def test_policy_names() -> None:
    assert [c().name for c in POLICIES] == [
        "random",
        "greedy",
        "informed",
        "speedrunner",
        "evacuate",
    ]


@pytest.mark.parametrize("cls", POLICIES)
def test_same_seed_is_byte_identical(f1, cls) -> None:  # type: ignore[no-untyped-def]
    assert dump(run(f1, cls, 10)) == dump(run(f1, cls, 10))


@pytest.mark.parametrize("cls", POLICIES)
def test_changing_n_does_not_change_earlier_runs(f1, cls) -> None:  # type: ignore[no-untyped-def]
    short, long = run(f1, cls, 5), run(f1, cls, 10)
    assert dump(short) == dump(long[:5])


def test_different_seed_changes_random_stream(f1) -> None:  # type: ignore[no-untyped-def]
    assert dump(run(f1, RandomPolicy, 10)) != dump(run(f1, RandomPolicy, 10, seed=SEED + 1))


def test_policy_streams_are_independent(f1) -> None:  # type: ignore[no-untyped-def]
    alone = dump(run(f1, GreedyExplorerPolicy, 8))
    run(f1, RandomPolicy, 8)
    run(f1, InformedPolicy, 8)
    assert dump(run(f1, GreedyExplorerPolicy, 8)) == alone
    # 贪心与知情配对，同一对的两路流仍独立。
    for stream in ("p", "o"):
        paired = derive_seed(SEED, "informed", 0, stream)
        assert derive_seed(SEED, "greedy", 0, stream) == paired
        assert derive_seed(SEED, "random", 0, stream) != paired
    assert derive_seed(SEED, "informed", 0, "p") != derive_seed(SEED, "informed", 0, "o")


def test_turn_limit_raises_runtime_error(f1, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    # 模拟解释器未推进的实现错误。故障注入只替换返回值，不改剧本或共享索引。
    step = interp.step
    count = 0

    def stuck(sc, idx, s, *args, **kwargs):
        nonlocal count
        count += 1
        return dataclasses.replace(step(sc, idx, s, *args, **kwargs), state=s)

    monkeypatch.setattr(interp, "step", stuck)
    limit = sum(a.total_steps + 1 for a in f1[0].structure.acts)
    with pytest.raises(RuntimeError, match=f"回合上限 {limit}"):
        run(f1, RandomPolicy, 3)
    assert count == limit


@pytest.mark.parametrize("n", [0, -1])
def test_reject_nonpositive_runs(f1, n: int) -> None:
    with pytest.raises(ValueError, match="n"):
        run(f1, RandomPolicy, n)
