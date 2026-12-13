"""纯签名模块测试：字段与 C0 逐一一致、Protocol 可结构化满足、无实现逻辑。"""

import ast
import dataclasses
from pathlib import Path
from random import Random
from typing import Any, get_args

import pytest

from aimud.contracts import analysis, archetypes, interpreter_api, patch, pipeline, simulation
from aimud.contracts.enums import Archetype, Outcome
from aimud.contracts.oracle import (
    ActorState,
    CheckQuery,
    CostQuery,
    DispositionQuery,
    Oracle,
)
from aimud.contracts.simulation import Policy, RunContext, RunRecord

SRC = Path(interpreter_api.__file__).parent


def names(cls: type) -> list[str]:
    return [f.name for f in dataclasses.fields(cls)]


# ------------------------------------------------------------ 字段与 C0 一致

C0_FIELDS: dict[type, list[str]] = {
    interpreter_api.MenuItem: ["action", "enabled", "label"],
    interpreter_api.StepLog: [
        "action",
        "outcome",
        "trace",
        "tier_crossings",
        "ticks_crossed",
        "events_fired",
        "scene_before",
        "scene_after",
        "entered_new_scene",
        "ended",
        "rendered",
        "action_changed",
        "knowledge_before_action",
        "knowledge_after_action",
        "event_knowledge_before",
        "event_knowledge_after",
        "act_advanced",
        "terminated_by",
        "knowledge_granted",
        "action_granted",
        "modifiers_applied",
    ],
    interpreter_api.StepResult: ["state", "log"],
    interpreter_api.Branch: ["trace", "result", "fault"],
    analysis.Edge: [
        "action",
        "outcome",
        "trace",
        "target",
        "events_fired",
        "ended",
        "advanced",
        "terminated_by",
        "fault",
    ],
    analysis.ProofDetails: ["safe_win", "doomed", "doom_transitions", "luck", "maxturns"],
    analysis.TextUsage: [
        "slot",
        "variant_index",
        "state_count",
        "min_knowledge",
        "first_visit_overapprox",
    ],
    analysis.PathUsage: ["knowledge", "src", "effective"],
    simulation.RunContext: ["tried"],
    simulation.RunRecord: [
        "policy",
        "run_index",
        "seed",
        "logs",
        "option_counts",
        "new_knowledge",
        "ending",
        "profile",
        "entry_context",
        "scoring_knowledge",
        "final_seen_knowledge",
        "final_export_bank",
        "turn_chars",
        "guaranteed_at_entry",
        "fallback_count",
    ],
}


@pytest.mark.parametrize("cls", list(C0_FIELDS), ids=lambda c: c.__name__)
def test_dataclass_fields_match_c0(cls: type) -> None:
    assert names(cls) == C0_FIELDS[cls]


FROZEN = [
    interpreter_api.MenuItem,
    interpreter_api.StepLog,
    interpreter_api.StepResult,
    interpreter_api.Branch,
    analysis.Edge,
    analysis.ProofDetails,
    analysis.TextUsage,
    analysis.PathUsage,
    simulation.RunRecord,
]


@pytest.mark.parametrize("cls", FROZEN, ids=lambda c: c.__name__)
def test_frozen_slots(cls: type) -> None:
    assert hasattr(cls, "__slots__")
    params = cls.__dataclass_params__  # type: ignore[attr-defined]
    assert params.frozen


def test_run_context_mutable_slots_default_empty() -> None:
    assert not RunContext.__dataclass_params__.frozen  # type: ignore[attr-defined]
    assert hasattr(RunContext, "__slots__")
    a, b = RunContext(), RunContext()
    a.tried.add("AC_x__y")
    assert b.tried == set()
    assert not hasattr(a, "__dict__")


def test_menu_item_and_branch_construct() -> None:
    m = interpreter_api.MenuItem(action="AC_a__b", enabled=True, label="x")
    assert m.label == "x"
    br = interpreter_api.Branch(trace=(), result=None, fault=None)
    assert br.fault is None


