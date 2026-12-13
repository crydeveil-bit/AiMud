"""World 提交顺序、逐回合覆盖及结算恢复的断电边界。"""

import json
import os
from pathlib import Path

import pytest
from store_examples import (
    CATALOG,
    CHECK,
    CONFIG,
    LATER,
    NOW,
    READ,
    WIN,
    Interrupted,
    interrupt,
    opened,
    spec,
)

from aimud.contracts import issues
from aimud.contracts.freeze import ScenarioLoadError
from aimud.contracts.interpreter_api import IllegalAction
from aimud.meta.operations import create_profile
from aimud.meta.settlement import HeirRequired
from aimud.runtime.replay import advance


def test_crash_after_run_before_lock_deletes_only_orphans(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = opened(tmp_path)
    store.commit(create_profile(store.world, spec("q"), CONFIG))
    active = store.start("q", "micro", oracle_seed=91, saved_at=NOW)
    before = store.world_path.read_bytes()
    with interrupt(monkeypatch, store.world_path):
        store.start("p", "micro", oracle_seed=33, saved_at=NOW)
    assert len(list((tmp_path / "runs").glob("*.json"))) == 2
    restarted = opened(tmp_path)
    assert restarted.recover(now=LATER) == {}
    assert restarted.world_path.read_bytes() == before
    assert restarted.load("q") == active
    assert list((tmp_path / "runs").glob("*.json")) == [store.run_path(active.run_id)]
    restarted.start("p", "micro", oracle_seed=55, saved_at=LATER)


@pytest.mark.parametrize("after", [False, True])
def test_each_atomic_turn_replays_from_exactly_one_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, after: bool
) -> None:
    store = opened(tmp_path)
    save = store.start("p", "micro", oracle_seed=1, saved_at=NOW)
    path = store.run_path(save.run_id)
    for action in (READ, CHECK, WIN):
        expected = advance(save, store.packages["micro"], CATALOG, CONFIG, action, saved_at=LATER)
        with interrupt(monkeypatch, path, after=after):
            store.play("p", action, saved_at=LATER)
        store = opened(tmp_path)
        assert store.load("p") == (expected if after else save)
        if not after:
            assert store.play("p", action, saved_at=LATER) == expected
        save = expected
        assert list((tmp_path / "runs").glob("*")) == [path]
    assert save.oracle_answers[1]
    with pytest.raises(ValueError):
        store.finish("p", abandon=True, settled_at=NOW)
    assert not store.world.history
    assert store.recover(now=LATER) == {}
    (record,) = store.world.history
    assert record.ending == "ED_true_name" and record.points_delta > 0
    assert not path.exists() and store.world.main_arc == 1
    assert store.recover(now=LATER) == {} and len(store.world.history) == 1


def test_bad_action_or_unsynced_checkpoint_cannot_overwrite_previous_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = opened(tmp_path)
    save = store.start("p", "micro", oracle_seed=1, saved_at=NOW)
    path = store.run_path(save.run_id)
    old = path.read_bytes()
    with pytest.raises(IllegalAction):
        store.play("p", "AC_platform__descend", saved_at=LATER)
    with pytest.raises(ValueError):
        store.play("p", READ, saved_at="yesterday")

    def crash(fd: int) -> None:
        assert os.fstat(fd).st_size > 0
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", crash)
        with pytest.raises(Interrupted):
            store.play("p", READ, saved_at=LATER)
    assert path.read_bytes() == old and store.load("p") == save
    assert not list(path.parent.glob("*.tmp"))


@pytest.mark.parametrize("abandon", [False, True])
@pytest.mark.parametrize("after", [False, True])
def test_world_replacement_survives_crash_without_duplicate_rewards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, abandon: bool, after: bool
) -> None:
    store = opened(tmp_path)
    save = store.start("p", "micro", oracle_seed=21, saved_at=NOW)
    if not abandon:
        store.play("p", WIN, saved_at=NOW)
    with interrupt(monkeypatch, store.world_path, after=after):
        store.finish("p", abandon=abandon, settled_at=NOW)
    path = store.run_path(save.run_id)
    assert path.exists()
    restarted = opened(tmp_path)
    assert len(restarted.world.history) == int(after)
    if not after:
        assert restarted.load("p").settled_at == NOW
        with pytest.raises(ValueError):
            restarted.play("p", READ, saved_at=LATER)
    assert restarted.recover(now=LATER) == {}
    (summary,) = restarted.world.history
    assert summary.settled_at == NOW and summary.run_id == save.run_id
    assert summary.ending == ("ABANDON" if abandon else "ED_true_name")
    assert restarted.world.profiles[0].points == summary.points_delta
    assert not path.exists() and not restarted.world.profiles[0].active_run
    assert opened(tmp_path).recover(now=LATER) == {}
    assert opened(tmp_path).world == restarted.world


