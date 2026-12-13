"""``Analysis`` 字段完整性（任务书验收第 4 条）：F1 上与独立重放、暴力 BFS 交叉验证。

独立重放只用 ``menu`` / ``successors`` / ``initial_state``，自己写最简 BFS，不复用 ``search``。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import pytest
import vcore_helpers as h

from aimud.contracts.analysis import Analysis, Edge
from aimud.contracts.enums import Severity
from aimud.contracts.interpreter_api import MenuItem
from aimud.contracts.issues import Report
from aimud.contracts.scenario import Scenario, is_display
from aimud.contracts.state import (
    LogicalKey,
    ScenarioIndex,
    State,
    build_index,
    knowledge_mask,
    logical_key,
)
from aimud.contracts.text import text_slot_id
from aimud.interpreter import active_overlays, initial_state, menu, select_variant, successors


@dataclass
class Replay:
    states: dict[LogicalKey, State] = field(default_factory=dict)
    edges: dict[LogicalKey, list[Edge]] = field(default_factory=dict)
    menus: dict[LogicalKey, list[MenuItem]] = field(default_factory=dict)
    # (slot, vi) → (边键集合, 效果执行后知识掩码交集)
    outcome_use: dict[tuple[str, int], tuple[set[LogicalKey], int]] = field(default_factory=dict)


def _note(
    use: dict[tuple[str, int], tuple[set[LogicalKey], int]],
    slot: str,
    vi: int,
    key: LogicalKey,
    after: int,
) -> None:
    ks, m = use.get((slot, vi), (set(), -1))
    ks.add(key)
    use[(slot, vi)] = (ks, m & after)


def replay(sc: Scenario, idx: ScenarioIndex) -> Replay:
    display_ids = {a.id for s in sc.scenes for a in s.actions if is_display(a)}
    s0 = initial_state(sc, idx)
    r = Replay()
    r.states[logical_key(s0)] = s0
    q: deque[LogicalKey] = deque([logical_key(s0)])
    while q:
        k = q.popleft()
        s = r.states[k]
        if s.ended is not None:
            continue
        items = menu(sc, idx, s)
        r.menus[k] = items
        r.edges[k] = []
        for it in items:
            if not it.enabled or it.action in display_ids:
                continue
            for br in successors(sc, idx, s, it.action):
                if br.result is None:
                    continue
                st, lg = br.result.state, br.result.log
                tk = logical_key(st)
                r.edges[k].append(
                    Edge(
                        it.action,
                        lg.outcome,
                        br.trace,
                        tk,
                        tuple(lg.events_fired),
                        lg.ended,
                        lg.act_advanced is not None,
                        lg.terminated_by,
                    )
                )
                if tk not in r.states:
                    r.states[tk] = st
                    q.append(tk)
                ref = lg.rendered[0]
                _note(
                    r.outcome_use,
                    ref.slot,
                    ref.variant_index,
                    (k, it.action, br.trace),
                    lg.knowledge_after_action,
                )
                for i, ref in enumerate(lg.rendered[1:]):
                    _note(
                        r.outcome_use,
                        ref.slot,
                        ref.variant_index,
                        (k, it.action, br.trace),
                        lg.event_knowledge_after[i],
                    )
    return r


@dataclass
class F1:
    sc: Scenario
    idx: ScenarioIndex
    report: Report
    analysis: Analysis
    rep: Replay


@pytest.fixture(scope="module")
def f1() -> F1:
    sc, _, _ = h.load_f1()
    report, analysis = h.f1_validated()
    assert analysis is not None, report.issues
    idx = build_index(sc)
    return F1(sc, idx, report, analysis, replay(sc, idx))


def test_f1_no_v4_errors(f1: F1) -> None:
    bad = [i for i in f1.report.issues if i.layer == "V4" and i.severity == Severity.error]
    assert bad == []


def test_states_edges_menus_match_replay(f1: F1) -> None:
    a = f1.analysis
    keys = list(a.keys())
    assert a.state_count == len(f1.rep.states) == len(keys) == 41158
    assert a.entry_keys[0][1] == logical_key(initial_state(f1.sc, f1.idx))
    assert keys == sorted(f1.rep.states, key=lambda k: f1.rep.states[k].step)
    assert all(logical_key(a.state(k)) == k for k in keys)
    for k in keys:
        assert a.edges(k) == tuple(f1.rep.edges.get(k, []))
        assert a.menu(k) == tuple(f1.rep.menus.get(k, []))
    terminals = [k for k in keys if a.state(k).ended is not None]
    assert terminals and all(a.menu(k) == a.edges(k) == () for k in terminals)


def test_transition_stat_matches_replay(f1: F1) -> None:
    total = sum(len(v) for v in f1.rep.edges.values())
    stats = dict(f1.report.stats)
    assert stats["state_count"] == len(f1.rep.states)
    assert stats["transition_count"] == total
    assert stats["fault_branch_count"] == 0


def _forward(rep: Replay, start: LogicalKey) -> tuple[set[str], set[str]]:
    scenes: set[str] = set()
    events: set[str] = set()
    seen = {start}
    q = deque([start])
    while q:
        k = q.popleft()
        scenes.add(rep.states[k].scene)
        for e in rep.edges.get(k, []):
            events.update(e.events_fired)
            if e.target not in seen:
                seen.add(e.target)
                q.append(e.target)
    return scenes, events


def test_reach_matches_bruteforce(f1: F1) -> None:
    keys = list(f1.rep.states)
    sample = [*keys[::600], f1.analysis.entry_keys[0][1], keys[-1]]
    assert len(sample) > 50
    for k in sample:
        scenes, events = _forward(f1.rep, k)
        assert f1.analysis.reach_scenes(k) == scenes
        assert f1.analysis.reach_events(k) == events
    # 全部状态都有键（含终止状态）
    assert set(f1.analysis.keys()) == set(keys)
    assert all(f1.analysis.reach_scenes(k) for k in keys)


def test_dists_match_bruteforce(f1: F1) -> None:
    """Bellman-Ford 式独立重算（按 step 降序，只用重放的边）。"""
    a = f1.analysis
    cost = {x.id: x.time_cost for s in f1.sc.scenes for x in s.actions}
    from aimud.contracts.enums import SAFE_OUTCOMES

    types = {
        e.id: (e.type.value if e.meta.outcome in SAFE_OUTCOMES else "unsafe") for e in f1.sc.endings
    }
    for want_types, got in (
        ({"true_end"}, a.dist_true),
        ({"true_end", "survive", "hidden"}, a.dist_safe),
    ):
        ref: dict[LogicalKey, int] = {}
        for k in sorted(f1.rep.states, key=lambda k: -f1.rep.states[k].step):
            s = f1.rep.states[k]
            if s.ended is not None:
                if types[s.ended] in want_types:
                    ref[k] = 0
                continue
            best = [cost[e.action] + ref[e.target] for e in f1.rep.edges[k] if e.target in ref]
            if best:
                ref[k] = min(best)
        assert all(got(k) == ref.get(k) for k in f1.rep.states)
    # 保底与真结局都可达（F1 设计如此）
    assert a.dist_safe(a.entry_keys[0][1]) is not None
    assert a.dist_true(a.entry_keys[0][1]) is not None


def test_reach_sets_interned(f1: F1) -> None:
    ids = {id(f1.analysis.reach_events(k)) for k in f1.rep.states}
    assert len(ids) < f1.analysis.state_count / 100


# ---------------------------------------------------------------- 文本使用


def _decode(idx: ScenarioIndex, m: int) -> frozenset[str]:
    return frozenset(k for k in idx.knowledge_ids if m & knowledge_mask(idx, (k,)))


def _usage(f1: F1) -> dict[tuple[str, int], tuple[int, frozenset[str], bool]]:
    return {
        (u.slot, u.variant_index): (u.state_count, u.min_knowledge, u.first_visit_overapprox)
        for u in f1.analysis.text_usage
    }


def test_text_usage_sorted_and_unique(f1: F1) -> None:
    keys = [(u.slot, u.variant_index) for u in f1.analysis.text_usage]
    assert keys == sorted(keys)
    assert len(keys) == len(set(keys))


def test_text_usage_labels_endings_overlays_match_independent_count(f1: F1) -> None:
    sc, idx, rep = f1.sc, f1.idx, f1.rep
    labels = {a.id: a.label for s in sc.scenes for a in s.actions}
    endings = {e.id: e.text for e in sc.endings}
    exp: dict[tuple[str, int], list[int]] = {}

    def add(slot: str, vi: int, mask: int) -> None:
        u = exp.setdefault((slot, vi), [0, -1])
        u[0] += 1
        u[1] &= mask

    for k, s in rep.states.items():
        if s.ended is not None:
            vi = select_variant(sc, idx, s, endings[s.ended])
            add(text_slot_id("ending", s.ended), vi, s.knowledge)
            continue
        for it in rep.menus[k]:
            vi = select_variant(sc, idx, s, labels[it.action])
            add(text_slot_id("label", it.action), vi, s.knowledge)
        for oid in active_overlays(sc, idx, s):
            add(text_slot_id("overlay", oid), 0, s.knowledge)
    got = _usage(f1)
    for (slot, vi), (cnt, m) in exp.items():
        assert got[(slot, vi)][0] == cnt, slot
        assert got[(slot, vi)][1] == _decode(idx, m), slot
        assert got[(slot, vi)][2] is False, slot


def test_text_usage_outcomes_and_events_match_independent_count(f1: F1) -> None:
    got = _usage(f1)
    for (slot, vi), (ks, after) in f1.rep.outcome_use.items():
        cnt, mk, over = got[(slot, vi)]
        assert cnt == len(ks), slot
        assert mk == _decode(f1.idx, after), slot
        assert over is False


def test_text_usage_display_outcomes_match_independent_count(f1: F1) -> None:
    """纯展示行为的结果文本：对每个非终止状态，行为在菜单且可选时按该状态选变体，独立重算。"""
    sc, idx, rep = f1.sc, f1.idx, f1.rep
    disp = {a.id: a.outcomes[0][1].text for s in sc.scenes for a in s.actions if is_display(a)}
    assert disp
    exp: dict[tuple[str, int], list[int]] = {}
    for k, items in rep.menus.items():
        s = rep.states[k]
        for it in items:
            if it.action not in disp or not it.enabled:
                continue
            vi = select_variant(sc, idx, s, disp[it.action])
            slot = f"{it.action}/outcome/success/text"
            u = exp.setdefault((slot, vi), [0, -1])
            u[0] += 1
            u[1] &= s.knowledge
    assert exp
    got = _usage(f1)
    for (slot, vi), (cnt, m) in exp.items():
        assert got[(slot, vi)] == (cnt, _decode(idx, m), False), slot


def test_scene_text_overapprox(f1: F1) -> None:
    sc, idx, rep = f1.sc, f1.idx, f1.rep
    got = _usage(f1)
    # 独立计算：所有 entered_new_scene 转移的非终止目标；first_visit 与 revisit 都计入（过近似）。
    targets: set[LogicalKey] = set()
    for k, es in rep.edges.items():
        for e in es:
            t = rep.states[e.target]
            # entered_new_scene ⇔ scene_after ≠ scene_before（进入或离开打断都算）
            if t.ended is None and t.scene != rep.states[k].scene:
                targets.add(e.target)
    scenes = {s.id: s for s in sc.scenes}
    exp: dict[tuple[str, int], int] = {}
    for tk in targets:
        t = rep.states[tk]
        sc_ = scenes[t.scene]
        for kind, vs in (("first_visit", sc_.text.first_visit), ("revisit", sc_.text.revisit)):
            vi = select_variant(sc, idx, t, vs)
            slot = text_slot_id(kind, sc_.id)  # type: ignore[arg-type]
            exp[(slot, vi)] = exp.get((slot, vi), 0) + 1
    s0 = rep.states[f1.analysis.entry_keys[0][1]]
    start = scenes[s0.scene]
    key0 = (
        text_slot_id("first_visit", start.id),
        select_variant(sc, idx, s0, start.text.first_visit),
    )
    exp[key0] = exp.get(key0, 0) + 1  # s0 的首访文本（起始场景无前驱，不过近似；F1 中它也可被重进）
    for k, n in exp.items():
        assert got[k][0] == n, k
        assert got[k][2] is True, k


def test_text_usage_fixed_points(f1: F1) -> None:
    got = _usage(f1)
    # 起始场景 first_visit 至少含 s0；revisit 比 first_visit 少 s0 一个
    assert got[("SC_platform/first_visit", 0)][0] == got[("SC_platform/revisit", 0)][0] + 1
    # 结果文本的知识：授予知识的行为，其交集含授予的知识
    assert "KN_platform__wet_soles" in got[("AC_platform__count_shoes/outcome/success/text", 0)][1]
    assert got[("AC_platform__count_shoes/outcome/failure/text", 0)][1] == frozenset()
    # 终局抉择点：真结局 / 幸存结局各 1493 个终止状态
    assert got[("ED_true_name/text", 0)][0] == got[("ED_survive_dawn/text", 0)][0]
    # 纯展示行为：label 与结果文本都有条目（结果文本按菜单单独统计，见下一个测试）
    assert ("AC_archive__look_portrait/label", 0) in got
    assert ("AC_archive__look_portrait/outcome/success/text", 0) in got
    # 多变体 label：两个变体都被选中过，且总数 = 该行为出现在菜单的状态数
    n_menu = sum(
        1
        for m in f1.rep.menus.values()
        if any(i.action == "AC_well__call_stationmaster" for i in m)
    )
    assert (
        got[("AC_well__call_stationmaster/label", 0)][0]
        + got[("AC_well__call_stationmaster/label", 1)][0]
        == n_menu
    )


# ---------------------------------------------------------------- 途径


def test_path_usage_f1(f1: F1) -> None:
    pu = [(p.knowledge, p.src, p.effective) for p in f1.analysis.path_usage]
    # 顺序：场景声明顺序 → 行为声明顺序 → 事件；src 内按 K 首次出现顺序
    assert pu == [
        ("KN_ledger_names", "AC_platform__read_board", True),
        ("KN_missing_count", "AC_platform__count_shoes", True),
        ("KN_platform__wet_soles", "AC_platform__count_shoes", True),
        ("KN_ledger_names", "AC_archive__read_ledger", True),
        ("KN_well_rope", "AC_archive__find_receipt", True),
        ("KN_well_rope", "AC_well__measure_rope", True),
        ("KN_missing_count", "AC_whisper__listen", True),
    ]


# ---------------------------------------------------------------- 途径有效性（小剧本）


def test_path_usage_ineffective_and_event_paths() -> None:
    """B 只在已持有 KN_a 时可见，它授予的 KN_a 永远不是新知识 → 无效；事件途径按事件前知识判定。

    A（耗 1）授予 KN_a；B（耗 1，visible_when has KN_a）授予 KN_a；
    C（耗 1）授予 KN_b；条件事件 EV_x（when has KN_b，once）授予 KN_b：C 之后才满足 when，
    此时 KN_b 已持有 → EV_x 的途径无效；事件 EV_y（when has KN_a，once）授予 KN_b：
    在只做 A 后触发，此前没有 KN_b → 有效。
    """
    d = h.mk(
        {
            "SC_a": [
                h.action("AC_a__a", effects=[h.e_grant("KN_a")]),
                h.action("AC_a__b", effects=[h.e_grant("KN_a")], visible=h.c_has("KN_a")),
                h.action("AC_a__c", effects=[h.e_grant("KN_b")]),
            ]
        },
        ticks=3,
        events=[
            _cond_event("EV_x", h.c_has("KN_b"), [h.e_grant("KN_b")]),
            _cond_event("EV_y", h.c_has("KN_a"), [h.e_grant("KN_b")]),
        ],
    )
    g = h.run_search(d)
    got = {(p.src, p.knowledge): p.effective for p in g.path_usage}
    assert got == {
        ("AC_a__a", "KN_a"): True,
        ("AC_a__b", "KN_a"): False,
        ("AC_a__c", "KN_b"): True,
        ("EV_x", "KN_b"): False,
        ("EV_y", "KN_b"): True,
    }
    # 顺序：行为按声明顺序，事件在后
    assert [p.src for p in g.path_usage] == ["AC_a__a", "AC_a__b", "AC_a__c", "EV_x", "EV_y"]


def _cond_event(eid: str, when: h.D, effects: list[h.D]) -> h.D:
    return {
        "id": eid,
        "kind": "conditional",
        "when": when,
        "trigger_mode": "once",
        "effects": effects,
        "cost_tags": [],
        "disposition_tags": [],
        "is_doom_omen": False,
        "narration_seed": "种子",
        "text": h.variants("事件。"),
    }
