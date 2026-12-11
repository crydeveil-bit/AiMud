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


NON_FAILURE_ENDING_TYPES: frozenset[EndingType] = frozenset(
    {EndingType.true_end, EndingType.survive, EndingType.hidden}
)
"""非失败结局类型。"""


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
    large = "large"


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
