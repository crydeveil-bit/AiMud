"""逐步重放真实动作验证 §8.4 的收益、消耗、侵蚀与继承。"""

from random import Random

import pytest
from _settlement_cases import (
    CAT,
    CONFIG,
    NOW,
    PKG,
    SPEC,
    D,
    add,
    end,
    finish,
    grant,
    item,
    package,
    play,
    profile,
    world,
)

from aimud.contracts.enums import EndingOutcome
from aimud.contracts.freeze import ScenarioLoadError
from aimud.contracts.hashing import stable_hash
from aimud.contracts.issues import E_REPLAY_DIVERGED, E_VERSION_LOCK
from aimud.contracts.meta import rating
from aimud.meta.settlement import HeirRequired, settle, settle_missing
from aimud.runtime.replay import make_run_id


@pytest.mark.parametrize(
    ("ending", "earned", "erosion", "outcome"),
    [
        ("truth", 43, -1, EndingOutcome.escaped),
        ("survive", 9, -1, EndingOutcome.escaped),
        ("secret", 43, -1, EndingOutcome.escaped),
        ("injured", 9, 1, EndingOutcome.escaped_wounded),
        ("fail", 0, 3, EndingOutcome.dead),
        ("dead", 0, 3, EndingOutcome.dead),
        ("lost", 0, 3, EndingOutcome.lost),
    ],
)
def test_reward_table_with_contribution(
    ending: str, earned: int, erosion: int, outcome: EndingOutcome
) -> None:
    w = world(profile(erosion=2))
    updated, row = finish(w, "clue", ending)
    assert row.outcome == outcome and row.points_delta == row.points_earned == earned
    assert updated.profiles[0].points == earned
    assert row.erosion_delta == erosion and updated.profiles[0].erosion == 2 + erosion
    assert (
        bool(row.xp_gained)
        == bool(updated.xp_claimed)
        == bool(updated.first_clears)
        == bool(earned)
    )
    assert bool(updated.main_arc) == bool(updated.codex) == (ending == "truth")
    assert bool(updated.rest_claimed) == (erosion < 0)
    assert updated.profiles[0].active_run is None and updated.history == [row]
    assert w == world(profile(erosion=2))


@pytest.mark.parametrize("outcome", ["survive", "secret", "injured"])
def test_zero_contribution_safe_endings_do_not_claim_rewards(outcome: str) -> None:
    w, row = finish(world(profile(erosion=2)), outcome)
    assert row.points_earned == row.points_delta == 0
    assert not w.first_clears and not w.xp_claimed and not w.rest_claimed
    assert not w.codex and not w.main_arc and not w.relics_claimed


@pytest.mark.parametrize("ending", ["ED_survive_dawn", "ED_secret"])
@pytest.mark.parametrize("source", ["action", "event"])
def test_final_step_knowledge_excluded_for_survival_only(ending: str, source: str) -> None:
    def edit(d: D) -> None:
        effects = [grant("KN_well_rope"), end(ending)]
        if source == "action":
            add(d, "last", *effects)
        else:
            ev = next(e for e in d["events"] if e["id"] == "EV_lamp_flicker")
            ev["effects"] = effects
            add(d, "last", dict(type="set_flag", var="FL_lamp_lit", value=True))

    pkg = package(edit)
    w, row = finish(world(profile()), "last", pkg=pkg)
    assert not w.first_clears and row.points_earned == 0
    # 前一回合获得的 1/3 才能计入，最后新增的井绳不提高积分。
    w, row = finish(world(profile()), "clue", "last", pkg=pkg)
    assert w.first_clears and row.points_earned == (9 if ending == "ED_survive_dawn" else 43)


def test_true_end_counts_final_knowledge_and_rewards_even_without_keys() -> None:
    pkg = package(lambda d: add(d, "last", grant(), end("ED_true_name")))
    _, row = finish(world(profile()), "last", pkg=pkg)
    assert row.points_earned == 43
    w, row = finish(world(profile(erosion=1)), "truth")
    assert row.points_earned == 24 and row.erosion_delta == 0 and not w.rest_claimed
    assert len(w.first_clears) == len(w.codex) == w.main_arc == 1
    w, row = finish(w, "truth", run_id="second")
    assert row.points_earned == 2 and w.main_arc == 1