# ------------------------------------------------------------ ScenarioFault / IllegalAction


def test_scenario_fault_attrs() -> None:
    f = interpreter_api.ScenarioFault("F_ORACLE_CONTRACT", "msg", ["AC_a__b"], (("check:AC", 1),))
    assert f.code == "F_ORACLE_CONTRACT"
    assert f.message == "msg"
    assert f.refs == ["AC_a__b"]
    assert isinstance(f.refs, list)
    assert f.trace == (("check:AC", 1),)
    assert isinstance(f, Exception)
    assert "F_ORACLE_CONTRACT" in str(f)


def test_scenario_fault_defaults() -> None:
    f = interpreter_api.ScenarioFault("F_X", "m")
    assert f.refs == []
    assert f.trace == ()


def test_illegal_action_is_exception() -> None:
    assert issubclass(interpreter_api.IllegalAction, Exception)
    with pytest.raises(interpreter_api.IllegalAction):
        raise interpreter_api.IllegalAction("x")


# ------------------------------------------------------------ 公开名


def test_interpreter_api_public_names() -> None:
    for n in [
        "MenuItem",
        "StepLog",
        "StepResult",
        "Branch",
        "ScenarioFault",
        "IllegalAction",
        "InitialStateFn",
        "MenuFn",
        "StepFn",
        "SuccessorsFn",
        "EvalConditionFn",
        "SelectVariantFn",
        "ActiveOverlaysFn",
        "RenderOpeningFn",
        "RenderTurnFn",
        "ResolveTextFn",
        "InterpreterModule",
        "SimulateFn",
        "SimMetricsFn",
        "ValidateFn",
    ]:
        assert hasattr(interpreter_api, n), n


def test_pipeline_patch_public_names() -> None:
    for n in [
        "LayerEnvelope",
        "GenSpec",
        "SeedCard",
        "EndingPlan",
        "TickPlan",
        "ChoicePointPlan",
        "SurvivalPlan",
        "ActPlan",
        "MacroPlan",
        "SceneBudgets",
        "G3Artifact",
        "SceneContract",
        "SceneExpansion",
        "OverlayArtifact",
        "CriticIssue",
    ]:
        assert hasattr(pipeline, n), n
    for n in [
        "SetField",
        "AddAction",
        "RemoveAction",
        "AddEvent",
        "RemoveEvent",
        "AddQuality",
        "RemoveQuality",
        "ReplaceCondition",
        "PatchOp",
        "PatchSet",
    ]:
        assert hasattr(patch, n), n
    assert hasattr(archetypes, "ArchetypePlugin")
    assert hasattr(simulation, "Policy")


# ------------------------------------------------------------ Oracle 假实现


class FakeOracle:
    def applied(self):
        return ()

    def numeric_state(self):
        return ()

    def check(self, q: CheckQuery) -> Outcome:
        return q.allowed[0]

    def cost(self, q: CostQuery) -> int:
        return 0

    def disposition(self, q: DispositionQuery) -> int:
        return 0


def test_fake_oracle_usable() -> None:
    o: Oracle = FakeOracle()
    actor = ActorState(tiers=(0,))
    assert o.check(CheckQuery("RQ_lore", "low", (Outcome.success,), actor, "AC_a__b")) == "success"  # type: ignore[arg-type]
    assert o.cost(CostQuery("CS_a", "light", actor, "AC_a__b", "CC_mind", False)) == 0  # type: ignore[arg-type]
    assert (
        o.disposition(
            DispositionQuery("DP_a", "up", "light", actor, "AC_a__b", "DC_folk", True, False)
        )
        == 0
    )  # type: ignore[arg-type]


# ------------------------------------------------------------ Policy / ArchetypePlugin 结构类型


class FakePolicy:
    name = "fake"

    def choose(
        self, sc: Any, idx: Any, s: Any, menu: list[Any], rng: Random, ctx: RunContext
    ) -> str:
        pick = rng.choice(menu).action
        ctx.tried.add(pick)
        return str(pick)


