"""有向入口、可选打断、G4 供证与原 G5.5 顺序的离线往返。"""

from pathlib import Path

import pytest

from aimud.compiler import GateError
from aimud.compiler.g3_skeleton import bind_topology, build_topology_skeleton
from aimud.compiler.planner.fixtures import four_acts
from aimud.compiler.planner.lowering import capture, lower, materialize, verify
from aimud.contracts import issues
from aimud.contracts.config import MEDIUM_SCALE, SMALL_SCALE
from aimud.contracts.effects import AdvanceAct, GrantKnowledge
from aimud.contracts.enums import SceneKind
from aimud.contracts.pipeline import (
    ExitSpec,
    GenSpec,
    StructuralScenario,
    content_digest,
    strip_texts,
)
from aimud.contracts.scenario import Scenario
from aimud.seeder import sample_seed_card

ROOT = Path(__file__).parents[2] / "fixtures"
SPEC = GenSpec.model_validate(dict(scale="small", seed=1, difficulty="D2", catalog_version="v1"))


def draft(acts):
    if acts == 1:
        return StructuralScenario.model_validate_json(
            (ROOT / "compiler_v2/postoffice.structural.json").read_bytes()
        )
    medium = Scenario.model_validate_json((ROOT / "handwritten_medium/scenario.json").read_bytes())
    return strip_texts(four_acts(medium) if acts == 4 else medium)


@pytest.mark.parametrize("acts", [1, 3, 4])
def test_exact_round_trip_and_order(acts):
    sc = draft(acts)
    before = content_digest(sc)
    result = lower(sc)
    assert result.layer == "G5.5" and result.model_id is None
    assert result.content == sc and before == result.content_hash == content_digest(sc)
    assert len(result.parents) == len(sc.scenes) + 5
    assert result.content.meta == sc.meta
    assert lower(sc) == result
    verify(result.content, capture(sc))
    assert "bindings" not in result.content.model_dump()
    for seed in (0, 7, 29):
        ordered = sc.model_copy(
            deep=True, update={"meta": sc.meta.model_copy(update={"seed": seed})}
        )
        for scene in ordered.scenes:
            scene.actions.reverse()
        assert lower(ordered).content == ordered


@pytest.mark.parametrize("acts", [3, 4])
def test_branch_entries_and_optional_interrupt(acts):
    stages = materialize(draft(acts))
    contracts = stages.graph.contracts
    assert len(contracts) == 30 and all(c.kind == SceneKind.normal for c in contracts)
    window = next(c for c in contracts if c.scene == "SC_window")
    assert {(e.advances_act, e.target_scene) for e in window.exits if e.advances_act} == {
        ("AT_darkroom", "SC_returns"),
        ("AT_darkroom", "SC_red"),
    }
    assert not any(
        e.target_scene == "SC_returns" and e.advances_act is None
        for c in contracts
        for e in c.exits
    )
    if acts == 4:
        assert {
            e.target_scene
            for c in contracts
            if c.act == "AT_hall"
            for e in c.exits
            if e.advances_act
        } == {"SC_coats", "SC_register"}
        assert not any(c.choice_points for c in contracts if c.act == "AT_hall")


@pytest.mark.parametrize("interrupts", [set(), {"AT_hall"}])
def test_build_directed_skeleton(interrupts):
    macro = materialize(draft(1)).macro
    card = sample_seed_card(SPEC).content
    graph = build_topology_skeleton(
        SPEC.seed, card, macro, SMALL_SCALE, directed=True, interrupt_acts=interrupts
    )
    assert sum(c.kind == SceneKind.interrupt for c in graph.contracts) == len(interrupts)
    entry = next(iter(graph.bound_macro.entry_slot_bindings.values()))
    assert all(e.target_scene != entry for c in graph.contracts for e in c.exits)


@pytest.mark.parametrize(
    ("fault", "code"),
    [
        ("disconnected", issues.E_DEAD_SCENE),
        ("jump", issues.E_ACT_ADVANCE),
        ("crossing", issues.E_ACT_SCOPE),
        ("foreign", issues.E_ACT_ADVANCE),
        ("extra_interrupt", issues.E_STRUCTURE),
        ("unknown", issues.E_REF_MISSING),
    ],
)
def test_bad_graph(fault, code):
    stages = materialize(draft(3))
    graph = stages.graph.model_copy(deep=True)
    bindings = graph.bound_macro.entry_slot_bindings
    c = graph.contracts[0]
    if fault == "disconnected":
        c.exits.clear()
    elif fault == "jump":
        c.exits.append(ExitSpec(target_scene="SC_stage", advances_act="AT_hall"))
    elif fault == "crossing":
        c.exits.append(ExitSpec(target_scene="SC_returns"))
    elif fault == "foreign":
        bindings["SC_gate"] = "SC_red"
    elif fault == "extra_interrupt":
        for i in (1, 2):
            graph.contracts[i] = graph.contracts[i].model_copy(update={"kind": SceneKind.interrupt})
    else:
        c.exits.append(ExitSpec(target_scene="SC_nowhere"))
    with pytest.raises(GateError, match=code):
        bind_topology(stages.macro, MEDIUM_SCALE, graph.contracts, bindings)


