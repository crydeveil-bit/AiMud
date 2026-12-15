"""从《第七道刻痕》的 S1 原始答卷开始，走真实规划、正式门禁、缓存与 T 闭环。"""

import json
from collections import Counter
from pathlib import Path

from aimud.contracts.issues import M_BLIND_INFERENCE_FAIL, M_OPTION_LEAK, M_SEMANTIC_SPOILER
from aimud.contracts.pipeline import (
    LayerEnvelope,
    StructuralScenario,
    TextRenderBundle,
    content_digest,
)
from aimud.contracts.play import project_for_play
from aimud.contracts.scenario import Scenario
from aimud.llm import FakeLLMClient
from aimud.orchestrator import compile_scenario, diagnostics
from compiler.sample import CATALOG, SPEC, respond

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "docs/reports/live-compile-2026-12-14/v2-live-small-s1"
OUTCOME = "AC_a0_n0__stamp/outcome/success/text"
INTERACT = "M12a/interactables.v1"
BLIND = "M12a/blind.v1"
PATCH = "M8/patch.v2"
CRITIC = "M9/critic.v1"


class Archive:
    def __init__(self):
        self.semantic = json.loads(next(LIVE.glob("G1-*.json")).read_bytes())["content"]
        self.bundle = (
            LayerEnvelope[TextRenderBundle]
            .model_validate_json(next(LIVE.glob("G6-04-*.json")).read_bytes())
            .content
        )

    def __call__(self, req):
        data = json.loads(req.user_prompt)
        if req.layer == "G1":
            return self.semantic
        if req.layer == "G6":
            rows = data["slots"]
            if req.prompt_version == "G6/joint.v1":
                assert data["scope"] == "questions-CP_mid"
                assert [q["id"] for q in data["candidate_groups"]] == ["CP_mid", "CP_final"]
                for q in data["candidate_groups"]:
                    assert q["evidence"] == {"KN_mark": ["FC_mark"]}
                    assert len(q["values"]) == 3 and q["prefix"]["journals"] == ["KN_mark"]
                assert data["fixed_slots"][0]["supports"] == ["CP_mid", "CP_final"]
                assert "涂痕" in data["facts"]["FC_mark"] and "is_correct" not in req.user_prompt
            if data["scope"] == "SC_a0_n0":
                assert next(r for r in rows if r["slot"] == OUTCOME)["grants_knowledge"] == [
                    "KN_mark"
                ]
                if data["locked_terms"]["journals"] != self.bundle.journals:
                    assert "涂痕" in data["locked_terms"]["journals"]["KN_mark"]
                    self.rebound = True
            slots = {(r["slot"], r["variant_index"]) for r in rows}
            return TextRenderBundle(
                variants=[v for v in self.bundle.variants if (v.slot, v.variant_index) in slots],
                journals={k["id"]: self.bundle.journals[k["id"]] for k in data["knowledge"]},
                codex=self.bundle.codex if data["scope"] == "global" else [],
                act_goals=self.bundle.act_goals if data["scope"] == "global" else {},
            )
        if req.prompt_version == BLIND:
            assert data.keys() <= {"options", "notes"}
            if "notes" not in data:
                return {"pick": 0}
            return {
                "pick": next(
                    i
                    for i, label in enumerate(data["options"])
                    if "换名" in label or "被涂掉" in label
                )
            }
        return respond(req)


def _run(path, reply):
    client = FakeLLMClient(reply)
    result = compile_scenario(
        SPEC,
        catalog=CATALOG,
        workdir=path,
        run_id="live",
        llm_client=client,
        workers=4,
        engine="v2",
    )
    return result, Counter(r.prompt_version for r in client.calls)


def _manifest(path):
    return json.loads((path / "live/checkpoints.json").read_bytes())


