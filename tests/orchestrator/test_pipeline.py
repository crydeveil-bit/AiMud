"""完整离线编译。仅模型响应和明确注入的结构故障由测试提供。"""

import json
from collections import Counter

import pytest

from aimud.compiler.common import envelope
from aimud.contracts import issues
from aimud.contracts.freeze import load_frozen
from aimud.contracts.meta import DEFAULT_META_CONFIG as CONFIG
from aimud.contracts.meta import HeirSpec, World
from aimud.contracts.pipeline import LayerEnvelope, TextRenderBundle
from aimud.llm import Completion, FakeLLMClient
from aimud.meta import create_profile
from aimud.orchestrator import pipeline
from aimud.runtime.loader import load_scenario
from aimud.runtime.replay import advance, make_run_id, new_run, replay
from compiler.sample import CATALOG, SPEC, respond

NOW = "2026-12-13T00:00:00Z"


def compile_run(tmp_path, client, run_id="r", banned=()):
    return pipeline.compile_scenario(
        SPEC,
        catalog=CATALOG,
        llm_client=client,
        workdir=tmp_path,
        run_id=run_id,
        banned_structural=banned,
    )


def assert_frozen(result):
    assert result.status == "frozen", (result.stage, result.error_code, result.message)
    assert result.frozen and result.package and result.structural_fingerprint
    assert result.package.source_sha256 == result.frozen.sha256
    return result.frozen.scenario


def assert_unpublished(path):
    assert not (path / "play.json").exists()
    assert not (path / "frozen.json").exists()


def checkpoint(root, key, schema):
    store = pipeline.Checkpoints(
        root, json.loads((root / "checkpoints.json").read_bytes())["inputs"]
    )
    ref = store.state.entries[key]
    saved = store.load(key, schema, ref.parents, context=ref.context)
    assert saved is not None
    return saved.content


def test_freeze_reload_play_and_reject_structural_duplicate(tmp_path):
    client = FakeLLMClient(
        lambda req: Completion(respond(req), cost_usd=0.001), log_dir=tmp_path / "logs"
    )
    result = compile_run(tmp_path, client)
    assert_frozen(result)
    root = tmp_path / "r"
    frozen = load_frozen((root / "frozen.json").read_text(), catalog=CATALOG)
    package = load_scenario(root / "play.json")
    assert frozen == result.frozen and package == result.package
    assert "truth" not in package.play.model_dump()
    provenance = frozen.provenance
    assert provenance.catalog_version == CATALOG.version
    assert provenance.validator_version and provenance.contracts_version
    assert provenance.cost_usd == result.cost_usd == pytest.approx(0.001 * len(client.calls))
    assert provenance.wall_seconds > 0 and result.wall_seconds > 0
    assert provenance.retries == result.retries == 0
    assert set(provenance.prompt_versions) == {(r.layer, r.prompt_version) for r in client.calls}
    assert set(provenance.model_ids) == {(r.layer, r.model_id) for r in client.logs}
    assert result.seed_card and result.seed == SPEC.seed
    for stage in ("G0", "G1", "G2", "G3", "G4", "G5", "G5.5", "G6", "G7"):
        assert list(root.glob(f"{stage}-*.json")), stage
        assert any(key.partition("/")[0] == stage for key, _ in provenance.layer_hashes)
    calls = Counter(r.prompt_version for r in client.calls)
    assert calls["M12a/blind.v1"] == 2 * 9 * 2
    assert calls["M12a/spoiler.v1"] and calls["M12a/interactables.v1"] and calls["M9/critic.v1"]

    world = World(
        rules_version=CONFIG.version,
        catalog_version=CATALOG.version,
        library_sha256="0" * 64,
        profiles=[],
    )
    heir = HeirSpec(profile_id="p", name="林", created_at=NOW, proficiency=(2, 2, 2, 2, 1, 1, 1, 1))
    profile = create_profile(world, heir, CONFIG).profiles[0]
    args = (package, CATALOG, CONFIG)
    first = new_run(profile, *args, run_id=make_run_id(package), oracle_seed=7, saved_at=NOW)
    save = advance(first, *args, "AC_a0_n0__stamp", saved_at=NOW)
    state = replay(save, *args).state
    assert save.actions == ["AC_a0_n0__stamp"] and state.step == 1 and state.knowledge

    resumed = FakeLLMClient([], config=client.config)
    assert_frozen(compile_run(tmp_path, resumed))
    assert not resumed.calls
    duplicate = compile_run(tmp_path, client, "duplicate", [result.structural_fingerprint])
    assert duplicate.status == "duplicate_rejected"
    assert_unpublished(tmp_path / "duplicate")
    # 重新执行同一编号时必须按最新禁用清单裁定，不能遗留可误发的旧包。
    rejected = compile_run(tmp_path, resumed, banned=[result.structural_fingerprint])
    assert rejected.status == "duplicate_rejected" and not resumed.calls
    assert_unpublished(root)


