"""2.0 字段、首错、推理与发行配置回归。"""

import inspect
from fractions import Fraction

import pytest
from pydantic import TypeAdapter, ValidationError

from aimud.contracts import issues as I
from aimud.contracts.analysis import Analysis
from aimud.contracts.archetypes.investigation import (
    derivable,
    infer_closure,
    key_knowledge,
    proof_closure,
)
from aimud.contracts.config import (
    SMALL_SCALE,
    MetricsConfig,
    ScaleConfig,
    parse_threshold,
    release_metrics_config,
)
from aimud.contracts.constants import SEED_MAX
from aimud.contracts.effects import AddProgress
from aimud.contracts.enums import Difficulty, EndingOutcome, ScaleTier, is_safe_outcome
from aimud.contracts.freeze import freeze
from aimud.contracts.ids import BackgroundId, CatalogItemId, CodexId, HookId
from aimud.contracts.interpreter_api import InitialStateFn, SuccessorsFn
from aimud.contracts.oracle import AppliedModifier
from aimud.contracts.play import project_for_play
from aimud.contracts.qualities import ItemDef, KnowledgeDef, TieredDef
from aimud.contracts.scenario import Act, Action, Event, Meta, OffsetTable, OutcomeBlock, Scenario

ADVANCE = {"type": "advance_act", "act": "AT_two", "entry": "SC_next"}
END = {"type": "end_scenario", "ending": "ED_true"}


def fails(model, data, code):
    with pytest.raises(ValidationError) as err:
        model.model_validate(data)
    assert [e["type"] for e in err.value.errors()] == [code]


@pytest.mark.parametrize(
    ("annotation", "prefix"),
    [(HookId, "HK"), (BackgroundId, "BG"), (CatalogItemId, "CI"), (CodexId, "CX")],
)
def test_global_ids(annotation, prefix):
    adapter = TypeAdapter(annotation)
    assert adapter.validate_python(prefix + "_x") == prefix + "_x"
    for suffix in ["_x__y", "_X", "_" + "x" * 62]:
        with pytest.raises(ValidationError) as err:
            adapter.validate_python(prefix + suffix)
        assert err.value.errors()[0]["type"] == I.E_ID_FORMAT


def test_act_field_and_precedence(builders):
    event = builders["conditional_event"]()
    fails(Event, event | {"act": None}, I.E_ACT_FIELD)
    fails(Event, event | {"id": "EV_start__x"}, I.E_ACT_FIELD)
    for name in ["tick_event", "tier_cross_event"]:
        e = builders[name]()
        assert "act" not in Event.model_validate(e | {"act": None}).model_dump()
        fails(Event, e | {"act": "AT_x"}, I.E_ACT_FIELD)
    item = builders["item"]()
    fails(ItemDef, item | {"act": None}, I.E_ACT_FIELD)
    fails(ItemDef, item | {"act": None, "initial": 1, "exportable": "CI_x"}, I.E_RANGE_DEF)
    assert ItemDef.model_validate(item | {"max": 99, "exportable": "CI_x"}).max == 99
    with pytest.raises(ValidationError):
        ItemDef.model_validate(item | {"max": 100})
    tier = builders["tiered"]()
    fails(TieredDef, tier | {"act": "AT_x"}, I.E_ACT_FIELD)
    fails(TieredDef, tier | {"act": "AT_x", "cost_class": None}, I.E_TIER_DEF)
    for change in [
        {"disp_class": "DC_other"},
        {"polarity": "negative_up"},
        {"entry_binding": "erosion", "tiers": tier["tiers"][:2]},
    ]:
        fails(TieredDef, tier | change, I.E_TIER_DEF)
    assert TieredDef.model_validate(tier | dict(entry_binding="erosion", meta_binding="erosion"))
    disp = tier | dict(
        id="DP_x", kind="disposition", cost_class=None, disp_class="DC_folk", polarity="negative_up"
    )
    assert TieredDef.model_validate(disp)
    for update in [
        dict(meta_binding="erosion"),
        dict(entry_binding="erosion"),
        dict(polarity=None),
        dict(disp_class=None),
    ]:
        fails(TieredDef, disp | update, I.E_TIER_DEF)


@pytest.mark.parametrize("terminal", [ADVANCE, END])
@pytest.mark.parametrize(
    "tag",
    [
        dict(cost_tags=[dict(var="CS_x", intensity="mid")]),
        dict(disposition_tags=[dict(var="DP_x", direction="up", intensity="light")]),
    ],
)
def test_both_terminal_types(builders, terminal, tag):
    for model, name in [(OutcomeBlock, "block"), (Event, "conditional_event")]:
        raw = builders[name]() | dict(effects=[terminal])
        assert model.model_validate(raw)
        fails(model, raw | tag, I.E_TERMINAL_TAGS)
        fails(model, raw | tag | dict(effects=[terminal, ADVANCE]), I.E_EFFECT_AFTER_END)
    fails(Event, raw | tag | dict(act=None), I.E_ACT_FIELD)
    fails(Event, raw | tag | dict(act=None, effects=[terminal, END]), I.E_EFFECT_AFTER_END)
    fails(Event, raw | tag | dict(act=None, when=None, effects=[terminal, END]), I.E_EVENT_DEF)


