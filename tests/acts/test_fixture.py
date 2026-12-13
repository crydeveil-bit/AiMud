"""《无舌钟》必须实际经过的边界。两张图都没有某个情形时，仅比较图相等无法发现遗漏。"""

from pathlib import Path

import pytest
from fixture_data import METRICS, catalog, scenario

from aimud.contracts import issues
from aimud.contracts.analysis import Analysis
from aimud.contracts.config import ACTS_TEST_SCALE
from aimud.contracts.constants import CONTRACTS_VERSION, DOOM_TURN_LIMIT
from aimud.contracts.entry import EntryContext, entry_contexts, witness
from aimud.contracts.enums import EndingOutcome
from aimud.contracts.freeze import freeze
from aimud.contracts.interpreter_api import StepResult
from aimud.contracts.meta import DEFAULT_META_CONFIG, HeirSpec, ItemInstance, Loadout
from aimud.contracts.play import project_for_play
from aimud.contracts.scenario import Provenance
from aimud.contracts.state import (
    build_index,
    get_export_bank,
    get_flag,
    get_item,
    has_knowledge,
    is_fired,
    is_hook_spent,
    is_used,
    logical_key,
    seen_knowledge_set,
)
from aimud.interpreter import initial_state, menu, successors
from aimud.meta import Store, create_profile
from aimud.sim.matrix import run_matrix, verify_matrix
from aimud.sim.metrics import evaluate_metrics
from aimud.sim.policies import evacuation
from aimud.validator import InvestigationPlugin, validate
from aimud.validator.menu_plan import check_menu_plan
from aimud.validator.properties import export_proof_details
from aimud.validator.text_checks import text_checks

SC = scenario()
IDX = build_index(SC)
CAT = catalog()
CFG = DEFAULT_META_CONFIG
PLUGIN = InvestigationPlugin(ACTS_TEST_SCALE)
BASE = EntryContext()
HOOK = EntryContext(hooks=frozenset({"HK_key"}))
NOW = "2026-12-13T00:00:00Z"
PACK = project_for_play(
    freeze(
        SC,
        Provenance(
            layer_hashes=[],
            prompt_versions=[],
            model_ids=[],
            created_at=NOW,
            contracts_version=CONTRACTS_VERSION,
            validator_version="acts-test",
            catalog_version=CAT.version,
        ),
        catalog=CAT,
    )
)


@pytest.fixture(scope="module")
def graph() -> Analysis:
    report, analysis = validate(SC, ACTS_TEST_SCALE, METRICS, PLUGIN, CAT)
    assert report.passed and analysis is not None, report.issues
    assert {issue.code for issue in report.issues} == {issues.W_HOOK_EXCLUSIVE}
    assert text_checks(SC, IDX, analysis) == []
    assert check_menu_plan(SC, IDX, analysis) == []
    return analysis


def _walk(*actions: str, ctx: EntryContext = BASE) -> list[StepResult]:
    """逐步取唯一确定叶，随机行为由对应测试另行展开。"""
    state = initial_state(SC, IDX, ctx)
    path = []
    for action in actions:
        (branch,) = successors(SC, IDX, state, action)
        assert branch.result is not None, branch.fault
        path.append(branch.result)
        state = branch.result.state
    return path


@pytest.mark.parametrize(
    ("before", "offset"),
    [
        (("AC_a__next",), 0),
        (("AC_a__listen", "AC_i__next"), 1),
        (("AC_a__listen", "AC_i__exit", "AC_a__next"), 2),
    ],
)
def test_three_entry_offsets_and_advance_out_of_interrupt(
    before: tuple[str, ...], offset: int
) -> None:
    path = _walk(*before, "AC_b__next")
    if "AC_i__next" in before:
        assert path[0].state.return_scene == "SC_a"
    second, last = path[-2:]
    assert second.log.act_advanced == ("AT_a", "AT_b", "SC_b", offset)
    assert last.log.act_advanced == ("AT_b", "AT_c", "SC_c", offset)
    assert second.state.return_scene is last.state.return_scene is None


