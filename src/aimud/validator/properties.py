"""V4 性质判定（C0 第 12.2 节；T-M2 内部设计第 4 节）。

全部是对 ``search.Graph`` 的纯函数。图是 DAG，倒序 DP 一律按 ``step`` 从大到小处理。
合成状态（注定转移分类的"还原状态"）只通过 ``successors`` 前推，独立记忆表，不进入任何其他统计。
"""

from __future__ import annotations

import dataclasses
import time
from dataclasses import dataclass
from itertools import groupby
from operator import itemgetter
from typing import Literal

from aimud.contracts.analysis import Edge
from aimud.contracts.constants import DOOM_TURN_LIMIT
from aimud.contracts.enums import NON_FAILURE_ENDING_TYPES, EndingType
from aimud.contracts.ids import ActionId, EventId, SceneId
from aimud.contracts.oracle import ChoiceTrace
from aimud.contracts.state import LogicalKey, State, logical_key
from aimud.interpreter import menu, successors
from aimud.validator.search import (
    BudgetExceeded,
    Graph,
    info_omen,
    info_timeout,
)


def order_desc(g: Graph) -> list[LogicalKey]:
    """全部状态按 step 从大到小（同 step 保持 BFS 序）。"""
    return sorted(g.states, key=itemgetter(2), reverse=True)


def is_fail_terminal(g: Graph, s: State) -> bool:
    return s.ended is not None and g.tables.ending_type[s.ended] == EndingType.fail


def _nonfail(g: Graph, s: State) -> bool:
    return s.ended is not None and g.tables.ending_type[s.ended] in NON_FAILURE_ENDING_TYPES


# ---------------------------------------------------------------- 距离


def compute_dists(
    g: Graph, order: list[LogicalKey] | None = None
) -> tuple[dict[LogicalKey, int], dict[LogicalKey, int]]:
    """``(dist_true, dist_safe)``：合作 oracle 下到 true_end / 任一非失败终止的最少耗时步数。"""
    order = order if order is not None else order_desc(g)
    types = g.tables.ending_type
    dt: dict[LogicalKey, int] = {}
    ds: dict[LogicalKey, int] = {}
    for k in order:
        s = g.states[k]
        if s.ended is not None:
            ty = types[s.ended]
            if ty == EndingType.true_end:
                dt[k] = 0
            if ty in NON_FAILURE_ENDING_TYPES:
                ds[k] = 0
            continue
        bt: int | None = None
        bs: int | None = None
        for e, info in zip(g.edges[k], g.edge_info[k], strict=True):
            c = info >> 2
            d = dt.get(e.target)
            if d is not None and (bt is None or c + d < bt):
                bt = c + d
            d = ds.get(e.target)
            if d is not None and (bs is None or c + d < bs):
                bs = c + d
        if bt is not None:
            dt[k] = bt
        if bs is not None:
            ds[k] = bs
    return dt, ds


# ---------------------------------------------------------------- 可达场景 / 事件


def compute_reach(
    g: Graph, order: list[LogicalKey] | None = None
) -> tuple[dict[LogicalKey, frozenset[SceneId]], dict[LogicalKey, frozenset[EventId]]]:
    """``reach_scenes`` / ``reach_events``：内部用本模块自有的场景 / 事件位集，最后解码并驻留。"""
    order = order if order is not None else order_desc(g)
    scene_ids = g.idx.scene_ids
    scene_bit = {sid: 1 << i for i, sid in enumerate(scene_ids)}
    ev_ids = [e.id for e in g.sc.events]
    ev_bit = {eid: 1 << i for i, eid in enumerate(ev_ids)}
    ev_mask_cache: dict[tuple[EventId, ...], int] = {(): 0}
    rs: dict[LogicalKey, int] = {}
    re: dict[LogicalKey, int] = {}
    for k in order:
        s = g.states[k]
        sm = scene_bit[s.scene]
        em = 0
        if s.ended is None:
            for e in g.edges[k]:
                sm |= rs[e.target]
                fm = ev_mask_cache.get(e.events_fired)
                if fm is None:
                    fm = 0
                    for x in e.events_fired:
                        fm |= ev_bit[x]
                    ev_mask_cache[e.events_fired] = fm
                em |= fm | re[e.target]
        rs[k] = sm
        re[k] = em
    sc_cache: dict[int, frozenset[SceneId]] = {}
    ev_cache: dict[int, frozenset[EventId]] = {}
    out_s: dict[LogicalKey, frozenset[SceneId]] = {}
    out_e: dict[LogicalKey, frozenset[EventId]] = {}
    for k in g.states:
        m = rs[k]
        fs = sc_cache.get(m)
        if fs is None:
            fs = frozenset(sid for i, sid in enumerate(scene_ids) if (m >> i) & 1)
            sc_cache[m] = fs
        out_s[k] = fs
        m = re[k]
        fe = ev_cache.get(m)
        if fe is None:
            fe = frozenset(eid for i, eid in enumerate(ev_ids) if (m >> i) & 1)
            ev_cache[m] = fe
        out_e[k] = fe
    return out_s, out_e


