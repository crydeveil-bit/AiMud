"""C0-v2 §10 第 1–5、7–9 项。逐参照状态核对，不依赖两图的内部编号或发现序。"""

from collections import Counter, defaultdict
from dataclasses import replace

import fixture_data as f
import pytest
from parity_support import Projection, walk

from aimud.contracts import issues
from aimud.contracts.config import ACTS_TEST_SCALE
from aimud.contracts.enums import Outcome
from aimud.contracts.scenario import Scenario, is_display
from aimud.contracts.state import (
    build_index,
    get_export_bank,
    get_item,
    logical_key,
    seen_knowledge_set,
)
from aimud.contracts.text import text_slot_id
from aimud.interpreter import (
    active_overlays,
    initial_state,
    menu,
    render_opening,
    render_turn,
    resolve_text,
    select_variant,
    successors,
)
from aimud.sim.policies import evacuation
from aimud.validator import InvestigationPlugin, check_menu_plan, export_proof_details, validate


def _validate(sc, projection):
    plugin = InvestigationPlugin(ACTS_TEST_SCALE)
    report, view = validate(
        sc, ACTS_TEST_SCALE, f.METRICS, plugin, f.catalog(), _projection=projection
    )
    assert view is not None, report.issues
    return report, view


@pytest.fixture(scope="module")
def graphs():
    sc = f.scenario()
    idx = build_index(sc)
    ref_report, ref = _validate(sc, False)
    report, proj = _validate(sc, True)
    assert ref_report.passed and report.passed, (ref_report.issues, report.issues)
    return sc, idx, Projection(sc, idx), ref, proj


def test_01_and_08_coverage_and_source_union(graphs):
    _, _, pi, ref, proj = graphs
    origins = defaultdict(set)
    for h in ref.keys():  # noqa: SIM118
        origins[pi.key(ref.state(h))].update(ref.sources(h))
    assert origins.keys() == set(proj.keys())
    assert ref.state_count > proj.state_count
    assert len(ref.entry_keys) == len(proj.entry_keys) == 2
    assert [(ctx, pi.key(ref.state(h))) for ctx, h in ref.entry_keys] == list(proj.entry_keys)
    for k, sources in origins.items():
        assert proj.sources(k) == sources
        assert proj.in_baseline(k) == (proj.entry_keys[0][0] in sources)


def test_04_properties_and_per_entry_doom(graphs):
    _, _, pi, ref, proj = graphs
    lhs, rhs = map(export_proof_details, (ref, proj))
    for h in ref.keys():  # noqa: SIM118
        k = pi.key(ref.state(h))
        assert (h in lhs.safe_win) == (k in rhs.safe_win)
        assert (h in lhs.doomed) == (k in rhs.doomed)
        assert (lhs.luck[h], lhs.maxturns[h]) == (rhs.luck[k], rhs.maxturns[k])
        assert ref.dist_true(h) == proj.dist_true(k)
        assert ref.dist_safe(h) == proj.dist_safe(k)
        assert ref.reach_scenes(h) == proj.reach_scenes(k)
        assert ref.reach_events(h) == proj.reach_events(k)
    # 多条历史可以折到同一键；同开局同边的分类也必须一致，不能后写覆盖。
    translated = {}
    for (h, action, answers, ctx), kind in lhs.doom_transitions.items():
        assert ctx in ref.sources(h)
        edge = pi.key(ref.state(h)), action, answers, ctx
        assert translated.setdefault(edge, kind) == kind
    assert translated == rhs.doom_transitions
    assert set(translated.values()) == {"timeout", "structural"}


