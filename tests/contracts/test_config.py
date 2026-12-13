"""配置常量与 C0 13.1–13.3 逐项一致。"""

from decimal import Decimal

import pytest

from aimud.contracts.config import (
    ACTS_TEST_SCALE,
    MEDIUM_SCALE,
    REQUIREMENT_TAGS,
    SMALL_SCALE,
    MetricsConfig,
    ScaleConfig,
    release_metrics_config,
)
from aimud.contracts.enums import Difficulty, ScaleTier

SMALL_METRICS = release_metrics_config(ScaleTier.small, Difficulty.D3, "2.0")


@pytest.mark.parametrize(
    ("cfg", "expected"),
    [
        (
            SMALL_SCALE,
            dict(
                tier=ScaleTier.small,
                acts=(1, 1),
                max_knowledge_per_act=25,
                max_interface_vars=0,
                requires_cross_act_cp=False,
                act_state_target=150000,
                edge_budget_per_act=4000000,
                scenes=(8, 12),
                actions=(60, 100),
                ticks_per_act=(4, 6),
                max_steps_per_act=24,
                max_tiered_vars=2,
                max_irreversible_flags=8,
                max_reversible_flags=4,
                max_effectful_once=12,
                max_knowledge=25,
                state_budget_per_act=1_000_000,
                redundancy_key=2,
                redundancy_final=3,
                min_choice_points=2,
            ),
        ),
        (
            MEDIUM_SCALE,
            dict(
                tier=ScaleTier.medium,
                acts=(3, 4),
                max_knowledge_per_act=12,
                max_interface_vars=5,
                requires_cross_act_cp=True,
                act_state_target=150000,
                edge_budget_per_act=4000000,
                scenes=(20, 30),
                actions=(200, 300),
                ticks_per_act=(4, 6),
                max_steps_per_act=18,
                max_tiered_vars=3,
                max_irreversible_flags=8,
                max_reversible_flags=2,
                max_effectful_once=6,
                max_knowledge=60,
                state_budget_per_act=1_000_000,
                redundancy_key=3,
                redundancy_final=3,
                min_choice_points=3,
            ),
        ),
        (
            ACTS_TEST_SCALE,
            dict(
                tier=ScaleTier.acts_test,
                acts=(2, 3),
                max_knowledge_per_act=8,
                max_interface_vars=3,
                requires_cross_act_cp=False,
                act_state_target=None,
                edge_budget_per_act=400000,
                scenes=(4, 10),
                actions=(15, 60),
                ticks_per_act=(2, 4),
                max_steps_per_act=12,
                max_tiered_vars=2,
                max_irreversible_flags=6,
                max_reversible_flags=2,
                max_effectful_once=6,
                max_knowledge=12,
                state_budget_per_act=100000,
                redundancy_key=1,
                redundancy_final=1,
                min_choice_points=1,
            ),
        ),
    ],
)
def test_scale_values(cfg: ScaleConfig, expected: dict[str, object]) -> None:
    assert cfg.model_dump() == expected | dict(
        max_hooks=1, max_entry_bindings=0, max_step_branches=256
    )


@pytest.mark.parametrize("cfg", [SMALL_SCALE, MEDIUM_SCALE, ACTS_TEST_SCALE])
def test_scale_json_roundtrip(cfg: ScaleConfig) -> None:
    assert ScaleConfig.model_validate_json(cfg.model_dump_json()) == cfg