@pytest.mark.parametrize(
    ("kind", "code", "owner"),
    [
        ("knowledge", issues.E_REDUNDANCY, "AC_gate__ticket"),
        ("window", issues.E_STRUCTURE, "AC_gate__ticket"),
        ("exit", issues.E_STRUCTURE, "CP_bag"),
        ("entry", issues.E_ACT_ADVANCE, "AT_darkroom"),
        ("candidate", issues.E_CP_CANDIDATES, "CP_bag"),
    ],
)
def test_private_binding_drift(kind, code, owner):
    sc = draft(3)
    bindings = capture(sc)
    actions = {a.id: a for s in sc.scenes for a in s.actions}
    if kind == "knowledge":
        actions["AC_gate__ticket"].outcomes[0][1].effects[0] = GrantKnowledge(
            type="grant_knowledge", k="KN_future"
        )
    elif kind == "window":
        scene = sc.scenes[0]
        scene.actions[0] = scene.actions[0].model_copy(update={"time_cost": 2})
    elif kind == "exit":
        actions["AC_window__grey"].outcomes[0][1].effects[-1] = AdvanceAct(
            type="advance_act", act="AT_darkroom", entry="SC_red"
        )
    elif kind == "entry":
        sc.structure.acts[1].entry_scenes.pop()
    else:
        sc.structure.archetype_data.choice_points[0].candidates.reverse()
    with pytest.raises(GateError, match=code) as err:
        verify(sc, bindings)
    assert owner in err.value.issues[0].refs


def test_removed_interface_and_unfulfilled_grant():
    sc = draft(4)
    sc.structure.acts[2].interface_vars.clear()
    with pytest.raises(GateError, match=issues.E_ACT_SCOPE):
        lower(sc)
    small = draft(1)
    for s in small.scenes:
        for action in s.actions:
            for _, block in action.outcomes:
                block.effects[:] = [e for e in block.effects if not isinstance(e, GrantKnowledge)]
    with pytest.raises(GateError, match=issues.E_REDUNDANCY):
        lower(small)


def test_overlay_and_label_variant_bindings():
    sc = draft(1)
    bindings = capture(sc)
    stages = materialize(sc)
    assert stages.overlay.scene_overlays == sc.overlays
    assert not stages.overlay.label_variants
    assert len(stages.expansions[0].actions[0].label) == 2
    overlay = sc.overlays[0]
    sc.overlays[0] = overlay.model_copy(update={"narration_seed": "纸上白光。"})
    verify(sc, bindings)
    sc.overlays[0] = overlay.model_copy(update={"scene": "SC_unknown"})
    with pytest.raises(GateError, match=overlay.id):
        verify(sc, bindings)
    with pytest.raises(GateError, match=issues.E_REF_MISSING):
        lower(sc)
    sc.overlays[0] = overlay
    label = sc.scenes[0].actions[0].label
    label.pop(0)
    with pytest.raises(GateError, match="AC_a0_n0__stamp"):
        verify(sc, bindings)


def test_gate_change_preserves_source_but_invalidates_deadline():
    sc = draft(3)
    bindings = capture(sc)
    assert ("AC_gate__ticket", "visible", "lt", 3) in bindings.clocks
    routes = [r for r in bindings.routes if r[0] == "CP_bag"]
    assert any(r[1] == "AC_window__grey" and r[-1] == "SC_returns" for r in routes)
    action = sc.scenes[0].actions[0]
    changed = action.visible_when.model_copy(update={"value": 2})
    sc.scenes[0].actions[0] = action.model_copy(update={"visible_when": changed})
    assert capture(sc).provisions == bindings.provisions
    with pytest.raises(GateError, match=r"clocks.*AC_gate__ticket"):
        verify(sc, bindings)


@pytest.mark.parametrize("space", ["linear", "hub_spoke", "ring", "layered", "open"])
def test_generated_multi_entry_has_independent_roots_and_forward_paths(space):
    macro = materialize(draft(3)).macro
    card = sample_seed_card(SPEC).content.model_copy(update={"spatial_structure": space})
    graph = build_topology_skeleton(SPEC.seed, card, macro, MEDIUM_SCALE, directed=True)
    names = graph.bound_macro.entry_slot_bindings
    roots = {names["SC_returns"], names["SC_red"]}
    middle = {c.scene: c for c in graph.contracts if c.act == "AT_darkroom"}
    assert all(c.kind == SceneKind.normal for c in middle.values())
    assert all(e.target_scene not in roots for c in middle.values() for e in c.exits)
    assert all(any(e.target_scene in middle for e in middle[root].exits) for root in roots)
    assert {
        e.target_scene for c in graph.contracts for e in c.exits if e.advances_act == "AT_darkroom"
    } == roots
