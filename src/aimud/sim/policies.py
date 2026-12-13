"""模拟策略（C0 第 13.5 节、C0-v2 第 12.2 节）：随机、贪心、知情、速通与撤离。

贪心型与知情型共用同一个 ``seek``，差异只在 :meth:`GreedyExplorerPolicy.pick_candidate`。
推进状态不在此处（由 runner 经 ``step`` 完成）；这里只做"选哪个行为"。
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from random import Random

from aimud.contracts.analysis import Analysis, Edge
from aimud.contracts.archetypes import ArchetypePlugin
from aimud.contracts.archetypes.investigation import ChoicePoint, derivable
from aimud.contracts.effects import (
    AdvanceAct,
    EndScenario,
    EnterInterrupt,
    ExitInterrupt,
    GrantKnowledge,
    MoveTo,
)
from aimud.contracts.enums import EndingType, SceneKind, is_safe_outcome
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
    cur_act,
    get_flag,
    has_knowledge,
    knowledge_set,
    logical_key,
)


def derive_seed(sim_seed: int, policy_name: str, i: int, stream: str) -> int:
    """第 i 局的随机流种子 ``H(sim_seed, policy_name, i, stream)``。

    stream 取 "p"（策略流）或 "o"（oracle 流）。
    """
    domain = "informed" if policy_name == "greedy" else policy_name
    return stable_hash(sim_seed, domain, i, stream)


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
    leaves: frozenset[ActionId]  # 任一结果含空间转移或终止效果，不可用于就地等待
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
    leaves: set[ActionId] = set()
    for scene in sc.scenes:
        for a in scene.actions:
            actions[a.id] = a
            gs: list[KnowledgeId] = []
            ms: set[SceneId] = set()
            for _, block in a.outcomes:
                for e in block.effects:
                    if isinstance(e, GrantKnowledge):
                        gs.append(e.k)
                    elif isinstance(e, MoveTo):
                        ms.add(e.scene)
                    if isinstance(
                        e, MoveTo | EnterInterrupt | ExitInterrupt | AdvanceAct | EndScenario
                    ):
                        leaves.add(a.id)
            grants[a.id] = tuple(gs)
            move_targets[a.id] = frozenset(ms)

    order = {s.id: i for i, s in enumerate(sc.scenes)}
    kind = {s.id: s.kind for s in sc.scenes}
    graph: dict[SceneId, tuple[SceneId, ...]] = {}
    normal_acts = {s.id: s.act for s in sc.scenes if s.kind == SceneKind.normal}
    for scene in sc.scenes:
        if scene.id not in normal_acts:
            continue
        nbrs = {
            y for a in scene.actions for y in move_targets[a.id] if normal_acts.get(y) == scene.act
        }
        graph[scene.id] = tuple(sorted(nbrs, key=order.__getitem__))

    reverse: dict[SceneId, list[SceneId]] = {x: [] for x in normal_acts}
    for x, ys in graph.items():
        for y in ys:
            reverse[y].append(x)
    dist_to: dict[SceneId, dict[SceneId, int]] = {}
    for t in normal_acts:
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
        leaves=frozenset(leaves),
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
        self._st(sc)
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

        本幕距离无值（或没有 Analysis）时回退到 ``completed_ticks ≥ ticks − 1``。
        """
        time = idx.act_time[cur_act(idx, s)]
        dist = self._analysis.dist_act_true(logical_key(s)) if self._analysis else None
        if dist is None:
            return completed_ticks(idx, s) >= time.ticks - 1
        return time.ticks * time.steps_per_tick - s.step <= dist + time.steps_per_tick

    def due(self, sc: Scenario, idx: ScenarioIndex, s: State, st: SimStatic) -> int | None:
        """声明顺序最前的 due 抉择点下标；没有则 None。"""
        data = sc.structure.archetype_data
        derived = derivable(data, knowledge_set(idx, s))
        late = self._time_pressed(idx, s)
        act = cur_act(idx, s)
        for i, cp in enumerate(st.choice_points):
            if idx.scene_act[cp.scene] != act or get_flag(idx, s, cp.consume_flag):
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
        pool = [a for a in a_list if a not in st.cp_actions and a not in st.leaves]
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
        blind = super().pick_candidate(sc, idx, s, cands, rng)
        if self._plugin is not None:
            choice = self._plugin.informed_choice(sc, idx, s, cands)
            if choice is not None:
                return choice
        return blind


