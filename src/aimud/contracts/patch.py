"""ID 补丁与修复路由（C0-v2 流水线 §5）。

LLM 只输出按 ID 定位的补丁操作，由代码翻译为 RFC 6902 JSON Patch 后应用。
"""

from typing import Annotated, Literal

import rfc8785
from pydantic import AfterValidator, Field, JsonValue

from aimud.contracts.conditions import Condition
from aimud.contracts.constants import ContractModel, NonNegInt
from aimud.contracts.ids import ActionId, EventId, KnowledgeId, SceneId
from aimud.contracts.pipeline import DraftAction, DraftEvent, Layer
from aimud.contracts.scenario import Action, Event, StableKey
from aimud.contracts.text import Journal, Text


def _check_json(value: JsonValue) -> JsonValue:
    # 自由 JSON 值中的嵌套整数与浮点也必须满足 JCS 数值域。
    rfc8785.dumps(value)
    return value


_PatchValue = Annotated[JsonValue, AfterValidator(_check_json)]


class SetField(ContractModel):
    op: Literal["set_field"] = "set_field"
    target: str  # 目标对象 ID
    field: str  # 字段名路径；列表元素只能用其 ID 定位
    value: _PatchValue


class AddAction(ContractModel):
    op: Literal["add_action"] = "add_action"
    scene: SceneId
    action: Action | DraftAction
    after: ActionId | None = None


class RemoveAction(ContractModel):
    op: Literal["remove_action"] = "remove_action"
    action: ActionId


class AddEvent(ContractModel):
    op: Literal["add_event"] = "add_event"
    event: Event | DraftEvent


class RemoveEvent(ContractModel):
    op: Literal["remove_event"] = "remove_event"
    id: EventId


class AddQuality(ContractModel):
    """只能是场景局部变量。"""

    op: Literal["add_quality"] = "add_quality"
    scene: SceneId
    kind: Literal["knowledge", "progress", "items", "flags"]
    definition: dict[str, _PatchValue]


class RemoveQuality(ContractModel):
    """只能是场景局部变量。"""

    op: Literal["remove_quality"] = "remove_quality"
    id: str


class ReplaceCondition(ContractModel):
    op: Literal["replace_condition"] = "replace_condition"
    target: str
    field: Literal["visible_when", "enabled_when", "when"]
    condition: Condition


class SetTextSlot(ContractModel):
    op: Literal["set_text_slot"] = "set_text_slot"
    slot: StableKey
    variant_index: NonNegInt = 0
    text: Text


class SetJournal(ContractModel):
    op: Literal["set_journal"] = "set_journal"
    knowledge: KnowledgeId
    journal: Journal


PatchOp = Annotated[
    SetField
    | AddAction
    | RemoveAction
    | AddEvent
    | RemoveEvent
    | AddQuality
    | RemoveQuality
    | ReplaceCondition
    | SetTextSlot
    | SetJournal,
    Field(discriminator="op"),
]


class PatchSet(ContractModel):
    """补丁集合；越界（操作目标不在 scope 内）则整体拒绝（``E_PATCH_SCOPE``）。"""

    scope: SceneId | Literal["global"]
    mode: Literal["structural", "text_only"]
    ops: list[PatchOp] = Field(min_length=1)


class RepairDirective(ContractModel):
    level: Literal["L0", "L1", "L2", "L3", "L4", "T"]
    action: Literal["deterministic_patch", "llm_patch", "rollback"]
    target_layer: Layer | None = None
    affected_scenes: list[SceneId] = Field(default_factory=list)
    patch_set: PatchSet | None = None
    reason: Text
