"""正式冻结件独立校验，重建全图反例并核对发行投影。"""

import json
from pathlib import Path

import pytest

from aimud.archetypes import get_plugin
from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.freeze import load_frozen
from aimud.contracts.meta import DEFAULT_META_CONFIG, Catalog
from aimud.contracts.pipeline import LayerEnvelope, content_digest
from aimud.contracts.play import load_play_package, project_for_play
from aimud.contracts.state import build_index
from aimud.orchestrator.pipeline import Review
from aimud.sim import check
from aimud.text_gates.player_audit import control_quality, player_paths
from aimud.validator import check_menu_plan, validate

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "docs/reports/live-compile-2026-12-14/v2-live-medium-s1-v4-frozen"


@pytest.fixture(scope="module")
def archive():
    cat = Catalog.model_validate_json((ROOT / "fixtures/catalog/v1.frozen.json").read_bytes())
    frozen = load_frozen((LIVE / "frozen.json").read_text("utf8"), catalog=cat)
    assert project_for_play(frozen) == load_play_package(
        (LIVE / "play.json").read_text("utf8"), catalog=cat
    )
    sc = frozen.scenario
    report, graph = validate(
        sc,
        MEDIUM_SCALE,
        release_metrics_config(sc.meta.scale, sc.meta.difficulty, DEFAULT_META_CONFIG.version),
        get_plugin(sc.meta.archetype, MEDIUM_SCALE),
        cat,
    )
    assert report.passed and graph is not None and graph.state_count == 31722
    audit = dict(issues=report.issues, source=content_digest(sc), full=True, report=report)
    events = [json.loads(line) for line in (LIVE / "events.jsonl").read_bytes().splitlines()]
    assert content_digest(audit) in {e["artifact"] for e in events if e.get("gate") == "M2"}
    return sc, build_index(sc), graph, cat


def test_true_is_reachable_without_reasoning(archive):
    sc, idx, graph, cat = archive
    audit = player_paths(sc, idx, graph)
    assert len(audit["paths"]["zero_knowledge"]) <= 15
    assert len(audit["paths"]["all_mid_wrong"]) <= 15
    assert len(audit["paths"]["zero_and_wrong"]) == 15
    assert len(audit["paths"]["all_proven"]) == 16
    assert len(audit["paths"]["all_mid_wrong_with_proof"]) == 16
    assert audit["repeat_grants"] == 29904 and audit["direct_grants"] == 61423
    assert [
        (a["unproved"], a["selectable"], a["baseline_sets"]) for a in audit["questions"].values()
    ] == [(144, 204, 4), (504, 672, 8), (888, 1176, 8)]
    assert not check_menu_plan(sc, idx, graph)
    result = check(sc, catalog=cat, full_text=True)
    assert result.passed and dict(result.stats)["turn_chars_p95"] == 176


def _review():
    return (
        LayerEnvelope[Review]
        .model_validate_json((LIVE / "G7/G7-b73a7a0b48c6.json").read_bytes())
        .content
    )


def test_balanced_positions_are_not_a_validity_certificate():
    review = _review()
    assert all(s.passed_inference and not s.flagged_option_leak for s in review.summaries)
    quality = control_quality(review.trials)
    assert sorted(q["permutations"] for q in quality.values()) == [5, 6, 6]
    assert all(q["position_locked"] and q["entropy_bits"] == 0 for q in quality.values())


