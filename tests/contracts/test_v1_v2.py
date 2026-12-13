"""V1 / V2 错误码：每个码至少一个正例与一个反例（按子条件成表）。"""

from collections.abc import Callable
from typing import Any

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from aimud.contracts import issues as I
from aimud.contracts.qualities import (
    FlagDef,
    ItemDef,
    KnowledgeDef,
    ProgressDef,
    TieredDef,
)
from aimud.contracts.scenario import Action, Check, Event, OutcomeBlock, Scenario
from aimud.contracts.text import TextVariant, VariantList
from aimud.contracts.truth import Entity, Fact

Mutator = Callable[[dict[str, Any]], None]

_variants_adapter: TypeAdapter[Any] = TypeAdapter(VariantList)


def _model_validator(name: str) -> Callable[[Any], Any]:
    models: dict[str, Callable[[Any], Any]] = {
        "scenario": Scenario.model_validate,
        "display_action": Action.model_validate,
        "check_action": Action.model_validate,
        "block": OutcomeBlock.model_validate,
        "conditional_event": Event.model_validate,
        "tick_event": Event.model_validate,
        "tier_cross_event": Event.model_validate,
        "tiered": TieredDef.model_validate,
        "progress": ProgressDef.model_validate,
        "item": ItemDef.model_validate,
        "flag": FlagDef.model_validate,
        "check": Check.model_validate,
        "knowledge": KnowledgeDef.model_validate,
        "entity": Entity.model_validate,
        "fact": Fact.model_validate,
        "variants": _variants_adapter.validate_python,
        "variant": TextVariant.model_validate,
    }
    return models[name]


_EXTRA_BASES: dict[str, dict[str, Any]] = {
    "knowledge": {
        "id": "KN_a",
        "journal": "j",
        "act": "AT_one",
        "fact_refs": ["FC_a"],
        "note": "n",
    },
    "entity": {"id": "EN_a", "name": "名", "aliases": [], "anchors": ["a"]},
    "fact": {
        "id": "FC_a",
        "entity": "EN_a",
        "attr": "state",
        "value": "v",
        "time": None,
        "statement": "s",
        "spoiler_terms": [],
    },
    "variants": [{"when": None, "text": "t"}],  # type: ignore[dict-item]
    "variant": {"when": None, "text": "t"},
}


def _base(name: str, builders: dict[str, Callable[[], dict[str, Any]]]) -> Any:
    if name in _EXTRA_BASES:
        import copy

        return copy.deepcopy(_EXTRA_BASES[name])
    return builders[name]()


def _expect_ok(name: str, mut: Mutator, builders: Any) -> None:
    d = _base(name, builders)
    mut(d)
    _model_validator(name)(d)


def _expect_err(name: str, mut: Mutator, code: str, builders: Any) -> None:
    d = _base(name, builders)
    mut(d)
    with pytest.raises(ValidationError) as ei:
        _model_validator(name)(d)
    types = {e["type"] for e in ei.value.errors()}
    assert types == {code}, ei.value.errors()
    assert ei.value.errors()[0]["type"] == code


def _noop(_: Any) -> None:
    return None


def _set(key: str, value: Any) -> Mutator:
    def f(d: dict[str, Any]) -> None:
        d[key] = value

    return f


def _blk() -> dict[str, Any]:
    return {
        "effects": [],
        "cost_tags": [],
        "disposition_tags": [],
        "is_doom_omen": False,
        "narration_seed": "s",
        "text": [{"when": None, "text": "t"}],
    }


# ---------------------------------------------------------------- E_ID_FORMAT


def _kid(v: str) -> Mutator:
    if v.startswith("KN_") and "__" in v:
        return lambda d: d.update(id=v, act=None)
    return _set("id", v)