class FakePlugin:
    archetype = Archetype.investigation

    def static_checks(self, sc: Any) -> list[Any]:
        return []

    def graph_checks(self, sc: Any, idx: Any, analysis: Any) -> list[Any]:
        return []

    def informed_choice(self, sc: Any, idx: Any, s: Any, candidates: list[str]) -> str | None:
        return candidates[0] if candidates else None


def test_policy_structural() -> None:
    p: Policy = FakePolicy()
    ctx = RunContext()
    m = interpreter_api.MenuItem("AC_a__x", True, "a")
    assert p.name == "fake"
    assert p.choose(None, None, None, [m], Random(0), ctx) == "AC_a__x"  # type: ignore[arg-type]
    assert ctx.tried == {"AC_a__x"}


def test_plugin_structural() -> None:
    p: archetypes.ArchetypePlugin = FakePlugin()  # type: ignore[assignment]
    assert p.archetype == Archetype.investigation
    assert p.static_checks(None) == []  # type: ignore[arg-type]
    assert p.informed_choice(None, None, None, ["AC_a__x"]) == "AC_a__x"  # type: ignore[arg-type]
    assert p.informed_choice(None, None, None, []) is None  # type: ignore[arg-type]


def test_protocol_signature_parameters() -> None:
    import inspect

    sig = inspect.signature(archetypes.ArchetypePlugin.informed_choice)
    assert list(sig.parameters) == ["self", "sc", "idx", "s", "candidates"]
    assert list(inspect.signature(archetypes.ArchetypePlugin.graph_checks).parameters) == [
        "self",
        "sc",
        "idx",
        "analysis",
    ]
    assert list(inspect.signature(simulation.Policy.choose).parameters) == [
        "self",
        "sc",
        "idx",
        "s",
        "menu",
        "rng",
        "ctx",
    ]
    assert list(inspect.signature(interpreter_api.StepFn.__call__).parameters) == [
        "self",
        "sc",
        "idx",
        "s",
        "action",
        "oracle",
    ]
    assert list(inspect.signature(interpreter_api.SimulateFn.__call__).parameters) == [
        "self",
        "sc",
        "idx",
        "policy",
        "oracle_factory",
        "n",
        "seed",
        "analysis",
        "plugin",
        "loadout",
        "catalog",
    ]
    assert list(inspect.signature(interpreter_api.ValidateFn.__call__).parameters) == [
        "self",
        "sc",
        "scale",
        "metrics",
        "plugin",
        "catalog",
    ]


# ------------------------------------------------------------ pipeline / patch 可用


def test_layer_envelope_generic() -> None:
    e = pipeline.LayerEnvelope[list[int]](
        layer="G2",
        content=[1, 2],
        content_hash=pipeline.content_digest([1, 2]),
        parents=["a" * 64],
        prompt_version="G2/plan.v1",
        model_id="mock",
        created_at="2026-12-13T00:00:00Z",
    )
    assert e.content == [1, 2]
    assert set(get_args(pipeline.Layer)) == {f"G{i}" for i in range(8)} | {"G5.5"}
    with pytest.raises(Exception):  # noqa: B017
        e.layer = "G3"  # type: ignore[misc]


def test_critic_issue_requires_refs() -> None:
    from pydantic import ValidationError

    ok = {
        "dimension": "prose",
        "severity": "error",
        "refs": ["SC_a"],
        "message": "m",
        "suggestion": "s",
    }
    pipeline.CriticIssue.model_validate(ok)
    with pytest.raises(ValidationError):
        pipeline.CriticIssue.model_validate({**ok, "refs": []})


