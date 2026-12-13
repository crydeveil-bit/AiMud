"""模拟运行器（C0-v2 §7.3、§8.3–8.4、§12.2）。逐局沿 M1 实际状态推进。"""

from __future__ import annotations

from collections.abc import Callable
from random import Random

import aimud.interpreter as interp
from aimud.contracts.analysis import Analysis
from aimud.contracts.archetypes import ArchetypePlugin
from aimud.contracts.enums import EndingType, is_safe_outcome
from aimud.contracts.interpreter_api import StepLog, StepResult
from aimud.contracts.meta import Catalog, Loadout
from aimud.contracts.oracle import ActorProfile, Oracle
from aimud.contracts.scenario import Scenario
from aimud.contracts.simulation import Policy, RunContext, RunRecord
from aimud.contracts.state import ScenarioIndex, State, logical_key, seen_knowledge_set
from aimud.contracts.text import text_length
from aimud.sim.policies import EvacuatePolicy, available_actions, build_static, derive_seed


def simulate(
    sc: Scenario,
    idx: ScenarioIndex,
    policy: Policy,
    oracle_factory: Callable[[int, ActorProfile, Catalog], Oracle],
    n: int,
    seed: int,
    analysis: Analysis,
    plugin: ArchetypePlugin,
    *,
    loadout: Loadout,
    catalog: Catalog,
    _on_turn: Callable[[int, State, StepResult], None] | None = None,
) -> list[RunRecord]:
    """从同一角色快照运行 n 局。测试回调接收局号、步前状态和实际执行结果。"""
    if type(n) is not int or n < 1:
        raise ValueError("n 必须至少为 1")
    profile, entry, _ = loadout.derive(sc, catalog)
    bind = getattr(policy, "bind", None)
    if callable(bind):
        bind(sc, idx, analysis, plugin)
    st = build_static(sc)
    limit = sum(a.total_steps + 1 for a in sc.structure.acts)
    start = interp.initial_state(sc, idx, entry)
    evacuation = policy if isinstance(policy, EvacuatePolicy) else None
    guaranteed = evacuation is not None and logical_key(start) in evacuation.w
    projection = getattr(analysis, "projection", True)
    # 这两类结局以最后一个耗时回合开始前的已获集合计分。
    exclude_last = {
        e.id
        for e in sc.endings
        if e.type == EndingType.survive
        or (e.type == EndingType.hidden and is_safe_outcome(e.meta.outcome))
    }

    records: list[RunRecord] = []
    for i in range(n):
        p_seed = derive_seed(seed, policy.name, i, "p")
        rng = Random(p_seed)
        oracle = oracle_factory(derive_seed(seed, policy.name, i, "o"), profile, catalog)
        ctx = RunContext()
        previous_fallbacks = evacuation.fallback_count if evacuation is not None else 0
        s = start
        logs: list[StepLog] = []
        option_counts: list[int] = []
        new_knowledge: list[bool] = []
        turn_chars: list[int] = []
        while s.ended is None:
            if len(logs) >= limit:
                raise RuntimeError(f"第 {i} 局超过回合上限 {limit}（实现错误）")
            menu = interp.menu(sc, idx, s)
            option_counts.append(len(available_actions(st, menu)))
            action = policy.choose(sc, idx, s, menu, rng, ctx)
            ctx.tried.add(action)
            result = interp.step(sc, idx, s, action, oracle, _projection=projection)
            new_knowledge.append(bool(result.log.knowledge_granted))
            turn_chars.append(
                sum(
                    text_length(interp.resolve_text(sc, ref))
                    for ref in interp.render_turn(sc, idx, s, result)
                )
            )
            if _on_turn is not None:
                _on_turn(i, s, result)
            logs.append(result.log)
            s = result.state
        seen = seen_knowledge_set(idx, s)
        scoring = seen.difference(logs[-1].knowledge_granted) if s.ended in exclude_last else seen
        records.append(
            RunRecord(
                policy=policy.name,
                run_index=i,
                seed=p_seed,
                logs=logs,
                option_counts=option_counts,
                new_knowledge=new_knowledge,
                ending=s.ended,
                profile=profile,
                entry_context=entry,
                scoring_knowledge=scoring,
                final_seen_knowledge=seen,
                final_export_bank=s.export_bank,
                turn_chars=turn_chars,
                guaranteed_at_entry=guaranteed,
                fallback_count=evacuation.fallback_count - previous_fallbacks
                if evacuation is not None
                else 0,
            )
        )
    return records
