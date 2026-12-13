"""发行包、逐步重放和两个真实副本的主神空间循环。"""

import io
import sys
from hashlib import sha256
from pathlib import Path

import pytest
from runtime_helpers import ScriptedOracle, micro, plan

from aimud.contracts import issues as codes
from aimud.contracts.freeze import ScenarioLoadError, canonical_bytes, freeze
from aimud.contracts.meta import DEFAULT_META_CONFIG as CONFIG
from aimud.contracts.meta import Catalog, HeirSpec, Loadout, RunSave, World
from aimud.contracts.migrations import migrate_v1_to_v2
from aimud.contracts.play import project_for_play
from aimud.contracts.state import build_index, logical_key_bytes
from aimud.interpreter import initial_state, menu, step
from aimud.meta import Story, create_profile, settle
from aimud.oracle import oracle_factory
from aimud.runtime.cli import main
from aimud.runtime.logs import read_log
from aimud.runtime.replay import advance, make_run_id, new_run, replay, run_identity

NOW = "2026-12-13T00:00:00Z"
CATALOG = Catalog(version="empty", items=[])
ROUTE = [
    "AC_platform__read_board",
    "AC_platform__examine_stairs",
    "AC_platform__descend",
    "AC_well__measure_rope",
    "AC_well__call_stationmaster",
]


@pytest.fixture(scope="module")
def packages():
    m = micro()
    f = Path(__file__).resolve().parents[2] / "fixtures" / "handwritten"
    supp = (f / "migration_v2.json").read_bytes()
    town = migrate_v1_to_v2(
        (f / "scenario.json").read_bytes(),
        supp,
        supp,
        old_scale=None,
        old_metrics=None,
        validator_version="test",
        migrated_at=NOW,
    )
    return [project_for_play(freeze(r.scenario, r.provenance)) for r in (m, town)]


@pytest.fixture
def line(packages):
    package = packages[0]
    world = World(
        rules_version=CONFIG.version,
        catalog_version=CATALOG.version,
        library_sha256="0" * 64,
        profiles=[],
    )
    spec = HeirSpec(profile_id="p", name="林", created_at=NOW, proficiency=(2, 2, 2, 2, 1, 1, 1, 1))
    world = create_profile(world, spec, CONFIG)
    p = world.profiles[0]
    ident = make_run_id(package)
    assert run_identity(ident) == (package.play.meta.id, package.sha256)
    args = (package, CATALOG, CONFIG)
    first = new_run(p, *args, run_id=ident, oracle_seed=77, saved_at=NOW)
    world = world.model_copy(update={"profiles": [p.model_copy(update={"active_run": ident})]})
    line = [first]
    for action in ROUTE:
        line.append(advance(line[-1], *args, action, saved_at=NOW))
    return world, line, args


def test_every_checkpoint_to_next_draw_and_terminal(line):
    world, saves, args = line
    pkg, cat, config = args
    sc = pkg.play
    idx = build_index(sc)
    actor, entry, _ = Loadout.from_profile(saves[0].profile_at_entry).derive(sc, cat)
    oracle = oracle_factory(77, actor, cat)
    state = initial_state(sc, idx, entry)
    direct = []
    for action in ROUTE:
        result = step(sc, idx, state, action, oracle)
        direct.append(result)
        state = result.state
    assert direct[3].log.trace == (
        ("check:AC_well__measure_rope", "failure"),
        ("cost:CS_dread@AC_well__measure_rope", 1),
    )
    expected = settle(world, saves[-1], pkg, cat, config, abandon=False, settled_at=NOW, heir=None)
    for n, save in enumerate(saves):
        restored = RunSave.model_validate_json(canonical_bytes(save))
        session = replay(restored, *args)
        assert session.steps == tuple(direct[:n])
        assert sha256(logical_key_bytes(idx, session.state)).hexdigest() == save.final_logical_key
        current = session.state
        for i in range(n, len(ROUTE)):
            assert menu(sc, idx, current) == menu(
                sc, idx, session.initial if not i else direct[i - 1].state
            )
            turn = step(sc, idx, current, ROUTE[i], session.oracle)
            assert turn == direct[i]
            current = turn.state
            restored = advance(restored, *args, ROUTE[i], saved_at=NOW)
        assert list(session.oracle.numeric_state()) == restored.numeric_state
        assert (
            settle(world, restored, pkg, cat, config, abandon=False, settled_at=NOW, heir=None)
            == expected
        )


@pytest.mark.parametrize(
    "field",
    ["schema_version", "rules_version", "catalog_version", "contracts_version", "package_sha256"],
)
def test_versions_checked_before_play_or_abandon(line, field):
    world, saves, args = line
    broken = saves[0].model_copy(update={field: "1" * 64, "checkpoint_sha256": None})
    with pytest.raises(ScenarioLoadError) as e:
        settle(world, broken, *args, abandon=True, settled_at=NOW, heir=None)
    assert e.value.code == codes.E_VERSION_LOCK and not world.history