ID_OK = [
    ("knowledge", "KN_a"),
    ("knowledge", "KN_ward3"),
    ("knowledge", "KN_a_b_c"),
    ("knowledge", "KN_ward3__bloodstain"),  # 局部
    ("knowledge", "KN_" + "a" * 61),  # 恰好 64
    ("entity", "EN_a"),
    ("check_action", "AC_start__search"),  # AC 必须局部
]
ID_BAD = [
    ("knowledge", "kn_a"),  # 前缀小写
    ("knowledge", "KN_"),  # 空 slug
    ("knowledge", "KN_A"),  # 大写 slug
    ("knowledge", "KN_a-b"),
    ("knowledge", "KN__a"),
    ("knowledge", "KN_a_"),
    ("knowledge", "KN_a___b"),  # 三下划线
    ("knowledge", "KN_a__"),  # 局部 slug 为空
    ("knowledge", "KN_a__b__c"),  # 两层局部
    ("knowledge", "KN_" + "a" * 62),  # 65，超长
    ("knowledge", "FC_a"),  # 错前缀
    ("knowledge", "XX_a"),
    ("knowledge", "a"),
    ("entity", "EN_a__b"),  # EN 不可局部
    ("check_action", "AC_search"),  # AC 必须局部
    ("check_action", "AC_start__"),
    ("check_action", "AC_start__search" + "x" * 60),  # 超长
]


@pytest.mark.parametrize(("model", "value"), ID_OK)
def test_id_format_ok(model: str, value: str, builders: Any) -> None:
    _expect_ok(model, _kid(value), builders)


@pytest.mark.parametrize(("model", "value"), ID_BAD)
def test_id_format_bad(model: str, value: str, builders: Any) -> None:
    _expect_err(model, _kid(value), I.E_ID_FORMAT, builders)


def test_id_format_in_condition_and_effect(builders: Any) -> None:
    def bad_cond(d: dict[str, Any]) -> None:
        d["visible_when"] = {"op": "has", "k": "bad"}

    _expect_err("display_action", bad_cond, I.E_ID_FORMAT, builders)

    def bad_eff(d: dict[str, Any]) -> None:
        d["effects"] = [{"type": "move_to", "scene": "SC_a__b"}]

    _expect_err("block", bad_eff, I.E_ID_FORMAT, builders)


def test_tiered_id_accepts_cs_dp_only(builders: Any) -> None:
    _expect_ok("tiered", _set("id", "CS_x"), builders)

    def dp(d: dict[str, Any]) -> None:
        d["id"] = "DP_x"
        d.update(kind="disposition", cost_class=None, disp_class="DC_other", polarity="negative_up")

    _expect_ok("tiered", dp, builders)
    _expect_err("tiered", _set("id", "IT_x"), I.E_ID_FORMAT, builders)


def test_support_item_id_accepts_kn_cn_only(builders: Any) -> None:
    from aimud.contracts.archetypes.investigation import Conclusion

    base = {
        "id": "CN_a",
        "statement": "s",
        "fact_refs": ["FC_a"],
        "support_sets": [["KN_a", "CN_b"]],
    }
    Conclusion.model_validate(base)
    bad = {**base, "support_sets": [["FC_a"]]}
    with pytest.raises(ValidationError) as ei:
        Conclusion.model_validate(bad)
    assert {e["type"] for e in ei.value.errors()} == {I.E_ID_FORMAT}


# ---------------------------------------------------------------- E_VARIANT_DEFAULT

_D = {"when": None, "text": "d"}
_C = {"when": {"op": "has", "k": "KN_a"}, "text": "c"}

VARIANT_OK = [[_D], [_C, _D], [_C, _C, _D]]
VARIANT_BAD = [
    pytest.param([], id="empty"),
    pytest.param([_C], id="no_default"),
    pytest.param([_C, _C], id="no_default_many"),
    pytest.param([_D, _D], id="two_defaults"),
    pytest.param([_D, _C, _D], id="two_defaults_split"),
    pytest.param([_D, _C], id="default_not_last"),
]


@pytest.mark.parametrize("vs", VARIANT_OK)
def test_variant_default_ok(vs: list[dict[str, Any]], builders: Any) -> None:
    _expect_ok("variants", lambda d: None, builders)
    _variants_adapter.validate_python(vs)


