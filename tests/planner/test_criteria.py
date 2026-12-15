"""实盘题外筛选条件、摘要继承、联合证明和 S1/G6 的局部回喂。"""

import json
from pathlib import Path

import pytest

from aimud.compiler.planner.criteria import journal_criteria
from aimud.compiler.planner.intent import IntentError
from aimud.compiler.planner.semantic import Semantic, bind_semantic, load_module
from aimud.contracts import issues
from aimud.contracts.pipeline import GenSpec, LayerEnvelope
from aimud.llm import FakeLLMClient
from aimud.orchestrator import compile_scenario
from aimud.seeder import sample_seed_card

from .test_engine import CAT
from .test_semantic import offline_semantic

ROOT = Path(__file__).resolve().parents[2] / "docs/reports/live-compile-2026-12-14"
LIVE = "v2-live-medium-s1-v2"
SPEC = GenSpec(scale="medium", difficulty="D2", seed=1, catalog_version=CAT.version)
QUOTES = {
    "KN_holes": "留样左孔起毛",
    "KN_seam": "留样单线锁边",
    "KN_cuff": "样片左侧露袖缝",
    "KN_mirror": "样片后领有横折",
    "KN_duties": "每人限占一格",
    "KN_hand": "跑堂只收净手印",
}


def archive(folder=LIVE):
    (path,) = (ROOT / folder).glob("G1-*.json")
    return (
        LayerEnvelope[Semantic]
        .model_validate_json(path.read_bytes())
        .content.model_dump(mode="json")
    )


def grounded():
    raw = archive()
    facts = {f["id"]: f for f in raw["truth"]["facts"]}
    for q in raw["intent"]["questions"]:
        for row in q["observations"]:
            row["criterion"] = phrase = QUOTES[row["knowledge"]]
            fact = facts[row["facts"][0]]
            row["claim"] = phrase + "。" + row["claim"]
            fact["statement"] = phrase + "。" + fact["statement"]
    return raw


def bind(raw):
    return bind_semantic(
        load_module(SPEC), Semantic.model_validate(raw), SPEC, sample_seed_card(SPEC).content
    )


def test_original_blind_premise_is_missing_before_the_planner_and_stays_exhausted(tmp_path):
    with pytest.raises(IntentError) as err:
        bind(archive())
    assert err.value.refs == ("CP_bag", "KN_holes", "KN_seam", "CP_crop", "KN_cuff", "KN_mirror")
    opts = dict(catalog=CAT, engine="v2", workdir=tmp_path, run_id="missing")
    client = FakeLLMClient([archive()] * 4)
    result = compile_scenario(SPEC, llm_client=client, **opts)
    assert result.stage == "G1" and result.error_code == issues.E_CP_UNINFERABLE
    assert [c.prompt_version for c in client.calls] == ["S1/intent.v1"] * 4
    correction = json.loads(client.calls[1].user_prompt)["feedback"]
    assert all(k in correction for k in (*err.value.refs, "criterion"))
    assert "二号袋" not in correction and "第二张相纸" not in correction
    state = json.loads((tmp_path / "missing/checkpoints.json").read_bytes())
    assert set(state["entries"]) == {"G0"}
    blocked = FakeLLMClient([])
    assert compile_scenario(SPEC, llm_client=blocked, **opts).error_code == result.error_code
    assert not blocked.calls


def test_legacy_positive_sources_are_not_rejected_by_vocabulary_or_background_duplicates():
    bind(archive("v2-live-medium-s1"))
    bind(offline_semantic(SPEC))  # 联立与时间轴
    raw = grounded()
    for q in raw["intent"]["questions"]:
        for row in q["observations"]:
            del row["criterion"]
    bind(raw)  # 规则在题内也有，背景仍提到同一组条件。
    raw = archive()
    for f in raw["truth"]["facts"]:
        if f["id"] == "FC_rule":
            f["statement"] = "值夜者必须登记且同时交班。"
    bind(raw)  # 弱信号不能单独作为拒绝理由。


@pytest.mark.parametrize("where", ["claim", "fact", "absent", "name", "forbidden", "external"])
def test_declared_criterion_must_be_local_and_renderable(where):
    raw = grounded()
    row = raw["intent"]["questions"][0]["observations"][0]
    fact = next(f for f in raw["truth"]["facts"] if f["id"] == "FC_holes")
    if where == "claim":
        row["claim"] = row["claim"].split("。", 1)[1]
    elif where == "fact":
        fact["statement"] = fact["statement"].split("。", 1)[1]
    elif where == "absent":
        del row["criterion"]
    elif where == "name":
        row["criterion"] = "二号袋"
    elif where == "forbidden":
        raw["truth"]["facts"][-1]["spoiler_terms"].append(row["criterion"])
    else:
        row["cells"]["三号袋"]["reason"] = "依照FC_rule排除，不得复述此句。"
    with pytest.raises(IntentError) as exc:
        bind(raw)
    assert exc.value.code == issues.E_CP_UNINFERABLE
    assert "KN_holes" in exc.value.refs and "不得复述" not in str(exc.value)