def test_09_distances_paths_metrics_evacuation_menu_and_choice(graphs):
    sc, idx, pi, ref, proj = graphs
    w_ref, w_proj = evacuation(sc, ref), evacuation(sc, proj)
    for h in ref.keys():  # noqa: SIM118
        k = pi.key(ref.state(h))
        assert ref.dist_act_true(h) == proj.dist_act_true(k)
        assert (h in w_ref) == (k in w_proj)
        assert w_ref.get(h) == w_proj.get(k)
    assert ref.path_usage == proj.path_usage
    for name in ("clock_pressure", "timeout_silent_turns"):
        assert ref.exact_metrics[name] == proj.exact_metrics[name]
    assert check_menu_plan(sc, idx, ref) == check_menu_plan(sc, idx, proj) == []
    plugin = InvestigationPlugin(ACTS_TEST_SCALE)

    def decisions(view):
        return [
            (i.code, i.refs)
            for i in plugin.graph_checks(sc, idx, view)
            if i.code
            in {
                issues.E_CP_UNINFERABLE,
                issues.E_CP_MID_NO_EFFECT,
                issues.E_CP_CROSS_ACT,
                issues.E_CP_FINAL_NO_EFFECT,
                issues.E_CP_FINAL_BYPASS,
            }
        ]

    assert decisions(ref) == decisions(proj) == []


class _Samples:
    """C5 按投影后的状态引用和转移引用去重。先裁剪每份样本，再取交集。"""

    def __init__(self, sc, idx, pi):
        self.sc, self.idx, self.pi = sc, idx, pi
        self.scenes = {s.id: s for s in sc.scenes}
        self.endings = {e.id: e for e in sc.endings}
        self.actions = {a.id: a for s in sc.scenes for a in s.actions}
        self.refs = {}
        self.arrived = set()

    def hit(self, where, slot, index, knowledge, over=False):
        key = where, slot, index
        prev = self.refs.setdefault(key, (knowledge, over))
        assert prev == (knowledge, over), key

    def state(self, s, k, items):
        sc, idx = self.sc, self.idx
        known = self.pi.clip(s, s.knowledge)

        def sample(name, variants, over=False):
            self.hit(k, name, select_variant(sc, idx, s, variants), known, over)

        if s.ended:
            sample(text_slot_id("ending", s.ended), self.endings[s.ended].text)
            return
        scene = self.scenes[s.scene]
        if k in self.arrived or (s.step == 0 and s.scene == sc.structure.start_scene):
            sample(text_slot_id("first_visit", scene.id), scene.text.first_visit, k in self.arrived)
        if k in self.arrived:
            sample(text_slot_id("revisit", scene.id), scene.text.revisit, True)
        for overlay in active_overlays(sc, idx, s):
            self.hit(k, overlay, 0, known)
        for item in items:
            a = self.actions[item.action]
            sample(text_slot_id("label", a.id), a.label)
            if item.enabled and is_display(a):
                sample(text_slot_id("outcome", a.id, Outcome.success), a.outcomes[0][1].text)

    def transition(self, s, k, result, target):
        log = result.log
        if log.entered_new_scene and log.ended is None:
            self.arrived.add(target)
        for ref, mask in zip(
            log.rendered, [log.knowledge_after_action, *log.event_knowledge_after], strict=True
        ):
            self.hit((k, log.action, log.trace), ref.slot, ref.variant_index, self.pi.clip(s, mask))

    def reduce(self):
        counts = Counter()
        minima = {}
        for (_, slot, index), (known, over) in self.refs.items():
            key = slot, index
            counts[key] += 1
            old, approx = minima.get(key, (known, False))
            minima[key] = old & known, approx or over
        return counts, minima


def _shown(sc, refs):
    return [(r.slot, r.variant_index, resolve_text(sc, r)) for r in refs]


def _totals(idx, s):
    return tuple(
        get_item(idx, s, key) + get_export_bank(idx, s, key) for key in idx.exportable_item_ids
    )


