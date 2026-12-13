"""解释器测试的共享辅助：最小剧本 dict 构造器、可脚本化的桩 oracle、build 辅助。

只用公共 API 与 ``aimud.contracts``；不导入 ``aimud.oracle``。
剧本只经过 Pydantic（V1 / V2）校验，V3 违规剧本可以构造，用来触发运行时故障。

基础剧本（``base()``）结构：
- 3 幕：AT_one(0) / AT_two(1) / AT_three(2)
- 场景：SC_a、SC_b（normal，AT_one）；SC_c（normal，AT_two）；SC_d（normal，AT_three）；
  SC_i、SC_j（interrupt，AT_one）。场景初始无行为，测试按需 ``add_actions``。
- 知识 KN_a / KN_b / KN_c；进度 PG_main（0..3）；物品 IT_key（max 2）；
  标记 FL_irr（不可逆）/ FL_rev（可逆）；
- 档位：CS_a（3 档，跨档 1↑ → EV_a_up1，2↑ 无绑定事件）、CS_s（2 档，初始 1，已饱和）、
  DP_a（5 档，初始 2；2↓ → EV_dp_dn2、1↓ → EV_dp_dn1、3↑ → EV_dp_up3、4↑ → EV_dp_up4）
- 时间：4 格 × 每格 3 步；``clock`` 每格事件默认为空，用 ``set_tick`` 填。
"""

from __future__ import annotations

import copy
import dataclasses
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

import aimud.interpreter as interp
from aimud.contracts.enums import OUTCOME_ORDER, Outcome
from aimud.contracts.interpreter_api import ScenarioFault, StepResult
from aimud.contracts.migrations import MigrationResult, migrate_v1_to_v2
from aimud.contracts.oracle import AppliedModifier, CheckQuery, CostQuery, DispositionQuery
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import ScenarioIndex, State, build_index, knowledge_mask

D = dict[str, Any]
Query = CheckQuery | CostQuery | DispositionQuery

# ---------------------------------------------------------------- 文本 / 条件 / 效果


def variants(text: str) -> list[D]:
    return [{"when": None, "text": text}]


def vlist(*pairs: tuple[D | None, str]) -> list[D]:
    """多变体列表：``vlist((cond, "甲"), (None, "默认"))``，最后一项应是 default。"""
    return [{"when": c, "text": t} for c, t in pairs]


TRUE: D = {"op": "true"}


def c_has(k: str) -> D:
    return {"op": "has", "k": k}


def c_not(c: D) -> D:
    return {"op": "not", "arg": c}


def c_all(*cs: D) -> D:
    return {"op": "all", "args": list(cs)}


def c_any(*cs: D) -> D:
    return {"op": "any", "args": list(cs)}


def c_flag(var: str, value: bool = True) -> D:
    return {"op": "flag", "var": var, "value": value}


def c_prog(var: str, cmp: str, value: int) -> D:
    return {"op": "progress_cmp", "var": var, "cmp": cmp, "value": value}


def c_tier(var: str, cmp: str, value: int) -> D:
    return {"op": "tier_cmp", "var": var, "cmp": cmp, "value": value}


def c_scene(scene: str) -> D:
    return {"op": "at_scene", "scene": scene}


def e_grant(k: str) -> D:
    return {"type": "grant_knowledge", "k": k}


def e_set_prog(var: str, value: int) -> D:
    return {"type": "set_progress", "var": var, "value": value}


def e_add_prog(var: str, delta: int) -> D:
    return {"type": "add_progress", "var": var, "delta": delta}


def e_give(var: str, count: int = 1) -> D:
    return {"type": "give_item", "var": var, "count": count}


def e_take(var: str, count: int = 1) -> D:
    return {"type": "take_item", "var": var, "count": count}


def e_flag(var: str, value: bool) -> D:
    return {"type": "set_flag", "var": var, "value": value}


def e_move(scene: str) -> D:
    return {"type": "move_to", "scene": scene}


