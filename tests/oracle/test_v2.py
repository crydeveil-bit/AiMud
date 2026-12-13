"""C0-v2 §5.3–5.6 整数权重与实例修正金样。"""

from dataclasses import replace
from itertools import product
from random import Random

import pytest

from aimud.contracts.enums import (
    CostClass,
    Direction,
    DispClass,
    Intensity,
    ItemKind,
    ItemTag,
    Outcome,
    Rarity,
    RiskLevel,
)
from aimud.contracts.meta import Catalog, CatalogItem
from aimud.contracts.oracle import (
    ActorProfile,
    ActorState,
    AppliedModifier,
    CheckQuery,
    CheckShift,
    CostDamp,
    CostQuery,
    DispositionQuery,
    DispShift,
    ItemInstance,
    NumericModifier,
)
from aimud.oracle import ReferenceOracle, oracle_factory
from aimud.oracle.contract_tests import check_oracle_contract
from aimud.oracle.reference import _check_weights

S, F, P = Outcome.success, Outcome.failure, Outcome.partial
ACTOR = ActorState(())
SOURCE = "AC_t__t"
CHECK = CheckQuery("RQ_will", RiskLevel.mid, (S, F, P), ACTOR, SOURCE)
COST = CostQuery("CS_x", Intensity.heavy, ACTOR, SOURCE, CostClass.CC_mind, False)
DISP = DispositionQuery(
    "DP_x", Direction.up, Intensity.mid, ACTOR, SOURCE, DispClass.DC_folk, True, False
)
PLUS = CheckShift(tag=CHECK.tag, levels=1)
DAMP = CostDamp(cost_class=COST.cost_class)
BOOST = DispShift(disp_class=DISP.disp_class, levels=1)


def build(
    *slots: tuple[int | None, list[NumericModifier]],
    seed: int = 0,
    band: int = 0,
    prof: int = 1,
    reserved: tuple[int, ...] = (),
) -> ReferenceOracle:
    items = []
    carried = []
    for i, (uses, mods) in enumerate(slots):
        item = CatalogItem(
            id=f"CI_item{i}",
            name="护符",
            description="旧护符",
            tags=[ItemTag.TG_ward],
            kind=ItemKind.passive if uses is None else ItemKind.consumable,
            uses=uses,
            numeric=mods,
            rarity=Rarity.rare,
        )
        items.append(item)
        carried.append(ItemInstance(instance_id=f"i{i}", item=item.id, uses_left=uses))
    proficiency = (1, 1, 1, 1, 1, prof, 1, 1)
    profile = ActorProfile(proficiency, tuple(carried), reserved or (0,) * len(slots), band)
    oracle = oracle_factory(seed, profile, Catalog(version="2.0", items=items))
    assert isinstance(oracle, ReferenceOracle)
    return oracle


@pytest.mark.parametrize(
    ("risk", "lvl", "band", "expected"),
    [
        (RiskLevel.low, 0, 0, (255, 25, 20)),
        (RiskLevel.low, 1, 0, (270, 15, 15)),
        (RiskLevel.extreme, -1, 2, (21, 181, 98)),
    ],
)
def test_examples(risk: RiskLevel, lvl: int, band: int, expected: tuple[int, ...]) -> None:
    q = replace(CHECK, risk=risk)
    assert build(prof=lvl + 1, band=band)._weights(q) == expected


def verify(weights: tuple[int, ...], answers: tuple[Outcome | int, ...], denom: int) -> None:
    support = {a for a, w in zip(answers, weights, strict=True) if w > 0}
    assert support == set(answers)
    assert all(type(w) is int and w * 100 >= 5 * denom for w in weights)
    assert sum(weights) == denom


def test_check_matrix() -> None:
    bases = {"low": 85, "mid": 65, "high": 45, "extreme": 25}
    for risk, allowed, lvl, band in product(
        RiskLevel, [(S,), (S, F), (S, P), (S, F, P)], range(-1, 8), range(3)
    ):
        q = replace(CHECK, risk=risk, allowed=allowed)
        weights = _check_weights(q, lvl, band)
        verify(weights, allowed, 300)
        p = max(5, min(105 - 5 * len(allowed), bases[risk] + 8 * lvl - 5 * band))
        expected = {1: (300,), 2: (3 * p, 300 - 3 * p), 3: (3 * p, 195 - 2 * p, 105 - p)}
        assert weights == expected[len(allowed)]
        # PROF_MAX=4，修正上限 2，合法角色最高 lvl=5；6、7 直接检验同一公式。
        if lvl <= 5:
            o = build(*[(None, [PLUS])] * max(0, lvl - 3), prof=min(4, lvl + 1), band=band)
            assert o._weights(q) == weights
            assert o.distribution(q) == list(zip(allowed, [w / 300 for w in weights], strict=True))


def verify_advance(o: ReferenceOracle, q: CostQuery | DispositionQuery, p: int) -> None:
    weights = o._weights(q)
    verify(weights, (0, 1), 100)
    assert weights == (100 - p, p)
    assert o.distribution(q) == [(0, (100 - p) / 100), (1, p / 100)]


