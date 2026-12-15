"""《换名环廊》同一份归档的历史发行包、承诺版及证据反例，均按真实菜单重放。"""

from pathlib import Path

import pytest
from runtime_helpers import NOW

from aimud.contracts import issues
from aimud.contracts.effects import EndScenario, GrantKnowledge
from aimud.contracts.freeze import ScenarioLoadError, freeze, load_frozen
from aimud.contracts.meta import DEFAULT_META_CONFIG as CONFIG
from aimud.contracts.meta import Catalog, HeirSpec, ItemInstance, World
from aimud.contracts.play import PlayPackage, load_play_package, project_for_play
from aimud.contracts.scenario import FrozenScenario
from aimud.contracts.state import get_item, seen_knowledge_set
from aimud.meta.keys import local_key
from aimud.meta.operations import new_profile
from aimud.meta.settlement import settle
from aimud.meta.store import Store
from aimud.runtime.cli import main
from aimud.runtime.game import ending_label
from aimud.runtime.hub import Hub
from aimud.runtime.replay import Session, advance_verified, new_run, replay

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "docs/reports/live-compile-2026-12-14/v2-live-medium-s1-v4-frozen"
CAT = Catalog.model_validate_json((ROOT / "fixtures/catalog/v1.frozen.json").read_bytes())
KEY = bytes(range(32))
ZERO = "tea sew mend inspect sort blue bath proof ruler enlarger left props change type shutter"
WRONG = (
    "ticket card rings sample sort blue bath proof strip sheet left "
    "strip duties register type shutter"
)
PERFECT = WRONG.replace("blue", "grey").replace("left strip", "right order")
PAPER = (
    "passage unlock recipe inspect sort grey bath proof strip sheet right "
    "order duties diagram compare copy stub still "
)


@pytest.fixture
def frozen() -> FrozenScenario:
    return load_frozen((LIVE / "frozen.json").read_text("utf-8"), catalog=CAT)


def _publish(frozen: FrozenScenario) -> PlayPackage:
    source = freeze(frozen.scenario, frozen.provenance, catalog=CAT)
    package = project_for_play(source, settlement_key=KEY)
    return load_play_package(package.model_dump_json(), catalog=CAT, settlement_key=KEY)


@pytest.fixture
def package(frozen: FrozenScenario) -> PlayPackage:
    return _publish(frozen)


def _world(*, with_key: bool) -> World:
    spec = HeirSpec(
        profile_id="player", name="玩家", created_at=NOW, proficiency=(1, 2, 2, 2, 2, 1, 1, 1)
    )
    player = new_profile(spec, CONFIG, hardcore=False)
    if with_key:
        key = ItemInstance(instance_id="key", item="CI_key", uses_left=2)
        player = player.model_copy(update={"inventory": [key], "carry": ["key"]})
    return World(
        profiles=[player],
        rules_version=CONFIG.version,
        catalog_version=CAT.version,
        library_sha256="0" * 64,
    )


def _play(
    package: PlayPackage, route: str, world: World | None = None, *, legacy: bool = False
) -> tuple[World, Session]:
    if world is None:
        world = _world(with_key="unlock" in route.split())
    else:
        # 第二次游玩前重新读档，验证领取名额跨局持久化。
        world = World.model_validate_json(world.model_dump_json(), context={"catalog": CAT})
    profile = world.profiles[0]
    save = new_run(
        profile,
        package,
        CAT,
        CONFIG,
        run_id=f"v4-{len(world.history)}",
        oracle_seed=4,
        saved_at=NOW,
    )
    session = replay(save, package, CAT, CONFIG)
    for verb in route.split():
        scene = session.state.scene.removeprefix("SC_")
        session = advance_verified(
            session, package, CAT, CONFIG, f"AC_{scene}__{verb}", saved_at=NOW
        )
    world.profiles[0] = profile.model_copy(update={"active_run": save.run_id})
    updated, summary = settle(
        world,
        session.save,
        package,
        CAT,
        CONFIG,
        abandon=False,
        settled_at=NOW,
        heir=None,
        **({} if legacy else {"settlement_key": KEY}),
    )
    assert summary == updated.history[-1] and summary.ending == session.state.ended
    assert summary.points_delta == updated.profiles[0].points - profile.points
    return updated, session


