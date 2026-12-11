"""is_display：每个条件分别破坏一次（用 model_copy 绕过 V2，只测函数本身）。"""

from typing import Any

import pytest

from aimud.contracts.enums import Outcome, Repeat
from aimud.contracts.scenario import Action, Check, OutcomeBlock, is_display


def _display(builders: Any) -> Action:
    return Action.model_validate(builders["display_action"]())


def test_pure_display_is_display(builders: Any) -> None:
    assert is_display(_display(builders))


def test_check_present(builders: Any) -> None:
    a = _display(builders).model_copy(
        update={"check": Check(tag="RQ_will", risk="low", outcomes_allowed=[Outcome.success])}
    )
    assert not is_display(a)


def test_more_than_one_outcome(builders: Any) -> None:
    a = _display(builders)
    a2 = a.model_copy(update={"outcomes": [*a.outcomes, (Outcome.failure, a.outcomes[0][1])]})
    assert not is_display(a2)


def test_zero_outcomes(builders: Any) -> None:
    assert not is_display(_display(builders).model_copy(update={"outcomes": []}))


def test_only_outcome_not_success(builders: Any) -> None:
    a = _display(builders)
    assert not is_display(a.model_copy(update={"outcomes": [(Outcome.failure, a.outcomes[0][1])]}))


@pytest.mark.parametrize(
    "update",
    [
        {"effects": [{"type": "set_flag", "var": "FL_seen", "value": True}]},
        {"cost_tags": [{"var": "CS_sanity", "intensity": "light"}]},
        {"disposition_tags": [{"var": "DP_a", "direction": "up", "intensity": "light"}]},
    ],
)
def test_block_not_empty(update: dict[str, Any], builders: Any) -> None:
    a = _display(builders)
    block = OutcomeBlock.model_validate({**builders["block"](), **update})
    assert not is_display(a.model_copy(update={"outcomes": [(Outcome.success, block)]}))


def test_time_cost_positive(builders: Any) -> None:
    assert not is_display(_display(builders).model_copy(update={"time_cost": 1}))


def test_repeat_once(builders: Any) -> None:
    assert not is_display(_display(builders).model_copy(update={"repeat": Repeat.once}))


def test_tags_and_conditions_do_not_matter(builders: Any) -> None:
    d = builders["display_action"]()
    d["tags"] = []
    d["visible_when"] = {"op": "has", "k": "KN_a"}
    d["enabled_when"] = {"op": "true"}
    assert is_display(Action.model_validate(d))
