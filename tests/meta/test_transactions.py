"""跨进程陈旧菜单、开局/清理竞争、回合写前记录与增量重放。"""

from concurrent.futures import ThreadPoolExecutor
from multiprocessing import get_context
from multiprocessing.connection import Connection
from pathlib import Path
from threading import Event
from unittest.mock import patch

import pytest
from store_examples import CHECK, LATER, NOW, READ, WIN, Interrupted, interrupt, opened

from aimud.contracts.freeze import ScenarioLoadError, canonical_bytes
from aimud.contracts.issues import E_REPLAY_DIVERGED, E_VERSION_LOCK
from aimud.meta.library import atomic_write
from aimud.runtime.cli import main
from aimud.runtime.logs import read_log


def _play_from_snapshot(path: Path, pipe: Connection) -> None:
    store = opened(path)
    store.load("p")
    pipe.send("ready")
    pipe.recv()
    try:
        store.play("p", WIN, saved_at=LATER)
    except ScenarioLoadError as exc:
        pipe.send(exc.code)
    else:
        pipe.send("committed")


def _pause_new_run(path: Path, pipe: Connection) -> None:
    store = opened(path)

    def pause(dest: Path, data: bytes) -> None:
        atomic_write(dest, data)
        if dest.parent == path / "runs":
            pipe.send(dest.name)
            pipe.recv()

    with patch("aimud.meta.store.atomic_write", pause):
        store.start("p", "micro", oracle_seed=1, saved_at=NOW)


def test_stale_process_cannot_play_or_settle_another_turn(tmp_path: Path) -> None:
    first = opened(tmp_path)
    initial = first.start("p", "micro", oracle_seed=1, saved_at=NOW)
    stale = opened(tmp_path)
    context = get_context("spawn")
    pipe, child = context.Pipe()
    worker = context.Process(target=_play_from_snapshot, args=(tmp_path, child))
    worker.start()
    try:
        assert pipe.poll(20) and pipe.recv() == "ready"
        current = first.play("p", READ, saved_at=NOW)
        pipe.send("go")
        assert pipe.poll(20) and pipe.recv() == E_VERSION_LOCK
        worker.join(20)
        assert worker.exitcode == 0
    finally:
        if worker.is_alive():
            worker.terminate()
            worker.join()
    with pytest.raises(ScenarioLoadError, match=E_VERSION_LOCK):
        stale.finish("p", abandon=True, settled_at=LATER)
    assert stale.load("p") == current
    with pytest.raises(ScenarioLoadError, match="菜单已过期"):
        stale.play_turn("p", WIN, saved_at=LATER, active_ms=1, expected=initial)
    assert stale.play("p", WIN, saved_at=LATER).actions == [READ, WIN]
    assert [row.action for row in read_log(next((tmp_path / "logs").glob("*.jsonl")))[1]] == [
        READ,
        WIN,
    ]


@pytest.mark.parametrize("crash", [True, False])
def test_cleanup_excludes_start_until_commit_or_process_death(tmp_path: Path, crash: bool) -> None:
    stale = opened(tmp_path)
    context = get_context("spawn")
    pipe, child = context.Pipe()
    worker = context.Process(target=_pause_new_run, args=(tmp_path, child))
    worker.start()
    entered = Event()

    def cleanup() -> dict[str, str]:
        entered.set()
        return stale.recover(now=LATER)

    try:
        assert pipe.poll(20)
        path = tmp_path / "runs" / pipe.recv()
        with ThreadPoolExecutor(1) as executor:
            blocked = executor.submit(cleanup)
            try:
                assert entered.wait(10)
                with pytest.raises(TimeoutError):
                    blocked.result(timeout=0.2)
                assert path.exists()
            finally:
                if crash:
                    worker.terminate()
                else:
                    pipe.send("commit")
                worker.join(20)
            if crash:
                assert blocked.result(timeout=10) == {}
                assert not path.exists() and not opened(tmp_path).world.profiles[0].active_run
            else:
                assert worker.exitcode == 0
                with pytest.raises(ScenarioLoadError, match=E_VERSION_LOCK):
                    blocked.result(timeout=10)
                assert path.exists() and not opened(tmp_path).load("p").actions
    finally:
        if worker.is_alive():
            worker.terminate()
            worker.join()