def test_budget_abort_keeps_scene_checkpoints_and_cost(tmp_path):
    resumed = FakeLLMClient(respond, log_dir=tmp_path / "logs")
    capped = resumed.config.model_copy(update={"run_budget_usd": 1.0})
    client = FakeLLMClient(lambda req: Completion(respond(req), cost_usd=0.25), config=capped)
    aborted = compile_run(tmp_path, client)
    assert aborted.status == "budget_aborted" and aborted.cost_usd == 1.0
    assert [req.layer for req in client.calls] == ["G1", "G2", "G3", "G4"]
    assert list((tmp_path / "r").glob("G4-*.json"))
    assert_unpublished(tmp_path / "r")

    result = compile_run(tmp_path, resumed)
    sc = assert_frozen(result)
    assert result.cost_usd == result.frozen.provenance.cost_usd == 1.0
    assert not any(req.layer in ("G1", "G2", "G3") for req in resumed.calls)
    scenes = [
        json.loads(req.user_prompt)["contract"]["scene"]
        for req in client.calls + resumed.calls
        if req.layer == "G4"
    ]
    assert Counter(scenes) == Counter(s.id for s in sc.scenes)


def test_render_interruption_reuses_successful_parts(tmp_path):
    def interrupt(req):
        if req.layer == "G6" and json.loads(req.user_prompt)["scope"] == "SC_a0_n2":
            raise RuntimeError("模拟渲染中断")
        return respond(req)

    client = FakeLLMClient(interrupt, log_dir=tmp_path / "logs")
    interrupted = compile_run(tmp_path, client)
    assert interrupted.status == "failed" and interrupted.stage == "G6"
    assert_unpublished(tmp_path / "r")
    resumed = FakeLLMClient(respond, config=client.config)
    sc = assert_frozen(compile_run(tmp_path, resumed))
    assert resumed.calls[0].layer == "G6"
    scopes = [
        json.loads(req.user_prompt)["scope"]
        for req in client.calls[:-1] + resumed.calls
        if req.layer == "G6"
    ]
    # 两道题共享 KN_mark，因此只有一份联合分片，恢复时也不能重写。
    assert Counter(scopes) == Counter(["questions-CP_mid", "global", *(s.id for s in sc.scenes)])
    assert next(req.prompt_version for req in client.calls if req.layer == "G6") == "G6/joint.v1"
    assert not any(req.prompt_version == "G6/joint.v1" for req in resumed.calls)


@pytest.fixture
def repairs(monkeypatch):
    decisions = []
    decide = pipeline.decide_repair

    def record(*args, **kwargs):
        directive = decide(*args, **kwargs)
        decisions.append(directive)
        return directive

    monkeypatch.setattr(pipeline, "decide_repair", record)
    return decisions


def corrupt_merge(monkeypatch, change, *, persistent=False):
    """越过各层独立预检，注入能被 M2 识别的合并错误，保留真实检查点哈希。"""
    merge = pipeline.merge_structural

    def inject(*args, **kwargs):
        original = merge(*args, **kwargs)
        content = original.content.model_copy(deep=True)
        change(content)
        if not persistent:
            monkeypatch.setattr(pipeline, "merge_structural", merge)
        return envelope("G5.5", content, original.parents)

    monkeypatch.setattr(pipeline, "merge_structural", inject)


def test_l1_deterministic_patch_restores_both_omens(tmp_path, monkeypatch, repairs):
    def omit_omens(sc):
        sc.events[-2:] = [e.model_copy(update={"is_doom_omen": False}) for e in sc.events[-2:]]

    corrupt_merge(monkeypatch, omit_omens)
    client = FakeLLMClient(respond)
    result = compile_run(tmp_path, client)
    sc = assert_frozen(result)
    assert result.retries > 0 and all(e.is_doom_omen for e in sc.events[-2:])
    assert [(d.level, d.action) for d in repairs] == [("L1", "deterministic_patch")]
    assert issues.E_TIMEOUT_OMEN_MISSING in repairs[0].reason
    assert not any(req.prompt_version == "M8/patch.v2" for req in client.calls)


