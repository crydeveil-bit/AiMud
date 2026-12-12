"""解释器性能基准（不被 pytest 收集）：uv run python tests/interpreter/bench_interp_successors.py"""

from __future__ import annotations

import time
from collections import deque
from pathlib import Path
from typing import Any

import aimud.interpreter as interp
from aimud.contracts.enums import Outcome
from aimud.contracts.oracle import CheckQuery, CostQuery, DispositionQuery
from aimud.contracts.scenario import Scenario, is_display
from aimud.contracts.state import State, build_index, logical_key

FIX = Path(__file__).resolve().parents[2] / "fixtures" / "micro" / "scenario.json"
MIN_SECONDS = 3.0


class FixedOracle:
    def check(self, q: CheckQuery) -> Outcome:
        return q.allowed[0]

    def cost(self, q: CostQuery) -> int:
        return 0

    def disposition(self, q: DispositionQuery) -> int:
        return 0


def main() -> None:
    t0 = time.perf_counter()
    sc = Scenario.model_validate_json(FIX.read_text(encoding="utf-8"))
    idx = build_index(sc)
    s0 = interp.initial_state(sc, idx)
    interp.successors(sc, idx, s0, interp.menu(sc, idx, s0)[0].action)  # 首次 compile
    cold = time.perf_counter() - t0

    disp = {a.id for scn in sc.scenes for a in scn.actions if is_display(a)}
    seen: dict[Any, State] = {logical_key(s0): s0}
    queue = deque([s0])
    pairs: list[tuple[State, str]] = []
    edges = branches = 0
    while queue:
        s = queue.popleft()
        if s.ended is not None:
            continue
        for m in interp.menu(sc, idx, s):
            if not m.enabled:
                continue
            brs = interp.successors(sc, idx, s, m.action)
            edges += 1
            branches += len(brs)
            if m.action not in disp:
                pairs.append((s, m.action))
            for b in brs:
                assert b.result is not None
                k = logical_key(b.result.state)
                if k not in seen:
                    seen[k] = b.result.state
                    queue.append(b.result.state)

    calls = br = 0
    t = time.perf_counter()
    while time.perf_counter() - t < MIN_SECONDS:
        for s, a in pairs:
            br += len(interp.successors(sc, idx, s, a))
            calls += 1
    el = time.perf_counter() - t

    oracle = FixedOracle()
    scalls = 0
    t = time.perf_counter()
    while time.perf_counter() - t < MIN_SECONDS:
        for s, a in pairs:
            interp.step(sc, idx, s, a, oracle)
            scalls += 1
    sel = time.perf_counter() - t

    print("F1 解释器基准")
    print("-" * 48)
    print(f"{'冷启动(含首次 compile)':<24}{cold * 1000:>12.2f} ms")
    print(f"{'可达状态数':<24}{len(seen):>12}")
    print(f"{'边数(状态,行为)':<24}{edges:>12}")
    print(f"{'分支数':<24}{branches:>12}")
    print(f"{'非展示 (状态,行为) 对':<24}{len(pairs):>12}")
    print("-" * 48)
    print(f"{'successors calls/s':<24}{calls / el:>12.0f}")
    print(f"{'successors branches/s':<24}{br / el:>12.0f}")
    print(f"{'successors 平均 us/call':<24}{el / calls * 1e6:>12.1f}")
    print(f"{'step calls/s':<24}{scalls / sel:>12.0f}")
    print(f"{'step 平均 us/call':<24}{sel / scalls * 1e6:>12.1f}")


if __name__ == "__main__":
    main()