# ---------------------------------------------------------------- safe_win / safe_min_turns


def _action_groups(g: Graph, k: LogicalKey) -> list[tuple[ActionId, list[Edge]]]:
    """某状态的边按行为分组（同一行为的边在边表中连续）。"""
    return [(a, list(es)) for a, es in groupby(g.edges[k], key=lambda e: e.action)]


def compute_safe_win(
    g: Graph, order: list[LogicalKey] | None = None
) -> tuple[set[LogicalKey], dict[LogicalKey, int]]:
    """``(safe_win, T)``：保底可达集合与 minimax 的最少耗时回合数。

    含故障分支的行为不满足"全部分支的后继都在集合中"（故障分支到不了任何状态）。
    """
    order = order if order is not None else order_desc(g)
    sw: set[LogicalKey] = set()
    tt: dict[LogicalKey, int] = {}
    for k in order:
        s = g.states[k]
        if s.ended is not None:
            if _nonfail(g, s):
                sw.add(k)
                tt[k] = 0
            continue
        faulty = g.faults_at.get(k)
        best: int | None = None
        for a, es in _action_groups(g, k):
            if faulty is not None and a in faulty:
                continue
            worst = 0
            for e in es:
                t = tt.get(e.target)
                if t is None:
                    break
                if t > worst:
                    worst = t
            else:
                if best is None or 1 + worst < best:
                    best = 1 + worst
        if best is not None:
            sw.add(k)
            tt[k] = best
    return sw, tt


# ---------------------------------------------------------------- maxturns / W


def compute_maxturns(g: Graph, order: list[LogicalKey] | None = None) -> dict[LogicalKey, int]:
    order = order if order is not None else order_desc(g)
    mt: dict[LogicalKey, int] = {}
    for k in order:
        if g.states[k].ended is not None:
            mt[k] = 0
            continue
        best = -1
        for e in g.edges[k]:
            v = mt[e.target]
            if v > best:
                best = v
        mt[k] = best + 1 if best >= 0 else 0
    return mt


def compute_silent(g: Graph, order: list[LogicalKey] | None = None) -> dict[LogicalKey, int]:
    """``W``：到"首个带征兆的转移或终止"为止的最长无征兆转移数。"""
    order = order if order is not None else order_desc(g)
    w: dict[LogicalKey, int] = {}
    for k in order:
        if g.states[k].ended is not None:
            w[k] = 0
            continue
        best = 0
        for e, info in zip(g.edges[k], g.edge_info[k], strict=True):
            v = 0 if info & 2 else 1 + w[e.target]
            if v > best:
                best = v
        w[k] = best
    return w


# ---------------------------------------------------------------- 运气依赖度


def _tree_value(leaves: list[tuple[ChoiceTrace, int | None]], depth: int) -> int | None:
    """询问树结点的值：单叶透传；多子结点 min(max, 1 + min)。"""
    if len(leaves) == 1:
        return leaves[0][1]
    groups: dict[object, list[tuple[ChoiceTrace, int | None]]] = {}
    for tr, v in leaves:
        groups.setdefault(tr[depth][1], []).append((tr, v))
    vals = [_tree_value(grp, depth + 1) for grp in groups.values()]
    if len(vals) == 1:
        return vals[0]
    finite = [v for v in vals if v is not None]
    if not finite:
        return None
    paid = 1 + min(finite)
    return paid if len(finite) < len(vals) else min(max(finite), paid)