def test_terminal_only_event_rejected_before_graph_and_repaired(tmp_path, repairs, monkeypatch):
    validate = pipeline.validate

    def verify_no_dead_listener(sc, *args, **kwargs):
        assert all(e.id != "EV_watch" for e in sc.events)
        return validate(sc, *args, **kwargs)

    monkeypatch.setattr(pipeline, "validate", verify_no_dead_listener)

    def redundant_listener(req):
        data = respond(req)
        if req.layer == "G2" and "feedback" not in json.loads(req.user_prompt):
            data["global_events"].append(
                dict(
                    id="EV_watch",
                    kind="conditional",
                    act="AT_hall",
                    trigger_mode="once",
                    when=dict(op="flag", var="FL_final", value=True),
                    effects=[],
                    text_variants=[dict(seed="铃响")],
                    narration_seed="铃响",
                )
            )
        return data

    client = FakeLLMClient(redundant_listener)
    with pytest.warns(RuntimeWarning, match="EV_watch"):
        assert_frozen(compile_run(tmp_path, client))
    assert [(d.level, d.target_layer) for d in repairs] == [("L3", "G2")]
    macros = [json.loads(r.user_prompt) for r in client.calls if r.layer == "G2"]
    assert len(macros) == 2
    assert issues.E_DEAD_EVENT in macros[1]["feedback"] and "EV_watch" in macros[1]["feedback"]


def test_l3_dead_ending_rebuilds_macro_but_keeps_truth(tmp_path, repairs):
    macro_runs = 0

    def dead_ending(req):
        nonlocal macro_runs
        data = respond(req)
        if req.layer == "G2":
            macro_runs += 1
        if req.layer == "G4" and macro_runs == 1:
            for action in data["actions"]:
                for _, block in action["outcomes"]:
                    for effect in block["effects"]:
                        if effect.get("ending") == "ED_safe":
                            effect["ending"] = "ED_fail"
        return data

    client = FakeLLMClient(dead_ending)
    assert_frozen(compile_run(tmp_path, client))
    assert macro_runs == 2 and sum(req.layer == "G1" for req in client.calls) == 1
    assert [(d.level, d.target_layer) for d in repairs] == [("L3", "G2")]
    assert issues.E_DEAD_ENDING in repairs[0].reason
    macros = [json.loads(r.user_prompt) for r in client.calls if r.layer == "G2"]
    assert issues.E_DEAD_ENDING in macros[-1]["feedback"]
    assert all("feedback" not in json.loads(r.user_prompt) for r in client.calls if r.layer == "G3")


@pytest.mark.parametrize("code", [issues.E_STRUCTURE, issues.E_EVENT_DEF])
def test_macro_retry_feedback_expires_on_success(tmp_path, code):
    def fail_once(req):
        data = respond(req)
        if req.layer == "G2" and "feedback" not in json.loads(req.user_prompt):
            if code == issues.E_STRUCTURE:
                data["acts"][0]["order"] = 1
            else:
                data["global_events"][0]["when"] = {"op": "true"}
        return data

    client = FakeLLMClient(fail_once)
    assert_frozen(compile_run(tmp_path, client))
    macros = [json.loads(r.user_prompt) for r in client.calls if r.layer == "G2"]
    assert len(macros) == 2 and code in macros[1]["feedback"]
    assert sum(req.layer == "G3" for req in client.calls) == 1
    for req in client.calls:
        if req.layer in ("G3", "G4", "G5", "G6"):
            assert "feedback" not in json.loads(req.user_prompt)


@pytest.mark.parametrize("persistent", [False, True])
def test_l4_rebuilds_truth_and_stops_on_repeated_conflict(
    tmp_path, monkeypatch, repairs, persistent
):
    def conflict(sc):
        fact = sc.truth.facts[0]
        sc.truth.facts.append(fact.model_copy(update={"id": "FC_conflict", "value": "西"}))

    corrupt_merge(monkeypatch, conflict, persistent=persistent)
    client = FakeLLMClient(respond)
    result = compile_run(tmp_path, client)
    assert repairs and all(d.level == "L4" and d.target_layer == "G1" for d in repairs)
    assert issues.E_FACT_CONFLICT in repairs[0].reason
    if persistent:
        assert result.status == "failed" and result.error_code
        assert_unpublished(tmp_path / "r")
    else:
        assert_frozen(result)
        assert sum(req.layer == "G1" for req in client.calls) == 2


def corrupt_rendered_slot(monkeypatch, slot, text):
    """在分片真实代码门通过后仅注入一次错误，检验装配后的第二道门和 T 回路。"""
    render = pipeline.render_part

    def inject(job, **kwargs):
        response = render(job, **kwargs)
        if (slot, 0) not in job.slots:
            return response
        part = response.parsed.model_copy(deep=True)
        i = next(i for i, v in enumerate(part.variants) if (v.slot, v.variant_index) == (slot, 0))
        part.variants[i] = part.variants[i].model_copy(update={"text": text})
        monkeypatch.setattr(pipeline, "render_part", render)
        return response.model_copy(update={"parsed": part})

    monkeypatch.setattr(pipeline, "render_part", inject)


_GATES = {"validate", "check", "run_text_code_gates", "check_menu_plan"}