def test_patch_discriminated_union() -> None:
    from pydantic import ValidationError

    ps = patch.PatchSet.model_validate(
        {
            "scope": "SC_start",
            "mode": "structural",
            "ops": [
                {"op": "remove_action", "action": "AC_start__look"},
                {"op": "set_field", "target": "AC_start__look", "field": "time_cost", "value": 1},
                {
                    "op": "replace_condition",
                    "target": "AC_start__look",
                    "field": "visible_when",
                    "condition": {"op": "true"},
                },
            ],
        }
    )
    assert [type(o).__name__ for o in ps.ops] == ["RemoveAction", "SetField", "ReplaceCondition"]
    with pytest.raises(ValidationError):
        patch.PatchSet.model_validate({"mode": "structural", "scope": "global", "ops": []})
    with pytest.raises(ValidationError):
        patch.PatchSet.model_validate(
            {"scope": "SC_start", "mode": "structural", "ops": [{"op": "nope"}]}
        )
    with pytest.raises(ValidationError):
        patch.PatchSet.model_validate({"scope": "bad", "mode": "structural", "ops": ps.ops})


def test_pipeline_models_roundtrip_json() -> None:
    spec = pipeline.GenSpec.model_validate(
        {
            "scale": "small",
            "archetype": "investigation",
            "seed": 1,
            "difficulty": "D1",
            "catalog_version": "v1",
            "banned_fingerprints": ["a" * 64],
        }
    )
    assert pipeline.GenSpec.model_validate_json(spec.model_dump_json()) == spec


def test_run_record_construct() -> None:
    from aimud.contracts.entry import EntryContext
    from aimud.contracts.oracle import BASELINE_PROFILE

    r = RunRecord(
        "p",
        0,
        1,
        [],
        [],
        [],
        None,
        BASELINE_PROFILE,
        EntryContext(),
        frozenset(),
        frozenset(),
        (),
        [],
        False,
        0,
    )
    assert r.ending is None


# ------------------------------------------------------------ 纯签名文件不含实现

PURE_FILES = [
    SRC / "interpreter_api.py",
    SRC / "analysis.py",
    SRC / "simulation.py",
    SRC / "archetypes" / "__init__.py",
]


def _is_stub_body(body: list[ast.stmt]) -> bool:
    stmts = list(body)
    if (
        stmts
        and isinstance(stmts[0], ast.Expr)
        and isinstance(stmts[0].value, ast.Constant)
        and isinstance(stmts[0].value.value, str)
    ):
        stmts = stmts[1:]
    return len(stmts) == 1 and (
        isinstance(stmts[0], ast.Expr)
        and isinstance(stmts[0].value, ast.Constant)
        and stmts[0].value.value is Ellipsis
    )


def _protocol_classes(tree: ast.Module) -> list[ast.ClassDef]:
    out = []
    for n in tree.body:
        if isinstance(n, ast.ClassDef):
            for b in n.bases:
                if (isinstance(b, ast.Name) and b.id == "Protocol") or (
                    isinstance(b, ast.Attribute) and b.attr == "Protocol"
                ):
                    out.append(n)
    return out


@pytest.mark.parametrize("path", PURE_FILES, ids=lambda p: p.name)
def test_no_toplevel_function(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        assert not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef), (
            f"{path.name} 顶层不得有 def：{getattr(node, 'name', '')}"
        )


@pytest.mark.parametrize("path", PURE_FILES, ids=lambda p: p.name)
def test_protocol_methods_are_stubs(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for cls in _protocol_classes(tree):
        for node in cls.body:
            if isinstance(node, ast.FunctionDef):
                assert _is_stub_body(node.body), f"{cls.name}.{node.name} 必须只有 ..."


def test_pure_files_have_protocols() -> None:
    tree = ast.parse((SRC / "interpreter_api.py").read_text(encoding="utf-8"))
    assert len(_protocol_classes(tree)) >= 14
    tree = ast.parse((SRC / "archetypes" / "__init__.py").read_text(encoding="utf-8"))
    assert [c.name for c in _protocol_classes(tree)] == ["ArchetypePlugin"]
    tree = ast.parse((SRC / "simulation.py").read_text(encoding="utf-8"))
    assert [c.name for c in _protocol_classes(tree)] == ["Policy"]
