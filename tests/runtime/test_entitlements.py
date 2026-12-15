"""正式发行包反例。保持 M1 的自由猜答与实际消耗，区分通关资格。"""

from pathlib import Path

import pytest
from runtime_helpers import NOW, Game

from aimud.contracts.effects import GrantKnowledge
from aimud.contracts.freeze import freeze, load_frozen
from aimud.contracts.meta import Catalog, ItemInstance, World
from aimud.contracts.play import load_play_package, project_for_play
from aimud.meta.settlement import settle
from aimud.runtime.costs import preview
from aimud.runtime.game import ending_label
from aimud.runtime.replay import new_run

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "docs/reports/live-compile-2026-12-14/v2-live-medium-s1-v4-frozen"
ZERO = "tea sew mend inspect sort blue bath proof ruler enlarger left props change type shutter"
PROVEN = (
    "ticket card mend inspect rack window grey chart proof offcuts ruler enlarger right "
    "order duties register type shutter"
)


def _start(game: Game, *, key: bool = False) -> None:
    profile = game.save.profile_at_entry
    if key:
        item = ItemInstance(instance_id="owned", item="CI_key", uses_left=2)
        profile = profile.model_copy(update={"inventory": [item], "carry": [item.instance_id]})
    game.save = new_run(
        profile, game.package, game.catalog, game.config, run_id="v4", oracle_seed=4, saved_at=NOW
    )


@pytest.fixture
def live(tmp_path: Path) -> Game:
    game = Game(tmp_path)
    game.catalog = Catalog.model_validate_json(
        (ROOT / "fixtures/catalog/v1.frozen.json").read_bytes()
    )
    game.package = load_play_package((LIVE / "play.json").read_text("utf-8"), catalog=game.catalog)
    _start(game)
    return game


def _walk(game: Game, route: str) -> None:
    for verb in route.split():
        scene = game.session().state.scene.removeprefix("SC_")
        game.act(f"AC_{scene}__{verb}")


def _finish(game: Game) -> World:
    profile = game.save.profile_at_entry.model_copy(update={"active_run": game.save.run_id})
    world = World(
        profiles=[profile],
        rules_version=game.config.version,
        catalog_version=game.catalog.version,
        library_sha256="0" * 64,
    )
    return settle(
        world,
        game.save,
        game.package,
        game.catalog,
        game.config,
        abandon=False,
        settled_at=NOW,
        heir=None,
    )[0]


def test_zero_knowledge_and_two_wrong_answers_do_not_earn_a_clear(live: Game) -> None:
    _walk(live, ZERO)
    session = live.session()
    assert len(session.steps) == 15 and session.state.ended == "ED_true"
    assert not session.state.seen_knowledge
    assert ending_label(live.package, session) == "【结局：猜中脱身】"
    world = _finish(live)
    summary = world.history[0]
    assert summary.ending == "ED_true" and "第 1 幕" in summary.reason
    assert not (summary.points_earned or summary.points_delta or summary.items_gained)
    assert not (world.first_clears or world.main_arc or world.codex or world.rest_claimed)
    assert not (world.xp_claimed or world.relics_claimed or world.profiles[0].active_run)


def test_complete_evidence_still_earns_first_clear(live: Game) -> None:
    _walk(live, PROVEN)
    assert ending_label(live.package, live.session()) == "【结局：真结局】"
    world = _finish(live)
    assert world.history[0].points_earned > 0 and not world.history[0].reason
    assert world.first_clears and world.main_arc == 1 and world.codex[0].codex_id == "CX_register"


def test_same_turn_grant_cannot_repair_a_guess(live: Game) -> None:
    frozen = load_frozen((LIVE / "frozen.json").read_text("utf-8"), catalog=live.catalog)
    sc = frozen.scenario
    action = next(a for s in sc.scenes for a in s.actions if a.id == "AC_type__shutter")
    action.outcomes[0][1].effects.insert(0, GrantKnowledge(type="grant_knowledge", k="KN_hand"))
    live.package = project_for_play(freeze(sc, frozen.provenance, catalog=live.catalog))
    _start(live)
    _walk(live, PROVEN.replace("order duties", "camera duties"))
    assert live.session().logs[-1].knowledge_granted == ["KN_hand"]
    world = _finish(live)
    assert "第 3 幕" in world.history[0].reason and not world.first_clears


def test_hook_preview_and_receipt_match_settled_balance(live: Game) -> None:
    _start(live, key=True)
    assert live.run("AC_gate__passage", "AC_passage__unlock", "携带", "退出") == "quit"
    assert not live.session().logs[-1].modifiers_applied
    line = next(x for x in live.out if "借光核对三只回名袋的孔缘" in x)
    expected = "消耗跨局道具「值班室铜钥匙」 1 次"
    assert expected in line and "消耗副本物品「备用钥匙」 1 件" in line
    assert "耗时 1 步" in line
    assert "第 1 幕 · 时钟 0/4 格 · 距下一格 3 步" in live.out
    assert "第 1 幕 · 时钟 0/4 格 · 距下一格 1 步" in live.out
    assert any(expected + "（余 1 次）" in x and "本次行动" in x for x in live.out)
    assert "· 值班室铜钥匙（余 1 次）" in live.out
    assert not any(raw in "\n".join(live.out) for raw in ("HK_", "CI_", "IT_"))
    _walk(live, "inspect sort blue bath proof ruler enlarger left props change type shutter")
    world = _finish(live)
    summary = world.history[0]
    assert "猜中脱身" in summary.reason and summary.items_consumed == ["owned"]
    assert world.profiles[0].inventory[0].uses_left == 1


def test_numeric_cost_preview_does_not_spend_or_sample_live_oracle(tmp_path: Path) -> None:
    game = Game(tmp_path, equipped=True)
    tiers = game.frozen.scenario.qualities.tiered
    tiers[0] = tiers[0].model_copy(update={"meta_binding": "erosion"})
    game.package = project_for_play(freeze(game.frozen.scenario, game.frozen.provenance))
    _start(game)
    session = game.session()
    action = next(
        a for s in game.package.play.scenes for a in s.actions if a.id == "AC_platform__count_shoes"
    )
    message = preview(session, action, game.catalog)
    assert message == preview(session, action, game.catalog)
    assert "消耗跨局道具「护符」 1 次" in message and "可能侵蚀增加 0–1 档" in message
    assert session.oracle.numeric_state() == (1,) and session.oracle.applied() == ()
