"""《回廊留影所》真实三幕回归。只在临时目录验证技术冻结，归档中的泄题仍阻断发行。"""

import json
from pathlib import Path
from time import perf_counter
from unittest.mock import Mock
from uuid import uuid4

from aimud.archetypes import get_plugin
from aimud.compiler.planner.lowering import materialize
from aimud.contracts import issues
from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.constants import CONTRACTS_VERSION
from aimud.contracts.freeze import freeze, load_frozen, scenario_sha256
from aimud.contracts.llm import LLMConfig, ProviderEndpoint
from aimud.contracts.meta import DEFAULT_META_CONFIG as CONFIG
from aimud.contracts.meta import Catalog, HeirSpec, RunSave, World
from aimud.contracts.patch import PatchSet
from aimud.contracts.pipeline import (
    LayerEnvelope,
    StructuralScenario,
    TextRenderBundle,
    assemble_scenario,
    content_digest,
)
from aimud.contracts.play import project_for_play
from aimud.contracts.scenario import Provenance, Scenario
from aimud.contracts.state import build_index
from aimud.critic import review_with_stats
from aimud.critic.reviewer import _restore_review_input
from aimud.llm import DefaultLLMClient, FakeLLMClient
from aimud.meta import create_profile
from aimud.orchestrator.pipeline import Review
from aimud.repair import apply_patch_set
from aimud.runtime.loader import load_scenario
from aimud.runtime.replay import advance, make_run_id, new_run, replay
from aimud.sim import check
from aimud.text_gates import run_text_code_gates
from aimud.text_gates.blind_test import run_paired_trials
from aimud.text_gates.dispatch import site
from aimud.text_gates.witness import build_witnesses
from aimud.validator import check_menu_plan, validate

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "docs/reports/live-compile-2026-12-14/v2-live-medium-s1"
NOW = "2026-12-14T00:00:00Z"


def _read(prefix: str) -> bytes:
    (path,) = LIVE.glob(f"{prefix}*.json")
    return path.read_bytes()


def _story() -> Scenario:
    return Scenario.model_validate_json(_read("assembled-clean-pre-crop-m8"))


def _draft() -> LayerEnvelope[StructuralScenario]:
    return LayerEnvelope[StructuralScenario].model_validate_json(_read("G5.5-"))


def _render(n: int) -> LayerEnvelope[TextRenderBundle]:
    return LayerEnvelope[TextRenderBundle].model_validate_json(_read(f"G6-{n:02}-"))


def test_replay_both_patch_branches_and_verify_review_parents():
    draft = _draft()
    renders = {i: _render(i) for i in range(1, 8)}
    scenes = {i: assemble_scenario(draft.content, r.content) for i, r in renders.items()}
    assert scenes[3] == _story()
    # 第五次补丁从第三版重试。第五版渲染在盲测截断后没有生成 G7。
    for n, parent in enumerate((1, 2, 3, 4, 3, 6), 1):
        record = json.loads(_read(f"patches/patch-{n:02}-"))
        assert content_digest(scenes[parent]) == record["before"]
        updated, changes = apply_patch_set(scenes[parent], PatchSet.model_validate(record["patch"]))
        assert changes == record["changes"]
        assert updated == scenes[n + 1] and content_digest(updated) == record["after"]
    for n, parent in enumerate((1, 2, 3, 4, 3, 6, 7), 1):
        audit = LayerEnvelope[Review].model_validate_json(_read(f"G7/{n:02}-"))
        assert audit.parents[-1] == renders[parent].content_hash
        assert audit.content.critic is None
        if n >= 3:
            crop = next(s for s in audit.content.summaries if s.choice_point_id == "CP_crop")
            assert crop.flagged_option_leak and crop.options_only_hits == (9, 6, 9, 9, 8)[n - 3]


