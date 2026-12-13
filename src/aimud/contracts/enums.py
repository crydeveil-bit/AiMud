"""枚举（C0 第 4 节）。"""

from enum import StrEnum


class RiskLevel(StrEnum):
    low = "low"
    mid = "mid"
    high = "high"
    extreme = "extreme"


class Intensity(StrEnum):
    light = "light"
    mid = "mid"
    heavy = "heavy"


class Direction(StrEnum):
    up = "up"
    down = "down"


class Outcome(StrEnum):
    success = "success"
    failure = "failure"
    partial = "partial"


OUTCOME_ORDER: tuple[Outcome, ...] = (Outcome.success, Outcome.failure, Outcome.partial)
"""结果的规范顺序。"""


class EndingType(StrEnum):
    true_end = "true_end"
    survive = "survive"
    fail = "fail"
    hidden = "hidden"


class SceneKind(StrEnum):
    normal = "normal"
    interrupt = "interrupt"


class EventKind(StrEnum):
    conditional = "conditional"
    tick = "tick"
    tier_cross = "tier_cross"


class TriggerMode(StrEnum):
    once = "once"
    on_edge = "on_edge"


class Repeat(StrEnum):
    once = "once"
    repeatable = "repeatable"


class ActionTag(StrEnum):
    investigate = "investigate"
    move = "move"
    social = "social"
    trade = "trade"
    risk = "risk"
    wait = "wait"


class ScaleTier(StrEnum):
    small = "small"
    medium = "medium"
    acts_test = "acts_test"


class Archetype(StrEnum):
    investigation = "investigation"


class ToneBeat(StrEnum):
    setup = "setup"
    unease = "unease"
    reveal = "reveal"
    collapse = "collapse"
    aftermath = "aftermath"


class CmpOp(StrEnum):
    eq = "eq"
    ne = "ne"
    lt = "lt"
    le = "le"
    gt = "gt"
    ge = "ge"


class Severity(StrEnum):
    error = "error"
    warning = "warning"


class EndingOutcome(StrEnum):
    escaped = "escaped"
    escaped_wounded = "escaped_wounded"
    dead = "dead"
    lost = "lost"


class RewardClass(StrEnum):
    none = "none"
    minor = "minor"
    standard = "standard"
    major = "major"


class Polarity(StrEnum):
    positive_up = "positive_up"
    negative_up = "negative_up"


class Difficulty(StrEnum):
    D1 = "D1"
    D2 = "D2"
    D3 = "D3"
    D4 = "D4"


class Rarity(StrEnum):
    common = "common"
    rare = "rare"
    relic = "relic"


class ItemKind(StrEnum):
    passive = "passive"
    consumable = "consumable"


class CostClass(StrEnum):
    CC_mind = "CC_mind"
    CC_body = "CC_body"
    CC_exposure = "CC_exposure"


class DispClass(StrEnum):
    DC_authority = "DC_authority"
    DC_folk = "DC_folk"
    DC_other = "DC_other"


class ItemTag(StrEnum):
    TG_light = "TG_light"
    TG_ward = "TG_ward"
    TG_lockpick = "TG_lockpick"
    TG_medicine = "TG_medicine"
    TG_record = "TG_record"
    TG_weapon = "TG_weapon"
    TG_key = "TG_key"


SAFE_OUTCOMES = frozenset({EndingOutcome.escaped, EndingOutcome.escaped_wounded})


def is_safe_outcome(outcome: EndingOutcome) -> bool:
    return outcome in SAFE_OUTCOMES