@pytest.mark.parametrize("tail", [0, 33, -1, None])
def test_recover_torn_turn_once_before_terminal_settlement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tail: int | None
) -> None:
    store = opened(tmp_path)
    store.start("p", "micro", oracle_seed=1, saved_at=NOW)
    real_unlink = Path.unlink

    def crash(path: Path, *, missing_ok: bool = False) -> None:
        if path.suffix == ".pending":
            raise Interrupted
        real_unlink(path, missing_ok=missing_ok)

    with monkeypatch.context() as patcher:
        patcher.setattr(Path, "unlink", crash)
        with pytest.raises(Interrupted):
            store.play_turn("p", WIN, saved_at=LATER, active_ms=293)
    path = next((tmp_path / "logs").glob("*.jsonl"))
    original = path.read_bytes()
    header, turn = original.splitlines(keepends=True)
    path.write_bytes(header + turn[:tail])
    restarted = opened(tmp_path)
    endings = []

    def show(package, session):
        assert read_log(path)[1][0].active_ms == 293
        endings.append(session.state.ended)
        assert not restarted.world.history

    assert restarted.recover(now=LATER, show_ending=show) == {}
    assert opened(tmp_path).recover(now=LATER, show_ending=show) == {}
    assert endings == ["ED_true_name"]
    assert len(restarted.world.history) == 1 and path.read_bytes() == original
    assert not path.with_suffix(".pending").exists()


def test_uncommitted_turn_is_discarded_and_damaged_log_does_not_unlock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = opened(tmp_path)
    initial = store.start("p", "micro", oracle_seed=1, saved_at=NOW)
    path = store.run_path(initial.run_id)
    with interrupt(monkeypatch, path, after=False):
        store.play("p", CHECK, saved_at=LATER)
    reopened = opened(tmp_path)
    assert reopened.recover(now=LATER) == {}
    assert reopened.load("p") == initial
    assert read_log(next((tmp_path / "logs").glob("*.jsonl")))[1] == []
    with interrupt(monkeypatch, path, after=True):
        reopened.play("p", WIN, saved_at=LATER)
    pending = next((tmp_path / "logs").glob("*.pending"))
    pending.write_bytes(pending.read_bytes()[:-1])
    reopened = opened(tmp_path)
    assert E_REPLAY_DIVERGED in reopened.recover(now=LATER)["p"]
    assert path.exists() and not reopened.world.history


def test_only_one_step_per_turn_and_full_replay_on_reload(tmp_path: Path) -> None:
    from aimud.runtime import replay

    store = opened(tmp_path)
    store.start("p", "micro", oracle_seed=1, saved_at=NOW)
    with patch.object(replay, "step", wraps=replay.step) as steps:
        view = store.play_turn("p", READ, saved_at=NOW, active_ms=200)
        view.save.actions.clear()
        view.steps[0].log.knowledge_granted.clear()
        store.play("p", CHECK, saved_at=LATER)
        latest = store.play("p", WIN, saved_at=LATER)
        assert latest.actions == [READ, CHECK, WIN] and steps.call_count == 3
        assert store.load("p") == latest and steps.call_count == 6


def test_cli_recovers_unshown_ending_before_auto_settlement(tmp_path: Path, capsys) -> None:
    root = tmp_path / "world"
    store = opened(root)
    store.start("p", "micro", oracle_seed=1, saved_at=NOW)
    store.play("p", WIN, saved_at=NOW)
    package = tmp_path / "play.json"
    catalog = tmp_path / "catalog.json"
    package.write_bytes(canonical_bytes(store.packages["micro"]))
    catalog.write_bytes(canonical_bytes(store.catalog))
    assert main(["play", str(package), "--catalog", str(catalog), "--world", str(root)]) == 0
    out = capsys.readouterr().out
    assert out.index("恢复终局") < out.index("【结局：") < out.index("已恢复并结清上一局")
    assert len(opened(root).world.history) == 1
