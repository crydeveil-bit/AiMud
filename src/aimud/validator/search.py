"""多源 FIFO 建图。逻辑状态用整数寻址，菜单与叶属性驻留，按需展开只读视图。"""

from __future__ import annotations

from array import array
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from time import perf_counter
from types import MappingProxyType

from aimud.contracts import issues as codes
from aimud.contracts.analysis import Edge, PathUsage, TextUsage
from aimud.contracts.config import ScaleConfig
from aimud.contracts.effects import EndScenario, GrantKnowledge
from aimud.contracts.entry import EntryContext, entry_contexts
from aimud.contracts.enums import EndingType, Outcome, Severity, is_safe_outcome
from aimud.contracts.ids import ActionId, EndingId, EventId, KnowledgeId, SceneId
from aimud.contracts.interpreter_api import Branch, BranchLimitExceeded, MenuItem, StepLog
from aimud.contracts.issues import Issue, TraceStep
from aimud.contracts.meta import Catalog
from aimud.contracts.oracle import ChoiceTrace
from aimud.contracts.scenario import Scenario, is_display
from aimud.contracts.state import (
    LogicalKey,
    ScenarioIndex,
    State,
    knowledge_mask,
    logical_key,
)
from aimud.contracts.text import TextVariant, text_slot_id
from aimud.interpreter import (
    active_overlays,
    eval_condition,
    initial_state,
    menu,
    select_variant,
    successors,
)

# ---------------------------------------------------------------- 静态查表


@dataclass(frozen=True, slots=True)
class BlockInfo:
    """行为某个结果块的静态摘要。"""

    omen: bool
    has_end: bool  # effects 含 end_scenario（结局在第 4 步产生）
    grants: tuple[tuple[KnowledgeId, int], ...]  # (知识, 该知识的位掩码)


@dataclass(frozen=True, slots=True)
class ActionInfo:
    id: ActionId
    scene: SceneId
    display: bool
    time_cost: int
    label_variants: tuple[TextVariant, ...]
    label_slot: str
    blocks: Mapping[Outcome, BlockInfo]
    # 纯展示行为 success 结果文本的变体与文本位（非展示行为为空 / 空串）
    display_text: tuple[TextVariant, ...] = ()
    display_slot: str = ""


@dataclass(frozen=True, slots=True)
class EventInfo:
    id: EventId
    omen: bool
    grants: tuple[tuple[KnowledgeId, int], ...]


@dataclass(frozen=True, slots=True)
class Tables:
    """剧本的静态查表（搜索与性质共用）。"""

    actions: Mapping[ActionId, ActionInfo]
    events: Mapping[EventId, EventInfo]
    ending_type: Mapping[EndingId, EndingType]


def _grants(effects: list[object], idx: ScenarioIndex) -> tuple[tuple[KnowledgeId, int], ...]:
    out: list[tuple[KnowledgeId, int]] = []
    seen: set[KnowledgeId] = set()
    for e in effects:
        if isinstance(e, GrantKnowledge) and e.k not in seen:
            seen.add(e.k)
            out.append((e.k, knowledge_mask(idx, (e.k,))))
    return tuple(out)


def build_tables(sc: Scenario, idx: ScenarioIndex) -> Tables:
    actions: dict[ActionId, ActionInfo] = {}
    for scene in sc.scenes:
        for a in scene.actions:
            blocks: dict[Outcome, BlockInfo] = {}
            for o, b in a.outcomes:
                blocks[o] = BlockInfo(
                    omen=b.is_doom_omen,
                    has_end=any(isinstance(e, EndScenario) for e in b.effects),
                    grants=_grants(list(b.effects), idx),
                )
            actions[a.id] = ActionInfo(
                id=a.id,
                scene=scene.id,
                display=is_display(a),
                time_cost=a.time_cost,
                label_variants=tuple(a.label),
                label_slot=text_slot_id("label", a.id),
                blocks=blocks,
                display_text=tuple(a.outcomes[0][1].text) if is_display(a) else (),
                display_slot=(
                    text_slot_id("outcome", a.id, Outcome.success) if is_display(a) else ""
                ),
            )
    events = {
        e.id: EventInfo(id=e.id, omen=e.is_doom_omen, grants=_grants(list(e.effects), idx))
        for e in sc.events
    }
    return Tables(actions, events, {ed.id: ed.type for ed in sc.endings})


