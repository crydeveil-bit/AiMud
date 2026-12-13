"""配置模型与常量表（C0 第 13.1–13.3 节）。"""

from typing import Literal

from pydantic import Field

from aimud.contracts.constants import ContractModel, NonNegInt
from aimud.contracts.enums import ScaleTier
from aimud.contracts.ids import REQUIREMENT_TAG_IDS, RequirementTagId
from aimud.contracts.text import Text


class ScaleConfig(ContractModel):
    tier: ScaleTier
    scenes: tuple[NonNegInt, NonNegInt]
    actions: tuple[NonNegInt, NonNegInt]
    ticks: tuple[NonNegInt, NonNegInt]
    max_total_steps: NonNegInt
    max_tiered_vars: NonNegInt
    max_irreversible_flags: NonNegInt
    max_reversible_flags: NonNegInt
    max_effectful_once: NonNegInt
    max_knowledge: NonNegInt
    state_budget: NonNegInt
    redundancy_key: NonNegInt
    redundancy_final: NonNegInt
    min_choice_points: NonNegInt


class MetricThreshold(ContractModel):
    name: Text
    kind: Literal["hard", "soft"]
    min: float | None = None
    max: float | None = None


class MetricsConfig(ContractModel):
    tier: ScaleTier
    thresholds: list[MetricThreshold]
    sim_runs: int = Field(default=500, ge=1)
    sim_seed: NonNegInt = 20261211


class RequirementTag(ContractModel):
    id: RequirementTagId
    name: Text
    description: Text


SMALL_SCALE = ScaleConfig(
    tier=ScaleTier.small,
    scenes=(8, 12),
    actions=(60, 100),
    ticks=(4, 6),
    max_total_steps=24,
    max_tiered_vars=2,
    max_irreversible_flags=8,
    max_reversible_flags=4,
    max_effectful_once=12,
    max_knowledge=25,
    state_budget=1_000_000,
    redundancy_key=2,
    redundancy_final=3,
    min_choice_points=2,
)

MEDIUM_SCALE = ScaleConfig(
    tier=ScaleTier.medium,
    scenes=(20, 30),
    actions=(200, 300),
    ticks=(6, 8),
    max_total_steps=60,
    max_tiered_vars=3,
    max_irreversible_flags=8,  # 每幕
    max_reversible_flags=4,  # 每幕（占位）
    max_effectful_once=12,  # 每幕
    max_knowledge=60,
    state_budget=1_000_000,  # 每幕
    redundancy_key=3,
    redundancy_final=3,
    min_choice_points=3,
)

LARGE_SCALE = ScaleConfig(
    tier=ScaleTier.large,
    scenes=(50, 80),
    actions=(500, 800),
    ticks=(8, 12),
    max_total_steps=120,
    max_tiered_vars=4,
    max_irreversible_flags=8,  # 每幕
    max_reversible_flags=4,  # 每幕（占位）
    max_effectful_once=12,  # 每幕
    max_knowledge=120,
    state_budget=1_000_000,  # 每幕
    redundancy_key=3,
    redundancy_final=3,
    min_choice_points=4,
)


def _t(
    name: str, kind: Literal["hard", "soft"], lo: float | None, hi: float | None
) -> MetricThreshold:
    return MetricThreshold(name=name, kind=kind, min=lo, max=hi)


SMALL_METRICS = MetricsConfig(
    tier=ScaleTier.small,
    thresholds=[
        _t("option_density", "hard", 3, 7),
        _t("meaningful_ratio", "hard", 0.35, None),
        _t("display_ratio", "hard", None, 0.10),
        _t("info_drought_p90", "hard", None, 5),
        _t("clock_pressure", "hard", 0.40, 0.75),
        _t("knowledge_gap", "hard", 0.40, None),
        _t("informed_true_rate", "hard", 0.50, None),
        _t("luck_dependency", "hard", None, 3),
        _t("ending_diversity", "soft", 3, None),
        _t("route_diversity", "soft", None, None),  # 待定（Phase 2）
        _t("cost_dilemmas", "soft", 2, None),
        _t("mid_divergence", "soft", None, None),  # 待定（Phase 2）
        _t("safe_min_turns", "soft", 8, None),
        _t("timeout_silent_turns", "soft", None, None),  # 待定（Phase 2）
    ],
)

_TAG_NAMES: dict[str, str] = {
    "RQ_perception": "敏锐观察",
    "RQ_stealth": "潜行",
    "RQ_persuasion": "交涉",
    "RQ_physique": "体魄",
    "RQ_lore": "博识",
    "RQ_will": "意志",
    "RQ_finesse": "灵巧",
    "RQ_intuition": "直觉",
}

_TAG_DESCRIPTIONS: dict[str, str] = {
    "RQ_perception": "察觉细节、异样与隐藏之物",
    "RQ_stealth": "不被察觉地行动或接近",
    "RQ_persuasion": "说服、套话、安抚或施压",
    "RQ_physique": "力量、耐力与承受伤害",
    "RQ_lore": "民俗、典籍、学识与旧事",
    "RQ_will": "抵抗恐惧、诱惑与认知侵蚀",
    "RQ_finesse": "手上功夫：开锁、摸取、精细操作",
    "RQ_intuition": "凭直觉判断人与局势",
}

REQUIREMENT_TAGS: tuple[RequirementTag, ...] = tuple(
    RequirementTag.model_validate(
        {"id": i, "name": _TAG_NAMES[i], "description": _TAG_DESCRIPTIONS[i]}
    )
    for i in REQUIREMENT_TAG_IDS
)
