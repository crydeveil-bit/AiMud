"""《回字相馆》离线注入。只验证审校读集、真实门禁与阻发，不推定模型判断正确。"""

import json
from collections import Counter

from aimud.contracts import issues
from aimud.contracts.effects import GrantKnowledge
from aimud.contracts.pipeline import extract_text_bundle
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.critic.reviewer import _restore_review_input
from aimud.llm import FakeLLMClient
from aimud.orchestrator import compile_scenario
from aimud.text_gates.disclosure import disclosure
from aimud.text_gates.dispatch import site
from aimud.text_gates.model_gates import run_model_gates
from aimud.text_gates.reading_probe import Reading, compare_notes
from compiler.sample import CATALOG

from .test_s2_review_cache import INTERACT, LIVE, SPEC, SPOILER
from .test_s2_review_cache import archive as archive
from .test_v4_controls import _assert_blocked


def test_authorization_stops_at_granted_fact_and_does_not_spread(archive):
    sc, _, graph, analysis, _ = archive
    facts = {f.id: f.statement for f in sc.truth.facts}
    twists = {t.id: t.statement for t in sc.truth.twists}
    data = sc.model_dump(mode="json", by_alias=True)
    # 许可句后追加新增因果，再把同一条许可事实挪到未获许可的入幕目标。
    photo = "错裁一张，相纸便认修片工为补位。"
    worker = "他若照规矩交相，灯签下一回就会认他作祭。"
    next(k for k in data["qualities"]["knowledge"] if k["id"] == "KN_future")["journal"] += photo
    action = next(
        a for s in data["scenes"] for a in s["actions"] if a["id"] == "AC_red__apprentice"
    )
    action["outcomes"][0][1]["text"][0]["text"] += worker
    data["structure"]["acts"][0]["goal_text"] = facts["FC_future"]
    mutated = Scenario.model_validate(data)
    batches = {}

    def answer(request):
        if request.prompt_version == INTERACT:
            return {"undeclared": []}
        assert request.prompt_version == SPOILER
        batch = json.loads(request.user_prompt)
        restricted = {
            r["statement"]: r["allowed_premises"] for r in batch.get("restricted_twists", [])
        }
        assert set(twists.values()) <= set(batch["sealed"]) | set(restricted)
        assert {law.statement for law in sc.truth.laws} <= set(batch["sealed"])
        flagged = []
        for row in batch["items"]:
            batches[row["slot"]] = batch
            if (
                any(
                    addition in row["text"] and addition in statement
                    for addition in (photo, worker)
                    for statement in restricted
                )
                or row["text"] in batch["forbidden_facts"]
            ):
                flagged.append(row["id"])
        return {"flagged": flagged}

    findings = run_model_gates(
        mutated,
        build_index(mutated),
        analysis,
        contracts=graph.content.contracts,
        llm_client=FakeLLMClient(answer),
        run_id="leak",
    )
    assert {tuple(f.refs) for f in findings if f.code == issues.M_SEMANTIC_SPOILER} == {
        ("KN_future/journal", "0"),
        ("AC_red__apprentice/outcome/success/text", "0"),
        ("AT_counter/goal_text", "0"),
    }
    for key, twist in [("future", "TW_photo"), ("worker", "TW_worker")]:
        fact = facts["FC_" + key]
        sources = [
            a.id
            for room in sc.scenes
            for a in room.actions
            for _, block in a.outcomes
            if any(isinstance(e, GrantKnowledge) and e.k == "KN_" + key for e in block.effects)
        ]
        assert len(sources) == 5
        for slot in [f"KN_{key}/journal", *(s + "/outcome/success/text" for s in sources)]:
            batch = batches[slot]
            assert batch["allowed"] == [fact] and fact not in batch["forbidden_facts"]
            assert batch["restricted_twists"] == [
                dict(statement=twists[twist], allowed_premises=[fact])
            ]
            assert twists[twist] not in batch["sealed"]
        for slot in ["AT_counter/goal_text", *(s + "/label" for s in sources)]:
            assert fact in batches[slot]["forbidden_facts"]
            assert twists[twist] in batches[slot]["sealed"]
    # 即使反转涉及的事实全已知，它们之间的秘密因果仍要审。
    all_known = disclosure(sc, facts)
    assert {r["statement"] for r in all_known["restricted_twists"]} == set(twists.values())