def watch_rechecks(monkeypatch, changed):
    verified = set()

    def watch(name):
        gate = getattr(pipeline, name)

        def record(sc, *args, **kwargs):
            if changed(sc) and kwargs.get("full_text", True):
                verified.add(name)
            return gate(sc, *args, **kwargs)

        monkeypatch.setattr(pipeline, name, record)

    for name in sorted(_GATES):
        watch(name)
    return verified


@pytest.mark.parametrize("code", [issues.E_STYLE_FORBIDDEN, issues.M_SEMANTIC_SPOILER])
def test_text_patch_revalidates_corrected_slot(tmp_path, monkeypatch, repairs, code):
    slot = "SC_a0_n0/first_visit"
    initial = "旧柜响了！" if code == issues.E_STYLE_FORBIDDEN else "东边邮柜的回信，戳印一丝不歪。"
    corrected = "旧柜里传来一阵纸响。"
    corrupt_rendered_slot(monkeypatch, slot, initial)

    def text_fault(req):
        if req.prompt_version == "M8/patch.v2":
            payload = json.loads(req.user_prompt)
            assert payload["mode"] == "text_only" and payload["scope"] == "SC_a0_n0"
            assert code in {i["code"] for i in payload["issues"]}
            return dict(
                mode="text_only",
                scope=payload["scope"],
                ops=[dict(op="set_text_slot", slot=slot, text=corrected)],
            )
        if req.prompt_version == "M12a/spoiler.v1":
            items = json.loads(req.user_prompt)["items"]
            return {"flagged": [i["id"] for i in items if i["text"] == initial]}
        return respond(req)

    verified = watch_rechecks(
        monkeypatch, lambda sc: sc.scenes[0].text.first_visit[0].text == corrected
    )
    client = FakeLLMClient(text_fault)
    sc = assert_frozen(compile_run(tmp_path, client))
    assert sc.scenes[0].text.first_visit[0].text == corrected
    assert verified == _GATES
    assert [(d.level, d.action) for d in repairs] == [("T", "llm_patch")]
    assert sum(req.layer == "G4" for req in client.calls) == len(sc.scenes)
    assert any(
        req.prompt_version == "M12a/spoiler.v1"
        and any(i["text"] == corrected for i in json.loads(req.user_prompt)["items"])
        for req in client.calls
    )


def test_g7_joint_failures_redraw_only_the_question_consumers(tmp_path, monkeypatch, repairs):
    wrong = leaks = 0

    def fail_mid(req):
        nonlocal wrong, leaks
        data = json.loads(req.user_prompt)
        if req.prompt_version == "M8/patch.v2":
            (question,) = data["diagnostics"]["questions"]
            assert question["id"] == "CP_mid" and set(question["journals"]) == {"KN_mark"}
            assert data["scope"] == "global" and data["mode"] == "text_only"
            # 两道题读同一笔记。只改中段候选，终题全部输入应不变。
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
                    for r in question["labels"]
                ],
            )
        reply = respond(req)
        if req.prompt_version == "M12a/blind.v1" and data["options"][0].startswith("投进"):
            if "notes" in data:
                wrong += 1
            else:
                leaks += 1
            # 有笔记时答错，仅选项时命中，固定制造两种同时出现的错误。
            offset = 1 if "notes" in data else -1
            return {"pick": (reply["pick"] + offset) % 3}
        return reply

    client = FakeLLMClient(fail_mid)
    validated = watch_rechecks(
        monkeypatch,
        lambda sc: any(a.label[0].text.startswith("投入") for s in sc.scenes for a in s.actions),
    )
    sc = assert_frozen(compile_run(tmp_path, client))
    assert wrong == leaks == 9 and validated == _GATES
    assert [(d.level, d.action) for d in repairs] == [("T", "llm_patch")]
    assert issues.M_BLIND_INFERENCE_FAIL in repairs[0].reason
    assert issues.M_OPTION_LEAK in repairs[0].reason
    mid = next(cp.scene for cp in sc.structure.archetype_data.choice_points if cp.id == "CP_mid")
    assert repairs[0].affected_scenes == [mid]
    (patch,) = [i for i, req in enumerate(client.calls) if req.prompt_version == "M8/patch.v2"]
    assert not any(req.prompt_version == "M9/critic.v1" for req in client.calls[:patch])
    assert sum(req.prompt_version == "M12a/blind.v1" for req in client.calls[:patch]) == 36
    retried = client.calls[patch + 1 :]
    # 新标签既是本场锁词，又是全局结局的入口动作。两份直接读者必须重绘；
    # 终题标签、笔记和盲测输入完全未变，禁止连带重抽。
    assert [json.loads(req.user_prompt)["scope"] for req in retried if req.layer == "G6"] == [
        mid,
        "global",
    ]
    assert all(req.layer == "G7" for req in retried[2:])
    redraws = [json.loads(r.user_prompt) for r in retried if r.prompt_version == "M12a/blind.v1"]
    assert len(redraws) == 18 and sum("notes" in r for r in redraws) == 9
    assert all(all(opt.startswith("投入") for opt in r["options"]) for r in redraws)
    assert sum(req.prompt_version == "M9/critic.v1" for req in retried) == 1
    root = tmp_path / "r"
    joint = checkpoint(root, "G6/questions-CP_mid", TextRenderBundle)
    assert sum(v.text.startswith("投入") for v in joint.variants) == 3
    assert not any(v.text.startswith("投进") for v in joint.variants)
    reviews = [
        LayerEnvelope[pipeline.Review].model_validate_json(path.read_bytes()).content
        for path in root.glob("G7-*.json")
    ]
    (failed,) = [r for r in reviews if r.issues]
    assert failed.critic is None and len(failed.trials) == 18
    final = checkpoint(root, "G7", pipeline.Review)
    assert final.critic is not None and not final.issues
    assert [t for t in failed.trials if t.choice_point_id == "CP_final"] == [
        t for t in final.trials if t.choice_point_id == "CP_final"
    ]
    resumed = FakeLLMClient([], config=client.config)
    assert assert_frozen(compile_run(tmp_path, resumed)) == sc
    assert not resumed.calls