def _no_clear(world: World) -> None:
    assert not (world.first_clears or world.main_arc or world.main_arc_scenarios or world.codex)


def _perfect_clear(world: World) -> None:
    assert len(world.first_clears) == world.main_arc == 1
    assert world.first_clears[0].reward_key == "ED_true"
    assert [c.codex_id for c in world.codex] == ["CX_register"]


@pytest.mark.parametrize(
    ("route", "steps", "points", "tier", "reason"),
    [
        (PERFECT, 16, 160, "perfect", "足证完美通关"),
        (WRONG, 16, 80, "recovered", "足证带错补救通关"),
        (ZERO, 15, 0, "guess", "缺证硬蒙"),
    ],
)
def test_true_ending_tiers(
    package: PlayPackage, route: str, steps: int, points: int, tier: str, reason: str
) -> None:
    world, session = _play(package, route)
    result = world.history[-1]
    assert result.ending == "ED_true" and len(session.steps) == steps
    assert result.points_earned == result.points_delta == points
    assert result.clear_tier == tier
    assert reason in result.reason and not result.items_gained
    assert reason in ending_label(package, session, settlement_key=KEY)
    assert all(prefix not in result.reason for prefix in ("CP_", "AC_", "KN_"))
    if tier == "recovered":
        assert "50%" in result.reason
    if route == ZERO:
        assert not session.state.seen_knowledge
        assert not (world.xp_claimed or world.rest_claimed or world.relics_claimed)
    else:
        assert set(package.key_knowledge_ids) <= seen_knowledge_set(session.idx, session.state)
    if route == PERFECT:
        _perfect_clear(world)
    else:
        _no_clear(world)


def test_same_wrong_answers_on_historical_play_package_keep_legacy_settlement() -> None:
    package = load_play_package((LIVE / "play.json").read_text("utf-8"), catalog=CAT)
    world, _ = _play(package, WRONG, legacy=True)
    assert world.history[-1].points_earned == 160
    assert world.history[-1].clear_tier is None
    _perfect_clear(world)


def test_repaired_repeats_decay_but_first_perfect_is_still_available(package: PlayPackage) -> None:
    world, _ = _play(package, WRONG)
    world, _ = _play(package, WRONG, world)
    _no_clear(world)
    world, _ = _play(package, PERFECT, world)
    world, _ = _play(package, WRONG, world)
    assert [r.points_earned for r in world.history] == [80, 8, 160, 8]
    _perfect_clear(world)


@pytest.mark.parametrize(
    ("first", "ending", "points", "earns_paper"),
    [
        (PAPER + "shutter", "ED_true", 160, True),
        (PAPER.replace("grey", "blue") + "shutter", "ED_true", 80, True),
        (PAPER + "retouch", "ED_portrait", 0, True),
        (PAPER + "leave", "ED_safe", 20, True),
        (PAPER + "bell", "ED_white", 0, False),
        (PAPER.replace("recipe ", "") + "shutter", "ED_true", 0, False),
    ],
)
def test_paper_claim_across_endings(
    package: PlayPackage, first: str, ending: str, points: int, earns_paper: bool
) -> None:
    world, session = _play(package, first)
    # 即使失败或缺证，也必须证明局内确实拿到了纸，并核对钥匙的实际消耗。
    assert get_item(session.idx, session.state, "IT_copy") == 1
    result = world.history[-1]
    assert result.ending == ending and result.points_earned == points
    if ending != "ED_true":
        assert result.clear_tier is None
    assert result.items_consumed == ["key"]
    assert len(result.items_gained) == int(earns_paper)
    assert [c.slot for c in world.exports_claimed] == (["IT_copy"] if earns_paper else [])
    if points == 160:
        _perfect_clear(world)
    else:
        _no_clear(world)
    # 失败时携带的钥匙会丢失。第二局改走普通入口，同一导出槽不可重复带出。
    again = PAPER.replace("passage unlock recipe inspect", "ticket card rings sample")
    world, session = _play(package, again + "shutter", world)
    assert get_item(session.idx, session.state, "IT_copy") == 1
    _perfect_clear(world)
    assert world.history[-1].points_earned == (16 if points == 160 else 160)
    assert len(world.history[-1].items_gained) == int(not earns_paper)
    copies = [i.instance_id for i in world.profiles[0].inventory if i.item == "CI_copy"]
    assert copies == [i for r in world.history for i in r.items_gained] and len(copies) == 1


