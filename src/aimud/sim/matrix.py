"""以角色快照为唯一输入构造配对实验。每个分组键都由实际装备推导。"""

from collections.abc import Iterator, Mapping

from aimud.contracts.analysis import Analysis
from aimud.contracts.archetypes import ArchetypePlugin
from aimud.contracts.entry import EntryContext, witness
from aimud.contracts.meta import Catalog, Loadout
from aimud.contracts.oracle import BASELINE_PROFILE, ItemInstance
from aimud.contracts.scenario import Scenario
from aimud.contracts.simulation import Policy, RunRecord
from aimud.contracts.state import ScenarioIndex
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

type Cell = tuple[str, EntryContext, str]
type Matrix = dict[Cell, list[RunRecord]]


def loadouts(sc: Scenario, catalog: Catalog) -> dict[str, Loadout]:
    base = BASELINE_PROFILE
    roles = {
        "baseline": Loadout(
            proficiency=base.proficiency, erosion_band=base.erosion_band, carried=()
        ),
        "weak": Loadout(proficiency=(0,) * 8, erosion_band=2, carried=()),
        "strong": Loadout(proficiency=(3,) * 8, erosion_band=0, carried=()),
    }
    if sc.structure.entry_hooks:
        (hook,) = sc.structure.entry_hooks
        item = witness(hook, catalog)
        if item is None:
            raise ValueError(f"钩子 {hook.id} 无可购见证")
        instance = ItemInstance(instance_id="sim-slot-0", item=item.id, uses_left=item.uses)
        roles["strong_hook"] = Loadout(
            proficiency=roles["strong"].proficiency, erosion_band=0, carried=(instance,)
        )
    return roles


def _cells(sc: Scenario, catalog: Catalog) -> Iterator[tuple[Cell, Loadout]]:
    for role, loadout in loadouts(sc, catalog).items():
        _, entry, _ = loadout.derive(sc, catalog)
        policies = (
            ("greedy", "informed")
            if role == "strong_hook"
            else ("random", "greedy", "informed", "speedrunner", "evacuate")
        )
        for name in policies:
            yield (role, entry, name), loadout


def run_matrix(
    sc: Scenario,
    idx: ScenarioIndex,
    analysis: Analysis,
    plugin: ArchetypePlugin,
    *,
    catalog: Catalog,
    n: int,
    seed: int,
) -> Matrix:
    policies: tuple[Policy, ...] = (
        RandomPolicy(),
        GreedyExplorerPolicy(),
        InformedPolicy(),
        SpeedrunnerPolicy(),
        EvacuatePolicy(),
    )
    by_name = {p.name: p for p in policies}
    return {
        key: simulate(
            sc,
            idx,
            by_name[key[2]],
            oracle_factory,
            n,
            seed,
            analysis,
            plugin,
            loadout=loadout,
            catalog=catalog,
        )
        for key, loadout in _cells(sc, catalog)
    }


def verify_matrix(
    sc: Scenario,
    records: Mapping[Cell, list[RunRecord]],
    *,
    catalog: Catalog,
    n: int,
    seed: int,
    full_text: bool = True,
) -> None:
    """拦截缺角色、混开局、重号、错流和截断局。局数相同不能代替逐局配对。"""
    expected = dict(_cells(sc, catalog))
    if records.keys() != expected.keys() or n < 1:
        raise ValueError("矩阵不完整，角色、策略或开局不匹配")
    endings = {e.id for e in sc.endings}
    for key, snapshot in expected.items():
        role, ctx, name = key
        profile, _, _ = snapshot.derive(sc, catalog)
        runs = records[key]
        if len(runs) != n:
            raise ValueError(f"矩阵不完整，{role}/{name} 需要 {n} 局")
        for i, r in enumerate(runs):
            if (
                r.profile != profile
                or r.entry_context != ctx
                or r.policy != name
                or r.run_index != i
                or r.seed != derive_seed(seed, name, i, "p")
                or not r.logs
                or r.ending not in endings
                or r.logs[-1].ended != r.ending
                or len(r.option_counts) != len(r.logs)
                or len(r.new_knowledge) != len(r.logs)
                or (full_text and len(r.turn_chars) != len(r.logs))
            ):
                raise ValueError(f"矩阵不完整，{role}/{name} 第 {i} 局不匹配")
