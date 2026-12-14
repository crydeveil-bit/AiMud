"""真实编排的离线故障注入。桩只提供模型答卷，所有门禁按正式参数执行。"""

import json
from collections import Counter
from dataclasses import replace
from threading import Lock
from time import sleep

import pytest

from aimud.archetypes import get_plugin
from aimud.compiler.common import envelope
from aimud.contracts import issues
from aimud.contracts.config import SMALL_SCALE, release_metrics_config
from aimud.contracts.meta import RULES_VERSION
from aimud.contracts.state import build_index
from aimud.llm import FakeLLMClient
from aimud.orchestrator import compile_scenario, pipeline
from aimud.orchestrator.checkpoints import Checkpoints
from aimud.orchestrator.diagnostics import replay
from aimud.orchestrator.meter import Meter
from aimud.text_gates.blind_test import run_paired_trials
from aimud.text_gates.witness import build_witnesses
from aimud.validator import validate
from compiler.sample import CATALOG, SPEC, respond


def run(tmp_path, client, workers=1):
    return compile_scenario(
        SPEC,
        catalog=CATALOG,
        llm_client=client,
        workdir=tmp_path,
        run_id="private-run",
        workers=workers,
    )


def test_parallel_order_and_review_granularity(tmp_path):
    lock = Lock()
    active = Counter()
    peak = Counter()

    def slow(req):
        key = req.prompt_version
        with lock:
            active[key] += 1
            peak[key] = max(peak[key], active[key])
        sleep(0.009)
        with lock:
            active[key] -= 1
        return respond(req)

    first = FakeLLMClient(slow)
    a = run(tmp_path / "parallel", first, 4)
    b = run(tmp_path / "serial", FakeLLMClient(respond))
    assert a.status == b.status == "frozen", (a.message, b.message)
    assert a.frozen.sha256 == b.frozen.sha256
    assert a.frozen.provenance.layer_hashes == b.frozen.provenance.layer_hashes
    for key in ("G6/render.v2", "M12a/interactables.v1", "M12a/spoiler.v1", "M12a/blind.v1"):
        assert 2 <= peak[key] <= 4
    root = tmp_path / "parallel/private-run"
    rows = replay(root)
    requests = [r for r in rows if r["event"] == "request" and r["prompt"] == "M12a/blind.v1"]
    assert len(requests) == len({r["request"] for r in requests}) == 36
    assert Counter(r["scope"] for r in requests) == {"CP_mid": 18, "CP_final": 18}
    assert len({r.user_prompt for r in first.calls if r.prompt_version == "M12a/blind.v1"}) < 36
    sc = a.frozen.scenario
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    report, analysis = validate(
        sc, SMALL_SCALE, metrics, get_plugin(sc.meta.archetype, SMALL_SCALE), CATALOG
    )
    assert report.passed
    cp = sc.structure.archetype_data.choice_points[0]
    original = build_witnesses(sc, build_index(sc), analysis)[cp.id]
    altered = sc.model_copy(deep=True)
    v = altered.endings[0].text[0]
    altered.endings[0].text[0] = v.model_copy(update={"text": "你终于走出邮局。"})
    unrelated = build_witnesses(altered, build_index(altered), analysis)[cp.id]

    def ask(w, *, model=None, seed=sc.meta.seed):
        llm = FakeLLMClient(respond)
        if model:
            llm.config.tiers["mid"] = llm.config.tiers["mid"].model_copy(update={"model_id": model})
        meter = Meter(llm, "private-run", Checkpoints(root, "1" * 64))
        meter.begin_review(["x"])
        result = run_paired_trials(
            cp, w, seed=seed, llm_client=meter, run_id="private-run", workers=4
        )
        assert len(result.trials) == 9
        return len(llm.calls)

    assert ask(unrelated) == 0
    assert ask(replace(original, notes=(*original.notes, "印记清晰。"))) == 18
    assert ask(replace(original, labels=tuple(s + "。" for s in original.labels))) == 18
    assert ask(replace(original, path_hash="b" * 64)) == 18
    assert ask(original, model="new-route") == 18
    assert ask(original, seed=sc.meta.seed + 1) == 18
    assert ask(original) == 0