def test_two_alternative_loadouts_same_hook_and_unspent_hook_merges(graph: Analysis) -> None:
    assert entry_contexts(SC, CAT) == [BASE, HOOK]
    hook = SC.structure.entry_hooks[0]
    item = witness(hook, CAT)
    assert item is not None and item.id == "CI_key"
    for item_id, uses, reserved in (("CI_key", 2, 1), ("CI_spare", None, 0)):
        carried = ItemInstance(instance_id="slot", item=item_id, uses_left=uses)
        profile, ctx, matched = Loadout(
            proficiency=(1,) * 8, erosion_band=0, carried=(carried,)
        ).derive(SC, CAT)
        assert ctx == HOOK and matched == {"HK_key": "slot"} and profile.reserved == (reserved,)
    a = _walk("AC_a__next", "AC_b__ring")
    b = _walk("AC_a__next", "AC_b__ring", ctx=HOOK)
    for empty, with_key in zip(a, b, strict=True):
        key = logical_key(with_key.state)
        assert key == logical_key(empty.state)
        assert not is_hook_spent(IDX, with_key.state, hook.id)
        assert get_item(IDX, with_key.state, "IT_key") == 0
        assert graph.sources(key) == {BASE, HOOK}
    (quick,) = _walk("AC_a__quick", ctx=HOOK)
    assert is_hook_spent(IDX, quick.state, hook.id)
    assert quick.state.scene == "SC_trap" and quick.state.step == 0


def test_early_arrival_is_available_only_with_key_and_is_not_borrowed(graph: Analysis) -> None:
    details = export_proof_details(graph)
    start = dict(graph.entry_keys)
    direct = logical_key(_walk("AC_a__next")[0].state)
    via_quay = logical_key(_walk("AC_a__rope", "AC_quay__join")[-1].state)
    via_wait = logical_key(_walk("AC_a__next", "AC_b__ring", "AC_b__hush")[-1].state)
    assert graph.state(direct).scene == graph.state(via_quay).scene == "SC_b"
    assert graph.state(via_quay).step == 1 and graph.state(via_wait).step == 2
    # 旧浮台绕行一步与从打断场景换幕迟到一步，落在同一逻辑状态。
    assert via_quay == logical_key(_walk("AC_a__listen", "AC_i__next")[-1].state)
    early = logical_key(_walk("AC_a__quick", ctx=HOOK)[0].state)
    assert graph.sources(early) == {HOOK} and early not in details.doomed
    late = logical_key(_walk("AC_a__late")[0].state)
    assert graph.sources(late) == {BASE, HOOK}
    assert late in details.doomed and details.maxturns[late] > DOOM_TURN_LIMIT
    for ctx, classification in ((BASE, "structural"), (HOOK, "timeout")):
        assert details.doom_transitions[start[ctx], "AC_a__late", (), ctx] == classification


@pytest.mark.parametrize("display", [False, True])
def test_edge_event_on_first_consuming_turn_and_again_after_reset(display: bool) -> None:
    actions = ["AC_a__next"]
    if display:
        actions.append("AC_b__display")
    path = _walk(*actions, "AC_b__ring", "AC_b__ring", "AC_b__hush", "AC_b__ring")
    if display:
        assert path[1].state == path[0].state and not path[1].log.events_fired
    assert not get_flag(IDX, path[0].state, "FL_bell")
    assert ["EV_edge" in r.log.events_fired for r in path[-4:]] == [True, False, False, True]
    assert get_flag(IDX, path[-1].state, "FL_bell")