def test_candidate_fragments_and_complete_answers_are_not_independent_references():
    raw = archive()
    fragments = iter(["左孔齐整", "单线锁边", "画面左侧", "一道横折痕"])
    for q in raw["intent"]["questions"][:2]:
        for row in q["observations"]:
            row["criterion"] = next(fragments)
    with pytest.raises(IntentError) as exc:
        bind(raw)
    assert {"CP_bag", "CP_crop"} <= set(exc.value.refs)
    for label in ("从柜台取走一号袋", "从柜台取走二号袋"):
        raw = json.loads(json.dumps(grounded(), ensure_ascii=False).replace("留样左孔起毛", label))
        with pytest.raises(IntentError):
            bind(raw)


def test_joint_exclusion_cannot_borrow_another_proof():
    raw = offline_semantic(SPEC)
    joint = raw["intent"]["questions"][1]["joint"][0]
    joint["reason"] += "另据 KN_holes 排除。"
    with pytest.raises(IntentError, match="题外编号"):
        bind(raw)


def test_s1_recovery_and_summary_repair_precede_any_scene_render(tmp_path):
    fixed = grounded()
    fixed["scenes"] = offline_semantic(SPEC)["scenes"]
    criteria = journal_criteria(Semantic.model_validate(fixed).intent, bind(fixed))
    assert criteria["KN_index"] == [QUOTES["KN_holes"], QUOTES["KN_seam"]]
    assert "KN_rule" not in criteria
    journals = {
        "KN_holes": "留样左孔起毛。一、二号袋左孔起毛，三号袋右孔起毛。",
        "KN_seam": "留样单线锁边。一号袋双线，二、三号袋单线。",
        "KN_index": "留样左孔起毛，留样单线锁边。左孔毛见于一、二号，单线见于二、三号。",
        "KN_cuff": "样片左侧露袖缝。第一、第二张袖缝在左，第三张在右。",
        "KN_mirror": "样片后领有横折。第一张无折，第二、第三张有。",
        "KN_duties": "每人限占一格。阿棠占裁印格，阿澈、阿岚未挂牌。",
        "KN_hand": "跑堂只收净手印。阿澈手背沾墨，阿棠藏手，阿岚手净。",
    }

    def joint(call):
        payload = json.loads(call.user_prompt)
        assert call.prompt_version == "G6/joint.v1"
        rows = {r["knowledge"]: r for r in payload["fixed_slots"]}
        assert {k: row["criteria"] for k, row in rows.items()} == {k: criteria[k] for k in rows}
        assert "FC_rule" not in payload["facts"] and "KN_rule" not in rows
        assert all(f'"{k}"' not in call.user_prompt for k in ("answer", "is_correct", "cells"))
        notes = {k: journals[k] for k in rows}
        if "feedback" not in payload:
            if "KN_cuff" in notes:
                notes["KN_cuff"] = "样片左侧露袖缝。"
            if "KN_index" in notes:
                notes["KN_index"] = "一、二号左孔起毛，二、三号单线。"
        else:
            assert any(k + "/journal" in payload["feedback"] for k in notes)
            assert issues.E_CP_UNINFERABLE in payload["feedback"]
        return dict(
            variants=[
                dict(slot=r["slot"], variant_index=r["variant_index"], text=r["seed"].split()[-1])
                for r in payload["slots"]
            ],
            journals=notes,
            act_goals={},
            codex=[],
        )

    client = FakeLLMClient([archive(), fixed, *([joint] * 5), TimeoutError()])
    result = compile_scenario(
        SPEC, catalog=CAT, engine="v2", workdir=tmp_path, run_id="recover", llm_client=client
    )
    assert result.error_code == "TimeoutError", result.message
    assert [c.prompt_version for c in client.calls] == [
        "S1/intent.v1",
        "S1/intent.v1",
        *(["G6/joint.v1"] * 5),
        "G6/render.v2",
    ]
    assert (
        json.loads(client.calls[0].user_prompt)["ending_outcomes"]["ED_portrait"]
        == "escaped_wounded"
    )
    assert json.loads(client.calls[0].user_prompt)["summary_of"] == {
        "KN_index": ["KN_holes", "KN_seam"]
    }