def test_02_03_05_all_menus_branches_logs_text_and_local_invariants(graphs):
    sc, idx, pi, ref, proj = graphs
    left, right = _Samples(sc, idx, pi), _Samples(sc, idx, pi)
    # 保留真实路径代表。Analysis.state 的四个显示字段没有定义，不能用它渲染。
    paths = {}
    for ctx, h in ref.entry_keys:
        a, b = initial_state(sc, idx, ctx), initial_state(sc, idx, ctx)
        assert logical_key(a) == h and pi.key(a) == logical_key(b)
        assert _shown(sc, render_opening(sc, idx, a)) == _shown(sc, render_opening(sc, idx, b))
        paths[h] = a, b
    for h in ref.keys():  # noqa: SIM118
        a, b = paths.pop(h)
        k = logical_key(b)
        assert logical_key(a) == h and pi.key(a) == k
        assert ref.menu(h) == tuple(menu(sc, idx, a)) == proj.menu(k) == tuple(menu(sc, idx, b))
        # 所有入边均来自更低拓扑层，至此才能决定是否要取重访样本。
        left.state(a, k, ref.menu(h))
        right.state(b, k, proj.menu(k))
        projected_edges = iter(proj.edges(k))
        ref_edges = iter(ref.edges(h))
        for item in ref.menu(h):
            if not item.enabled:
                continue
            action = item.action
            display = is_display(left.actions[action])
            lhs = successors(sc, idx, a, action, _projection=False)
            rhs = successors(sc, idx, b, action, _projection=True)
            for x, y in zip(lhs, rhs, strict=True):
                assert x.trace == y.trace
                if not display:
                    e, d = next(ref_edges), next(projected_edges)
                    assert (e.action, e.trace) == (d.action, d.trace) == (action, x.trace)
                    assert replace(e, target=d.target) == d
                if x.fault or y.fault:
                    assert x.fault and y.fault and not display
                    assert x.fault.code == y.fault.code == d.fault
                    continue
                u, v = x.result, y.result
                assert u is not None and v is not None
                t = logical_key(v.state)
                assert pi.key(u.state) == t
                assert u.log.rendered == v.log.rendered
                assert _shown(sc, render_turn(sc, idx, a, u)) == _shown(
                    sc, render_turn(sc, idx, b, v)
                )
                assert u.state.visited == v.state.visited
                assert u.state.hook_spent == v.state.hook_spent
                assert u.log.knowledge_granted == v.log.knowledge_granted
                assert seen_knowledge_set(idx, u.state) == seen_knowledge_set(idx, v.state)
                assert _totals(idx, u.state) == _totals(idx, v.state)
                if display:
                    assert u.state == a and v.state == b
                else:
                    assert e.target == logical_key(u.state) and d.target == t
                    paths.setdefault(e.target, (u.state, v.state))
                    left.transition(a, k, u, t)
                    right.transition(b, k, v, t)
        assert next(ref_edges, None) is next(projected_edges, None) is None
    assert not paths and left.refs == right.refs
    counts, minima = left.reduce()
    assert counts == {(u.slot, u.variant_index): u.state_count for u in proj.text_usage}
    for view in (ref, proj):
        assert minima == {
            (u.slot, u.variant_index): (u.min_knowledge, u.first_visit_overapprox)
            for u in view.text_usage
        }


def test_07_fault_witnesses_cross_replay_after_act_change():
    data = f.data()
    action = f.action(data, "AC_b__collect")
    # 成功分支保持不变，失败分支在下一幕令物品数量下溢。
    data["qualities"]["items"].append(
        dict(id="IT_empty", name="空匣", act="AT_b", initial=0, max=1, note="故障见证")
    )
    action["check"] = dict(tag="RQ_perception", risk="mid", outcomes_allowed=["success", "failure"])
    action["outcomes"].append(
        [
            "failure",
            dict(
                effects=[dict(type="take_item", var="IT_empty", count=1)],
                text=[{"text": "空。"}],
                narration_seed="空",
            ),
        ]
    )
    sc = Scenario.model_validate(data)
    idx = build_index(sc)
    graphs = {}
    for projection in (True, False):
        report, graphs[projection] = _validate(sc, projection)
        faults = [err for err in report.issues if err.code == issues.E_FAULT_REACHABLE]
        assert faults
        for err in faults:
            assert err.trace and len(err.trace) > 1
            path = walk(sc, idx, err.trace, projection=not projection)
            assert any(b.result.log.act_advanced for b in path[:-1])
            assert path[-1].fault.code == issues.F_ITEM_RANGE
            assert path[-1].trace == ((f"check:{action['id']}", Outcome.failure),)
            assert issues.F_ITEM_RANGE in err.message

    # 除两条独立的报告见证外，逐状态核对全部故障叶与普通叶。
    ref, proj = graphs[False], graphs[True]
    pi = Projection(sc, idx)
    for h in ref.keys():  # noqa: SIM118
        k = pi.key(ref.state(h))
        for x, y in zip(ref.edges(h), proj.edges(k), strict=True):
            target = None if x.target is None else pi.key(ref.state(x.target))
            assert replace(x, target=target) == y