def _localized():
    # 旧归档换回的辅助槽携带了异场的镜屏。只允许这一处叙事种子三份副本变化。
    source = json.loads((LIVE / "G5.5-51e84a4a1470.json").read_bytes())
    doc = source["content"]
    assert content_digest(StructuralScenario.model_validate(doc)) == source["content_hash"]
    scene = doc["scenes"][3]
    action = scene["actions"][0]
    assert action["id"] == "AC_a0_n3__stamp" and "镜屏" in action["label"][0]["seed"]
    seed = "另查本场细节，" + scene["text"]["first_visit"][-1]["seed"]
    block = action["outcomes"][0][1]
    block["narration_seed"] = block["text"][0]["seed"] = action["label"][0]["seed"] = seed
    return StructuralScenario.model_validate(doc), seed


def test_archive_shared_evidence_repair_and_retest(tmp_path):
    archive = Archive()

    def reply(req):
        data = json.loads(req.user_prompt)
        if (
            req.prompt_version == BLIND
            and "notes" in data
            and "涂痕" not in data["notes"][0]
            and any("被涂掉" in s for s in data["options"])
        ):
            return {"pick": 0}
        if req.prompt_version == PATCH:
            assert [i["code"] for i in data["issues"]] == [M_BLIND_INFERENCE_FAIL]
            (summary,) = data["diagnostics"]["blind_summaries"]
            assert summary["choice_point_id"] == "CP_final" and not summary["passed_inference"]
            return dict(
                scope="global",
                mode="text_only",
                ops=[
                    dict(
                        op="set_journal",
                        knowledge="KN_mark",
                        journal="扶手内侧七道刻痕，最新一道尚温。镜中七人持灯，登记册只见六名，第六行涂痕下还透着另一个名字的笔画。",
                    ),
                    dict(
                        op="set_text_slot",
                        slot=OUTCOME,
                        variant_index=0,
                        text="铜扶手内侧七道刻痕，最浅的一道还热着。镜里七人持灯。登记册摊开那页只有六个名字，第六行墨迹下露出另一道笔画。",
                    ),
                ],
            )
        return archive(req)

    result, calls = _run(tmp_path, reply)
    assert result.status == "frozen", result
    assert result.package == project_for_play(result.frozen)
    assert calls[PATCH] == calls[CRITIC] == calls["G6/joint.v1"] == 1
    assert archive.rebound
    assert (
        result.frozen.scenario.scenes[0]
        .actions[0]
        .outcomes[0][1]
        .text[0]
        .text.startswith("铜扶手内侧七道刻痕")
    )
    assert calls[BLIND] == 72 and calls["G6/render.v2"] > 12
    expected, _ = _localized()
    assert _manifest(tmp_path)["entries"]["G5.5"]["digest"] == content_digest(expected)
    assert _manifest(tmp_path)["retries"] == {"T": 1}


def test_archive_failed_review_resume_binds_actual_prompts(tmp_path, monkeypatch):
    archive = Archive()

    def fail(req):
        if req.prompt_version == INTERACT:
            quote = "摊开的那页只有六个名字"
            if quote in json.loads(req.user_prompt)["outcomes"][0]:
                return {"undeclared": [dict(source="outcomes", index=0, quote=quote)]}
        if req.prompt_version == PATCH:
            return {}  # L0 已用尽时必须停止，不能再嵌套 T 或重跑整剧。
        return archive(req)

    stopped, calls = _run(tmp_path, fail)
    assert stopped.error_code == "StructuredOutputError"
    assert calls[PATCH] == 4 and calls[BLIND] == calls[CRITIC] == 0
    assert calls[INTERACT] == 11 and calls["M12a/spoiler.v1"] == 15
    before = _manifest(tmp_path)
    assert before["entries"]["G7"]["context"]

    # 模拟版本清单已同步但活动 G7 指针仍指向失败快照。仅替换读取的提示正文。
    monkeypatch.setattr(diagnostics, "versions", lambda: before["versions"])
    original = Path.read_bytes
    changed = {ROOT / f"prompts/{INTERACT}.md"}

    def read(path):
        return original(path) + (b"\n" if path in changed else b"")

    monkeypatch.setattr(Path, "read_bytes", read)
    resumed, calls = _run(tmp_path, archive)
    assert resumed.status == "frozen"
    expected = json.loads((LIVE / "assembled-latest.json").read_bytes())
    _, seed = _localized()
    expected["scenes"][3]["actions"][0]["outcomes"][0][1]["narration_seed"] = seed
    assert resumed.frozen.scenario == Scenario.model_validate(expected)
    assert calls == {INTERACT: 11, BLIND: 36, CRITIC: 1}
    changed.add(ROOT / f"prompts/{CRITIC}.md")
    reviewed, calls = _run(tmp_path, archive)
    assert reviewed.status == "frozen" and calls == {CRITIC: 1}
    assert reviewed.package == resumed.package
    again, calls = _run(tmp_path, archive)
    assert again.status == "frozen" and not calls


