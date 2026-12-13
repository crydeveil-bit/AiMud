"""真实图的逆拓扑性质与逐开局注定证明。只在实际换幕入口寻找早到证据。"""

from __future__ import annotations

from array import array
from fractions import Fraction
from time import perf_counter
from types import MappingProxyType
from typing import Literal

from aimud.contracts import issues
from aimud.contracts.analysis import Analysis, ProofDetails
from aimud.contracts.constants import DOOM_TURN_LIMIT
from aimud.contracts.entry import EntryContext
from aimud.contracts.enums import EndingType
from aimud.contracts.oracle import ChoiceTrace
from aimud.contracts.state import LogicalKey, logical_key
from aimud.interpreter import menu
from aimud.validator.search import NO_TARGET, Graph, View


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


def _min(a: int | None, b: int) -> int:
    return b if a is None or b < a else a


def solve(g: Graph) -> None:
    n = len(g.nodes)
    g.true = [None] * n
    g.local = [None] * n
    g.safe = [None] * n
    g.luck = [None] * n
    g.turns = [None] * n
    g.maximum = array("I", [0]) * n
    g.silent = array("I", [0]) * n
    g.scenes = [0] * n
    g.events = [0] * n
    pressures: list[Fraction | None] = [None] * n
    totals = [a.total_steps for a in g.acts]
    fractions: dict[tuple[int, int], Fraction] = {}
    for i in reversed(g.topo):
        start = perf_counter()
        k = g.nodes[i]
        act = g.act[k[0]]
        g.scenes[i] = g.scene_bit[k[0]]
        if k[11] is not None:
            if g.tables.ending_type[k[11]] == EndingType.true_end:
                g.true[i] = g.local[i] = g.luck[i] = 0
            if k[11] in g.good:
                g.safe[i] = g.turns[i] = 0
        else:
            j = g.offset[i]
            end = g.offset[i + 1]
            while j < end:
                action = g.leaves[j].action
                cost = g.tables.actions[action].time_cost
                worst: int | None = 0
                leaves: list[tuple[ChoiceTrace, int | None]] = []
                while j < end and g.leaves[j].action == action:
                    leaf = g.leaves[j]
                    t = g.targets[j]
                    j += 1
                    if t == NO_TARGET:
                        leaves.append((leaf.trace, None))
                        worst = None
                        continue
                    leaves.append((leaf.trace, g.luck[t]))
                    turns = g.turns[t]
                    worst = None if worst is None or turns is None else max(worst, turns)
                    g.scenes[i] |= g.scenes[t]
                    g.events[i] |= g.events[t] | leaf.event_bits
                    g.maximum[i] = max(g.maximum[i], 1 + g.maximum[t])
                    if not leaf.omen:
                        g.silent[i] = max(g.silent[i], 1 + g.silent[t])
                    if (ds := g.safe[t]) is not None:
                        g.safe[i] = _min(g.safe[i], ds + cost)
                    if (dt := g.true[t]) is None:
                        continue
                    g.true[i] = _min(g.true[i], dt + cost)
                    # 此处已排除非真终点与真结局不可达的换幕后继。
                    p = pressures[t]
                    if leaf.advanced or g.nodes[t][11] is not None:
                        g.local[i] = _min(g.local[i], cost)
                        pair = (k[2] + cost, totals[act])
                        if pair not in fractions:
                            fractions[pair] = Fraction(*pair)
                        left = fractions[pair]
                        if p is None or left > p:
                            p = left
                    else:
                        d = g.local[t]
                        assert d is not None
                        g.local[i] = _min(g.local[i], cost + d)
                    current = pressures[i]
                    assert p is not None
                    if current is None or p < current:
                        pressures[i] = p
                if worst is not None:
                    g.turns[i] = _min(g.turns[i], worst + 1)
                if (lucky := _tree_value(leaves, 0)) is not None:
                    g.luck[i] = _min(g.luck[i], lucky)
        g.counts[act].reverse += perf_counter() - start
    g.pressure = pressures[0]


class _Synth:
    """反事实时间还原。真实图先封闭，合成只缓存可救性，不能短路任一行为或答案。"""

    def __init__(self, g: Graph) -> None:
        self.g = g
        self.memo: dict[LogicalKey, bool] = {}

    def rescue(
        self,
        i: int,
        k: LogicalKey,
        path: list[tuple[str, ChoiceTrace]],
        source: LogicalKey | None = None,
    ) -> bool:
        g = self.g
        if (v := g.ids.get(k)) is not None:
            return g.safe[v] is not None
        if k in self.memo:
            return self.memo[k]
        start = perf_counter()
        act = g.act[k[0]]
        c = g.counts[act]
        a, tr = path[-1]
        g.charge(
            act, issues.E_STATE_BUDGET, i, source if source is not None else g.nodes[i], a, tr, path
        )
        ok = k[11] in g.good
        if k[11] is None:
            s = g.state(k)
            for item in menu(g.sc, g.idx, s):
                a = item.action
                if not item.enabled or g.tables.actions[a].display:
                    continue
                for br in g.expand(i, k, s, a, path):
                    g.charge(act, issues.E_EDGE_BUDGET, i, k, a, br.trace, path)
                    if br.result is None:
                        c.synthetic_faults += 1
                        continue
                    path.append((a, br.trace))
                    c.synth_time += perf_counter() - start
                    result = self.rescue(i, logical_key(br.result.state), path, k)
                    start = perf_counter()
                    ok |= result
                    path.pop()
        self.memo[k] = ok
        c.synth_time += perf_counter() - start
        return ok


