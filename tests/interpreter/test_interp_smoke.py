"""解释器冒烟测试：F1 夹具上的 5 条路径（fixtures/micro/README.md 第 3 节）。

使用测试内自带的按脚本作答的桩 oracle；不导入 aimud.oracle。
"""

from __future__ import annotations

from pathlib import Path

import pytest

import aimud.interpreter as interp
from aimud.contracts.enums import Outcome
from aimud.contracts.interpreter_api import IllegalAction, InterpreterModule, StepResult
from aimud.contracts.oracle import CheckQuery, CostQuery, DispositionQuery
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import ScenarioIndex, State, build_index, logical_key

FIX = Path(__file__).resolve().parents[2] / "fixtures" / "micro" / "scenario.json"

_check: InterpreterModule = interp  # type: ignore[assignment]


class ScriptedOracle:
    """check 按行为 ID 取脚本答案（默认 success）；cost / disposition 恒答 0。"""

    def __init__(self, checks: dict[str, Outcome] | None = None) -> None:
        self.checks = checks or {}

    def check(self, q: CheckQuery) -> Outcome:
        return self.checks.get(q.source, Outcome.success)

    def cost(self, q: CostQuery) -> int:
        return 0

    def disposition(self, q: DispositionQuery) -> int:
        return 0


@pytest.fixture(scope="module")
def sc() -> Scenario:
    return Scenario.model_validate_json(FIX.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def idx(sc: Scenario) -> ScenarioIndex:
    return build_index(sc)


def run(
    sc: Scenario,
    idx: ScenarioIndex,
    actions: list[str],
    oracle: ScriptedOracle | None = None,
) -> tuple[State, list[StepResult]]:
    o = oracle or ScriptedOracle()
    s = interp.initial_state(sc, idx)
    results: list[StepResult] = []
    for a in actions:
        r = interp.step(sc, idx, s, a, o)
        results.append(r)
        s = r.state
    return s, results


def test_initial_state_and_menu(sc: Scenario, idx: ScenarioIndex) -> None:
    s0 = interp.initial_state(sc, idx)
    assert s0.scene == "SC_platform" and s0.step == 0 and s0.ended is None
    items = interp.menu(sc, idx, s0)
    assert [m.action for m in items][:3] == [
        "AC_platform__read_board",
        "AC_platform__count_shoes",
        "AC_platform__examine_stairs",
    ]
    descend = next(m for m in items if m.action == "AC_platform__descend")
    assert not descend.enabled  # 需要 PG_descent >= 1
    opening = interp.render_opening(sc, idx, s0)
    assert opening and interp.resolve_text(sc, opening[0])


def test_true_end(sc: Scenario, idx: ScenarioIndex) -> None:
    s, rs = run(
        sc,
        idx,
        [
            "AC_platform__read_board",
            "AC_platform__examine_stairs",
            "AC_platform__descend",
            "AC_well__measure_rope",
            "AC_well__call_stationmaster",
        ],
    )
    assert s.ended == "ED_true_name"
    assert s.step == 5
    assert interp.menu(sc, idx, s) == []
    assert rs[-1].log.ended == "ED_true_name"
    texts = [interp.resolve_text(sc, r) for r in interp.render_turn(sc, idx, rs[-2].state, rs[-1])]
    assert texts and all(texts)


def test_survive(sc: Scenario, idx: ScenarioIndex) -> None:
    s, _ = run(
        sc, idx, ["AC_platform__examine_stairs", "AC_platform__descend", "AC_well__cut_rope"]
    )
    assert s.ended is not None and s.step == 3
    assert s.ended == "ED_survive_dawn"


def test_wrong_answer(sc: Scenario, idx: ScenarioIndex) -> None:
    s, _ = run(
        sc, idx, ["AC_platform__examine_stairs", "AC_platform__descend", "AC_well__call_child"]
    )
    assert s.ended == "ED_fail_drowned" and s.step == 3


def test_timeout(sc: Scenario, idx: ScenarioIndex) -> None:
    acts = ["AC_platform__to_archive", "AC_archive__back"] * 4
    s, rs = run(sc, idx, acts)
    assert s.ended == "ED_fail_last_train"
    assert s.step == 8
    assert "EV_tick_last_train" in rs[-1].log.events_fired
    assert rs[-1].log.ticks_crossed == [4]
    # 在耗尽之前不应结束
    assert all(r.state.ended is None for r in rs[:-1])


def test_midgame_divergence(sc: Scenario, idx: ScenarioIndex) -> None:
    s0 = interp.initial_state(sc, idx)
    o = ScriptedOracle()
    s1 = interp.step(sc, idx, s0, "AC_platform__to_archive", o).state
    burn = interp.step(sc, idx, s1, "AC_archive__burn_ledger", o)
    assert burn.log.events_fired == ["EV_smoke", "EV_bell"]
    assert "OV_archive__smoke" in interp.active_overlays(sc, idx, burn.state)
    turn = interp.render_turn(sc, idx, s1, burn)
    assert any(r.slot == "OV_archive__smoke" for r in turn)
    shrine = interp.step(sc, idx, s1, "AC_archive__shrine_ledger", o)
    assert shrine.log.events_fired == []
    assert "OV_archive__smoke" not in interp.active_overlays(sc, idx, shrine.state)
    # 入参不被修改
    assert interp.initial_state(sc, idx) == s0


def test_illegal_action(sc: Scenario, idx: ScenarioIndex) -> None:
    s0 = interp.initial_state(sc, idx)
    with pytest.raises(IllegalAction):
        interp.step(sc, idx, s0, "AC_platform__descend", ScriptedOracle())  # enabled_when 不成立
    with pytest.raises(IllegalAction):
        interp.step(sc, idx, s0, "AC_well__cut_rope", ScriptedOracle())  # 不在当前场景
    with pytest.raises(IllegalAction):
        interp.step(sc, idx, s0, "AC_nope", ScriptedOracle())


def test_successors_match_step(sc: Scenario, idx: ScenarioIndex) -> None:
    s, _ = run(sc, idx, ["AC_platform__examine_stairs", "AC_platform__descend"])
    branches = interp.successors(sc, idx, s, "AC_well__measure_rope")
    assert all(b.fault is None and b.result is not None for b in branches)
    # 分支按 trace 字典序（Outcome 规范顺序、整数升序）；同一结果下 cost 答案各取 0 / 1
    order = {Outcome.success: 0, Outcome.failure: 1, Outcome.partial: 2}
    keys = [tuple(order[a] if isinstance(a, Outcome) else a for _, a in b.trace) for b in branches]
    assert keys == sorted(keys)
    assert {b.trace[0][1] for b in branches} == set(order)
    for b in branches:
        assert b.result is not None
        out = b.trace[0][1]
        assert isinstance(out, Outcome)
        if all(a == 0 for _, a in b.trace[1:]):  # 脚本 oracle 的 cost 恒 0
            o = ScriptedOracle({"AC_well__measure_rope": out})
            direct = interp.step(sc, idx, s, "AC_well__measure_rope", o)
            assert logical_key(b.result.state) == logical_key(direct.state)
            assert direct.log.trace == b.trace
