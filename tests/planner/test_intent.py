"""创作证据与机械图分开验收。消融时禁止借用另一条证明。"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from aimud.compiler.common import GateError
from aimud.compiler.planner.capacity import capacity_options, check_capacity
from aimud.compiler.planner.fixtures import alternate_post, four_acts, load_intent
from aimud.compiler.planner.intent import (
    Intent,
    IntentError,
    exclusions,
    support_sets,
    validate_intent,
)
from aimud.contracts import issues
from aimud.contracts.config import MEDIUM_SCALE, SMALL_SCALE, release_metrics_config
from aimud.contracts.enums import ItemTag
from aimud.contracts.meta import DEFAULT_META_CONFIG, Catalog
from aimud.contracts.pipeline import (
    GenSpec,
    StructuralScenario,
    content_digest,
    materialize_structural_preview,
    strip_texts,
)
from aimud.contracts.scenario import Scenario
from aimud.seeder import sample_seed_card
from aimud.validator import InvestigationPlugin, validate

ROOT = Path(__file__).parents[2] / "fixtures"
CAT = Catalog.model_validate_json((ROOT / "catalog/v1.frozen.json").read_bytes())


@pytest.fixture
def post():
    return StructuralScenario.model_validate_json(
        (ROOT / "compiler_v2/postoffice.structural.json").read_bytes()
    )


@pytest.fixture
def photo():
    return Scenario.model_validate_json((ROOT / "handwritten_medium/scenario.json").read_bytes())


def _check(sc):
    scale = SMALL_SCALE if sc.meta.scale == "small" else MEDIUM_SCALE
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, DEFAULT_META_CONFIG.version)
    return validate(sc, scale, metrics, InvestigationPlugin(scale), CAT)


@pytest.mark.parametrize("tier,n,limit", [("small", 1, 2), ("medium", 3, 3), ("medium", 4, 4)])
def test_capacity_has_choices_without_fixing_entries_or_grants(tier, n, limit):
    spec = GenSpec.model_validate(
        dict(scale=tier, seed=13, difficulty={1: "D1", 3: "D2", 4: "D4"}[n], catalog_version="v1")
    )
    card = sample_seed_card(spec).content
    proposals = capacity_options(spec, card, CAT, acts=n)
    assert proposals == capacity_options(spec, card, CAT, acts=n)
    assert proposals[0].family == card.spatial_structure
    assert len({p.scenes for p in proposals}) >= 2
    assert len({p.family for p in proposals}) >= 2
    for plan in proposals:
        s = plan.scale
        assert plan.max_luck == limit and plan.interface_room[-1] == 0
        assert len(plan.scenes) == len(plan.actions) == len(plan.clocks) == n
        assert s.scenes[0] <= sum(plan.scenes) <= s.scenes[1]
        assert s.actions[0] <= sum(plan.actions) <= s.actions[1]
        assert set(plan.clocks).issubset(plan.clock_options)
        assert all(t * x <= s.max_steps_per_act for t, x in plan.clock_options)
        assert all(steps > 0 for steps in plan.max_investigation_steps)
        assert set(dict(plan.hook_witnesses)) == set(ItemTag)
        assert ("cross_act" in plan.question_types) == (n > 1)


def test_invalid_capacity_is_not_promised():
    spec = GenSpec.model_validate(
        dict(scale="medium", seed=1, difficulty="D2", catalog_version="v1")
    )
    card = sample_seed_card(spec).content
    empty = CAT.model_copy(update={"items": []})
    options = capacity_options(spec, card, empty)
    assert {len(o.scenes) for o in options} == {3, 4}
    assert all(not o.hook_witnesses for o in options)
    with pytest.raises(GateError, match=issues.E_DIM_LIMIT):
        capacity_options(spec, card, CAT, acts=1)
    with pytest.raises(GateError, match=issues.E_CATALOG_DEF):
        capacity_options(spec, card, CAT.model_copy(update={"version": "wrong"}))
    banned = spec.content_prefs.model_copy(update={"banned_elements": [card.spatial_structure]})
    with pytest.raises(GateError, match=issues.E_STRUCTURE):
        capacity_options(spec.model_copy(update={"content_prefs": banned}), card, CAT)


@pytest.mark.parametrize(
    "acts,counts", [(1, (704,)), (3, (5354, 7674, 11784)), (4, (5354, 7674, 1632, 3756))]
)
def test_every_minimal_proof_reachable_on_real_baseline(acts, counts, post, photo):
    original = content_digest(photo)
    sc = (
        materialize_structural_preview(post)
        if acts == 1
        else four_acts(photo)
        if acts == 4
        else photo
    )
    assert content_digest(photo) == original
    check_capacity(strip_texts(sc))
    report, graph = _check(sc)
    assert report.passed and graph is not None and graph.act_state_counts == counts
    intent = load_intent(acts)
    proofs = validate_intent(intent, sc, graph)
    assert len(proofs) == len(intent.questions)
    assert all(len(p.exclusions) == 2 and len(p.materials) == len(p.ablations) for p in proofs)
    assert "SC_" not in intent.model_dump_json()
    if acts != 1:
        assert proofs[0].keys == ("KN_index",)
        assert proofs[0].materials == ("KN_holes", "KN_seam")
        assert dict(proofs[0].ablations) == {"KN_holes": ("白袋",), "KN_seam": ("灰袋",)}
        assert not exclusions(intent.questions[1], ["KN_mirror"])
        assert set(exclusions(intent.questions[1], ["KN_mirror", "KN_cuff"])) == {"中段", "右段"}
    if acts == 4:
        assert dict(report.stats)["edge_count"] == 91390


def test_four_act_transfer_removed_is_rejected(photo):
    sc = four_acts(photo)
    sc.structure.acts[2].interface_vars.clear()
    with pytest.raises(GateError, match=issues.E_ACT_SCOPE):
        check_capacity(sc)
    report, graph = _check(sc)
    assert graph is None and any(
        i.code == issues.E_ACT_SCOPE and i.refs == ["CP_role", "AT_print", "KN_duties"]
        for i in report.issues
    )


def test_counterfactual_changes_creative_input_not_mechanics(post):
    before = content_digest(post)
    changed, intent = alternate_post(post)
    assert before == content_digest(post)
    assert validate_intent(intent, changed)[0].answer == "east"
    for original, modified in zip(post.scenes, changed.scenes, strict=True):
        for a, b in zip(original.actions, modified.actions, strict=True):
            assert a.visible_when == b.visible_when and a.enabled_when == b.enabled_when
            assert a.outcomes == b.outcomes
    original = load_intent(1)
    assert original.questions[0].candidates[-1].target == "ED_safe"
    assert intent.questions[0].candidates[-1].target == "ED_fail"
    with pytest.raises(IntentError, match=issues.E_REF_MISSING):
        validate_intent(original, changed)
    # 二十一时正好是东岗交班的右开边界，也是北岗到达时刻。
    fact = changed.truth.facts[0]
    changed.truth.facts[0] = fact.model_copy(update={"value": "21"})
    with pytest.raises(IntentError, match=issues.E_FACT_CONFLICT):
        validate_intent(intent, changed)


@pytest.mark.parametrize(
    "failure,code",
    [
        ("unresolved", issues.E_CP_UNINFERABLE),
        ("true_excluded", issues.E_FACT_CONFLICT),
        ("missing_cell", issues.E_CP_CANDIDATES),
        ("unlicensed", issues.E_REF_MISSING),
        ("decorative", issues.E_CP_UNINFERABLE),
        ("joint_missing", issues.E_REF_MISSING),
        ("wrong_time", issues.E_FACT_CONFLICT),
        ("bad_ending", issues.E_REF_MISSING),
        ("lost_summary_fact", issues.E_SUMMARY_DEF),
    ],
)
def test_impossible_semantics_rejected_before_search(photo, failure, code):
    data = load_intent(3).model_dump(mode="json")
    bag, crop, _ = data["questions"]
    holes, seam = bag["observations"]
    if failure == "unresolved":
        seam["cells"]["灰袋"]["relation"] = "unknown"
    elif failure == "true_excluded":
        holes["cells"]["蓝袋"]["relation"] = "contradiction"
    elif failure == "missing_cell":
        del holes["cells"]["蓝袋"]
    elif failure == "unlicensed":
        holes["facts"] = ["FC_seam"]
    elif failure == "decorative":
        seam["cells"]["白袋"]["relation"] = "contradiction"
    elif failure == "joint_missing":
        crop["joint"][0]["observations"][0] = "KN_missing"
    elif failure == "wrong_time":
        crop["joint"][0]["before"] = [["FC_cuff", "FC_mirror"]]
    elif failure == "bad_ending":
        bag["candidates"][-1]["target"] = "ED_unknown"
    elif failure == "lost_summary_fact":
        next(k for k in photo.qualities.knowledge if k.id == "KN_index").fact_refs.remove(
            "FC_holes"
        )
    with pytest.raises(IntentError, match=code) as err:
        validate_intent(Intent.model_validate(data), photo)
    assert err.value.refs[0] in {"CP_bag", "CP_crop"}


def test_joints_cannot_replace_route_role_with_scene_id():
    data = load_intent(3).model_dump(mode="json")
    data["questions"][0]["candidates"][0]["target"] = "SC_red"
    with pytest.raises(ValidationError):
        Intent.model_validate(data)


def test_conjunctive_closure_removes_supersets_but_not_alternatives(post):
    data = post.structure.archetype_data
    cp = data.choice_points[0]
    c = data.conclusions[0]
    extra = c.model_copy(update={"id": "CN_extra", "support_sets": [["KN_x"], ["KN_y"]]})
    data.conclusions.append(extra)
    c.support_sets[:] = [["CN_extra", "KN_mark"], ["KN_mark", "KN_x", "KN_z"]]
    assert support_sets(data, cp) == (
        frozenset({"KN_mark", "KN_x"}),
        frozenset({"KN_mark", "KN_y"}),
    )
    extra.support_sets[:] = [["CN_stamp"]]
    with pytest.raises(IntentError, match=issues.E_CONCLUSION_CYCLE):
        support_sets(data, cp)


def test_semantic_alternative_must_also_be_collectible(post):
    # 另一条证明可单独排错，但没有一条实际路径能取得它。
    data = load_intent(1).model_dump(mode="json")
    sc = materialize_structural_preview(post)
    other = sc.qualities.knowledge[0].model_copy(update={"id": "KN_other"})
    sc.qualities.knowledge.append(other)
    sc.structure.archetype_data.conclusions[0].support_sets.append(["KN_other"])
    for q in data["questions"]:
        q["observations"].append(dict(q["observations"][0], knowledge="KN_other"))
    intent = Intent.model_validate(data)
    proofs = validate_intent(intent, sc)
    assert len(proofs) == 4 and all(len(proof.materials) == 1 for proof in proofs)
    _, graph = _check(sc)
    assert graph is not None
    with pytest.raises(IntentError, match="KN_other"):
        validate_intent(intent, sc, graph)


def test_role_swap_preserves_m2_but_loses_promised_retreat(photo):
    data = load_intent(3).model_dump(mode="json")
    grey, blue, _ = data["questions"][0]["candidates"]
    grey["branch"], blue["branch"] = blue["branch"], grey["branch"]
    intent = Intent.model_validate(data)
    assert validate_intent(intent, photo)
    report, graph = _check(photo)
    assert report.passed and graph is not None
    with pytest.raises(IntentError, match=issues.E_CP_MID_NO_EFFECT):
        validate_intent(intent, photo, graph)


def test_incompatible_observations_each_granted_but_never_held_together(post):
    from aimud.contracts.state import build_index, knowledge_set

    data = materialize_structural_preview(post).model_dump(mode="json", by_alias=True)
    data["qualities"]["flags"].append(
        dict(id="FL_taken", act="AT_hall", reversible=False, initial=False, note="只领一份")
    )
    data["qualities"]["knowledge"].append(dict(data["qualities"]["knowledge"][0], id="KN_other"))
    data["structure"]["archetype_data"]["conclusions"][0]["support_sets"] = [
        ["KN_mark", "KN_other"]
    ]
    for scene in data["scenes"]:
        for a in scene["actions"]:
            if not a["id"].endswith("__stamp"):
                continue
            a["visible_when"] = dict(op="flag", var="FL_taken", value=False)
            effects = a["outcomes"][0][1]["effects"]
            if scene["id"] == "SC_a0_n0":
                effects[0]["k"] = "KN_other"
            effects.append(dict(type="set_flag", var="FL_taken", value=True))
    sc = Scenario.model_validate(data)
    raw = load_intent(1).model_dump(mode="json")
    for q in raw["questions"]:
        obs = q["observations"][0]
        other = dict(obs, knowledge="KN_other", cells=obs["cells"].copy())
        obs["cells"]["north"] = dict(relation="unknown", reason="本证只排除西柜。")
        other["cells"]["west"] = dict(relation="unknown", reason="本证只排除北柜。")
        q["observations"].append(other)
    intent = Intent.model_validate(raw)
    assert validate_intent(intent, sc)
    report, graph = _check(sc)
    assert graph is not None and not report.passed
    idx = build_index(sc)
    possible = {knowledge_set(idx, graph.state(k)) for k in graph.keys()}  # noqa: SIM118
    assert frozenset(["KN_mark"]) in possible and frozenset(["KN_other"]) in possible
    assert frozenset(["KN_mark", "KN_other"]) not in possible
    with pytest.raises(IntentError, match=issues.E_CP_UNINFERABLE):
        validate_intent(intent, sc, graph)


def test_creative_change_requires_rewiring_actual_consequence(post):
    changed, intent = alternate_post(post)
    report, graph = _check(materialize_structural_preview(changed))
    assert report.passed and graph is not None
    with pytest.raises(IntentError, match=issues.E_CP_MID_NO_EFFECT):
        validate_intent(intent, changed, graph)
