"""文本模型（C0 第 7 节）与文本位 ID 生成（D11）。"""

import unicodedata
from typing import Annotated, Literal

from pydantic import AfterValidator
from pydantic_core import PydanticCustomError

from aimud.contracts import issues
from aimud.contracts.conditions import Condition
from aimud.contracts.constants import ContractModel, NonNegInt
from aimud.contracts.enums import Outcome
from aimud.contracts.ids import OverlayId, SceneId


def _check_text(value: str) -> str:
    for ch in value:
        if ch != "\n" and unicodedata.category(ch) == "Cc":
            raise PydanticCustomError(
                issues.E_TEXT_CHARS,
                "文本含非法控制字符 U+{code:04X}",
                {"code": ord(ch)},
            )
    return value


def _check_seed(value: str) -> str:
    if value.strip() == "":
        raise PydanticCustomError(issues.E_SEED_EMPTY, "narration_seed 不得为空")
    return value


Text = Annotated[str, AfterValidator(_check_text)]
"""自由文本：除 ``\\n`` 外不含 C0 / C1 控制字符（``E_TEXT_CHARS``）。"""

NarrationSeed = Annotated[str, AfterValidator(_check_text), AfterValidator(_check_seed)]
"""叙事种子：同 Text，且非空（``E_SEED_EMPTY``）。"""


class TextVariant(ContractModel):
    when: Condition | None = None  # None 表示 default
    text: Text


def _check_variants(value: list[TextVariant]) -> list[TextVariant]:
    defaults = [i for i, v in enumerate(value) if v.when is None]
    if not value:
        msg = "变体列表不能为空"
    elif not defaults:
        msg = "缺少 default 变体（when 为 None）"
    elif len(defaults) > 1:
        msg = "default 变体重复，必须恰好一个"
    elif defaults[0] != len(value) - 1:
        msg = "default 变体必须是最后一项"
    else:
        return value
    raise PydanticCustomError(issues.E_VARIANT_DEFAULT, msg)


VariantList = Annotated[list[TextVariant], AfterValidator(_check_variants)]
"""变体列表：≥1 项，恰好 1 个 default，且为最后一项。"""


class SceneText(ContractModel):
    first_visit: VariantList
    revisit: VariantList


class SceneOverlay(ContractModel):
    id: OverlayId
    scene: SceneId
    when: Condition
    order: NonNegInt
    text: Text


class TextRef(ContractModel):
    slot: str
    variant_index: NonNegInt


SlotKind = Literal["label", "outcome", "event", "first_visit", "revisit", "overlay", "ending"]

_OWNER_PREFIX: dict[str, str] = {
    "label": "AC",
    "outcome": "AC",
    "event": "EV",
    "first_visit": "SC",
    "revisit": "SC",
    "overlay": "OV",
    "ending": "ED",
}


def text_slot_id(kind: SlotKind, owner: str, outcome: Outcome | None = None) -> str:
    """生成文本位 ID（C0 第 7 节）。参数不合法抛 ``ValueError``。"""
    prefix = _OWNER_PREFIX.get(kind)
    if prefix is None:
        raise ValueError(f"未知文本位种类：{kind!r}")
    if not owner.startswith(prefix + "_"):
        raise ValueError(f"{kind} 的 owner 前缀必须是 {prefix}：{owner!r}")
    if kind == "outcome":
        if outcome is None:
            raise ValueError("outcome 文本位必须给出 outcome")
        return f"{owner}/outcome/{outcome.value}/text"
    if outcome is not None:
        raise ValueError(f"{kind} 文本位不得给出 outcome")
    if kind == "label":
        return f"{owner}/label"
    if kind == "event":
        return f"{owner}/text"
    if kind == "first_visit":
        return f"{owner}/first_visit"
    if kind == "revisit":
        return f"{owner}/revisit"
    if kind == "ending":
        return f"{owner}/text"
    return owner  # overlay


def text_length(value: str) -> int:
    return sum(not c.isspace() for c in value)


def _journal(value: str) -> str:
    if not text_length(value):
        raise PydanticCustomError(issues.E_TEXT_EMPTY, "笔记不得为空")
    if text_length(value) > 60:
        raise PydanticCustomError(issues.E_SCHEMA, "笔记不得超过 60 字")
    return value


Journal = Annotated[Text, AfterValidator(_journal)]
