"""frozen / extra=forbid、常量、枚举、oracle 数据类。"""

import dataclasses
from typing import Any

import pytest
from pydantic import ValidationError

from aimud.contracts import constants
from aimud.contracts.config import SMALL_SCALE
from aimud.contracts.enums import (
    OUTCOME_ORDER,
    SAFE_OUTCOMES,
    EndingOutcome,
    Outcome,
    ScaleTier,
)
from aimud.contracts.oracle import ActorState, CheckQuery, CostQuery, DispositionQuery
from aimud.contracts.qualities import ProgressDef
from aimud.contracts.scenario import Action, Event, Scenario


def test_frozen_assignment_raises(scenario_dict: Any, builders: Any) -> None:
    sc = Scenario.model_validate(scenario_dict())
    with pytest.raises(ValidationError):
        sc.meta = sc.meta  # type: ignore[misc]
    with pytest.raises(ValidationError):
        sc.meta.title = "x"  # type: ignore[misc]
    a = Action.model_validate(builders["display_action"]())
    with pytest.raises(ValidationError):
        a.time_cost = 3  # type: ignore[misc]
    with pytest.raises(ValidationError):
        SMALL_SCALE.max_knowledge = 1  # type: ignore[misc]


def test_extra_forbid_on_several_models(scenario_dict: Any, builders: Any) -> None:
    cases: list[tuple[Any, dict[str, Any]]] = []
    d = scenario_dict()
    d["unknown"] = 1
    cases.append((Scenario, d))
    cases.append((Action, {**builders["display_action"](), "unknown": 1}))
    cases.append((Event, {**builders["tick_event"](), "unknown": 1}))
    cases.append((ProgressDef, {**builders["progress"](), "unknown": 1}))
    d2 = scenario_dict()
    d2["meta"]["unknown"] = 1
    cases.append((Scenario, d2))
    for model, payload in cases:
        with pytest.raises(ValidationError) as ei:
            model.model_validate(payload)
        assert ei.value.errors()[0]["type"] == "extra_forbidden"


def test_constants() -> None:
    assert constants.CONTRACTS_VERSION == "2.0.0"
    assert constants.SCHEMA_VERSION == "2.0"
    assert constants.EPSILON == 0.05
    assert constants.MAX_TIER_STEP == 1
    assert constants.MAX_CASCADE_DEPTH == 3
    assert constants.DOOM_TURN_LIMIT == 3
    assert constants.MAX_TIERS == 5
    assert constants.ID_MAX_LEN == 64


def test_enums() -> None:
    assert (Outcome.success, Outcome.failure, Outcome.partial) == OUTCOME_ORDER
    assert {EndingOutcome.escaped, EndingOutcome.escaped_wounded} == SAFE_OUTCOMES
    assert ScaleTier("small") is ScaleTier.small
    assert str(Outcome.success) == "success"


def test_oracle_dataclasses_frozen_slots() -> None:
    actor = ActorState(tiers=(0, 1))
    q = CheckQuery(
        tag="RQ_will", risk="low", allowed=(Outcome.success,), actor=actor, source="AC_a__b"
    )  # type: ignore[arg-type]
    with pytest.raises(dataclasses.FrozenInstanceError):
        q.source = "x"  # type: ignore[misc]
    assert not hasattr(q, "__dict__")
    c = CostQuery(
        var="CS_a",
        intensity="light",
        cost_class="CC_mind",
        saturated=False,
        actor=actor,
        source="EV_a",
    )  # type: ignore[arg-type]
    d = DispositionQuery(
        var="DP_a",
        direction="up",
        intensity="mid",
        disp_class="DC_folk",
        beneficial=True,
        saturated=False,
        actor=actor,
        source="EV_a",
    )  # type: ignore[arg-type]
    assert hash(c) == hash(
        CostQuery(
            var="CS_a",
            intensity="light",
            cost_class="CC_mind",
            saturated=False,
            actor=actor,
            source="EV_a",
        )
    )  # type: ignore[arg-type]
    assert d.actor.tiers == (0, 1)
