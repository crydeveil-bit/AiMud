"""复杂条件的定向值域求解和库存来源反例。"""

import pytest
from pydantic import TypeAdapter

from aimud.compiler import GateError, merge_structural
from aimud.compiler.preflight import check_sources, possible, require_possible
from aimud.contracts import issues
from aimud.contracts.conditions import Condition
from aimud.contracts.effects import GiveItem, TakeItem
from aimud.contracts.qualities import ItemDef
from aimud.contracts.scenario import EntryHook

from .sample import SPEC
from .test_flow import layers

PARSE = TypeAdapter(Condition).validate_python
GIVE = GiveItem(type="give_item", var="IT_key", count=1)
TAKE = TakeItem(type="take_item", var="IT_key", count=1)
HELD = PARSE(dict(op="item_cmp", var="IT_key", cmp="ge", value=1))


def test_split_comparison_domains_instead_of_expanding_large_boolean_trees():
    guard = PARSE(dict(op="any", args=[HELD] * 2048))
    assert possible({"IT_key": (0, 0)}, guard) is False
    assert possible({"IT_key": (0, 1)}, guard) is True
    neg = PARSE(dict(op="not", arg=HELD))
    assert possible({"IT_key": (0, 99)}, guard, neg) is False
    wide = PARSE(dict(op="all", args=[dict(op="any", args=[HELD, neg])] * 1100))
    assert possible({"IT_key": (0, 99)}, wide) is True


def test_unknown_is_diagnosed_but_never_proof_of_failure(caplog):
    assert possible({}, HELD) is None
    require_possible({}, issues.E_GREY_FOREVER, "AC_a__use", "enabled_when", HELD)
    assert "M2" in caplog.text
    choice = PARSE(dict(op="any", args=[HELD, dict(op="true")]))
    assert possible({}, choice) is True
    assert possible({}, HELD, PARSE(dict(op="not", arg=dict(op="true")))) is False


@pytest.fixture
def draft():
    doc = merge_structural(SPEC, *layers()).content.model_copy(deep=True)
    doc.qualities.items.append(
        ItemDef.model_validate(
            dict(id="IT_key", name="铜匙", act="AT_hall", max=2, initial=0, note="钥匙")
        )
    )
    return doc


@pytest.mark.parametrize("supply", ["none", "same_guard", "terminal", "consume_before_give"])
def test_only_real_external_production_can_unlock_a_menu(draft, supply):
    refund, escape = draft.scenes[0].actions[:2]
    draft.scenes[0].actions[1] = escape.model_copy(update={"enabled_when": HELD})
    escape.outcomes[0][1].effects.insert(0, TAKE)
    if supply == "terminal":
        escape.outcomes[0][1].effects.insert(0, GIVE)
    if supply == "same_guard":
        draft.scenes[0].actions[0] = refund.model_copy(update={"enabled_when": HELD})
        refund.outcomes[0][1].effects.append(GIVE)
    if supply == "consume_before_give":
        draft.scenes[0].actions[0] = refund.model_copy(update={"enabled_when": HELD})
        refund.outcomes[0][1].effects.extend([TAKE, GIVE, GIVE])
    with pytest.raises(GateError, match=issues.E_GREY_FOREVER):
        check_sources(draft)


@pytest.mark.parametrize("supply", ["initial", "hook", "action", "event"])
def test_possible_acquisition_survives_for_full_graph_verification(draft, supply):
    refund, escape = draft.scenes[0].actions[:2]
    draft.scenes[0].actions[1] = escape.model_copy(update={"enabled_when": HELD})
    escape.outcomes[0][1].effects.insert(0, TAKE)
    if supply == "initial":
        draft.qualities.items[0] = draft.qualities.items[0].model_copy(update={"initial": 1})
    if supply == "hook":
        draft.structure.entry_hooks.append(
            EntryHook.model_validate(
                dict(id="HK_key", requires_tag="TG_key", grants_item="IT_key", consume_on_use=True)
            )
        )
    if supply == "action":
        refund.outcomes[0][1].effects.append(GIVE)
    if supply == "event":
        draft.events[0].effects.insert(0, GIVE)
    check_sources(draft)


def test_block_prefix_order_and_terminal_consumption(draft):
    escape = draft.scenes[0].actions[1]
    effects = escape.outcomes[0][1].effects
    effects[:0] = [GIVE, TAKE]
    check_sources(draft)
    effects[:2] = [TAKE, GIVE]
    with pytest.raises(GateError, match=issues.E_RANGE_DEF) as exc:
        check_sources(draft)
    assert exc.value.issues[0].refs == [escape.id, "IT_key"]