def test_first_clear_xp_and_codex_are_world_wide_and_upgrade_stable() -> None:
    def edit(d: D) -> None:
        d["codex_entries"][0]["text"] = "修订版"
        d["codex_entries"].append({**d["codex_entries"][0], "id": "CX_second"})
        # 行为 ID 改动但保留 xp_key。
        add(d, "new_clue", grant(), tag="RQ_perception", xp_key="board")
        scene = d["scenes"][0]
        scene["actions"] = [a for a in scene["actions"] if a["id"] != "AC_platform__clue"]

    w = world(profile(), profile(profile_id="other"))
    w, row = finish(w, "clue", "truth")
    assert row.points_earned == 43 and row.xp_gained == {"RQ_perception": 1}
    w, row = finish(w, "new_clue", "truth", run_id="r2", pid="other", pkg=package(edit))
    assert row.points_earned == 4 and not row.xp_gained
    assert len(w.first_clears) == len(w.xp_claimed) == w.main_arc == 1
    assert w.main_arc_scenarios == ["micro_f1"]
    assert [c.text for c in w.codex] == ["第一版", "修订版"]


def test_cap_and_idempotence_even_after_another_commit() -> None:
    w, save = play(world(profile(points=10**9 - 1)), "truth")
    before = w.model_dump_json()
    result, row = settle(w, save, PKG, CAT, CONFIG, abandon=False, settled_at=NOW, heir=None)
    assert row.points_earned == 24 and row.points_delta == 1 and result.profiles[0].points == 10**9
    assert w.model_dump_json() == before
    newer, _ = finish(result, "truth", run_id="r2")
    same, again = settle(newer, save, PKG, CAT, CONFIG, abandon=True, settled_at=NOW, heir=None)
    assert same is newer and again is newer.history[0] and again == row


def _xp_cases(d: D) -> None:
    for i, key in enumerate(("KN_missing_count", "KN_well_rope", "KN_platform__wet_soles"), 1):
        add(d, f"bonus{i}", grant(key), tag="RQ_perception")


def test_xp_limit_and_next_run_claims_skipped_key() -> None:
    pkg = package(_xp_cases)
    p = profile(proficiency_xp=(4,) + (0,) * 7)
    w, row = finish(world(p), "clue", "bonus1", "bonus2", "bonus3", "truth", pkg=pkg)
    assert row.xp_gained == {"RQ_perception": 3}
    assert w.profiles[0].proficiency[0] == 2 and w.profiles[0].proficiency_xp[0] == 2
    assert {a.xp_key for a in w.xp_claimed} == {
        "board",
        "AC_platform__bonus1",
        "AC_platform__bonus2",
    }
    w, row = finish(w, "bonus3", "truth", pkg=pkg, run_id="r2")
    assert row.xp_gained == {"RQ_perception": 1} and len(w.xp_claimed) == 4


def test_level_up_to_max_prevents_further_claims() -> None:
    p = profile(proficiency=(3,) + (1,) * 7, proficiency_xp=(11,) + (0,) * 7)
    w, row = finish(world(p), "clue", "bonus1", "truth", pkg=package(_xp_cases))
    assert row.xp_gained == {"RQ_perception": 1} and len(w.xp_claimed) == 1
    assert w.profiles[0].proficiency[0] == 4 and w.profiles[0].proficiency_xp[0] == 0


@pytest.mark.parametrize("action", ["event_only", "failed", "repeated"])
def test_only_new_successful_action_knowledge_grants_xp(action: str) -> None:
    def edit(d: D) -> None:
        ev = next(e for e in d["events"] if e["id"] == "EV_lamp_flicker")
        ev["effects"] = [grant("KN_well_rope")]
        add(d, "event_only", dict(type="set_flag", var="FL_lamp_lit", value=True), tag="RQ_stealth")
        add(d, "failed", grant("KN_well_rope"), tag="RQ_stealth", allow_failure=True)
        add(d, "repeated", grant(), tag="RQ_stealth")

    w, row = finish(world(profile()), "clue", action, "truth", pkg=package(edit))
    assert row.xp_gained == {"RQ_perception": 1}
    assert [a.xp_key for a in w.xp_claimed] == ["board"]


def _exports(d: D) -> None:
    items = d["qualities"]["items"]
    effects = []
    for k, ci in (("IT_ticket", "CI_pass"), ("IT_oil", "CI_oil"), ("IT_relic", "CI_relic")):
        items.append({**items[0], "id": k, "exportable": ci, "max": 2})
        effects.append(dict(type="give_item", var=k, count=2))
    add(d, "goods", *effects)


