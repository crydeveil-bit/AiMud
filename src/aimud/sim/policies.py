"""模拟策略（C0 第 13.5 节）：随机型、贪心探索型、知情型、速通型。

贪心型与知情型共用同一个 ``seek``，差异只在 :meth:`GreedyExplorerPolicy.pick_candidate`。
推进状态不在此处（由 runner 经 ``step`` 完成）；这里只做"选哪个行为"。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from random import Random

from aimud.contracts.analysis import Analysis
from aimud.contracts.archetypes import ArchetypePlugin
from aimud.contracts.archetypes.investigation import ChoicePoint, derivable
from aimud.contracts.effects import EnterInterrupt, GrantKnowledge, MoveTo
from aimud.contracts.enums import SceneKind
from aimud.contracts.hashing import stable_hash
from aimud.contracts.ids import ActionId, KnowledgeId, SceneId
from aimud.contracts.interpreter_api import MenuItem
from aimud.contracts.scenario import Action, Scenario, is_display
from aimud.contracts.simulation import RunContext
from aimud.contracts.state import (
    LogicalKey,
    ScenarioIndex,
    State,
    completed_ticks,
    get_flag,
    has_knowledge,
    knowledge_set,
    logical_key,
)


def derive_seed(sim_seed: int, policy_name: str, i: int, stream: str) -> int:
    """第 i 局的随机流种子 ``H(sim_seed, policy_name, i, stream)``。

    stream 取 "p"（策略流）或 "o"（oracle 流）。
    """
    return stable_hash(sim_seed, policy_name, i, stream)


# ---------------------------------------------------------------- 静态预计算


@dataclass(frozen=True)
class SimStatic:
    """由剧本一次算好、不随状态变化的查表数据。"""

    choice_points: tuple[ChoicePoint, ...]  # 按声明顺序
    cp_actions: frozenset[ActionId]  # CP 集合：全部抉择点的全部候选行为
    cp_cands: tuple[frozenset[ActionId], ...]  # 与 choice_points 对应
    actions: dict[ActionId, Action]
    grants: dict[ActionId, tuple[KnowledgeId, ...]]  # 行为任一结果授予的知识
    move_targets: dict[ActionId, frozenset[SceneId]]  # 行为任一结果的 move_to 目标
    enters_interrupt: dict[ActionId, bool]  # 行为任一结果含 enter_interrupt
    scene_order: dict[SceneId, int]
    scene_kind: dict[SceneId, SceneKind]
    graph: dict[SceneId, tuple[SceneId, ...]]  # 静态场景图（邻居按场景声明顺序）
    dist_to: dict[SceneId, dict[SceneId, int]]  # dist_to[t][x] = x 到 t 的最短跳数


def build_static(sc: Scenario) -> SimStatic:
    """构造 :class:`SimStatic`（含静态场景图与各 normal 场景的反向 BFS 距离）。"""
    cps = tuple(sc.structure.archetype_data.choice_points)
    cp_cands = tuple(frozenset(c.action for c in cp.candidates) for cp in cps)
    actions: dict[ActionId, Action] = {}
    grants: dict[ActionId, tuple[KnowledgeId, ...]] = {}
    move_targets: dict[ActionId, frozenset[SceneId]] = {}
    enters_interrupt: dict[ActionId, bool] = {}
    for scene in sc.scenes:
        for a in scene.actions:
            actions[a.id] = a
            gs: list[KnowledgeId] = []
            ms: set[SceneId] = set()
            ei = False
            for _, block in a.outcomes:
                for e in block.effects:
                    if isinstance(e, GrantKnowledge):
                        gs.append(e.k)
                    elif isinstance(e, MoveTo):
                        ms.add(e.scene)
                    elif isinstance(e, EnterInterrupt):
                        ei = True
            grants[a.id] = tuple(gs)
            move_targets[a.id] = frozenset(ms)
            enters_interrupt[a.id] = ei

    order = {s.id: i for i, s in enumerate(sc.scenes)}
    kind = {s.id: s.kind for s in sc.scenes}
    normal = [s.id for s in sc.scenes if s.kind == SceneKind.normal]
    graph: dict[SceneId, tuple[SceneId, ...]] = {}
    for x in normal:
        nbrs: set[SceneId] = set()
        for a in next(s for s in sc.scenes if s.id == x).actions:
            nbrs |= {y for y in move_targets[a.id] if kind.get(y) == SceneKind.normal}
        graph[x] = tuple(sorted(nbrs, key=order.__getitem__))

    reverse: dict[SceneId, list[SceneId]] = {x: [] for x in normal}
    for x, ys in graph.items():
        for y in ys:
            reverse[y].append(x)
    dist_to: dict[SceneId, dict[SceneId, int]] = {}
    for t in normal:
        dist = {t: 0}
        queue = deque([t])
        while queue:
            y = queue.popleft()
            for x in reverse[y]:
                if x not in dist:
                    dist[x] = dist[y] + 1
                    queue.append(x)
        dist_to[t] = dist

    return SimStatic(
        choice_points=cps,
        cp_actions=frozenset().union(*cp_cands) if cp_cands else frozenset(),
        cp_cands=cp_cands,
        actions=actions,
        grants=grants,
        move_targets=move_targets,
        enters_interrupt=enters_interrupt,
        scene_order=order,
        scene_kind=kind,
        graph=graph,
        dist_to=dist_to,
    )


def available_actions(st: SimStatic, menu: list[MenuItem]) -> list[ActionId]:
    """A：菜单中可选且非纯展示的行为，保持菜单顺序。"""
    return [m.action for m in menu if m.enabled and not is_display(st.actions[m.action])]


# ---------------------------------------------------------------- 策略


class _Base:
    """公共部分：``bind`` 与静态数据缓存。"""

    name: str = ""

    def __init__(self) -> None:
        self._static: SimStatic | None = None
        self._sc_id: int | None = None
        self._analysis: Analysis | None = None

    def bind(
        self,
        sc: Scenario,
        idx: ScenarioIndex,
        analysis: Analysis | None,
        plugin: ArchetypePlugin | None,
    ) -> None:
        """开局前由 ``simulate`` 调用：注入静态数据与 analysis / plugin。"""
        self._static = build_static(sc)
        self._sc_id = id(sc)
        self._analysis = analysis

    def _st(self, sc: Scenario) -> SimStatic:
        if self._static is None or self._sc_id != id(sc):
            self._static = build_static(sc)
            self._sc_id = id(sc)
        return self._static


def _no_options() -> RuntimeError:
    return RuntimeError("当前状态没有可选的非展示行为（剧本或实现错误）")


class RandomPolicy(_Base):
    """随机型：在 A 中均匀随机。"""

    name = "random"

    def choose(
        self,
        sc: Scenario,
        idx: ScenarioIndex,
        s: State,
        menu: list[MenuItem],
        rng: Random,
        ctx: RunContext,
    ) -> ActionId:
        a_list = available_actions(self._st(sc), menu)
        if not a_list:
            raise _no_options()
        return rng.choice(a_list)


class GreedyExplorerPolicy(_Base):
    """贪心探索型：先 ``seek`` 抉择点，否则按"新知识 / 未试过 / 随机"探索。"""

    name = "greedy"

    # ---- 唯一的差异点
    def pick_candidate(
        self, sc: Scenario, idx: ScenarioIndex, s: State, cands: list[ActionId], rng: Random
    ) -> ActionId:
        return rng.choice(cands)

    # ---- 共用逻辑
    def _time_pressed(self, idx: ScenarioIndex, s: State) -> bool:
        """due 的条件 (b)：剩余步数只够走最快路线再加一格余量。

        状态不在 ``dist_true`` 中（或没有 Analysis）时回退到 ``completed_ticks ≥ ticks − 1``。
        """
        dist = self._analysis.dist_true.get(logical_key(s)) if self._analysis else None
        if dist is None:
            return completed_ticks(idx, s) >= idx.ticks - 1
        return idx.ticks * idx.steps_per_tick - s.step <= dist + idx.steps_per_tick

    def due(self, sc: Scenario, idx: ScenarioIndex, s: State, st: SimStatic) -> int | None:
        """声明顺序最前的 due 抉择点下标；没有则 None。"""
        data = sc.structure.archetype_data
        derived = derivable(data, knowledge_set(idx, s))
        late = self._time_pressed(idx, s)
        for i, cp in enumerate(st.choice_points):
            if get_flag(idx, s, cp.consume_flag):
                continue
            if set(cp.infer_from) <= derived or late:
                return i
        return None

    def seek(
        self,
        sc: Scenario,
        idx: ScenarioIndex,
        s: State,
        a_list: list[ActionId],
        rng: Random,
        st: SimStatic,
        tried: set[ActionId],
    ) -> ActionId | None:
        """C0 13.5 的 seek：作答 / 导航 / 就地停留 / 放弃（返回 None 交给探索）。"""
        ti = self.due(sc, idx, s, st)
        if ti is None:
            return None
        cp = st.choice_points[ti]
        cands = [a for a in a_list if a in st.cp_cands[ti]]
        if cands:
            return self.pick_candidate(sc, idx, s, cands, rng)
        if cp.scene == s.scene:
            return self._stay(idx, s, a_list, rng, st, tried)
        if st.scene_kind[s.scene] == SceneKind.interrupt:
            return None
        dist = st.dist_to.get(cp.scene)
        if dist is None:
            return None
        d = dist.get(s.scene)
        if d is None:
            return None
        hop = next((y for y in st.graph[s.scene] if dist.get(y) == d - 1), None)
        if hop is None:
            return None
        for a in a_list:
            if a not in st.cp_actions and hop in st.move_targets[a]:
                return a
        return None

    def _stay(
        self,
        idx: ScenarioIndex,
        s: State,
        a_list: list[ActionId],
        rng: Random,
        st: SimStatic,
        tried: set[ActionId],
    ) -> ActionId | None:
        """seek 第 3 步：人在抉择点场景但候选不可选时，留在原场景（重试 / 等待）。"""
        pool = [
            a
            for a in a_list
            if a not in st.cp_actions and not st.move_targets[a] and not st.enters_interrupt[a]
        ]
        if not pool:
            return None
        fresh = [a for a in pool if a not in tried]
        new = [a for a in fresh if any(not has_knowledge(idx, s, k) for k in st.grants[a])]
        if new:
            return new[0]
        if fresh:
            return fresh[0]
        return rng.choice(pool)

    def choose(
        self,
        sc: Scenario,
        idx: ScenarioIndex,
        s: State,
        menu: list[MenuItem],
        rng: Random,
        ctx: RunContext,
    ) -> ActionId:
        st = self._st(sc)
        a_list = available_actions(st, menu)
        if not a_list:
            raise _no_options()
        picked = self.seek(sc, idx, s, a_list, rng, st, ctx.tried)
        if picked is not None:
            return picked
        rest = [a for a in a_list if a not in st.cp_actions]
        new = [a for a in rest if any(not has_knowledge(idx, s, k) for k in st.grants[a])]
        if new:
            return next((a for a in new if a not in ctx.tried), new[0])
        fresh = [a for a in rest if a not in ctx.tried]
        if fresh:
            return fresh[0]
        # 规格未覆盖：A \ CP 为空（只剩候选）时在 A 中随机
        return rng.choice(rest if rest else a_list)


class InformedPolicy(GreedyExplorerPolicy):
    """知情型：与贪心型完全相同，只在选候选时调用 ``plugin.informed_choice``。"""

    name = "informed"

    def __init__(self) -> None:
        super().__init__()
        self._plugin: ArchetypePlugin | None = None

    def bind(
        self,
        sc: Scenario,
        idx: ScenarioIndex,
        analysis: Analysis | None,
        plugin: ArchetypePlugin | None,
    ) -> None:
        super().bind(sc, idx, analysis, plugin)
        self._plugin = plugin

    def pick_candidate(
        self, sc: Scenario, idx: ScenarioIndex, s: State, cands: list[ActionId], rng: Random
    ) -> ActionId:
        if self._plugin is not None:
            choice = self._plugin.informed_choice(sc, idx, s, cands)
            if choice is not None:
                return choice
        return rng.choice(cands)


class SpeedrunnerPolicy(_Base):
    """速通型：按 ``Analysis.edges`` 选使 ``time_cost + dist`` 最小的行为。

    先看 dist_true（到真结局），全不可达再看 dist_safe（到非失败结局）。
    """

    name = "speedrunner"

    def choose(
        self,
        sc: Scenario,
        idx: ScenarioIndex,
        s: State,
        menu: list[MenuItem],
        rng: Random,
        ctx: RunContext,
    ) -> ActionId:
        st = self._st(sc)
        an = self._analysis
        if an is None:
            raise RuntimeError("速通型需要 Analysis：请先调用 bind")
        a_list = available_actions(st, menu)
        if not a_list:
            raise _no_options()
        allowed = set(a_list)
        groups: dict[ActionId, list[LogicalKey]] = {}
        for e in an.edges[logical_key(s)]:
            if e.action in allowed:
                groups.setdefault(e.action, []).append(e.target)
        if not groups:
            return a_list[0]
        for dist in (an.dist_true, an.dist_safe):
            best: ActionId | None = None
            best_score = 0
            for a, targets in groups.items():
                scores = [st.actions[a].time_cost + dist[t] for t in targets if t in dist]
                if scores and (best is None or min(scores) < best_score):
                    best, best_score = a, min(scores)
            if best is not None:
                return best
        return next(iter(groups))
