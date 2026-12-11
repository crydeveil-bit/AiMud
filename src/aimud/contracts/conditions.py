"""条件 AST（C0 第 5 节）与静态辅助函数。"""

from typing import Annotated, Literal

import rfc8785
from pydantic import Field

from aimud.contracts.constants import ContractModel, NonNegInt
from aimud.contracts.enums import CmpOp
from aimud.contracts.ids import (
    FlagId,
    ItemId,
    KnowledgeId,
    ProgressId,
    SceneId,
    TieredId,
)


class CondTrue(ContractModel):
    op: Literal["true"]


class CondAll(ContractModel):
    op: Literal["all"]
    args: list["Condition"] = Field(min_length=1)


class CondAny(ContractModel):
    op: Literal["any"]
    args: list["Condition"] = Field(min_length=1)


class CondNot(ContractModel):
    op: Literal["not"]
    arg: "Condition"


class CondHas(ContractModel):
    op: Literal["has"]
    k: KnowledgeId


class CondProgressCmp(ContractModel):
    op: Literal["progress_cmp"]
    var: ProgressId
    cmp: CmpOp
    value: NonNegInt


class CondItemCmp(ContractModel):
    op: Literal["item_cmp"]
    var: ItemId
    cmp: CmpOp
    value: NonNegInt


class CondTierCmp(ContractModel):
    op: Literal["tier_cmp"]
    var: TieredId
    cmp: CmpOp
    value: NonNegInt


class CondFlag(ContractModel):
    op: Literal["flag"]
    var: FlagId
    value: bool


class CondClockCmp(ContractModel):
    op: Literal["clock_cmp"]
    cmp: CmpOp
    value: NonNegInt


class CondAtScene(ContractModel):
    op: Literal["at_scene"]
    scene: SceneId


Condition = Annotated[
    CondTrue
    | CondAll
    | CondAny
    | CondNot
    | CondHas
    | CondProgressCmp
    | CondItemCmp
    | CondTierCmp
    | CondFlag
    | CondClockCmp
    | CondAtScene,
    Field(discriminator="op"),
]
"""条件（按 ``op`` 区分的判别联合）。"""

CondAll.model_rebuild()
CondAny.model_rebuild()
CondNot.model_rebuild()

_ConditionNode = (
    CondTrue
    | CondAll
    | CondAny
    | CondNot
    | CondHas
    | CondProgressCmp
    | CondItemCmp
    | CondTierCmp
    | CondFlag
    | CondClockCmp
    | CondAtScene
)


def _walk(cond: _ConditionNode) -> list[_ConditionNode]:
    """前序遍历（args 按声明顺序）。"""
    out: list[_ConditionNode] = [cond]
    if isinstance(cond, CondAll | CondAny):
        for a in cond.args:
            out.extend(_walk(a))
    elif isinstance(cond, CondNot):
        out.extend(_walk(cond.arg))
    return out


def referenced_ids(cond: Condition) -> frozenset[str]:
    """条件中引用的全部 ID（知识、进度、物品、档位变量、标记、场景）。"""
    ids: set[str] = set()
    for n in _walk(cond):
        if isinstance(n, CondHas):
            ids.add(n.k)
        elif isinstance(n, CondProgressCmp | CondItemCmp | CondTierCmp | CondFlag):
            ids.add(n.var)
        elif isinstance(n, CondAtScene):
            ids.add(n.scene)
    return frozenset(ids)


def knowledge_polarity(cond: Condition) -> list[tuple[KnowledgeId, bool]]:
    """每个 ``has`` 节点及其是否为正极性（根到它的路径上 ``not`` 个数为偶数）。

    顺序：前序遍历，args 按声明顺序。
    """
    out: list[tuple[KnowledgeId, bool]] = []

    def go(c: _ConditionNode, positive: bool) -> None:
        if isinstance(c, CondHas):
            out.append((c.k, positive))
        elif isinstance(c, CondAll | CondAny):
            for a in c.args:
                go(a, positive)
        elif isinstance(c, CondNot):
            go(c.arg, not positive)

    go(cond, True)
    return out


def _canon(cond: Condition) -> bytes:
    return rfc8785.dumps(cond.model_dump(mode="json"))


def structurally_equal(a: Condition, b: Condition) -> bool:
    """两个条件按规范化 JSON（RFC 8785）判等。"""
    return _canon(a) == _canon(b)
