"""在同一份三幕样本的结构态与全文态上验证修复和重验。"""

from pathlib import Path

import pytest

from aimud.archetypes import InvestigationPlugin
from aimud.contracts import issues as codes
from aimud.contracts.conditions import CondAll, CondFlag, CondTrue
from aimud.contracts.config import ACTS_TEST_SCALE
from aimud.contracts.effects import ExitInterrupt
from aimud.contracts.enums import Outcome, Repeat
from aimud.contracts.issues import Issue, TraceStep
from aimud.contracts.meta import Catalog
from aimud.contracts.patch import AddAction, ReplaceCondition, SetField
from aimud.contracts.pipeline import (
    DraftAction,
    StructuralScenario,
    materialize_structural_preview,
    strip_texts,
)
from aimud.contracts.scenario import Action, Scenario
from aimud.repair.deterministic import deterministic_fix
from aimud.repair.patcher import apply_patch_set
from aimud.validator.static import static_checks

DATA = Path(__file__).parents[2] / "fixtures/acts"
CATALOG = Catalog.model_validate_json((DATA / "catalog.json").read_bytes())


@pytest.fixture(params=["full", "draft"])
def target(request):
    sc = Scenario.model_validate_json((DATA / "positive_3acts.json").read_bytes())
    return strip_texts(sc) if request.param == "draft" else sc


def reported(code, *refs, trace=None):
    return Issue(code=code, refs=list(refs), layer="V4", severity="error", trace=trace, message="")


def scene(sc, key):
    return next(s for s in sc.scenes if s.id == key)


def action(sc, key):
    return next(a for s in sc.scenes for a in s.actions if a.id == key)


def issues_for(target, code):
    sc = (
        materialize_structural_preview(target) if isinstance(target, StructuralScenario) else target
    )
    checks = static_checks(sc, ACTS_TEST_SCALE, CATALOG)
    checks.extend(InvestigationPlugin(ACTS_TEST_SCALE).static_checks(sc))
    return [issue for issue in checks if issue.code == code]


def apply(target, issues, scope):
    before = target.model_dump_json()
    patches = deterministic_fix(target, issues)
    assert patches is not None and patches.scope == scope and patches.mode == "structural"
    assert deterministic_fix(target, [*issues, *issues]) == patches
    fixed, changes = apply_patch_set(target, patches)
    assert changes and type(fixed) is type(target)
    assert target.model_dump_json() == before
    assert deterministic_fix(fixed, issues) is None
    return fixed, patches.ops


def test_final_two_ticks(target):
    for i, event in enumerate(target.events):
        if event.id in {"EV_c1", "EV_c2"}:
            target.events[i] = event.model_copy(update={"is_doom_omen": False})
    errors = issues_for(target, codes.E_TIMEOUT_OMEN_MISSING)
    assert len(errors) == 2
    fixed, ops = apply(target, errors, "global")
    assert [op.target for op in ops] == ["EV_c1", "EV_c2"]
    assert not issues_for(fixed, codes.E_TIMEOUT_OMEN_MISSING)
    assert deterministic_fix(target, [reported(codes.E_TIMEOUT_OMEN_MISSING, "AT_c")]).ops == ops


def test_omen_uses_failure_branch_from_trace(target):
    aid = "AC_c__mark"
    trace = [
        TraceStep(action="AC_a__inspect", answers=()),
        TraceStep(action=aid, answers=((f"check:{aid}", Outcome.failure),)),
    ]
    error = reported(codes.E_DOOM_UNCONTROLLED, aid, trace=trace)
    fixed, ops = apply(target, [error], "SC_c")
    assert ops == [SetField(target=aid, field="outcomes.failure.is_doom_omen", value=True)]
    assert [b.is_doom_omen for _, b in action(fixed, aid).outcomes] == [False, True]
    assert deterministic_fix(target, [reported(codes.E_DOOM_UNCONTROLLED, aid)]) is None


