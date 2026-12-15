"""元层持久化模型与无副作用的计算（C0-v2 §5、§8）。

跨文件校验通过 model_validate(..., context={"catalog": ..., "config": ...})
传入锁定快照。版本比较显式传入旧快照，不维护进程级注册状态。
"""

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, Field, StrictBool, ValidationInfo, model_validator
from pydantic_core import PydanticCustomError

from aimud.contracts import issues
from aimud.contracts.constants import (
    CARRY_SLOTS,
    E_MAX,
    PROF_MAX,
    SCHEMA_VERSION,
    ContractModel,
    NonNegInt,
    PositiveInt,
    SafeInt,
    Unordered,
)
from aimud.contracts.entry import EntryContext
from aimud.contracts.enums import (
    Difficulty,
    EndingOutcome,
    EndingType,
    ItemKind,
    ItemTag,
    Rarity,
    RewardClass,
    is_safe_outcome,
)
from aimud.contracts.ids import (
    ActionId,
    BackgroundId,
    CatalogItemId,
    CodexId,
    EndingId,
    HookId,
    ItemId,
    RequirementTagId,
)
from aimud.contracts.oracle import (
    ActorProfile,
    Band,
    CheckShift,
    ChoiceTrace,
    NumericModifier,
    Proficiency,
    Reservation,
)
from aimud.contracts.oracle import ItemInstance as ItemInstance
from aimud.contracts.scenario import EndingMeta, RunnableScenario, StableKey
from aimud.contracts.text import Text

RULES_VERSION = "2.0"
BASE_R = {
    RewardClass.none: 0,
    RewardClass.minor: 20,
    RewardClass.standard: 100,
    RewardClass.major: 160,
}
DIFF_MULT_PCT = {Difficulty.D1: 80, Difficulty.D2: 100, Difficulty.D3: 130, Difficulty.D4: 160}
OUTCOME_EROSION = {
    EndingOutcome.escaped: 0,
    EndingOutcome.escaped_wounded: 1,
    EndingOutcome.dead: 3,
    EndingOutcome.lost: 3,
}


def _utc(value: str) -> str:
    datetime.fromisoformat(value)
    return value


Timestamp = Annotated[
    str,
    Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]+)?Z$"),
    AfterValidator(_utc),
]
Digest = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
Eight = Annotated[tuple[NonNegInt, ...], Field(min_length=8, max_length=8)]
Four = tuple[PositiveInt, PositiveInt, PositiveInt, PositiveInt]
Percentage = Annotated[NonNegInt, Field(le=100)]


def _unique(values: list[str], field: str) -> None:
    if len(set(values)) != len(values):
        raise ValueError(f"{field} 重复")


class CatalogItem(ContractModel):
    id: CatalogItemId
    name: Text
    description: Text
    tags: Unordered[ItemTag] = Field(min_length=1, max_length=3)
    kind: ItemKind
    numeric: list[NumericModifier]
    uses: Annotated[PositiveInt, Field(le=3)] | None = None
    price: Annotated[PositiveInt, Field(le=10000)] | None = None
    rarity: Rarity

    @model_validator(mode="after")
    def _constraints(self) -> Self:
        common = self.rarity == Rarity.common
        if (
            (self.kind == ItemKind.passive) != (self.uses is None)
            or (self.rarity == Rarity.relic and self.kind != ItemKind.passive)
            or len(self.numeric) > (1 if common else 2)
            or len({type(m) for m in self.numeric}) != len(self.numeric)
            or (common and any(isinstance(m, CheckShift) and m.levels > 1 for m in self.numeric))
        ):
            raise PydanticCustomError(issues.E_CATALOG_DEF, "稀有度、类型、次数或数值修正不合法")
        return self


