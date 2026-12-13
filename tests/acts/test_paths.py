"""§10 第 6 项。沿相同决策保留真实显示轨，再让两侧各自从单局档重放、结算。"""

from functools import partial
from unittest.mock import patch

import fixture_data as f
import pytest
from parity_support import Projection

from aimud.contracts.config import ACTS_TEST_SCALE
from aimud.contracts.constants import CONTRACTS_VERSION, SEED_MAX
from aimud.contracts.freeze import freeze
from aimud.contracts.meta import DEFAULT_META_CONFIG, Loadout, Profile, World
from aimud.contracts.oracle import ItemInstance
from aimud.contracts.play import project_for_play
from aimud.contracts.scenario import Provenance
from aimud.contracts.state import build_index, get_export_bank, get_item, logical_key
from aimud.interpreter import step
from aimud.meta import settle
from aimud.oracle import oracle_factory
from aimud.runtime import replay as runtime
from aimud.sim.matrix import loadouts
from aimud.sim.policies import (
    EvacuatePolicy,
    GreedyExplorerPolicy,
    InformedPolicy,
    RandomPolicy,
    SpeedrunnerPolicy,
    derive_seed,
)
from aimud.sim.runner import simulate
from aimud.validator import InvestigationPlugin, validate

NOW = "2026-12-13T00:00:00Z"
CONFIG = DEFAULT_META_CONFIG


@pytest.fixture(scope="module")
def cases():
    sc, cat = f.scenario(), f.catalog()
    idx = build_index(sc)
    provenance = Provenance(
        layer_hashes=[],
        prompt_versions=[],
        model_ids=[],
        created_at=NOW,
        contracts_version=CONTRACTS_VERSION,
        validator_version="acts",
        catalog_version=cat.version,
    )
    package = project_for_play(freeze(sc, provenance, catalog=cat))
    plugin = InvestigationPlugin(ACTS_TEST_SCALE)
    views = {}
    for projection in (False, True):
        report, analysis = validate(
            sc, ACTS_TEST_SCALE, f.METRICS, plugin, cat, _projection=projection
        )
        assert report.passed and analysis is not None, report.issues
        views[projection] = analysis
    roles = loadouts(sc, cat)
    roles["spare"] = roles["strong_hook"].model_copy(
        update={"carried": (ItemInstance(item="CI_spare", instance_id="passive", uses_left=None),)}
    )
    return sc, idx, cat, package, plugin, views, roles


def _settled(package, cat, loadout, record, steps, seed, projection):
    # M3 允许 64 位派生种子；选用派生的 oracle 种子本身就可存档的金样。不截断。
    oracle_seed = derive_seed(seed, record.policy, record.run_index, "o")
    assert 0 <= oracle_seed <= SEED_MAX
    profile = Profile(
        profile_id="relay",
        created_at=NOW,
        name="测试者",
        proficiency=loadout.proficiency,
        proficiency_xp=(0,) * 8,
        erosion=(0, 4, 7)[loadout.erosion_band],
        points=0,
        inventory=list(loadout.carried),
        carry=[i.instance_id for i in loadout.carried],
        status="active",
        hardcore=False,
    )
    assert Loadout.from_profile(profile) == loadout
    # 只替换运行时调用 M1 时的语义开关；局档、检查点、独立重放和发奖走完整入口。
    with patch.object(runtime, "step", partial(step, _projection=projection)):
        save = runtime.new_run(
            profile, package, cat, CONFIG, run_id="paired", oracle_seed=oracle_seed, saved_at=NOW
        )
        assert save.entry_context == record.entry_context
        for log in record.logs:
            save = runtime.advance(save, package, cat, CONFIG, log.action, saved_at=NOW)
        session = runtime.replay(save, package, cat, CONFIG)
        assert session.steps == tuple(steps)
        assert list(session.logs) == record.logs
        world = World(
            profiles=[profile.model_copy(update={"active_run": save.run_id})],
            rules_version=CONFIG.version,
            catalog_version=cat.version,
            library_sha256="0" * 64,
        )
        return settle(world, save, package, cat, CONFIG, abandon=False, settled_at=NOW, heir=None)