def test_blind_failure_without_leak_invalidates_joint_job(tmp_path):
    from aimud.compiler.common import GateError
    from aimud.orchestrator import pipeline
    from aimud.orchestrator.checkpoints import Checkpoints
    from aimud.repair import decide_repair
    from aimud.seeder import sample_seed_card

    # 真正的推理失败仍可升级结构回退。即使 L2 换了布局、题组读集未变，也不能再读旧标签。
    client = FakeLLMClient(Archive())
    store = Checkpoints(tmp_path, "0" * 64)
    run = pipeline._Run(SPEC, CATALOG, client, "leak", store, engine="v2")
    graph, draft, analysis = run._structure(sample_seed_card(SPEC))
    run._render(graph, draft, analysis)
    key = "G6/questions-CP_mid"
    assert key in store.state.entries
    issue = GateError(M_BLIND_INFERENCE_FAIL, "不要传给模型", "CP_final").issues
    decision = decide_repair(
        Scenario.model_validate_json((LIVE / "assembled-latest.json").read_bytes()),
        issue,
        llm_client=client,
        run_id="leak",
        retries_in_stage=3,
        allow_rerender=True,
    )
    run._rollback(decision, issue)
    assert key not in store.state.entries
    assert M_BLIND_INFERENCE_FAIL in run._feedback(key) and "不要传给模型" not in run._feedback(key)


def test_two_spoiler_repairs_leave_three_blind_repairs_then_stop_and_resume(tmp_path):
    """重现三幕归档的 9:9 → 9:6，随后注入两次无效补丁；不允许升级或重复抽签。"""
    from aimud.text_gates.dispatch import site

    archive = Archive()
    first = "SC_a0_n0/first_visit"
    start = next(v.text for v in archive.bundle.variants if v.slot == first)
    texts = {start: "灯依次亮起。", "灯依次亮起。": "灯光落在廊下。"}
    changed = "按镜里残影补回被涂掉的名字"

    def reply(req):
        data = json.loads(req.user_prompt)
        if req.prompt_version == "M12a/spoiler.v1":
            return {"flagged": [i["id"] for i in data["items"] if i["text"] in texts]}
        if req.prompt_version == BLIND and site.get().scope == "CP_final":
            correct = next(i for i, label in enumerate(data["options"]) if "被涂掉" in label)
            hit = "notes" in data or changed not in data["options"] or site.get().trial < 6
            return {"pick": correct if hit else (correct + 1) % 3}
        if req.prompt_version == PATCH:
            if data["issues"][0]["code"] == M_SEMANTIC_SPOILER:
                slot, text = first, texts[data["target"]["slots"][0]["text"]]
            else:
                slot, text = "AC_a0_n4__west/label", changed
            return dict(
                scope=data["scope"],
                mode="text_only",
                ops=[dict(op="set_text_slot", slot=slot, variant_index=0, text=text)],
            )
        return archive(req)

    stopped, calls = _run(tmp_path, reply)
    assert stopped.error_code == M_OPTION_LEAK and stopped.retries == 5
    assert calls[PATCH] == 5 and calls[BLIND] == 54 and not calls[CRITIC]
    before = _manifest(tmp_path)
    assert before["retries"] == {"T": 5} and before["text_retries"] == {"text": 2, "blind": 3}
    assert before["candidate"] == 1 and not before["rejected"]
    assert {"G5.5", "G6", "G6/questions-CP_mid", "G7"} <= before["entries"].keys()
    again, calls = _run(tmp_path, [])
    assert again.error_code == M_OPTION_LEAK and not calls and not again.frozen
    assert _manifest(tmp_path)["entries"] == before["entries"]
