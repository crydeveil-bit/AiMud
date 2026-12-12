"""脚本化自玩：把"想做的事"翻译成菜单编号，喂给真正的 M11 运行时并留下 transcript。

做法：先用同一个种子的 ReferenceOracle 和公开 API（menu / step）在本进程里预演一遍，
得到每回合应输入的编号；再用 ``python -m aimud.runtime play`` 以同一种子、同一输入
真正跑一局，transcript 由运行时自己写出。最后核对 transcript 的结局行。

用法：uv run python fixtures/handwritten/tools/selfplay.py [名称 ...]
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from aimud.contracts.freeze import load_frozen
from aimud.contracts.state import build_index, knowledge_set
from aimud.interpreter import initial_state, menu, step
from aimud.oracle import ReferenceOracle

HERE = Path(__file__).resolve().parent.parent
FROZEN = HERE / "scenario.frozen.json"
OUT_DIR = HERE / "playthroughs"

# 计划项：行为 ID；或 (行为 ID, 目标知识)——已持有就跳过，没拿到就再试一次。
Item = str | tuple[str, str]


@dataclass
class Plan:
    name: str
    seed: int
    expect: str  # 结局 ID
    steps: list[Item]
    midnight: list[str] = field(default_factory=lambda: ["AC_midnight__cover"])
    idle: list[str] = field(default_factory=list)  # 计划走完但未结束时的候补


PLANS = [
    Plan(
        name="true",
        seed=7,
        expect="ED_true_settled",
        steps=[
            "AC_bridge__ask_vendor",
            "AC_bridge__to_registry",
            ("AC_registry__compare", "KN_tally"),
            ("AC_registry__guestbook", "KN_bound"),
            ("AC_registry__ashes", "KN_appendix"),
            "AC_registry__back",
            "AC_bridge__to_belltower",
            ("AC_belltower__ask_ringer", "KN_strike_river"),
            ("AC_belltower__inscription", "KN_bell_sunk"),
            "AC_belltower__back",
            "AC_bridge__to_dock",
            ("AC_dock__agen_flood", "KN_drowned"),
            "AC_dock__hire",
            "AC_dock__cp_quay",
            "AC_oldquay__doors",
            "AC_oldquay__to_bellpit",
            "AC_bellpit__clear",
            "AC_bellpit__read",
            "AC_bellpit__cp_living",
        ],
        midnight=["AC_midnight__count", "AC_midnight__window"],
    ),
    Plan(
        name="survive",
        seed=11,
        expect="ED_survive_boat",
        steps=[
            "AC_bridge__watch",
            "AC_bridge__notice",
            "AC_bridge__to_shrine",
            "AC_shrine__stele",
            "AC_shrine__elder",
            ("AC_shrine__backroom", "KN_drowned"),
            "AC_shrine__back",
            "AC_bridge__to_dock",
            "AC_dock__agen_vanished",
            "AC_dock__hire",
            "AC_dock__cp_sluice",
            "AC_sluice__gearhouse",
            "AC_sluice__agen_gate",
            "AC_sluice__wheel",
            "AC_sluice__downstream",
            "AC_oldquay__doors",
            "AC_oldquay__house",
        ],
        midnight=["AC_midnight__window", "AC_midnight__cover"],
        idle=["AC_oldquay__shore", "AC_oldquay__house", "AC_oldquay__doors"],
    ),
    Plan(
        name="fail",
        seed=23,
        expect="ED_fail_reconciled",
        steps=[
            "AC_bridge__to_pharmacy",
            ("AC_pharmacy__ledger", "KN_tally"),
            ("AC_pharmacy__apprentice", "KN_bound"),
            "AC_pharmacy__grind",
            "AC_pharmacy__back",
            "AC_bridge__to_belltower",
            "AC_belltower__beam",
            "AC_belltower__ring",
            "AC_belltower__back",
            "AC_bridge__to_dock",
            ("AC_dock__agen_flood", "KN_drowned"),
            "AC_dock__hire",
            "AC_dock__cp_bend",
            "AC_sluice__downstream",
            "AC_oldquay__call",
            "AC_oldquay__to_bellpit",
            "AC_bellpit__clear",
            "AC_bellpit__cp_dead",
        ],
        midnight=["AC_midnight__count", "AC_midnight__cover"],
    ),
]


def rehearse(plan: Plan) -> tuple[list[str], list[str], str | None]:
    """预演：返回 (输入编号, 实际行为, 结局 ID)。"""
    frozen = load_frozen(FROZEN.read_text(encoding="utf-8"))
    sc = frozen.scenario
    idx = build_index(sc)
    oracle = ReferenceOracle(plan.seed)
    s = initial_state(sc, idx)
    queue: list[Item] = list(plan.steps)
    tries: dict[int, int] = {}
    mid = list(plan.midnight)
    inputs: list[str] = []
    taken: list[str] = []
    while s.ended is None and len(taken) < 40:
        enabled = [it.action for it in menu(sc, idx, s) if it.enabled]
        choice: str | None = None
        if s.scene == "SC_midnight":
            want = mid.pop(0) if mid else "AC_midnight__cover"
            choice = want if want in enabled else enabled[0]
        else:
            while queue and choice is None:
                item = queue[0]
                act, goal = (item, None) if isinstance(item, str) else item
                if goal is not None and goal in knowledge_set(idx, s):
                    queue.pop(0)
                    continue
                if act not in enabled:
                    print(f"  [{plan.name}] 跳过不可选：{act}", file=sys.stderr)
                    queue.pop(0)
                    continue
                choice = act
                n = tries.get(id(item), 0) + 1
                tries[id(item)] = n
                if goal is None or n >= 2:
                    queue.pop(0)
            if choice is None:
                choice = next((a for a in plan.idle if a in enabled), None)
                if choice is None:
                    raise RuntimeError(f"[{plan.name}] 计划走完仍未结束，场景 {s.scene}")
        inputs.append(str(enabled.index(choice) + 1))
        taken.append(choice)
        s = step(sc, idx, s, choice, oracle).state
    return inputs, taken, s.ended


def play(plan: Plan) -> None:
    inputs, taken, ended = rehearse(plan)
    print(f"[{plan.name}] seed={plan.seed} turns={len(taken)} ending={ended}")
    if ended != plan.expect:
        raise SystemExit(f"[{plan.name}] 预演结局 {ended} ≠ 期望 {plan.expect}")
    OUT_DIR.mkdir(exist_ok=True)
    out = OUT_DIR / f"{plan.name}_seed{plan.seed}.txt"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "aimud.runtime",
            "play",
            str(FROZEN),
            "--seed",
            str(plan.seed),
            "--transcript",
            str(out),
        ],
        input="\n".join(inputs) + "\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        raise SystemExit(f"[{plan.name}] 运行时退出码 {proc.returncode}: {proc.stderr}")
    last = out.read_text(encoding="utf-8").rstrip().splitlines()[-1]
    print(f"  transcript={out.name} last={last}")
    print(f"  actions={taken}")


def main() -> None:
    names = set(sys.argv[1:])
    for plan in PLANS:
        if not names or plan.name in names:
            play(plan)


if __name__ == "__main__":
    main()