# name, kind, min, max
SMALL_METRIC_TABLE = [
    ("option_density", "hard", 3, 7),
    ("meaningful_ratio", "hard", 0.35, None),
    ("display_ratio", "hard", None, 0.10),
    ("info_drought_p90", "hard", None, 5),
    ("clock_pressure", "hard", 0.40, 0.75),
    ("knowledge_gap", "hard", 0.40, None),
    ("informed_true_rate", "hard", 0.50, None),
    ("luck_dependency", "hard", None, 3),
    ("ending_diversity", "soft", 3, None),
    ("route_diversity", "soft", None, None),
    ("cost_dilemmas", "soft", 2, None),
    ("mid_divergence", "soft", None, None),
    ("safe_min_turns", "soft", 8, None),
    ("timeout_silent_turns", "soft", None, None),
    ("act_states_max", "soft", None, None),
    ("weak_informed_true_rate", "hard", 0.30, None),
    ("strong_knowledge_gap", "hard", 0.25, None),
    ("hook_knowledge_gap", "soft", None, None),
    ("turn_chars_p95", "hard", None, 350),
    ("survive_floor_ratio", "soft", None, None),
]


def test_small_metrics_table() -> None:
    assert SMALL_METRICS.tier == ScaleTier.small
    assert len(SMALL_METRICS.thresholds) == 20
    got = [(t.name, t.kind, t.min, t.max) for t in SMALL_METRICS.thresholds]
    assert got == [
        tuple(Decimal(str(v)) if isinstance(v, float) else v for v in row)
        for row in SMALL_METRIC_TABLE
    ]
    assert SMALL_METRICS.sim_runs == 500
    assert SMALL_METRICS.sim_seed == 20261211
    assert MetricsConfig.model_validate_json(SMALL_METRICS.model_dump_json()) == SMALL_METRICS


def test_requirement_tags() -> None:
    got = [(t.id, t.name, t.description) for t in REQUIREMENT_TAGS]
    assert got == [
        ("RQ_perception", "敏锐观察", "察觉细节、异样与隐藏之物"),
        ("RQ_stealth", "潜行", "不被察觉地行动或接近"),
        ("RQ_persuasion", "交涉", "说服、套话、安抚或施压"),
        ("RQ_physique", "体魄", "力量、耐力与承受伤害"),
        ("RQ_lore", "博识", "民俗、典籍、学识与旧事"),
        ("RQ_will", "意志", "抵抗恐惧、诱惑与认知侵蚀"),
        ("RQ_finesse", "灵巧", "手上功夫：开锁、摸取、精细操作"),
        ("RQ_intuition", "直觉", "凭直觉判断人与局势"),
    ]


@pytest.mark.parametrize(
    "update",
    [
        {"max_knowledge": -1},
        {"scenes": (-1, 5)},
        {"ticks_per_act": (4, -2)},
        {"state_budget_per_act": -5},
    ],
)
def test_scale_negative_rejected(update: dict[str, object]) -> None:
    from pydantic import ValidationError

    from aimud.contracts.issues import ALL_CODES

    with pytest.raises(ValidationError) as ei:
        ScaleConfig.model_validate({**SMALL_SCALE.model_dump(), **update})
    assert ei.value.errors()[0]["type"] == "greater_than_equal"
    assert all(e["type"] not in ALL_CODES for e in ei.value.errors())


def test_scale_reversible_flags_required_and_nonneg() -> None:
    from pydantic import ValidationError

    d = SMALL_SCALE.model_dump()
    del d["max_reversible_flags"]
    with pytest.raises(ValidationError) as ei:
        ScaleConfig.model_validate(d)
    assert [e["type"] for e in ei.value.errors()] == ["missing"]
    assert (
        list(ScaleConfig.model_fields).index("max_reversible_flags")
        == list(ScaleConfig.model_fields).index("max_irreversible_flags") + 1
    )
    with pytest.raises(ValidationError) as ei2:
        ScaleConfig.model_validate({**SMALL_SCALE.model_dump(), "max_reversible_flags": -1})
    assert ei2.value.errors()[0]["type"] == "greater_than_equal"


def test_metrics_negative_rejected() -> None:
    from pydantic import ValidationError

    d = SMALL_METRICS.model_dump()
    for k in ("sim_runs", "sim_seed"):
        with pytest.raises(ValidationError) as ei:
            MetricsConfig.model_validate({**d, k: -1})
        assert ei.value.errors()[0]["type"] == "greater_than_equal"