@pytest.mark.parametrize("vs", VARIANT_BAD)
def test_variant_default_bad(vs: list[dict[str, Any]]) -> None:
    with pytest.raises(ValidationError) as ei:
        _variants_adapter.validate_python(vs)
    assert {e["type"] for e in ei.value.errors()} == {I.E_VARIANT_DEFAULT}


def test_variant_default_in_scenario(scenario_dict: Any) -> None:
    d = scenario_dict()
    d["endings"][0]["text"] = [_C]
    with pytest.raises(ValidationError) as ei:
        Scenario.model_validate(d)
    assert ei.value.errors()[0]["type"] == I.E_VARIANT_DEFAULT


# ---------------------------------------------------------------- E_CHECK_DEF

CHECK_OK = [
    ["success"],
    ["success", "failure"],
    ["success", "partial"],
    ["success", "failure", "partial"],
]
CHECK_BAD = [
    pytest.param(["failure"], id="no_success"),
    pytest.param([], id="empty"),
    pytest.param(["failure", "partial"], id="no_success_two"),
    pytest.param(["success", "success"], id="dup"),
    pytest.param(["success", "failure", "failure"], id="dup_failure"),
    pytest.param(["failure", "success"], id="order_fs"),
    pytest.param(["success", "partial", "failure"], id="order_spf"),
    pytest.param(["partial", "failure", "success"], id="order_reverse"),
]


@pytest.mark.parametrize("allowed", CHECK_OK)
def test_check_def_ok(allowed: list[str], builders: Any) -> None:
    _expect_ok("check", _set("outcomes_allowed", allowed), builders)


@pytest.mark.parametrize("allowed", CHECK_BAD)
def test_check_def_bad(allowed: list[str], builders: Any) -> None:
    _expect_err("check", _set("outcomes_allowed", allowed), I.E_CHECK_DEF, builders)


@pytest.mark.parametrize("tag", ["RQ_charm", "perception", "RQ_", "", "rq_perception", "KN_a"])
def test_check_def_unknown_tag(tag: str, builders: Any) -> None:
    _expect_err("check", _set("tag", tag), I.E_CHECK_DEF, builders)


@pytest.mark.parametrize(
    "tag",
    [
        "RQ_perception",
        "RQ_stealth",
        "RQ_persuasion",
        "RQ_physique",
        "RQ_lore",
        "RQ_will",
        "RQ_finesse",
        "RQ_intuition",
    ],
)
def test_check_def_known_tags(tag: str, builders: Any) -> None:
    _expect_ok("check", _set("tag", tag), builders)


def test_check_unknown_enum_is_builtin_schema_error(builders: Any) -> None:
    d = builders["check"]()
    d["outcomes_allowed"] = ["success", "bogus"]
    with pytest.raises(ValidationError) as ei:
        Check.model_validate(d)
    assert ei.value.errors()[0]["type"] not in I.ALL_CODES


# ---------------------------------------------------------------- E_SCHEMA_VERSION


def test_schema_version_ok(scenario_dict: Any) -> None:
    Scenario.model_validate(scenario_dict())


@pytest.mark.parametrize(
    "v", ["1.1", "1.0", "2.1", "02.0", "2.00", "２.０", "2.0\n", " 2.0", "1", "", "1.0.0", "0.9"]
)
def test_schema_version_bad(v: str, scenario_dict: Any) -> None:
    d = scenario_dict()
    d["meta"]["schema_version"] = v
    with pytest.raises(ValidationError) as ei:
        Scenario.model_validate(d)
    assert {e["type"] for e in ei.value.errors()} == {I.E_SCHEMA_VERSION}


# ---------------------------------------------------------------- E_SEED_EMPTY