def e_enter(scene: str) -> D:
    return {"type": "enter_interrupt", "scene": scene}


def e_exit() -> D:
    return {"type": "exit_interrupt"}


def e_advance(act: str = "AT_two", entry: str = "SC_c") -> D:
    return {"type": "advance_act", "act": act, "entry": entry}


def e_end(ending: str) -> D:
    return {"type": "end_scenario", "ending": ending}


# ---------------------------------------------------------------- 行为 / 事件


def _cost_tag(t: str | tuple[str, str]) -> D:
    var, inten = (t, "mid") if isinstance(t, str) else t
    return {"var": var, "intensity": inten}


def _disp_tag(t: tuple[str, str] | tuple[str, str, str]) -> D:
    var, direction = t[0], t[1]
    inten = t[2] if len(t) == 3 else "mid"
    return {"var": var, "direction": direction, "intensity": inten}


def block(
    effects: Iterable[D] = (),
    cost: Iterable[str | tuple[str, str]] = (),
    disp: Iterable[tuple[str, str] | tuple[str, str, str]] = (),
    text: list[D] | str = "结果文本。",
    omen: bool = False,
) -> D:
    return {
        "effects": list(effects),
        "cost_tags": [_cost_tag(t) for t in cost],
        "disposition_tags": [_disp_tag(t) for t in disp],
        "is_doom_omen": omen,
        "narration_seed": "种子",
        "text": variants(text) if isinstance(text, str) else text,
    }