def test_preferences_and_local_repair_feedback(tmp_path, monkeypatch):
    from aimud.contracts.pipeline import ContentPrefs

    prefs = ContentPrefs(banned_motifs=["旧梦"], banned_elements=["红伞"])
    spec = SPEC.model_copy(update={"content_prefs": prefs})
    slot = "SC_a0_n0/first_visit"
    attempts = []
    corrupt_rendered_slot(monkeypatch, slot, "柜角挂着红伞。")

    def respond_with_rejection(req):
        payload = json.loads(req.user_prompt)
        if req.prompt_version == "M8/patch.v2":
            attempts.append(payload)
            assert payload["content_prefs"] == ["旧梦", "红伞"]
            assert list(payload)[:4] == ["style_guide", "forbidden_terms", "content_prefs", "scope"]
            return dict(
                scope=payload["scope"],
                mode="text_only",
                ops=[
                    dict(
                        op="set_text_slot",
                        slot="Authorization: Bearer secret" if len(attempts) == 1 else slot,
                        text="敏感改写！" if len(attempts) == 2 else "旧柜里传来一阵纸响。",
                    )
                ],
            )
        data = respond(req)
        if req.layer == "G6":
            assert payload["content_prefs"] == ["旧梦", "红伞"]
        return data

    client = FakeLLMClient(respond_with_rejection)
    result = pipeline.compile_scenario(
        spec, catalog=CATALOG, llm_client=client, workdir=tmp_path, run_id="prefs"
    )
    assert_frozen(result)
    first, second, third = attempts
    assert "feedback" not in first
    assert issues.E_PATCH_SCOPE in second["feedback"] and "目标不存在" in second["feedback"]
    assert "Authorization" not in second["feedback"] and "secret" not in second["feedback"]
    assert issues.E_STYLE_FORBIDDEN in third["feedback"] and slot + " 0" in third["feedback"]
    assert "敏感改写" not in third["feedback"]
    assert json.loads((tmp_path / "prefs/checkpoints.json").read_bytes())["feedback"] == ""


@pytest.mark.parametrize("owner", ["G4", "G5"])
def test_dead_variant_retries_owner_before_render(tmp_path, repairs, owner):
    changed = False

    def generate(req):
        nonlocal changed
        reply = respond(req)
        if req.layer == owner and not changed:
            changed = True
            if owner == "G5":
                reply["label_variants"][0]["variants"][0]["when"] = {"op": "true"}
            else:
                reply["first_visit_variants"].insert(0, dict(when={"op": "true"}, seed="柜台"))
        return reply

    client = FakeLLMClient(generate)
    assert_frozen(compile_run(tmp_path, client))
    assert [r.target_layer for r in repairs] == [owner]
    retries = [
        i
        for i, r in enumerate(client.calls)
        if r.layer == owner and issues.E_TEXT_DEAD_VARIANT in r.user_prompt
    ]
    assert len(retries) == 1
    assert not any(r.layer == "G6" for r in client.calls[: retries[0]])
    assert sum(r.layer == "G3" for r in client.calls) == 1
    assert sum(r.layer == "G4" for r in client.calls) == (12 if owner == "G4" else 11)


def test_light_failure_skips_blind_and_critic(tmp_path):
    def generate(req):
        if req.prompt_version == "M12a/spoiler.v1":
            return {"flagged": [0]}
        if req.prompt_version == "M8/patch.v2":
            raise RuntimeError("stop at repair")
        return respond(req)

    client = FakeLLMClient(generate)
    result = compile_run(tmp_path, client)
    assert result.message == "stop at repair"
    assert not any(r.prompt_version in {"M12a/blind.v1", "M9/critic.v1"} for r in client.calls)
    failed = checkpoint(tmp_path / "r", "G7", pipeline.Review)
    assert failed.critic is None and not failed.trials and not failed.summaries
    assert issues.M_SEMANTIC_SPOILER in {i.code for i in failed.issues}