def _entry_signature(g: Graph, k: LogicalKey) -> LogicalKey:
    """只用于换幕落点。参照图在此处 used/fired 还没有本幕位。"""
    if g.projection:
        return k[:2] + k[3:]
    act = g.act[k[0]]
    incoming = g.acts[act - 1].interface_vars
    q = g.sc.qualities
    return (
        k[0],
        k[1],
        k[3] & g.visible[act],
        tuple(k[4][p] if x.id in incoming else x.initial for p, x in enumerate(q.progress)),
        tuple(k[5][p] if x.id in incoming else x.initial for p, x in enumerate(q.items)),
        tuple(k[6][p] if x.id in incoming else x.initial for p, x in enumerate(q.flags)),
        k[7],
        0,
        0,
        k[10],
        k[11],
    )


def _early(g: Graph) -> dict[tuple[LogicalKey, int], int]:
    entries: dict[tuple[LogicalKey, int], int] = {}
    if len(g.acts) == 1:
        return entries
    for i in g.topo:
        start = perf_counter()
        for j in g.span(i):
            if not g.leaves[j].advanced:
                continue
            t = g.targets[j]
            if g.safe[t] is None:
                continue
            key = g.nodes[t]
            sig = _entry_signature(g, key)
            for ctx in range(len(g.entries)):
                if (1 << ctx) & g.sources[i]:
                    entries[sig, ctx] = min(key[2], entries.get((sig, ctx), key[2]))
        g.counts[g.act[g.nodes[i][0]]].reverse += perf_counter() - start
    return entries


def classify_doomed(g: Graph) -> None:
    early = _early(g)
    synth = _Synth(g)
    for i in g.topo:
        if g.safe[i] is None:
            continue
        start = perf_counter()
        k = g.nodes[i]
        act = g.act[k[0]]
        mask = g.sources[i]
        for j in g.span(i):
            t = g.targets[j]
            if t == NO_TARGET or g.safe[t] is not None:
                continue
            target = g.nodes[t]
            leaf = g.leaves[j]
            timeout = 0
            if leaf.advanced:
                sig = _entry_signature(g, target)
                for ctx in range(len(g.entries)):
                    if mask & (1 << ctx) and early.get((sig, ctx), target[2]) < target[2]:
                        timeout |= 1 << ctx
            elif target[11] is not None:
                if leaf.by == g.last[act]:
                    timeout = mask
            else:
                restored = (*target[:2], k[2], *target[3:])
                g.counts[act].reverse += perf_counter() - start
                if synth.rescue(i, restored, [(leaf.action, leaf.trace)]):
                    timeout = mask
                start = perf_counter()
            g.doom.append(j)
            g.timeout_mask.append(timeout)
            if leaf.omen:
                continue
            if timeout:
                g.timeout_silent = max(g.timeout_silent, g.silent[t])
            structural = mask & ~timeout
            if structural and g.maximum[t] > DOOM_TURN_LIMIT:
                ctx = (structural & -structural).bit_length() - 1
                g.report(
                    issues.E_DOOM_UNCONTROLLED,
                    f"无征兆的结构型注定转移，后续最多 {g.maximum[t]} 回合",
                    [leaf.action],
                    i,
                    leaf.action,
                    leaf.trace,
                    ctx,
                )
        g.counts[act].reverse += perf_counter() - start


def compute_properties(g: Graph) -> None:
    solve(g)
    classify_doomed(g)


def export_proof_details(analysis: Analysis) -> ProofDetails:
    """仅供小型夹具对照，正常校验绝不按键物化完整证明表。"""
    if not isinstance(analysis, View):
        raise TypeError("需要 validate 产生的 Analysis")
    g = analysis._g
    trans: dict[
        tuple[LogicalKey, str, ChoiceTrace, EntryContext], Literal["timeout", "structural"]
    ] = {}
    pairs = iter(zip(g.doom, g.timeout_mask, strict=True))
    pair = next(pairs, None)
    for i in g.topo:
        for j in g.span(i):
            if pair is None or j != pair[0]:
                continue
            leaf = g.leaves[j]
            for b, (ctx, _) in enumerate(g.entries):
                if g.sources[i] & (1 << b):
                    trans[g.nodes[i], leaf.action, leaf.trace, ctx] = (
                        "timeout" if pair[1] & (1 << b) else "structural"
                    )
            pair = next(pairs, None)
    return ProofDetails(
        frozenset(k for k in g.nodes if analysis.safe_turns(k) is not None),
        frozenset(k for k in g.nodes if analysis.dist_safe(k) is None),
        MappingProxyType(trans),
        MappingProxyType(dict(zip(g.nodes, g.luck, strict=True))),
        MappingProxyType(dict(zip(g.nodes, g.maximum, strict=True))),
    )
