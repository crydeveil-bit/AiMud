"""运行时测试的共享辅助：脚本化 oracle、按行为 ID 算菜单编号、驱动 run_game。"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import aimud.interpreter as interp
from aimud.contracts.enums import Outcome
from aimud.contracts.oracle import CheckQuery, CostQuery, DispositionQuery, Oracle
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.runtime.game import run_game

FIX = Path(__file__).resolve().parents[2] / "fixtures" / "micro" / "scenario.json"


class ScriptedOracle:
    def __init__(self, checks: dict[str, Outcome] | None = None, cost_value: int = 0) -> None:
        self.checks = checks or {}
        self.cost_value = cost_value

    def check(self, q: CheckQuery) -> Outcome:
        return self.checks.get(q.source, Outcome.success)

    def cost(self, q: CostQuery) -> int:
        return self.cost_value

    def disposition(self, q: DispositionQuery) -> int:
        return 0


def load_sc() -> Scenario:
    return Scenario.model_validate_json(FIX.read_text(encoding="utf-8"))


def plan(
    sc: Scenario, actions: Sequence[str], oracle: Oracle
) -> tuple[list[str], list[list[str]], list[list[str]]]:
    """用解释器镜像推进：返回 (输入序列, 每步菜单标签, 每步叙事文本)。"""
    idx = build_index(sc)
    s = interp.initial_state(sc, idx)
    inputs: list[str] = []
    menus: list[list[str]] = []
    texts: list[list[str]] = [
        [interp.resolve_text(sc, r) for r in interp.render_opening(sc, idx, s)]
    ]
    for a in actions:
        items = interp.menu(sc, idx, s)
        menus.append([i.label for i in items])
        enabled = [i for i in items if i.enabled]
        n = [i.action for i in enabled].index(a) + 1
        inputs.append(str(n))
        r = interp.step(sc, idx, s, a, oracle)
        texts.append([interp.resolve_text(sc, x) for x in interp.render_turn(sc, idx, s, r)])
        s = r.state
    return inputs, menus, texts


def play(
    sc: Scenario,
    oracle: Oracle,
    inputs: Sequence[str],
    *,
    debug: bool = False,
    header_lines: Sequence[str] = (),
) -> tuple[int, list[str]]:
    it = iter(inputs)
    out: list[str] = []

    def input_fn(prompt: str) -> str:
        out.append(prompt)  # 与终端一致：提示符属于可见内容
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    code = run_game(
        sc, oracle, input_fn=input_fn, output_fn=out.append, debug=debug, header_lines=header_lines
    )
    return code, out


def assert_in_order(lines: Sequence[str], expected: Sequence[str]) -> None:
    pos = 0
    for e in expected:
        try:
            pos = lines.index(e, pos) + 1
        except ValueError:
            raise AssertionError(f"未按顺序找到：{e!r}") from None