class Catalog(ContractModel):
    version: StableKey
    items: list[CatalogItem]

    @model_validator(mode="after")
    def _ids(self, info: ValidationInfo) -> Self:
        if len({i.id for i in self.items}) != len(self.items):
            raise PydanticCustomError(issues.E_CATALOG_DEF, "目录 ID 重复")
        if info.context and (previous := info.context.get("previous_catalog")) is not None:
            self.check_upgrade(previous)
        return self

    def check_upgrade(self, previous: Self) -> None:
        if self.version == previous.version and self != previous:
            raise PydanticCustomError(issues.E_CATALOG_DEF, "同版目录内容不同")
        fixed = ("id", "kind", "tags", "uses", "numeric", "rarity")
        if len(self.items) < len(previous.items) or any(
            getattr(item, k) != getattr(self.items[n], k)
            for n, item in enumerate(previous.items)
            for k in fixed
        ):
            raise PydanticCustomError(issues.E_CATALOG_DEF, "既有道具被移除、重排或改变语义")

    def lookup(self, item: CatalogItemId) -> CatalogItem:
        for definition in self.items:
            if definition.id == item:
                return definition
        raise PydanticCustomError(issues.E_CATALOG_DEF, "目录引用不存在：{id}", {"id": item})

    def validate_instance(self, instance: ItemInstance) -> None:
        limit = self.lookup(instance.item).uses
        left = instance.uses_left
        if (limit is None) != (left is None) or (
            limit is not None and left is not None and not 1 <= left <= limit
        ):
            raise PydanticCustomError(issues.E_CATALOG_DEF, "实例剩余次数与目录不符")


class Background(ContractModel):
    id: BackgroundId
    name: Text
    description: Text
    proficiency_delta: Eight

    @model_validator(mode="after")
    def _allocation(self) -> Self:
        if sum(self.proficiency_delta) != 4 or max(self.proficiency_delta) > 2:
            raise ValueError("背景应分配四点，每项至多两点")
        return self


class MetaConfig(ContractModel):
    version: StableKey = RULES_VERSION
    BASE_R: dict[RewardClass, NonNegInt] = BASE_R
    DIFF_MULT_PCT: dict[Difficulty, PositiveInt] = DIFF_MULT_PCT
    REPEAT_RATIO_PCT: Percentage = 10
    XP_CAP_PER_RUN: PositiveInt = 3
    XP_PER_LEVEL: Four = (3, 5, 8, 12)
    TRAIN_COST: Four = (60, 120, 200, 300)
    HEAL_BASE: PositiveInt = 30
    HEAL_STEP: NonNegInt = 10
    HEAL_CAP: PositiveInt = 120
    REST_RELIEF: NonNegInt = 1
    NEW_CHARACTER_POINTS: NonNegInt = 4
    NEW_CHARACTER_SINGLE_MAX: Annotated[PositiveInt, Field(le=PROF_MAX)] = 3
    HARDCORE_KEEP_POINTS_PCT: Percentage = 40
    backgrounds: list[Background] = Field(default_factory=list)

    @model_validator(mode="after")
    def _rules(self, info: ValidationInfo) -> Self:
        if set(self.BASE_R) != set(RewardClass) or set(self.DIFF_MULT_PCT) != set(Difficulty):
            raise ValueError("奖励或难度表不完整")
        if self.NEW_CHARACTER_POINTS != 4 or any(
            1 + max(b.proficiency_delta) > self.NEW_CHARACTER_SINGLE_MAX for b in self.backgrounds
        ):
            raise ValueError("创角配点不合法")
        _unique([b.id for b in self.backgrounds], "背景 ID")
        if info.context and (old := info.context.get("previous_config")) is not None:
            self.check_upgrade(old)
        return self

    def check_upgrade(self, previous: Self) -> None:
        if self.version == previous.version and self != previous:
            raise ValueError("同版规则内容不同")


