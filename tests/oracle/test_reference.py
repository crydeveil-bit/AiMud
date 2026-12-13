"""参考数值层测试（T-M13 验收 2-5）。"""

import itertools
import math
import random

import pytest

from aimud.contracts.enums import CostClass, Direction, DispClass, Intensity, Outcome, RiskLevel
from aimud.contracts.oracle import ActorState, CheckQuery, CostQuery, DispositionQuery
from aimud.oracle import make_reference_oracle
from aimud.oracle.reference import ADVANCE_P, CHECK_SUCCESS_P, ReferenceOracle

S, F, P = Outcome.success, Outcome.failure, Outcome.partial
ACTOR = ActorState(tiers=())
ACT = "AC_t__t"
SHAPES = [(S, F), (S, P), (S, F, P)]
TABLE_S = {RiskLevel.low: 0.85, RiskLevel.mid: 0.65, RiskLevel.high: 0.45, RiskLevel.extreme: 0.25}
TABLE_ADV = {Intensity.light: 0.30, Intensity.mid: 0.55, Intensity.heavy: 0.80}


def chk(risk: RiskLevel, allowed: tuple[Outcome, ...]) -> CheckQuery:
    return CheckQuery("RQ_will", risk, allowed, ACTOR, ACT)


def cst(i: Intensity) -> CostQuery:
    return CostQuery("CS_x", i, ACTOR, ACT, CostClass.CC_mind, False)


def dsp(i: Intensity, d: Direction = Direction.up) -> DispositionQuery:
    return DispositionQuery("DP_x", d, i, ACTOR, ACT, DispClass.DC_folk, True, False)


def test_tables_literal() -> None:
    assert dict(CHECK_SUCCESS_P) == TABLE_S
    assert dict(ADVANCE_P) == TABLE_ADV


@pytest.mark.parametrize(("risk", "allowed"), list(itertools.product(RiskLevel, SHAPES)))
def test_check_exact(risk: RiskLevel, allowed: tuple[Outcome, ...]) -> None:
    dist = make_reference_oracle(1).distribution(chk(risk, allowed))
    assert [a for a, _ in dist] == list(allowed)
    p = {RiskLevel.low: 85, RiskLevel.mid: 65, RiskLevel.high: 45, RiskLevel.extreme: 25}[risk]
    weights = (3 * p, 195 - 2 * p, 105 - p) if len(allowed) == 3 else (3 * p, 300 - 3 * p)
    assert [prob for _, prob in dist] == [w / 300 for w in weights]


@pytest.mark.parametrize("risk", list(RiskLevel))
def test_check_singleton(risk: RiskLevel) -> None:
    assert make_reference_oracle(1).distribution(chk(risk, (S,))) == [(S, 1.0)]


@pytest.mark.parametrize("inten", list(Intensity))
def test_cost_disp_exact(inten: Intensity) -> None:
    o = make_reference_oracle(1)
    p = TABLE_ADV[inten]
    for q in (cst(inten), dsp(inten, Direction.up), dsp(inten, Direction.down)):
        dist = o.distribution(q)
        assert [a for a, _ in dist] == [0, 1]
        assert abs(dist[0][1] - (1 - p)) <= 1e-12
        assert abs(dist[1][1] - p) <= 1e-12


class Scripted(random.Random):
    """脚本化随机源：按序返回给定值并计数。"""

    def __init__(self, values: list[float] | None = None) -> None:
        super().__init__(0)
        self.values = list(values or [])
        self.calls = 0

    def random(self) -> float:
        self.calls += 1
        return self.values.pop(0) if self.values else 0.5


def with_stub(values: list[float] | None = None) -> tuple[ReferenceOracle, Scripted]:
    o = make_reference_oracle(0)
    stub = Scripted(values)
    o._rng = stub
    return o, stub


