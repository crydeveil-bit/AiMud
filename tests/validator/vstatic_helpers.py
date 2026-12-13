"""T-M2 静态检查测试的共享辅助：合法的基础剧本 dict、修改器、断言辅助。

基础剧本 ``base()`` 对 ``static_checks(sc, SCALE)`` 零问题。结构：
- 幕 AT_one(0) / AT_two(1)；场景 SC_a、SC_b（normal，分属两幕）、SC_i（interrupt，AT_one）。
- 局部变量：KN_a__loc、FL_a__seen；局部事件 EV_a__ping；局部叠加段落 OV_a__o。
- 时钟：4 格；第 3、4 格各有一个征兆 tick 事件，第 4 格的事件以 fail 结局收尾。
- 档位 CS_a（3 档，1↑ → EV_cross）。
"""

from __future__ import annotations

import copy
from typing import Any

from aimud.contracts.config import SMALL_SCALE, ScaleConfig
from aimud.contracts.issues import Issue
from aimud.contracts.scenario import Scenario
from aimud.validator.static import static_checks

D = dict[str, Any]

SCALE = SMALL_SCALE.model_copy(
    update={
        "scenes": (1, 20),
        "actions": (1, 100),
        "acts": (1, 3),
        "ticks_per_act": (1, 10),
        "max_steps_per_act": 100,
        "max_interface_vars": 5,
    }
)

TRUE: D = {"op": "true"}


def v(text: str = "文本。") -> list[D]:
    return [{"when": None, "text": text}]


def vw(when: D, text: str = "条件文本。") -> list[D]:
    """带一个条件变体 + default。"""
    return [{"when": when, "text": text}, {"when": None, "text": "默认。"}]


def has(k: str) -> D:
    return {"op": "has", "k": k}


def neg(c: D) -> D:
    return {"op": "not", "arg": c}


def all_(*cs: D) -> D:
    return {"op": "all", "args": list(cs)}


def any_(*cs: D) -> D:
    return {"op": "any", "args": list(cs)}


def at(scene: str) -> D:
    return {"op": "at_scene", "scene": scene}


def flag_c(var: str, value: bool = True) -> D:
    return {"op": "flag", "var": var, "value": value}


def prog_c(var: str, cmp: str, value: int) -> D:
    return {"op": "progress_cmp", "var": var, "cmp": cmp, "value": value}


def grant(k: str) -> D:
    return {"type": "grant_knowledge", "k": k}


def move(scene: str) -> D:
    return {"type": "move_to", "scene": scene}


def enter(scene: str) -> D:
    return {"type": "enter_interrupt", "scene": scene}


EXIT: D = {"type": "exit_interrupt"}


def end(ending: str) -> D:
    return {"type": "end_scenario", "ending": ending}


def set_flag(var: str, value: bool = True) -> D:
    return {"type": "set_flag", "var": var, "value": value}


def set_prog(var: str, value: int) -> D:
    return {"type": "set_progress", "var": var, "value": value}


def block(
    effects: list[D] | None = None,
    *,
    cost: list[str] | None = None,
    text: list[D] | None = None,
    omen: bool = False,
) -> D:
    return {
        "effects": effects or [],
        "cost_tags": [{"var": c, "intensity": "mid"} for c in (cost or [])],
        "disposition_tags": [],
        "is_doom_omen": omen,
        "narration_seed": "种子",
        "text": text or v(),
    }


def action(
    aid: str,
    *,
    effects: list[D] | None = None,
    time: int = 1,
    once: bool = False,
    visible: D | None = None,
    enabled: D | None = None,
    label: list[D] | None = None,
    text: list[D] | None = None,
    cost: list[str] | None = None,
) -> D:
    return {
        "id": aid,
        "label": label or v("选项"),
        "visible_when": visible if visible is not None else TRUE,
        "enabled_when": enabled,
        "repeat": "once" if once else "repeatable",
        "check": None,
        "time_cost": time,
        "outcomes": [["success", block(effects, cost=cost, text=text)]],
        "tags": ["investigate"],
    }


