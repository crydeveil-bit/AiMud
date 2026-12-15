"""布局变异只迁移完整行为。搜索失败应消耗新解，不能耗在重复摘要上。"""

from collections import Counter
from copy import deepcopy
from dataclasses import replace
from random import Random

import pytest

from aimud.compiler.common import GateError
from aimud.compiler.planner import engine
from aimud.compiler.planner.layout import Layout, _aux, _detours, _relocate, _shared_switches
from aimud.compiler.planner.program import _blocks, _reach, decompose
from aimud.contracts import issues
from aimud.contracts.pipeline import content_digest
from aimud.seeder import sample_seed_card

from .test_engine import CAT, inputs


def test_sampling_does_not_starve_last_family_at_32():
    sc, req = inputs(1)
    cap = engine.capacity_options(req.spec, sample_seed_card(req.spec).content, CAT, acts=1)[0]
    families = ["linear", "ring", "open", "layered", "hub_spoke"]
    options = [replace(cap, family=f) for f in families]
    proposed = engine.proposals(req, options)
    assert len(proposed) == 32 and set(families) == {p.family for p in proposed}
    assert sorted(Counter(p.family for p in proposed).values()) == [6, 6, 6, 7, 7]
    ranked = engine._rank(decompose(sc)[0], proposed, options, req)
    assert [p.family for p in ranked[:5]] == families


def test_rejected_and_duplicate_do_not_consume_a_fresh_preview(monkeypatch):
    sc, req = inputs(1)
    program, _ = decompose(sc)
    options = engine.capacity_options(req.spec, sample_seed_card(req.spec).content, CAT, acts=1)
    first = engine._rank(program, engine.proposals(req, options), options, req)[0]
    fresh = engine.build(program, req, first)
    old = fresh.model_copy(update={"meta": fresh.meta.model_copy(update={"id": "rejected"})})
    digest = content_digest(old)
    proposals = iter([old, old, fresh])
    monkeypatch.setattr(engine, "build", lambda *args: next(proposals))
    result = engine.plan(sc, req, CAT, rejected={digest: "menu"}, attempts=1)
    assert result.passed and len(result.attempts) == 1
    assert result.skipped == [(digest, "menu"), (digest, "repeat")]
    assert result.attempts[0].digest == content_digest(fresh)


def test_repeated_static_proposals_exhaust_only_the_bounded_pool(monkeypatch):
    sc, req = inputs(1)
    monkeypatch.setattr(engine, "build", lambda *args: sc)
    result = engine.plan(sc, req, CAT, rejected={content_digest(sc): "clock"})
    assert not result.attempts and not result.passed and result.stop == "search_exhausted"
    assert len(result.skipped) == result.static_count <= 32


def test_three_failures_use_three_families(monkeypatch):
    sc, req = inputs(1)

    def fail(*args):
        raise GateError(issues.E_NO_MENU_PLAN, "反例")

    monkeypatch.setattr(engine, "verify_preview", fail)
    result = engine.plan(sc, req, CAT)
    assert result.stop == "search_exhausted"
    assert len({row.layout.family for row in result.attempts}) == 3


def _simple_action(name, *effects):
    return dict(
        id=name,
        label=[dict(seed=name)],
        time_cost=1,
        repeat="repeatable",
        check=None,
        visible_when=dict(op="true"),
        enabled_when=None,
        xp_key=None,
        outcomes=[
            [
                "success",
                dict(
                    effects=list(effects),
                    cost_tags=[],
                    disposition_tags=[],
                    narration_seed="无关叙事",
                    text=[dict(seed="结果")],
                ),
            ]
        ],
        tags=["wait"],
    )


def _scene(name, *actions):
    return dict(
        id=name,
        act="AT_0",
        kind="normal",
        actions=list(actions),
        text=dict(first_visit=[dict(seed=name)]),
    )


@pytest.mark.parametrize(
    "local", [None, dict(op="has", k="KN_a__local"), dict(op="at_scene", scene="SC_a")]
)
def test_relocate_moves_whole_action_or_refuses_scene_local_references(local):
    grant = _simple_action("AC_a__inspect", dict(type="grant_knowledge"))
    grant.update(
        repeat="once",
        time_cost=2,
        xp_key="discover",
        tags=["investigate"],
        enabled_when=dict(op="not", arg=local or dict(op="flag", var="FL_lock", value=True)),
    )
    grant["outcomes"][0][1]["cost_tags"] = [dict(var="CS_fade", intensity="mid")]
    wait = _simple_action("AC_b__wait")
    before, spare = deepcopy(grant), deepcopy(wait)
    body = dict(
        scenes=[_scene("SC_a", grant), _scene("SC_b", wait)], structure=dict(acts=[dict(id="AT_0")])
    )
    _relocate(body, Random(7), 1)
    if local:
        assert grant == before and wait == spare
    else:
        assert wait == before | {"id": spare["id"]}
        assert grant == spare | {"id": before["id"]}


def test_progress_writes_are_not_empty_slots_or_movable_spines():
    sc, _ = inputs(1)
    body = decompose(sc)[0].body
    assert _shared_switches(body) == {"PG_lamp"}
    switch = _simple_action("AC_a__light", dict(type="set_progress", var="PG_lamp", value=1))
    assert not _aux(switch)
    body["structure"]["progress_spines"] = ["PG_lamp"]
    assert not _shared_switches(body)


@pytest.mark.parametrize("family", ["linear", "ring", "layered", "hub_spoke", "open"])
def test_detours_preserve_exclusive_cycles_and_self_loops(family):
    edges = {"a": "ab", "b": "ac", "x": "xy", "y": "xc", "c": "d", "d": "e", "e": "c"}
    scenes = [
        _scene(
            src,
            *[_simple_action(src + dst, dict(type="move_to", scene=dst)) for dst in exits],
            _simple_action(src + "wait"),
        )
        for src, exits in edges.items()
    ]
    _detours(scenes, Layout(family, False, 1, 10), Random(2))
    after = {s["id"]: [e["scene"] for _, _, b in _blocks(s) for e in b["effects"]] for s in scenes}
    assert sum(map(len, after.values())) > sum(map(len, edges.values()))
    for src in edges:
        assert set(_reach(after, src)) == set(_reach(edges, src))


def test_planning_keeps_explicit_choice_guards_for_m2():
    sc, req = inputs(1)
    program, _ = decompose(sc)
    cp = sc.structure.archetype_data.choice_points[0]
    choice = cp.candidates[0].action
    guard = {"op": "has", "k": "KN_mark"}
    action = next(a for s in program.body["scenes"] for a in s["actions"] if a["id"] == choice)
    action["enabled_when"] = guard
    draft = engine.build(program, req, Layout("ring", False, 1, 1))
    result = next(a for s in draft.scenes for a in s.actions if a.id == choice)
    assert result.enabled_when.model_dump(mode="json") == guard