@pytest.mark.parametrize(
    ("action", "count"), [("truth", 5), ("secret", 5), ("survive", 2), ("lost", 0), ("dead", 0)]
)
def test_export_rarity_ids_and_relic_claim(action: str, count: int) -> None:
    pkg = package(_exports)
    w, row = finish(world(profile()), "clue", "goods", action, pkg=pkg)
    expected = [
        f"{stable_hash('r', 'export', k, i):x}"
        for k, n in (("IT_ticket", 2), ("IT_oil", 2), ("IT_relic", 1))
        for i in range(n)
    ][:count]
    assert row.items_gained == expected == [i.instance_id for i in w.profiles[0].inventory]
    assert not w.profiles[0].carry
    assert [i.uses_left for i in w.profiles[0].inventory] == [None, None, 3, 3, None][:count]
    w, row = finish(w, "clue", "goods", action, pkg=pkg, run_id="r2")
    assert len(row.items_gained) == min(count, 4)
    assert len(w.relics_claimed) == int(count == 5)


def test_cross_act_export_bank_and_final_inventory_survive_projection() -> None:
    def edit(d: D) -> None:
        _exports(d)
        items = d["qualities"]["items"]
        items.append({**items[0], "id": "IT_next", "act": "AT_next", "exportable": "CI_pass"})
        first = d["structure"]["acts"][0]
        d["structure"]["acts"].append(
            {
                **first,
                "id": "AT_next",
                "order": 1,
                "entry_scenes": ["SC_next"],
                "clock": {
                    "ticks": [
                        dict(tick=i, events=["EV_last"] if i == 4 else []) for i in range(1, 5)
                    ]
                },
            }
        )
        ev = next(e for e in d["events"] if e["id"] == "EV_tick_last_train")
        d["events"].append({**ev, "id": "EV_last"})
        d["scenes"].append({**d["scenes"][0], "id": "SC_next", "act": "AT_next", "actions": []})
        add(d, "next", dict(type="advance_act", act="AT_next", entry="SC_next"))
        add(
            d,
            "exit",
            dict(type="give_item", var="IT_next", count=1),
            end("ED_survive_dawn"),
            scene="next",
        )

    w, row = finish(world(profile()), "clue", "goods", "next", "AC_next__exit", pkg=package(edit))
    assert len(row.items_gained) == 3 and row.points_earned == 9
    assert all(i.item == "CI_pass" for i in w.profiles[0].inventory)


def test_safe_hidden_without_contribution_cannot_export() -> None:
    w, row = finish(world(profile()), "goods", "secret", pkg=package(_exports))
    assert not row.items_gained and not w.relics_claimed and not w.first_clears


def _hook(d: D, consume: bool = True) -> None:
    items = d["qualities"]["items"]
    items.append({**items[0], "id": "IT_gate"})
    d["structure"]["entry_hooks"] = [
        dict(id="HK_key", requires_tag="TG_light", grants_item="IT_gate", consume_on_use=consume)
    ]
    add(d, "spend", dict(type="take_item", var="IT_gate", count=1))


@pytest.mark.parametrize(
    ("consume", "spent", "left"), [(False, True, 2), (True, False, 2), (True, True, 1)]
)
def test_hook_reservation_and_numeric_spending(consume: bool, spent: bool, left: int) -> None:
    p = profile(inventory=[item("p"), item("oil", "CI_oil", 3)], carry=["p", "oil"])
    pkg = package(lambda d: _hook(d, consume))
    actions = ["cost"] + (["spend"] if spent else []) + ["truth"]
    result, row = finish(world(p), *actions, pkg=pkg)
    assert result.profiles[0].inventory == [item("p"), item("oil", "CI_oil", left)]
    assert row.items_consumed == ["oil"]


def test_depleted_instance_removed_before_deterministic_loss_and_passive_never_consumed() -> None:
    p = profile(
        inventory=[item("pass"), item("oil", "CI_oil", 1), item("stone", "CI_relic")],
        carry=["pass", "oil", "stone"],
    )
    w, row = finish(world(p), "spend", "fail", pkg=package(_hook))
    assert row.items_consumed == ["oil"] and row.items_lost == ["pass"]
    assert w.profiles[0].inventory == [item("stone", "CI_relic")]
    assert w.profiles[0].carry == ["stone"]
    p = profile(inventory=[item("pass")], carry=["pass"])
    w, row = finish(world(p), "spend", "truth", pkg=package(_hook))
    assert w.profiles[0].inventory == p.inventory and not row.items_consumed


