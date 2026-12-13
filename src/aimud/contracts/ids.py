"""ID 规范（C0 第 3 节，实现按 D3）。

每种 ID 是带自定义校验的 Annotated[str, ...]；格式错误统一抛 ``E_ID_FORMAT``。
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BeforeValidator, GetCoreSchemaHandler, GetJsonSchemaHandler
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import PydanticCustomError, core_schema

from aimud.contracts.constants import ID_MAX_LEN

Locality = Literal["global", "either", "local"]

_SLUG = r"[a-z0-9]+(?:_[a-z0-9]+)*"


def _pattern(modes: Mapping[str, Locality]) -> str:
    alts: list[str] = []
    for prefix, mode in modes.items():
        if mode == "global":
            alts.append(f"{prefix}_{_SLUG}")
        elif mode == "local":
            alts.append(f"{prefix}_{_SLUG}__{_SLUG}")
        else:
            alts.append(f"{prefix}_{_SLUG}(?:__{_SLUG})?")
    return "^(?:" + "|".join(alts) + ")$"


@dataclass(frozen=True, eq=False)
class IdSpec:
    """ID 校验规格：前缀 -> 允许的形式（全局 / 全局或局部 / 必须局部）。"""

    modes: Mapping[str, Locality]

    @property
    def pattern(self) -> str:
        return _pattern(self.modes)

    def validate(self, value: str) -> str:
        if len(value) > ID_MAX_LEN or re.fullmatch(self.pattern, value) is None:
            from aimud.contracts.issues import E_ID_FORMAT

            raise PydanticCustomError(
                E_ID_FORMAT,
                "ID 格式错误：{value}（要求 {pattern}，长度 ≤ {max_len}）",
                {"value": value, "pattern": self.pattern, "max_len": ID_MAX_LEN},
            )
        return value

    def __get_pydantic_core_schema__(
        self, source_type: Any, handler: GetCoreSchemaHandler
    ) -> core_schema.CoreSchema:
        return core_schema.no_info_after_validator_function(self.validate, handler(source_type))

    def __get_pydantic_json_schema__(
        self, schema: core_schema.CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        js = handler(schema)
        js["maxLength"] = ID_MAX_LEN
        js["pattern"] = self.pattern
        return js


def _spec(**modes: Locality) -> IdSpec:
    return IdSpec(modes)


HookId = Annotated[str, _spec(HK="global")]
CodexId = Annotated[str, _spec(CX="global")]
CatalogItemId = Annotated[str, _spec(CI="global")]
BackgroundId = Annotated[str, _spec(BG="global")]

EntityId = Annotated[str, _spec(EN="global")]
TimePointId = Annotated[str, _spec(TM="global")]
FactId = Annotated[str, _spec(FC="global")]
LawId = Annotated[str, _spec(LW="global")]
TwistId = Annotated[str, _spec(TW="global")]
KnowledgeId = Annotated[str, _spec(KN="either")]
ProgressId = Annotated[str, _spec(PG="either")]
ItemId = Annotated[str, _spec(IT="global")]
FlagId = Annotated[str, _spec(FL="either")]
DispositionId = Annotated[str, _spec(DP="global")]
CostId = Annotated[str, _spec(CS="global")]
ActId = Annotated[str, _spec(AT="global")]
SceneId = Annotated[str, _spec(SC="global")]
ActionId = Annotated[str, _spec(AC="local")]
EventId = Annotated[str, _spec(EV="either")]
EndingId = Annotated[str, _spec(ED="global")]
OverlayId = Annotated[str, _spec(OV="either")]
ConclusionId = Annotated[str, _spec(CN="global")]
ChoicePointId = Annotated[str, _spec(CP="global")]

TieredId = Annotated[str, _spec(CS="global", DP="global")]
"""代价或态度 ID（TieredDef.id、tier_cmp.var）。"""
SupportItemId = Annotated[str, _spec(KN="either", CN="global")]
"""知识或结论 ID（Conclusion.support_sets 的元素）。"""


def _check_requirement_tag(value: Any) -> Any:
    if value not in REQUIREMENT_TAG_IDS:
        from aimud.contracts.issues import E_CHECK_DEF

        raise PydanticCustomError(
            E_CHECK_DEF,
            "检定标签不在全局标签表中：{value}",
            {"value": str(value)},
        )
    return value


REQUIREMENT_TAG_IDS: tuple[str, ...] = (
    "RQ_perception",
    "RQ_stealth",
    "RQ_persuasion",
    "RQ_physique",
    "RQ_lore",
    "RQ_will",
    "RQ_finesse",
    "RQ_intuition",
)

RequirementTagId = Annotated[
    Literal[
        "RQ_perception",
        "RQ_stealth",
        "RQ_persuasion",
        "RQ_physique",
        "RQ_lore",
        "RQ_will",
        "RQ_finesse",
        "RQ_intuition",
    ],
    BeforeValidator(_check_requirement_tag),
]
"""检定标签：不在全局表中报 ``E_CHECK_DEF``（不是 ``E_ID_FORMAT``）。"""


def id_prefix(id_: str) -> str:
    """ID 的前缀，例如 ``KN_ward3__x`` -> ``KN``。"""
    return id_.split("_", 1)[0]


def is_local_id(id_: str) -> bool:
    """是否为场景局部 ID（含 ``__``）。"""
    return "__" in id_


def local_scene_slug(id_: str) -> str | None:
    """局部 ID 的场景 slug；全局 ID 返回 None。"""
    if not is_local_id(id_):
        return None
    head = id_.split("__", 1)[0]
    return head.split("_", 1)[1]


def scene_slug(scene_id: str) -> str:
    """场景 ID 的 slug，例如 ``SC_ward3`` -> ``ward3``。"""
    return scene_id.split("_", 1)[1]