def enumerate_paths(sc: Scenario, idx: ScenarioIndex) -> list[tuple[str, KnowledgeId]]:
    """全部途径 (src, K)：先按场景→行为声明顺序，再按事件声明顺序；src 内按 K 首次出现顺序。"""
    out: list[tuple[str, KnowledgeId]] = []
    for scene in sc.scenes:
        for a in scene.actions:
            seen: list[KnowledgeId] = []
            for _, b in a.outcomes:
                for e in b.effects:
                    if isinstance(e, GrantKnowledge) and e.k not in seen:
                        seen.append(e.k)
            out.extend((a.id, k) for k in seen)
    for ev in sc.events:
        seen2: list[KnowledgeId] = []
        for e in ev.effects:
            if isinstance(e, GrantKnowledge) and e.k not in seen2:
                seen2.append(e.k)
        out.extend((ev.id, k) for k in seen2)
    return out


# ---------------------------------------------------------------- 图


class _Acc:
    """文本使用累计：(slot, variant_index) → [状态数, 知识掩码交集, 过近似]。"""

    __slots__ = ("d",)

    def __init__(self) -> None:
        self.d: dict[tuple[str, int], list[int]] = {}

    def hit(self, slot: str, vi: int, kn: int, over: int = 0) -> None:
        k = (slot, vi)
        u = self.d.get(k)
        if u is None:
            self.d[k] = [1, kn, over]
        else:
            u[0] += 1
            u[1] &= kn
            u[2] |= over

    def finish(self, idx: ScenarioIndex) -> list[TextUsage]:
        bits = [(k, knowledge_mask(idx, (k,))) for k in idx.knowledge_ids]
        out: list[TextUsage] = []
        for (slot, vi), (cnt, m, over) in sorted(self.d.items()):
            out.append(
                TextUsage(
                    slot=slot,
                    variant_index=vi,
                    state_count=cnt,
                    min_knowledge=frozenset(k for k, b in bits if m & b),
                    first_visit_overapprox=bool(over),
                )
            )
        return out


NO_TARGET = 0xFFFFFFFF


@dataclass(frozen=True, slots=True)
class Leaf:
    action: str
    trace: ChoiceTrace
    outcome: Outcome | None = None
    fired: tuple[str, ...] = ()
    advanced: bool = False
    by: str | None = None
    fault: str | None = None
    omen: bool = False
    changed: bool = False
    paths: tuple[tuple[str, str], ...] = ()
    event_bits: int = 0


class BudgetExceeded(Exception):
    def __init__(self, issue: Issue) -> None:
        super().__init__(issue.message)
        self.issue = issue


@dataclass(slots=True)
class Counts:
    states: int = 0
    edges: int = 0
    faults: int = 0
    synthetic: int = 0
    synthetic_edges: int = 0
    synthetic_faults: int = 0
    forward: float = 0
    reverse: float = 0
    synth_time: float = 0


