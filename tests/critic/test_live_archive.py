"""真实归档的末段离线预检。冻结与回放只验证技术链，不能替代待跑的语义审校。"""

import json
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest

from aimud.archetypes import get_plugin
from aimud.compiler.planner.fixtures import four_acts
from aimud.compiler.planner.lowering import materialize
from aimud.contracts.config import SMALL_SCALE, release_metrics_config
from aimud.contracts.constants import CONTRACTS_VERSION
from aimud.contracts.enums import ScaleTier
from aimud.contracts.freeze import freeze, load_frozen, scenario_sha256
from aimud.contracts.llm import LLMConfig, ProviderEndpoint
from aimud.contracts.meta import DEFAULT_META_CONFIG as CONFIG
from aimud.contracts.meta import Catalog, HeirSpec, RunSave, World
from aimud.contracts.pipeline import (
    CriticReport,
    LayerEnvelope,
    StructuralScenario,
    TextRenderBundle,
    assemble_scenario,
)
from aimud.contracts.play import project_for_play
from aimud.contracts.scenario import Provenance, Scenario
from aimud.contracts.state import build_index
from aimud.critic import review_with_stats
from aimud.critic.reviewer import _restore_review_input, _review_input
from aimud.llm import DefaultLLMClient, FakeLLMClient, StructuredOutputError, load_prompt
from aimud.meta import create_profile
from aimud.runtime.loader import load_scenario
from aimud.runtime.replay import advance, make_run_id, new_run, replay
from aimud.sim import check
from aimud.text_gates import run_text_code_gates
from aimud.text_gates.witness import build_witnesses
from aimud.validator import check_menu_plan, validate

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "docs/reports/live-compile-2026-12-14/v2-live-small-s1"
FROZEN = LIVE.with_name("v2-live-small-s1-frozen")
NOW = "2026-12-14T00:00:00Z"


def _story(name: str) -> Scenario:
    if name in ("original", "latest"):
        return Scenario.model_validate_json((LIVE / f"assembled-{name}.json").read_bytes())
    sc = Scenario.model_validate_json(
        (ROOT / "fixtures/handwritten_medium/scenario.json").read_bytes()
    )
    return four_acts(sc) if name == "four" else sc


def _issue(*refs: str) -> dict:
    return dict(
        refs=list(refs),
        severity="error",
        dimension="choice_tension",
        message="候选中的线索能否仅凭同一路径的笔记推出？",
        suggestion="核对笔记中是否确有相关观察。",
    )


def _sse(response: dict, finish: str = "stop") -> tuple[int, bytes]:
    chunk = {
        "choices": [
            {
                "delta": {
                    "content": json.dumps(response, ensure_ascii=False) if finish == "stop" else ""
                },
                "finish_reason": finish,
            }
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 100},
    }
    return 200, ("data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n").encode()