def test_offset(scenario_dict):
    good = dict(thresholds=[5, 2], offsets=[0, 1, 2])
    table = OffsetTable.model_validate(good)
    assert [table.offset(i) for i in [6, 5, 4, 2, 1, 0]] == [0, 0, 1, 1, 2, 2]
    for t, o in [
        ([-1], [0, 1]),
        ([0], [0, 1]),
        ([1, 2], [0, 1, 2]),
        ([2, 2], [0, 1, 2]),
        ([3, 2, 1], [0, 1, 2, 3]),
        ([], []),
        ([], [1]),
        ([1], [0]),
        ([1], [0, 0]),
        ([1], [0, -1]),
    ]:
        fails(OffsetTable, dict(thresholds=t, offsets=o), I.E_OFFSET_DEF)
    act = scenario_dict()["structure"]["acts"][0]
    assert Act.model_validate(act | dict(entry_offset=good)).total_steps == 3
    fails(Act, act | dict(entry_offset=good | dict(offsets=[0, 1, 3])), I.E_OFFSET_DEF)
    fails(Act, act | dict(goal_text="文" * 61), I.E_SCHEMA)


def test_text_and_keys(scenario_dict):
    sc = scenario_dict()
    k = sc["qualities"]["knowledge"][0]
    assert KnowledgeDef.model_validate(k | dict(journal="𐀀 \n" * 60))
    for empty in ("", " \n\u3000"):
        fails(KnowledgeDef, k | dict(journal=empty), I.E_TEXT_EMPTY)
    fails(KnowledgeDef, k | dict(journal="字" * 61), I.E_SCHEMA)
    fails(Meta, sc["meta"] | dict(scale="large"), I.E_SCHEMA)
    for anchors in [["a", "a"], ["a", "b", "c"]]:
        with pytest.raises(ValidationError):
            Meta.model_validate(sc["meta"] | dict(world_anchors=anchors))
    with pytest.raises(ValidationError):
        Action.model_validate(sc["scenes"][0]["actions"][0] | dict(xp_key=""))
    assert [is_safe_outcome(o) for o in EndingOutcome] == [True, True, False, False]


def test_summary_closures_and_advance(scenario_dict, migrated):
    raw = scenario_dict()
    ks = raw["qualities"]["knowledge"]
    ks.extend([ks[0] | dict(id="KN_b"), ks[0] | dict(id="KN_sum", summary_of=["KN_b", "KN_a"])])
    data = raw["structure"]["archetype_data"]
    data["conclusions"][0]["support_sets"] = [["KN_sum"]]
    data["choice_points"] = [
        dict(
            id="CP_x",
            scene="SC_start",
            stage="mid",
            infer_from=["CN_a"],
            candidates=[],
            consume_flag="FL_seen",
        )
    ]
    sc = Scenario.model_validate(raw)
    assert infer_closure(sc, "CP_x") == infer_closure(sc, "CN_a") == {"KN_sum"}
    assert (
        proof_closure(sc, "KN_sum")
        == proof_closure(sc, "CP_x")
        == key_knowledge(sc)
        == {"KN_sum", "KN_a", "KN_b"}
    )
    assert not derivable(sc.structure.archetype_data, frozenset({"KN_a", "KN_b"}))
    assert derivable(sc.structure.archetype_data, frozenset({"KN_sum"})) == {"CN_a"}
    data["choice_points"] = []
    action = raw["scenes"][0]["actions"][1]
    action["enabled_when"] = dict(op="has", k="KN_sum")
    action["outcomes"][0][1]["effects"] = [ADVANCE]
    sc = Scenario.model_validate(raw)
    assert key_knowledge(sc) == {"KN_sum", "KN_a", "KN_b"}
    package = project_for_play(freeze(sc, migrated["micro"].provenance))
    assert package.key_knowledge_ids == ("KN_a", "KN_b")
    assert package.play.qualities.knowledge[-1].summary_of == ["KN_b", "KN_a"]


@pytest.mark.parametrize(
    "invalid", [True, SEED_MAX + 1, -SEED_MAX - 1, float("inf"), float("-inf"), float("nan")]
)
def test_numeric_boundaries(invalid, migrated):
    with pytest.raises(ValidationError):
        AddProgress(type="add_progress", var="PG_x", delta=invalid)
    with pytest.raises(ValidationError):
        AppliedModifier("i", 0, "q", invalid, 1, None)
    with pytest.raises(ValidationError):
        I.Report(scenario_id="s", issues=[], stats=[("bad", invalid)])
    with pytest.raises(ValidationError):
        type(migrated["micro"].provenance).model_validate(
            migrated["micro"].provenance.model_dump() | dict(cost_usd=invalid)
        )