@dataclass(frozen=True, slots=True)
class View:
    _g: Graph = field(repr=False, compare=False)

    @property
    def projection(self) -> bool:
        return self._g.projection

    @property
    def state_count(self) -> int:
        return len(self._g.nodes)

    @property
    def act_state_counts(self) -> tuple[int, ...]:
        return tuple(c.states for c in self._g.counts)

    @property
    def act_synthetic_counts(self) -> tuple[int, ...]:
        return tuple(c.synthetic for c in self._g.counts)

    @property
    def entry_keys(self) -> tuple[tuple[EntryContext, LogicalKey], ...]:
        return self._g.entries

    @property
    def text_usage(self) -> tuple[TextUsage, ...]:
        return self._g.text_usage

    @property
    def path_usage(self) -> tuple[PathUsage, ...]:
        return self._g.path_usage

    @property
    def exact_metrics(self) -> Mapping[str, Fraction | None]:
        return MappingProxyType(self._g.metrics)

    def keys(self) -> Iterator[LogicalKey]:
        return (self._g.nodes[i] for i in self._g.topo)

    def in_baseline(self, k: LogicalKey) -> bool:
        return bool(self._g.sources[self._g.ids[k]] & 1)

    def sources(self, k: LogicalKey) -> frozenset[EntryContext]:
        mask = self._g.sources[self._g.ids[k]]
        return frozenset(c for i, (c, _) in enumerate(self.entry_keys) if mask & (1 << i))

    def state(self, k: LogicalKey) -> State:
        return self._g.state(self._g.nodes[self._g.ids[k]])

    def menu(self, k: LogicalKey) -> tuple[MenuItem, ...]:
        return self._g.menus[self._g.ids[k]]

    def edges(self, k: LogicalKey) -> tuple[Edge, ...]:
        g = self._g
        return tuple(g.edge(j) for j in g.span(g.ids[k]))

    def dist_true(self, k: LogicalKey) -> int | None:
        return self._g.true[self._g.ids[k]]

    def dist_safe(self, k: LogicalKey) -> int | None:
        return self._g.safe[self._g.ids[k]]

    def dist_act_true(self, k: LogicalKey) -> int | None:
        return self._g.local[self._g.ids[k]]

    def safe_turns(self, k: LogicalKey) -> int | None:
        return self._g.turns[self._g.ids[k]]

    def reach_scenes(self, k: LogicalKey) -> frozenset[str]:
        g = self._g
        bits = g.scenes[g.ids[k]]
        if bits not in g.scene_cache:
            g.scene_cache[bits] = frozenset(s for s, m in g.scene_bit.items() if m & bits)
        return g.scene_cache[bits]

    def reach_events(self, k: LogicalKey) -> frozenset[str]:
        g = self._g
        bits = g.events[g.ids[k]]
        if bits not in g.event_cache:
            g.event_cache[bits] = frozenset(e for e, m in g.event_bit.items() if m & bits)
        return g.event_cache[bits]


