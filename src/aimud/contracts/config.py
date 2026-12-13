"""配置模型与常量表（C0 第 13.1–13.3 节）。"""

from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator
from pydantic_core import PydanticCustomError

from aimud.contracts import issues
from aimud.contracts.constants import SEED_MAX, ContractModel, NonNegInt, PositiveInt
from aimud.contracts.enums import Difficulty, ScaleTier
from aimud.contracts.ids import REQUIREMENT_TAG_IDS, RequirementTagId
from aimud.contracts.text import Text


class ScaleConfig(ContractModel):
    tier: ScaleTier
    scenes: tuple[NonNegInt, NonNegInt]
    actions: tuple[NonNegInt, NonNegInt]
    acts: tuple[PositiveInt, PositiveInt]
    ticks_per_act: tuple[NonNegInt, NonNegInt]
    max_steps_per_act: NonNegInt
    max_tiered_vars: NonNegInt
    max_irreversible_flags: NonNegInt
    max_reversible_flags: NonNegInt
    max_effectful_once: NonNegInt
    max_knowledge: NonNegInt
    max_knowledge_per_act: NonNegInt
    max_interface_vars: NonNegInt
    max_hooks: Annotated[NonNegInt, Field(le=1)]
    max_entry_bindings: NonNegInt
    state_budget_per_act: PositiveInt
    edge_budget_per_act: PositiveInt
    max_step_branches: PositiveInt
    act_state_target: PositiveInt | None
    requires_cross_act_cp: bool
    redundancy_key: Annotated[NonNegInt, Field(le=3)]
    redundancy_final: Annotated[NonNegInt, Field(le=3)]
    min_choice_points: NonNegInt

    @model_validator(mode="after")
    def _ranges(self) -> Self:
        for lo, hi in (self.scenes, self.actions, self.acts, self.ticks_per_act):
            if lo > hi:
                raise ValueError("规模范围倒置")
        return self


SMALL_SCALE = ScaleConfig(
    tier=ScaleTier.small,
    acts=(1, 1),
    scenes=(8, 12),
    actions=(60, 100),
    ticks_per_act=(4, 6),
    max_steps_per_act=24,
    max_tiered_vars=2,
    max_irreversible_flags=8,
    max_reversible_flags=4,
    max_effectful_once=12,
    max_knowledge=25,
    max_knowledge_per_act=25,
    max_interface_vars=0,
    max_hooks=1,
    max_entry_bindings=0,
    state_budget_per_act=1_000_000,
    edge_budget_per_act=4_000_000,
    max_step_branches=256,
    act_state_target=150_000,
    redundancy_key=2,
    redundancy_final=3,
    min_choice_points=2,
    requires_cross_act_cp=False,
)

MEDIUM_SCALE = ScaleConfig(
    tier=ScaleTier.medium,
    acts=(3, 4),
    scenes=(20, 30),
    actions=(200, 300),
    ticks_per_act=(4, 6),
    max_steps_per_act=18,
    max_tiered_vars=3,
    max_irreversible_flags=8,
    max_reversible_flags=2,
    max_effectful_once=6,
    max_knowledge=60,
    max_knowledge_per_act=12,
    max_interface_vars=5,
    max_hooks=1,
    max_entry_bindings=0,
    state_budget_per_act=1_000_000,
    edge_budget_per_act=4_000_000,
    max_step_branches=256,
    act_state_target=150_000,
    redundancy_key=3,
    redundancy_final=3,
    min_choice_points=3,
    requires_cross_act_cp=True,
)

ACTS_TEST_SCALE = ScaleConfig(
    tier=ScaleTier.acts_test,
    acts=(2, 3),
    scenes=(4, 10),
    actions=(15, 60),
    ticks_per_act=(2, 4),
    max_steps_per_act=12,
    max_tiered_vars=2,
    max_irreversible_flags=6,
    max_reversible_flags=2,
    max_effectful_once=6,
    max_knowledge=12,
    max_knowledge_per_act=8,
    max_interface_vars=3,
    max_hooks=1,
    max_entry_bindings=0,
    state_budget_per_act=100_000,
    edge_budget_per_act=400_000,
    max_step_branches=256,
    act_state_target=None,
    redundancy_key=1,
    redundancy_final=1,
    min_choice_points=1,
    requires_cross_act_cp=False,
)


def parse_threshold(value: str | Decimal | int | float) -> Fraction:
    """按十进制解析，避免将二进制浮点尾数引入发行判定。"""
    try:
        decimal = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("阈值必须是十进制数") from exc
    if not decimal.is_finite():
        raise ValueError("阈值必须有限")
    return Fraction(decimal)