def test_hardcore_heir_needed_then_restored_after_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = opened(tmp_path, hardcore=True)
    old = store.world.profiles[0].model_copy(update={"erosion": 7, "points": 100})
    store.commit(store.world.model_copy(update={"profiles": [old]}))
    save = store.start("p", "micro", oracle_seed=9, saved_at=NOW)
    with pytest.raises(HeirRequired):
        store.finish("p", abandon=True, settled_at=NOW)
    store = opened(tmp_path)
    assert "继承人" in store.recover(now=LATER)["p"]
    assert store.world.profiles[0].active_run == save.run_id
    with interrupt(monkeypatch, store.world_path):
        store.finish("p", abandon=True, settled_at=LATER, heir=spec("child"))
    store = opened(tmp_path)
    assert store.load("p").heir == spec("child")
    assert store.recover(now=LATER) == {}
    retired, child = store.world.profiles
    assert retired.status == "retired" and child.hardcore and child.points == 40
    assert child.profile_id == "child" and store.world.history[0].settled_at == NOW
    assert opened(tmp_path).recover(now=LATER) == {}
    assert len(opened(tmp_path).world.profiles) == 2


def test_missing_run_requires_confirmation_and_does_not_unlock_others(tmp_path: Path) -> None:
    store = opened(tmp_path)
    save = store.start("p", "micro", oracle_seed=5, saved_at=NOW)
    locked = store.world.profiles[0]
    with pytest.raises(ValueError):
        store.commit(
            store.world.model_copy(update={"profiles": [locked.model_copy(update={"points": 3})]})
        )
    store.commit(create_profile(store.world, spec("q"), CONFIG))
    other = store.start("q", "micro", oracle_seed=10, saved_at=NOW)
    path = store.run_path(save.run_id)
    contents = path.read_bytes()
    path.unlink()
    restarted = opened(tmp_path)
    assert "局存档缺失" in restarted.recover(now=LATER)["p"]
    assert restarted.world.profiles[0].active_run == save.run_id
    path.write_bytes(contents)
    assert restarted.recover(now=LATER) == {} and restarted.load("p") == save
    with pytest.raises(ValueError):
        restarted.finish_missing("p", settled_at=LATER)
    path.unlink()
    summary = restarted.finish_missing("p", settled_at=LATER)
    assert summary.ending == "ABANDON" and summary.reason == "局存档缺失"
    assert summary.points_delta == 0 and summary.erosion_delta == 3
    assert restarted.load("q") == other and restarted.world.profiles[0].active_run is None


@pytest.mark.parametrize(
    ("field", "bad", "code"),
    [
        ("catalog_version", "wrong", issues.E_VERSION_LOCK),
        ("rules_version", "wrong", issues.E_VERSION_LOCK),
        ("contracts_version", "wrong", issues.E_VERSION_LOCK),
        ("schema_version", "1.0", issues.E_VERSION_LOCK),
        ("package_sha256", "0" * 64, issues.E_VERSION_LOCK),
        ("checkpoint_sha256", "0" * 64, issues.E_REPLAY_DIVERGED),
        ("oracle_answers", [], issues.E_REPLAY_DIVERGED),
        ("run_id", "other", issues.E_REPLAY_DIVERGED),
        ("settled_at", LATER, issues.E_REPLAY_DIVERGED),
        ("heir", spec("child").model_dump(mode="json"), issues.E_REPLAY_DIVERGED),
    ],
)
def test_corrupted_save_is_read_only_even_for_abandon(
    tmp_path: Path, field: str, bad: object, code: str
) -> None:
    store = opened(tmp_path)
    save = store.start("p", "micro", oracle_seed=2, saved_at=NOW)
    store.play("p", CHECK, saved_at=LATER)
    path = store.run_path(save.run_id)
    path.write_text(json.dumps(json.loads(path.read_bytes()) | {field: bad}))
    before = (path.read_bytes(), store.world_path.read_bytes())
    assert code in store.recover(now=LATER)["p"]
    with pytest.raises(ScenarioLoadError) as exc:
        store.finish("p", abandon=True, settled_at=LATER)
    assert exc.value.code == code
    with pytest.raises(ValueError):
        store.finish_missing("p", settled_at=NOW)
    assert (path.read_bytes(), store.world_path.read_bytes()) == before


def test_stale_store_cannot_roll_back_world(tmp_path: Path) -> None:
    stale = opened(tmp_path)
    fresh = opened(tmp_path)
    fresh.start("p", "micro", oracle_seed=1, saved_at=NOW)
    with pytest.raises(ScenarioLoadError):
        stale.commit(stale.world)
    assert opened(tmp_path).world == fresh.world


def test_upgraded_xp_table_is_used_for_every_checkpoint(tmp_path: Path) -> None:
    from aimud.contracts.meta import MetaConfig
    from aimud.meta.store import Store

    store = opened(tmp_path)
    new = MetaConfig(version="next", XP_PER_LEVEL=(10, 12, 15, 19))
    store.upgrade(config=new)
    # 第 2 档现在升档需 15 点，原版 8 点上限不再适用。
    xp = (8,) + (0,) * 7
    profile = store.world.profiles[0].model_copy(update={"proficiency_xp": xp})
    store.commit(store.world.model_copy(update={"profiles": [profile]}))
    initial = store.start("p", "micro", oracle_seed=11, saved_at=NOW)
    assert initial.profile_at_entry.proficiency_xp == xp
    updated = store.play("p", READ, saved_at=LATER)
    resumed = Store(tmp_path, CATALOG, new, list(store.packages.values()))
    assert resumed.load("p") == updated
    resumed.play("p", WIN, saved_at=LATER)
    resumed.finish("p", abandon=False, settled_at=LATER)
    assert resumed.world.profiles[0].proficiency_xp == xp
