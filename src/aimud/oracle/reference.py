"""C0-v2 §5：整数权重、实例扣次与可复现抽样。"""

import math
import random
from collections.abc import Mapping

from aimud.contracts.constants import (
    ADV,
    ADVANCE_DENOM,
    BASE,
    CHECK_DENOM,
    EROSION_SHIFT_PCT,
    LEVEL_SHIFT_PCT,
    MAX_CHECK_SHIFT_TOTAL,
    MAX_DISP_SHIFT_TOTAL,
    MAX_TIER_STEP,
    PROB_EPSILON_PCT,
)
from aimud.contracts.enums import OUTCOME_ORDER, Intensity, Outcome, RiskLevel
from aimud.contracts.ids import REQUIREMENT_TAG_IDS
from aimud.contracts.meta import Catalog
from aimud.contracts.oracle import (
    BASELINE_PROFILE,
    ActorProfile,
    AppliedModifier,
    CheckQuery,
    CheckShift,
    CostDamp,
    CostQuery,
    DispositionQuery,
    DispShift,
    ExactOracle,
    NumericModifier,
    OracleAnswer,
)

assert MAX_TIER_STEP == 1
# 保留旧版只读参照表，计算只使用契约整数常量。
CHECK_SUCCESS_P: Mapping[RiskLevel, float] = {r: BASE[r] / 100 for r in RiskLevel}
ADVANCE_P: Mapping[Intensity, float] = {i: ADV[i] / 100 for i in Intensity}
_EMPTY = Catalog(version="2.0", items=[])
_LOWER = {Intensity.heavy: Intensity.mid, Intensity.mid: Intensity.light}
type Query = CheckQuery | CostQuery | DispositionQuery


def _clip(p: int, n: int = 2) -> int:
    return min(max(p, PROB_EPSILON_PCT), 100 - (n - 1) * PROB_EPSILON_PCT)


def _check_pct(q: CheckQuery, lvl: int, band: int) -> int:
    return _clip(BASE[q.risk] + LEVEL_SHIFT_PCT * lvl - EROSION_SHIFT_PCT * band, len(q.allowed))


def _check_weights(q: CheckQuery, lvl: int, band: int) -> tuple[int, ...]:
    allowed = q.allowed
    if Outcome.success not in allowed or allowed != tuple(o for o in OUTCOME_ORDER if o in allowed):
        raise ValueError(f"allowed 必须包含 success、无重复且符合规范顺序：{allowed!r}")
    if len(allowed) == 1:
        return (CHECK_DENOM,)
    p = _check_pct(q, lvl, band)
    if len(allowed) == 2:
        return (3 * p, CHECK_DENOM - 3 * p)
    return (3 * p, 15 + 2 * (90 - p), 15 + (90 - p))


def _advance_pct(q: CostQuery | DispositionQuery, shift: int, band: int) -> int:
    erosion = EROSION_SHIFT_PCT * band
    if isinstance(q, CostQuery):
        intensity = _LOWER[q.intensity] if shift else q.intensity
        return _clip(ADV[intensity] + erosion)
    bonus = LEVEL_SHIFT_PCT * shift - erosion
    return _clip(ADV[q.intensity] + (bonus if q.beneficial else -bonus))


def _delta(q: Query, mod: NumericModifier, shift: int) -> int:
    if isinstance(q, CheckQuery) and isinstance(mod, CheckShift) and q.tag == mod.tag:
        return min(mod.levels, MAX_CHECK_SHIFT_TOTAL - shift)
    if (
        isinstance(q, DispositionQuery)
        and isinstance(mod, DispShift)
        and q.disp_class == mod.disp_class
    ):
        return min(mod.levels, MAX_DISP_SHIFT_TOTAL - shift)
    if isinstance(q, CostQuery) and isinstance(mod, CostDamp) and q.cost_class == mod.cost_class:
        return int(shift == 0 and q.intensity != Intensity.light)
    return 0


def _key(q: Query) -> str:
    if isinstance(q, CheckQuery):
        return f"check:{q.source}"
    prefix = "cost" if isinstance(q, CostQuery) else "disp"
    return f"{prefix}:{q.var}@{q.source}"


