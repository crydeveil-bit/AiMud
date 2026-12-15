"""《回字相馆》四轮审校的真实读集。原补丁未归档，按实盘 G7 引用注入同位编辑。"""

import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

import pytest

from aimud.compiler.common import envelope
from aimud.compiler.g6_context import changed_global_slots
from aimud.compiler.g6_render import check_part, render_jobs
from aimud.compiler.planner.lowering import materialize
from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.meta import RULES_VERSION
from aimud.contracts.pipeline import (
    GenSpec,
    LayerEnvelope,
    StructuralScenario,
    TextRenderBundle,
    assemble_scenario,
    content_digest,
    extract_text_bundle,
)
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.llm import FakeLLMClient
from aimud.orchestrator.checkpoints import Checkpoints
from aimud.orchestrator.pipeline import _GLOBAL_HOLD, _Run
from aimud.text_gates.model_gates import run_model_gates
from aimud.text_gates.reading import reading_context
from aimud.validator import InvestigationPlugin, validate
from compiler.sample import CATALOG

LIVE = (
    Path(__file__).resolve().parents[2]
    / "docs/reports/live-compile-2026-12-14/v4-live-medium-s2-probe"
)
SPEC = GenSpec(scale="medium", difficulty="D2", seed=2, catalog_version=CATALOG.version)
INTERACT = "M12a/interactables.v1"
SPOILER = "M12a/spoiler.v1"


@pytest.fixture(scope="module")
def archive():
    sc = Scenario.model_validate_json((LIVE / "assembled-final.json").read_bytes())
    draft = LayerEnvelope[StructuralScenario].model_validate_json(
        (LIVE / "G5.5-3857d3689f02.json").read_bytes()
    )
    graph = envelope("G5.5", materialize(draft.content).graph, [draft.content_hash])
    limits = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    report, analysis = validate(
        sc, MEDIUM_SCALE, limits, InvestigationPlugin(MEDIUM_SCALE), CATALOG
    )
    assert report.passed and analysis
    jobs = render_jobs(draft, graph, analysis, catalog=CATALOG)
    return sc, draft, graph, analysis, jobs


def _wrap(bundle, parents):
    return LayerEnvelope[TextRenderBundle](
        layer="G6",
        content=bundle,
        content_hash=content_digest(bundle),
        parents=parents,
        prompt_version="G6/render.v2",
        model_id="fake-mid",
        created_at="2026-12-15T00:00:00Z",
    )


def test_same_events_leave_unedited_rooms_cached(archive, tmp_path):
    events = [json.loads(line) for line in (LIVE / "events.jsonl").read_bytes().splitlines()]
    live = [r for r in events if r["event"] == "request" and r["prompt"] == INTERACT]
    assert len(live) == len({r["playback_key"] for r in live}) == 120
    reviews = sorted(
        [json.loads(path.read_bytes()) for path in (LIVE / "G7").glob("*.json")],
        key=lambda d: d["created_at"],
    )
    sc, draft, graph, analysis, jobs = archive
    parents = [draft.content_hash, graph.content_hash]
    reading = reading_context(sc, build_index(sc), analysis)
    bundle = extract_text_bundle(sc)
    slots = {v.slot: v for v in bundle.variants}
    refreshes = []

    def reply(request):
        if request.prompt_version == INTERACT:
            return {"undeclared": []}
        if request.prompt_version == SPOILER:
            return {"flagged": []}
        assert request.layer == "G6"
        data = json.loads(request.user_prompt)
        assert data["scope"] == "global" and not data["codex"] and not data["acts"]
        names = [r["slot"] for r in data["slots"]]
        notes = [k["id"] for k in data["knowledge"]]
        assert {r["knowledge"] for r in data["fixed_slots"]} == set(notes)
        refreshes.append(set(names + notes))
        return TextRenderBundle(
            variants=[slots[s] for s in names],
            journals={k: bundle.journals[k] for k in notes},
            act_goals={},
        )

    store = Checkpoints(tmp_path, "a" * 64)
    client = FakeLLMClient(reply)
    run = _Run(SPEC, CATALOG, client, "recheck", store, engine="v2")
    run.jobs = jobs
    job, part = run._split(bundle)[-1]
    store.save("G6/global", _wrap(part, parents), content_digest(job.payload))

    def audit(text):
        current = assemble_scenario(draft.content, text)
        run.meter.begin_review([*parents, content_digest(text)])
        before = len(client.calls)
        assert not run_model_gates(
            current,
            build_index(current),
            analysis,
            contracts=graph.content.contracts,
            llm_client=run.meter,
            run_id="recheck",
            reading=reading,
            workers=4,
        )
        return Counter(r.prompt_version for r in client.calls[before:])

    totals = [audit(bundle)]
    for i, review in enumerate(reviews[:-1]):
        hits = {issue["refs"][0] for issue in review["content"]["issues"]}
        # 全部改动命中行动。第二、三次同时修正关联笔记和结局。
        edited = bundle.model_copy(deep=True)
        for j, v in enumerate(edited.variants):
            if v.slot in hits and (
                v.slot.startswith("AC_") or (i == 2 and v.slot == "ED_true/text")
            ):
                edited.variants[j] = v.model_copy(update={"text": "此时，" + v.text})
        if i == 1:
            edited.journals["KN_worker"] = "工签记着，" + edited.journals["KN_worker"]
        job, part = run._split(edited)[-1]
        with store.publication():
            run._retain_global(job, part, _wrap(bundle, parents), content_digest(job.payload))
            store.invalidate(["G6/global"])
        assert _GLOBAL_HOLD in store.state.entries
        (result,) = run._render_group([job], parents)
        assert _GLOBAL_HOLD not in store.state.entries and result.content == part
        check_part(job, result.content)
        bundle = edited
        totals.append(audit(bundle))
    assert refreshes == [{"KN_future", "KN_worker", "KN_rule", "ED_true/text", "ED_erase/text"}]
    assert [row[INTERACT] for row in totals] == [30, 15, 5, 1]
    assert sum(row[SPOILER] for row in totals) < 100
    # 纯结局编辑不改交互正文。时钟改动则必须重审每个实际能遇到它的房间。
    modified = bundle.model_copy(deep=True)
    for i, v in enumerate(modified.variants):
        if v.slot == "ED_true/text":
            modified.variants[i] = v.model_copy(update={"text": "门开了。"})
    assert not audit(modified)[INTERACT]
    for i, v in enumerate(modified.variants):
        if v.slot == "EV_hall4/text":
            modified.variants[i] = v.model_copy(update={"text": "钟停了。"})
    assert (
        audit(modified)[INTERACT] == sum("EV_hall4" in ids for ids in reading.events.values()) > 0
    )