@pytest.mark.parametrize("abandon", [False, True])
def test_loss_uses_slot_order_after_consumption_only(abandon: bool) -> None:
    p = profile(inventory=[item(k) for k in "abcd"], carry=["c", "b", "a"])
    w, row = finish(world(p), "clue" if abandon else "fail", abandon=abandon)
    expected = Random(stable_hash("r", "loss")).choice(["c", "b", "a"])
    assert row.items_lost == [expected]
    assert expected not in w.profiles[0].carry
    assert "d" in {i.instance_id for i in w.profiles[0].inventory}
    assert not row.points_earned and not w.xp_claimed
    assert row.ending == ("ABANDON" if abandon else "ED_fail_drowned")


def test_lost_save_rolls_up_from_world_without_consuming_charges() -> None:
    p = profile(inventory=[item("pass"), item("oil", "CI_oil", 3)], carry=["pass", "oil"])
    locked, _ = play(world(p), "cost", run_id=make_run_id(PKG))
    w, row = settle_missing(locked, "main", CAT, CONFIG, settled_at=NOW, heir=None)
    assert row.ending == "ABANDON" and row.reason == "局存档缺失"
    assert row.erosion_delta == 3 and row.outcome == EndingOutcome.lost
    assert row.scenario_id == PKG.play.meta.id and row.package_sha256 == PKG.sha256
    assert not row.items_consumed and len(row.items_lost) == 1
    assert w.profiles[0].inventory == [
        i for i in p.inventory if i.instance_id not in row.items_lost
    ]
    assert w.profiles[0].active_run is None


def test_rest_only_once_and_only_when_helpful() -> None:
    w, row = finish(world(profile()), "clue", "truth")
    assert row.erosion_delta == 0 and not w.rest_claimed
    w, row = finish(w, "fail", run_id="r2")
    assert row.erosion_delta == 3
    w, row = finish(w, "clue", "truth", run_id="r3")
    assert row.erosion_delta == -1 and w.rest_claimed == ["micro_f1"]
    w, row = finish(w, "clue", "survive", run_id="r4")
    assert row.erosion_delta == 0 and w.profiles[0].erosion == 2


def test_rest_uses_rating_before_experience() -> None:
    p = profile(erosion=2, proficiency=(1, 2, 2, 2, 1, 1, 1, 1), proficiency_xp=(4,) + (0,) * 7)
    w, row = finish(world(p), "clue", "truth")
    assert rating(p) == 1 and rating(w.profiles[0]) == 2
    assert row.erosion_delta == -1 and w.rest_claimed
    w, row = finish(world(profile(erosion=2, proficiency=(3,) * 8)), "clue", "truth")
    assert row.erosion_delta == 0 and not w.rest_claimed


@pytest.mark.parametrize(
    ("entry", "initial", "change"), [(None, 5, 1), ("erosion", 5, 1), ("erosion", 7, 0)]
)
def test_erosion_counts_only_new_tiers(entry: str | None, initial: int, change: int) -> None:
    pkg = package(
        lambda d: d["qualities"]["tiered"][0].update(meta_binding="erosion", entry_binding=entry)
    )
    w, row = finish(world(profile(erosion=initial)), "cost", "truth", pkg=pkg)
    assert row.erosion_delta == change
    assert w.profiles[0].erosion == initial + change


def test_erosion_clamp_before_relief_comparison_and_non_hardcore_stays_active() -> None:
    pkg = package(lambda d: d["qualities"]["tiered"][0].update(meta_binding="erosion"))
    w, row = finish(world(profile(erosion=9)), "fail", pkg=pkg)
    assert row.erosion_delta == 1 and w.profiles[0].status == "active"
    w, row = finish(w, "cost", "clue", "truth", pkg=pkg, run_id="r2")
    assert not w.rest_claimed and row.erosion_delta == 0 and w.profiles[0].erosion == 10


