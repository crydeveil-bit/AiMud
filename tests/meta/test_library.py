"""发行包清单、目录兼容和不可变对象的原子切换。"""

import hashlib
from pathlib import Path

import pytest
import rfc8785
from store_examples import CATALOG, CONFIG, NOW, SOURCE, WIN, interrupt, opened, package, spec

from aimud.contracts import issues
from aimud.contracts.freeze import ScenarioLoadError, canonical_bytes
from aimud.contracts.meta import Catalog, MetaConfig
from aimud.meta.operations import create_profile
from aimud.meta.store import Store


def _catalog(version: str, *prices: int | None) -> Catalog:
    return Catalog.model_validate(
        {
            "version": version,
            "items": [
                {
                    "id": f"CI_key{i}",
                    "name": "钥匙",
                    "description": "钥匙",
                    "tags": ["TG_key"],
                    "kind": "passive",
                    "numeric": [],
                    "rarity": "common",
                    "price": price,
                }
                for i, price in enumerate(prices)
            ],
        }
    )


def test_jcs_library_digest_and_stable_id(tmp_path: Path) -> None:
    a, b = package("alpha"), package("beta")
    store = Store(tmp_path, CATALOG, CONFIG, [b, a])
    encoded = rfc8785.dumps({"alpha": a.sha256, "beta": b.sha256})
    assert store.world.library_sha256 == hashlib.sha256(encoded).hexdigest()
    assert (tmp_path / "library" / f"{store.world.library_sha256}.json").read_bytes() == encoded
    assert Store(tmp_path, CATALOG, CONFIG, [a, b]).world == store.world
    with pytest.raises(ScenarioLoadError):
        Store(tmp_path, CATALOG, CONFIG, [a, b, b])
    with pytest.raises(ScenarioLoadError):
        Store(tmp_path, CATALOG, CONFIG, [a])
    assert store.upgrade(packages=[a]) == ("beta",)
    assert store.packages == {"alpha": a}
    assert (tmp_path / "packages" / f"{b.sha256}.json").read_bytes() == canonical_bytes(b)


def test_formal_store_accepts_only_verified_play_packages(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        Store(tmp_path, CATALOG, CONFIG, [SOURCE.scenario])
    damaged = package().model_copy(update={"sha256": "0" * 64})
    with pytest.raises(ScenarioLoadError) as err:
        Store(tmp_path, CATALOG, CONFIG, [damaged])
    assert err.value.code == issues.E_HASH_MISMATCH
    assert not (tmp_path / "world.json").exists()


@pytest.mark.parametrize("version", ["../outside", "A" * 512])
def test_untrusted_catalog_version_cannot_escape_or_overflow_filename(
    tmp_path: Path, version: str
) -> None:
    catalog = Catalog(version=version, items=[])
    store = Store(tmp_path, catalog, CONFIG, [])
    assert len(list((tmp_path / "catalog").glob("*.frozen.json"))) == 1
    assert store.world == Store(tmp_path, catalog, CONFIG, []).world


def test_upgrade_forbidden_even_with_other_profile_or_missing_checkpoint(tmp_path: Path) -> None:
    store = opened(tmp_path)
    store.commit(create_profile(store.world, spec("q"), CONFIG))
    save = store.start("q", "micro", oracle_seed=3, saved_at=NOW)
    before = store.world_path.read_bytes()
    store.run_path(save.run_id).unlink()
    assert "q" in store.recover(now=NOW)
    for change in (
        {"catalog": _catalog("v2", 1)},
        {"packages": []},
        {"config": MetaConfig(version="3")},
        {"executor_version": "3"},
    ):
        with pytest.raises(ScenarioLoadError) as err:
            store.upgrade(**change)
        assert err.value.code == issues.E_ACTIVE_RUN_UPGRADE
    with pytest.raises(ScenarioLoadError) as err:
        Store(tmp_path, CATALOG, CONFIG, [])
    assert err.value.code == issues.E_ACTIVE_RUN_UPGRADE
    assert store.world_path.read_bytes() == before


@pytest.mark.parametrize("after", [False, True])
def test_world_replacement_switches_exactly_one_complete_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, after: bool
) -> None:
    store = opened(tmp_path)
    old = store.packages["micro"]
    new = package(title="再版")
    catalog = _catalog("v2", 1)
    config = MetaConfig(version="r2")
    with interrupt(monkeypatch, store.world_path, after=after):
        store.upgrade(packages=[new], catalog=catalog, config=config)
    # 不可变对象必须先于 world 写入，原包不会被改写。
    for p in (new, old):
        assert (tmp_path / "packages" / f"{p.sha256}.json").read_bytes() == canonical_bytes(p)
    if not after:
        assert opened(tmp_path).world == store.world
        opened(tmp_path).upgrade(packages=[new], catalog=catalog, config=config)
    restarted = Store(tmp_path, catalog, config, [new])
    with pytest.raises(ScenarioLoadError):
        opened(tmp_path)
    assert restarted.start("p", "micro", oracle_seed=1, saved_at=NOW).package_sha256 == new.sha256


