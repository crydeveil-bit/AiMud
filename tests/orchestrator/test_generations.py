"""断点重开的 T 额度归属实际写作版本。补丁只在同一结构基线上重放。"""

import json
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


def test_adding_writer_files_does_not_refresh_older_pre_upgrade_cap(tmp_path, monkeypatch):
    store = _checkpoint(tmp_path)
    # 旧程序只对当时存在的写作模块取摘要。
    store.state.writer = content_digest(
        [BASE[p] for p in diagnostics._G6_WRITERS + diagnostics._S1_WRITERS if p in BASE]
    )
    store.flush()
    new = BASE | {
        "src/aimud/compiler/inscriptions.py": "0" * 64,
        "src/aimud/compiler/planner/draft.py": "1" * 64,
    }
    assert _resume(tmp_path, monkeypatch, new).state.text_total == 0
    assert _resume(tmp_path, monkeypatch, BASE).state.text_total == 6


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


def test_probe_render_and_shared_gate_update_keeps_paid_fragments_pending_recheck(
    tmp_path, monkeypatch
):
    probe = Path(__file__).resolve().parents[2] / (
        "docs/reports/live-compile-2026-12-14/v4-live-medium-s1-probe"
    )
    events = [json.loads(line) for line in (probe / "events.jsonl").read_bytes().splitlines()]
    update = next(e for e in events if e["event"] == "dependencies" and e["candidate"] == 2)
    # 归档末态早已清空这些指针。用实际失效清单和第一代重试记录重建更新前的索引。
    store = Checkpoints(tmp_path, INPUT)
    state = store.state
    current = json.loads((probe / "checkpoints.json").read_bytes())["versions"]
    state.versions = current | dict.fromkeys(update["changed"], "0" * 64)
    state.entries = {
        key: Ref(layer=key.partition("/")[0], digest="7" * 64, parents=["8" * 64])
        for key in update["invalidated"]
    }
    state.retries = {
        e["scope"]: e["attempt"] for e in events if e["event"] == "retry" and e["candidate"] == 1
    }
    halted = "G6/SC_ruler"
    state.exhausted[halted] = ("1" * 64, "stale")
    state.scene_feedback[halted] = "old hint"
    state.spent, state.pending_usd = 0.200156496, 0.032433
    store.flush()
    resumed = _resume(tmp_path, monkeypatch, current).state
    assert len(resumed.entries) == 21 and resumed.entries == state.entries
    assert resumed.spent == state.spent and resumed.pending_usd == state.pending_usd
    assert not resumed.exhausted and not resumed.scene_feedback and halted not in resumed.retries
    assert resumed.prior_retries == 3 and sum(resumed.retries.values()) == 9


@pytest.mark.parametrize(
    ("path", "retained"),
    [
        ("src/aimud/llm/adapters.py", {"G1/S1", "G5.5", "G6"}),
        ("src/aimud/compiler/planner/evidence.py", {"G1/S1", "G5.5"}),
        ("src/aimud/compiler/inscriptions.py", {"G1/S1", "G5.5"}),
        ("src/aimud/orchestrator/pipeline.py", set()),
        ("src/aimud/compiler/planner/draft.py", set()),
    ],
)
def test_merged_draft_never_skips_generation_or_review_dependencies(
    tmp_path, monkeypatch, path, retained
):
    store = _checkpoint(tmp_path)
    store.state.versions[path] = "9" * 64
    store.flush()
    state = _resume(tmp_path, monkeypatch, BASE | {path: "0" * 64}).state
    assert state.entries.keys() == retained
    if path.endswith(("adapters.py", "evidence.py")):
        assert state.text_total == 6


def test_replanning_after_gate_change_can_still_recheck_author(tmp_path, monkeypatch):
    path = "src/aimud/text_gates/narrative.py"
    store = _checkpoint(tmp_path)
    store.state.versions[path] = "9" * 64
    store.state.rejected = {"b" * 64: "menu"}
    store.invalidate(["G5.5", "G6", "G7"])
    updated = _resume(tmp_path, monkeypatch, BASE | {path: "0" * 64}).state
    assert set(updated.entries) == {"G1/S1"} and updated.rejected == store.state.rejected


def test_new_gate_rejecting_cached_s1_discards_children_and_consumes_l4(tmp_path):
    from aimud.compiler.planner.semantic import Semantic
    from aimud.contracts import issues
    from aimud.llm import FakeLLMClient
    from aimud.orchestrator import compile_scenario
    from compiler.sample import CATALOG, SPEC
    from planner.test_semantic import offline_semantic

    opts = dict(catalog=CATALOG, workdir=tmp_path, run_id="validate", engine="v2")
    paused = compile_scenario(
        SPEC, llm_client=FakeLLMClient([offline_semantic(SPEC), TimeoutError()]), **opts
    )
    assert paused.stage == "G6"
    folder = tmp_path / "validate"
    store = Checkpoints(folder, json.loads((folder / "checkpoints.json").read_bytes())["inputs"])
    state = store.state
    assert "G5.5" in state.entries
    # 摘要完全正确，但按新版 S1 语义不再合格的旧产物。
    original = store.load("G1/S1", Semantic, state.entries["G1/S1"].parents)
    old = offline_semantic(SPEC)
    old["truth"]["agenda"] = ""
    invalid = Semantic.model_validate(old)
    state.versions["src/aimud/compiler/planner/evidence.py"] = "0" * 64
    state.repairs = ["b" * 64]
    store.save(
        "G1/S1",
        original.model_copy(update={"content": invalid, "content_hash": content_digest(invalid)}),
    )
    client = FakeLLMClient([TimeoutError()])
    result = compile_scenario(SPEC, llm_client=client, **opts)
    assert result.stage == "G1" and result.retries == 1
    assert client.calls[0].prompt_version == "S1/intent.v1"
    assert issues.E_SEED_EMPTY in json.loads(client.calls[0].user_prompt)["feedback"]
    updated = Checkpoints(folder, state.inputs).state
    assert set(updated.entries) == {"G0"} and updated.retries == {"L4": 1}
    assert updated.retired_repairs == [["b" * 64]] and not updated.repairs
