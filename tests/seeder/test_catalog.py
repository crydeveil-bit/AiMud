"""冻结目录 v1 及开局见证（C0-v2 §5.5、§6.2、§8.1）。"""

import hashlib
from pathlib import Path

import pytest

from aimud.contracts.config import ACTS_TEST_SCALE
from aimud.contracts.entry import witness
from aimud.contracts.enums import ItemKind, ItemTag, Rarity
from aimud.contracts.freeze import canonical_bytes
from aimud.contracts.meta import Catalog, Loadout
from aimud.contracts.oracle import CheckShift, CostDamp, DispShift, ItemInstance
from aimud.contracts.scenario import Scenario
from aimud.sim.matrix import loadouts
from aimud.validator.static import static_checks

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog.model_validate_json((FIXTURES / "catalog/v1.frozen.json").read_bytes())


def test_frozen_catalog(catalog: Catalog) -> None:
    assert catalog.version == "v1"
    # 同版目录内容不可变。任何改价或追加都需要另存新版本。
    assert hashlib.sha256(canonical_bytes(catalog)).hexdigest() == (
        "cd77f2221b79df8f83b6bec50c26e6d3a7791d5d2f49b6b8c66a5b4edc48fdaa"
    )
    assert 24 <= len(catalog.items) <= 32
    assert len({i.name for i in catalog.items}) == len(catalog.items)
    assert all(i.name.strip() and i.description.strip() for i in catalog.items)
    assert {i.rarity for i in catalog.items} == set(Rarity)
    assert {i.kind for i in catalog.items} == set(ItemKind)
    assert {type(m) for i in catalog.items for m in i.numeric} == {CheckShift, CostDamp, DispShift}
    for item in catalog.items:
        catalog.validate_instance(
            ItemInstance(instance_id="sample", item=item.id, uses_left=item.uses)
        )


@pytest.mark.parametrize("tag", list(ItemTag))
def test_each_tag_has_same_witness_in_validator_and_sim(catalog: Catalog, tag: ItemTag) -> None:
    raw = (FIXTURES / "acts/positive_3acts.json").read_bytes()
    data = Scenario.model_validate_json(raw).model_dump(mode="json")
    data["structure"]["entry_hooks"][0]["requires_tag"] = tag
    scenario = Scenario.model_validate(data)
    (hook,) = scenario.structure.entry_hooks
    expected = next(i for i in catalog.items if tag in i.tags and i.price is not None)
    assert witness(hook, catalog) == expected
    assert static_checks(scenario, ACTS_TEST_SCALE, catalog) == []
    strong = loadouts(scenario, catalog)["strong_hook"]
    (item,) = strong.carried
    assert (item.item, item.uses_left) == (expected.id, expected.uses)
    actor, entry, matches = strong.derive(scenario, catalog)
    assert entry.hooks == {hook.id}
    assert matches == {hook.id: item.instance_id}
    assert actor.reserved == (int(expected.kind == ItemKind.consumable),)


def test_retired_key_is_carryable_but_skipped_as_witness(catalog: Catalog) -> None:
    scenario = Scenario.model_validate_json((FIXTURES / "acts/positive_3acts.json").read_bytes())
    (hook,) = scenario.structure.entry_hooks
    (retired,) = [i for i in catalog.items if i.price is None]
    assert catalog.items[:2] == [retired, catalog.lookup("CI_key")]
    assert hook.requires_tag in retired.tags
    assert witness(hook, catalog) == catalog.lookup("CI_key")
    old = ItemInstance(instance_id="kept", item=retired.id, uses_left=retired.uses)
    loadout = Loadout(proficiency=(1,) * 8, erosion_band=0, carried=(old,))
    _, entry, matches = loadout.derive(scenario, catalog)
    assert entry.hooks == {hook.id}
    assert matches == {hook.id: old.instance_id}