def test_mid_publication_crash_does_not_activate_partial_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = opened(tmp_path)
    new = package("new")
    with interrupt(monkeypatch, tmp_path / "packages" / f"{new.sha256}.json"):
        store.upgrade(packages=[new], catalog=_catalog("v2", 5))
    assert opened(tmp_path).world == store.world
    assert "new" not in opened(tmp_path).packages


def test_witness_identity_not_price_controls_retained_package(tmp_path: Path) -> None:
    v1 = _catalog("v1", 10, 20)
    legacy = package(catalog=v1)
    plain = package("plain")
    store = Store(tmp_path, v1, CONFIG, [legacy, plain])
    store.commit(create_profile(store.world, spec("p"), CONFIG))
    v2 = _catalog("v2", 30, 5, 1)
    assert store.upgrade(catalog=v2) == ()
    store = Store(tmp_path, v2, CONFIG, [legacy, plain])
    assert store.packages["micro"].catalog_version == "v1"
    assert store.start("p", "micro", oracle_seed=1, saved_at=NOW).catalog_version == "v2"
    store.finish("p", abandon=True, settled_at=NOW)
    v3 = _catalog("v3", None, 5, 1)
    assert store.upgrade(catalog=v3) == ("micro",)
    assert store.packages == {"plain": plain}
    with pytest.raises(ValueError):
        store.start("p", "micro", oracle_seed=2, saved_at=NOW)
    fresh = package(catalog=v3)
    assert store.upgrade(packages=[fresh, plain]) == ()
    assert store.packages == {"plain": plain, "micro": fresh}
    v4 = _catalog("v4", None, None, None)
    assert store.upgrade(catalog=v4) == ("micro",)
    assert Store(tmp_path, v4, CONFIG, [plain]).world == store.world


def test_bad_catalog_semantics_or_same_version_content_rejected(tmp_path: Path) -> None:
    catalog = _catalog("v1", 5, 3)
    store = Store(tmp_path, catalog, CONFIG, [package(catalog=catalog)])
    before = store.world_path.read_bytes()
    invalid = _catalog("v2", 5, 3).model_dump(mode="json")
    invalid["items"][0]["tags"] = ["TG_light"]
    for c in (Catalog.model_validate(invalid), _catalog("v1", 9, 3), _catalog("v2", 3)):
        with pytest.raises(ValueError):
            store.upgrade(catalog=c)
    with pytest.raises(ValueError):
        store.upgrade(config=MetaConfig(HEAL_BASE=31))
    assert store.world_path.read_bytes() == before


@pytest.mark.parametrize("changed", ["xp_key", "reward_key"])
def test_unchanged_ids_cannot_reset_claim_keys(tmp_path: Path, changed: str) -> None:
    store = opened(tmp_path)
    before = store.world_path.read_bytes()
    with pytest.raises(ScenarioLoadError) as err:
        store.upgrade(packages=[package(changed_key=changed)])
    assert changed in err.value.message
    assert store.world_path.read_bytes() == before


def test_upgraded_scenario_does_not_reaward_first_clear_or_main_arc(tmp_path: Path) -> None:
    store = opened(tmp_path)
    rewards = []
    for title in ("首版", "再版"):
        store.upgrade(packages=[package(title=title)])
        store.start("p", "micro", oracle_seed=77, saved_at=NOW)
        store.play("p", WIN, saved_at=NOW)
        rewards.append(store.finish("p", abandon=False, settled_at=NOW).points_delta)
    assert rewards[0] > rewards[1]
    assert store.world.main_arc == 1 and len(store.world.first_clears) == 1


def test_changed_frozen_archive_or_selected_package_not_repaired(tmp_path: Path) -> None:
    old = _catalog("v1", 1, 2)
    p = package(catalog=old)
    store = Store(tmp_path, old, CONFIG, [p])
    new = _catalog("v2", 4, 3)
    store.upgrade(catalog=new)
    frozen = tmp_path / "catalog" / "v1.frozen.json"
    saved = frozen.read_bytes()
    tampered = canonical_bytes(_catalog("v1", 12, 2))
    frozen.write_bytes(tampered)
    with pytest.raises(ScenarioLoadError) as err:
        Store(tmp_path, new, CONFIG, [p])
    assert err.value.code == issues.E_HASH_MISMATCH and frozen.read_bytes() == tampered
    frozen.write_bytes(saved)
    path = tmp_path / "packages" / f"{p.sha256}.json"
    path.write_bytes(b"{}")
    with pytest.raises(ScenarioLoadError) as err:
        Store(tmp_path, new, CONFIG, [p])
    assert err.value.code == issues.E_HASH_MISMATCH and path.read_bytes() == b"{}"


@pytest.mark.parametrize("changed", ["xp_key", "reward_key"])
def test_relisting_keeps_keys_of_already_settled_packages(tmp_path: Path, changed: str) -> None:
    store = opened(tmp_path)
    store.start("p", "micro", oracle_seed=77, saved_at=NOW)
    store.play("p", WIN, saved_at=NOW)
    store.finish("p", abandon=False, settled_at=NOW)
    store.upgrade(packages=[])
    before = store.world_path.read_bytes()
    with pytest.raises(ScenarioLoadError) as err:
        store.upgrade(packages=[package(changed_key=changed)])
    assert changed in err.value.message and store.world_path.read_bytes() == before
    assert store.upgrade(packages=[package(title="重印")]) == ()
