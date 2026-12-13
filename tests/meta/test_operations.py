"""C0-v2 §8.4、B2。主神空间操作失败时保持输入世界逐字节不变。"""

from collections.abc import Callable

import pytest
from _settlement_cases import CAT, CONFIG, SPEC, item, profile, world

from aimud.contracts.meta import Background, MetaConfig, World
from aimud.meta.operations import create_profile, equip, exchange, heal, train


def rejected(w: World, operation: Callable[[World], World]) -> None:
    before = w.model_dump_json()
    with pytest.raises(ValueError):
        operation(w)
    assert before == w.model_dump_json()


def test_create_background_and_adjusted_allocation() -> None:
    preset = Background(
        id="BG_guide", name="向导", description="引路", proficiency_delta=(1, 1, 1, 1, 0, 0, 0, 0)
    )
    config = MetaConfig(backgrounds=[preset])
    w = world()
    for skills in ((2, 2, 2, 2, 1, 1, 1, 1), SPEC.proficiency):
        spec = SPEC.model_copy(update={"background": preset.id, "proficiency": skills})
        result = create_profile(w, spec, config, hardcore=True)
        p = result.profiles[0]
        assert p.hardcore and p.background == preset.id
        assert p.proficiency == skills and p.proficiency_xp == (0,) * 8
        assert (p.points, p.erosion, p.inventory, p.carry) == (0, 0, [], [])
        assert p.status == "active" and p.active_run is None
        assert w.profiles == []
    assert not create_profile(w, SPEC, CONFIG).profiles[0].hardcore


@pytest.mark.parametrize(
    "bad",
    [
        {"proficiency": (1,) * 8},
        {"proficiency": (4, 2, 1, 1, 1, 1, 1, 1)},
        {"background": "BG_invalid"},
    ],
)
def test_reject_invalid_creation(bad: dict[str, object]) -> None:
    rejected(world(), lambda w: create_profile(w, SPEC.model_copy(update=bad), CONFIG))


def test_reject_duplicate_profile_or_instance() -> None:
    w = world(profile(profile_id=SPEC.profile_id, inventory=[item("a")]), profile(points=30))
    rejected(w, lambda x: create_profile(x, SPEC, CONFIG))
    rejected(w, lambda x: exchange(x, "main", "CI_pass", CAT, CONFIG, instance_id="a"))


@pytest.mark.parametrize(("level", "cost"), [(0, 60), (1, 120), (2, 200), (3, 300)])
def test_train_current_cost_and_reset_selected_xp(level: int, cost: int) -> None:
    w = world(
        profile(points=cost, proficiency=(1, level) + (1,) * 6, proficiency_xp=(2, 1) + (0,) * 6)
    )
    p = train(w, "main", "RQ_stealth", CONFIG).profiles[0]
    assert p.points == 0 and p.proficiency == (1, level + 1) + (1,) * 6
    assert p.proficiency_xp == (2, 0) + (0,) * 6
    assert w.profiles[0].points == cost


def test_train_reject_full_unknown_or_insufficient() -> None:
    rejected(
        world(profile(points=9999, proficiency=(4,) * 8)),
        lambda w: train(w, "main", "RQ_will", CONFIG),
    )
    rejected(world(profile(points=9999)), lambda w: train(w, "main", "RQ_unknown", CONFIG))
    rejected(world(profile(points=119)), lambda w: train(w, "main", "RQ_will", CONFIG))


def test_heal_charges_each_point_at_current_level_or_cap() -> None:
    w = world(profile(erosion=10, points=350))
    p = heal(w, "main", 3, CONFIG).profiles[0]
    assert (p.erosion, p.points) == (7, 0)
    assert (w.profiles[0].erosion, w.profiles[0].points) == (10, 350)


@pytest.mark.parametrize(
    ("erosion", "count", "points"),
    [(10, 3, 349), (0, 1, 100), (2, 3, 999), (1, 0, 999), (1, -1, 999), (1, True, 999)],
)
def test_invalid_heal_is_atomic(erosion: int, count: int, points: int) -> None:
    rejected(
        world(profile(erosion=erosion, points=points)), lambda w: heal(w, "main", count, CONFIG)
    )


def test_exchange_and_equip_in_order() -> None:
    w = world(profile(points=60))
    w = exchange(w, "main", "CI_pass", CAT, CONFIG, instance_id="pass")
    w = exchange(w, "main", "CI_oil", CAT, CONFIG, instance_id="oil")
    p = w.profiles[0]
    assert p.inventory == [item("pass"), item("oil", "CI_oil", 3)] and p.points == 0
    assert p.carry == []
    carry = ["oil", "pass"]
    result = equip(w, "main", carry, CONFIG)
    carry.clear()
    assert result.profiles[0].carry == ["oil", "pass"] and p.carry == []
    assert equip(result, "main", [], CONFIG) == w


@pytest.mark.parametrize(("ci", "points"), [("CI_oil", 49), ("CI_relic", 999), ("CI_ghost", 999)])
def test_exchange_rejection(ci: str, points: int) -> None:
    rejected(
        world(profile(points=points)),
        lambda w: exchange(w, "main", ci, CAT, CONFIG, instance_id="new"),
    )


@pytest.mark.parametrize("carry", [["a", "a"], ["absent"], list("abcd")])
def test_equip_rejects_invalid_slots(carry: list[str]) -> None:
    rejected(
        world(profile(inventory=[item(s) for s in "abcd"])),
        lambda w: equip(w, "main", carry, CONFIG),
    )


@pytest.mark.parametrize("status", ["retired", "locked"])
def test_operations_require_active_idle_character(status: str) -> None:
    lock = {"active_run": "pending"} if status == "locked" else {"status": "retired"}
    w = world(profile(erosion=1, points=1000, **lock), profile(profile_id="free", points=1000))
    rejected(w, lambda x: heal(x, "main", 1, CONFIG))
    rejected(w, lambda x: equip(x, "main", [], CONFIG))
    rejected(w, lambda x: train(x, "main", "RQ_will", CONFIG))
    rejected(w, lambda x: exchange(x, "main", "CI_pass", CAT, CONFIG, instance_id="new"))
    assert train(w, "free", "RQ_will", CONFIG).profiles[0] == w.profiles[0]


def test_version_conflict_and_missing_profile() -> None:
    w = world(profile(points=1000))
    rejected(w, lambda x: train(x, "other", "RQ_will", CONFIG))
    rejected(w, lambda x: train(x, "main", "RQ_will", MetaConfig(version="different")))
    rejected(
        w,
        lambda x: exchange(
            x,
            "main",
            "CI_pass",
            CAT.model_copy(update={"version": "other"}),
            CONFIG,
            instance_id="new",
        ),
    )