class Graph:
    def __init__(
        self, sc: Scenario, idx: ScenarioIndex, scale: ScaleConfig, projection: bool = True
    ) -> None:
        self.sc, self.idx, self.scale, self.projection = sc, idx, scale, projection
        self.tables = build_tables(sc, idx)
        self.acts = sorted(sc.structure.acts, key=lambda a: a.order)
        self.act = {sid: idx.act_order[act] for sid, act in idx.scene_act.items()}
        self.counts = [Counts() for _ in self.acts]
        self.last = [
            next(t.events[-1] for t in a.clock.ticks if t.tick == a.time.ticks) for a in self.acts
        ]
        self.good = {e.id for e in sc.endings if is_safe_outcome(e.meta.outcome)}
        self.entries: tuple[tuple[EntryContext, LogicalKey], ...] = ()
        self.ids: dict[LogicalKey, int] = {}
        self.nodes: list[LogicalKey] = []
        self.topo = array("I")
        self.sources = bytearray()
        self.parent = array("I")
        self.via = array("I")
        self.offset = array("I", [0])
        self.targets = array("I")
        self.leaves: list[Leaf] = []
        self.menus: list[tuple[MenuItem, ...]] = []
        self.menu_seen: set[str] = set()
        self.enabled_seen: set[str] = set()
        self.executed: set[str] = set()
        self.events_seen: set[str] = set()
        self.scenes_seen: set[str] = set()
        self.endings_seen: set[str] = set()
        self.meaningful: set[str] = set()
        self.issues: list[Issue] = []
        self.reported: set[tuple[str, str]] = set()
        self.scene_bit = {sid: 1 << i for i, sid in enumerate(idx.scene_ids)}
        self.event_bit = {e.id: 1 << i for i, e in enumerate(sc.events)}
        self.scene_cache: dict[int, frozenset[str]] = {}
        self.event_cache: dict[int, frozenset[str]] = {}
        self.text_usage: tuple[TextUsage, ...] = ()
        self.path_usage: tuple[PathUsage, ...] = ()
        self.metrics: dict[str, Fraction | None] = {}
        self.true: list[int | None] = []
        self.safe: list[int | None] = []
        self.local: list[int | None] = []
        self.turns: list[int | None] = []
        self.luck: list[int | None] = []
        self.maximum = array("I")
        self.silent = array("I")
        self.scenes: list[int] = []
        self.events: list[int] = []
        self.timeout_silent = 0
        self.pressure: Fraction | None = None
        # 两列整数标记注定转移与各开局超时位，避免保留逐边证明对象。
        self.doom = array("I")
        self.timeout_mask = bytearray()
        self.blank_bank = (0,) * len(idx.exportable_item_ids)
        self.visible = [
            knowledge_mask(
                idx,
                (
                    k
                    for k in idx.knowledge_ids
                    if idx.owner_act[k] == a.id or (i > 0 and k in self.acts[i - 1].interface_vars)
                ),
            )
            for i, a in enumerate(self.acts)
        ]

    @property
    def view(self) -> View:
        return View(self)

    @property
    def s0(self) -> LogicalKey:
        return self.entries[0][1]

    def state(self, k: LogicalKey) -> State:
        # 显示状态不属于逻辑键。实际显示历史只由沿路径重放取得。
        return State(*(*k, 0, k[3], self.blank_bank, 0))

    def span(self, i: int) -> range:
        return range(self.offset[i], self.offset[i + 1])

    def edge(self, j: int) -> Edge:
        leaf = self.leaves[j]
        target = None if self.targets[j] == NO_TARGET else self.nodes[self.targets[j]]
        return Edge(
            leaf.action,
            leaf.outcome,
            leaf.trace,
            target,
            leaf.fired,
            target[11] if target else None,
            leaf.advanced,
            leaf.by,
            leaf.fault,
        )

    def trace(
        self, i: int, action: str, tr: ChoiceTrace, ctx: int | None = None
    ) -> list[TraceStep]:
        # 首达父链足以解释普通故障。指定来源的反例可能必须经另一条路径到达。
        path = [(action, tr)]
        cur = i
        while self.parent[cur] != NO_TARGET:
            via = self.leaves[self.via[cur]]
            path.append((via.action, via.trace))
            cur = self.parent[cur]
        if ctx is not None and self.nodes[cur] != self.entries[ctx][1]:
            cur = self.ids[self.entries[ctx][1]]
            path = [(action, tr)]
            pred = {cur: (-1, -1)}
            queue = [cur]
            for u in queue:
                if i in pred:
                    break
                for j in self.span(u):
                    v = self.targets[j]
                    if v != NO_TARGET and v not in pred:
                        pred[v] = (u, j)
                        queue.append(v)
            while i != cur:
                i, j = pred[i]
                path.append((self.leaves[j].action, self.leaves[j].trace))
        origin = (
            self.entries[ctx][0]
            if ctx is not None
            else next(c for c, k in self.entries if self.ids[k] == cur)
        )
        return [
            TraceStep(action=a, answers=t, entry_context=origin if n == 0 else None)
            for n, (a, t) in enumerate(reversed(path))
        ]

    def report(
        self,
        code: str,
        message: str,
        refs: list[str],
        i: int,
        a: str,
        tr: ChoiceTrace,
        ctx: int | None = None,
    ) -> None:
        tag = (code, refs[0])
        if tag not in self.reported:
            self.reported.add(tag)
            self.issues.append(
                Issue(
                    code=code,
                    severity=Severity.error,
                    message=message,
                    refs=refs,
                    trace=self.trace(i, a, tr, ctx),
                    layer="V4",
                )
            )

    def charge(
        self,
        act: int,
        code: str,
        i: int,
        k: LogicalKey,
        a: str,
        tr: ChoiceTrace,
        synthetic: list[tuple[str, ChoiceTrace]] | None = None,
    ) -> None:
        c = self.counts[act]
        if code == codes.E_STATE_BUDGET:
            if synthetic is None:
                c.states += 1
            else:
                c.synthetic += 1
            if c.states + c.synthetic <= self.scale.state_budget_per_act:
                return
        elif code == codes.E_EDGE_BUDGET:
            if synthetic is None:
                c.edges += 1
            else:
                c.synthetic_edges += 1
            if c.edges + c.synthetic_edges <= self.scale.edge_budget_per_act:
                return
        refs = [self.acts[act].id, f"source={k!r}", a, f"leaf={tr!r}"]
        trace = None
        if synthetic is not None:
            first, *tail = synthetic
            trace = self.trace(i, *first)
            refs.extend([f"restore_step={self.nodes[i][2]}", f"synthetic={tail!r}"])
        elif a:
            trace = self.trace(i, a, tr)
        else:
            refs.append(f"entry={self.entries[i][0].model_dump_json()}")
        raise BudgetExceeded(
            Issue(
                code=code,
                severity=Severity.error,
                message="搜索预算超限",
                refs=refs,
                trace=trace,
                layer="V4",
            )
        )

    def expand(
        self,
        i: int,
        k: LogicalKey,
        s: State,
        a: str,
        synthetic: list[tuple[str, ChoiceTrace]] | None = None,
    ) -> list[Branch]:
        try:
            return successors(
                self.sc,
                self.idx,
                s,
                a,
                branch_limit=self.scale.max_step_branches,
                _projection=self.projection,
            )
        except BranchLimitExceeded as exc:
            self.charge(self.act[s.scene], codes.E_BRANCH_BUDGET, i, k, a, exc.args[0], synthetic)
            raise AssertionError("unreachable") from exc