@pytest.mark.parametrize("field", ["setting", "permission", "entry", "locked"])
def test_unrelated_read_set_change_prevents_global_reuse(archive, tmp_path, field):
    sc, _, _, _, jobs = archive
    run = _Run(SPEC, CATALOG, FakeLLMClient([]), "read", Checkpoints(tmp_path, "d" * 64))
    run.jobs = jobs
    original = run._split(extract_text_bundle(sc))[-1][0].payload
    changed = deepcopy(original)
    note = next(r for r in changed["fixed_slots"] if r.get("knowledge") == "KN_worker")
    note["sources"][0]["observations"] = ["工签没写名字。"]
    assert changed_global_slots(original, changed) == {"KN_worker/journal"}
    if field == "setting":
        note["sources"][0]["setting"].append("门斗")
    elif field == "permission":
        note["allowed_facts"] = []
    elif field == "entry":
        changed["entrances"]["ED_true"][0]["action"] = "AC_b"
    else:
        changed["locked_terms"]["journals"]["KN_holes"] = "另一份笔记"
    assert not changed_global_slots(original, changed)


@pytest.mark.parametrize(
    "action, target",
    [
        ("AC_red__apprentice", "KN_worker"),
        ("AC_collect__leave", "ED_safe"),
    ],
)
def test_resume_partial_refresh_rechecks_owners_and_all_sources(archive, tmp_path, action, target):
    sc, draft, graph, _, jobs = archive
    parents = [draft.content_hash, graph.content_hash]
    bundle = extract_text_bundle(sc)
    store = Checkpoints(tmp_path, "a" * 64)
    run = _Run(SPEC, CATALOG, FakeLLMClient([TimeoutError()]), "retry", store, engine="v2")
    run.jobs = jobs
    original, full = run._split(bundle)[-1]
    store.save("G6/global", _wrap(full, parents), content_digest(original.payload))
    changed = bundle.model_copy(deep=True)
    for i, v in enumerate(changed.variants):
        if v.slot.startswith(action + "/outcome/"):
            changed.variants[i] = v.model_copy(update={"text": "此时，" + v.text})
    job, part = run._split(changed)[-1]
    context = content_digest(job.payload)
    with store.publication():
        run._retain_global(job, part, _wrap(bundle, parents), context)
        store.invalidate(["G6/global"])
    with pytest.raises(TimeoutError):
        run._render_group([job], parents)

    resumed = Checkpoints(tmp_path, "a" * 64)
    assert resumed.load(_GLOBAL_HOLD, TextRenderBundle, [*parents, "0" * 64]) is None
    assert resumed.load(_GLOBAL_HOLD, TextRenderBundle, ["1" * 64, parents[1], context]) is None
    rows = {v.slot: v for v in part.variants}
    proposals = []
    for smuggle in (True, False):
        variants = [rows[target + "/text"]] if target.startswith("ED_") else []
        notes = {target: part.journals[target]} if target.startswith("KN_") else {}
        if smuggle:
            variants.append(rows["EV_hall4/text"].model_copy(update={"text": "钟声大作。"}))
        proposals.append(TextRenderBundle(variants=variants, journals=notes, act_goals={}))
    client = FakeLLMClient(proposals)
    again = _Run(SPEC, CATALOG, client, "retry", resumed, engine="v2")
    (restored,) = again._render_group([job], parents)
    assert restored.content == full
    assert len(client.calls) == 2 and _GLOBAL_HOLD not in resumed.state.entries
    payload = json.loads(client.calls[-1].user_prompt)
    assert "EV_hall4/text" in payload["feedback"]
    if target.startswith("KN_"):
        assert not payload["slots"] and "ending_only" not in payload
        (note,) = payload["fixed_slots"]
        assert len(note["sources"]) == 5 and set(payload["facts"]) == {"FC_worker"}
    else:
        assert not payload["fixed_slots"] and set(payload["entrances"]) == {target}
        assert len(payload["entrances"][target]) == len(original.payload["entrances"][target]) > 1