@pytest.mark.parametrize("seed", ["", " ", "   ", "\n", " \n "])
def test_seed_empty_bad(seed: str, builders: Any) -> None:
    _expect_err("block", _set("narration_seed", seed), I.E_SEED_EMPTY, builders)
    _expect_err("conditional_event", _set("narration_seed", seed), I.E_SEED_EMPTY, builders)
    _expect_err("tick_event", _set("narration_seed", seed), I.E_SEED_EMPTY, builders)


def test_seed_nonempty_ok(builders: Any) -> None:
    _expect_ok("block", _set("narration_seed", "x"), builders)
    _expect_ok("conditional_event", _set("narration_seed", " x "), builders)


def test_seed_empty_in_scenario_outcome(scenario_dict: Any) -> None:
    d = scenario_dict()
    d["scenes"][0]["actions"][1]["outcomes"][0][1]["narration_seed"] = ""
    with pytest.raises(ValidationError) as ei:
        Scenario.model_validate(d)
    assert ei.value.errors()[0]["type"] == I.E_SEED_EMPTY


# ---------------------------------------------------------------- E_TEXT_CHARS

TEXT_BAD = [
    pytest.param("a\tb", id="tab"),
    pytest.param("a\rb", id="cr"),
    pytest.param("a\x00b", id="nul"),
    pytest.param("a\x1fb", id="us"),
    pytest.param("a\x7fb", id="del"),
    pytest.param("a\x85b", id="nel_c1"),
    pytest.param("a\x9fb", id="c1_end"),
    pytest.param("a\r\nb", id="crlf"),
]
TEXT_OK = ["a\nb", "多行\n文本\n\n空行", "含全角标点，。！", " " + "x" if False else "x"]


@pytest.mark.parametrize("text", TEXT_BAD)
def test_text_chars_bad(text: str, builders: Any) -> None:
    _expect_err("variant", _set("text", text), I.E_TEXT_CHARS, builders)
    _expect_err("entity", _set("name", text), I.E_TEXT_CHARS, builders)
    _expect_err("block", _set("narration_seed", text), I.E_TEXT_CHARS, builders)


@pytest.mark.parametrize("text", TEXT_OK)
def test_text_chars_ok(text: str, builders: Any) -> None:
    _expect_ok("variant", _set("text", text), builders)
    _expect_ok("entity", _set("name", text), builders)


def test_text_chars_in_overlay_and_list_items(scenario_dict: Any) -> None:
    d = scenario_dict()
    d["overlays"][0]["text"] = "bad\ttext"
    with pytest.raises(ValidationError) as ei:
        Scenario.model_validate(d)
    assert ei.value.errors()[0]["type"] == I.E_TEXT_CHARS
    d = scenario_dict()
    d["truth"]["entities"][0]["aliases"] = ["ok", "bad\x00"]
    with pytest.raises(ValidationError) as ei:
        Scenario.model_validate(d)
    assert ei.value.errors()[0]["type"] == I.E_TEXT_CHARS


# ---------------------------------------------------------------- E_SCHEMA


def test_schema_attr_custom() -> None:
    base = dict(_EXTRA_BASES["fact"])
    Fact.model_validate(base)
    for bad in ["State", "1a", "a-b", "", "_a", "a b"]:
        with pytest.raises(ValidationError) as ei:
            Fact.model_validate({**base, "attr": bad})
        assert {e["type"] for e in ei.value.errors()} == {I.E_SCHEMA}


