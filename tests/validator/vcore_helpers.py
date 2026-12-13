"""T-M2 搜索 / 性质 / 核心测试的共享辅助：最小剧本构造器、空插件、状态查找。

只用公共 API；剧本只过 Pydantic（V1 / V2），不过 V3，直接喂给 ``search`` 用。
基础剧本约定：1 幕 AT_one；知识 KN_a / KN_b；可逆 flag FL_rev；结局 ED_true / ED_fail / ED_safe；
时钟最后一格有 tick 事件 ``EV_last``（``end_scenario(ED_fail)``，可选征兆），
使任何游戏都在时钟终点结束。
"""

from __future__ import annotations

import copy
import functools
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from aimud.contracts.analysis import Analysis
from aimud.contracts.archetypes import ArchetypePlugin
from aimud.contracts.config import SMALL_SCALE, MetricsConfig, ScaleConfig
from aimud.contracts.enums import Archetype, ScaleTier
from aimud.contracts.issues import Issue, Report
from aimud.contracts.migrations import migrate_v1_to_v2
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import LogicalKey, ScenarioIndex, State, build_index
from aimud.validator.search import Graph, search

D = dict[str, Any]

ROOT = Path(__file__).resolve().parents[2]
F1_DIR = ROOT / "fixtures" / "micro"

PERMISSIVE_SCALE = SMALL_SCALE.model_copy(
    update=dict(
        scenes=(0, 100),
        actions=(0, 1000),
        acts=(1, 4),
        ticks_per_act=(1, 100),
        max_steps_per_act=10000,
        max_tiered_vars=10,
        max_irreversible_flags=10,
        max_reversible_flags=10,
        max_effectful_once=100,
        max_knowledge=100,
        max_knowledge_per_act=100,
        max_interface_vars=10,
        state_budget_per_act=1_000_000,
        min_choice_points=0,
    )
)
NO_METRICS = MetricsConfig(tier=ScaleTier.small, thresholds=(), technical=True)


class NullPlugin:
    """满足 ``ArchetypePlugin`` 的空插件。"""

    archetype = Archetype.investigation

    def __init__(self, scale: ScaleConfig = PERMISSIVE_SCALE) -> None:
        self._scale = scale

    @property
    def scale(self) -> ScaleConfig:
        return self._scale

    def static_checks(self, sc: Scenario) -> list[Issue]:
        return []

    def graph_checks(self, sc: Scenario, idx: ScenarioIndex, analysis: Analysis) -> list[Issue]:
        return []

    def informed_choice(
        self, sc: Scenario, idx: ScenarioIndex, s: State, candidates: list[str]
    ) -> str | None:
        return None


NULL_PLUGIN: ArchetypePlugin = NullPlugin()

# ---------------------------------------------------------------- 条件 / 效果 / 行为

TRUE: D = {"op": "true"}


def variants(text: str) -> list[D]:
    return [{"when": None, "text": text}]


def c_clock(cmp: str, value: int) -> D:
    return {"op": "clock_cmp", "cmp": cmp, "value": value}


def c_has(k: str) -> D:
    return {"op": "has", "k": k}


def e_move(scene: str) -> D:
    return {"type": "move_to", "scene": scene}


def e_end(ending: str) -> D:
    return {"type": "end_scenario", "ending": ending}


def e_flag(var: str, value: bool) -> D:
    return {"type": "set_flag", "var": var, "value": value}


def e_grant(k: str) -> D:
    return {"type": "grant_knowledge", "k": k}


def block(effects: Iterable[D] = (), text: str = "结果。", omen: bool = False) -> D:
    return {
        "effects": list(effects),
        "cost_tags": [],
        "disposition_tags": [],
        "is_doom_omen": omen,
        "narration_seed": "种子",
        "text": variants(text),
    }


def action(
    aid: str,
    *,
    effects: Iterable[D] = (),
    time: int = 1,
    omen: bool = False,
    check: Sequence[str] | None = None,
    outcomes: dict[str, Iterable[D]] | None = None,
    visible: D | None = None,
    enabled: D | None = None,
    once: bool = False,
) -> D:
    """行为。无 ``check`` 时只有 success（effects 即其效果）；有 ``check`` 时
    ``outcomes`` 给各结果的效果（缺省为空效果）。"""
    order = ["success", "failure", "partial"]
    if check is None:
        blocks = {"success": block(effects, omen=omen)}
    else:
        outs = outcomes or {}
        blocks = {o: block(outs.get(o, ()), omen=omen) for o in check}
    return {
        "id": aid,
        "label": variants(f"选项 {aid}"),
        "visible_when": visible if visible is not None else TRUE,
        "enabled_when": enabled,
        "repeat": "once" if once else "repeatable",
        "check": (
            None
            if check is None
            else {"tag": "RQ_perception", "risk": "mid", "outcomes_allowed": list(check)}
        ),
        "time_cost": time,
        "outcomes": [[o, blocks[o]] for o in order if o in blocks],
        "tags": ["investigate"],
    }


def display(aid: str, *, visible: D | None = None) -> D:
    return action(aid, time=0, visible=visible)


# ---------------------------------------------------------------- 基础剧本