DEFAULT_META_CONFIG = MetaConfig()
XP_PER_LEVEL = DEFAULT_META_CONFIG.XP_PER_LEVEL
TRAIN_COST = DEFAULT_META_CONFIG.TRAIN_COST
XP_CAP_PER_RUN = DEFAULT_META_CONFIG.XP_CAP_PER_RUN
HEAL_BASE = DEFAULT_META_CONFIG.HEAL_BASE
HEAL_STEP = DEFAULT_META_CONFIG.HEAL_STEP
HEAL_CAP = DEFAULT_META_CONFIG.HEAL_CAP
REST_RELIEF = DEFAULT_META_CONFIG.REST_RELIEF
NEW_CHARACTER_POINTS = DEFAULT_META_CONFIG.NEW_CHARACTER_POINTS
NEW_CHARACTER_SINGLE_MAX = DEFAULT_META_CONFIG.NEW_CHARACTER_SINGLE_MAX
REPEAT_RATIO_PCT = DEFAULT_META_CONFIG.REPEAT_RATIO_PCT
HARDCORE_KEEP_POINTS_PCT = DEFAULT_META_CONFIG.HARDCORE_KEEP_POINTS_PCT


def _config(info: ValidationInfo) -> MetaConfig:
    if info.context and isinstance(config := info.context.get("config"), MetaConfig):
        return config
    return DEFAULT_META_CONFIG


class HeirSpec(ContractModel):
    profile_id: StableKey
    name: Text
    created_at: Timestamp
    proficiency: Proficiency
    background: BackgroundId | None = None

    @model_validator(mode="after")
    def _allocation(self, info: ValidationInfo) -> Self:
        config = _config(info)
        if (
            sum(self.proficiency) != 8 + config.NEW_CHARACTER_POINTS
            or min(self.proficiency) < 1
            or max(self.proficiency) > config.NEW_CHARACTER_SINGLE_MAX
        ):
            raise ValueError("继承人配点不合法")
        if (
            self.background
            and info.context
            and "config" in info.context
            and self.background not in {b.id for b in config.backgrounds}
        ):
            raise ValueError("未知背景")
        return self


class Profile(ContractModel):
    profile_id: StableKey
    created_at: Timestamp
    name: Text
    background: BackgroundId | None = None
    proficiency: Proficiency
    proficiency_xp: Eight
    erosion: Annotated[NonNegInt, Field(le=E_MAX)]
    points: Annotated[NonNegInt, Field(le=10**9)]
    inventory: list[ItemInstance]
    carry: list[StableKey] = Field(max_length=CARRY_SLOTS)
    active_run: StableKey | None = None
    status: Literal["active", "retired"]
    hardcore: StrictBool

    @model_validator(mode="after")
    def _profile(self, info: ValidationInfo) -> Self:
        config = _config(info)
        self.check_rules(config, check_background=bool(info.context and "config" in info.context))
        ids = [i.instance_id for i in self.inventory]
        _unique(ids, "实例 ID")
        _unique(self.carry, "携带槽")
        if not set(self.carry) <= set(ids) or (self.status == "retired" and self.active_run):
            raise ValueError("携带引用或角色锁非法")
        return self

    def check_rules(self, config: MetaConfig, *, check_background: bool = True) -> None:
        for level, xp in zip(self.proficiency, self.proficiency_xp, strict=True):
            if xp >= (1 if level == PROF_MAX else config.XP_PER_LEVEL[level]):
                raise ValueError("经验超过当前档上限")
        if (
            check_background
            and self.background
            and self.background not in {b.id for b in config.backgrounds}
        ):
            raise ValueError("未知背景")


ClearTier = Literal["perfect", "recovered", "guess"]


class SettlementSummary(ContractModel):
    run_id: StableKey
    profile_id: StableKey
    scenario_id: StableKey
    package_sha256: Digest
    ending: EndingId | Literal["ABANDON"]
    outcome: EndingOutcome
    points_earned: NonNegInt
    points_delta: SafeInt
    erosion_delta: SafeInt
    items_consumed: list[StableKey] = Field(default_factory=list)
    items_lost: list[StableKey] = Field(default_factory=list)
    items_gained: list[StableKey] = Field(default_factory=list)
    items_transferred: list[StableKey] = Field(default_factory=list)
    items_destroyed: list[StableKey] = Field(default_factory=list)
    xp_gained: dict[RequirementTagId, NonNegInt] = Field(default_factory=dict)
    settled_at: Timestamp
    reason: Text = ""
    clear_tier: ClearTier | None = Field(default=None, exclude_if=lambda x: x is None)
    # 未占首通但已获积分时也要跨版本记住奖励键，防止结局改名后重刷。
    reward_key: StableKey | None = Field(default=None, exclude_if=lambda x: x is None)