def test_advance_matrix() -> None:
    adv = {"light": 30, "mid": 55, "heavy": 80}
    flags = (False, True)
    for intensity, band, sat in product(Intensity, range(3), flags):
        base = adv[intensity]
        for cc, count in product(CostClass, range(4)):
            q = replace(COST, intensity=intensity, saturated=sat, cost_class=cc)
            o = build(*[(1, [CostDamp(cost_class=cc)])] * count, band=band)
            damp = bool(count and not sat and intensity != Intensity.light)
            verify_advance(o, q, base - 25 * damp + 5 * band)
        for dc, d, b, count in product(DispClass, Direction, flags, range(4)):
            disp = replace(
                DISP, intensity=intensity, saturated=sat, disp_class=dc, direction=d, beneficial=b
            )
            o = build(*[(1, [DispShift(disp_class=dc, levels=1)])] * count, band=band)
            shift = 0 if sat else min(count, 2)
            p = base + (1 if b else -1) * (8 * shift - 5 * band)
            verify_advance(o, disp, max(5, min(95, p)))


def test_passive_first_partial_and_exhaustion() -> None:
    o = build((1, [CheckShift(tag=CHECK.tag, levels=2)]), (None, [PLUS]))
    assert o._weights(CHECK) == (243, 33, 24)
    o.check(CHECK)
    assert o.numeric_state() == (0, None)
    passive = AppliedModifier("i1", 0, "check:AC_t__t", 0, 1, None)
    assert o.applied() == (passive, AppliedModifier("i0", 0, "check:AC_t__t", 0, 1, 0))
    assert o._weights(CHECK) == (219, 49, 32)
    o.check(CHECK)
    assert o.applied() == (passive,)
    assert o.applied() == ()


def test_first_damp_only() -> None:
    o = build((None, [DAMP]), (None, [DAMP]), (1, [DAMP]))
    assert o._weights(COST) == (45, 55)
    o.cost(COST)
    assert o.applied() == (AppliedModifier("i0", 0, "cost:CS_x@AC_t__t", 0, 1, None),)
    assert o.numeric_state() == (None, None, 1)


@pytest.mark.parametrize("reserved", [0, 1])
def test_shared_last_use(reserved: int) -> None:
    o = build((1, [PLUS, DAMP]), reserved=(reserved,))
    assert o.numeric_state() == (1 - reserved,)
    o.cost(COST)
    o.check(CHECK)
    assert o.numeric_state() == (0,)
    expected = (AppliedModifier("i0", 1, "cost:CS_x@AC_t__t", 0, 1, 0),)
    assert o.applied() == (() if reserved else expected)


def test_ineligible_and_no_marginal_gain() -> None:
    o = build((2, [PLUS, DAMP]), (1, [BOOST]), prof=4)
    rng = Random(0)
    assert o.check(replace(CHECK, allowed=(S,))) == S
    assert o._rng.getstate() == rng.getstate()
    o.check(replace(CHECK, risk=RiskLevel.low))
    o.cost(replace(COST, saturated=True))
    o.disposition(replace(DISP, saturated=True))
    o.cost(replace(COST, intensity=Intensity.light))
    for _ in range(4):
        rng.random()
    assert o._rng.getstate() == rng.getstate()
    assert o.numeric_state() == (2, 1)
    o.disposition(DISP)
    assert o.applied() == (AppliedModifier("i1", 0, "disp:DP_x@AC_t__t", 5, 1, 0),)


def test_preview_between_identical_queries() -> None:
    o = build((3, [DAMP, BOOST]), reserved=(1,))
    o.disposition(DISP)
    state = o._rng.getstate()
    for _ in range(3):
        assert o.distribution(COST) == [(0, 0.45), (1, 0.55)]
        assert o.distribution(DISP) == [(0, 0.37), (1, 0.63)]
    assert o.numeric_state() == (1,)
    assert o._rng.getstate() == state
    o.disposition(DISP)
    assert o.numeric_state() == (0,)
    assert o.applied() == tuple(
        AppliedModifier("i0", 1, "disp:DP_x@AC_t__t", i, 1, 1 - i) for i in range(2)
    )
    assert o.distribution(DISP) == [(0, 0.45), (1, 0.55)]


def test_matching_and_disp_cap() -> None:
    o = build((1, [BOOST, PLUS]), (1, [BOOST, DAMP]), (1, [BOOST]))
    o.check(replace(CHECK, tag="RQ_lore"))
    o.cost(replace(COST, cost_class=CostClass.CC_body))
    o.disposition(replace(DISP, disp_class=DispClass.DC_other))
    assert o.applied() == ()
    o.disposition(replace(DISP, beneficial=False))
    assert o.numeric_state() == (0, 0, 1)
    assert o.applied() == tuple(
        AppliedModifier(i, 0, "disp:DP_x@AC_t__t", 0, 1, 0) for i in ("i0", "i1")
    )


def test_sampling_restores_single_use_damp() -> None:
    def factory(seed: int) -> ReferenceOracle:
        return build((1, [DAMP]), seed=seed)

    assert check_oracle_contract(factory, samples=500, tol=0.08) == []
