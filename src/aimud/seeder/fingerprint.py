"""G7 成品多样性。只取与文本、种子和 ID 命名无关的结构特征。"""

from collections import Counter
from graphlib import CycleError, TopologicalSorter

from aimud.contracts import issues
from aimud.contracts.archetypes.investigation import Conclusion
from aimud.contracts.effects import AdvanceAct, EnterInterrupt, MoveTo
from aimud.contracts.ids import id_prefix
from aimud.contracts.meta import Digest
from aimud.contracts.pipeline import StructuralScenario, content_digest
from aimud.contracts.scenario import Scenario


def _depth(conclusions: list[Conclusion]) -> int:
    """计算结论节点的最长依赖链。直接由知识推出的结论深度为 1。"""
    parents = {
        c.id: tuple(k for group in c.support_sets for k in group if id_prefix(k) == "CN")
        for c in conclusions
    }
    if len(parents) != len(conclusions):
        raise ValueError(issues.E_ID_DUP)
    depths: dict[str, int] = {}
    try:
        for node in TopologicalSorter(parents).static_order():
            if node not in parents:
                raise ValueError(f"{issues.E_REF_MISSING}: {node}")
            depths[node] = 1 + max((depths[p] for p in parents[node]), default=0)
    except CycleError as exc:
        raise ValueError(issues.E_CONCLUSION_CYCLE) from exc
    return max(depths.values(), default=0)


def _degrees(sc: Scenario | StructuralScenario) -> list[tuple[int, int]]:
    """静态出口图的（入度，出度）序列。同源同目标只计一条边。

    仅统计场景行为中显式指定目的地的出口。事件与打断返回依赖运行态，
    不推测其来源或去向。
    """
    outgoing: dict[str, set[str]] = {s.id: set() for s in sc.scenes}
    if len(outgoing) != len(sc.scenes):
        raise ValueError(issues.E_ID_DUP)
    incoming: Counter[str] = Counter()
    for scene in sc.scenes:
        targets = outgoing[scene.id]
        for action in scene.actions:
            for _, block in action.outcomes:
                for effect in block.effects:
                    if isinstance(effect, MoveTo | EnterInterrupt):
                        targets.add(effect.scene)
                    elif isinstance(effect, AdvanceAct):
                        targets.add(effect.entry)
        for target in sorted(targets):
            if target not in outgoing:
                raise ValueError(f"{issues.E_REF_MISSING}: {target}")
            incoming[target] += 1
    return sorted((incoming[src], len(targets)) for src, targets in outgoing.items())


def structural_fingerprint(sc: Scenario | StructuralScenario) -> Digest:
    """对 G7 的六项粗粒度特征计算 SHA-256(JCS)，不作为剧本完整性摘要。"""
    data = sc.structure.archetype_data
    return content_digest(
        {
            "archetype": sc.meta.archetype,
            "genre_shell": sc.meta.genre_shell,
            "degrees": _degrees(sc),
            "act_count": len(sc.structure.acts),
            "choice_point_count": len(data.choice_points),
            "conclusion_depth": _depth(data.conclusions),
        }
    )