def test_rng_consumption_counts() -> None:
    o, stub = with_stub()
    o.distribution(chk(RiskLevel.mid, (S, F, P)))
    o.distribution(cst(Intensity.mid))
    o.distribution(chk(RiskLevel.mid, (S,)))
    assert stub.calls == 0
    o.check(chk(RiskLevel.mid, (S,)))
    assert stub.calls == 0
    o.check(chk(RiskLevel.mid, (S, F)))
    assert stub.calls == 1
    o.check(chk(RiskLevel.high, (S, F, P)))
    assert stub.calls == 2
    o.cost(cst(Intensity.light))
    assert stub.calls == 3
    o.disposition(dsp(Intensity.heavy, Direction.down))
    assert stub.calls == 4


def mixed(n: int) -> list[CheckQuery | CostQuery | DispositionQuery]:
    r = random.Random(7)
    out: list[CheckQuery | CostQuery | DispositionQuery] = []
    for _ in range(n):
        k = r.randrange(3)
        if k == 0:
            out.append(chk(r.choice(list(RiskLevel)), r.choice(SHAPES)))
        elif k == 1:
            out.append(cst(r.choice(list(Intensity))))
        else:
            out.append(dsp(r.choice(list(Intensity)), r.choice(list(Direction))))
    return out


def ask(o: ReferenceOracle, q: CheckQuery | CostQuery | DispositionQuery) -> object:
    if isinstance(q, CheckQuery):
        return o.check(q)
    if isinstance(q, CostQuery):
        return o.cost(q)
    return o.disposition(q)


def test_singleton_insertion_does_not_shift_stream() -> None:
    qs = mixed(200)
    a, b = make_reference_oracle(42), make_reference_oracle(42)
    ra = [ask(a, q) for q in qs]
    rb: list[object] = []
    for i, q in enumerate(qs):
        if i % 3 == 0:
            assert b.check(chk(RiskLevel.extreme, (S,))) == S
        rb.append(ask(b, q))
    assert ra == rb


def test_interval_order_three() -> None:
    ps, boundary = 195 / 300, 260 / 300
    cases = [
        (0.0, S),
        (math.nextafter(ps, 0), S),
        (ps, F),
        (259.5 / 300, F),
        (math.nextafter(boundary, 0), P),  # 双精度乘法后恰为 260
        (boundary, P),
        (0.999999, P),
    ]
    for u, want in cases:
        o, _ = with_stub([u])
        assert o.check(chk(RiskLevel.mid, (S, F, P))) == want, u


@pytest.mark.parametrize("second", [F, P])
def test_interval_order_two(second: Outcome) -> None:
    ps = 135 / 300
    for u, want in [
        (0.0, S),
        (134.5 / 300, S),
        (math.nextafter(ps, 0), second),
        (ps, second),
        (0.999999, second),
    ]:
        o, _ = with_stub([u])
        assert o.check(chk(RiskLevel.high, (S, second))) == want


def test_last_bucket() -> None:
    o, _ = with_stub([math.nextafter(1.0, 0)])
    assert o.check(chk(RiskLevel.low, (S, F, P))) == P


@pytest.mark.parametrize("inten", list(Intensity))
def test_cost_disp_boundary(inten: Intensity) -> None:
    p = TABLE_ADV[inten]
    for u, want in [
        (0.0, 1),
        (p - 0.005, 1),
        (math.nextafter(p, 0), int(inten != Intensity.heavy)),
        (p, 0),
        (0.999999, 0),
    ]:
        o, _ = with_stub([u])
        assert o.cost(cst(inten)) == want
        o, _ = with_stub([u])
        assert o.disposition(dsp(inten)) == want


def test_reproducible_and_seed_sensitive() -> None:
    qs = mixed(1000)
    a, b, c = make_reference_oracle(5), make_reference_oracle(5), make_reference_oracle(6)
    ra = [ask(a, q) for q in qs]
    assert ra == [ask(b, q) for q in qs]
    assert ra != [ask(c, q) for q in qs]


@pytest.mark.parametrize(
    "allowed",
    [(), (F,), (P,), (F, P), (F, S), (P, S), (S, P, F), (S, S), (S, F, F), (F, S, P)],
)
def test_invalid_allowed(allowed: tuple[Outcome, ...]) -> None:
    o = make_reference_oracle(0)
    with pytest.raises(ValueError):
        o.distribution(chk(RiskLevel.mid, allowed))
    with pytest.raises(ValueError):
        o.check(chk(RiskLevel.mid, allowed))
