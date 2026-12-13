"""契约测试公共夹具：最小合法 Scenario（通过 V1/V2）及各子模型的 dict 构造器。

所有构造器每次返回**新的** dict，测试里改一处再 ``model_validate`` 做正例 / 反例。
"""

import copy
from collections.abc import Callable
from typing import Any

import pytest

Builder = Callable[[], dict[str, Any]]


def variants(text: str) -> list[dict[str, Any]]:
    return [{"when": None, "text": text}]


def true_cond() -> dict[str, Any]:
    return {"op": "true"}


def outcome_block(**over: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "effects": [],
        "cost_tags": [],
        "disposition_tags": [],
        "is_doom_omen": False,
        "narration_seed": "一句话种子",
        "text": variants("结果文本。"),
    }
    d.update(over)
    return d


def display_action() -> dict[str, Any]:
    """纯展示行为：无检定、不耗时、可重复、单 success 且无效果。"""
    return {
        "id": "AC_start__look",
        "label": variants("环顾四周"),
        "visible_when": true_cond(),
        "enabled_when": None,
        "repeat": "repeatable",
        "check": None,
        "time_cost": 0,
        "outcomes": [["success", outcome_block()]],
        "tags": ["investigate"],
    }


def check_action() -> dict[str, Any]:
    """带检定的耗时行为（success / failure）。"""
    return {
        "id": "AC_start__search",
        "label": variants("搜查房间"),
        "visible_when": true_cond(),
        "enabled_when": None,
        "repeat": "repeatable",
        "check": {
            "tag": "RQ_perception",
            "risk": "mid",
            "outcomes_allowed": ["success", "failure"],
        },
        "time_cost": 1,
        "outcomes": [
            [
                "success",
                outcome_block(effects=[{"type": "grant_knowledge", "k": "KN_a"}]),
            ],
            ["failure", outcome_block(cost_tags=[{"var": "CS_sanity", "intensity": "light"}])],
        ],
        "tags": ["investigate", "risk"],
    }


def conditional_event() -> dict[str, Any]:
    return {
        "id": "EV_cond",
        "act": "AT_one",
        "kind": "conditional",
        "when": {"op": "has", "k": "KN_a"},
        "trigger_mode": "once",
        "effects": [{"type": "set_flag", "var": "FL_seen", "value": True}],
        "cost_tags": [],
        "disposition_tags": [],
        "is_doom_omen": False,
        "narration_seed": "条件事件",
        "text": variants("事件文本。"),
    }


def tick_event() -> dict[str, Any]:
    return {
        "id": "EV_tick1",
        "kind": "tick",
        "when": None,
        "trigger_mode": None,
        "effects": [{"type": "end_scenario", "ending": "ED_fail"}],
        "cost_tags": [],
        "disposition_tags": [],
        "is_doom_omen": True,
        "narration_seed": "时限已到",
        "text": variants("时限已到。"),
    }


def tier_cross_event() -> dict[str, Any]:
    return {
        "id": "EV_cs_up1",
        "kind": "tier_cross",
        "when": None,
        "trigger_mode": None,
        "effects": [],
        "cost_tags": [],
        "disposition_tags": [],
        "is_doom_omen": False,
        "narration_seed": "跨档",
        "text": variants("跨档文本。"),
    }


def tiered_def() -> dict[str, Any]:
    return {
        "id": "CS_sanity",
        "kind": "cost",
        "cost_class": "CC_mind",
        "tiers": [
            {"index": 0, "name": "清醒"},
            {"index": 1, "name": "动摇"},
            {"index": 2, "name": "崩坏"},
        ],
        "initial": 0,
        "cross_events": [{"tier": 1, "direction": "up", "event": "EV_cs_up1"}],
        "note": "理智",
    }


def progress_def() -> dict[str, Any]:
    return {"id": "PG_main", "act": "AT_one", "min": 0, "max": 3, "initial": 0, "note": "主线"}


def item_def() -> dict[str, Any]:
    return {"id": "IT_key", "act": "AT_one", "name": "钥匙", "max": 1, "initial": 0, "note": "钥匙"}


def flag_def() -> dict[str, Any]:
    return {"id": "FL_seen", "act": "AT_one", "reversible": False, "initial": False, "note": "见过"}


def check_def() -> dict[str, Any]:
    return {"tag": "RQ_perception", "risk": "mid", "outcomes_allowed": ["success", "failure"]}


