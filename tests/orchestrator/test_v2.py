"""模型仅提供离线答卷，正式编译门、冻结、投影、存取和回放都不替换。"""

import json
from collections import Counter
from pathlib import Path

import pytest

from aimud.contracts import issues
from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.meta import DEFAULT_META_CONFIG as CONFIG
from aimud.contracts.meta import HeirSpec, World
from aimud.contracts.pipeline import GenSpec, extract_text_bundle
from aimud.contracts.play import project_for_play
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.llm import FakeLLMClient
from aimud.meta import create_profile, settle
from aimud.meta.keys import local_key
from aimud.orchestrator import compile_scenario, run_batch
from aimud.orchestrator.__main__ import _arguments
from aimud.orchestrator.diagnostics import replay as audit
from aimud.runtime.loader import load_scenario
from aimud.runtime.replay import advance, advance_verified, make_run_id, new_run, replay
from aimud.text_gates.player_audit import player_paths
from aimud.validator import InvestigationPlugin, validate
from compiler.sample import CATALOG, SPEC, respond
from planner.test_semantic import offline_semantic

NOW = "2026-12-14T00:00:00Z"
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


class Offline:
    def __init__(self, spec, *, repair=False, blind_limit=2048):
        self.semantic = offline_semantic(spec)
        self.repair = repair
        self.blind_limit = blind_limit
        self.medium = spec.scale == "medium"
        # 普通叙事取样本文字，候选标签必须按求解后的新绑定输出。
        self.texts = {}
        if self.medium:
            full = Scenario.model_validate_json(
                (FIXTURES / "handwritten_medium/scenario.json").read_bytes()
            )
            self.texts = {
                (v.slot, v.variant_index): v.text for v in extract_text_bundle(full).variants
            }

    def _render(self, data):
        labels = {}
        for group in data["candidate_groups"]:
            for slot, value in group["values"].items():
                if self.medium:
                    labels[slot] = "选定" + value
                else:
                    verb = "投进" if group["id"] == "CP_mid" else "签收"
                    labels[slot] = verb + {"east": "东柜", "west": "西柜", "north": "北柜"}[value]
        variants = []
        for row in data["slots"]:
            slot, index = row["slot"], row["variant_index"]
            if slot in labels:
                text = labels[slot]
            elif (slot, index) in self.texts:
                text = self.texts[slot, index]
            elif slot.endswith("/label"):
                text = "查看柜门" + str(len(variants))
            else:
                text = "窗外升起晨雾。" if slot.startswith("ED_") else "信封落在柜台上。"
            # 支路重排后原动作可能已不再授予该知识，不能复述旧位置上的剧透词。
            terms = (
                data["forbidden_groups"][row["forbidden_group"]]
                if "forbidden_group" in row
                else row["forbidden_terms"]
            )
            if any(term in text for term in terms):
                assert slot not in labels
                text = "纸边蹭下一小片灰。"
            if row.get("place"):
                text = (
                    row["place"]
                    + "里亮着灯。"
                    + row.get("landmark", "")
                    + "、".join(data["stage_objects"])
                )
            # 已排好证据表的复合行动只补写现场和代价。布局重排后沿用旧夹具的
            # 完整结果会额外写入另一份物证（例如旧稿的白袋单孔和新稿的右孔起毛）。
            if row.get("recorded_before"):
                text = "灯下，你指尖的颜色又淡了些。"
            if data.get("places"):
                if row.get("wait") and slot.endswith("/label"):
                    text = "等待片刻" + str(len(variants))
                if "destination" in row and row.get("transition") != "advance_act":
                    text = "查看后前往" + row["destination"] + str(len(variants))
            variants.append(dict(slot=slot, variant_index=index, text=text))
        return dict(
            variants=variants,
            journals={k["id"]: k["note"] for k in data["knowledge"]},
            act_goals={a["id"]: a["goal_seed"] for a in data["acts"]},
            codex=[dict(id=c["id"], title="册页", text="纸上有几道旧痕。") for c in data["codex"]],
        )

    def __call__(self, request):
        data = json.loads(request.user_prompt)
        if request.prompt_version == "S1/intent.v1":
            assert request.layer == "G1" and request.tier == "strong"
            return self.semantic
        if request.layer == "G6":
            assert request.output_limit == 32768
            return self._render(data)
        if request.prompt_version == "M12a/confirm.v1":
            from aimud.text_gates.dispatch import site

            assert request.tier == "strong"
            if site.get().group == "calibration":
                return {"pick": data["options"].index("取出盖有圆章的凭证")}
            if "notes" not in data:
                return {"pick": (site.get().trial // 3) % 3}
            return {
                "pick": next(
                    i
                    for i, label in enumerate(data["options"])
                    if label.endswith(("蓝袋", "左段", "掌镜"))
                )
            }
        if request.prompt_version == "M12a/blind.v1":
            assert request.output_limit == self.blind_limit
            assert data.keys() <= {"options", "notes"}
            # 复现探针中仅看候选便固定选 0 的偏好，不重抽排列。
            if "notes" not in data:
                return {"pick": 0}
            options = data["options"]
            good = next(
                i
                for i, label in enumerate(options)
                if label.endswith(("东柜", "蓝袋", "左段", "掌镜"))
            )
            return {"pick": (good + int(self.repair and options[0].startswith("投进"))) % 3}
        if request.prompt_version == "M8/patch.v2":
            assert data["mode"] == "text_only" and self.repair
            (q,) = data["diagnostics"]["questions"]
            assert q["id"] == "CP_mid"
            return dict(
                mode="text_only",
                scope=data["scope"],
                ops=[
                    dict(
                        op="set_text_slot",
                        slot=r["action"] + "/label",
                        variant_index=r["variant_index"],
                        text=r["text"].replace("投进", "投入"),
                    )
                    for r in q["labels"]
                ],
            )
        assert request.layer == "G7"
        if request.prompt_version.startswith("M12a/"):
            assert request.output_limit == 4096
        return respond(request)


def play_to_end(root, result, client):
    package = load_scenario(root / "play.json")
    medium = result.frozen.scenario.meta.scale == "medium"
    key = local_key() if medium else None
    assert (package.settlement is not None) == medium
    assert package == result.package == project_for_play(result.frozen, settlement_key=key)
    assert package.source_sha256 == result.frozen.sha256
    public = package.model_dump_json()
    for field in ("truth", "archetype_data", "intent", "plausible_because", "is_correct", "cells"):
        assert f'"{field}":' not in public
    world = World(
        rules_version=CONFIG.version,
        catalog_version=CATALOG.version,
        library_sha256="0" * 64,
        profiles=[],
    )
    heir = HeirSpec(profile_id="p", name="孟", created_at=NOW, proficiency=(2, 2, 2, 2, 1, 1, 1, 1))
    profile = create_profile(world, heir, CONFIG).profiles[0]
    args = (package, CATALOG, CONFIG)
    save = new_run(profile, *args, run_id=make_run_id(package), oracle_seed=7, saved_at=NOW)
    final = next(
        c
        for c in result.frozen.scenario.structure.archetype_data.choice_points
        if c.stage == "final"
    )
    prefix = next(
        q["prefix"]["actions"]
        for r in client.calls
        if r.prompt_version == "G6/joint.v1"
        for q in json.loads(r.user_prompt)["candidate_groups"]
        if q["id"] == final.id
    )
    answer = next(c.action for c in final.candidates if c.is_correct)
    before = len(client.calls)
    for action in [*prefix, answer]:
        save = advance(save, *args, action, saved_at=NOW)
    session = replay(save, *args)
    assert session.state.ended == "ED_true"
    assert len(session.logs) == len(prefix) + 1
    assert (
        sum(bool(step.act_advanced) for step in session.logs)
        == len(package.play.structure.acts) - 1
    )
    assert len(client.calls) == before


@pytest.mark.parametrize(("scale", "acts"), [("small", 1), ("medium", 3)])
def test_v2_full_runtime(tmp_path, scale, acts):
    spec = GenSpec.model_validate(dict(seed=1, scale=scale, difficulty="D2", catalog_version="v1"))
    client = FakeLLMClient(Offline(spec, repair=acts == 1))
    options = dict(catalog=CATALOG, run_id="v2", workdir=tmp_path, workers=4, engine="v2")
    result = compile_scenario(spec, llm_client=client, **options)
    assert result.status == "frozen", (result.stage, result.message)
    assert len(result.frozen.scenario.structure.acts) == acts
    assert result.cost_usd == 0
    root = tmp_path / "v2"
    events = audit(root)
    assert any(e["event"] == "capacity" for e in events)
    assert [e["stop"] for e in events if e["event"] == "planner"] == ["preview_pass"]
    reports = [
        json.loads((root / "private" / (e["artifact"] + ".json")).read_bytes())
        for e in events
        if e.get("gate") == "M3" and e.get("verdict") == "pass"
    ]
    assert not reports[0]["full"] and reports[-1]["full"]
    assert dict(reports[-1]["report"]["stats"])["release_eligible"] == 1
    blind = [e for e in events if e.get("gate") == "blind" and e.get("verdict") == "pass"]
    distribution = json.loads((root / "private" / (blind[-1]["artifact"] + ".json")).read_bytes())
    for group in distribution["positions"].values():
        assert group["options"] == [9, 0, 0]
        assert group["correct"] == group["notes"] and sum(group["correct"]) == 9
    calls = Counter(r.prompt_version for r in client.calls)
    assert calls["S1/intent.v1"] == calls["M9/critic.v1"] == 1
    assert not any(r.layer in {"G2", "G3", "G4", "G5"} for r in client.calls)
    assert calls["M8/patch.v2"] == (1 if acts == 1 else 0)
    assert calls["M12a/blind.v1"] == 54
    if acts == 1:
        assert len(reports) == 3
        assert any(e.get("codes") == [issues.M_BLIND_INFERENCE_FAIL] for e in events)
        assert sum(e.get("hit", False) for e in events if e.get("prompt") == "M12a/blind.v1") == 18
    play_to_end(root, result, client)
    if acts == 3:
        _check_generated_settlement(result)
    if acts == 1:
        resume = FakeLLMClient([])
        same = compile_scenario(spec, llm_client=resume, **options)
        assert same.package == result.package and not resume.calls


def _check_generated_settlement(result):
    """从实际生成的 M2 图找三个见证，再用纯发行包重放，不依赖归档行动名。"""
    sc, package = result.frozen.scenario, result.package
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, CONFIG.version)
    report, graph = validate(sc, MEDIUM_SCALE, metrics, InvestigationPlugin(MEDIUM_SCALE), CATALOG)
    assert report.passed and graph is not None
    paths = player_paths(sc, build_index(sc), graph)["paths"]
    world = World(
        profiles=[],
        rules_version=CONFIG.version,
        catalog_version=CATALOG.version,
        library_sha256="0" * 64,
    )
    spec = HeirSpec(profile_id="p", name="孟", created_at=NOW, proficiency=(2, 2, 2, 2, 1, 1, 1, 1))
    player = create_profile(world, spec, CONFIG).profiles[0]
    args = package, CATALOG, CONFIG
    for path, tier, points in (
        ("all_proven", "perfect", 160),
        ("all_mid_wrong_with_proof", "recovered", 80),
        ("zero_knowledge", "guess", 0),
    ):
        save = new_run(player, *args, run_id=make_run_id(package), oracle_seed=7, saved_at=NOW)
        session = replay(save, *args)
        for action in paths[path]:
            session = advance_verified(session, *args, action, saved_at=NOW)
        locked = player.model_copy(update={"active_run": save.run_id})
        fresh = world.model_copy(update={"profiles": [locked]})
        updated, row = settle(
            fresh,
            session.save,
            *args,
            abandon=False,
            settled_at=NOW,
            heir=None,
            settlement_key=local_key(),
        )
        assert (row.clear_tier, row.points_earned) == (tier, points)
        assert (bool(updated.first_clears), bool(updated.main_arc), bool(updated.codex)) == (
            tier == "perfect",
        ) * 3


def test_engine_isolation_and_cli(tmp_path):
    for name in ("compile", "batch"):
        args = [name, "--catalog", "cat", "--llm-config", "cfg", "--run-id", "r"]
        assert _arguments(args).engine == "legacy"
        assert _arguments([*args, "--engine", "v2"]).engine == "v2"
    opts = dict(catalog=CATALOG, workdir=tmp_path, run_id="same", seeds=[SPEC.seed])
    client = FakeLLMClient([TimeoutError()])
    report = run_batch(SPEC, llm_client=client, engine="v2", **opts)
    assert report.pass_rate == 0 and client.calls[0].prompt_version == "S1/intent.v1"
    with pytest.raises(ValueError, match="不同的计划"):
        run_batch(SPEC, llm_client=client, **opts)
    with pytest.raises(ValueError, match="引擎"):
        compile_scenario(
            SPEC, catalog=CATALOG, workdir=tmp_path, run_id="t", llm_client=client, engine="v3"
        )


def test_v2_render_retry_and_resume_after_prompt_update(tmp_path, monkeypatch):
    from aimud.orchestrator import diagnostics

    opts = dict(catalog=CATALOG, workdir=tmp_path, run_id="retry", engine="v2", workers=4)
    offline = Offline(SPEC)
    scene = "SC_a0_n0"
    attempts = []

    def echo(req):
        answer = offline(req)
        if req.layer != "G6":
            return answer
        data = json.loads(req.user_prompt)
        if data["scope"] != scene:
            assert "feedback" not in data
            return answer
        attempts.append(data)
        notes = data["locked_terms"]["journals"]
        assert "KN_mark" in notes
        if len(attempts) in (1, 5):
            assert "feedback" not in data
        else:
            feedback = data["feedback"]
            assert issues.E_RENDER_INCOMPLETE in feedback and "KN_mark/journal" in feedback
            assert "locked_terms.journals" in feedback and notes["KN_mark"] not in feedback
        if len(attempts) <= 5:
            answer["journals"].update(notes)
        return answer

    old = diagnostics.versions()
    for path in diagnostics._RENDER_UPDATE:
        old[path] = "0" * 64
    with monkeypatch.context() as patch:
        patch.setattr(diagnostics, "versions", lambda: old)
        failed = compile_scenario(SPEC, llm_client=FakeLLMClient(echo), **opts)
        for _ in range(2):
            blocked = FakeLLMClient([])
            again = compile_scenario(SPEC, llm_client=blocked, **opts)
            assert again.error_code == failed.error_code and not blocked.calls
    assert failed.error_code == issues.E_RENDER_INCOMPLETE and failed.retries == 3
    manifest = tmp_path / "retry/checkpoints.json"
    state = json.loads(manifest.read_bytes())
    assert "G6/" + scene not in state["entries"]
    assert all(f"G6/SC_a0_n{i}" in state["entries"] for i in (1, 2, 3))
    resumed = FakeLLMClient(echo)
    result = compile_scenario(SPEC, llm_client=resumed, **opts)
    assert result.status == "frozen" and result.retries == 4
    assert len(attempts) == 6
    assert not any(r.prompt_version in {"S1/intent.v1", "G6/joint.v1"} for r in resumed.calls)
    scopes = [json.loads(r.user_prompt)["scope"] for r in resumed.calls if r.layer == "G6"]
    assert scopes.count(scene) == 2 and "global" in scopes
    assert not set(scopes).intersection(f"SC_a0_n{i}" for i in (1, 2, 3))
    assert not json.loads(manifest.read_bytes())["scene_feedback"]


def test_render_prompt_update_cannot_mask_semantic_change(tmp_path):
    from aimud.orchestrator import diagnostics
    from aimud.orchestrator.checkpoints import Checkpoints, Ref

    store = Checkpoints(tmp_path, "a" * 64)
    state = store.state
    state.versions = diagnostics.versions()
    state.versions["prompts/S1/intent.v1.md"] = "b" * 64
    state.versions["prompts/G6/render.v2.md"] = "b" * 64
    state.entries["G1/S1"] = Ref(layer="G1", digest="c" * 64, parents=[])
    state.entries["G5.5"] = Ref(layer="G5.5", digest="d" * 64, parents=[])
    state.retries["G6/global"] = 3
    diagnostics.Audit(store, "retry").dependencies()
    assert not state.entries


def test_invalid_semantic_feedback_preserves_g0_and_never_caches_bad_s1(tmp_path):
    bad = offline_semantic(SPEC)
    q = bad["intent"]["questions"][0]
    next(c for c in q["candidates"] if c["value"] == q["answer"]).update(
        outcome="end", target="ED_safe"
    )
    first = FakeLLMClient([bad, TimeoutError()])
    opts = dict(catalog=CATALOG, workdir=tmp_path, run_id="retry", engine="v2")
    stopped = compile_scenario(SPEC, llm_client=first, **opts)
    assert stopped.status == "failed" and stopped.stage == "G1"
    assert issues.E_CP_MID_NO_EFFECT in first.calls[-1].user_prompt
    manifest = tmp_path / "retry/checkpoints.json"
    assert set(json.loads(manifest.read_bytes())["entries"]) == {"G0"}
    second = FakeLLMClient([offline_semantic(SPEC), TimeoutError()])
    resumed = compile_scenario(SPEC, llm_client=second, **opts)
    assert resumed.stage == "G6"
    assert issues.E_CP_MID_NO_EFFECT in second.calls[0].user_prompt
    assert set(json.loads(manifest.read_bytes())["entries"]) == {"G0", "G1/S1", "G5.5"}
    legacy = FakeLLMClient([TimeoutError()])
    compile_scenario(SPEC, llm_client=legacy, **{**opts, "engine": "legacy"})
    assert legacy.calls[0].prompt_version.startswith("G1/")
    assert set(json.loads(manifest.read_bytes())["entries"]) == {"G0"}


def test_v2_structure_rollback_replans_without_llm_dsl_and_l4_invalidates_author(tmp_path):
    from aimud.compiler.common import GateError
    from aimud.contracts.patch import RepairDirective
    from aimud.orchestrator import pipeline
    from aimud.orchestrator.checkpoints import Checkpoints
    from aimud.seeder import sample_seed_card

    card = sample_seed_card(SPEC)
    first = FakeLLMClient([offline_semantic(SPEC)])
    identity = pipeline._input_hash(SPEC, CATALOG, first, "v2")
    run = pipeline._Run(SPEC, CATALOG, first, "r", Checkpoints(tmp_path, identity), engine="v2")
    _, draft, _ = run._structure(card)
    retry = RepairDirective(level="L2", action="rollback", target_layer="G3", reason="菜单冲突")
    run._rollback(retry, GateError(issues.E_NO_MENU_PLAN, "冲突").issues)
    resumed = FakeLLMClient([])
    store = Checkpoints(tmp_path, identity)
    assert store.state.rejected == {draft.content_hash: "menu"}
    assert set(store.state.entries) == {"G1/S1"}
    run = pipeline._Run(SPEC, CATALOG, resumed, "r", store, engine="v2")
    _, replan, _ = run._structure(card)
    assert draft.content_hash != replan.content_hash and not resumed.calls
    reset = RepairDirective(level="L4", action="rollback", target_layer="G1", reason="真相冲突")
    run._rollback(reset, GateError(issues.E_FACT_CONFLICT, "冲突").issues)
    assert not store.state.rejected and not store.state.entries
    assert run._feedback("G1/S1") == issues.E_FACT_CONFLICT


def test_s1_terminal_gate_failure_is_distinct_from_interrupted_last_attempt(tmp_path, monkeypatch):
    from aimud.orchestrator import diagnostics

    opts = dict(catalog=CATALOG, workdir=tmp_path, run_id="terminal", engine="v2")
    bad = offline_semantic(SPEC)
    bad["truth"]["agenda"] = ""
    # 三次本地拒绝后的最后一次请求超时，尚有恢复机会。
    paused = FakeLLMClient([bad, bad, bad, TimeoutError()])
    result = compile_scenario(SPEC, llm_client=paused, **opts)
    assert result.error_code == "TimeoutError" and result.retries == 3
    assert len(paused.calls) == 4
    last = FakeLLMClient([bad])
    result = compile_scenario(SPEC, llm_client=last, **opts)
    assert result.error_code == issues.E_SEED_EMPTY and len(last.calls) == 1
    assert "truth.agenda" in last.calls[0].user_prompt
    blocked = FakeLLMClient([])
    result = compile_scenario(SPEC, llm_client=blocked, **opts)
    assert result.error_code == issues.E_SEED_EMPTY and not blocked.calls
    versions = diagnostics.versions()
    versions["prompts/S1/intent.v1.md"] = "b" * 64
    monkeypatch.setattr(diagnostics, "versions", lambda: versions)
    fresh = FakeLLMClient([bad, TimeoutError()])
    result = compile_scenario(SPEC, llm_client=fresh, **opts)
    assert result.error_code == "TimeoutError" and result.retries == 4
    assert "feedback" not in json.loads(fresh.calls[0].user_prompt)