def test_hardcore_loss_then_retire_and_transfer_relic_once() -> None:
    relic = item("stone", "CI_relic")
    p = profile(
        hardcore=True,
        erosion=8,
        points=103,
        inventory=[relic, item("a"), item("b")],
        carry=["a", "stone"],
    )
    w, save = play(world(p), "fail")
    before = w.model_dump_json()
    with pytest.raises(HeirRequired):
        settle(w, save, PKG, CAT, CONFIG, abandon=False, settled_at=NOW, heir=None)
    invalid: list[D] = [dict(profile_id="main"), dict(proficiency=(1,) * 8)]
    for bad in invalid:
        with pytest.raises(ValueError):
            settle(
                w,
                save,
                PKG,
                CAT,
                CONFIG,
                abandon=False,
                settled_at=NOW,
                heir=SPEC.model_copy(update=bad),
            )
    updated, row = settle(w, save, PKG, CAT, CONFIG, abandon=False, settled_at=NOW, heir=SPEC)
    assert w.model_dump_json() == before
    assert row.erosion_delta == 2 and row.items_lost == ["a"]
    assert row.items_destroyed == ["b"] and row.items_transferred == ["stone"]
    old, heir = updated.profiles
    assert old.status == "retired" and old.active_run is None
    assert not old.inventory and not old.carry
    assert heir.profile_id == SPEC.profile_id and heir.hardcore and heir.status == "active"
    assert heir.points == 41 and heir.erosion == 0 and heir.inventory == [relic] and not heir.carry
    assert heir.proficiency == SPEC.proficiency and heir.proficiency_xp == (0,) * 8
    assert settle(updated, save, PKG, CAT, CONFIG, abandon=False, settled_at=NOW, heir=None) == (
        updated,
        row,
    )


def test_hardcore_includes_newly_earned_relic_and_points_before_transfer() -> None:
    w, row = finish(
        world(profile(hardcore=True, erosion=9, points=103)),
        "clue",
        "goods",
        "injured",
        pkg=package(_exports),
        heir=SPEC,
    )
    old, heir = w.profiles
    assert row.points_earned == 9 and heir.points == (103 + 9) * 40 // 100
    assert old.status == "retired" and not old.inventory
    assert row.items_transferred == [row.items_gained[-1]]
    assert row.items_destroyed == row.items_gained[:-1]
    assert heir.inventory == [item(row.items_gained[-1], "CI_relic")]
    assert len(w.xp_claimed) == len(w.relics_claimed) == len(w.first_clears) == len(w.history) == 1


@pytest.mark.parametrize(("action", "abandon"), [("clue", False), ("truth", True)])
def test_abandon_only_before_ending(action: str, abandon: bool) -> None:
    w, save = play(world(profile()), action)
    with pytest.raises(ValueError):
        settle(w, save, PKG, CAT, CONFIG, abandon=abandon, settled_at=NOW, heir=None)
    assert w.profiles[0].active_run == save.run_id and not w.history


@pytest.mark.parametrize(
    "change", [dict(active_run="someone"), dict(active_run=None), dict(points=1)]
)
def test_lock_and_snapshot_must_match(change: D) -> None:
    w, save = play(world(profile()), "truth")
    w = world(w.profiles[0].model_copy(update=change))
    before = w.model_dump_json()
    with pytest.raises(ValueError):
        settle(w, save, PKG, CAT, CONFIG, abandon=False, settled_at=NOW, heir=None)
    assert w.model_dump_json() == before


@pytest.mark.parametrize("change", [dict(settled_at="2026-12-14T00:00:00Z"), dict(heir=SPEC)])
def test_reject_different_persisted_settlement_parameters(change: D) -> None:
    w, save = play(world(profile()), "truth")
    with pytest.raises(ValueError):
        settle(
            w,
            save.model_copy(update=change),
            PKG,
            CAT,
            CONFIG,
            abandon=False,
            settled_at=NOW,
            heir=None,
        )


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (dict(checkpoint_sha256="0" * 64), E_REPLAY_DIVERGED),
        (dict(numeric_state=[0]), E_REPLAY_DIVERGED),
        (dict(package_sha256="0" * 64), E_VERSION_LOCK),
        (dict(contracts_version="other"), E_VERSION_LOCK),
    ],
)
def test_validate_replay_even_for_abandon(change: D, error: str) -> None:
    p = profile(inventory=[item("oil", "CI_oil", 3)], carry=["oil"])
    w, save = play(world(p), "cost")
    before = w.model_dump_json()
    with pytest.raises(ScenarioLoadError) as exc:
        settle(
            w,
            save.model_copy(update=change),
            PKG,
            CAT,
            CONFIG,
            abandon=True,
            settled_at=NOW,
            heir=None,
        )
    assert exc.value.code == error
    assert w.model_dump_json() == before
