"""调查插件测试的共享辅助：基于 F1 的剧本 dict 变异、手工 Analysis 构造。

只用公共 API 与 ``aimud.contracts``；构造 State 时用 ``aimud.interpreter.initial_state``。
"""

from __future__ import annotations

import copy
import dataclasses
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

import aimud.interpreter as interp
from aimud.contracts.analysis import Analysis, Edge, PathUsage, TextUsage
from aimud.contracts.config import ScaleConfig
from aimud.contracts.entry import EntryContext
from aimud.contracts.enums import Outcome
from aimud.contracts.interpreter_api import MenuItem
from aimud.contracts.issues import Issue
from aimud.contracts.migrations import migrate_v1_to_v2
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import (
    LogicalKey,
    ScenarioIndex,
    State,
    build_index,
    knowledge_mask,
    logical_key,
)

D = dict[str, Any]

FIX = Path(__file__).resolve().parents[2] / "fixtures" / "micro"

_SUPPLEMENT = (FIX / "migration_v2.json").read_bytes()
_MIGRATED = migrate_v1_to_v2(
    (FIX / "scenario.json").read_bytes(),
    _SUPPLEMENT,
    _SUPPLEMENT,
    old_scale=(FIX / "scale.json").read_bytes(),
    old_metrics=(FIX / "metrics.json").read_bytes(),
    validator_version="test",
    migrated_at="2026-12-13T00:00:00Z",
)
_F1: D = _MIGRATED.scenario.model_dump(mode="json", by_alias=True)
F1_SCALE = _MIGRATED.scale


def f1_dict() -> D:
    """F1 剧本的全新 dict 副本。"""
    return copy.deepcopy(_F1)


def build(mutate: Callable[[D], None] | None = None) -> Scenario:
    d = f1_dict()
    if mutate is not None:
        mutate(d)
    return Scenario.model_validate(d)


def scale(**over: Any) -> ScaleConfig:
    return F1_SCALE.model_copy(update=over)


def codes(issues: Iterable[Issue]) -> list[str]:
    return [i.code for i in issues]


def of(issues: Iterable[Issue], code: str) -> list[Issue]:
    return [i for i in issues if i.code == code]


def action(d: D, action_id: str) -> D:
    for s in d["scenes"]:
        for a in s["actions"]:
            if a["id"] == action_id:
                return a  # type: ignore[no-any-return]
    raise KeyError(action_id)


def event(d: D, event_id: str) -> D:
    for e in d["events"]:
        if e["id"] == event_id:
            return e  # type: ignore[no-any-return]
    raise KeyError(event_id)


def cp(d: D, cp_id: str) -> D:
    for c in d["structure"]["archetype_data"]["choice_points"]:
        if c["id"] == cp_id:
            return c  # type: ignore[no-any-return]
    raise KeyError(cp_id)


def conclusion(d: D, cn_id: str) -> D:
    for c in d["structure"]["archetype_data"]["conclusions"]:
        if c["id"] == cn_id:
            return c  # type: ignore[no-any-return]
    raise KeyError(cn_id)


def flag_def(d: D, flag_id: str) -> D:
    for f in d["qualities"]["flags"]:
        if f["id"] == flag_id:
            return f  # type: ignore[no-any-return]
    raise KeyError(flag_id)


def effects_of(a: D) -> list[D]:
    """行为第一个结果的 effects 列表（可原地修改）。"""
    return a["outcomes"][0][1]["effects"]  # type: ignore[no-any-return]


def flag_cond(var: str, value: bool) -> D:
    return {"op": "flag", "var": var, "value": value}


def has_cond(k: str) -> D:
    return {"op": "has", "k": k}


def all_cond(*args: D) -> D:
    return {"op": "all", "args": list(args)}


# ------------------------------------------------------------------ 手工 Analysis


def base_state(sc: Scenario) -> tuple[ScenarioIndex, State]:
    idx = build_index(sc)
    return idx, interp.initial_state(sc, idx)


def state_at(
    sc: Scenario, scene: str, knowledge: Iterable[str] = (), **replace: Any
) -> tuple[ScenarioIndex, State]:
    idx, s0 = base_state(sc)
    s = dataclasses.replace(s0, scene=scene, knowledge=knowledge_mask(idx, knowledge), **replace)
    return idx, s


def menu_of(actions: Iterable[str], enabled: bool | Mapping[str, bool] = True) -> list[MenuItem]:
    out: list[MenuItem] = []
    for a in actions:
        en = enabled if isinstance(enabled, bool) else enabled.get(a, True)
        out.append(MenuItem(action=a, enabled=en, label=a))
    return out


def edge(
    action_id: str,
    target: LogicalKey,
    events: tuple[str, ...] = (),
    outcome: Outcome = Outcome.success,
) -> Edge:
    return Edge(
        action=action_id,
        outcome=outcome,
        trace=(),
        target=target,
        events_fired=events,
        ended=None,
        advanced=False,
        terminated_by=None,
    )


def analysis(
    states: Iterable[State],
    *,
    menus: Mapping[LogicalKey, list[MenuItem]] | None = None,
    edges: Mapping[LogicalKey, list[Edge]] | None = None,
    reach_scenes: Mapping[LogicalKey, frozenset[str]] | None = None,
    reach_events: Mapping[LogicalKey, frozenset[str]] | None = None,
    path_usage: list[PathUsage] | None = None,
    dist_true: Mapping[LogicalKey, int] | None = None,
    dist_safe: Mapping[LogicalKey, int] | None = None,
    baseline: set[LogicalKey] | None = None,
    entries: tuple[tuple[EntryContext, LogicalKey], ...] = (),
) -> Analysis:
    """小图按传入状态顺序遍历，未指定的距离视为不可达。"""
    st = {logical_key(s): s for s in states}
    paths = tuple(path_usage or ())

    class Graph:
        state_count = len(st)
        act_state_counts = (state_count,)
        act_synthetic_counts = (0,)
        entry_keys = entries or ((EntryContext(), next(iter(st))),)
        path_usage = paths
        text_usage: tuple[TextUsage, ...] = ()

        def keys(self) -> Iterable[LogicalKey]:
            return st.keys()

        def in_baseline(self, k: LogicalKey) -> bool:
            return baseline is None or k in baseline

        def sources(self, k: LogicalKey) -> frozenset[EntryContext]:
            return frozenset(ctx for ctx, root in self.entry_keys if k == root)

        def state(self, k: LogicalKey) -> State:
            return st[k]

        def edges(self, k: LogicalKey) -> list[Edge]:
            return (edges or {}).get(k, [])

        def menu(self, k: LogicalKey) -> list[MenuItem]:
            return (menus or {}).get(k, [])

        def dist_true(self, k: LogicalKey) -> int | None:
            return (dist_true or {}).get(k)

        def dist_act_true(self, k: LogicalKey) -> int | None:
            return self.dist_true(k)

        def dist_safe(self, k: LogicalKey) -> int | None:
            return (dist_safe or {}).get(k)

        def reach_scenes(self, k: LogicalKey) -> frozenset[str]:
            return (reach_scenes or {}).get(k, frozenset())

        def reach_events(self, k: LogicalKey) -> frozenset[str]:
            return (reach_events or {}).get(k, frozenset())

    return Graph()


def usage(knowledge: str, *srcs: str, effective: bool = True) -> list[PathUsage]:
    return [PathUsage(knowledge=knowledge, src=s, effective=effective) for s in srcs]
