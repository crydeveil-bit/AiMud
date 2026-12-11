"""ID 补丁草案（C0 第 14.7 节）。**草案，Phase 1 前由 L1 复审。**

LLM 只输出按 ID 定位的补丁操作，由代码翻译为 RFC 6902 JSON Patch 后应用。
"""

from typing import Annotated, Literal

from pydantic import Field, JsonValue

from aimud.contracts.conditions import Condition
from aimud.contracts.constants import ContractModel
from aimud.contracts.ids import ActionId, EventId, SceneId
from aimud.contracts.scenario import Action, Event


class SetField(ContractModel):
    op: Literal["set_field"] = "set_field"
    target: str  # 目标对象 ID
    field: str  # 字段名路径；列表元素只能用其 ID 定位
    value: JsonValue


class AddAction(ContractModel):
    op: Literal["add_action"] = "add_action"
    scene: SceneId
    action: Action
    after: ActionId | None = None


class RemoveAction(ContractModel):
    op: Literal["remove_action"] = "remove_action"
    action: ActionId


class AddEvent(ContractModel):
    op: Literal["add_event"] = "add_event"
    event: Event


class RemoveEvent(ContractModel):
    op: Literal["remove_event"] = "remove_event"
    id: EventId


class AddQuality(ContractModel):
    """只能是场景局部变量。"""

    op: Literal["add_quality"] = "add_quality"
    scene: SceneId
    kind: Literal["knowledge", "progress", "items", "flags"]
    definition: dict[str, JsonValue]


class RemoveQuality(ContractModel):
    """只能是场景局部变量。"""

    op: Literal["remove_quality"] = "remove_quality"
    id: str


class ReplaceCondition(ContractModel):
    op: Literal["replace_condition"] = "replace_condition"
    target: str
    field: Literal["visible_when", "enabled_when", "when"]
    condition: Condition


PatchOp = Annotated[
    SetField
    | AddAction
    | RemoveAction
    | AddEvent
    | RemoveEvent
    | AddQuality
    | RemoveQuality
    | ReplaceCondition,
    Field(discriminator="op"),
]


class PatchSet(ContractModel):
    """补丁集合；越界（操作目标不在 scope 内）则整体拒绝（``E_PATCH_SCOPE``）。"""

    scope: SceneId | Literal["global"]
    ops: list[PatchOp]
