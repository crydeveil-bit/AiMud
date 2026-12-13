"""解释器性质测试：C0 9.2 引理、step / successors 一致性、确定性重放（F1 夹具）。"""

from __future__ import annotations

import dataclasses
import json
import random
from collections import deque
from typing import Any

import interp_helpers as h
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import aimud.interpreter as interp
from aimud.contracts.constants import MAX_TIER_STEP
from aimud.contracts.enums import OUTCOME_ORDER, Outcome
from aimud.contracts.interpreter_api import Branch, ScenarioFault, StepResult
from aimud.contracts.oracle import CheckQuery, CostQuery, DispositionQuery, OracleAnswer
from aimud.contracts.scenario import Scenario, is_display
from aimud.contracts.state import ScenarioIndex, State, build_index, logical_key, logical_key_bytes

MAX_CONSECUTIVE_DISPLAY = 4
MAX_STEPS = 200


def load() -> tuple[Scenario, ScenarioIndex]:
    """每次从 JSON 重新读入并新建 Scenario 与 ScenarioIndex。"""
    sc = h.micro().scenario
    return sc, build_index(sc)


@pytest.fixture(scope="module")
def micro_pair() -> tuple[Scenario, ScenarioIndex]:
    return load()


class RandomOracle(h.NoModifiers):
    """种子化随机 oracle：check 在 allowed 中均匀选，cost / disp 在 0..MAX_TIER_STEP 中选。"""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng

    def check(self, q: CheckQuery) -> Outcome:
        return self.rng.choice(q.allowed)

    def cost(self, q: CostQuery) -> int:
        return self.rng.randint(0, MAX_TIER_STEP)

    def disposition(self, q: DispositionQuery) -> int:
        return self.rng.randint(0, MAX_TIER_STEP)


def rank(a: OracleAnswer) -> int:
    return OUTCOME_ORDER.index(a) if isinstance(a, Outcome) else a


def reachable(sc: Scenario, idx: ScenarioIndex) -> tuple[dict[Any, State], int, int]:
    """BFS 穷举全部可达状态（按 logical_key 去重）。返回 (状态表, 边数, 分支数)。"""
    s0 = interp.initial_state(sc, idx)
    seen: dict[Any, State] = {logical_key(s0): s0}
    queue = deque([s0])
    edges = branches = 0
    while queue:
        s = queue.popleft()
        if s.ended is not None:
            continue
        for m in interp.menu(sc, idx, s):
            if not m.enabled:
                continue
            for b in interp.successors(sc, idx, s, m.action):
                branches += 1
                assert b.fault is None and b.result is not None
                edges += 1
                k = logical_key(b.result.state)
                if k not in seen:
                    seen[k] = b.result.state
                    queue.append(b.result.state)
    return seen, edges, branches


def test_reachable_states_stats(micro_pair: tuple[Scenario, ScenarioIndex]) -> None:
    seen, edges, branches = reachable(*micro_pair)
    assert len(seen) > 20
    assert branches == edges >= len(seen) - 1
    assert any(s.ended is not None for s in seen.values())


def test_display_action_preserves_logical_key(micro_pair: tuple[Scenario, ScenarioIndex]) -> None:
    """标准 4（C0 9.2 引理）：纯展示行为不改变逻辑状态，且只有一个分支。"""
    sc, idx = micro_pair
    seen, _, _ = reachable(sc, idx)
    checked = 0
    for s in seen.values():
        if s.ended is not None:
            continue
        for m in interp.menu(sc, idx, s):
            if not m.enabled or not is_display(_action(sc, m.action)):
                continue
            brs = interp.successors(sc, idx, s, m.action)
            assert len(brs) == 1 and brs[0].trace == ()
            r = brs[0].result
            assert r is not None
            assert logical_key(r.state) == logical_key(s)
            checked += 1
    assert checked > 0


def _action(sc: Scenario, aid: str) -> Any:
    for sc_ in sc.scenes:
        for a in sc_.actions:
            if a.id == aid:
                return a
    raise KeyError(aid)