@pytest.mark.parametrize(
    "case",
    [
        "truncated",
        "wrong_answer",
        "tamper_action",
        "extra_action",
        "seed_no_draw",
        "wrong_key",
        "checkpoint",
        "derived",
        "numeric",
    ],
)
def test_damaged_line_no_reward(line, case):
    world, saves, args = line
    save = saves[-1]
    match case:
        case "truncated":
            edit = {"oracle_answers": save.oracle_answers[:-1]}
        case "wrong_answer":
            edit = {"oracle_answers": [()] * len(save.actions)}
        case "tamper_action":
            edit = {"actions": list(reversed(save.actions))}
        case "extra_action":
            edit = {
                "actions": [*save.actions, ROUTE[0]],
                "oracle_answers": [*save.oracle_answers, ()],
            }
        case "seed_no_draw":
            save = saves[1]
            edit = {"oracle_seed": 78}
        case "wrong_key":
            edit = {"final_logical_key": "0" * 64}
        case "checkpoint":
            edit = {"checkpoint_sha256": "0" * 64}
        case "derived":
            edit = {"entry_context": save.entry_context.model_copy(update={"erosion_band": 1})}
        case "numeric":
            edit = {"numeric_state": [1]}
    with pytest.raises(ScenarioLoadError) as e:
        replay(save.model_copy(update=edit), *args)
    assert e.value.code == codes.E_REPLAY_DIVERGED and not world.history


def test_story_reopens_using_world_milestones(line):
    world, _, _ = line
    initial = Story()
    assert initial.choose(world, 1) == Story(1)
    assert initial.choose(world, 2) is None
    with pytest.raises(ValueError):
        Story(2).screen(world)
    open_world = World.model_validate(
        world.model_dump() | {"main_arc": 3, "main_arc_scenarios": ["a", "b", "c"]}
    )
    visited = set()
    stack = [initial]
    while stack:
        node = stack.pop()
        if node in visited:
            continue
        visited.add(node)
        _, choices = node.screen(open_world)
        for n in range(1, len(choices) + 1):
            if child := node.choose(open_world, n):
                stack.append(child)
    assert len(visited) == 8


def test_two_package_campaign(monkeypatch, tmp_path, packages, capsys):
    paths = []
    for pkg in packages:
        path = tmp_path / (pkg.play.meta.id + ".json")
        path.write_bytes(canonical_bytes(pkg))
        paths.append(str(path))
    root = tmp_path / "world"
    args = ["hub", *paths, "--world", str(root), "--seed", "1"]
    # 先按 D2 选择沉钟镇，含两次半夜打断。回到空间后通过 D1 筛选望乡站。
    town = [
        "2",
        "3",
        "1",
        "2",
        "4",
        "8",
        "4",
        "2",
        "1",
        "3",
        "6",
        "5",
        "2",
        "4",
        "5",
        "1",
        "2",
        "4",
        "1",
        "1",
        "4",
    ]
    station = plan(micro().scenario, ROUTE, ScriptedOracle())[0]
    inputs = ["祁月", "", "1", "1", "3", "1", *town, "1", "2", "1", *station, "9", "10", "4", "11"]
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n".join(inputs) + "\n"))
    assert main(args) == 0
    world = World.model_validate_json((root / "world.json").read_bytes())
    assert [h.ending for h in world.history] == ["ED_true_settled", "ED_true_name"]
    assert world.main_arc == 2 and world.profiles[0].points > 0 and not world.profiles[0].active_run
    assert "失物招领" in capsys.readouterr().out
    assert sorted(len(read_log(log)[1]) for log in (root / "logs").glob("*.jsonl")) == [5, 21]
    assert not list((root / "runs").glob("*.json"))


def test_package_only_command_and_resume(monkeypatch, tmp_path, packages):
    root = tmp_path / "user"
    path = tmp_path / "play.json"
    args = ["play", str(path), "--world", str(root)]
    for source in (micro().scenario, freeze(micro().scenario, micro().provenance)):
        path.write_bytes(canonical_bytes(source))
        assert main(args) == 1 and not root.exists()
    path.write_bytes(canonical_bytes(packages[0]))
    for inputs in ("周\n\n1\n1\n退出\n", "读档\n放弃\n是\n"):
        monkeypatch.setattr(sys, "stdin", io.StringIO(inputs))
        assert main(args) == 0
    world = World.model_validate_json((root / "world.json").read_bytes())
    assert world.history[0].ending == "ABANDON"
    assert len(read_log(next((root / "logs").glob("*.jsonl")))[1]) == 1