@pytest.mark.parametrize(
    ("difficulty", "rate", "luck"),
    [
        (Difficulty.D1, 70, 2),
        (Difficulty.D2, 60, 3),
        (Difficulty.D3, 50, 3),
        (Difficulty.D4, 40, 4),
    ],
)
def test_release(difficulty, rate, luck):
    config = release_metrics_config(ScaleTier.medium, difficulty, "2.0")
    metrics = {m.name: m for m in config.thresholds}
    assert metrics["luck_dependency"].max == luck
    assert parse_threshold(metrics["informed_true_rate"].min) == Fraction(rate, 100)
    for m in metrics.values():
        if m.kind == "hard" and m.unit == "ratio":
            for bound, is_min in [(m.min, True), (m.max, False)]:
                if bound is None:
                    continue
                n = int(100 * bound)
                assert m.accepts(n, 100)
                assert m.accepts(n + 1, 100) == is_min and m.accepts(n - 1, 100) != is_min
    assert parse_threshold("0.300000000000000001") > Fraction(3, 10)


def test_bad_registry():
    cfg = release_metrics_config(ScaleTier.small, Difficulty.D1, "2.0").model_dump(mode="json")
    for entries in [
        [],
        cfg["thresholds"] * 2,
        [cfg["thresholds"][0] | dict(kind="soft")],
        [cfg["thresholds"][0] | dict(max=float("inf"))],
    ]:
        with pytest.raises(ValidationError):
            MetricsConfig.model_validate(cfg | dict(thresholds=entries))
    fails(
        MetricsConfig, cfg | dict(thresholds=[dict(name="other", kind="hard")]), I.E_METRIC_UNKNOWN
    )
    for value in (False, 0, -1, SEED_MAX + 1):
        with pytest.raises(ValidationError):
            MetricsConfig.model_validate(cfg | dict(sim_runs=value))
    for update in (dict(max_hooks=2), dict(redundancy_key=4), dict(max_steps_per_act=True)):
        with pytest.raises(ValidationError):
            ScaleConfig.model_validate(SMALL_SCALE.model_dump() | update)


def test_protocols():
    assert inspect.signature(InitialStateFn.__call__).parameters["ctx"].default is None
    assert (
        inspect.signature(SuccessorsFn.__call__).parameters["branch_limit"].kind
        == inspect.Parameter.KEYWORD_ONLY
    )
    for name in (
        "state_count",
        "act_state_counts",
        "act_synthetic_counts",
        "entry_keys",
        "text_usage",
        "path_usage",
    ):
        prop = getattr(Analysis, name)
        assert isinstance(prop, property) and prop.fset is None
    for name in (
        "keys",
        "in_baseline",
        "sources",
        "state",
        "edges",
        "menu",
        "dist_true",
        "dist_safe",
        "dist_act_true",
        "reach_scenes",
        "reach_events",
    ):
        assert callable(getattr(Analysis, name))


def test_log_seed_mask_and_unordered_knowledge():
    from aimud.contracts.constants import DerivedSeed, Mask
    from aimud.contracts.entry import EntryContext
    from aimud.contracts.oracle import BASELINE_PROFILE
    from aimud.contracts.simulation import RunRecord

    seed = (1 << 64) - 1
    entry = EntryContext(hooks=frozenset(["HK_z", "HK_a"]))
    record = RunRecord(
        "p",
        0,
        seed,
        [],
        [],
        [],
        None,
        BASELINE_PROFILE,
        entry,
        frozenset(["KN_z", "KN_a"]),
        frozenset(),
        (),
        [],
        False,
        0,
    )
    adapter = TypeAdapter(RunRecord)
    data = adapter.dump_python(record, mode="json")
    assert data["seed"] == str(seed)
    assert data["entry_context"]["hooks"] == ["HK_a", "HK_z"]
    assert data["scoring_knowledge"] == ["KN_a", "KN_z"]
    assert adapter.validate_json(adapter.dump_json(record)) == record
    assert TypeAdapter(Mask).dump_python(1 << 70, mode="json") == str(1 << 70)
    for invalid in (str(seed + 1), "00", "１２", True):
        with pytest.raises(ValidationError):
            TypeAdapter(DerivedSeed).validate_python(invalid)


def test_report_and_trace_roundtrip():
    from aimud.contracts.entry import EntryContext
    from aimud.contracts.enums import Severity

    step = I.TraceStep(action="AC_a__x", answers=(), entry_context=EntryContext())
    report = I.Report(
        scenario_id="s",
        issues=[
            I.Issue(
                code=I.E_CATALOG_DEF,
                severity=Severity.error,
                message="目录",
                refs=[],
                layer="CATALOG",
            ),
            I.Issue(
                code=I.E_NO_MENU_PLAN,
                severity=Severity.error,
                message="菜单",
                refs=[],
                layer="RELEASE",
                trace=[step],
            ),
        ],
        stats=[],
        stats_missing=[("route_diversity", "样本不足")],
    )
    assert I.Report.model_validate_json(report.model_dump_json()) == report
    assert not report.passed
    assert I.CODE_PRIORITY["V4"][:3] == (I.E_BRANCH_BUDGET, I.E_EDGE_BUDGET, I.E_STATE_BUDGET)
    assert I.CODE_SEVERITY[I.W_ACT_STATES] == Severity.warning