class CodexSnapshot(ContractModel):
    scenario_id: StableKey
    codex_id: CodexId
    title: Text
    text: Text
    world_anchors: Unordered[Text]


class FirstClear(ContractModel):
    scenario_id: StableKey
    reward_key: StableKey


class XPClaim(ContractModel):
    scenario_id: StableKey
    xp_key: StableKey


class RelicClaim(FirstClear):
    item: CatalogItemId


class ExportClaim(ContractModel):
    """同一角色在同一作品中的普通物品槽，所有存活结局共用。"""

    profile_id: StableKey
    scenario_id: StableKey
    slot: ItemId


class World(ContractModel):
    schema_version: StableKey = SCHEMA_VERSION
    rules_version: StableKey
    catalog_version: StableKey
    library_sha256: Digest
    profiles: list[Profile]
    main_arc: NonNegInt = 0
    main_arc_scenarios: list[StableKey] = Field(default_factory=list)
    codex: list[CodexSnapshot] = Field(default_factory=list)
    first_clears: Unordered[FirstClear] = Field(default_factory=list)
    xp_claimed: Unordered[XPClaim] = Field(default_factory=list)
    rest_claimed: Unordered[StableKey] = Field(default_factory=list)
    relics_claimed: Unordered[RelicClaim] = Field(default_factory=list)
    # 未带出过时保持旧世界规范字节，避免兼容读档后首次提交误判并发写入。
    exports_claimed: Unordered[ExportClaim] = Field(
        default_factory=list, exclude_if=lambda claims: not claims
    )
    history: list[SettlementSummary] = Field(default_factory=list)

    @model_validator(mode="after")
    def _world(self, info: ValidationInfo) -> Self:
        ids = [p.profile_id for p in self.profiles]
        _unique(ids, "角色 ID")
        _unique([i.instance_id for p in self.profiles for i in p.inventory], "实例归属")
        _unique(
            [p.active_run for p in self.profiles if p.active_run]
            + [h.run_id for h in self.history],
            "局号",
        )
        _unique(self.main_arc_scenarios, "主线副本")
        if self.main_arc != len(self.main_arc_scenarios) or any(
            h.profile_id not in ids for h in self.history
        ):
            raise ValueError("主线计数或历史引用错误")
        if len({(c.scenario_id, c.codex_id) for c in self.codex}) != len(self.codex):
            raise ValueError("档案重复")
        if any(c.profile_id not in ids for c in self.exports_claimed):
            raise ValueError("带出登记引用未知角色")
        if info.context:
            if (catalog := info.context.get("catalog")) is not None:
                if catalog.version != self.catalog_version:
                    raise ValueError("目录版本不同")
                for p in self.profiles:
                    for item in p.inventory:
                        catalog.validate_instance(item)
                for relic in self.relics_claimed:
                    if catalog.lookup(relic.item).rarity != Rarity.relic:
                        raise ValueError("遗物登记引用非遗物")
            if (config := info.context.get("config")) is not None:
                if config.version != self.rules_version:
                    raise ValueError("规则版本不同")
                for p in self.profiles:
                    p.check_rules(config)
        return self


