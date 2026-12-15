"""断点重开的 T 额度归属实际写作版本。补丁只在同一结构基线上重放。"""

from pathlib import Path

import pytest

from aimud.contracts.pipeline import SeedCard, content_digest
from aimud.orchestrator import diagnostics
from aimud.orchestrator.checkpoints import Checkpoints, Ref

INPUT = "1" * 64
BASE = {
    "prompts/S1/intent.v1.md": "a" * 64,
    "prompts/G6/render.v2.md": "b" * 64,
    "prompts/M8/patch.v2.md": "c" * 64,
    "prompts/M9/critic.v1.md": "d" * 64,
    "src/aimud/runtime/game.py": "e" * 64,
    "src/aimud/compiler/g6_guidance.py": "f" * 64,
}


def _checkpoint(root: Path) -> Checkpoints:
    store = Checkpoints(root, INPUT)
    state = store.state
    state.versions = BASE.copy()
    state.entries = {
        key: Ref(layer=key.partition("/")[0], digest="7" * 64, parents=["8" * 64])
        for key in ("G1/S1", "G5.5", "G6", "G7")
    }
    state.retries.update(T=6, L2=2)
    state.text_retries.update(text=3, blind=3)
    state.spent, state.pending_usd = 0.34, 0.29
    state.repairs = ["4" * 64]
    store.flush()
    return store


def _resume(root: Path, monkeypatch: pytest.MonkeyPatch, versions: dict[str, str]) -> Checkpoints:
    monkeypatch.setattr(diagnostics, "versions", lambda: versions)
    diagnostics.Audit(Checkpoints(root, INPUT), "run").dependencies()
    return Checkpoints(root, INPUT)


@pytest.mark.parametrize(
    "path",
    ["prompts/G6/render.v2.md", "prompts/S1/intent.v1.md", "src/aimud/compiler/g6_guidance.py"],
)
def test_writer_revision_and_reversion_preserve_each_cap(tmp_path, monkeypatch, path):
    _checkpoint(tmp_path)
    new = BASE | {path: "0" * 64}
    current = _resume(tmp_path, monkeypatch, new)
    assert current.state.text_total == 0 and not current.state.text_retries
    assert current.state.prior_retries == 6 and current.state.candidate == 2
    current.state.retries["T"] = 3
    current.state.text_retries["text"] = 3
    current.flush()
    assert _resume(tmp_path, monkeypatch, new).state.text_total == 3
    previous = _resume(tmp_path, monkeypatch, BASE)
    assert previous.state.text_total == 6
    assert previous.state.prior_retries == 9 and previous.state.retries == {"L2": 2}
    latest = _resume(tmp_path, monkeypatch, new)
    assert latest.state.text_total == 3 and latest.state.prior_retries == 9
    assert (latest.state.spent, latest.state.pending_usd) == (0.34, 0.29)


@pytest.mark.parametrize(
    "path", ["prompts/M9/critic.v1.md", "prompts/M8/patch.v2.md", "src/aimud/runtime/game.py"]
)
def test_review_or_runtime_change_cannot_restart_total_quota(tmp_path, monkeypatch, path):
    _checkpoint(tmp_path)
    state = _resume(tmp_path, monkeypatch, BASE | {path: "0" * 64}).state
    assert state.text_total == 6 and state.candidate == 1
    assert {"G1/S1", "G5.5", "G6"} <= state.entries.keys()
    assert ("G7" in state.entries) == path.startswith("src/aimud/runtime/")
    assert state.repairs == ["4" * 64]
    if not path.startswith("prompts/M8/"):
        assert state.text_retries == {"text": 3, "blind": 3}


def test_structure_invalidation_archives_patch_without_discarding_ledger(tmp_path, monkeypatch):
    store = _checkpoint(tmp_path)
    state = _resume(tmp_path, monkeypatch, BASE | {"prompts/S1/intent.v1.md": "0" * 64}).state
    assert not state.entries and not state.repairs
    assert state.retired_repairs == [store.state.repairs]
    assert state.prior_retries == 6 and state.retries["L2"] == 2


def test_missing_merge_reuses_same_patch_until_parent_changes(tmp_path):
    store = _checkpoint(tmp_path)
    store.invalidate(["G5.5", "G6", "G7"])
    assert store.state.repair_base == content_digest(["8" * 64])
    assert store.load("G5.5", SeedCard, ["8" * 64]) is None
    assert store.state.repairs == ["4" * 64]
    assert store.load("G5.5", SeedCard, ["9" * 64]) is None
    assert not Checkpoints(tmp_path, INPUT).state.repairs
    assert store.state.retired_repairs == [["4" * 64]]


def test_interrupted_patch_retirement_keeps_committed_chain(tmp_path):
    store = _checkpoint(tmp_path)
    with pytest.raises(KeyboardInterrupt), store.publication():
        store.invalidate(["G4/SC_gate", "G5.5"])
        assert not store.state.repairs
        raise KeyboardInterrupt
    assert not store.state.retired_repairs and store.state.repairs == ["4" * 64]
    assert store.state == Checkpoints(tmp_path, INPUT).state
