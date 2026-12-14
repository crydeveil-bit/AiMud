"""重投《门厅刻痕》S1 和冻结文本，检查真实图、三阶段写作依赖及局部重画。"""

import json
from pathlib import Path

import pytest

from aimud.contracts.pipeline import TextRenderBundle, content_digest, extract_text_bundle
from aimud.contracts.play import PlayPackage, project_for_play
from aimud.contracts.scenario import FrozenScenario
from aimud.contracts.state import build_index, knowledge_set
from aimud.interpreter import initial_state, step
from aimud.llm import FakeLLMClient
from aimud.orchestrator import pipeline
from aimud.orchestrator.checkpoints import Checkpoints
from aimud.seeder import sample_seed_card
from aimud.text_gates.guidance import repair_target
from compiler.sample import CATALOG, SPEC
from runtime.runtime_helpers import ScriptedOracle

LIVE = (
    Path(__file__).resolve().parents[2]
    / "docs/reports/live-compile-2026-12-14/v2-live-small-s1-frozen"
)
WIN = "AC_a0_n4__west"


@pytest.fixture(scope="module")
def archive():
    frozen = FrozenScenario.model_validate_json((LIVE / "frozen.json").read_bytes())
    assert project_for_play(frozen) == PlayPackage.model_validate_json(
        (LIVE / "play.json").read_bytes()
    )
    return frozen.scenario


def test_no_hidden_gate_on_the_mid_choice_or_notes(archive):
    idx = build_index(archive)
    state = initial_state(archive, idx)
    for action in ["AC_a0_n0__walk0", "AC_a0_n1__walk1", "AC_a0_n2__lamp5", WIN]:
        assert not knowledge_set(idx, state)
        state = step(archive, idx, state, action, ScriptedOracle()).state
    assert state.ended == "ED_true"


def test_live_render_and_scoped_redraw(tmp_path, archive):
    text = extract_text_bundle(archive)
    original = json.loads(next(LIVE.glob("G5.5-*.json")).read_bytes())["content"]
    expected = {}
    for scene in original["scenes"]:
        if scene["id"] in {"SC_a0_n2", "SC_a0_n3"}:
            a = scene["actions"][0]
            assert a["id"].endswith("__stamp")
            seed = "另查本场细节，" + scene["text"]["first_visit"][-1]["seed"]
            assert seed.split("，", 1)[1] not in a["label"][0]["seed"]
            b = a["outcomes"][0][1]
            b["narration_seed"] = b["text"][0]["seed"] = a["label"][0]["seed"] = seed
    overrides = {}

    def answer(req):
        data = json.loads(req.user_prompt)
        if req.layer == "G1":
            return json.loads(next(LIVE.glob("G1-*.json")).read_bytes())["content"]
        assert req.layer == "G6"
        expected[data["scope"]] = data
        slots = {(r["slot"], r["variant_index"]) for r in data["slots"]}
        return TextRenderBundle(
            variants=[
                v.model_copy(update={"text": overrides.get(v.slot, v.text)})
                for v in text.variants
                if (v.slot, v.variant_index) in slots
            ],
            journals={k["id"]: text.journals[k["id"]] for k in data["knowledge"]},
            codex=text.codex if data["scope"] == "global" else [],
            act_goals=text.act_goals if data["scope"] == "global" else {},
        )

    client = FakeLLMClient(answer)
    store = Checkpoints(tmp_path, "0" * 64)
    run = pipeline._Run(SPEC, CATALOG, client, "hall", store, engine="v2")
    graph, draft, analysis = run._structure(sample_seed_card(SPEC))
    assert draft.content.model_dump(mode="json", by_alias=True) == original
    keys = analysis.keys()
    assert analysis.state_count == 744 and sum(len(analysis.edges(k)) for k in keys) == 2652
    bundle = run._render(graph, draft, analysis)
    assert len(expected) == 13 and list(expected)[-1] == "global"
    scene_prompts = [r.user_prompt for r in client.calls if r.prompt_version == "G6/render.v2"]
    prefixes = {prompt.partition('"scope":"')[0] for prompt in scene_prompts}
    (prefix,) = prefixes
    assert '"style_guide":' in prefix and '"content_prefs":' in prefix
    for job, part in run._split(bundle.content):
        saved = store.state.entries["G6/" + job.scope]
        assert saved.digest == content_digest(part)
        assert saved.context == content_digest(job.payload)

    joint = expected["questions-CP_mid"]
    (note,) = joint["fixed_slots"]
    assert note["check_presence"] == ["巡夜者"]
    assert note["supports"] == ["CP_mid", "CP_final"]
    assert [(p["scene"], p["opening"]) for p in note["sources"]] == [
        ("SC_a0_n0", True),
        ("SC_a0_n3", False),
        ("SC_a0_n9", False),
    ]
    for source in note["sources"]:
        assert source["baseline_effective"]
        job = expected[source["scene"]]
        row = next(r for r in job["slots"] if r["slot"] == source["slot"])
        assert row["grants_knowledge"] == ["KN_mark"] and row["allowed_facts"] == ["FC_mark"]
        assert "narration_seed" not in row and "口音" not in row["seed"]
        assert job["locked_terms"]["journals"] == text.journals
    mid = [r for r in expected["SC_a0_n1"]["slots"] if r.get("choice_stage") == "mid"]
    assert sorted(r["flow"] for r in mid) == ["continue", "end_scenario", "end_scenario"]
    assert all(r["allowed_facts"] == [] and r["seed"] != r["author_consequence"] for r in mid)

    final = expected["global"]
    assert any("没有指针" in s for s in final["settings"]["AT_hall"])
    assert "FC_mark" in final["ending_only"]["facts"]
    entrances = final["entrances"]
    (win,) = entrances["ED_true"]
    assert win["action"] == WIN and win["labels"] == ["沿划痕最深的一侧走"]
    assert win["results"] and win["first_visit"]
    assert {r["action"] for r in entrances["ED_safe"]} == {"AC_a0_n0__escape", "AC_a0_n4__north"}
    assert {r.get("action", r.get("event")) for r in entrances["ED_fail"]} == {
        "AC_a0_n1__east",
        "AC_a0_n1__west",
        "AC_a0_n4__east",
        "EV_t5",
    }
    timeout = next(r for r in entrances["ED_fail"] if "event" in r)
    assert timeout["kind"] == "tick" and "action" not in timeout and not timeout["local_texts"]
    target = repair_target(archive, analysis, graph.content.contracts, {(WIN + "/label", 0)})
    assert [r["slot"] for r in target["slots"]] == [WIN + "/label"]
    context = target["action_context"][WIN]
    assert context["results"]["success"] == win["results"] and list(context["endings"]) == [
        "ED_true"
    ]

    # 局部失效重画只读实际入口。普通调查文案变化不应重复请求结局。
    for action, scopes in [
        ("AC_a0_n0__walk0", ["SC_a0_n0"]),
        (WIN, ["SC_a0_n4", "global"]),
    ]:
        expected.clear()
        overrides[action + "/outcome/success/text"] = "墙根亮起一道窄光。"
        store.invalidate(["G6", "G6/" + scopes[0]])
        run._render(graph, draft, analysis)
        assert list(expected) == scopes
    (changed,) = expected["global"]["entrances"]["ED_true"]
    assert changed["results"] == ["墙根亮起一道窄光。"]
