"""契约检查器自身的测试：参考实现通过，故意写坏的实现被抓出。"""

from collections.abc import Callable

from aimud.contracts.enums import Outcome
from aimud.contracts.oracle import CheckQuery, CostQuery, DispositionQuery, OracleAnswer
from aimud.oracle import ReferenceOracle, make_reference_oracle
from aimud.oracle.contract_tests import check_oracle_contract

Q = CheckQuery | CostQuery | DispositionQuery


def test_reference_passes() -> None:
    assert check_oracle_contract(make_reference_oracle) == []


def run(cls: Callable[[int], ReferenceOracle], samples: int = 300) -> list[str]:
    return check_oracle_contract(cls, samples=samples)


class OutOfAllowed(ReferenceOracle):
    def check(self, q: CheckQuery) -> Outcome:
        super().check(q)
        return Outcome.partial if q.allowed == (Outcome.success,) else super().check(q)


class TinyProb(ReferenceOracle):
    def distribution(self, q: Q) -> list[tuple[OracleAnswer, float]]:
        d = super().distribution(q)
        if len(d) == 2:
            return [(d[0][0], 0.01), (d[1][0], 0.99)]
        return d


class ConsumesRandomness(ReferenceOracle):
    def distribution(self, q: Q) -> list[tuple[OracleAnswer, float]]:
        self._rng.random()
        return super().distribution(q)


class CostTwo(ReferenceOracle):
    def cost(self, q: CostQuery) -> int:
        return 2


class Biased(ReferenceOracle):
    def cost(self, q: CostQuery) -> int:
        return 1 if self._rng.random() < 0.99 else 0


class Raises(ReferenceOracle):
    def disposition(self, q: DispositionQuery) -> int:
        raise RuntimeError("boom")


def test_out_of_allowed() -> None:
    v = run(OutOfAllowed)
    assert any("非法答案" in s for s in v)


def test_tiny_prob() -> None:
    assert any("< ε" in s for s in run(TinyProb))


def test_consumes_randomness() -> None:
    assert any("消耗了随机数" in s for s in run(ConsumesRandomness))


def test_cost_two() -> None:
    assert any("cost" in s and "非法答案" in s for s in run(CostTwo))


def test_biased() -> None:
    assert any("经验频率" in s for s in run(Biased, samples=2000))


def test_raises_is_reported() -> None:
    assert any("抛出" in s for s in run(Raises))