def test_branch_count_is_product_of_domains(micro_pair: tuple[Scenario, ScenarioIndex]) -> None:
    """AC_well__measure_rope：三结果 check，heavy 代价按结果各自询问（F1 手算）。"""
    sc, idx = micro_pair
    s = interp.initial_state(sc, idx)
    o = RandomOracle(random.Random(0))
    for a in ["AC_platform__examine_stairs", "AC_platform__descend"]:
        s = interp.step(sc, idx, s, a, o).state
    brs = interp.successors(sc, idx, s, "AC_well__measure_rope")
    by_outcome: dict[Outcome, int] = {}
    for b in brs:
        first = b.trace[0][1]
        assert isinstance(first, Outcome)
        by_outcome[first] = by_outcome.get(first, 0) + 1
    assert set(by_outcome) == set(OUTCOME_ORDER)
    # 每个结果下的分支数 = 该结果之后各 cost/disp 询问值域大小（MAX_TIER_STEP+1）的乘积
    for out in OUTCOME_ORDER:
        sub = [b for b in brs if b.trace[0][1] == out]
        n_extra = len(sub[0].trace) - 1
        assert all(len(b.trace) - 1 == n_extra for b in sub)
        assert len(sub) == (MAX_TIER_STEP + 1) ** n_extra
    assert sum(by_outcome.values()) == len(brs)
    # 有 cost_tag 的结果至少有 MAX_TIER_STEP+1 个分支
    assert max(by_outcome.values()) >= MAX_TIER_STEP + 1


def _canon(b: Branch) -> tuple[int, ...]:
    return tuple(rank(a) for _, a in b.trace)


def _check_successors_shape(brs: list[Branch]) -> None:
    traces = [b.trace for b in brs]
    assert len(set(traces)) == len(traces)
    keys = [_canon(b) for b in brs]
    assert keys == sorted(keys)
    # 同一前缀下的下一个询问键一致
    nxt: dict[tuple[Any, ...], set[str | None]] = {}
    for b in brs:
        for i in range(len(b.trace) + 1):
            prefix = tuple(b.trace[:i])
            qk = b.trace[i][0] if i < len(b.trace) else None
            nxt.setdefault(prefix, set()).add(qk)
    for prefix, ks in nxt.items():
        if len(ks) > 1:
            # 同一前缀既有终止又有继续询问是不允许的
            raise AssertionError(f"前缀 {prefix} 下询问键不一致: {ks}")


def serialize_log(log: Any) -> str:
    return json.dumps(dataclasses.asdict(log), sort_keys=True, ensure_ascii=False, default=str)


def walk(sc: Scenario, idx: ScenarioIndex, seed: int, check: bool) -> list[tuple[bytes, str]]:
    """按种子随机游走到终止；check=True 时逐步断言 step 与 successors 的一致性。"""
    rng = random.Random(seed)
    oracle = RandomOracle(random.Random(seed ^ 0x5DEECE66D))
    s = interp.initial_state(sc, idx)
    record: list[tuple[bytes, str]] = [(logical_key_bytes(idx, s), "")]
    disp_run = 0
    for _ in range(MAX_STEPS):
        if s.ended is not None:
            break
        enabled = [m.action for m in interp.menu(sc, idx, s) if m.enabled]
        assert enabled, "非终止状态菜单中没有可选行为"
        if disp_run >= MAX_CONSECUTIVE_DISPLAY:
            non = [a for a in enabled if not is_display(_action(sc, a))]
            if non:
                enabled = non
        a = rng.choice(enabled)
        disp = is_display(_action(sc, a))
        disp_run = disp_run + 1 if disp else 0
        if check:
            brs = interp.successors(sc, idx, s, a)
            _check_successors_shape(brs)
        try:
            r: StepResult = interp.step(sc, idx, s, a, oracle)
            fault: ScenarioFault | None = None
        except ScenarioFault as e:
            r, fault = None, e  # type: ignore[assignment]
        if check:
            if fault is not None:
                match = [b for b in brs if b.trace == fault.trace]
                assert len(match) == 1 and match[0].fault is not None
                assert match[0].fault.code == fault.code
            else:
                assert r is not None
                match = [b for b in brs if b.trace == r.log.trace]
                assert len(match) == 1, "step 的 trace 不在 successors 中"
                assert match[0].result is not None
                assert match[0].result.state == r.state
                assert match[0].result.log == r.log
                if not disp:
                    assert r.state.step > s.step
        if fault is not None:
            record.append((b"FAULT", fault.code))
            break
        assert r is not None
        s = r.state
        record.append((logical_key_bytes(idx, s), serialize_log(r.log)))
    else:
        raise AssertionError("游走未在步数上限内终止")
    return record


@settings(max_examples=500, deadline=None, derandomize=True)
@given(seed=st.integers(min_value=0, max_value=2**32 - 1))
def test_random_walk_step_successors_consistent_and_replayable(
    micro_pair: tuple[Scenario, ScenarioIndex], seed: int
) -> None:
    first = walk(*micro_pair, seed, check=True)
    sc2, idx2 = load()  # 新构建，不共享缓存 / 对象
    second = walk(sc2, idx2, seed, check=False)
    assert first == second
    assert first[-1][0] != b"FAULT"
