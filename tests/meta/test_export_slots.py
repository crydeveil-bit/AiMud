"""中档普通物品按角色、作品及槽位发放。用真实动作重放覆盖堆叠和跨结局领取。"""

import json
from pathlib import Path

import pytest
import rfc8785
from _settlement_cases import CAT, CONFIG, D, add, finish, package, profile, world
from pydantic import ValidationError
from store_examples import NOW, WIN, interrupt, opened

from aimud.contracts.freeze import canonical_bytes
from aimud.contracts.hashing import stable_hash
from aimud.contracts.meta import World
from aimud.contracts.play import PlayPackage
from aimud.meta.store import Store


def _goods(sid: str = "station") -> PlayPackage:
    def edit(d: D) -> None:
        d["meta"].update(scale="medium", id=sid)
        items = d["qualities"]["items"]
        grants = []
        for slot, item in [
            ("IT_a", "CI_pass"),
            ("IT_b", "CI_pass"),
            ("IT_oil", "CI_oil"),
            ("IT_lamp", "CI_relic"),
        ]:
            items.append({**items[0], "id": slot, "exportable": item, "max": 2})
            grants.append(dict(type="give_item", var=slot, count=2))
        add(d, "take", *grants)

    return package(edit)


def test_legacy_world_round_trip_and_first_write_preserve_canonical_bytes(tmp_path: Path) -> None:
    original = opened(tmp_path)
    original.start("p", "micro", oracle_seed=0, saved_at=NOW)
    original.play("p", WIN, saved_at=NOW)
    summary = original.finish("p", abandon=False, settled_at=NOW)
    data = json.loads(original.world_path.read_bytes())
    data.pop("exports_claimed", None)
    legacy = rfc8785.dumps(data)
    original.world_path.write_bytes(legacy)
    reopened = opened(tmp_path)
    assert not reopened.world.exports_claimed
    assert reopened.world.history == [summary]
    assert canonical_bytes(reopened.world) == legacy
    reopened.start("p", "micro", oracle_seed=1, saved_at=NOW)
    assert b'"exports_claimed"' not in reopened.world_path.read_bytes()


def test_claim_keys_must_be_unique_and_reference_real_profiles_and_item_slots() -> None:
    data = world(profile()).model_dump()
    claim = dict(profile_id="main", scenario_id="station", slot="IT_a")
    for bad in ([claim, claim], [claim | {"profile_id": "gone"}], [claim | {"slot": "CI_pass"}]):
        with pytest.raises(ValidationError):
            World.model_validate(data | {"exports_claimed": bad})


def test_first_export_is_per_slot_not_stack_or_catalog_id() -> None:
    pkg = _goods()
    fresh = world(profile(), profile(profile_id="second"))
    result, row = finish(fresh, "clue", "take", "survive", pkg=pkg)
    assert not fresh.exports_claimed
    assert row.items_gained == [f"{stable_hash('r', 'export', k, 0):x}" for k in ("IT_a", "IT_b")]
    assert [c.slot for c in result.exports_claimed] == ["IT_a", "IT_b"]
    assert not result.first_clears and not result.relics_claimed

    # 先撤离只发普通品。存档还原后，隐藏结局仅能领尚未发放的稀有品与遗物。
    restored = World.model_validate_json(canonical_bytes(result))
    result, row = finish(restored, "clue", "take", "secret", pkg=pkg, run_id="r2")
    assert len(row.items_gained) == 2
    assert [i.item for i in result.profiles[0].inventory] == [
        "CI_pass",
        "CI_pass",
        "CI_oil",
        "CI_relic",
    ]
    assert len(result.relics_claimed) == 1 and len(result.exports_claimed) == 3
    result, row = finish(result, "clue", "take", "secret", pkg=pkg, run_id="r3")
    assert not row.items_gained

    # 遗物沿用世界级领取记录。普通品不跨角色、作品共用名额。
    result, row = finish(result, "clue", "take", "secret", pkg=pkg, run_id="r4", pid="second")
    assert len(row.items_gained) == 3
    assert len(result.relics_claimed) == 1 and len(result.exports_claimed) == 6
    result, row = finish(result, "clue", "take", "secret", pkg=_goods("pier"), run_id="r5")
    assert len(row.items_gained) == 4
    assert len(result.relics_claimed) == 2 and len(result.exports_claimed) == 9


@pytest.mark.parametrize("ending", ["dead", "lost", "fail"])
def test_failed_run_cannot_gain_or_spend_export_claims(ending: str) -> None:
    pkg = _goods()
    result, row = finish(world(profile()), "clue", "take", ending, pkg=pkg)
    assert not row.items_gained and not result.exports_claimed and not result.relics_claimed
    result, row = finish(result, "clue", "take", "survive", pkg=pkg, run_id="r2")
    assert len(row.items_gained) == 2


@pytest.mark.parametrize("after", [False, True])
def test_inventory_and_claims_survive_an_interrupted_settlement_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, after: bool
) -> None:
    pkg = _goods()
    store = Store(tmp_path, CAT, CONFIG, [pkg])
    store.commit(store.world.model_copy(update={"profiles": [profile()]}))
    store.start("main", "station", oracle_seed=0, saved_at=NOW)
    for name in ("take", "survive"):
        store.play("main", "AC_platform__" + name, saved_at=NOW)
    with interrupt(monkeypatch, store.world_path, after=after):
        store.finish("main", abandon=False, settled_at=NOW)
    store = Store(tmp_path, CAT, CONFIG, [pkg])
    assert (
        len(store.world.exports_claimed)
        == len(store.world.profiles[0].inventory)
        == (2 if after else 0)
    )
    assert store.recover(now=NOW) == {}
    assert store.recover(now=NOW) == {}
    assert len(store.world.exports_claimed) == len(store.world.profiles[0].inventory) == 2
    (summary,) = store.world.history
    assert summary.points_earned == 0 and not store.world.first_clears