def compute_luck(g: Graph, order: list[LogicalKey] | None = None) -> dict[LogicalKey, int | None]:
    """``L``：运气令牌博弈。故障分支叶子取 ∞；无行为取 ∞。"""
    order = order if order is not None else order_desc(g)
    types = g.tables.ending_type
    lv: dict[LogicalKey, int | None] = {}
    for k in order:
        s = g.states[k]
        if s.ended is not None:
            lv[k] = 0 if types[s.ended] == EndingType.true_end else None
            continue
        faulty = g.faults_at.get(k)
        best: int | None = None
        for a, es in _action_groups(g, k):
            if len(es) == 1 and (faulty is None or a not in faulty):
                v = lv[es[0].target]
            else:
                leaves = [(e.trace, lv[e.target]) for e in es]
                if faulty is not None and a in faulty:
                    leaves.extend((tr, None) for tr in faulty[a])
                v = _tree_value(leaves, 0)
            if v is not None and (best is None or v < best):
                best = v
        lv[k] = best
    return lv


# ---------------------------------------------------------------- 注定转移分类


@dataclass(frozen=True, slots=True)
class DoomEdge:
    state: LogicalKey
    index: int  # 在 g.edges[state] 中的下标
    kind: Literal["timeout", "structural"]


class _SynthBudget(Exception):
    pass


class _Synth:
    """合成状态的"是否非注定"判定：独立记忆表，只用 menu + successors 前推。"""

    def __init__(self, g: Graph, nondoomed: dict[LogicalKey, int], budget: int) -> None:
        self.g = g
        self.nd = nondoomed
        self.budget = budget
        self.seen: set[LogicalKey] = set()  # 所有出现过的合成状态（计入预算）
        self.memo: dict[LogicalKey, bool] = {}

    @property
    def count(self) -> int:
        return len(self.seen)

    def _note(self, k: LogicalKey) -> None:
        if k not in self.seen:
            self.seen.add(k)
            if len(self.g.states) + len(self.seen) > self.budget:
                raise _SynthBudget

    def nondoomed(self, r: State) -> bool:
        g = self.g
        rk = logical_key(r)
        if rk in g.states:
            return rk in self.nd
        if r.ended is not None:
            self._note(rk)
            return _nonfail(g, r)
        known = self.memo.get(rk)
        if known is not None:
            return known
        self._note(rk)
        visited: dict[LogicalKey, State] = {rk: r}
        stack: list[LogicalKey] = [rk]
        sc, idx = g.sc, g.idx
        while stack:
            k = stack.pop()
            s = visited[k]
            for it in menu(sc, idx, s):
                if not it.enabled or g.tables.actions[it.action].display:
                    continue
                for br in successors(sc, idx, s, it.action):
                    if br.result is None:
                        continue  # 合成状态上的故障视为到不了，不报告
                    ns = br.result.state
                    nk = logical_key(ns)
                    if nk in g.states:
                        if nk in self.nd:
                            self.memo[rk] = True
                            return True
                        continue
                    if ns.ended is not None:
                        self._note(nk)
                        if _nonfail(g, ns):
                            self.memo[rk] = True
                            return True
                        continue
                    m = self.memo.get(nk)
                    if m is not None:
                        if m:
                            self.memo[rk] = True
                            return True
                        continue
                    if nk not in visited:
                        self._note(nk)
                        visited[nk] = ns
                        stack.append(nk)
        for k in visited:
            self.memo[k] = False
        return False


@dataclass(slots=True)
class DoomResult:
    doom_edges: list[DoomEdge]
    synthetic_count: int


def classify_doomed(
    g: Graph, dist_safe: dict[LogicalKey, int], budget: int
) -> DoomResult | BudgetExceeded:
    """找出全部注定转移（s ∉ doomed，s′ ∈ doomed）并分成超时型 / 结构型。

    ``dist_safe`` 的键集即 NonDoomed。预算：主图状态数 + 合成状态数 > budget → BudgetExceeded。
    """
    synth = _Synth(g, dist_safe, budget)
    cache: dict[tuple[LogicalKey, int], bool] = {}
    out: list[DoomEdge] = []
    try:
        for k, es in g.edges.items():
            if k not in dist_safe:
                continue
            infos = g.edge_info[k]
            step = g.states[k].step
            for i, e in enumerate(es):
                t = e.target
                if t in dist_safe:
                    continue
                if info_timeout(infos[i]):
                    out.append(DoomEdge(k, i, "timeout"))
                    continue
                ts = g.states[t]
                if ts.ended is not None:
                    out.append(DoomEdge(k, i, "structural"))  # r 同为失败终止，仍注定
                    continue
                ck = (t, step)
                v = cache.get(ck)
                if v is None:
                    v = synth.nondoomed(dataclasses.replace(ts, step=step))
                    cache[ck] = v
                out.append(DoomEdge(k, i, "timeout" if v else "structural"))
    except _SynthBudget:
        return BudgetExceeded(len(g.states) + synth.count, budget)
    return DoomResult(out, synth.count)


