"""参考数值层实现（C0 第 13.4 节，概率表属于契约，不得改动）。"""

import random
from collections.abc import Mapping

from aimud.contracts.constants import EPSILON, MAX_TIER_STEP
from aimud.contracts.enums import OUTCOME_ORDER, Intensity, Outcome, RiskLevel
from aimud.contracts.oracle import (
    CheckQuery,
    CostQuery,
    DispositionQuery,
    ExactOracle,
    OracleAnswer,
)

# 13.4 的表只定义"推进 1 档"的概率；若 MAX_TIER_STEP 变化，本实现必须同步修改。
assert MAX_TIER_STEP == 1, "ADVANCE_P 仅定义一步推进，MAX_TIER_STEP 必须为 1"

CHECK_SUCCESS_P: Mapping[RiskLevel, float] = {
    RiskLevel.low: 0.85,
    RiskLevel.mid: 0.65,
    RiskLevel.high: 0.45,
    RiskLevel.extreme: 0.25,
}

ADVANCE_P: Mapping[Intensity, float] = {
    Intensity.light: 0.30,
    Intensity.mid: 0.55,
    Intensity.heavy: 0.80,
}


def _clip(p: float) -> float:
    return min(max(p, EPSILON), 1.0 - EPSILON)


def _validate_allowed(allowed: tuple[Outcome, ...]) -> None:
    """allowed 必须非空、含 success、无重复、符合规范顺序（场景 V1 规则保证）。"""
    if not allowed or Outcome.success not in allowed:
        raise ValueError(f"allowed 必须非空且包含 success：{allowed!r}")
    if len(set(allowed)) != len(allowed):
        raise ValueError(f"allowed 含重复项：{allowed!r}")
    expected = tuple(o for o in OUTCOME_ORDER if o in allowed)
    if allowed != expected:
        raise ValueError(f"allowed 不符合规范顺序 success, failure, partial：{allowed!r}")


class ReferenceOracle:
    """参考数值层。actor 参数在 MVP 中被忽略（预留）。"""

    def __init__(self, seed: int) -> None:
        self._rng = random.Random(seed)

    def distribution(
        self, q: CheckQuery | CostQuery | DispositionQuery
    ) -> list[tuple[OracleAnswer, float]]:
        """纯函数：不触碰随机源。check/cost/disposition 共用，保证抽样与分布一致。"""
        if isinstance(q, CheckQuery):
            return self._check_distribution(q)
        p = _clip(ADVANCE_P[q.intensity])  # direction 由解释器施加，不影响概率
        return [(0, 1.0 - p), (1, p)]

    @staticmethod
    def _check_distribution(q: CheckQuery) -> list[tuple[OracleAnswer, float]]:
        allowed = q.allowed
        _validate_allowed(allowed)
        if len(allowed) == 1:
            return [(allowed[0], 1.0)]
        p_s = CHECK_SUCCESS_P[q.risk]
        rest = 1.0 - p_s
        if Outcome.failure in allowed and Outcome.partial in allowed:
            raw = {Outcome.success: p_s, Outcome.failure: rest * 2 / 3, Outcome.partial: rest / 3}
        else:
            other = allowed[1]
            raw = {Outcome.success: p_s, other: rest}
        clipped = [_clip(raw[o]) for o in allowed]
        total = sum(clipped)
        return [(o, p / total) for o, p in zip(allowed, clipped, strict=True)]

    def check(self, q: CheckQuery) -> Outcome:
        dist = self.distribution(q)
        if len(dist) == 1:
            only = dist[0][0]
            assert isinstance(only, Outcome)
            return only  # |allowed| = 1：不消耗随机数
        u = self._rng.random()
        cumulative = 0.0
        for answer, p in dist:
            cumulative += p
            if u < cumulative:
                assert isinstance(answer, Outcome)
                return answer
        last = dist[-1][0]  # 浮点误差兜底
        assert isinstance(last, Outcome)
        return last

    def _advance(self, q: CostQuery | DispositionQuery) -> int:
        p = self.distribution(q)[1][1]
        u = self._rng.random()  # 无论档位是否饱和，恰好消耗一次
        return 1 if u < p else 0

    def cost(self, q: CostQuery) -> int:
        return self._advance(q)

    def disposition(self, q: DispositionQuery) -> int:
        return self._advance(q)


def make_reference_oracle(seed: int) -> ReferenceOracle:
    """oracle_factory（M3 / M11 使用）。"""
    return ReferenceOracle(seed)


_protocol_check: type[ExactOracle] = ReferenceOracle