class RunSave(ContractModel):
    schema_version: StableKey = SCHEMA_VERSION
    run_id: StableKey
    profile_id: StableKey
    package_sha256: Digest
    contracts_version: StableKey
    catalog_version: StableKey
    rules_version: StableKey
    profile_at_entry: Profile
    entry_context: EntryContext
    carried: list[ItemInstance]
    reserved: list[Reservation]
    hook_instance: dict[HookId, StableKey]
    oracle_seed: NonNegInt
    actions: list[ActionId]
    oracle_answers: list[ChoiceTrace]
    final_logical_key: Digest | None = None
    numeric_state: list[NonNegInt | None]
    saved_at: Timestamp
    checkpoint_sha256: Digest | None = None
    settled_at: Timestamp | None = None
    heir: HeirSpec | None = None

    @model_validator(mode="after")
    def _snapshot(self, info: ValidationInfo) -> Self:
        p = self.profile_at_entry
        inventory = {i.instance_id: i for i in p.inventory}
        if (
            p.active_run
            or p.status != "active"
            or p.profile_id != self.profile_id
            or self.carried != [inventory[k] for k in p.carry]
        ):
            raise ValueError("开局角色快照不匹配")
        if (
            len(self.actions) != len(self.oracle_answers)
            or self.entry_context.hooks != self.hook_instance.keys()
            or not set(self.hook_instance.values()) <= set(p.carry)
        ):
            raise ValueError("动作、答案或钩子引用不一致")
        for i, r, v in zip(self.carried, self.reserved, self.numeric_state, strict=True):
            if r != int(i.instance_id in self.hook_instance.values() and i.uses_left is not None):
                raise ValueError("钩子预留不匹配")
            if (i.uses_left is None) != (v is None) or (
                v is not None and i.uses_left is not None and v > i.uses_left - r
            ):
                raise ValueError("剩余次数不合法")
        if info.context and (config := info.context.get("config")) is not None:
            if config.version != self.rules_version:
                raise ValueError("规则版本不同")
            p.check_rules(config)
        if info.context and (catalog := info.context.get("catalog")) is not None:
            if catalog.version != self.catalog_version:
                raise ValueError("目录版本不同")
            for i in self.carried:
                catalog.validate_instance(i)
        return self


class Loadout(ContractModel):
    proficiency: Proficiency
    erosion_band: Band
    carried: tuple[ItemInstance, ...] = Field(max_length=CARRY_SLOTS)

    @classmethod
    def from_profile(cls, profile: Profile) -> Self:
        inventory = {i.instance_id: i for i in profile.inventory}
        return cls(
            proficiency=profile.proficiency,
            erosion_band=int(profile.erosion >= 4) + int(profile.erosion >= 7),
            carried=tuple(inventory[k] for k in profile.carry),
        )

    def derive(
        self, sc: RunnableScenario, catalog: Catalog
    ) -> tuple[ActorProfile, EntryContext, dict[HookId, str]]:
        for item in self.carried:
            catalog.validate_instance(item)
        matches: dict[HookId, str] = {}
        for h in sc.structure.entry_hooks:
            matching = [i for i in self.carried if h.requires_tag in catalog.lookup(i.item).tags]
            if matching:
                matches[h.id] = min(matching, key=lambda i: i.uses_left is None).instance_id
        reserved = tuple(
            int(i.uses_left is not None and i.instance_id in matches.values()) for i in self.carried
        )
        band = self.erosion_band if any(t.entry_binding for t in sc.qualities.tiered) else None
        return (
            ActorProfile(self.proficiency, self.carried, reserved, self.erosion_band),
            EntryContext(hooks=frozenset(matches), erosion_band=band),
            matches,
        )


def rating(profile: Profile) -> int:
    return min(4, max(1, 1 + (sum(profile.proficiency) - 8) // 4))


def score(
    ending_type: EndingType | Literal["ABANDON"] | None,
    meta: EndingMeta | None,
    key_seen: int,
    key_total: int,
    difficulty: Difficulty,
    first: bool,
    config: MetaConfig,
) -> int:
    if (
        ending_type in (None, "ABANDON", EndingType.fail)
        or meta is None
        or not is_safe_outcome(meta.outcome)
    ):
        return 0
    if not 0 <= key_seen <= key_total or not key_total:
        raise ValueError("关键知识计数不合法")
    if not key_seen and ending_type != EndingType.true_end:
        return 0
    numerator = (
        config.BASE_R[meta.reward_class]
        * config.DIFF_MULT_PCT[difficulty]
        * (30 * key_total + 70 * key_seen)
    )
    denominator = 10000 * key_total
    if not first:
        numerator *= config.REPEAT_RATIO_PCT
        denominator *= 100
    return (2 * numerator + denominator) // (2 * denominator)