def test_real_medium_gates_blind_evidence_and_technical_replay(tmp_path):
    sc, draft = _story(), _draft()
    catalog = Catalog.model_validate_json((ROOT / "fixtures/catalog/v1.frozen.json").read_bytes())
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, CONFIG.version)
    plugin = get_plugin(sc.meta.archetype, MEDIUM_SCALE)
    start = perf_counter()
    report, analysis = validate(sc, MEDIUM_SCALE, metrics, plugin, catalog)
    m2 = perf_counter() - start
    assert report.passed and analysis is not None, report.issues
    # 直接核对原审计对象的摘要，避免把之前合成压力样本的统计当成实盘。
    events = (json.loads(line) for line in (LIVE / "events.jsonl").read_bytes().splitlines())
    audit = dict(issues=report.issues, source=content_digest(sc), full=True, report=report)
    assert content_digest(audit) in {e["artifact"] for e in events if e.get("gate") == "M2"}
    assert analysis.act_state_counts == (6352, 8190, 18078)
    assert dict(report.stats)["edge_count"] == 151940
    idx = build_index(sc)
    assert not check_menu_plan(sc, idx, analysis)
    contracts = materialize(draft.content).graph.contracts
    assert not run_text_code_gates(sc, idx, analysis, contracts=contracts)
    start = perf_counter()
    release = check(sc, catalog=catalog, full_text=True)
    stats = dict(release.stats)
    assert release.passed and stats["release_eligible"] == 1 and stats["turn_chars_p95"] <= 350
    print(f"M2 {m2:.3f}s, M3 {perf_counter() - start:.3f}s, P95 {stats['turn_chars_p95']}")

    # 归档使用旧排列。保留 54 次实选的候选身份，按新菜单重映射位置，复算原结论。
    review = LayerEnvelope[Review].model_validate_json(_read("G7/03-")).content
    witnesses = build_witnesses(sc, idx, analysis)
    data = sc.structure.archetype_data
    archived = {(t.choice_point_id, t.trial_index): t for t in review.trials}

    def replay_pick(req):
        point = site.get()
        trial = archived[point.scope, point.trial]
        payload = json.loads(req.user_prompt)
        pick = trial.with_notes_pick if "notes" in payload else trial.options_only_pick
        label = witnesses[point.scope].labels[trial.permutation[pick]]
        return {"pick": payload["options"].index(label)}

    for cp in data.choice_points:
        trials = [t for t in review.trials if t.choice_point_id == cp.id]
        result = run_paired_trials(
            cp,
            witnesses[cp.id],
            seed=sc.meta.seed,
            llm_client=FakeLLMClient(replay_pick),
            run_id="archive",
        )
        positions = [t.correct_position for t in result.trials]
        assert [positions.count(i) for i in range(3)] == [3, 3, 3]
        for old, new in zip(trials, result.trials, strict=True):
            assert old.trial_index == new.trial_index and old.choice_point_id == new.choice_point_id
            assert old.permutation[old.correct_position] == new.permutation[new.correct_position]
            assert old.permutation[old.with_notes_pick] == new.permutation[new.with_notes_pick]
            assert old.permutation[old.options_only_pick] == new.permutation[new.options_only_pick]
        assert list(result.summaries) == [s for s in review.summaries if s.choice_point_id == cp.id]
        assert [i.code for i in result.issues] == (
            [issues.M_BLIND_INFERENCE_FAIL, issues.M_OPTION_LEAK] if cp.id == "CP_crop" else []
        )

    source = Provenance(
        layer_hashes=[("G5.5", draft.content_hash), ("G6", _render(3).content_hash)],
        prompt_versions=[],
        model_ids=[],
        created_at=NOW,
        contracts_version=CONTRACTS_VERSION,
        validator_version=CONTRACTS_VERSION,
        catalog_version=catalog.version,
    )
    frozen = freeze(sc, source, catalog=catalog)
    package = project_for_play(load_frozen(frozen.model_dump_json(by_alias=True), catalog=catalog))
    path = tmp_path / "play.json"
    path.write_bytes(package.model_dump_json().encode())
    loaded = load_scenario(path)
    assert loaded == package and loaded.source_sha256 == scenario_sha256(sc)
    assert not hasattr(loaded.play, "truth") and not hasattr(
        loaded.play.structure, "archetype_data"
    )

    world = World(
        rules_version=CONFIG.version,
        catalog_version=catalog.version,
        library_sha256="0" * 64,
        profiles=[],
    )
    heir = HeirSpec(profile_id="p", name="孟", created_at=NOW, proficiency=(2, 2, 2, 2, 1, 1, 1, 1))
    profile = create_profile(world, heir, CONFIG).profiles[0]
    args = loaded, catalog, CONFIG
    save = new_run(profile, *args, run_id=make_run_id(loaded), oracle_seed=7, saved_at=NOW)
    final = next(cp for cp in data.choice_points if cp.stage == "final")
    answer = next(c.action for c in final.candidates if c.is_correct)
    for action in (*witnesses[final.id].actions, answer):
        save = advance(save, *args, action, saved_at=NOW)
    restored = RunSave.model_validate_json(
        save.model_dump_json(), context={"config": CONFIG, "catalog": catalog}
    )
    session = replay(restored, *args)
    print("PlayPackage", path.stat().st_size, "bytes", len(session.logs), "steps")
    assert session.state.ended == "ED_true" and session.save == save
    assert len(session.logs) == 14
    for cp in data.choice_points:
        assert next(c.action for c in cp.candidates if c.is_correct) in save.actions
    assert [log.act_advanced[:2] for log in session.logs if log.act_advanced] == [
        ("AT_counter", "AT_darkroom"),
        ("AT_darkroom", "AT_hall"),
    ]


def test_real_medium_critic_request_round_trip(tmp_path, monkeypatch):
    sc = _story()
    endpoint = ProviderEndpoint(
        adapter="openai_compatible",
        base_url="https://offline.invalid/v1",
        api_key_env="AIMUD_TEST_MEDIUM",
        model_id="deepseek-flash",
        input_usd_per_mtok=0,
        output_usd_per_mtok=0,
        structured_mode="json_object",
        stream=True,
        thinking="enabled",
        reasoning_effort="high",
        max_tokens=32768,
        stream_deadline_sec=480,
    )
    monkeypatch.setenv(endpoint.api_key_env, uuid4().hex)
    config = LLMConfig(
        tiers={"strong": endpoint}, log_dir=str(tmp_path), run_budget_usd=1, batch_budget_usd=1
    )
    content = json.dumps({"issues": [], "summary": "仅校验请求格式。"})
    chunk = {
        "choices": [{"delta": {"content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 100},
    }
    transport = Mock(return_value=(200, f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()))
    client = DefaultLLMClient(config, transport=transport)
    review_with_stats(sc, llm_client=client, run_id="archive")
    transport.assert_called_once()
    raw = transport.call_args.args[0].data
    wire = json.loads(raw)
    assert wire["max_tokens"] == 24576 and wire["response_format"] == {"type": "json_object"}
    message = wire["messages"][-1]["content"]
    assert _restore_review_input(message) == sc
    previous = sc.model_dump_json(by_alias=True, exclude_defaults=True)
    print(
        "M9",
        len(sc.model_dump_json(by_alias=True).encode()),
        len(previous.encode()),
        len(message.encode()),
        len(raw),
    )
    assert len(message.encode()) < len(raw) < len(previous.encode())
