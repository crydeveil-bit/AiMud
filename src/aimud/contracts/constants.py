"""全局常量与共享基类（C0 第 1、2 节）。"""

from typing import Annotated, Any, TypeVar

import rfc8785
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StrictFloat,
    StrictInt,
    ValidationInfo,
    WrapSerializer,
)
from pydantic_core import to_jsonable_python

CONTRACTS_VERSION = "2.0.0"
SCHEMA_VERSION = "2.0"

SEED_MAX = (1 << 53) - 1
PROF_MAX = 4
E_MAX = 10
CARRY_SLOTS = 3
MAX_CHECK_SHIFT_TOTAL = 2
MAX_DISP_SHIFT_TOTAL = 2
PROB_EPSILON_PCT = 5
CHECK_DENOM = 300
ADVANCE_DENOM = 100
LEVEL_SHIFT_PCT = 8
EROSION_SHIFT_PCT = 5
CHECK_SUCCESS_PCT = {"low": 85, "mid": 65, "high": 45, "extreme": 25}
ADVANCE_PCT = {"light": 30, "mid": 55, "heavy": 80}
BASE = CHECK_SUCCESS_PCT
ADV = ADVANCE_PCT
EPSILON = 0.05
MAX_TIER_STEP = 1
MAX_CASCADE_DEPTH = 3
DOOM_TURN_LIMIT = 3
MAX_TIERS = 5
ID_MAX_LEN = 64

SafeInt = Annotated[StrictInt, Field(ge=-SEED_MAX, le=SEED_MAX)]
NonNegInt = Annotated[StrictInt, Field(ge=0, le=SEED_MAX)]
PositiveInt = Annotated[StrictInt, Field(ge=1, le=SEED_MAX)]
"""非负整数（C0 第 1 节：整数一律非负，除非另行注明）。"""


class ContractModel(BaseModel):
    """所有 I/O 模型的基类：冻结、禁止多余字段。"""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


T = TypeVar("T")


def _ordered[T](values: list[T]) -> list[T]:
    keyed = [(rfc8785.dumps(to_jsonable_python(v)), v) for v in values]
    if len({key for key, _ in keyed}) != len(values):
        raise ValueError("无序集合含重复元素")
    return [v for _, v in sorted(keyed, key=lambda pair: pair[0])]


def _dump_set(values: Any, handler: Any) -> Any:
    return handler(_ordered(list(values)))


# 仅显式标注为 Unordered 的数组按集合处理。其余数组保留声明顺序。
Unordered = Annotated[
    list[T],
    AfterValidator(_ordered),
    WrapSerializer(_dump_set, when_used="json"),
    Field(json_schema_extra={"uniqueItems": True}),
]


def _check_number(value: object) -> object:
    # 浮点字段也可能从 JSON 整数读入，转换前先检查整数域。
    if isinstance(value, int) and (isinstance(value, bool) or abs(value) > SEED_MAX):
        raise ValueError("整数超出 JCS 安全范围或使用布尔值")
    return value


FiniteNumber = Annotated[StrictFloat, BeforeValidator(_check_number)]


def _unique_members(values: object) -> object:
    if isinstance(values, list | tuple):
        _ordered(list(values))
    return values


# 在内存中需要可哈希的集合也遵循相同的输入和字节规则。
UnorderedFrozen = Annotated[
    frozenset[T],
    BeforeValidator(_unique_members),
    PlainSerializer(lambda values: _ordered(list(values)), return_type=list, when_used="json"),
]


def _decimal_integer(v: object, info: ValidationInfo) -> object:
    if isinstance(v, str) and v.isascii() and v.isdecimal() and (len(v) == 1 or v[0] != "0"):
        return int(v)
    if info.mode == "json":
        raise ValueError("派生种子或内部位图须以无前导零的十进制字符串持久化")
    return v


# 仅内部日志的派生种子、位图可能超过安全整数范围；写 JSON 时使用十进制字符串。
Mask = Annotated[
    StrictInt,
    Field(ge=0),
    BeforeValidator(_decimal_integer),
    PlainSerializer(str, return_type=str, when_used="json"),
]
DerivedSeed = Annotated[Mask, Field(le=(1 << 64) - 1)]