class SpeedrunnerPolicy(_Base):
    """速通型：按 ``Analysis.edges`` 选使 ``time_cost + dist`` 最小的行为。

    先看 dist_true（到真结局），全不可达再看 dist_safe（到安全结局）。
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
        groups: dict[ActionId, list[LogicalKey]] = {}
        for e in an.edges(logical_key(s)):
            if e.fault is None and e.target is not None:
                groups.setdefault(e.action, []).append(e.target)
        for dist in (an.dist_true, an.dist_safe):
            best: ActionId | None = None
            best_score = 0
            for a in a_list:
                for target in groups.get(a, ()):
                    d = dist(target)
                    if d is None:
                        continue
                    score = st.actions[a].time_cost + d
                    if best is None or score < best_score:
                        best, best_score = a, score
            if best is not None:
                return best
        return a_list[0]


def _worst_times(edges: Iterable[Edge], w: dict[LogicalKey, int]) -> dict[ActionId, int | None]:
    """每个行为的最坏后续耗时。遇到故障或无保证分支时，该行为永久记为无穷。"""
    worst: dict[ActionId, int | None] = {}
    for edge in edges:
        value = w.get(edge.target) if edge.target is not None and edge.fault is None else None
        current = worst.get(edge.action, 0)
        worst[edge.action] = None if value is None or current is None else max(current, value)
    return worst


def evacuation(sc: Scenario, analysis: Analysis) -> dict[LogicalKey, int]:
    """逆拓扑计算保证到达安全 survive 结局的最小最坏耗时，仅保留有限项。"""
    exits = {
        e.id for e in sc.endings if e.type == EndingType.survive and is_safe_outcome(e.meta.outcome)
    }
    costs = {a.id: a.time_cost for scene in sc.scenes for a in scene.actions if not is_display(a)}
    w: dict[LogicalKey, int] = {}
    for k in reversed(list(analysis.keys())):
        ending = analysis.state(k).ended
        if ending is not None:
            if ending in exits:
                w[k] = 0
            continue
        worst = _worst_times(analysis.edges(k), w)
        best = min(
            (
                costs[m.action] + d
                for m in analysis.menu(k)
                if m.enabled and m.action in costs and (d := worst.get(m.action)) is not None
            ),
            default=None,
        )
        if best is not None:
            w[k] = best
    return w


class EvacuatePolicy(SpeedrunnerPolicy):
    """在有保证的状态选最小最坏耗时的行为，其余状态逐次回退速通策略。"""

    name = "evacuate"

    def __init__(self) -> None:
        super().__init__()
        self.w: dict[LogicalKey, int] = {}
        self.fallback_count = 0

    def bind(
        self,
        sc: Scenario,
        idx: ScenarioIndex,
        analysis: Analysis | None,
        plugin: ArchetypePlugin | None,
    ) -> None:
        if analysis is None:
            raise RuntimeError("撤离型需要 Analysis")
        # 各角色共用一张并集图；只在更换剧本或 Analysis 时重算。
        reuse = self._sc_id == id(sc) and self._analysis is analysis
        super().bind(sc, idx, analysis, plugin)
        if not reuse:
            self.w = evacuation(sc, analysis)
        self.fallback_count = 0

    def choose(
        self,
        sc: Scenario,
        idx: ScenarioIndex,
        s: State,
        menu: list[MenuItem],
        rng: Random,
        ctx: RunContext,
    ) -> ActionId:
        if self._analysis is None:
            raise RuntimeError("撤离型需要 Analysis：请先调用 bind")
        k = logical_key(s)
        if k not in self.w:
            self.fallback_count += 1
            return super().choose(sc, idx, s, menu, rng, ctx)
        st = self._st(sc)
        worst = _worst_times(self._analysis.edges(k), self.w)
        for a in available_actions(st, menu):
            d = worst.get(a)
            if d is not None and st.actions[a].time_cost + d == self.w[k]:
                return a
        raise _no_options()