def action(
    aid: str,
    *,
    effects: Iterable[D] = (),
    cost: Iterable[str | tuple[str, str]] = (),
    disp: Iterable[tuple[str, str] | tuple[str, str, str]] = (),
    text: list[D] | str = "结果文本。",
    time: int = 1,
    check: Sequence[str] | None = None,
    outcomes: dict[str, D] | None = None,
    once: bool = False,
    visible: D | None = None,
    enabled: D | None = None,
    label: list[D] | str | None = None,
) -> D:
    """行为。``check`` 给 outcomes_allowed（如 ``["success", "failure"]``）；
    ``effects/cost/disp/text`` 描述 success 结果，其余结果用 ``outcomes`` 覆盖，缺省补空块。"""
    blocks: dict[str, D] = {}
    if check is None:
        blocks["success"] = block(effects, cost, disp, text)
    else:
        for o in check:
            blocks[o] = block()
        blocks["success"] = block(effects, cost, disp, text)
    if outcomes:
        blocks.update(outcomes)
    order = [o.value for o in OUTCOME_ORDER]
    lab = label if label is not None else f"选项 {aid}"
    return {
        "id": aid,
        "label": variants(lab) if isinstance(lab, str) else lab,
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


def display(aid: str, *, visible: D | None = None, label: list[D] | str | None = None) -> D:
    """纯展示行为：无检定、不耗时、可重复、无效果。"""
    return action(aid, time=0, visible=visible, label=label)


def event(
    eid: str,
    *,
    kind: str = "conditional",
    act: str = "AT_one",
    when: D | None = None,
    mode: str = "once",
    effects: Iterable[D] = (),
    cost: Iterable[str | tuple[str, str]] = (),
    disp: Iterable[tuple[str, str] | tuple[str, str, str]] = (),
    text: list[D] | str = "事件文本。",
    omen: bool = False,
) -> D:
    cond = kind == "conditional"
    if cond and when is None:
        raise ValueError("conditional 事件必须给 when")
    b = block(effects, cost, disp, text, omen)
    return {
        "id": eid,
        **({"act": act} if cond and "__" not in eid else {}),
        "kind": kind,
        "when": when if cond else None,
        "trigger_mode": mode if cond else None,
        "effects": b["effects"],
        "cost_tags": b["cost_tags"],
        "disposition_tags": b["disposition_tags"],
        "is_doom_omen": omen,
        "narration_seed": "事件种子",
        "text": b["text"],
    }


def tick_event(eid: str, **kw: Any) -> D:
    return event(eid, kind="tick", **kw)


def cross_event(eid: str, **kw: Any) -> D:
    return event(eid, kind="tier_cross", **kw)


# ---------------------------------------------------------------- 基础剧本


def _tiers(n: int) -> list[D]:
    return [{"index": i, "name": f"档{i}"} for i in range(n)]


def _scene(sid: str, kind: str, act: str, first: str) -> D:
    return {
        "id": sid,
        "kind": kind,
        "act": act,
        "text": {"first_visit": variants(first), "revisit": variants(first + "（重访）")},
        "actions": [],
    }


def _act(aid: str, order: int, entry: str) -> D:
    return {
        "id": aid,
        "order": order,
        "entry_scenes": [entry],
        "interface_vars": [],
        "time": {"ticks": 4, "steps_per_tick": 3},
        "clock": {"ticks": [{"tick": t, "events": []} for t in (1, 2, 3, 4)]},
    }


def _ending(eid: str, kind: str, text: str, outcome: str, reward: str) -> D:
    return {
        "id": eid,
        "type": kind,
        "text": variants(text),
        "meta": {"reward_key": eid, "outcome": outcome, "reward_class": reward},
    }


def base() -> D:
    """基础剧本 dict（每次返回全新对象）。"""
    return {
        "meta": {
            "id": "interp_test",
            "title": "解释器测试",
            "schema_version": "2.0",
            "difficulty": "D1",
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
                {"id": k, "act": "AT_one", "journal": k, "fact_refs": ["FC_a"], "note": "n"}
                for k in _KN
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
            ],
            "tiered": [
                {
                    "id": "CS_a",
                    "cost_class": "CC_mind",
                    "kind": "cost",
                    "tiers": _tiers(3),
                    "initial": 0,
                    "cross_events": [{"tier": 1, "direction": "up", "event": "EV_a_up1"}],
                    "note": "代价a",
                },
                {
                    "id": "CS_s",
                    "cost_class": "CC_body",
                    "kind": "cost",
                    "tiers": _tiers(2),
                    "initial": 1,
                    "cross_events": [],
                    "note": "已饱和",
                },
                {
                    "id": "DP_a",
                    "disp_class": "DC_folk",
                    "polarity": "positive_up",
                    "kind": "disposition",
                    "tiers": _tiers(5),
                    "initial": 2,
                    "cross_events": [
                        {"tier": 1, "direction": "down", "event": "EV_dp_dn1"},
                        {"tier": 2, "direction": "down", "event": "EV_dp_dn2"},
                        {"tier": 3, "direction": "up", "event": "EV_dp_up3"},
                        {"tier": 4, "direction": "up", "event": "EV_dp_up4"},
                    ],
                    "note": "态度a",
                },
            ],
        },
        "structure": {
            "start_scene": "SC_a",
            "acts": [
                _act("AT_one", 0, "SC_a"),
                _act("AT_two", 1, "SC_c"),
                _act("AT_three", 2, "SC_d"),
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
            _scene("SC_a", "normal", "AT_one", "甲厅"),
            _scene("SC_b", "normal", "AT_one", "乙厅"),
            _scene("SC_c", "normal", "AT_two", "丙厅"),
            _scene("SC_d", "normal", "AT_three", "丁厅"),
            _scene("SC_i", "interrupt", "AT_one", "打断一"),
            _scene("SC_j", "interrupt", "AT_one", "打断二"),
        ],
        "events": [
            cross_event("EV_a_up1"),
            cross_event("EV_dp_dn1"),
            cross_event("EV_dp_dn2"),
            cross_event("EV_dp_up3"),
            cross_event("EV_dp_up4"),
        ],
        "endings": [
            _ending("ED_true", "true_end", "真相。", "escaped", "standard"),
            _ending("ED_fail", "fail", "失败。", "dead", "none"),
            _ending("ED_safe", "survive", "幸存。", "escaped", "minor"),
        ],
        "overlays": [],
    }


_KN = ("KN_a", "KN_b", "KN_c")


# ---------------------------------------------------------------- dict 修改辅助


def scene_of(d: D, sid: str) -> D:
    for s in d["scenes"]:
        if s["id"] == sid:
            return s  # type: ignore[no-any-return]
    raise KeyError(sid)


def add_actions(d: D, sid: str, *actions: D) -> D:
    scene_of(d, sid)["actions"].extend(actions)
    return d


def add_events(d: D, *events: D) -> D:
    d["events"].extend(events)
    return d


def set_tick(d: D, tick: int, *event_ids: str, act: int = 0) -> D:
    for t in d["structure"]["acts"][act]["clock"]["ticks"]:
        if t["tick"] == tick:
            t["events"] = list(event_ids)
            return d
    raise KeyError(tick)


def add_overlay(d: D, oid: str, scene: str, when: D, order: int, text: str) -> D:
    d["overlays"].append({"id": oid, "scene": scene, "when": when, "order": order, "text": text})
    return d


def set_scene_text(
    d: D, sid: str, first: list[D] | None = None, revisit: list[D] | None = None
) -> D:
    sc = scene_of(d, sid)
    if first is not None:
        sc["text"]["first_visit"] = first
    if revisit is not None:
        sc["text"]["revisit"] = revisit
    return d


def set_ending_text(d: D, eid: str, text: list[D]) -> D:
    for e in d["endings"]:
        if e["id"] == eid:
            e["text"] = text
            return d
    raise KeyError(eid)


# ---------------------------------------------------------------- build / 状态辅助


def micro() -> MigrationResult:
    """只读迁移 F1，测试和基准共享同一份已审核补录。"""
    directory = Path(__file__).resolve().parents[2] / "fixtures" / "micro"
    raw = (directory / "migration_v2.json").read_bytes()
    return migrate_v1_to_v2(
        (directory / "scenario.json").read_bytes(),
        raw,
        raw,
        old_scale=(directory / "scale.json").read_bytes(),
        old_metrics=(directory / "metrics.json").read_bytes(),
        validator_version="test",
        migrated_at="2026-12-13T00:00:00Z",
    )


def build(d: D) -> tuple[Scenario, ScenarioIndex]:
    sc = Scenario.model_validate(copy.deepcopy(d))
    return sc, build_index(sc)


def mask(idx: ScenarioIndex, *ks: str) -> int:
    return knowledge_mask(idx, ks)


def with_state(s: State, **kw: Any) -> State:
    return dataclasses.replace(s, **kw)


def tier_pos(idx: ScenarioIndex, var: str) -> int:
    return idx.tiered_ids.index(var)


def set_tiers(idx: ScenarioIndex, s: State, **levels: int) -> State:
    t = list(s.tiers)
    for var, lv in levels.items():
        t[tier_pos(idx, var)] = lv
    return with_state(s, tiers=tuple(t))


Mutate = Callable[[Scenario, ScenarioIndex, State], State]


@dataclass
class Played:
    sc: Scenario
    idx: ScenarioIndex
    s0: State
    res: StepResult
    oracle: ScriptedOracle

    @property
    def s(self) -> State:
        return self.res.state

    @property
    def log(self) -> Any:
        return self.res.log


def play(
    d: D, aid: str, oracle: ScriptedOracle | None = None, mutate: Mutate | None = None
) -> Played:
    """build → initial_state（可 mutate）→ step 一次。"""
    sc, idx = build(d)
    s0 = interp.initial_state(sc, idx)
    if mutate is not None:
        s0 = mutate(sc, idx, s0)
    o = oracle or ScriptedOracle()
    res = interp.step(sc, idx, s0, aid, o)
    return Played(sc, idx, s0, res, o)


def fault_of(
    d: D, aid: str, oracle: ScriptedOracle | None = None, mutate: Mutate | None = None
) -> ScenarioFault:
    """执行一步并要求抛 ScenarioFault，返回该异常。"""
    sc, idx = build(d)
    s0 = interp.initial_state(sc, idx)
    if mutate is not None:
        s0 = mutate(sc, idx, s0)
    with pytest.raises(ScenarioFault) as ei:
        interp.step(sc, idx, s0, aid, oracle or ScriptedOracle())
    return ei.value


def in_interrupt(scene: str = "SC_i", ret: str = "SC_a") -> Mutate:
    """mutate：把初始状态放进打断场景（scene=打断场景，return_scene=ret）。"""

    def f(sc: Scenario, idx: ScenarioIndex, s: State) -> State:
        return with_state(s, scene=scene, return_scene=ret)

    return f


def at_scene(scene: str) -> Mutate:
    def f(sc: Scenario, idx: ScenarioIndex, s: State) -> State:
        return with_state(s, scene=scene)

    return f


# ---------------------------------------------------------------- 桩 oracle

_Answers = dict[str, Any]


def _take(table: _Answers, key: str, default: Any) -> Any:
    """取答案：标量恒答；列表依次消耗，耗尽后答 default。"""
    v = table.get(key, default)
    if isinstance(v, list):
        if not v:
            return default
        return v.pop(0)
    return v


class NoModifiers:
    def applied(self) -> tuple[AppliedModifier, ...]:
        return ()

    def numeric_state(self) -> tuple[int | None, ...]:
        return ()


class ScriptedOracle(NoModifiers):
    """按脚本作答的桩 oracle，可返回非法值（测 F_ORACLE_CONTRACT），记录每次收到的 Query。

    - ``checks``：键 = 行为 ID；值 = Outcome（恒答）或 list（依次消耗，耗尽后答 default_check）。
    - ``costs`` / ``disps``：键 = QueryKey（``cost:<var>@<source>`` / ``disp:<var>@<source>``）；
      值同上；未给出时先用 ``cost_seq`` / ``disp_seq``（按询问顺序消耗），再用 default。
    - ``queries``：按询问顺序记录的全部 Query（含 actor.tiers 实时值）。
    """

    def __init__(
        self,
        checks: _Answers | None = None,
        costs: _Answers | None = None,
        disps: _Answers | None = None,
        *,
        cost_seq: Sequence[Any] = (),
        disp_seq: Sequence[Any] = (),
        default_check: Any = Outcome.success,
        default_cost: Any = 0,
        default_disp: Any = 0,
    ) -> None:
        self.checks: _Answers = dict(checks or {})
        self.costs: _Answers = dict(costs or {})
        self.disps: _Answers = dict(disps or {})
        self.cost_seq = list(cost_seq)
        self.disp_seq = list(disp_seq)
        self.default_check = default_check
        self.default_cost = default_cost
        self.default_disp = default_disp
        self.queries: list[Query] = []

    # ---- Oracle 协议
    def check(self, q: CheckQuery) -> Outcome:
        self.queries.append(q)
        return _take(self.checks, q.source, self.default_check)  # type: ignore[no-any-return]

    def cost(self, q: CostQuery) -> int:
        self.queries.append(q)
        key = f"cost:{q.var}@{q.source}"
        if key not in self.costs and self.cost_seq:
            return self.cost_seq.pop(0)  # type: ignore[no-any-return]
        return _take(self.costs, key, self.default_cost)  # type: ignore[no-any-return]

    def disposition(self, q: DispositionQuery) -> int:
        self.queries.append(q)
        key = f"disp:{q.var}@{q.source}"
        if key not in self.disps and self.disp_seq:
            return self.disp_seq.pop(0)  # type: ignore[no-any-return]
        return _take(self.disps, key, self.default_disp)  # type: ignore[no-any-return]

    # ---- 断言辅助
    def of_type(self, cls: type) -> list[Any]:
        return [q for q in self.queries if isinstance(q, cls)]