def _sample(g: Graph, acc: _Acc, act: int, log: StepLog) -> Leaf:
    """变体由 M1 在效果前选好。每个真实叶在各自效果后、投影前取样一次。"""
    block = g.tables.actions[log.action].blocks[log.outcome]
    paths = [(log.action, k) for k, b in block.grants if not log.knowledge_before_action & b]
    mask = g.visible[act]
    r = log.rendered[0]
    acc.hit(r.slot, r.variant_index, log.knowledge_after_action & mask)
    omen = block.omen
    bits = 0
    for j, e in enumerate(log.events_fired):
        ev = g.tables.events[e]
        bits |= g.event_bit[e]
        omen |= ev.omen
        r = log.rendered[j + 1]
        acc.hit(r.slot, r.variant_index, log.event_knowledge_after[j] & mask)
        paths.extend((e, k) for k, b in ev.grants if not log.event_knowledge_before[j] & b)
    return Leaf(
        log.action,
        log.trace,
        log.outcome,
        tuple(log.events_fired),
        log.act_advanced is not None,
        log.terminated_by,
        None,
        omen,
        log.action_changed,
        tuple(paths),
        bits,
    )


def search(g: Graph, catalog: Catalog | None = None) -> None:
    sc, idx = g.sc, g.idx
    scenes = {s.id: s for s in sc.scenes}
    endings = {e.id: e for e in sc.endings}
    summaries = [
        [
            (x.id, knowledge_mask(idx, x.summary_of), knowledge_mask(idx, [x.id]))
            for x in sc.qualities.knowledge
            if x.summary_of and idx.owner_act[x.id] == act.id
        ]
        for act in g.acts
    ]
    conditions = [
        [ev for ev in sc.events if ev.when and idx.owner_act[ev.id] == act.id] for act in g.acts
    ]
    levels: dict[tuple[int, int], array[int]] = {}
    arrived = bytearray()
    menu_pool: dict[tuple[MenuItem, ...], tuple[MenuItem, ...]] = {}
    pool: dict[Leaf, Leaf] = {}
    values: dict[tuple[int, ...], tuple[int, ...]] = {}
    flags: dict[tuple[bool, ...], tuple[bool, ...]] = {}
    acc = _Acc()

    def discover(k: LogicalKey, i: int, a: str, tr: ChoiceTrace) -> int:
        known = g.ids.get(k)
        if known is not None:
            return known
        n = len(g.nodes)
        act = g.act[k[0]]
        g.charge(act, codes.E_STATE_BUDGET, i, g.nodes[i] if a else k, a, tr)
        # 独立驻留变量向量，避免每个节点复制 items/flags 等整列。
        k = (
            *k[:4],
            values.setdefault(k[4], k[4]),
            values.setdefault(k[5], k[5]),
            flags.setdefault(k[6], k[6]),
            values.setdefault(k[7], k[7]),
            k[8],
            k[9],
            flags.setdefault(k[10], k[10]),
            k[11],
        )
        g.ids[k] = n
        g.nodes.append(k)
        g.parent.append(i if a else NO_TARGET)
        g.via.append(len(g.targets))
        g.sources.append(0)
        arrived.append(0)
        levels.setdefault((act, k[2]), array("I")).append(n)
        return n

    g.entries = tuple(
        (c, logical_key(initial_state(sc, idx, c))) for c in entry_contexts(sc, catalog)
    )
    for pos, (_, key) in enumerate(g.entries):
        start = discover(key, pos, "", ())
        g.sources[start] |= 1 << pos
        arrived[start] = 1
    for i, k in enumerate(g.nodes):  # 迭代中追加即多源 FIFO
        start_time = perf_counter()
        s = g.state(k)
        act = g.act[s.scene]
        kn = s.knowledge & g.visible[act]
        g.scenes_seen.add(s.scene)
        if s.ended is not None:
            g.endings_seen.add(s.ended)
            ed = endings[s.ended]
            vi = 0 if len(ed.text) == 1 else select_variant(sc, idx, s, ed.text)
            acc.hit(text_slot_id("ending", ed.id), vi, kn)
            items: tuple[MenuItem, ...] = ()
        else:
            if sc.overlays:
                for oid in active_overlays(sc, idx, s):
                    acc.hit(text_slot_id("overlay", oid), 0, kn)
            items = tuple(menu(sc, idx, s))
        g.menus.append(menu_pool.setdefault(items, items))
        for item in items:
            a = item.action
            ai = g.tables.actions[a]
            lv = ai.label_variants
            acc.hit(ai.label_slot, 0 if len(lv) == 1 else select_variant(sc, idx, s, lv), kn)
            if not item.enabled:
                continue
            if ai.display:
                dt = ai.display_text
                acc.hit(ai.display_slot, 0 if len(dt) == 1 else select_variant(sc, idx, s, dt), kn)
                continue
            for br in g.expand(i, k, s, a):
                g.charge(act, codes.E_EDGE_BUDGET, i, k, a, br.trace)
                if (fault := br.fault) is not None:
                    g.counts[act].faults += 1
                    g.report(
                        codes.E_FAULT_REACHABLE,
                        f"{fault.code} {fault.message}",
                        [a, *[r for r in fault.refs if r != a]],
                        i,
                        a,
                        br.trace,
                    )
                    leaf = Leaf(a, br.trace, fault=fault.code)
                    target = NO_TARGET
                else:
                    assert br.result is not None
                    t, log = br.result.state, br.result.log
                    target = discover(logical_key(t), i, a, br.trace)
                    if log.entered_new_scene and t.ended is None:
                        arrived[target] = 2
                    leaf = _sample(g, acc, act, log)
                    for sid, materials, bit in summaries[act]:
                        after = (
                            log.event_knowledge_after[-1]
                            if log.events_fired
                            else log.knowledge_after_action
                        )
                        if after & materials == materials and not after & bit:
                            g.report(
                                codes.E_SUMMARY_UNDELIVERED,
                                "材料集齐但未交付摘要",
                                [sid, a],
                                i,
                                a,
                                br.trace,
                            )
                    if leaf.advanced:
                        for ev in conditions[g.act[t.scene]]:
                            if ev.when and eval_condition(sc, idx, t, ev.when):
                                g.report(
                                    codes.E_EVENT_AT_ENTRY,
                                    "新幕入口条件事件已成立",
                                    [ev.id, a],
                                    i,
                                    a,
                                    br.trace,
                                )
                g.targets.append(target)
                g.leaves.append(pool.setdefault(leaf, leaf))
        g.offset.append(len(g.targets))
        g.counts[act].forward += perf_counter() - start_time
    for level in sorted(levels):
        g.topo.extend(levels[level])
    # 先建完整图，可能有较长路径在该键已出队后才首次重入。
    # visited 不入键，非开场到达同时取首访与重访，保守拒绝潜在剧透。
    for i, arrival in enumerate(arrived):
        if not arrival:
            continue
        start_time = perf_counter()
        s = g.state(g.nodes[i])
        txt = scenes[s.scene].text
        kn = s.knowledge & g.visible[g.act[s.scene]]
        fv = txt.first_visit
        acc.hit(
            text_slot_id("first_visit", s.scene),
            0 if len(fv) == 1 else select_variant(sc, idx, s, fv),
            kn,
            int(arrival == 2),
        )
        if arrival == 2:
            rv = txt.revisit
            acc.hit(
                text_slot_id("revisit", s.scene),
                0 if len(rv) == 1 else select_variant(sc, idx, s, rv),
                kn,
                1,
            )
        g.counts[g.act[s.scene]].forward += perf_counter() - start_time
    g.text_usage = tuple(acc.finish(idx))
    _propagate(g)