def test_archive_passes_light_checks_but_critic_blocks_bad_ending_and_resume(tmp_path):
    sc = Scenario.model_validate_json((LIVE / "assembled-final.json").read_bytes())
    story = json.loads((LIVE / "G1-5de5ff10218c.json").read_bytes())["content"]
    bundle = extract_text_bundle(sc)
    texts = {(v.slot, v.variant_index): v.text for v in bundle.variants}

    def answer(request):
        data = json.loads(request.user_prompt)
        if request.prompt_version == "S1/intent.v1":
            return story
        if request.prompt_version == "G6/render.v2":
            return dict(
                variants=[
                    dict(
                        slot=r["slot"],
                        variant_index=r["variant_index"],
                        text=texts[r["slot"], r["variant_index"]].removeprefix(
                            r.get("recorded_before", "")
                        ),
                    )
                    for r in data["slots"]
                ],
                journals={k["id"]: bundle.journals[k["id"]] for k in data["knowledge"]},
                act_goals=bundle.act_goals if data["acts"] else {},
                codex=bundle.codex if data["codex"] else [],
            )
        if request.prompt_version == INTERACT:
            return {"undeclared": []}
        if request.prompt_version == SPOILER:
            assert all(not row["slot"].startswith("ED_") for row in data["items"])
            return {"flagged": []}
        if request.prompt_version == "M12a/blind.v1":
            if "notes" not in data:
                return {"pick": (site.get().trial // 3) % 3}
            view = Reading((), tuple(data["notes"]), tuple((x, True) for x in data["options"]))
            choice = compare_notes(view)
            assert choice is not None
            return {"pick": choice - 1}

        assert request.prompt_version == "M9/critic.v1" and request.tier == "strong"
        assert _restore_review_input(request.user_prompt) == sc
        assert data["single_mentions"] == {"CP_role": ["KN_missing"]}
        paths = data["ending_paths"]
        assert paths.keys() == {e.id for e in sc.endings}
        assert all(path["preceding_alternatives"][0] for path in paths.values())
        assert set(paths["ED_safe"]["entrances"]) == {
            "AC_returns__leave",
            "AC_collect__leave",
            "AC_type__shutter",
            "AC_type__leave",
        }
        assert paths["ED_true"]["entrances"] == ["AC_type__retouch"]
        assert set(paths["ED_late"]["entrances"]) == {
            f"AT_{act} 时钟事件 EV_{act}4" for act in ("counter", "darkroom", "hall")
        }
        assert len(paths["ED_late"]["preceding_alternatives"][0]) == 3
        return dict(
            summary="多入口矛盾",
            issues=[
                dict(
                    dimension="twist",
                    severity="error",
                    refs=["ED_late", "EV_counter4"],
                    message="第一幕超时却预设已在暗房。",
                    suggestion="仅写三幕共有的征兆。",
                )
            ],
        )

    opts = dict(catalog=CATALOG, workdir=tmp_path, engine="v2", workers=4, run_id="s2")
    client = FakeLLMClient(answer)
    result = compile_scenario(SPEC, llm_client=client, **opts)
    _assert_blocked(tmp_path / "s2", result, "M9", "critic_review_required")
    calls = Counter(r.prompt_version for r in client.calls)
    assert calls["G6/render.v2"] == 31 and not calls["G6/joint.v1"]
    assert calls[INTERACT] == 30
    assert calls["M12a/blind.v1"] == 54 and calls["M9/critic.v1"] == 1
    assert not calls["M8/patch.v2"]
    again = FakeLLMClient([])
    result = compile_scenario(SPEC, llm_client=again, **opts)
    _assert_blocked(tmp_path / "s2", result, "M9", "critic_review_required")
    assert not again.calls