def display(aid: str, *, visible: D | None = None, label: list[D] | None = None) -> D:
    return action(aid, time=0, visible=visible, label=label)


def event(
    eid: str,
    *,
    kind: str = "conditional",
    when: D | None = None,
    mode: str = "once",
    effects: list[D] | None = None,
    omen: bool = False,
    text: list[D] | None = None,
) -> D:
    cond = kind == "conditional"
    return {
        "id": eid,
        "act": "AT_one" if cond and "__" not in eid else None,
        "kind": kind,
        "when": (when if when is not None else flag_c("FL_rev", True)) if cond else None,
        "trigger_mode": mode if cond else None,
        "effects": effects or [],
        "cost_tags": [],
        "disposition_tags": [],
        "is_doom_omen": omen,
        "narration_seed": "事件种子",
        "text": text or v("事件。"),
    }


def _scene(sid: str, kind: str, act: str, actions: list[D]) -> D:
    return {
        "id": sid,
        "kind": kind,
        "act": act,
        "text": {"first_visit": v(f"{sid} 初访"), "revisit": v(f"{sid} 重访")},
        "actions": actions,
    }


def base() -> D:
    """合法基础剧本 dict（每次返回全新对象）。"""
    return {
        "meta": {
            "id": "vstatic_test",
            "title": "静态检查测试",
            "schema_version": "2.0",
            "difficulty": "D2",
            "seed": 1,
            "archetype": "investigation",
            "genre_shell": "都市异闻",
            "scale": "small",
            "style_profile": "weird",
        },
        "truth": {
            "entities": [{"id": "EN_a", "name": "守夜人", "aliases": [], "anchors": ["煤油灯"]}],
            "timeline": {
                "points": [{"id": "TM_t1", "label": "子夜前"}, {"id": "TM_t2", "label": "子夜后"}],
                "before": [["TM_t1", "TM_t2"]],
            },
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
                    "cost": "被取代",
                    "exploit_hint": "背对",
                }
            ],
            "agenda": "它想取代最后一个活人。",
            "twists": [{"id": "TW_a", "statement": "你才是守夜人", "reinterprets": ["FC_a"]}],
        },
        "qualities": {
            "knowledge": [
                {
                    "id": k,
                    "act": None if "__" in k else "AT_one",
                    "journal": "线索",
                    "fact_refs": ["FC_a"],
                    "note": "n",
                }
                for k in ("KN_a", "KN_b", "KN_a__loc")
            ],
            "progress": [
                {"id": "PG_main", "act": "AT_one", "min": 0, "max": 3, "initial": 0, "note": "主线"}
            ],
            "items": [
                {
                    "id": "IT_key",
                    "act": "AT_one",
                    "name": "钥匙",
                    "max": 2,
                    "initial": 0,
                    "note": "钥匙",
                }
            ],
            "flags": [
                {
                    "id": "FL_irr",
                    "act": "AT_one",
                    "reversible": False,
                    "initial": False,
                    "note": "不可逆",
                },
                {
                    "id": "FL_rev",
                    "act": "AT_one",
                    "reversible": True,
                    "initial": False,
                    "note": "可逆",
                },
                {"id": "FL_a__seen", "reversible": True, "initial": False, "note": "局部"},
            ],
            "tiered": [
                {
                    "id": "CS_a",
                    "kind": "cost",
                    "cost_class": "CC_mind",
                    "tiers": [{"index": i, "name": f"档{i}"} for i in range(3)],
                    "initial": 0,
                    "cross_events": [{"tier": 1, "direction": "up", "event": "EV_cross"}],
                    "note": "代价",
                }
            ],
        },
        "structure": {
            "start_scene": "SC_a",
            "acts": [
                {
                    "id": "AT_one",
                    "order": 0,
                    "interface_vars": [],
                    "entry_scenes": ["SC_a"],
                    "time": {"ticks": 4, "steps_per_tick": 2},
                    "clock": {
                        "ticks": [
                            {"tick": 1, "events": []},
                            {"tick": 2, "events": []},
                            {"tick": 3, "events": ["EV_t3"]},
                            {"tick": 4, "events": ["EV_t4"]},
                        ]
                    },
                },
                {
                    "id": "AT_two",
                    "order": 1,
                    "interface_vars": [],
                    "entry_scenes": ["SC_b"],
                    "time": {"ticks": 4, "steps_per_tick": 2},
                    "clock": {
                        "ticks": [
                            {"tick": 1, "events": []},
                            {"tick": 2, "events": []},
                            {"tick": 3, "events": ["EV_u3"]},
                            {"tick": 4, "events": ["EV_u4"]},
                        ]
                    },
                },
            ],
            "progress_spines": ["PG_main"],
            "archetype_data": {
                "archetype": "investigation",
                "conclusions": [],
                "choice_points": [],
            },
        },
        "scenes": [
            _scene(
                "SC_a",
                "normal",
                "AT_one",
                [
                    action("AC_a__wait"),
                    display("AC_a__look", visible=neg(has("KN_a"))),
                    action("AC_a__ask", effects=[enter("SC_i")]),
                    action(
                        "AC_a__peek",
                        visible=has("KN_a__loc"),
                        effects=[set_flag("FL_a__seen")],
                        text=vw(has("KN_a__loc")),
                    ),
                    action(
                        "AC_a__go",
                        once=True,
                        enabled=has("KN_b"),
                        effects=[
                            grant("KN_a"),
                            {"type": "advance_act", "act": "AT_two", "entry": "SC_b"},
                        ],
                    ),
                ],
            ),
            _scene("SC_b", "normal", "AT_two", [action("AC_b__wait")]),
            _scene("SC_i", "interrupt", "AT_one", [action("AC_i__leave", effects=[EXIT])]),
        ],
        "events": [
            event("EV_cross", kind="tier_cross"),
            event("EV_u3", kind="tick", omen=True),
            event("EV_u4", kind="tick", omen=True, effects=[end("ED_fail")]),
            event("EV_t3", kind="tick", omen=True),
            event("EV_t4", kind="tick", omen=True, effects=[end("ED_fail")]),
            event(
                "EV_a__ping",
                when=all_(at("SC_a"), has("KN_b")),
                effects=[grant("KN_a__loc")],
                text=vw(has("KN_a__loc")),
            ),
        ],
        "endings": [
            {
                "id": "ED_true",
                "meta": {"outcome": "escaped", "reward_class": "standard", "reward_key": "ED_true"},
                "type": "true_end",
                "text": v("真相。"),
            },
            {
                "id": "ED_fail",
                "meta": {"outcome": "dead", "reward_class": "none", "reward_key": "ED_fail"},
                "type": "fail",
                "text": v("失败。"),
            },
            {
                "id": "ED_safe",
                "meta": {"outcome": "escaped", "reward_class": "minor", "reward_key": "ED_safe"},
                "type": "survive",
                "text": v("幸存。"),
            },
        ],
        "overlays": [
            {
                "id": "OV_a__o",
                "scene": "SC_a",
                "when": has("KN_a__loc"),
                "order": 0,
                "text": "叠加段落。",
            }
        ],
    }


# ---------------------------------------------------------------- 修改辅助


def scene_of(d: D, sid: str) -> D:
    for s in d["scenes"]:
        if s["id"] == sid:
            return s  # type: ignore[no-any-return]
    raise KeyError(sid)


def action_of(d: D, aid: str) -> D:
    for s in d["scenes"]:
        for a in s["actions"]:
            if a["id"] == aid:
                return a  # type: ignore[no-any-return]
    raise KeyError(aid)


def event_of(d: D, eid: str) -> D:
    for e in d["events"]:
        if e["id"] == eid:
            return e  # type: ignore[no-any-return]
    raise KeyError(eid)


def success_block(a: D) -> D:
    return a["outcomes"][0][1]  # type: ignore[no-any-return]


# ---------------------------------------------------------------- 运行


def run(d: D, scale: ScaleConfig = SCALE) -> list[Issue]:
    sc = Scenario.model_validate(copy.deepcopy(d))
    return static_checks(sc, scale)


def codes_of(d: D, scale: ScaleConfig = SCALE) -> list[str]:
    return [i.code for i in run(d, scale)]