def test_read_time_authorization_rejects_fixed_slots_endings_and_event_promises(archive):
    from aimud.contracts import issues
    from aimud.contracts.scenario import Scenario
    from aimud.llm import FakeLLMClient
    from aimud.text_gates.interactions import grounded_mentions
    from aimud.text_gates.model_gates import run_model_gates

    sc, _, graph, _ = archive
    data = sc.model_dump(mode="json", by_alias=True)
    secret = next(f.statement for f in sc.truth.facts if f.id == "FC_outside")
    lie = "你穿过侧门，永远离开了环廊。"
    next(k for k in data["qualities"]["knowledge"] if k["id"] == "KN_seam")["journal"] = secret
    data["structure"]["acts"][0]["goal_text"] = secret
    data["codex_entries"][0].update(text=secret, title="侧门通向柜台背面")
    next(e for e in data["endings"] if e["id"] == "ED_late")["text"][0]["text"] = lie
    next(e for e in data["events"] if e["id"] == "EV_index")["text"][0]["text"] = "打开抽屉可查账。"
    mutated = Scenario.model_validate(data)
    expected = {
        "KN_seam/journal",
        "AT_counter/goal_text",
        "CX_register/text",
        "CX_register/title",
    }
    covered = set()

    def respond(req):
        payload = json.loads(req.user_prompt)
        if req.prompt_version == "M12a/interactables.v1":
            assert payload["screens"]
            return {
                "undeclared": [
                    {"source": "events", "index": i, "quote": "打开抽屉"}
                    for i, text in enumerate(payload["events"])
                    if "打开抽屉" in text
                ]
            }
        protected = {row["statement"] for row in payload.get("restricted_twists", [])}
        assert {t.statement for t in sc.truth.twists} <= set(payload["sealed"]) | protected
        flagged = []
        for row in payload["items"]:
            covered.add(row["slot"])
            if row["slot"] not in expected:
                continue
            assert row["text"] in (secret, "侧门通向柜台背面")
            assert secret in payload["forbidden_facts"] and secret not in payload["allowed"]
            flagged.append(row["id"])
        return {"flagged": flagged}

    findings = run_model_gates(
        mutated,
        build_index(mutated),
        graph,
        contracts=[],
        llm_client=FakeLLMClient(respond),
        run_id="leak",
    )
    assert {f.refs[0] for f in findings if f.code == issues.M_SEMANTIC_SPOILER} == expected
    assert {k.id + "/journal" for k in sc.qualities.knowledge} <= covered
    assert {a.id + "/goal_text" for a in sc.structure.acts} <= covered
    assert not any(slot.startswith("ED_") for slot in covered)
    # 结局交给强审。相同反例必须携带所有入口和实际前文，且能定位到有效 ED。
    from aimud.critic.reviewer import review_with_paths
    from aimud.text_gates.reading import reading_context

    def critique(req):
        assert req.tier == "strong" and req.prompt_version == "M9/critic.v1"
        payload = json.loads(req.user_prompt)
        assert any(f["statement"] == secret for f in payload["truth"]["facts"])
        late = next(e for e in payload["endings"] if e["id"] == "ED_late")
        assert late["text"][0]["text"] == lie
        assert payload["ending_paths"].keys() == {e.id for e in sc.endings}
        row = payload["ending_paths"]["ED_late"]
        assert "AC_enlarger__middle" in row["entrances"]
        assert all(
            any(e.startswith(a.id + " ") for e in row["entrances"]) for a in sc.structure.acts
        )
        assert row["preceding_alternatives"][0]
        return dict(
            issues=[
                dict(
                    dimension="twist",
                    severity="error",
                    refs=["ED_late"],
                    message="超时却说已经离馆",
                    suggestion="写明受困",
                )
            ],
            summary="结局矛盾",
        )

    report, dropped = review_with_paths(
        mutated,
        reading_context(mutated, build_index(mutated), graph),
        llm_client=FakeLLMClient(critique),
        run_id="ending",
    )
    assert not dropped and report.issues[0].refs == ["ED_late"]
    assert any(("EV_index/text", 0, "打开抽屉") in grounded_mentions(mutated, i) for i in findings)


def test_required_places_destinations_clock_and_handoff(archive):
    from aimud.compiler.common import GateError
    from aimud.contracts.pipeline import extract_text_bundle
    from aimud.text_gates.narrative import check_narrative, check_places

    check_places(["牌厅｜银镜｜木匣半开", "门厅｜铜锁｜墙角有风"])
    for second in ("牌厅｜铜锁｜墙角有风", "门厅｜银镜｜墙角有风", "门厅｜铜锁｜木匣半开"):
        with pytest.raises(GateError):
            check_places(["牌厅｜银镜｜木匣半开", second])
    part = extract_text_bundle(archive[0])
    current = {v.slot: v for v in part.variants}
    payload = dict(
        places={"SC_type": "牌厅"},
        stage_objects=["木牌", "铜牌", "瓷牌"],
        entrances={
            "ED_true": [{"results": [current["AC_type__shutter/outcome/success/text"].text]}]
        },
    )
    for slot, detail, corrected in [
        (
            "SC_type/first_visit",
            dict(place="牌厅", landmark="银镜"),
            "牌厅的银镜下摆着木牌、铜牌和瓷牌。",
        ),
        ("AC_gate__ticket/label", dict(destination="孔房"), "查袋后前往孔房"),
        (
            "AC_gate__ticket/outcome/success/text",
            dict(destination="孔房"),
            "你拿起纸袋，走到孔房。",
        ),
        ("AC_bath__date/outcome/success/text", dict(tick_range=[0, 3]), "计时牌边沿沾了药水。"),
        ("ED_true/text", {}, "门外的电车正在报站。"),
    ]:
        payload["slots"] = [dict(slot=slot, variant_index=0, **detail)]
        with pytest.raises(GateError):
            check_narrative(payload, part)
        part.variants[part.variants.index(current[slot])] = current[slot].model_copy(
            update={"text": corrected}
        )
        check_narrative(payload, part)


@pytest.mark.parametrize(
    ("text", "accepted"),
    [
        ("沿遮光帘道走到 底片抽屉", True),
        ("你走到 底片抽屉 前", True),
        ("沿遮光帘道看见 底片抽屉", False),
        ("沿遮光帘道走到 底片柜", False),
    ],
)
def test_destination_requires_verb_and_exact_place_with_whitespace(archive, text, accepted):
    from aimud.compiler.common import GateError
    from aimud.contracts.pipeline import extract_text_bundle
    from aimud.text_gates.narrative import check_narrative

    part = extract_text_bundle(archive[0])
    slot = "AC_gate__ticket/label"
    row = next(v for v in part.variants if v.slot == slot and v.variant_index == 0)
    part.variants[part.variants.index(row)] = row.model_copy(update={"text": text})
    payload = dict(
        places={"SC_gate": "底片抽屉"},
        slots=[dict(slot=slot, variant_index=0, destination="底片抽屉")],
    )
    if accepted:
        check_narrative(payload, part)
    else:
        with pytest.raises(GateError, match="须明确移动到"):
            check_narrative(payload, part)