def test_l3_restores_g2_retry_budget_across_resume(tmp_path):
    digest = pipeline.content_digest(SPEC)
    store = pipeline.Checkpoints(tmp_path, digest)
    run = pipeline._Run(SPEC, CATALOG, FakeLLMClient([]), "r", store)
    run.state.retries.update(G1=1, G2=2, G3=1, L2=1)
    error = pipeline.Issue(
        code=issues.E_DIM_LIMIT, severity="error", refs=["AT_hall"], message="flags", layer="V4"
    )
    directive = pipeline.RepairDirective(
        level="L3", action="rollback", target_layer="G2", reason="flags"
    )
    run._rollback(directive, [error])
    resumed = pipeline._Run(
        SPEC, CATALOG, FakeLLMClient([]), "r", pipeline.Checkpoints(tmp_path, digest)
    )
    assert resumed.state.retries == {"G1": 1, "L2": 1, "L3": 1}
    assert resumed.state.prior_retries == 3 and resumed.retries == 6
    for _ in range(3):
        resumed._retry("G2", "retry", target="G2")
    assert resumed.retries == 9
    with pytest.raises(pipeline.GateError):
        resumed._retry("G2", "retry", target="G2")


def test_rollback_resets_local_retries_preserving_total_and_cap(tmp_path):
    store = pipeline.Checkpoints(tmp_path, pipeline.content_digest(SPEC))
    run = pipeline._Run(SPEC, CATALOG, FakeLLMClient([]), "r", store)
    error = pipeline.Issue(
        code=issues.E_DEAD_ACTION, severity="error", refs=["SC_a"], message="dead", layer="V4"
    )
    directive = pipeline.RepairDirective(
        level="L2", action="rollback", target_layer="G3", reason="dead"
    )
    for n in range(1, 4):
        run.state.retries.update(L1=2, T=1)
        run._rollback(directive, [error])
        assert run.retries == n * 4
        assert not {"L1", "T"} & run.state.retries.keys()
    with pytest.raises(pipeline.GateError):
        run._rollback(directive, [error])


def test_text_safety_cap_survives_rollback_prompt_edit_and_resume(tmp_path, monkeypatch):
    from aimud.orchestrator import diagnostics

    digest = pipeline.content_digest(SPEC)
    run = pipeline._Run(
        SPEC, CATALOG, FakeLLMClient([]), "r", pipeline.Checkpoints(tmp_path, digest)
    )
    error = pipeline.GateError(issues.E_STYLE_FORBIDDEN, "style", "SC_a").issues
    for _ in range(3):
        run._retry("T", "text", bucket="text")
    run._rollback(
        pipeline.RepairDirective(level="L2", action="rollback", target_layer="G6", reason="style"),
        error,
    )
    assert run.state.text_total == 3 and not run.state.text_retries
    for _ in range(3):
        run._retry("T", "leak", bucket="blind")
    versions = run.state.versions | {"prompts/M8/patch.v2.md": "a" * 64}
    monkeypatch.setattr(diagnostics, "versions", lambda: versions)
    resumed = pipeline._Run(
        SPEC, CATALOG, FakeLLMClient([]), "r", pipeline.Checkpoints(tmp_path, digest)
    )
    assert not resumed.state.text_retries and resumed.state.retries == {"L2": 1}
    assert resumed.state.text_total == 6 and resumed.retries == 7
    with pytest.raises(pipeline.GateError):
        resumed._retry("T", "text", bucket="text")


def test_density_feedback_includes_only_safe_value():
    issue = pipeline.Issue(
        code=issues.metric_code("option_density", True),
        severity="error",
        layer="V4",
        refs=["option_density"],
        message="指标 option_density = 15/2，secret-provider",
    )
    hint = pipeline._scene_hint(issue)
    assert "15/2" in hint and "3–7" in hint and "secret" not in hint