class MetricThreshold(ContractModel):
    name: Text
    kind: Literal["hard", "soft"]
    min: Decimal | None = Field(default=None, ge=0, le=SEED_MAX)
    max: Decimal | None = Field(default=None, ge=0, le=SEED_MAX)
    producer: Literal["M2", "M3"] = "M3"
    profile: Literal["baseline", "weak", "strong", "all"] = "baseline"
    entry: Literal["c0", "witness", "union"] = "c0"
    policy: str = "all"
    stage: Literal["structure", "G6"] = "structure"
    unit: Literal["ratio", "count", "turns", "chars", "options"] = "count"

    @model_validator(mode="after")
    def _range(self) -> Self:
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("指标范围倒置")
        return self

    def accepts(self, numerator: int, denominator: int = 1) -> bool:
        if denominator <= 0:
            raise ValueError("分母必须为正")
        value = Fraction(numerator, denominator)
        return (self.min is None or value >= parse_threshold(self.min)) and (
            self.max is None or value <= parse_threshold(self.max)
        )


_DIFFICULTY = {
    Difficulty.D1: ("0.70", 2),
    Difficulty.D2: ("0.60", 3),
    Difficulty.D3: ("0.50", 3),
    Difficulty.D4: ("0.40", 4),
}


def _registry(difficulty: Difficulty) -> tuple[MetricThreshold, ...]:
    rate, luck = _DIFFICULTY[difficulty]

    def metric(
        name: str,
        producer: str,
        kind: str,
        unit: str,
        lo: str | int | None = None,
        hi: str | int | None = None,
        *,
        profile: str = "baseline",
        entry: str = "c0",
        policy: str = "all",
        stage: str = "structure",
    ) -> MetricThreshold:
        return MetricThreshold.model_validate(
            dict(
                name=name,
                producer=producer,
                kind=kind,
                unit=unit,
                min=lo,
                max=hi,
                profile=profile,
                entry=entry,
                policy=policy,
                stage=stage,
            )
        )

    return (
        metric("option_density", "M3", "hard", "options", 3, 7, policy="greedy+informed"),
        metric("meaningful_ratio", "M2", "hard", "ratio", "0.35"),
        metric("display_ratio", "M2", "hard", "ratio", hi="0.10"),
        metric("info_drought_p90", "M3", "hard", "turns", hi=5, policy="greedy"),
        metric("clock_pressure", "M2", "hard", "ratio", "0.40", "0.75"),
        metric("knowledge_gap", "M3", "hard", "ratio", "0.40", policy="informed-greedy"),
        metric("informed_true_rate", "M3", "hard", "ratio", rate, policy="informed"),
        metric("luck_dependency", "M2", "hard", "count", hi=luck),
        metric("ending_diversity", "M3", "soft", "count", 3, policy="original_four"),
        metric("route_diversity", "M3", "soft", "count", policy="greedy"),
        metric("cost_dilemmas", "M2", "soft", "count", 2, profile="all"),
        metric("mid_divergence", "M3", "soft", "count"),
        metric("safe_min_turns", "M2", "soft", "turns", 8),
        metric("timeout_silent_turns", "M2", "soft", "turns", entry="union"),
        metric("act_states_max", "M2", "soft", "count", profile="all", entry="union"),
        metric(
            "weak_informed_true_rate",
            "M3",
            "hard",
            "ratio",
            "0.30",
            profile="weak",
            policy="informed",
        ),
        metric(
            "strong_knowledge_gap",
            "M3",
            "hard",
            "ratio",
            "0.25",
            profile="strong",
            policy="informed-greedy",
        ),
        metric(
            "hook_knowledge_gap",
            "M3",
            "soft",
            "ratio",
            profile="strong",
            entry="witness",
            policy="informed-greedy",
        ),
        metric("turn_chars_p95", "M3", "hard", "chars", hi=350, policy="greedy", stage="G6"),
        metric("survive_floor_ratio", "M3", "soft", "ratio", policy="evacuate/informed"),
    )


class MetricsConfig(ContractModel):
    tier: ScaleTier
    thresholds: tuple[MetricThreshold, ...]
    sim_runs: PositiveInt = 500
    sim_seed: NonNegInt = 20261211
    difficulty: Difficulty | None = None
    rules_version: Text | None = None
    technical: bool = False

    @model_validator(mode="after")
    def _check(self) -> Self:
        expected = _registry(self.difficulty or Difficulty.D2)
        names = {t.name for t in self.thresholds}
        if names - {t.name for t in expected}:
            raise PydanticCustomError(issues.E_METRIC_UNKNOWN, "存在未注册指标")
        if len(names) != len(self.thresholds):
            raise ValueError("重复指标")
        if (
            not self.technical
            and self.tier != ScaleTier.acts_test
            and (
                not self.rules_version
                or self.difficulty is None
                or self.thresholds != expected
                or self.sim_runs != 500
                or self.sim_seed != 20261211
            )
        ):
            raise ValueError("发行指标、种子和局数必须与注册表一致")
        return self


def release_metrics_config(
    scale_tier: ScaleTier, difficulty: Difficulty, rules_version: str
) -> MetricsConfig:
    if scale_tier == ScaleTier.acts_test:
        raise ValueError("测试档不得发行")
    return MetricsConfig(
        tier=scale_tier,
        difficulty=difficulty,
        rules_version=rules_version,
        thresholds=_registry(difficulty),
    )


class RequirementTag(ContractModel):
    id: RequirementTagId
    name: Text
    description: Text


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