def mk(
    scenes: dict[str, list[D]],
    *,
    ticks: int = 4,
    sps: int = 1,
    omen_last: bool = False,
    events: Iterable[D] = (),
    tick_events: dict[int, list[str]] | None = None,
    overlays: Iterable[D] = (),
) -> D:
    """基础剧本 dict。``scenes`` 的第一个场景是 start_scene。"""
    first = next(iter(scenes))
    clock = {t: list(tick_events.get(t, [])) if tick_events else [] for t in range(1, ticks + 1)}
    clock[ticks] = [*clock[ticks], "EV_last"]
    last: D = {
        "id": "EV_last",
        "kind": "tick",
        "when": None,
        "trigger_mode": None,
        "effects": [e_end("ED_fail")],
        "cost_tags": [],
        "disposition_tags": [],
        "is_doom_omen": omen_last,
        "narration_seed": "种子",
        "text": variants("末班车驶离。"),
    }
    data: D = {
        "meta": {
            "id": "vcore_test",
            "title": "校验器测试",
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
                    "cost": "被取代",
                    "exploit_hint": "背行",
                }
            ],
            "agenda": "它想取代最后一个活人。",
            "twists": [{"id": "TW_a", "statement": "你才是守夜人", "reinterprets": ["FC_a"]}],
        },
        "qualities": {
            "knowledge": [{"id": k, "fact_refs": ["FC_a"], "note": "n"} for k in ("KN_a", "KN_b")],
            "progress": [],
            "items": [],
            "flags": [{"id": "FL_rev", "reversible": True, "initial": False, "note": "可逆"}],
            "tiered": [],
        },
        "time": {"ticks": ticks, "steps_per_tick": sps},
        "clock": {"ticks": [{"tick": t, "events": evs} for t, evs in clock.items()]},
        "structure": {
            "start_scene": first,
            "acts": [{"id": "AT_one", "order": 0, "interface_vars": []}],
            "progress_spines": [],
            "archetype_data": {
                "archetype": "investigation",
                "conclusions": [],
                "choice_points": [],
            },
        },
        "scenes": [
            {
                "id": sid,
                "kind": "normal",
                "act": "AT_one",
                "text": {
                    "first_visit": variants(f"{sid} 首访"),
                    "revisit": variants(f"{sid} 重访"),
                },
                "actions": acts,
            }
            for sid, acts in scenes.items()
        ],
        "events": [last, *events],
        "endings": [
            {"id": "ED_true", "type": "true_end", "text": variants("真相。")},
            {"id": "ED_fail", "type": "fail", "text": variants("失败。")},
            {"id": "ED_safe", "type": "survive", "text": variants("幸存。")},
        ],
        "overlays": list(overlays),
    }

    act = data["structure"]["acts"][0]
    act.update(time=data.pop("time"), clock=data.pop("clock"), entry_scenes=[first])
    for kn in data["qualities"]["knowledge"]:
        kn.update(act="AT_one", journal=kn["id"])
    data["qualities"]["flags"][0]["act"] = "AT_one"
    for event in data["events"]:
        if event["kind"] == "conditional" and "__" not in event["id"]:
            event.setdefault("act", "AT_one")
    for e, (out, reward) in zip(
        data["endings"],
        [("escaped", "standard"), ("dead", "none"), ("escaped", "minor")],
        strict=True,
    ):
        e.update(meta=dict(outcome=out, reward_class=reward, reward_key=e["id"]))
    return data


def build(d: D) -> tuple[Scenario, ScenarioIndex]:
    sc = Scenario.model_validate(copy.deepcopy(d))
    return sc, build_index(sc)


def run_search(d: D, budget: int = 1_000_000) -> Graph:
    sc, idx = build(d)
    g = Graph(sc, idx, PERMISSIVE_SCALE.model_copy(update={"state_budget_per_act": budget}))
    search(g)
    return g


def find(g: Graph, *, scene: str, step: int, ended: str | None = None, **flags: bool) -> LogicalKey:
    """按 (scene, step, ended, flags) 找唯一的逻辑状态键。flags 以 FL_ 名称（可缺省前缀）给出。"""
    want = {k if k.startswith("FL_") else f"FL_{k}": v for k, v in flags.items()}
    hits = []
    for k in g.nodes:
        s = g.state(k)
        if s.scene != scene or s.step != step or s.ended != ended:
            continue
        if all(s.flags[g.idx.flag_ids.index(f)] == v for f, v in want.items()):
            hits.append(k)
    assert len(hits) == 1, (scene, step, ended, want, len(hits))
    return hits[0]


@functools.lru_cache(maxsize=1)
def load_f1() -> tuple[Scenario, ScaleConfig, MetricsConfig]:
    raw = (F1_DIR / "migration_v2.json").read_bytes()
    r = migrate_v1_to_v2(
        (F1_DIR / "scenario.json").read_bytes(),
        raw,
        raw,
        old_scale=(F1_DIR / "scale.json").read_bytes(),
        old_metrics=(F1_DIR / "metrics.json").read_bytes(),
        validator_version="test",
        migrated_at="2026-12-13T00:00:00Z",
    )
    return r.scenario, r.scale, r.metrics


@functools.lru_cache(maxsize=1)
def f1_validated() -> tuple[Report, Analysis | None]:
    """F1 + 空插件的 validate 结果（缓存，只在测试里只读使用）。"""
    from aimud.validator.core import validate

    sc, scale, mets = load_f1()
    return validate(sc, scale, mets, NullPlugin(scale))