def test_schema_builtin_errors_are_outside_catalog(builders: Any, scenario_dict: Any) -> None:
    """Pydantic 内建错误不改写；约定 M2 把不在 ALL_CODES 中的 type 映射为 E_SCHEMA。"""
    cases: list[Callable[[], Any]] = []

    def missing() -> None:
        d = builders["progress"]()
        del d["note"]
        ProgressDef.model_validate(d)

    def wrong_type() -> None:
        d = scenario_dict()
        d["structure"]["acts"][0]["time"]["ticks"] = "many"
        Scenario.model_validate(d)

    def extra() -> None:
        d = builders["progress"]()
        d["bogus"] = 1
        ProgressDef.model_validate(d)

    def too_short() -> None:
        d = _base("entity", builders)
        d["anchors"] = []
        Entity.model_validate(d)

    def negative() -> None:
        d = builders["progress"]()
        d["max"] = -1
        ProgressDef.model_validate(d)

    def bad_discriminator() -> None:
        d = builders["display_action"]()
        d["visible_when"] = {"op": "nope"}
        Action.model_validate(d)

    def item_max_zero() -> None:
        d = builders["item"]()
        d["max"] = 0
        d["initial"] = 0
        ItemDef.model_validate(d)

    cases = [missing, wrong_type, extra, too_short, negative, bad_discriminator, item_max_zero]
    for fn in cases:
        with pytest.raises(ValidationError) as ei:
            fn()
        for e in ei.value.errors():
            assert e["type"] not in I.ALL_CODES, e


def test_extra_forbidden_type(builders: Any) -> None:
    d = builders["progress"]()
    d["bogus"] = 1
    with pytest.raises(ValidationError) as ei:
        ProgressDef.model_validate(d)
    assert ei.value.errors()[0]["type"] == "extra_forbidden"


# ---------------------------------------------------------------- E_OUTCOME_KEYS


def _outcomes(*keys: str) -> list[list[Any]]:
    return [[k, _blk()] for k in keys]


def _check_allowed(allowed: list[str]) -> Mutator:
    def f(d: dict[str, Any]) -> None:
        d["check"] = {"tag": "RQ_will", "risk": "low", "outcomes_allowed": allowed}

    return f


def _compose(*ms: Mutator) -> Mutator:
    def f(d: dict[str, Any]) -> None:
        for m in ms:
            m(d)

    return f


OUTCOME_OK = [
    pytest.param("check_action", _noop, id="base"),
    pytest.param(
        "check_action",
        _compose(
            _check_allowed(["success", "failure", "partial"]),
            _set("outcomes", _outcomes("success", "failure", "partial")),
        ),
        id="three",
    ),
    pytest.param(
        "check_action",
        _compose(_check_allowed(["success"]), _set("outcomes", _outcomes("success"))),
        id="single_allowed",
    ),
    pytest.param(
        "check_action",
        _compose(_set("check", None), _set("outcomes", _outcomes("success"))),
        id="no_check",
    ),
]
OUTCOME_BAD = [
    pytest.param(
        _compose(_set("check", None), _set("outcomes", _outcomes("success", "failure"))),
        id="no_check_extra_outcome",
    ),
    pytest.param(
        _compose(_set("check", None), _set("outcomes", _outcomes("failure"))),
        id="no_check_wrong_key",
    ),
    pytest.param(_set("outcomes", _outcomes("success")), id="missing_failure"),
    pytest.param(_set("outcomes", _outcomes("failure", "success")), id="wrong_order"),
    pytest.param(_set("outcomes", _outcomes("success", "partial")), id="wrong_key"),
    pytest.param(_set("outcomes", _outcomes("success", "failure", "partial")), id="extra_key"),
    pytest.param(_set("outcomes", _outcomes("success", "success")), id="dup_key"),
    pytest.param(_set("outcomes", []), id="empty"),
]


@pytest.mark.parametrize(("model", "mut"), OUTCOME_OK)
def test_outcome_keys_ok(model: str, mut: Mutator, builders: Any) -> None:
    _expect_ok(model, mut, builders)


@pytest.mark.parametrize("mut", OUTCOME_BAD)
def test_outcome_keys_bad(mut: Mutator, builders: Any) -> None:
    _expect_err("check_action", mut, I.E_OUTCOME_KEYS, builders)


# ---------------------------------------------------------------- E_DISPLAY_DEF


def _with_block(**over: Any) -> Mutator:
    def f(d: dict[str, Any]) -> None:
        d["outcomes"][0][1].update(over)

    return f


