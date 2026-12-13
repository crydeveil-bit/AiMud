"""断点恢复只信任摘要和父依赖均匹配的产物。"""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from aimud.contracts.pipeline import SeedCard
from aimud.llm import FakeLLMClient
from aimud.orchestrator import compile_scenario
from aimud.orchestrator.checkpoints import Checkpoints, atomic_write, run_directory
from aimud.seeder import sample_seed_card
from compiler.sample import CATALOG, SPEC, respond


@pytest.mark.parametrize("run_id", ["", " ", "..", ".", "../parent", "a/b", "a\\b", "a\nb"])
def test_root(tmp_path, run_id):
    with pytest.raises(ValueError):
        run_directory(tmp_path, run_id)


def test_symlink(tmp_path):
    (tmp_path / "shortcut").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError):
        run_directory(tmp_path, "shortcut")


def test_atomic_failure(tmp_path, monkeypatch):
    path = tmp_path / "index"
    atomic_write(path, b"first")

    def fail(*args):
        raise OSError("no space")

    monkeypatch.setattr("aimud.orchestrator.checkpoints.os.replace", fail)
    with pytest.raises(OSError):
        atomic_write(path, b"second")
    assert list(tmp_path.iterdir()) == [path]
    assert path.read_bytes() == b"first"


def test_reuse_dependencies_and_tamper(tmp_path: Path):
    original = sample_seed_card(SPEC)
    store = Checkpoints(tmp_path, "a" * 64)
    store.save("G0", original)
    fresh = Checkpoints(tmp_path, "a" * 64)
    assert fresh.load("G0", SeedCard, []) == original
    assert fresh.load("G0", SeedCard, ["b" * 64]) is None
    assert Checkpoints(tmp_path, "b" * 64).load("G0", SeedCard, []) is None
    path = tmp_path / f"G0-{original.content_hash[:12]}.json"
    bad = json.loads(path.read_bytes())
    bad["content"]["genre_shell"] = "伪造"
    atomic_write(path, json.dumps(bad).encode())
    with pytest.raises(ValidationError):
        fresh.load("G0", SeedCard, [])


def test_interrupted_blind_trial_resumes_without_reusing_other_pairs(tmp_path):
    calls = []

    def first(req):
        if req.prompt_version == "M12a/blind.v1":
            calls.append(req.user_prompt)
            if len(calls) == 5:
                raise TimeoutError("离线模拟中断")
        return respond(req)

    options = dict(catalog=CATALOG, workdir=tmp_path, run_id="replay")
    paused = compile_scenario(SPEC, llm_client=FakeLLMClient(first), **options)
    assert paused.status == "failed" and paused.stage == "G7"
    resume = FakeLLMClient(respond)
    done = compile_scenario(SPEC, llm_client=resume, **options)
    assert done.status == "frozen", done.message
    assert resume.calls[0].user_prompt == calls[-1]
    assert sum(r.prompt_version == "M12a/blind.v1" for r in resume.calls) == 32
    assert resume.calls[-1].prompt_version == "M9/critic.v1"


def test_registered_model_is_part_of_checkpoint_identity(tmp_path):
    from aimud.orchestrator.pipeline import _input_hash

    client = FakeLLMClient([], log_dir=tmp_path)
    original = _input_hash(SPEC, CATALOG, client)
    cfg = client.config.model_copy(
        update={"run_budget_usd": 0.0, "log_dir": str(tmp_path / "new")}, deep=True
    )
    assert original == _input_hash(SPEC, CATALOG, FakeLLMClient([], config=cfg))
    cfg.tiers["mid"] = cfg.tiers["mid"].model_copy(update={"model_id": "new-deployment"})
    assert original != _input_hash(SPEC, CATALOG, FakeLLMClient([], config=cfg))


def test_tampered_trial_cannot_count_as_hit(tmp_path):
    from aimud.contracts.pipeline import ContentPrefs
    from aimud.orchestrator.meter import Meter

    def ask(client):
        meter = Meter(client, "blind", Checkpoints(tmp_path, "a" * 64))
        meter.begin_review(["a" * 64])
        return meter.generate_structured(
            ContentPrefs,
            run_id="blind",
            layer="G7",
            tier="mid",
            system_prompt="",
            user_prompt="",
            prompt_version="M12a/blind.v1",
        )

    ask(FakeLLMClient([{}]))
    path = next((tmp_path / "reviews").glob("*.json"))
    data = json.loads(path.read_bytes())
    data["content"]["parsed"]["banned_elements"] = ["改写"]
    atomic_write(path, json.dumps(data).encode())
    with pytest.raises(ValidationError, match="content_hash"):
        ask(FakeLLMClient([]))


def test_rebind_keeps_previous_manifest_readable_if_flush_fails(tmp_path, monkeypatch):
    store = Checkpoints(tmp_path, "a" * 64)
    old = sample_seed_card(SPEC)
    context = "b" * 64
    store.save("G0", old, context)

    def fail():
        raise OSError("simulated interruption")

    monkeypatch.setattr(store, "flush", fail)
    with pytest.raises(OSError):
        store.load("G0", SeedCard, ["c" * 64], context=context)
    resumed = Checkpoints(tmp_path, "a" * 64)
    assert resumed.load("G0", SeedCard, [], context=context) == old
    rebound = resumed.load("G0", SeedCard, ["c" * 64], context=context)
    assert rebound.content == old.content
    assert (
        Checkpoints(tmp_path, "a" * 64).load("G0", SeedCard, ["c" * 64], context=context) == rebound
    )


def test_identical_light_material_reused_across_text_edits_only(tmp_path):
    from aimud.contracts.pipeline import ContentPrefs
    from aimud.orchestrator.meter import Meter

    client = FakeLLMClient([{}, {}, {}])
    meter = Meter(client, "r", Checkpoints(tmp_path, "a" * 64))
    for i, body in enumerate(("same", "same", "changed")):
        meter.begin_review([str(i) * 64])
        meter.generate_structured(
            ContentPrefs,
            run_id="r",
            layer="G7",
            tier="light",
            system_prompt="review",
            user_prompt=body,
            prompt_version="M12a/spoiler.v1",
            temperature=0.0,
        )
    assert [r.user_prompt for r in client.calls] == ["same", "changed"]