def test_summary_once_projection_partial_export_and_random_tier_event() -> None:
    inspect, b, collect, use, c = _walk(
        "AC_a__inspect", "AC_a__next", "AC_b__collect", "AC_b__use", "AC_b__next"
    )
    assert is_used(IDX, inspect.state, "AC_a__inspect")
    assert "AC_a__inspect" not in {m.action for m in menu(SC, IDX, inspect.state)}
    assert has_knowledge(IDX, inspect.state, "KN_a")
    assert not has_knowledge(IDX, b.state, "KN_a") and not b.state.used
    assert get_item(IDX, b.state, "IT_bead") == 2
    assert collect.log.knowledge_granted == ["KN_x", "KN_y", "KN_sum"]
    assert is_fired(IDX, collect.state, "EV_summary")
    assert get_item(IDX, use.state, "IT_bead") == 1
    assert get_export_bank(IDX, c.state, "IT_bead") == 1 and get_item(IDX, c.state, "IT_bead") == 0
    assert (
        get_item(IDX, c.state, "IT_shell") == 1 and get_export_bank(IDX, c.state, "IT_shell") == 0
    )
    assert not c.state.used and not c.state.fired and not any(c.state.edge_prev)
    assert has_knowledge(IDX, c.state, "KN_sum") and not has_knowledge(IDX, c.state, "KN_x")
    assert seen_knowledge_set(IDX, c.state) == {"KN_a", "KN_x", "KN_y", "KN_sum"}
    leaves = successors(SC, IDX, c.state, "AC_c__mark")
    assert all(br.result is not None for br in leaves)
    assert {("EV_tide" in br.result.log.events_fired) for br in leaves if br.result} == {
        False,
        True,
    }


def test_hidden_death_is_not_the_guaranteed_exit(graph: Analysis) -> None:
    death = _walk("AC_a__paper")[0].state
    assert death.ended == "ED_hidden"
    assert next(e.meta.outcome for e in SC.endings if e.id == death.ended) == EndingOutcome.dead
    assert graph.dist_safe(logical_key(death)) is None
    w = evacuation(SC, graph)
    for _, key in graph.entry_keys:
        assert w[key] == 1 and graph.dist_true(key) is not None


def test_role_matrix_and_metrics(graph: Analysis) -> None:
    n = METRICS.sim_runs
    runs = run_matrix(SC, IDX, graph, PLUGIN, catalog=CAT, n=n, seed=METRICS.sim_seed)
    verify_matrix(SC, runs, catalog=CAT, n=n, seed=METRICS.sim_seed)
    assert len(runs) == 17
    assert all(
        r.ending == "ED_safe" and r.guaranteed_at_entry and r.fallback_count == 0
        for (role, entry, policy), records in runs.items()
        if policy == "evacuate"
        for r in records
    )
    metrics = evaluate_metrics(
        SC,
        IDX,
        runs,
        METRICS,
        config=CFG,
        key_knowledge_ids=PACK.key_knowledge_ids,
    )
    assert metrics.passed and "turn_chars_p95" in dict(metrics.stats)


@pytest.mark.parametrize(
    ("actions", "ending", "expected"),
    [
        (["AC_a__inspect", "AC_a__safe"], "ED_safe", ["CI_bead", "CI_bead", "CI_shell"]),
        (
            ["AC_a__inspect", "AC_a__next", "AC_b__use", "AC_b__next", "AC_c__east"],
            "ED_true",
            ["CI_bead", "CI_shell"],
        ),
    ],
)
def test_early_or_late_settlement_exports_each_remaining_instance_once(
    tmp_path: Path, actions: list[str], ending: str, expected: list[str]
) -> None:
    store = Store(tmp_path, CAT, CFG, [PACK])
    profile = HeirSpec(
        profile_id="ferry", name="守渡人", created_at=NOW, proficiency=(2, 2, 2, 2, 1, 1, 1, 1)
    )
    store.commit(create_profile(store.world, profile, CFG))
    store.start("ferry", SC.meta.id, oracle_seed=1, saved_at=NOW)
    for action in actions:
        store.play("ferry", action, saved_at=NOW)
    result = store.finish("ferry", abandon=False, settled_at=NOW)
    assert result.ending == ending
    inventory = store.world.profiles[0].inventory
    assert [i.item for i in inventory] == expected
    assert [i.instance_id for i in inventory] == result.items_gained