DISPLAY_BAD = [
    pytest.param(
        _with_block(effects=[{"type": "set_flag", "var": "FL_seen", "value": True}]),
        id="effects",
    ),
    pytest.param(
        _with_block(cost_tags=[{"var": "CS_sanity", "intensity": "light"}]), id="cost_tags"
    ),
    pytest.param(
        _with_block(disposition_tags=[{"var": "DP_a", "direction": "up", "intensity": "light"}]),
        id="disposition_tags",
    ),
    pytest.param(_set("repeat", "once"), id="once"),
    pytest.param(
        _compose(
            _set("check", {"tag": "RQ_will", "risk": "low", "outcomes_allowed": ["success"]}),
        ),
        id="has_check",
    ),
    pytest.param(
        _compose(
            _set(
                "check",
                {"tag": "RQ_will", "risk": "low", "outcomes_allowed": ["success", "failure"]},
            ),
            _set("outcomes", _outcomes("success", "failure")),
        ),
        id="two_outcomes_with_check",
    ),
]


def test_display_def_ok(builders: Any) -> None:
    _expect_ok("display_action", _noop, builders)
    # 耗时行为即使形态像展示行为也合法（is_display 为 False，time_cost > 0）
    _expect_ok("display_action", _set("time_cost", 1), builders)
    _expect_ok("display_action", _compose(_set("time_cost", 2), _set("repeat", "once")), builders)
    _expect_ok("check_action", _noop, builders)


@pytest.mark.parametrize("mut", DISPLAY_BAD)
def test_display_def_bad(mut: Mutator, builders: Any) -> None:
    _expect_err("display_action", mut, I.E_DISPLAY_DEF, builders)


def test_display_def_zero_time_non_display_check_action(builders: Any) -> None:
    _expect_err("check_action", _set("time_cost", 0), I.E_DISPLAY_DEF, builders)


# ---------------------------------------------------------------- E_EVENT_DEF


def _ev(**over: Any) -> Mutator:
    def f(d: dict[str, Any]) -> None:
        d.update(over)

    return f


EVENT_OK = ["conditional_event", "tick_event", "tier_cross_event"]
EVENT_BAD = [
    pytest.param("conditional_event", _ev(when=None), id="cond_no_when"),
    pytest.param("conditional_event", _ev(trigger_mode=None), id="cond_no_mode"),
    pytest.param("conditional_event", _ev(when=None, trigger_mode=None), id="cond_neither"),
    pytest.param("tick_event", _ev(when={"op": "true"}), id="tick_with_when"),
    pytest.param("tick_event", _ev(trigger_mode="once"), id="tick_with_mode"),
    pytest.param("tier_cross_event", _ev(when={"op": "true"}), id="cross_with_when"),
    pytest.param("tier_cross_event", _ev(trigger_mode="on_edge"), id="cross_with_mode"),
    pytest.param(
        "tier_cross_event", _ev(when={"op": "true"}, trigger_mode="once"), id="cross_with_both"
    ),
]


@pytest.mark.parametrize("model", EVENT_OK)
def test_event_def_ok(model: str, builders: Any) -> None:
    _expect_ok(model, _noop, builders)
    if model == "conditional_event":
        _expect_ok(model, _ev(trigger_mode="on_edge"), builders)


@pytest.mark.parametrize(("model", "mut"), EVENT_BAD)
def test_event_def_bad(model: str, mut: Mutator, builders: Any) -> None:
    _expect_err(model, mut, I.E_EVENT_DEF, builders)


# ---------------------------------------------------------------- E_RANGE_DEF


def _kv(**kw: Any) -> Mutator:
    return _ev(**kw)


