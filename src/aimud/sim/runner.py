"""模拟运行器（C0 第 11.3 节）：``simulate``。推进状态只用 ``step``。"""

from __future__ import annotations

from collections.abc import Callable
from random import Random

import aimud.interpreter as interp
from aimud.contracts.analysis import Analysis
from aimud.contracts.archetypes import ArchetypePlugin
from aimud.contracts.interpreter_api import StepLog
from aimud.contracts.oracle import Oracle
from aimud.contracts.scenario import Scenario
from aimud.contracts.simulation import Policy, RunContext, RunRecord
from aimud.contracts.state import ScenarioIndex
from aimud.sim.policies import available_actions, build_static, derive_seed


def simulate(
    sc: Scenario,
    idx: ScenarioIndex,
    policy: Policy,
    oracle_factory: Callable[[int], Oracle],
    n: int,
    seed: int,
    analysis: Analysis,
    plugin: ArchetypePlugin,
) -> list[RunRecord]:
    """跑 n 局。第 i 局的策略流与 oracle 种子见 ``derive_seed``；局与局、策略与策略互不影响。

    每局回合数上限为 ``ticks * steps_per_tick + 1``（C0 13.5 修订：剧本自身总步数；
    非展示行为至少耗时 1 步），
    超出抛 ``RuntimeError``。
    """
    if n < 1:
        raise ValueError("n 必须至少为 1")
    bind = getattr(policy, "bind", None)
    if callable(bind):
        bind(sc, idx, analysis, plugin)
    st = build_static(sc)
    limit = idx.ticks * idx.steps_per_tick + 1
    records: list[RunRecord] = []
    for i in range(n):
        p_seed = derive_seed(seed, policy.name, i, "p")
        rng = Random(p_seed)
        oracle = oracle_factory(derive_seed(seed, policy.name, i, "o"))
        ctx = RunContext()
        s = interp.initial_state(sc, idx)
        logs: list[StepLog] = []
        option_counts: list[int] = []
        new_knowledge: list[bool] = []
        while s.ended is None:
            if len(logs) >= limit:
                raise RuntimeError(f"第 {i} 局超过回合上限 {limit}（实现错误）")
            menu = interp.menu(sc, idx, s)
            option_counts.append(len(available_actions(st, menu)))
            action = policy.choose(sc, idx, s, menu, rng, ctx)
            ctx.tried.add(action)
            result = interp.step(sc, idx, s, action, oracle)
            new_knowledge.append(result.state.knowledge != s.knowledge)
            logs.append(result.log)
            s = result.state
        records.append(
            RunRecord(
                policy=policy.name,
                run_index=i,
                seed=p_seed,
                logs=logs,
                option_counts=option_counts,
                new_knowledge=new_knowledge,
                ending=s.ended,
            )
        )
    return records