@pytest.mark.parametrize("last", ["retouch", "leave"])
def test_safe_escape_can_export_without_inference_points(package: PlayPackage, last: str) -> None:
    route = ZERO.replace("change type shutter", f"coats receipt copy projector type {last}")
    world, session = _play(package, route)
    assert not session.state.seen_knowledge and world.history[-1].points_earned == 0
    assert [i.item for i in world.profiles[0].inventory] == ["CI_copy"]
    assert [c.slot for c in world.exports_claimed] == ["IT_copy"]
    _no_clear(world)


@pytest.mark.parametrize("last", ["retouch", "leave"])
def test_final_wrong_answer_or_bypass_cannot_claim_true_ending(
    frozen: FrozenScenario, last: str
) -> None:
    # 变异终局转移，让错误候选或非候选行动也能直接抵达 ED_true。
    action = next(
        a for s in frozen.scenario.scenes for a in s.actions if a.id == f"AC_type__{last}"
    )
    action.outcomes[0][1].effects[-1] = EndScenario(type="end_scenario", ending="ED_true")
    world, session = _play(_publish(frozen), PAPER + last)
    assert session.state.ended == "ED_true" and get_item(session.idx, session.state, "IT_copy") == 1
    result = world.history[-1]
    assert result.clear_tier == "guess" and result.points_earned == 0
    assert not result.items_gained and not world.exports_claimed
    _no_clear(world)


@pytest.mark.parametrize(
    ("route", "points"),
    [
        (PERFECT, 146),
        (WRONG, 73),
        (PERFECT.replace("order duties", "camera handover duties"), 0),
    ],
)
def test_either_exclusive_entry_proves_the_last_question(
    frozen: FrozenScenario, route: str, points: int
) -> None:
    # 两个入口互斥，各自的第一项调查提供一份独有凭证。跳过调查则两份都没有。
    sc = frozen.scenario
    conclusion = next(c for c in sc.structure.archetype_data.conclusions if c.id == "CN_role")
    conclusion.support_sets.clear()
    material = next(k for k in sc.qualities.knowledge if k.id == "KN_hand")
    for action, token in [("AC_stage__order", "KN_stage"), ("AC_collect__strip", "KN_collect")]:
        sc.qualities.knowledge.append(material.model_copy(update={"id": token}))
        act = next(a for s in sc.scenes for a in s.actions if a.id == action)
        act.outcomes[0][1].effects.insert(0, GrantKnowledge(type="grant_knowledge", k=token))
        conclusion.support_sets.append(["KN_hand", "KN_duties", token])
    package = _publish(frozen)
    world, session = _play(package, route)
    missing = set(package.key_knowledge_ids) - seen_knowledge_set(session.idx, session.state)
    assert missing <= {"KN_stage", "KN_collect"} and len(missing) == (1 if points else 2)
    assert world.history[-1].points_earned == points
    if route == WRONG:
        # 7/8 份关键原件对应 146 分。二刷先按原规则四舍五入至 15，再折半向下取整。
        world, _ = _play(package, route, world)
        assert world.history[-1].points_earned == 7
    if route == PERFECT:
        _perfect_clear(world)
    else:
        _no_clear(world)


@pytest.mark.parametrize("source", ["summary", "same_turn", "next_act"])
def test_summary_or_late_grant_cannot_supply_missing_original(
    frozen: FrozenScenario, source: str
) -> None:
    sc = frozen.scenario
    if source == "summary":
        action, knowledge = "AC_gate__tea", "KN_index"
        route = PERFECT.replace("ticket card rings sample", "tea sew mend inspect")
    elif source == "same_turn":
        action, knowledge = "AC_type__shutter", "KN_hand"
        route = PERFECT.replace("order duties", "camera duties")
    else:
        # KN_cuff 是第二幕传给第三幕的接口变量，换幕后才取得不能倒补前一题。
        action, knowledge = "AC_stage__order", "KN_cuff"
        route = PERFECT.replace("strip sheet", "ruler sheet")
    act = next(a for s in sc.scenes for a in s.actions if a.id == action)
    act.outcomes[0][1].effects.insert(0, GrantKnowledge(type="grant_knowledge", k=knowledge))
    world, session = _play(_publish(frozen), route)
    seen = seen_knowledge_set(session.idx, session.state)
    assert knowledge in seen
    if source == "summary":
        assert not seen.intersection({"KN_holes", "KN_seam"})
    elif source == "same_turn":
        assert session.logs[-1].knowledge_granted == ["KN_hand"]
    else:
        assert session.logs[10].action == "AC_enlarger__right"
        assert "KN_cuff" in session.logs[11].knowledge_granted
    assert "缺证硬蒙" in world.history[-1].reason and world.history[-1].points_earned == 0
    _no_clear(world)