@dataclass(frozen=True, slots=True)
class UncontrolledDoom:
    state: LogicalKey
    edge: Edge


def uncontrolled_dooms(
    g: Graph, doom_edges: list[DoomEdge], order: list[LogicalKey] | None = None
) -> list[UncontrolledDoom]:
    """结构型注定转移中既无征兆、``maxturns(s′) > DOOM_TURN_LIMIT`` 的；同一行为只取第一次。"""
    if not any(d.kind == "structural" for d in doom_edges):
        return []
    mt = compute_maxturns(g, order)
    out: list[UncontrolledDoom] = []
    seen: set[ActionId] = set()
    for d in doom_edges:
        if d.kind != "structural":
            continue
        e = g.edges[d.state][d.index]
        if info_omen(g.edge_info[d.state][d.index]) or mt[e.target] <= DOOM_TURN_LIMIT:
            continue
        if e.action in seen:
            continue
        seen.add(e.action)
        out.append(UncontrolledDoom(d.state, e))
    return out


def timeout_silent_turns(
    g: Graph, doom_edges: list[DoomEdge], order: list[LogicalKey] | None = None
) -> int:
    """全部超时型注定转移的无征兆长度的最大值；没有时为 0。"""
    timeouts = [d for d in doom_edges if d.kind == "timeout"]
    if not timeouts:
        return 0
    w = compute_silent(g, order)
    best = 0
    for d in timeouts:
        e = g.edges[d.state][d.index]
        if info_omen(g.edge_info[d.state][d.index]) or g.states[e.target].ended is not None:
            continue
        best = max(best, w[e.target])
    return best


# ---------------------------------------------------------------- 汇总


@dataclass(slots=True)
class Properties:
    order: list[LogicalKey]
    dist_true: dict[LogicalKey, int]
    dist_safe: dict[LogicalKey, int]
    reach_scenes: dict[LogicalKey, frozenset[SceneId]]
    reach_events: dict[LogicalKey, frozenset[EventId]]
    safe_win: set[LogicalKey]
    safe_min_turns: int | None
    luck: int | None  # L(s0)，None 表示无穷
    doom: DoomResult
    uncontrolled: list[UncontrolledDoom]
    timeout_silent: int
    timings: dict[str, float] = dataclasses.field(default_factory=dict)


def compute_properties(g: Graph, budget: int) -> Properties | BudgetExceeded:
    tm: dict[str, float] = {}
    t0 = time.perf_counter()
    order = order_desc(g)
    dt, ds = compute_dists(g, order)
    tm["dist"] = time.perf_counter() - t0
    t0 = time.perf_counter()
    rsc, rev = compute_reach(g, order)
    tm["reach"] = time.perf_counter() - t0
    t0 = time.perf_counter()
    sw, tt = compute_safe_win(g, order)
    lv = compute_luck(g, order)
    tm["safe_luck"] = time.perf_counter() - t0
    t0 = time.perf_counter()
    doom = classify_doomed(g, ds, budget)
    if isinstance(doom, BudgetExceeded):
        return doom
    unc = uncontrolled_dooms(g, doom.doom_edges, order)
    tsilent = timeout_silent_turns(g, doom.doom_edges, order)
    tm["doom"] = time.perf_counter() - t0
    return Properties(
        order=order,
        dist_true=dt,
        dist_safe=ds,
        reach_scenes=rsc,
        reach_events=rev,
        safe_win=sw,
        safe_min_turns=tt.get(g.s0),
        luck=lv[g.s0],
        doom=doom,
        uncontrolled=unc,
        timeout_silent=tsilent,
        timings=tm,
    )