def _paired(cases, role, make_policy, seed):
    sc, idx, cat, package, plugin, views, roles = cases
    pi = Projection(sc, idx)
    loadout = roles[role]
    results = []
    for projection in (False, True):
        steps = []
        (record,) = simulate(
            sc,
            idx,
            make_policy(),
            oracle_factory,
            1,
            seed,
            views[projection],
            plugin,
            loadout=loadout,
            catalog=cat,
            _on_turn=lambda i, s, result, target=steps: target.append(result),
        )
        assert record.profile == loadout.derive(sc, cat)[0]
        assert record.ending and record.ending == steps[-1].state.ended
        assert record.final_export_bank == steps[-1].state.export_bank
        settled = _settled(package, cat, loadout, record, steps, seed, projection)
        results.append((record, steps, settled))
    (a, ra, wa), (b, rb, wb) = results
    assert a.profile == b.profile and a.entry_context == b.entry_context
    assert a.final_seen_knowledge == b.final_seen_knowledge
    assert a.scoring_knowledge == b.scoring_knowledge
    assert (a.turn_chars, a.option_counts, a.new_knowledge) == (
        b.turn_chars,
        b.option_counts,
        b.new_knowledge,
    )
    assert (a.guaranteed_at_entry, a.fallback_count) == (b.guaranteed_at_entry, b.fallback_count)
    for x, y in zip(ra, rb, strict=True):
        assert (x.log.action, x.log.trace, x.log.knowledge_granted, x.log.modifiers_applied) == (
            y.log.action,
            y.log.trace,
            y.log.knowledge_granted,
            y.log.modifiers_applied,
        )
        assert pi.key(x.state) == logical_key(y.state)
        assert x.state.visited == y.state.visited and x.state.hook_spent == y.state.hook_spent
        for item in idx.exportable_item_ids:
            assert get_export_bank(idx, x.state, item) + get_item(idx, x.state, item) == (
                get_export_bank(idx, y.state, item) + get_item(idx, y.state, item)
            )
    assert wa == wb  # 完整 World 和 SettlementSummary，含库存、经验、首通、侵蚀、积分。
    return a, b, wb[1]


@pytest.mark.parametrize(
    ("policy", "seed"),
    [
        (RandomPolicy, 1417),
        (GreedyExplorerPolicy, 8100),
        (InformedPolicy, 8100),
        (SpeedrunnerPolicy, 3791),
        (EvacuatePolicy, 2049),
    ],
)
def test_same_seed_simulation_and_settlement(cases, policy, seed):
    for role in ("baseline", "weak", "strong", "strong_hook", "spare"):
        _paired(cases, role, policy, seed)


class _Route:
    """固定路线用于覆盖随机策略不一定走到的资产与钩子边界。"""

    name = "scenario"

    def __init__(self, *actions):
        self.actions = iter(actions)

    def choose(self, sc, idx, s, menu, rng, ctx):
        action = next(self.actions)
        assert any(m.action == action and m.enabled for m in menu)
        return action


def test_relay_bank_and_early_extraction(cases):
    start = "AC_a__inspect", "AC_a__next", "AC_b__collect"
    early = partial(_Route, *start, "AC_b__safe")
    _, _, summary = _paired(cases, "strong_hook", early, 205)
    assert len(summary.items_gained) == 3 and not summary.items_consumed
    full = partial(_Route, *start, "AC_b__use", "AC_b__next", "AC_c__mark", "AC_c__east")
    ref, proj, summary = _paired(cases, "strong_hook", full, 205)
    assert ref.final_export_bank != proj.final_export_bank
    assert len(summary.items_gained) == 2 and not summary.items_consumed


@pytest.mark.parametrize("role", ["strong_hook", "spare"])
def test_consumed_hook_and_passive_alternative(cases, role):
    route = partial(
        _Route, "AC_a__quick", "AC_trap__swim", "AC_b__next", "AC_c__mark", "AC_c__east"
    )
    _, _, summary = _paired(cases, role, route, 205)
    assert bool(summary.items_consumed) == (role == "strong_hook")