def _offline_client(monkeypatch, tmp_path, transport):
    endpoint = ProviderEndpoint(
        adapter="openai_compatible",
        base_url="https://offline.invalid/v1",
        api_key_env="AIMUD_TEST_CRITIC",
        model_id="offline",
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
    return DefaultLLMClient(config, transport=transport)


@pytest.mark.parametrize("name", ["original", "latest", "three", "four"])
def test_real_critic_request_is_complete_and_filters_only_invalid_refs(name, monkeypatch, tmp_path):
    sc = _story(name)
    before = scenario_sha256(sc)
    cp = sc.structure.archetype_data.choice_points[-1]
    action = cp.candidates[0].action
    note = sc.qualities.knowledge[-1].id
    summary = "要以玩家实际可见的笔记为准。" * 24
    reply = dict(
        issues=[
            _issue(cp.id, "KN_unlisted", action, action, note, sc.truth.facts[0].id),
            _issue(action + "/label", cp.candidates[0].value, sc.meta.id),
        ],
        summary=summary,
    )
    transport = Mock(return_value=_sse(reply))
    client = _offline_client(monkeypatch, tmp_path, transport)
    report, dropped = review_with_stats(sc, llm_client=client, run_id="offline")
    assert dropped == 1 and report.summary == summary
    (issue,) = report.issues
    assert issue.severity == "error" and issue.refs == [cp.id, action, note, sc.truth.facts[0].id]
    transport.assert_called_once()
    wire = json.loads(transport.call_args.args[0].data)
    assert wire["stream"] and wire["response_format"] == {"type": "json_object"}
    assert wire["thinking"] == {"type": "enabled"} and wire["reasoning_effort"] == "high"
    assert wire["max_tokens"] == client.last_call_events()[0]["output_limit"] == 16384
    system, user = (m["content"] for m in wire["messages"])
    _, prompt = load_prompt("M9", "critic", 1)
    assert "JSON" in prompt and system.startswith(prompt)
    assert (
        json.loads(system.removeprefix(prompt).split("\n")[-1]) == CriticReport.model_json_schema()
    )
    assert _restore_review_input(user) == sc and scenario_sha256(sc) == before
    if name in ("three", "four"):
        previous = sc.model_dump_json(by_alias=True, exclude_defaults=True)
        assert len(user.encode()) < 0.75 * len(previous.encode())
    else:
        assert Scenario.model_validate_json(user) == sc


def test_medium_view_preserves_checks_variants_and_distinct_authors_notes():
    # 三幕压力样本的动作都是单结果。再用含检定的三幕夹具测同一套中档简写。
    source = Scenario.model_validate_json((ROOT / "fixtures/acts/positive_3acts.json").read_bytes())
    sc = source.model_copy(
        update={"meta": source.meta.model_copy(update={"scale": ScaleTier.medium})}
    )
    action = next(a for scene in sc.scenes for a in scene.actions if len(a.outcomes) > 1)
    message = _review_input(sc)
    wire = json.loads(message)
    row = next(a for s in wire["scenes"] for a in s["actions"] if a["id"] == action.id)
    assert "success" not in row and len(row["outcomes"]) == len(action.outcomes)
    assert row["check"] == action.check.model_dump(mode="json")
    assert _restore_review_input(message).model_dump_json(by_alias=True) == sc.model_dump_json(
        by_alias=True
    )


def test_first_frozen_review_raises_limit_and_keeps_all_ten_findings(monkeypatch, tmp_path):
    catalog = Catalog.model_validate_json((ROOT / "fixtures/catalog/v1.frozen.json").read_bytes())
    frozen = load_frozen((FROZEN / "frozen.json").read_text(encoding="utf-8"), catalog=catalog)
    actual = json.loads(next((FROZEN / "G7").glob("09-*.json")).read_bytes())["content"]
    report = CriticReport.model_validate(actual["critic"])
    # 归档只有一次逻辑请求，但实际流式输出两次耗尽限制，第三次才有正文。
    events = [json.loads(row) for row in (FROZEN / "events.jsonl").read_bytes().splitlines()]
    (key,) = [e["request"] for e in events if e.get("prompt") == "M9/critic.v1"]
    attempts = [e for e in events if e.get("request") == key and e.get("phase") == "attempt"]
    assert [e["finish_reason"] for e in attempts] == ["length", "length", "stop"]
    assert all(e["output_limit"] == 16384 and not e["output_length"] for e in attempts[:2])
    transport = Mock(side_effect=[_sse(actual["critic"], e["finish_reason"]) for e in attempts])
    client = _offline_client(monkeypatch, tmp_path, transport)
    kept, dropped = review_with_stats(frozen.scenario, llm_client=client, run_id="frozen")
    assert kept == report and dropped == actual["dropped_issues"] == 0
    assert len(kept.issues) == 10 and sum(i.severity == "error" for i in kept.issues) == 5
    wires = [json.loads(call.args[0].data) for call in transport.call_args_list]
    assert [w["max_tokens"] for w in wires] == [16384, 24576, 32768]
    assert all(log.tier == "strong" for log in client.logs)
    system, user = [m["content"] for m in wires[0]["messages"]]
    assert Scenario.model_validate_json(user) == frozen.scenario
    assert all(
        term in system
        for term in ("最早可达行动", "所有入口", "尚未出场", "至多 10 条", "禁止建议用知识")
    )
    # 真实脚本含标签条件变体和独立的叙事种子，强制走中档编码再还原。
    sc = frozen.scenario
    medium = sc.model_copy(update={"meta": sc.meta.model_copy(update={"scale": ScaleTier.medium})})
    compact = _review_input(medium)
    assert _restore_review_input(compact) == medium
    stamp = json.loads(compact)["scenes"][0]["actions"][0]
    assert len(stamp["label"]) == 2 and stamp["label"][0]["when"]
    assert stamp["success"]["narration_seed"] != stamp["success"]["text"]


def test_invalid_critic_cannot_silently_become_a_clean_report():
    bad = dict(issues=[_issue()], summary="缺少证据")
    client = FakeLLMClient([bad] * 4)
    with pytest.raises(StructuredOutputError):
        review_with_stats(_story("latest"), llm_client=client, run_id="empty-refs")
    assert [r.attempt for r in client.calls] == [1, 2, 3, 4]


@pytest.mark.parametrize(("name", "bundle"), [("original", "G6-01"), ("latest", "G6-04")])
def test_live_story_release_checks_and_frozen_replay(name, bundle, tmp_path):
    sc = _story(name)
    catalog = Catalog.model_validate_json((ROOT / "fixtures/catalog/v1.frozen.json").read_bytes())
    draft = LayerEnvelope[StructuralScenario].model_validate_json(
        next(LIVE.glob("G5.5-*.json")).read_bytes()
    )
    render = LayerEnvelope[TextRenderBundle].model_validate_json(
        next(LIVE.glob(f"{bundle}-*.json")).read_bytes()
    )
    assert assemble_scenario(draft.content, render.content) == sc
    contracts = materialize(draft.content).graph.contracts
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, CONFIG.version)
    plugin = get_plugin(sc.meta.archetype, SMALL_SCALE)
    report, analysis = validate(sc, SMALL_SCALE, metrics, plugin, catalog)
    assert report.passed and analysis is not None, report.issues
    assert analysis.act_state_counts == (804,)
    idx = build_index(sc)
    assert not check_menu_plan(sc, idx, analysis)
    assert not run_text_code_gates(sc, idx, analysis, contracts=contracts)
    release = check(sc, catalog=catalog, full_text=True)
    stats = dict(release.stats)
    assert release.passed and stats["release_eligible"] == 1 and stats["turn_chars_p95"] <= 350

    source = Provenance(
        layer_hashes=[("G5.5", draft.content_hash), ("G6", render.content_hash)],
        prompt_versions=[],
        model_ids=[],
        created_at=NOW,
        contracts_version=CONTRACTS_VERSION,
        validator_version=CONTRACTS_VERSION,
        catalog_version=catalog.version,
    )
    frozen = freeze(sc, source, catalog=catalog)
    reloaded = load_frozen(frozen.model_dump_json(by_alias=True), catalog=catalog)
    package = project_for_play(reloaded)
    path = tmp_path / "play.json"
    path.write_bytes(package.model_dump_json().encode())
    assert load_scenario(path) == package and package.source_sha256 == scenario_sha256(sc)
    assert not hasattr(package.play, "truth") and not hasattr(
        package.play.structure, "archetype_data"
    )

    world = World(
        rules_version=CONFIG.version,
        catalog_version=catalog.version,
        library_sha256="0" * 64,
        profiles=[],
    )
    heir = HeirSpec(profile_id="p", name="孟", created_at=NOW, proficiency=(2, 2, 2, 2, 1, 1, 1, 1))
    profile = create_profile(world, heir, CONFIG).profiles[0]
    args = load_scenario(path), catalog, CONFIG
    save = new_run(profile, *args, run_id=make_run_id(package), oracle_seed=7, saved_at=NOW)
    final = next(cp for cp in sc.structure.archetype_data.choice_points if cp.stage == "final")
    prefix = build_witnesses(sc, idx, analysis)[final.id].actions
    answer = next(c.action for c in final.candidates if c.is_correct)
    for action in (*prefix, answer):
        save = advance(save, *args, action, saved_at=NOW)
    save_path = tmp_path / "save.json"
    save_path.write_bytes(save.model_dump_json().encode())
    restored = RunSave.model_validate_json(
        save_path.read_bytes(), context={"config": CONFIG, "catalog": catalog}
    )
    session = replay(restored, *args)
    assert session.state.ended == "ED_true" and len(session.logs) == 5
