"""效果原语（C0 第 6 节）。"""

from typing import Annotated, Literal

from pydantic import Field

from aimud.contracts.constants import ContractModel, NonNegInt
from aimud.contracts.ids import EndingId, FlagId, ItemId, KnowledgeId, ProgressId, SceneId


class SetProgress(ContractModel):
    type: Literal["set_progress"]
    var: ProgressId
    value: NonNegInt


class AddProgress(ContractModel):
    type: Literal["add_progress"]
    var: ProgressId
    delta: int  # 可为负


class GrantKnowledge(ContractModel):
    type: Literal["grant_knowledge"]
    k: KnowledgeId


class GiveItem(ContractModel):
    type: Literal["give_item"]
    var: ItemId
    count: int = Field(ge=1)


class TakeItem(ContractModel):
    type: Literal["take_item"]
    var: ItemId
    count: int = Field(ge=1)


class SetFlag(ContractModel):
    type: Literal["set_flag"]
    var: FlagId
    value: bool


class MoveTo(ContractModel):
    type: Literal["move_to"]
    scene: SceneId


class EnterInterrupt(ContractModel):
    type: Literal["enter_interrupt"]
    scene: SceneId


class ExitInterrupt(ContractModel):
    type: Literal["exit_interrupt"]


class EndScenario(ContractModel):
    type: Literal["end_scenario"]
    ending: EndingId


Effect = Annotated[
    SetProgress
    | AddProgress
    | GrantKnowledge
    | GiveItem
    | TakeItem
    | SetFlag
    | MoveTo
    | EnterInterrupt
    | ExitInterrupt
    | EndScenario,
    Field(discriminator="type"),
]
"""效果（按 ``type`` 区分的判别联合）。"""