def _propagate(g: Graph) -> None:
    baseline: tuple[set[str], ...] = (set(), set(), set(), set())
    union = (g.menu_seen, g.enabled_seen, g.executed, g.events_seen)
    effective: set[tuple[str, str]] = set()
    for i in g.topo:
        t0 = perf_counter()
        mask = g.sources[i]
        for item in g.menus[i]:
            g.menu_seen.add(item.action)
            if mask & 1:
                baseline[0].add(item.action)
            if item.enabled:
                g.enabled_seen.add(item.action)
                if mask & 1:
                    baseline[1].add(item.action)
        for j in g.span(i):
            target = g.targets[j]
            if target == NO_TARGET:
                continue
            g.sources[target] |= mask
            leaf = g.leaves[j]
            g.executed.add(leaf.action)
            g.events_seen.update(leaf.fired)
            if mask & 1:
                baseline[2].add(leaf.action)
                baseline[3].update(leaf.fired)
                if leaf.changed:
                    g.meaningful.add(leaf.action)
                effective.update(leaf.paths)
        g.counts[g.act[g.nodes[i][0]]].forward += perf_counter() - t0
    g.path_usage = tuple(
        PathUsage(k, a, (a, k) in effective) for a, k in enumerate_paths(g.sc, g.idx)
    )
    for name, all_ids, base in zip(
        ("菜单可见", "可选", "实际执行", "事件"), union, baseline, strict=True
    ):
        if diff := sorted(all_ids - base):
            g.issues.append(
                Issue(
                    code=codes.W_HOOK_EXCLUSIVE,
                    severity=Severity.warning,
                    refs=diff,
                    message=f"仅非基线开局出现（{name}）",
                    layer="V4",
                )
            )