def test_precritic_survives_failed_critic_and_filters_refs(tmp_path):
    def interrupt(req):
        if req.prompt_version == "M9/critic.v1":
            raise TimeoutError("private-network-detail")
        return respond(req)

    assert run(tmp_path, FakeLLMClient(interrupt), 3).status == "failed"
    root = tmp_path / "private-run"
    store = Checkpoints(root, json.loads((root / "checkpoints.json").read_bytes())["inputs"])
    ref = store.state.entries["G7"]
    assert ref.context
    review = store.load("G7", pipeline.Review, ref.parents, context=ref.context).content
    assert review.critic is None and len(review.trials) == 18
    critic = {
        "summary": "未确认引用",
        "issues": [
            dict(
                dimension="npc",
                severity="warning",
                refs=["SC_missing"],
                message="没有人物",
                suggestion="增加人物",
            )
        ],
    }
    resume = FakeLLMClient([critic])
    final = run(tmp_path, resume)
    assert final.status == "frozen", final.message
    assert [r.prompt_version for r in resume.calls] == ["M9/critic.v1"]
    events = replay(root)
    assert [e["dropped"] for e in events if e["event"] == "review_saved"] == [0, 1]
    raw = (root / "events.jsonl").read_text()
    for secret in (
        "private-run",
        "private-network-detail",
        "东柜",
        "SC_missing",
        "未确认引用",
        "api_key",
    ):
        assert secret not in raw
    gate = next(e for e in events if e.get("gate") == "M3" and e.get("artifact"))
    (root / "private" / (gate["artifact"] + ".json")).write_text("{}")
    with pytest.raises(ValueError, match="摘要"):
        replay(root)


def test_remerge_replays_patch_and_refuses_corrupt_history(tmp_path, monkeypatch):
    original = pipeline.merge_structural

    def bad(*args, **kwargs):
        raw = original(*args, **kwargs)
        draft = raw.content.model_copy(deep=True)
        draft.events[-2:] = [
            e.model_copy(update={"is_doom_omen": False}) for e in draft.events[-2:]
        ]
        return envelope("G5.5", draft, raw.parents)

    monkeypatch.setattr(pipeline, "merge_structural", bad)
    first = run(tmp_path, FakeLLMClient(respond))
    assert first.status == "frozen", first.message
    root = tmp_path / "private-run"

    def invalidate():
        store = Checkpoints(root, json.loads((root / "checkpoints.json").read_bytes())["inputs"])
        store.invalidate(["G5.5", "G6", "G7"])
        assert len(store.state.repairs) == 1
        return store.state.repairs[0]

    invalidate()
    resumed = FakeLLMClient([])
    same = run(tmp_path, resumed)
    assert same.status == "frozen", same.message
    assert same.frozen.sha256 == first.frozen.sha256 and not resumed.calls
    assert sum(e["event"] == "patch_replayed" for e in replay(root)) == 1
    key = invalidate()
    (root / "private" / f"{key}.json").write_text("{}")
    assert run(tmp_path, resumed).error_code == issues.E_HASH_MISMATCH
    assert not (root / "play.json").exists()


def test_window_retains_concurrent_success(tmp_path):
    def fail(req):
        if req.layer == "G6" and json.loads(req.user_prompt)["scope"] == "SC_a0_n0":
            raise TimeoutError
        return respond(req)

    interrupted = FakeLLMClient(fail)
    assert run(tmp_path, interrupted, 4).status == "failed"
    resumed = FakeLLMClient(respond)
    assert run(tmp_path, resumed, 4).status == "frozen"
    drawn = Counter(
        json.loads(req.user_prompt)["scope"]
        for req in interrupted.calls + resumed.calls
        if req.layer == "G6"
    )
    assert drawn.pop("SC_a0_n0") == 2
    assert len(drawn) == 12 and set(drawn.values()) == {1}


def test_interrupted_text_publication_never_commits_partial_shards(tmp_path):
    from aimud.seeder import sample_seed_card

    ckpt = Checkpoints(tmp_path, "a" * 64)
    original = sample_seed_card(SPEC)
    ckpt.save("original", original)
    with pytest.raises(KeyboardInterrupt), ckpt.publication():
        ckpt.state.retries["T"] = 1
        ckpt.state.text_retries["blind"] = 1
        ckpt.save("part", original)
        ckpt.invalidate(["original"])
        assert list(Checkpoints(tmp_path, "a" * 64).state.entries) == ["original"]
        raise KeyboardInterrupt()
    ckpt.flush()
    assert list(ckpt.state.entries) == ["original"] and not ckpt.state.retries
    assert not ckpt.state.text_retries and ckpt.state.text_total == 0


def test_offline_and_live_even_with_same_config_never_share_trials():
    from aimud.llm import DefaultLLMClient
    from aimud.orchestrator.diagnostics import route

    offline = FakeLLMClient([])
    stub = DefaultLLMClient(offline.config, transport=lambda *_: None)
    live = DefaultLLMClient(offline.config)
    assert len({route(client, "mid") for client in [offline, stub, live]}) == 3
    assert len({pipeline._input_hash(SPEC, CATALOG, c) for c in [offline, stub, live]}) == 3


def test_recorded_answers_recreate_identical_structure_and_trials(tmp_path):
    from aimud.orchestrator.playback import Playback

    first = run(tmp_path / "cold", FakeLLMClient(respond), 4)
    recorded = Playback(tmp_path / "cold/private-run")
    copy = run(tmp_path / "check", recorded)
    assert first.status == copy.status == "frozen", copy.message
    assert first.frozen.sha256 == copy.frozen.sha256
    assert first.frozen.provenance.layer_hashes == copy.frozen.provenance.layer_hashes
    assert not any(recorded.records.values())