def test_single_outcome_and_event_are_separate_scopes(target):
    first = reported(codes.E_DOOM_UNCONTROLLED, "AC_a__inspect")
    second = reported(codes.E_DOOM_UNCONTROLLED, "EV_edge")
    patch = deterministic_fix(target, [first, second])
    assert patch == deterministic_fix(target, [first])
    fixed, _ = apply_patch_set(target, patch)
    assert action(fixed, "AC_a__inspect").outcomes[0][1].is_doom_omen
    _, ops = apply(fixed, [second], "global")
    assert ops == [SetField(target="EV_edge", field="is_doom_omen", value=True)]


@pytest.mark.parametrize("all_missing", [True, False])
def test_visible_gate(target, all_missing):
    point = target.structure.archetype_data.choice_points[0]
    actions = scene(target, point.scene).actions
    common = CondFlag(op="flag", var="FL_bell", value=False)
    guard = CondFlag(op="flag", var=point.consume_flag, value=False)
    expected = CondAll(op="all", args=[common, guard])
    for i, a in enumerate(actions):
        if a.id in {c.action for c in point.candidates}:
            missing = all_missing or a.id == point.candidates[0].action
            actions[i] = a.model_copy(update={"visible_when": common if missing else expected})
    errors = issues_for(target, codes.E_CP_UNIFORM)
    assert errors
    fixed, ops = apply(target, errors, point.scene)
    assert len(ops) == (3 if all_missing else 1)
    assert all(isinstance(op, ReplaceCondition) and op.condition == expected for op in ops)
    assert not issues_for(fixed, codes.E_CP_UNIFORM)


def test_conflicting_candidate_gates_require_review(target):
    actions = scene(target, "SC_a").actions
    actions[1] = actions[1].model_copy(
        update={"visible_when": CondFlag(op="flag", var="FL_bell", value=True)}
    )
    errors = issues_for(target, codes.E_CP_UNIFORM)
    assert errors and deterministic_fix(target, errors) is None


@pytest.mark.parametrize(
    ("sid", "code", "taken"),
    [
        ("SC_trap", codes.E_NO_ALWAYS_ACTION, "AC_trap__wait"),
        ("SC_i", codes.E_INTERRUPT_NO_EXIT, "AC_i__exit"),
    ],
)
def test_fallback_does_not_collide(target, sid, code, taken):
    actions = scene(target, sid).actions
    actions[:] = [action(target, taken).model_copy(update={"repeat": Repeat.once})]
    errors = issues_for(target, code)
    assert errors
    fixed, (op,) = apply(target, errors, sid)
    assert isinstance(op, AddAction)
    a = op.action
    assert a.id != taken and isinstance(
        a, DraftAction if isinstance(target, StructuralScenario) else Action
    )
    assert isinstance(a.visible_when, CondTrue) and a.enabled_when is None
    assert a.time_cost == 1 and a.repeat == Repeat.repeatable
    assert a.outcomes[0][1].effects == (
        [ExitInterrupt(type="exit_interrupt")] if sid == "SC_i" else []
    )
    assert not issues_for(fixed, code)


@pytest.mark.parametrize(
    ("index", "bad", "code", "cost"),
    [(0, 1, codes.E_DISPLAY_DEF, 0), (1, 0, codes.E_DISPLAY_DEF, 1), (1, 9, codes.E_TIME_COST, 6)],
)
def test_repair_time_cost(target, index, bad, code, cost):
    actions = scene(target, "SC_b").actions
    actions[index] = actions[index].model_copy(update={"time_cost": bad})
    aid = actions[index].id
    fixed, ops = apply(target, [reported(code, aid)], "SC_b")
    assert ops == [SetField(target=aid, field="time_cost", value=cost)]
    assert action(fixed, "AC_c__wait").time_cost == 1
    assert not issues_for(fixed, codes.E_TIME_COST)


def test_no_applicable_changes(target):
    assert deterministic_fix(target, []) is None
    assert (
        deterministic_fix(
            target,
            [
                reported(codes.E_NO_ALWAYS_ACTION, "SC_a"),
                reported(codes.E_INTERRUPT_NO_EXIT, "SC_i"),
                reported(codes.E_CP_UNIFORM, "CP_mid"),
                reported(codes.E_DEAD_SCENE, "SC_b"),
                reported(codes.E_TIMEOUT_OMEN_MISSING, "EV_missing"),
                reported(codes.E_DISPLAY_DEF, "AC_b__display"),
            ],
        )
        is None
    )