def test_pressure_rollback_survives_macro_retry_and_reaches_g4_only(tmp_path, monkeypatch, caplog):
    gates = pipeline._Run._gates
    failed = False
    pressure = issues.metric_code("clock_pressure", True)

    def inject(run, sc, graph, full):
        nonlocal failed
        analysis, errors = gates(run, sc, graph, full)
        if not failed and not full:
            failed = True
            errors.extend(
                [
                    pipeline.Issue(
                        code=pressure,
                        severity="error",
                        layer="V4",
                        refs=["clock_pressure"],
                        message="指标 clock_pressure = 4/15，secret-provider",
                    ),
                    pipeline.Issue(
                        code=issues.E_CP_MID_NO_EFFECT,
                        severity="error",
                        layer="V4",
                        refs=["CP_mid", "Authorization: Bearer secret"],
                        message="secret-body",
                    ),
                ]
            )
        return analysis, errors

    monkeypatch.setattr(pipeline._Run, "_gates", inject)

    def retry_macro(req):
        data = respond(req)
        if req.layer == "G2" and pressure in req.user_prompt:
            data["acts"][0]["order"] = 1
        return data

    client = FakeLLMClient(retry_macro)
    assert_frozen(compile_run(tmp_path, client))
    macros = [i for i, r in enumerate(client.calls) if r.layer == "G2"]
    assert len(macros) == 3
    assert "G2 E_STRUCTURE" in caplog.text and "secret" not in caplog.text
    for i, r in enumerate(client.calls):
        if r.layer not in {"G2", "G3", "G4", "G5", "G6"}:
            continue
        feedback = json.loads(r.user_prompt).get("feedback", "")
        assert "secret" not in feedback
        if i == macros[1] or (i > macros[-1] and r.layer == "G4"):
            assert pressure in feedback and "4/15" in feedback
            assert issues.E_CP_MID_NO_EFFECT in feedback
        elif r.layer != "G2":
            assert not feedback
    assert json.loads((tmp_path / "r" / "checkpoints.json").read_bytes())["scene_feedback"] == {}


def test_mid_local_gate_only_retries_own_scene(tmp_path, caplog):
    changed = False

    def fail_once(req):
        nonlocal changed
        data = respond(req)
        if req.layer == "G4" and not changed:
            payload = json.loads(req.user_prompt)
            if "CP_mid" in payload["contract"]["choice_points"]:
                changed = True
                ids = {c["action"] for c in data["choice_candidates"]}
                for action in data["actions"]:
                    if action["id"] in ids:
                        action["outcomes"][0][1]["effects"] = [
                            dict(type="set_flag", var="FL_mid", value=True)
                        ]
        return data

    client = FakeLLMClient(fail_once)
    assert_frozen(compile_run(tmp_path, client))
    assert "G4 E_CP_MID_NO_EFFECT" in caplog.text
    assert sum(r.layer == "G2" for r in client.calls) == 1
    assert sum(r.layer == "G4" for r in client.calls) == 12
    assert sum(issues.E_CP_MID_NO_EFFECT in r.user_prompt for r in client.calls) == 1


def test_text_failures_rerender_only_affected_shard_after_resume(tmp_path, monkeypatch):
    scene = "SC_a0_n0"
    slot = scene + "/first_visit"
    calls = []
    corrupt_rendered_slot(monkeypatch, slot, "旧柜响了！")

    def reject(req):
        payload = json.loads(req.user_prompt)
        if req.prompt_version == "M8/patch.v2":
            calls.append(payload)
            assert "！" in payload["forbidden_terms"]
            assert payload["target"]["scenes"].keys() == {scene}
            item = next(r for r in payload["target"]["slots"] if r["slot"] == slot)
            assert item["limit"] == 220 and item["sampled"]
            assert item["op"] == "set_text_slot" and "allowed_facts" in item
            return dict(
                mode="text_only",
                scope=scene,
                ops=[dict(op="set_text_slot", slot=slot, variant_index=0, text="旧柜响了！")],
            )
        if req.layer == "G6" and payload["scope"] == scene and calls:
            raise TimeoutError("interrupt rerender")
        return respond(req)

    first = FakeLLMClient(reject)
    result = compile_run(tmp_path, first)
    assert result.status == "failed" and len(calls) == 3
    assert "补丁没有改变目标" in calls[1]["feedback"]
    path = tmp_path / "r/checkpoints.json"
    state = json.loads(path.read_bytes())
    assert state["retries"]["L2"] == 1 and "L4" not in state["retries"]
    assert issues.E_STYLE_FORBIDDEN in state["scene_feedback"]["G6"]
    resumed = FakeLLMClient(respond)
    assert_frozen(compile_run(tmp_path, resumed))
    assert [q.layer for q in resumed.calls if q.layer != "G7"] == ["G6"]
    payload = json.loads(resumed.calls[0].user_prompt)
    assert payload["scope"] == scene and issues.E_STYLE_FORBIDDEN in payload["feedback"]
    assert not json.loads(path.read_bytes())["scene_feedback"]