RANGE_OK = [
    ("progress", dict(min=0, max=3, initial=0)),
    ("progress", dict(min=0, max=3, initial=3)),
    ("progress", dict(min=2, max=5, initial=2)),
    ("progress", dict(min=2, max=2, initial=2)),
    ("item", dict(max=2, initial=0)),
    ("item", dict(max=2, initial=2)),
    ("flag", dict(reversible=True, initial=True)),
    ("flag", dict(reversible=True, initial=False)),
    ("flag", dict(reversible=False, initial=False)),
]
RANGE_BAD = [
    ("progress", dict(min=2, max=5, initial=1)),
    ("progress", dict(min=0, max=3, initial=4)),
    ("progress", dict(min=3, max=1, initial=2)),
    ("item", dict(max=2, initial=3)),
    ("item", dict(max=1, initial=5)),
    ("flag", dict(reversible=False, initial=True)),
]


@pytest.mark.parametrize(("model", "kw"), RANGE_OK)
def test_range_def_ok(model: str, kw: dict[str, Any], builders: Any) -> None:
    _expect_ok(model, _kv(**kw), builders)


@pytest.mark.parametrize(("model", "kw"), RANGE_BAD)
def test_range_def_bad(model: str, kw: dict[str, Any], builders: Any) -> None:
    _expect_err(model, _kv(**kw), I.E_RANGE_DEF, builders)


# ---------------------------------------------------------------- E_TIER_DEF


def _tiers(n: int) -> list[dict[str, Any]]:
    return [{"index": i, "name": f"t{i}"} for i in range(n)]


TIER_OK = [
    pytest.param(_noop, id="base"),
    pytest.param(_ev(tiers=_tiers(2), initial=1, cross_events=[]), id="two_tiers"),
    pytest.param(_ev(tiers=_tiers(5), initial=4), id="five_tiers"),
    pytest.param(
        _ev(
            cross_events=[
                {"tier": 0, "direction": "down", "event": "EV_a"},
                {"tier": 1, "direction": "up", "event": "EV_b"},
                {"tier": 1, "direction": "down", "event": "EV_c"},
                {"tier": 2, "direction": "up", "event": "EV_d"},
            ]
        ),
        id="all_possible_crossings",
    ),
    pytest.param(
        _ev(
            id="DP_attitude",
            kind="disposition",
            cost_class=None,
            disp_class="DC_other",
            polarity="positive_up",
        ),
        id="disposition",
    ),
]
TIER_BAD = [
    pytest.param(
        _ev(
            tiers=[{"index": 0, "name": "a"}, {"index": 2, "name": "b"}], cross_events=[], initial=0
        ),
        id="index_gap",
    ),
    pytest.param(
        _ev(
            tiers=[{"index": 1, "name": "a"}, {"index": 2, "name": "b"}], cross_events=[], initial=1
        ),
        id="index_from_1",
    ),
    pytest.param(
        _ev(
            tiers=[{"index": 1, "name": "a"}, {"index": 0, "name": "b"}], cross_events=[], initial=0
        ),
        id="index_unordered",
    ),
    pytest.param(_ev(initial=3), id="initial_eq_n"),
    pytest.param(_ev(initial=9), id="initial_gt_n"),
    pytest.param(
        _ev(cross_events=[{"tier": 3, "direction": "up", "event": "EV_a"}]), id="cross_tier_oob"
    ),
    pytest.param(_ev(kind="disposition"), id="cost_id_disposition_kind"),
    pytest.param(_ev(id="DP_x"), id="dp_id_cost_kind"),
    pytest.param(_ev(id="DP_x", kind="cost"), id="dp_id_cost_kind2"),
    pytest.param(
        _ev(
            cross_events=[
                {"tier": 1, "direction": "up", "event": "EV_a"},
                {"tier": 1, "direction": "up", "event": "EV_b"},
            ]
        ),
        id="duplicate_cross",
    ),
    pytest.param(_ev(cross_events=[{"tier": 0, "direction": "up", "event": "EV_a"}]), id="zero_up"),
    pytest.param(
        _ev(cross_events=[{"tier": 2, "direction": "down", "event": "EV_a"}]), id="top_down"
    ),
]


@pytest.mark.parametrize("mut", TIER_OK)
def test_tier_def_ok(mut: Mutator, builders: Any) -> None:
    _expect_ok("tiered", mut, builders)