def scenario() -> dict[str, Any]:
    """最小合法剧本（通过 V1/V2，不要求通过 V3）。"""
    return {
        "meta": {
            "id": "mini",
            "title": "最小剧本",
            "schema_version": "2.0",
            "difficulty": "D2",
            "seed": 1,
            "archetype": "investigation",
            "genre_shell": "都市异闻",
            "scale": "small",
            "style_profile": "weird",
        },
        "truth": {
            "entities": [
                {"id": "EN_a", "name": "守夜人", "aliases": ["老周"], "anchors": ["煤油灯"]}
            ],
            "timeline": {"points": [{"id": "TM_t1", "label": "子夜"}], "before": []},
            "facts": [
                {
                    "id": "FC_a",
                    "entity": "EN_a",
                    "attr": "state",
                    "value": "已死",
                    "time": "TM_t1",
                    "statement": "守夜人在子夜前已经死了。",
                    "spoiler_terms": ["已死"],
                }
            ],
            "laws": [
                {
                    "id": "LW_a",
                    "statement": "夜里不可回头",
                    "cost": "回头者被取代",
                    "exploit_hint": "背对行走",
                }
            ],
            "agenda": "它想取代最后一个活人。",
            "twists": [{"id": "TW_a", "statement": "你才是守夜人", "reinterprets": ["FC_a"]}],
        },
        "qualities": {
            "knowledge": [
                {
                    "id": "KN_a",
                    "act": "AT_one",
                    "journal": "已死",
                    "fact_refs": ["FC_a"],
                    "note": "守夜人已死",
                }
            ],
            "progress": [progress_def()],
            "items": [item_def()],
            "flags": [flag_def()],
            "tiered": [tiered_def()],
        },
        "structure": {
            "start_scene": "SC_start",
            "acts": [
                {
                    "id": "AT_one",
                    "entry_scenes": ["SC_start"],
                    "time": {"ticks": 1, "steps_per_tick": 3},
                    "clock": {"ticks": [{"tick": 1, "events": ["EV_tick1"]}]},
                    "order": 0,
                    "interface_vars": [],
                }
            ],
            "progress_spines": ["PG_main"],
            "archetype_data": {
                "archetype": "investigation",
                "conclusions": [
                    {
                        "id": "CN_a",
                        "statement": "守夜人已死",
                        "fact_refs": ["FC_a"],
                        "support_sets": [["KN_a"]],
                    }
                ],
                "choice_points": [],
            },
        },
        "scenes": [
            {
                "id": "SC_start",
                "kind": "normal",
                "act": "AT_one",
                "text": {
                    "first_visit": variants("你站在门房里。"),
                    "revisit": variants("门房依旧。"),
                },
                "actions": [display_action(), check_action()],
            }
        ],
        "events": [tick_event(), tier_cross_event()],
        "endings": [
            {
                "id": "ED_true",
                "meta": {"reward_key": "ED_true", "outcome": "escaped", "reward_class": "standard"},
                "type": "true_end",
                "text": variants("真相。"),
            },
            {
                "id": "ED_fail",
                "meta": {"reward_key": "ED_fail", "outcome": "dead", "reward_class": "none"},
                "type": "fail",
                "text": variants("失败。"),
            },
            {
                "id": "ED_safe",
                "meta": {"reward_key": "ED_safe", "outcome": "escaped", "reward_class": "minor"},
                "type": "survive",
                "text": variants("幸存。"),
            },
        ],
        "overlays": [
            {
                "id": "OV_start__a",
                "scene": "SC_start",
                "when": true_cond(),
                "order": 0,
                "text": "灯在摇。",
            }
        ],
    }


_BUILDERS: dict[str, Builder] = {
    "scenario": scenario,
    "display_action": display_action,
    "check_action": check_action,
    "block": outcome_block,
    "conditional_event": conditional_event,
    "tick_event": tick_event,
    "tier_cross_event": tier_cross_event,
    "tiered": tiered_def,
    "progress": progress_def,
    "item": item_def,
    "flag": flag_def,
    "check": check_def,
}


@pytest.fixture
def builders() -> dict[str, Builder]:
    """名称 -> 返回全新 dict 的构造器。"""
    return {k: (lambda f=f: copy.deepcopy(f())) for k, f in _BUILDERS.items()}  # type: ignore[misc]


@pytest.fixture
def scenario_dict() -> Builder:
    return scenario


@pytest.fixture(scope="session")
def migrated():
    from pathlib import Path

    from aimud.contracts.migrations import migrate_v1_to_v2

    def load(name):
        directory = Path(__file__).resolve().parents[2] / "fixtures" / name
        raw = (directory / "migration_v2.json").read_bytes()
        return migrate_v1_to_v2(
            (directory / "scenario.json").read_bytes(),
            raw,
            raw,
            old_scale=(directory / "scale.json").read_bytes() if name == "micro" else None,
            old_metrics=(directory / "metrics.json").read_bytes() if name == "micro" else None,
            validator_version="test",
            migrated_at="2026-12-13T00:00:00Z",
        )

    return {name: load(name) for name in ("micro", "handwritten")}