def test_explicit_key_requires_seal_even_on_direct_settlement(frozen, package):
    # 删除承诺并重算公开摘要，正好得到旧投影。显式要求验签时不能降级成功。
    legacy = project_for_play(frozen)
    for route in (WRONG, PAPER + "retouch"):
        with pytest.raises(ScenarioLoadError, match=issues.E_HASH_MISMATCH):
            _play(legacy, route)
        with pytest.raises(ScenarioLoadError, match=issues.E_VERSION_LOCK):
            _play(package, route, legacy=True)
    fresh = _world(with_key=False)
    player = fresh.profiles[0]
    save = new_run(player, package, CAT, CONFIG, run_id="abort", oracle_seed=1, saved_at=NOW)
    fresh.profiles[0] = player.model_copy(update={"active_run": save.run_id})
    with pytest.raises(ScenarioLoadError, match=issues.E_HASH_MISMATCH):
        settle(
            fresh,
            save,
            package,
            CAT,
            CONFIG,
            abandon=True,
            settled_at=NOW,
            heir=None,
            settlement_key=bytes(reversed(KEY)),
        )
    assert fresh.profiles[0].active_run == "abort" and not fresh.history


def test_strict_install_key_rotation_and_downgrade(tmp_path, monkeypatch, frozen):
    location = tmp_path / "private" / "issuer.key"
    monkeypatch.setenv("AIMUD_SETTLEMENT_KEY_FILE", str(location))
    with pytest.raises(ScenarioLoadError, match=issues.E_VERSION_LOCK):
        local_key()
    assert not location.exists()
    key = local_key(create=True)
    assert key == local_key(create=True) == local_key()
    pkg = project_for_play(frozen, settlement_key=key)
    root = tmp_path / "world"
    old = project_for_play(frozen)
    with pytest.raises(ScenarioLoadError, match=issues.E_HASH_MISMATCH):
        Store(root, CAT, CONFIG, [old], settlement_key=key)
    assert not (root / "world.json").exists()
    store = Store(root, CAT, CONFIG, [pkg])
    before = store.world_path.read_bytes()
    with pytest.raises(ScenarioLoadError, match=issues.E_VERSION_LOCK):
        store.upgrade(packages=[old])
    for malformed, code in [(b"short", issues.E_VERSION_LOCK), (KEY, issues.E_HASH_MISMATCH)]:
        location.write_bytes(malformed)
        with pytest.raises(ScenarioLoadError, match=code):
            Store(root, CAT, CONFIG, [pkg])
        assert location.read_bytes() == malformed and store.world_path.read_bytes() == before
    location.write_bytes(key)
    assert Store(root, CAT, CONFIG, [pkg]).world == store.world


def test_recovered_cli_receipt_and_album_after_restart(tmp_path, monkeypatch, capsys, package):
    location = tmp_path / "issuer.key"
    location.write_bytes(KEY)
    monkeypatch.setenv("AIMUD_SETTLEMENT_KEY_FILE", str(location))
    root = tmp_path / "world"
    play = tmp_path / "play.json"
    play.write_bytes(package.model_dump_json().encode())
    store = Store(root, CAT, CONFIG, [package])
    store.commit(store.world.model_copy(update={"profiles": _world(with_key=False).profiles}))
    save = store.start("player", package.play.meta.id, oracle_seed=4, saved_at=NOW)
    session = replay(save, package, CAT, CONFIG)
    for verb in WRONG.split():
        action = f"AC_{session.state.scene[3:]}__{verb}"
        session = store.play_turn("player", action, saved_at=NOW, active_ms=0)
    args = [
        "play",
        str(play),
        "--world",
        str(root),
        "--catalog",
        str(ROOT / "fixtures/catalog/v1.frozen.json"),
        "--require-settlement",
    ]
    # 终局已写入，但尚未结算。错误密钥不能改世界或丢失终局。
    location.write_bytes(bytes(reversed(KEY)))
    assert main(args) == 1
    assert issues.E_HASH_MISMATCH in capsys.readouterr().err
    assert store.run_path(save.run_id).exists()
    location.write_bytes(KEY)
    assert main(args) == 0
    output = capsys.readouterr().out
    for text in ("足证带错补救通关", "50%", "积分 +80", "已恢复并结清"):
        assert text in output
    reopened = Store(root, CAT, CONFIG, [package])
    assert len(reopened.world.history) == 1 and reopened.world.history[0].clear_tier == "recovered"
    _no_clear(reopened.world)
    rows = []
    Hub(reopened, root, output_fn=rows.append).browse("结局图鉴")
    assert "足证带错补救通关" in rows[0] and len(rows) == 2
    assert not any(prefix in output for prefix in ("KN_", "CP_", "AC_", KEY.hex()))
    for path in root.rglob("*"):
        if path.is_file():
            assert KEY not in path.read_bytes() and KEY.hex().encode() not in path.read_bytes()