@pytest.mark.parametrize("mut", TIER_BAD)
def test_tier_def_bad(mut: Mutator, builders: Any) -> None:
    _expect_err("tiered", mut, I.E_TIER_DEF, builders)


def test_tier_count_limits_are_builtin(builders: Any) -> None:
    for n in (0, 1, 6):
        d = builders["tiered"]()
        d["tiers"] = _tiers(n)
        d["initial"] = 0
        d["cross_events"] = []
        with pytest.raises(ValidationError) as ei:
            TieredDef.model_validate(d)
        assert ei.value.errors()[0]["type"] in {"too_short", "too_long"}


# ---------------------------------------------------------------- E_EFFECT_AFTER_END

_END = {"type": "end_scenario", "ending": "ED_fail"}
_FLAG = {"type": "set_flag", "var": "FL_seen", "value": True}
_EXIT = {"type": "exit_interrupt"}


@pytest.mark.parametrize("effects", [[], [_END], [_FLAG, _END], [_FLAG, _EXIT], [_EXIT, _END]])
def test_effect_after_end_ok(effects: list[dict[str, Any]], builders: Any) -> None:
    _expect_ok("block", _set("effects", effects), builders)
    _expect_ok("conditional_event", _set("effects", effects), builders)


@pytest.mark.parametrize(
    "effects",
    [[_END, _FLAG], [_END, _END], [_FLAG, _END, _FLAG], [_END, _EXIT]],
)
def test_effect_after_end_bad(effects: list[dict[str, Any]], builders: Any) -> None:
    _expect_err("block", _set("effects", effects), I.E_EFFECT_AFTER_END, builders)
    _expect_err("conditional_event", _set("effects", effects), I.E_EFFECT_AFTER_END, builders)
    _expect_err("tick_event", _set("effects", effects), I.E_EFFECT_AFTER_END, builders)


def test_effect_after_end_in_scenario_action(scenario_dict: Any) -> None:
    d = scenario_dict()
    d["scenes"][0]["actions"][1]["outcomes"][0][1]["effects"] = [_END, _FLAG]
    with pytest.raises(ValidationError) as ei:
        Scenario.model_validate(d)
    assert ei.value.errors()[0]["type"] == I.E_EFFECT_AFTER_END


# ---------------------------------------------------------------- V2 顺序


def test_v2_order_action_outcome_keys_before_display_def(builders: Any) -> None:
    def both(d: dict[str, Any]) -> None:
        # 违反 E_OUTCOME_KEYS：无检定却有两个结果；同时违反 E_DISPLAY_DEF：不耗时但有效果
        d["outcomes"] = [
            ["success", {**_blk(), "effects": [_FLAG]}],
            ["failure", _blk()],
        ]

    _expect_err("display_action", both, I.E_OUTCOME_KEYS, builders)


def test_v2_order_event_def_before_effect_after_end(builders: Any) -> None:
    def both(d: dict[str, Any]) -> None:
        d["when"] = {"op": "true"}  # tick 事件却带 when：E_EVENT_DEF
        d["effects"] = [_END, _FLAG]  # 同时 E_EFFECT_AFTER_END

    _expect_err("tick_event", both, I.E_EVENT_DEF, builders)


def test_v2_action_effect_after_end_inside_block_reported_first(builders: Any) -> None:
    """OutcomeBlock 的校验先于 Action 的校验（子模型先行；C0 rc3 第 1.1 节规定）。"""

    def both(d: dict[str, Any]) -> None:
        d["outcomes"] = [["success", {**_blk(), "effects": [_END, _FLAG]}], ["failure", _blk()]]
        d["check"] = None  # 同时违反 E_OUTCOME_KEYS

    _expect_err("check_action", both, I.E_EFFECT_AFTER_END, builders)


# ---------------------------------------------------------------- 综合：被修改的模型类型提示


def test_models_are_pydantic() -> None:
    for m in (Scenario, Action, Event, OutcomeBlock, TieredDef):
        assert issubclass(m, BaseModel)