def test_same_hardcore_world_across_station_and_relay(tmp_path: Path) -> None:
    """跨包携带、重启、训练、疗伤与传承均基于实际通关收入，不改写资产。"""
    from fixture_data import ROOT

    from aimud.contracts.ids import REQUIREMENT_TAG_IDS
    from aimud.contracts.migrations import migrate_v1_to_v2
    from aimud.meta import equip, exchange, heal, train

    folder = ROOT.parent / "micro"
    supplement = (folder / "migration_v2.json").read_bytes()
    migrated = migrate_v1_to_v2(
        (folder / "scenario.json").read_bytes(),
        supplement,
        supplement,
        old_scale=(folder / "scale.json").read_bytes(),
        old_metrics=(folder / "metrics.json").read_bytes(),
        migrated_at=NOW,
        validator_version="acts-test",
    )
    station = project_for_play(freeze(migrated.scenario, migrated.provenance))
    store = Store(tmp_path, CAT, CFG, [station, PACK])
    spec = HeirSpec(
        profile_id="p", name="守渡人", created_at=NOW, proficiency=(2, 2, 2, 2, 1, 1, 1, 1)
    )
    store.commit(create_profile(store.world, spec, CFG, hardcore=True))
    relay = (
        "AC_a__inspect",
        "AC_a__next",
        "AC_b__collect",
        "AC_b__use",
        "AC_b__next",
        "AC_c__mark",
        "AC_c__east",
    )

    def play(sid: str, route: tuple[str, ...]) -> None:
        store.start("p", sid, oracle_seed=1, saved_at=NOW)
        for choice in route:
            store.play("p", choice, saved_at=NOW)
        store.finish("p", abandon=False, settled_at=NOW)

    play(SC.meta.id, relay)
    bead = store.world.profiles[0].inventory[0]
    assert bead.item == "CI_bead"
    store.commit(equip(store.world, "p", [bead.instance_id], CFG))
    store = Store(tmp_path, CAT, CFG, [station, PACK])
    play(
        station.play.meta.id,
        (
            "AC_platform__read_board",
            "AC_platform__examine_stairs",
            "AC_platform__descend",
            "AC_well__measure_rope",
            "AC_well__call_stationmaster",
        ),
    )
    assert store.world.main_arc == 2 and store.world.profiles[0].carry == [bead.instance_id]
    store.commit(exchange(store.world, "p", "CI_key", CAT, CFG, instance_id="key"))
    store.commit(equip(store.world, "p", ["key"], CFG))
    play(SC.meta.id, ("AC_a__quick", "AC_trap__swim", "AC_b__next", "AC_c__east"))
    assert store.world.history[-1].items_consumed == ["key"]
    for _ in range(7):
        play(SC.meta.id, relay)
        assert store.world.history[-1].points_delta == 8
    play(SC.meta.id, ("AC_a__paper",))
    assert store.world.history[-1].items_lost == ["key"]
    store.commit(heal(store.world, "p", 1, CFG))
    store.commit(train(store.world, "p", REQUIREMENT_TAG_IDS[7], CFG))
    p = store.world.profiles[0]
    assert (p.proficiency[7], p.erosion, p.points) == (2, 2, 9)
    child = spec.model_copy(update={"profile_id": "q", "name": "接班人"})
    for n in range(3):
        store.start("p", SC.meta.id, oracle_seed=n, saved_at=NOW)
        store.finish("p", abandon=True, settled_at=NOW, heir=child if n == 2 else None)
    reopened = Store(tmp_path, CAT, CFG, [station, PACK])
    retired, successor = reopened.world.profiles
    assert retired.status == "retired" and not retired.inventory
    assert successor.profile_id == "q" and successor.hardcore and successor.points == 3
    assert reopened.recover(now=NOW) == {} and reopened.world == store.world