@pytest.mark.parametrize(
    ("route", "label"), [(PAPER + "retouch", "隐藏"), (PAPER + "leave", "生还"), (ZERO, "尚未解锁")]
)
def test_album_uses_earned_endings_only(package, tmp_path, route, label):
    updated, _ = _play(package, route)
    store = Store(tmp_path, CAT, CONFIG, [package], settlement_key=KEY)
    store.world = updated
    out = []
    Hub(store, tmp_path, output_fn=out.append).browse("结局图鉴")
    assert label in out[0]
    assert not updated.codex
    if updated.exports_claimed:
        with pytest.raises(ValueError, match="带出记录"):
            store.commit(updated.model_copy(update={"exports_claimed": []}))


@pytest.mark.parametrize(
    ("route", "eid", "points"), [(WRONG, "ED_true", 8), (PAPER + "leave", "ED_safe", 2)]
)
def test_repeat_discount_follows_reward_key_after_ending_renamed(
    frozen, package, route, eid, points
):
    import json

    from aimud.contracts.scenario import Scenario
    from aimud.meta.library import check_stable_keys

    previous, _ = _play(package, route)
    assert previous.history[-1].reward_key == eid
    # 更新转移、事件和档案解锁引用，但不改变稳定奖励键。
    raw = frozen.scenario.model_dump_json(by_alias=True)
    doc = json.loads(raw.replace(f'"{eid}"', f'"{eid}_renamed"'))
    next(e for e in doc["endings"] if e["id"] == eid + "_renamed")["meta"]["reward_key"] = eid
    new = _publish(frozen.model_copy(update={"scenario": Scenario.model_validate(doc)}))
    sid = package.play.meta.id
    check_stable_keys({sid: package}, {sid: new})
    again, _ = _play(new, route, previous)
    assert again.history[-1].ending == eid + "_renamed"
    assert again.history[-1].points_earned == points
    _no_clear(again)


def test_legacy_guess_history_does_not_unlock_gallery(tmp_path, frozen):
    pkg = project_for_play(frozen)
    world, _ = _play(pkg, ZERO, legacy=True)
    data = world.model_dump(mode="json")
    del data["history"][0]["clear_tier"]
    store = Store(tmp_path, CAT, CONFIG, [pkg])
    store.world = World.model_validate(data)
    assert store.world.model_dump(mode="json") == data
    output = []
    Hub(store, tmp_path, output_fn=output.append).browse("结局图鉴")
    assert output == ["尚未解锁结局。"]


def test_album_prefers_installed_package_then_best_tier(tmp_path, frozen, package):
    old, _ = _play(project_for_play(frozen), WRONG, legacy=True)
    current, _ = _play(package, WRONG, old)
    store = Store(tmp_path, CAT, CONFIG, [package], settlement_key=KEY)
    rows = []
    hub = Hub(store, tmp_path, output_fn=rows.append)
    store.world = current
    hub.browse("结局图鉴")
    assert len(rows) == 2 and "足证带错补救通关" in rows[0]
    rows.clear()
    perfect, _ = _play(package, PERFECT, current)
    store.world, _ = _play(package, WRONG, perfect)
    hub.browse("结局图鉴")
    assert len(rows) == 2 and "足证完美通关" in rows[0]
