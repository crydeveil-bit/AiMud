"""调查原型插件（C0 第 8.9、8.10 节；设计见 T-M2 内部设计第 6 节）。

本文件只依赖 ``aimud.contracts.*`` 与标准库（Phase 1 将整体迁走）。
"可推出"判定只经 C0 的 ``derivable``；知识集合经 ``knowledge_set``；关键知识经 ``key_knowledge``。
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Literal

from aimud.contracts.analysis import Analysis, PathUsage
from aimud.contracts.archetypes.investigation import (
    ChoicePoint,
    InvestigationData,
    derivable,
    key_knowledge,
)
from aimud.contracts.conditions import (
    CondAll,
    CondAtScene,
    CondFlag,
    Condition,
    referenced_ids,
    structurally_equal,
)
from aimud.contracts.config import ScaleConfig
from aimud.contracts.effects import (
    AddProgress,
    Effect,
    EndScenario,
    GiveItem,
    GrantKnowledge,
    SetFlag,
    SetProgress,
    TakeItem,
)
from aimud.contracts.enums import Archetype, Severity
from aimud.contracts.ids import (
    ActionId,
    ConclusionId,
    EventId,
    KnowledgeId,
    SceneId,
    id_prefix,
    is_local_id,
)
from aimud.contracts.issues import (
    E_CONCLUSION_CYCLE,
    E_CP_CANDIDATES,
    E_CP_CONSUME,
    E_CP_COUNT,
    E_CP_GATED,
    E_CP_MID_NO_EFFECT,
    E_CP_SHARED,
    E_CP_UNIFORM,
    E_CP_UNINFERABLE,
    E_REDUNDANCY,
    E_REDUNDANCY_FINAL,
    E_REF_MISSING,
    Issue,
)
from aimud.contracts.scenario import Action, Scenario
from aimud.contracts.state import ScenarioIndex, State, knowledge_set

_Layer = Literal["V3", "V4"]

_TOP = "⊤"
"""全局事件的 scene 属性：与任何场景都视为相同。"""

_GATE_PREFIXES = frozenset({"KN", "PG", "IT", "FL"})


def _issue(code: str, message: str, refs: Iterable[str], layer: _Layer = "V3") -> Issue:
    return Issue(
        code=code,
        severity=Severity.error,
        message=message,
        refs=list(refs),
        layer=layer,
    )


def _expand_conclusions(
    data: InvestigationData, roots: Iterable[ConclusionId]
) -> list[KnowledgeId]:
    """把结论递归展开为知识（带环保护；缺失结论忽略）；按首次出现顺序、去重。"""
    by_id = {c.id: c for c in data.conclusions}
    seen: set[ConclusionId] = set()
    out: list[KnowledgeId] = []
    out_set: set[KnowledgeId] = set()

    def go(cid: ConclusionId) -> None:
        if cid in seen:
            return
        seen.add(cid)
        concl = by_id.get(cid)
        if concl is None:
            return
        for ss in concl.support_sets:
            for it in ss:
                if id_prefix(it) == "KN":
                    if it not in out_set:
                        out_set.add(it)
                        out.append(it)
                else:
                    go(it)

    for r in roots:
        go(r)
    return out


def _uniform_diff(a: Action, b: Action) -> str:
    """两个候选行为在 E_CP_UNIFORM 要求相同的字段上的差异描述（空串 = 相同）。"""
    diffs: list[str] = []
    if not structurally_equal(a.visible_when, b.visible_when):
        diffs.append("visible_when")
    if (a.enabled_when is None) != (b.enabled_when is None) or (
        a.enabled_when is not None
        and b.enabled_when is not None
        and not structurally_equal(a.enabled_when, b.enabled_when)
    ):
        diffs.append("enabled_when")
    if a.repeat != b.repeat:
        diffs.append("repeat")
    if a.time_cost != b.time_cost:
        diffs.append("time_cost")
    if a.check != b.check:
        diffs.append("check")
    return "、".join(diffs)


def _cp_knowledge(data: InvestigationData, cp: ChoicePoint) -> list[KnowledgeId]:
    return _expand_conclusions(data, cp.infer_from)


def _effects_of(action: Action) -> Iterator[Effect]:
    for _, block in action.outcomes:
        yield from block.effects


def _written_var(eff: Effect) -> str | None:
    if isinstance(eff, SetProgress | AddProgress | GiveItem | TakeItem | SetFlag):
        return eff.var
    return None


def _granted(effects: Iterable[Effect]) -> list[KnowledgeId]:
    return [e.k for e in effects if isinstance(e, GrantKnowledge)]


@dataclass(frozen=True, slots=True)
class _Writer:
    src: str
    writes: tuple[str, ...]
    grants: frozenset[KnowledgeId]


def _collect_writers(sc: Scenario) -> list[_Writer]:
    """全部行为（任一结果合并）与事件的写入集合，按声明顺序：场景→行为，再事件。"""
    out: list[_Writer] = []
    for scene in sc.scenes:
        for act in scene.actions:
            effs = list(_effects_of(act))
            out.append(_Writer(act.id, _ordered_writes(effs), frozenset(_granted(effs))))
    for ev in sc.events:
        out.append(_Writer(ev.id, _ordered_writes(ev.effects), frozenset(_granted(ev.effects))))
    return out


def _ordered_writes(effects: Iterable[Effect]) -> tuple[str, ...]:
    seen: dict[str, None] = {}
    for e in effects:
        v = _written_var(e)
        if v is not None:
            seen.setdefault(v, None)
    return tuple(seen)


def _scc(nodes: list[str], deps: dict[str, list[str]]) -> list[list[str]]:
    """Tarjan 强连通分量；返回的分量内成员按 nodes 顺序，分量按首成员的 nodes 顺序。"""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    comps: list[list[str]] = []
    counter = 0

    def go(v: str) -> None:
        nonlocal counter
        index[v] = low[v] = counter
        counter += 1
        stack.append(v)
        on_stack.add(v)
        for w in deps.get(v, []):
            if w not in index:
                go(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.discard(w)
                comp.append(w)
                if w == v:
                    break
            comps.append(comp)

    for n in nodes:
        if n not in index:
            go(n)
    order = {n: i for i, n in enumerate(nodes)}
    comps = [sorted(c, key=lambda n: order[n]) for c in comps]
    comps.sort(key=lambda c: order[c[0]])
    return comps


def _has_clique(
    cands: list[int], size: int, adj: list[set[int]], chosen: list[int] | None = None
) -> bool:
    """在 cands 中找大小 ≥ size 的两两相邻子集（size ≤ 0 恒真）。"""
    chosen = chosen or []
    if len(chosen) >= size:
        return True
    for pos, c in enumerate(cands):
        if len(chosen) + len(cands) - pos < size:
            return False
        rest = [d for d in cands[pos + 1 :] if d in adj[c]]
        if _has_clique(rest, size, adj, [*chosen, c]):
            return True
    return False


class InvestigationPlugin:
    """调查原型插件，满足 ``aimud.contracts.archetypes.ArchetypePlugin``。"""

    archetype = Archetype.investigation

    def __init__(self, scale: ScaleConfig) -> None:
        self._scale = scale

    @property
    def scale(self) -> ScaleConfig:
        """构造时传入的规模档（只读）；``validate`` 用它核对与校验所用 scale 一致。"""
        return self._scale

    # ------------------------------------------------------------------ V3

    def static_checks(self, sc: Scenario) -> list[Issue]:
        data = sc.structure.archetype_data
        issues: list[Issue] = []
        issues += self._check_refs(sc, data)
        issues += self._check_conclusion_cycle(data)
        issues += self._check_candidates(data)
        issues += self._check_uniform(sc, data)
        issues += self._check_consume(sc, data)
        issues += self._check_shared(data)
        issues += self._check_gated(sc, data)
        issues += self._check_count(data)
        return issues

    def _check_refs(self, sc: Scenario, data: InvestigationData) -> list[Issue]:
        facts = {f.id for f in sc.truth.facts}
        knowledge = {k.id for k in sc.qualities.knowledge}
        concl = {c.id for c in data.conclusions}
        scenes = {s.id for s in sc.scenes}
        actions = {a.id for s in sc.scenes for a in s.actions}
        flags = {f.id for f in sc.qualities.flags}
        out: list[Issue] = []

        def miss(owner: str, what: str, ref: str) -> None:
            out.append(_issue(E_REF_MISSING, f"{owner} 引用了不存在的{what}：{ref}", [owner, ref]))

        for c in data.conclusions:
            for fr in c.fact_refs:
                if fr not in facts:
                    miss(c.id, "事实", fr)
            for ss in c.support_sets:
                for it in ss:
                    if id_prefix(it) == "KN":
                        if it not in knowledge:
                            miss(c.id, "知识", it)
                    elif it not in concl:
                        miss(c.id, "结论", it)
        for cp in data.choice_points:
            if cp.scene not in scenes:
                miss(cp.id, "场景", cp.scene)
            for cn in cp.infer_from:
                if cn not in concl:
                    miss(cp.id, "结论", cn)
            for cand in cp.candidates:
                if cand.action not in actions:
                    miss(cp.id, "行为", cand.action)
            if cp.consume_flag not in flags:
                miss(cp.id, "标记", cp.consume_flag)
        return out

    def _check_conclusion_cycle(self, data: InvestigationData) -> list[Issue]:
        ids = [c.id for c in data.conclusions]
        known = set(ids)
        deps: dict[str, list[str]] = {}
        for c in data.conclusions:
            deps.setdefault(c.id, [])
            for ss in c.support_sets:
                for it in ss:
                    if id_prefix(it) != "KN" and it in known:
                        deps[c.id].append(it)
        out: list[Issue] = []
        for comp in _scc(ids, deps):
            if len(comp) > 1 or comp[0] in deps.get(comp[0], []):
                out.append(
                    _issue(
                        E_CONCLUSION_CYCLE,
                        "结论的支撑关系存在环：" + " → ".join(comp),
                        comp,
                    )
                )
        return out

    def _check_candidates(self, data: InvestigationData) -> list[Issue]:
        out: list[Issue] = []
        for cp in data.choice_points:
            if len(cp.candidates) < 3:
                out.append(
                    _issue(
                        E_CP_CANDIDATES,
                        f"抉择点 {cp.id} 的候选不足 3 个（{len(cp.candidates)}）",
                        [cp.id],
                    )
                )
            n_correct = sum(1 for c in cp.candidates if c.is_correct)
            if n_correct != 1:
                out.append(
                    _issue(
                        E_CP_CANDIDATES,
                        f"抉择点 {cp.id} 必须恰好 1 个正确候选（实际 {n_correct}）",
                        [cp.id],
                    )
                )
            seen: set[str] = set()
            dup: list[str] = []
            for c in cp.candidates:
                if c.action in seen and c.action not in dup:
                    dup.append(c.action)
                seen.add(c.action)
            if dup:
                out.append(
                    _issue(
                        E_CP_CANDIDATES,
                        f"抉择点 {cp.id} 的候选行为重复：{', '.join(dup)}",
                        [cp.id, *dup],
                    )
                )
        return out

    def _check_uniform(self, sc: Scenario, data: InvestigationData) -> list[Issue]:
        by_action: dict[ActionId, Action] = {}
        for s in sc.scenes:
            for a in s.actions:
                by_action.setdefault(a.id, a)
        scene_actions = {s.id: {a.id for a in s.actions} for s in sc.scenes}
        out: list[Issue] = []
        for cp in data.choice_points:
            cands = [by_action[c.action] for c in cp.candidates if c.action in by_action]
            if cp.scene in scene_actions:
                outside = [a.id for a in cands if a.id not in scene_actions[cp.scene]]
                if outside:
                    out.append(
                        _issue(
                            E_CP_UNIFORM,
                            f"抉择点 {cp.id} 的候选不属于场景 {cp.scene}：{', '.join(outside)}",
                            [cp.id, cp.scene, *outside],
                        )
                    )
            if cands:
                first = cands[0]
                for other in cands[1:]:
                    diff = _uniform_diff(first, other)
                    if diff:
                        out.append(
                            _issue(
                                E_CP_UNIFORM,
                                f"抉择点 {cp.id} 的候选 {first.id} 与 {other.id} 的 {diff} 不同",
                                [cp.id, first.id, other.id],
                            )
                        )
            for a in cands:
                vis = a.visible_when
                ok = isinstance(vis, CondAll) and any(
                    isinstance(x, CondFlag) and x.var == cp.consume_flag and x.value is False
                    for x in vis.args
                )
                if not ok:
                    out.append(
                        _issue(
                            E_CP_UNIFORM,
                            f"候选 {a.id} 的 visible_when 必须是 all 且直接子项含 "
                            f"flag({cp.consume_flag}) == false",
                            [cp.id, a.id, cp.consume_flag],
                        )
                    )
        return out

    def _check_consume(self, sc: Scenario, data: InvestigationData) -> list[Issue]:
        reversible = {f.id: f.reversible for f in sc.qualities.flags}
        by_action: dict[ActionId, Action] = {}
        for s in sc.scenes:
            for a in s.actions:
                by_action.setdefault(a.id, a)
        out: list[Issue] = []
        owners: dict[str, list[str]] = {}
        for cp in data.choice_points:
            owners.setdefault(cp.consume_flag, []).append(cp.id)
        for cp in data.choice_points:
            if reversible.get(cp.consume_flag) is True:
                out.append(
                    _issue(
                        E_CP_CONSUME,
                        f"抉择点 {cp.id} 的 consume_flag {cp.consume_flag} 必须不可逆",
                        [cp.id, cp.consume_flag],
                    )
                )
            if len(owners[cp.consume_flag]) > 1 and owners[cp.consume_flag][0] == cp.id:
                out.append(
                    _issue(
                        E_CP_CONSUME,
                        f"consume_flag {cp.consume_flag} 被多个抉择点共用："
                        + ", ".join(owners[cp.consume_flag]),
                        [cp.consume_flag, *owners[cp.consume_flag]],
                    )
                )
            for cand in cp.candidates:
                act = by_action.get(cand.action)
                if act is None:
                    continue
                for outcome, block in act.outcomes:
                    ok = any(
                        (isinstance(e, SetFlag) and e.var == cp.consume_flag and e.value is True)
                        or isinstance(e, EndScenario)
                        for e in block.effects
                    )
                    if not ok:
                        out.append(
                            _issue(
                                E_CP_CONSUME,
                                f"候选 {act.id} 的 {outcome.value} 结果既未 "
                                f"set_flag({cp.consume_flag}, true) 也未 end_scenario",
                                [cp.id, act.id, cp.consume_flag],
                            )
                        )
        return out

    def _check_shared(self, data: InvestigationData) -> list[Issue]:
        owners: dict[str, list[str]] = {}
        for cp in data.choice_points:
            for cand in cp.candidates:
                lst = owners.setdefault(cand.action, [])
                if cp.id not in lst:
                    lst.append(cp.id)
        return [
            _issue(
                E_CP_SHARED,
                f"行为 {act} 同时属于多个抉择点：{', '.join(cps)}",
                [act, *cps],
            )
            for act, cps in owners.items()
            if len(cps) > 1
        ]

    def _check_gated(self, sc: Scenario, data: InvestigationData) -> list[Issue]:
        by_action: dict[ActionId, Action] = {}
        for s in sc.scenes:
            for a in s.actions:
                by_action.setdefault(a.id, a)
        writers = _collect_writers(sc)
        out: list[Issue] = []
        for cp in data.choice_points:
            kcp_list = _cp_knowledge(data, cp)
            kcp = set(kcp_list)
            if not kcp:
                continue
            cond_vars: dict[str, None] = {}
            for cand in cp.candidates:
                act = by_action.get(cand.action)
                if act is None:
                    continue
                conds: list[Condition] = [act.visible_when]
                if act.enabled_when is not None:
                    conds.append(act.enabled_when)
                for cond in conds:
                    for rid in sorted(referenced_ids(cond)):
                        if id_prefix(rid) == "KN":
                            if rid in kcp:
                                out.append(
                                    _issue(
                                        E_CP_GATED,
                                        f"候选 {act.id} 的条件直接引用了抉择点 {cp.id} "
                                        f"所需知识 {rid}",
                                        [cp.id, act.id, rid],
                                    )
                                )
                        elif id_prefix(rid) in ("FL", "PG", "IT"):
                            cond_vars.setdefault(rid, None)
            own = {c.action for c in cp.candidates}  # 本抉择点候选自身不算变相门控
            for var in cond_vars:
                for w in writers:
                    if w.src in own:
                        continue
                    hit = [k for k in kcp_list if k in w.grants]
                    if var in w.writes and hit:
                        out.append(
                            _issue(
                                E_CP_GATED,
                                f"候选条件中的变量 {var} 被 {w.src} 写入，"
                                f"而 {w.src} 授予抉择点 {cp.id} 所需知识 {', '.join(hit)}"
                                "（变相门控）",
                                [cp.id, var, w.src, *hit],
                            )
                        )
        return out

    def _check_count(self, data: InvestigationData) -> list[Issue]:
        cps = data.choice_points
        out: list[Issue] = []
        if len(cps) < self._scale.min_choice_points:
            out.append(
                _issue(
                    E_CP_COUNT,
                    f"抉择点数量 {len(cps)} 小于下限 {self._scale.min_choice_points}",
                    [],
                )
            )
        if not any(cp.stage == "mid" for cp in cps):
            out.append(_issue(E_CP_COUNT, "至少需要 1 个 mid 抉择点", []))
        if not any(cp.stage == "final" for cp in cps):
            out.append(_issue(E_CP_COUNT, "至少需要 1 个 final 抉择点", []))
        return out

    # ------------------------------------------------------------------ V4

    def graph_checks(self, sc: Scenario, idx: ScenarioIndex, analysis: Analysis) -> list[Issue]:
        data = sc.structure.archetype_data
        issues: list[Issue] = []
        issues += self._check_uninferable(data, idx, analysis)
        issues += self._check_mid_effect(data, analysis)
        issues += self._check_redundancy(sc, data, analysis)
        return issues

    @staticmethod
    def _decision_states(
        cp: ChoicePoint, analysis: Analysis
    ) -> Iterator[tuple[tuple[object, ...], State]]:
        """cp 的候选全部可见且可选的非终止可达状态。"""
        wanted = [c.action for c in cp.candidates]
        for key, s in analysis.states.items():
            menu = analysis.menus.get(key)
            if menu is None or s.scene != cp.scene:
                continue
            enabled = {m.action for m in menu if m.enabled}
            if all(a in enabled for a in wanted):
                yield key, s

    def _check_uninferable(
        self, data: InvestigationData, idx: ScenarioIndex, analysis: Analysis
    ) -> list[Issue]:
        out: list[Issue] = []
        for cp in data.choice_points:
            need = frozenset(cp.infer_from)
            ok = False
            cache: dict[frozenset[KnowledgeId], bool] = {}
            for _, s in self._decision_states(cp, analysis):
                ks = knowledge_set(idx, s)
                if ks not in cache:
                    cache[ks] = need <= derivable(data, ks)
                if cache[ks]:
                    ok = True
                    break
            if not ok:
                out.append(
                    _issue(
                        E_CP_UNINFERABLE,
                        f"抉择点 {cp.id}：不存在可达状态使其候选全部可选且 "
                        f"{', '.join(cp.infer_from)} 可推出",
                        [cp.id, *cp.infer_from],
                        "V4",
                    )
                )
        return out

    def _check_mid_effect(self, data: InvestigationData, analysis: Analysis) -> list[Issue]:
        out: list[Issue] = []
        empty: frozenset[str] = frozenset()
        for cp in data.choice_points:
            if cp.stage != "mid":
                continue
            effective = False
            for key, _ in self._decision_states(cp, analysis):
                edges = analysis.edges.get(key, [])
                profiles: list[tuple[frozenset[str], frozenset[str]]] = []
                for cand in cp.candidates:
                    scenes: set[SceneId] = set()
                    events: set[EventId] = set()
                    for e in edges:
                        if e.action != cand.action:
                            continue
                        scenes |= analysis.reach_scenes.get(e.target, empty)
                        events |= set(e.events_fired)
                        events |= analysis.reach_events.get(e.target, empty)
                    profiles.append((frozenset(scenes), frozenset(events)))
                if len(set(profiles)) > 1:
                    effective = True
                    break
            if not effective:
                out.append(
                    _issue(
                        E_CP_MID_NO_EFFECT,
                        f"mid 抉择点 {cp.id}：任何决策状态下各候选的后续场景与事件都相同",
                        [cp.id],
                        "V4",
                    )
                )
        return out

    def _check_redundancy(
        self, sc: Scenario, data: InvestigationData, analysis: Analysis
    ) -> list[Issue]:
        final_k: set[KnowledgeId] = set()
        for cp in data.choice_points:
            if cp.stage == "final":
                final_k.update(_cp_knowledge(data, cp))
        keys = key_knowledge(sc)
        scene_of, gates_of = self._path_attrs(sc)
        by_k: dict[KnowledgeId, list[PathUsage]] = {}
        for p in analysis.path_usage:
            if p.effective:
                by_k.setdefault(p.knowledge, []).append(p)
        out: list[Issue] = []
        for kd in sc.qualities.knowledge:
            k = kd.id
            if k not in keys:
                continue
            is_final = k in final_k
            threshold = self._scale.redundancy_final if is_final else self._scale.redundancy_key
            srcs: list[str] = []
            for p in by_k.get(k, []):
                if p.src not in srcs:
                    srcs.append(p.src)
            adj: list[set[int]] = [set() for _ in srcs]
            for i, a in enumerate(srcs):
                for j in range(i + 1, len(srcs)):
                    if self._indep(a, srcs[j], scene_of, gates_of):
                        adj[i].add(j)
                        adj[j].add(i)
            if not _has_clique(list(range(len(srcs))), threshold, adj):
                out.append(
                    _issue(
                        E_REDUNDANCY_FINAL if is_final else E_REDUNDANCY,
                        f"关键知识 {k} 的两两独立有效途径不足 {threshold} 条"
                        f"（有效途径 {len(srcs)} 条）",
                        [k, *srcs],
                        "V4",
                    )
                )
        return out

    @staticmethod
    def _path_attrs(sc: Scenario) -> tuple[dict[str, str], dict[str, frozenset[str]]]:
        scene_of: dict[str, str] = {}
        gates_of: dict[str, frozenset[str]] = {}

        def gates(conds: Iterable[Condition | None]) -> frozenset[str]:
            g: set[str] = set()
            for c in conds:
                if c is not None:
                    g |= {i for i in referenced_ids(c) if id_prefix(i) in _GATE_PREFIXES}
            return frozenset(g)

        for sn in sc.scenes:
            for act in sn.actions:
                scene_of.setdefault(act.id, sn.id)
                gates_of.setdefault(act.id, gates([act.visible_when, act.enabled_when]))
        for ev in sc.events:
            ev_scene: str = _TOP
            if is_local_id(ev.id) and isinstance(ev.when, CondAll):
                for x in ev.when.args:
                    if isinstance(x, CondAtScene):
                        ev_scene = x.scene
                        break
            scene_of.setdefault(ev.id, ev_scene)
            gates_of.setdefault(ev.id, gates([ev.when]))
        return scene_of, gates_of

    @staticmethod
    def _indep(
        p: str, q: str, scene_of: dict[str, str], gates_of: dict[str, frozenset[str]]
    ) -> bool:
        if p == q:
            return False
        sp, sq = scene_of.get(p, _TOP), scene_of.get(q, _TOP)
        scenes_differ = sp != _TOP and sq != _TOP and sp != sq
        disjoint = not (gates_of.get(p, frozenset()) & gates_of.get(q, frozenset()))
        return scenes_differ or disjoint

    # ------------------------------------------------------------------ 策略

    def informed_choice(
        self,
        sc: Scenario,
        idx: ScenarioIndex,
        s: State,
        candidates: list[ActionId],
    ) -> ActionId | None:
        if not candidates:
            return None
        data = sc.structure.archetype_data
        wanted = set(candidates)
        for cp in data.choice_points:
            if wanted <= {c.action for c in cp.candidates}:
                if not set(cp.infer_from) <= derivable(data, knowledge_set(idx, s)):
                    return None
                for c in cp.candidates:
                    if c.is_correct and c.action in wanted:
                        return c.action
                return None
        return None