class ReferenceOracle:
    def __init__(
        self, seed: int, profile: ActorProfile = BASELINE_PROFILE, catalog: Catalog = _EMPTY
    ) -> None:
        self._rng = random.Random(seed)
        self._profile = profile
        self._left: list[int | None] = []
        self._mods: list[tuple[int, int, NumericModifier]] = []
        self._pending: list[AppliedModifier] = []
        self._ordinal = 0
        for slot, item in enumerate(profile.carried):
            catalog.validate_instance(item)
            left = item.uses_left
            self._left.append(None if left is None else left - profile.reserved[slot])
            for j, mod in enumerate(catalog.lookup(item.item).numeric):
                self._mods.append((slot, j, mod))
        # 稳定排序保留组内槽位、修正下标顺序。
        self._mods.sort(key=lambda entry: self._left[entry[0]] is not None)

    def numeric_state(self) -> tuple[int | None, ...]:
        return tuple(self._left)

    def applied(self) -> tuple[AppliedModifier, ...]:
        records = tuple(self._pending)
        self._pending.clear()
        self._ordinal = 0
        return records

    def _weights(self, q: Query, *, commit: bool = False) -> tuple[int, ...]:
        band = self._profile.erosion_band
        lvl = 0
        if isinstance(q, CheckQuery):
            lvl = self._profile.proficiency[REQUIREMENT_TAG_IDS.index(q.tag)] - 1

        def pct(shift: int) -> int:
            if isinstance(q, CheckQuery):
                return _check_pct(q, lvl + shift, band)
            return _advance_pct(q, shift, band)

        left = self._left.copy()
        records = []
        shift = 0
        eligible = len(q.allowed) > 1 if isinstance(q, CheckQuery) else not q.saturated
        if eligible:
            for slot, j, mod in self._mods:
                uses = left[slot]
                if uses == 0:
                    continue
                delta = _delta(q, mod, shift)
                if not delta or pct(shift + delta) == pct(shift):
                    continue
                shift += delta
                if uses is not None:
                    left[slot] = uses - 1
                if commit:
                    records.append(
                        AppliedModifier(
                            self._profile.carried[slot].instance_id,
                            j,
                            _key(q),
                            self._ordinal,
                            delta,
                            left[slot],
                        )
                    )

        weights: tuple[int, ...]
        if isinstance(q, CheckQuery):
            weights = _check_weights(q, lvl + shift, band)
        else:
            p = pct(shift)
            weights = (ADVANCE_DENOM - p, p)
        if commit:
            self._left = left
            self._pending.extend(records)
            self._ordinal += 1
        return weights

    def distribution(self, q: Query) -> list[tuple[OracleAnswer, float]]:
        weights = self._weights(q)
        answers: tuple[OracleAnswer, ...] = q.allowed if isinstance(q, CheckQuery) else (0, 1)
        denom = CHECK_DENOM if isinstance(q, CheckQuery) else ADVANCE_DENOM
        return [(a, w / denom) for a, w in zip(answers, weights, strict=True)]

    def check(self, q: CheckQuery) -> Outcome:
        weights = self._weights(q, commit=True)
        if len(weights) == 1:
            return q.allowed[0]
        u = math.floor(self._rng.random() * CHECK_DENOM)
        cumulative = 0
        for answer, weight in zip(q.allowed, weights, strict=True):
            cumulative += weight
            if u < cumulative:
                return answer
        raise AssertionError("检定权重未覆盖抽样区间")

    def _advance(self, q: CostQuery | DispositionQuery) -> int:
        p = self._weights(q, commit=True)[1]
        return int(math.floor(self._rng.random() * ADVANCE_DENOM) < p)

    def cost(self, q: CostQuery) -> int:
        return self._advance(q)

    def disposition(self, q: DispositionQuery) -> int:
        return self._advance(q)


def oracle_factory(seed: int, profile: ActorProfile, catalog: Catalog) -> ExactOracle:
    return ReferenceOracle(seed, profile, catalog)


def make_reference_oracle(seed: int) -> ReferenceOracle:
    return ReferenceOracle(seed)