def test_hints_persist_across_resumed_macro_and_clear_after_scenes(tmp_path):
    identity = pipeline.content_digest(SPEC)
    run = pipeline._Run(
        SPEC, CATALOG, FakeLLMClient([]), "r", pipeline.Checkpoints(tmp_path, identity)
    )
    issue = pipeline.Issue(
        code=issues.E_CP_MID_NO_EFFECT,
        severity="error",
        layer="V4",
        refs=["CP_mid"],
        message="private",
    )
    run._rollback(
        pipeline.RepairDirective(level="L3", action="rollback", target_layer="G2", reason="macro"),
        [issue],
    )
    client = FakeLLMClient(respond)
    resumed = pipeline._Run(SPEC, CATALOG, client, "r", pipeline.Checkpoints(tmp_path, identity))
    resumed._generate(pipeline.sample_seed_card(SPEC))
    for request in client.calls:
        feedback = json.loads(request.user_prompt).get("feedback", "")
        assert "private" not in feedback
        assert (issue.code in feedback) == (request.layer in {"G2", "G4"})
    state = pipeline.Checkpoints(tmp_path, identity).state
    assert not state.feedback and not state.feedback_target and not state.scene_feedback


def test_local_structural_repair_must_still_fit_original_contract(tmp_path):
    from aimud.repair import PatchScopeError

    run = pipeline._Run(
        SPEC,
        CATALOG,
        FakeLLMClient(respond),
        "r",
        pipeline.Checkpoints(tmp_path, pipeline.content_digest(SPEC)),
    )
    graph, draft = run._generate(pipeline.sample_seed_card(SPEC))
    scene = draft.content.scenes[0]
    run._check_local_patch(draft.content, graph.content, scene.id)
    scene.actions.clear()
    with pytest.raises(PatchScopeError, match=issues.E_DIM_LIMIT):
        run._check_local_patch(draft.content, graph.content, scene.id)


def test_clock_only_escape_repairs_movement_doom_at_exit(tmp_path, repairs):
    # 5×3 环形地图。撤离和终局都依赖中段消费时，远端普通移动触发真实 M2 死局。
    def gated(req):
        data = respond(req)
        if req.layer == "G2":
            data["acts"][0]["time"]["steps_per_tick"] = 3
        if req.layer == "G4":
            payload = json.loads(req.user_prompt)
            assert payload["consume_flag_owners"] == {"FL_mid": "CP_mid", "FL_final": "CP_final"}
            assert "第 12 步" in payload["timing_guidance"]
            mid = dict(op="flag", var="FL_mid", value=True)
            members = {c["action"] for c in data["choice_candidates"]}
            for action in data["actions"]:
                if action["id"].endswith("__escape"):
                    action["enabled_when"] = (
                        dict(op="clock_cmp", cmp="ge", value=3) if payload.get("feedback") else mid
                    )
                elif "CP_final" in payload["contract"]["choice_points"] and action["id"] in members:
                    action["enabled_when"] = mid
        return data

    client = FakeLLMClient(gated)
    assert_frozen(compile_run(tmp_path, client))
    assert [(r.level, r.target_layer, r.affected_scenes) for r in repairs] == [
        ("L2", "G4", ["SC_a0_n0"])
    ]
    scenes = [json.loads(r.user_prompt) for r in client.calls if r.layer == "G4"]
    assert len(scenes) == 12
    assert issues.E_DOOM_UNCONTROLLED in scenes[-1]["feedback"]
    assert "survive" in scenes[-1]["feedback"]
    assert sum(r.layer == "G2" for r in client.calls) == 1


def test_cross_scene_evidence_gate_retries_only_candidates(tmp_path, repairs, monkeypatch):
    original = pipeline.validate

    def validate_only_after_preflight(sc, *args, **kwargs):
        for room in sc.scenes:
            for action in room.actions:
                assert action.enabled_when is None
        return original(sc, *args, **kwargs)

    monkeypatch.setattr(pipeline, "validate", validate_only_after_preflight)

    def gated(req):
        data = respond(req)
        if req.layer == "G4":
            payload = json.loads(req.user_prompt)
            if not payload.get("feedback"):
                members = {c["action"] for c in data["choice_candidates"]}
                for action in data["actions"]:
                    if action["id"].endswith("__stamp") and data["scene"] == "SC_a0_n0":
                        action["outcomes"][0][1]["effects"].append(
                            dict(type="set_progress", var="PG_lamp", value=1)
                        )
                    elif (
                        "CP_mid" in payload["contract"]["choice_points"] and action["id"] in members
                    ):
                        action["enabled_when"] = dict(
                            op="progress_cmp", var="PG_lamp", cmp="eq", value=1
                        )
        return data

    client = FakeLLMClient(gated)
    assert_frozen(compile_run(tmp_path, client))
    assert [(r.level, r.target_layer, r.affected_scenes) for r in repairs] == [
        ("L2", "G4", ["SC_a0_n1"])
    ]
    scenes = [json.loads(r.user_prompt) for r in client.calls if r.layer == "G4"]
    assert len(scenes) == 12 and issues.E_CP_GATED in scenes[-1]["feedback"]
    assert "PG_lamp" in scenes[-1]["feedback"]