def test_directions_use_only_plain_same_act_exits_and_no_answer(archive):
    from aimud.compiler.g6_context import wayfinding
    from aimud.contracts.conditions import CondHas
    from aimud.contracts.effects import MoveTo
    from aimud.critic.reviewer import _single_mentions
    from aimud.text_gates.narrative import identity

    sc, draft, _, _, jobs = archive
    story = draft.content.model_copy(deep=True)
    rooms = {s.id: identity(s.text.first_visit[0].seed) for s in story.scenes}
    by_name = {rooms[s.id][0]: s for s in story.scenes}
    goals, directions = wayfinding(story, rooms, ())
    assert goals == {"AT_counter": "取件柜", "AT_darkroom": "裁相桌", "AT_hall": "选灯厅"}
    assert len(directions) == 27
    assert {
        job.scope: job.payload["wayfinding"] for job in jobs if "wayfinding" in job.payload
    } == directions
    pure = {row["slot"] for job in jobs for row in job.payload["slots"] if row.get("move_only")}
    assert len(pure) == 2 * 89  # 另有两次返回门斗带有危险预兆，保留原叙事职责。
    assert "AC_gate__ticket/label" not in pure
    assert all(
        (a.id + "/label" in pure)
        == (
            len(block.effects) == 1
            and isinstance(block.effects[0], MoveTo)
            and not block.is_doom_omen
        )
        for s in story.scenes
        for a in s.actions
        for _, block in a.outcomes
    )
    full = jobs[-1].payload
    assert full["goal_places"] == goals
    assert full["ending_only"]["agenda"] == sc.truth.agenda
    assert (
        next(row for row in full["slots"] if row["slot"] == "ED_true/text")["ending_type"]
        == "true_end"
    )
    for scene in story.scenes:
        room = scene
        seen = set()
        while room.id in directions:
            assert room.id not in seen
            seen.add(room.id)
            direction = directions[room.id]
            assert direction["goal"] == goals[scene.act]
            dest = by_name[direction["via"]]
            assert room.act == dest.act
            assert any(
                a.visible_when.op == "true"
                and not a.check
                and not a.enabled_when
                and a.repeat == "repeatable"
                and len(a.outcomes) == 1
                and a.outcomes[0][1].effects == [MoveTo(type="move_to", scene=dest.id)]
                for a in room.actions
            )
            room = dest
        assert rooms[room.id][0] == goals[scene.act]

    # 隐藏路径即使可在部分状态下通行也不能画成常驻路标。
    gate = by_name["门斗"]
    has = CondHas(op="has", k="KN_holes")
    gate.actions[:] = [a.model_copy(update={"visible_when": has}) for a in gate.actions]
    assert "SC_gate" not in wayfinding(story, rooms, ())[1]
    assert "AT_counter" not in wayfinding(story, rooms, ("取件柜",))[0]
    rooms["SC_window"] = ("灰布包铺", "木门")
    assert "AT_counter" not in wayfinding(story, rooms, ())[0]

    # 只提醒 M9 核查潜在旁泄，不改变证据表、选项或盲测读集。
    assert _single_mentions(sc) == {"CP_role": ["KN_missing"]}


def test_conditional_ending_retains_both_observed_predecessors(archive):
    sc, _, _, graph, _ = archive
    raw = sc.model_dump(mode="json", by_alias=True)
    late = next(e for e in raw["endings"] if e["id"] == "ED_late")
    late["text"].insert(0, {"when": {"op": "has", "k": "KN_holes"}, "text": "手里的旧票潮了。"})
    true = next(e for e in raw["endings"] if e["id"] == "ED_true")
    true["text"].insert(0, {"when": {"op": "has", "k": "KN_rule"}, "text": "你推开大门。"})
    mutated = Scenario.model_validate(raw)
    reading = reading_context(mutated, build_index(mutated), graph)
    for index in (0, 1):
        assert ("EV_counter4/text", 0) in reading.previous["ED_late/text", index]
        assert ("AC_type__retouch/outcome/success/text", 0) in reading.previous[
            "ED_true/text", index
        ]
