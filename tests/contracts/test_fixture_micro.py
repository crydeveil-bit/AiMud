"""微型夹具 F1 的结构断言与 V3 引用自查。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from aimud.contracts.conditions import knowledge_polarity
from aimud.contracts.config import MetricsConfig, ScaleConfig
from aimud.contracts.scenario import Scenario, is_display

FIX = Path(__file__).resolve().parents[2] / "fixtures" / "micro"


@pytest.fixture(scope="module")
def sc() -> Scenario:
    return Scenario.model_validate_json((FIX / "scenario.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def raw() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIX / "scenario.json").read_text(encoding="utf-8"))
    return data


def _actions(sc: Scenario) -> list[Any]:
    return [a for s in sc.scenes for a in s.actions]


def _blocks(sc: Scenario) -> list[Any]:
    return [b for a in _actions(sc) for _, b in a.outcomes]


def test_loads_config() -> None:
    scale = ScaleConfig.model_validate_json((FIX / "scale.json").read_text(encoding="utf-8"))
    metrics = MetricsConfig.model_validate_json((FIX / "metrics.json").read_text(encoding="utf-8"))
    assert scale.redundancy_key == 2
    assert scale.redundancy_final == 2
    assert scale.min_choice_points == 2
    assert metrics.thresholds == []


def test_reversible_flags_within_scale(sc: Scenario) -> None:
    scale = ScaleConfig.model_validate_json((FIX / "scale.json").read_text(encoding="utf-8"))
    assert sum(1 for f in sc.qualities.flags if f.reversible) <= scale.max_reversible_flags


def test_scale_and_time(sc: Scenario) -> None:
    normal = [s for s in sc.scenes if s.kind == "normal"]
    interrupt = [s for s in sc.scenes if s.kind == "interrupt"]
    assert 3 <= len(normal) <= 4
    assert len(interrupt) == 1
    assert 15 <= len(_actions(sc)) <= 25
    assert len(sc.structure.acts) == 2
    assert sc.time.ticks == 4
    assert sc.time.steps_per_tick == 2


def test_clock_end_and_omens(sc: Scenario) -> None:
    ev = {e.id: e for e in sc.events}
    endings = {e.id: e for e in sc.endings}
    last = sc.clock.ticks[-1]
    ends = [f.ending for eid in last.events for f in ev[eid].effects if f.type == "end_scenario"]
    assert ends
    assert all(endings[e].type == "fail" for e in ends)
    for entry in sc.clock.ticks[-2:]:
        assert any(ev[eid].is_doom_omen for eid in entry.events)


def test_checks(sc: Scenario) -> None:
    allowed = [list(map(str, a.check.outcomes_allowed)) for a in _actions(sc) if a.check]
    assert ["success", "failure", "partial"] in allowed
    assert ["success", "failure"] in allowed


def test_tiered(sc: Scenario) -> None:
    tiered = sc.qualities.tiered
    for kind in ("cost", "disposition"):
        items = [t for t in tiered if t.kind == kind]
        assert len(items) == 1
        assert len(items[0].tiers) == 3
        assert items[0].cross_events


def test_events(sc: Scenario) -> None:
    conds = [e for e in sc.events if e.kind == "conditional"]
    assert any(e.trigger_mode == "once" for e in conds)
    assert any(e.trigger_mode == "on_edge" for e in conds)
    assert any("__" in e.id for e in sc.events)
    # 级联：EV_smoke 设 FL_bell_rung，EV_bell 以它为条件
    smoke = next(e for e in sc.events if e.id == "EV_smoke")
    assert any(f.type == "set_flag" and f.var == "FL_bell_rung" for f in smoke.effects)


def test_interrupt(sc: Scenario) -> None:
    entering = [b for b in _blocks(sc) if any(f.type == "enter_interrupt" for f in b.effects)]
    assert entering
    scene = next(s for s in sc.scenes if s.kind == "interrupt")
    always = [
        a
        for a in scene.actions
        if a.visible_when.op == "true"
        and a.enabled_when is None
        and a.repeat == "repeatable"
        and a.time_cost >= 1
        and all(b.effects and b.effects[-1].type == "exit_interrupt" for _, b in a.outcomes)
    ]
    assert always


def test_variables(sc: Scenario) -> None:
    q = sc.qualities
    assert any(f.reversible for f in q.flags)
    assert any(not f.reversible for f in q.flags)
    assert q.items
    assert sc.structure.progress_spines
    assert any("__" in k.id for k in q.knowledge)


def test_display_action(sc: Scenario) -> None:
    displays = [a for a in _actions(sc) if is_display(a)]
    assert displays
    assert any(any(not pos for _, pos in knowledge_polarity(a.visible_when)) for a in displays)


def test_text(sc: Scenario) -> None:
    all_lists = [a.label for a in _actions(sc)] + [b.text for b in _blocks(sc)]
    all_lists += [e.text for e in sc.events]
    all_lists += [s.text.first_visit for s in sc.scenes]
    assert any(len(v) > 1 for v in all_lists)
    assert sc.overlays
    for s in sc.scenes:
        assert s.text.first_visit != s.text.revisit


def test_investigation(sc: Scenario) -> None:
    data = sc.structure.archetype_data
    assert len(data.conclusions) == 2
    stages = [cp.stage for cp in data.choice_points]
    assert stages.count("mid") == 1
    assert stages.count("final") == 1
    assert all(len(cp.candidates) == 3 for cp in data.choice_points)


def test_endings(sc: Scenario) -> None:
    kinds = {e.type for e in sc.endings}
    assert {"true_end", "survive", "fail"} <= kinds


def test_v3_references(raw: dict[str, Any]) -> None:
    declared: list[str] = []
    truth = raw["truth"]
    declared += [e["id"] for e in truth["entities"]]
    declared += [p["id"] for p in truth["timeline"]["points"]]
    declared += [f["id"] for f in truth["facts"]]
    declared += [x["id"] for x in truth["laws"]]
    declared += [x["id"] for x in truth["twists"]]
    q = raw["qualities"]
    for key in ("knowledge", "progress", "items", "flags", "tiered"):
        declared += [x["id"] for x in q[key]]
    st = raw["structure"]
    declared += [a["id"] for a in st["acts"]]
    declared += [s["id"] for s in raw["scenes"]]
    declared += [a["id"] for s in raw["scenes"] for a in s["actions"]]
    declared += [e["id"] for e in raw["events"]]
    declared += [e["id"] for e in raw["endings"]]
    declared += [o["id"] for o in raw["overlays"]]
    arche = st["archetype_data"]
    declared += [c["id"] for c in arche["conclusions"]]
    declared += [c["id"] for c in arche["choice_points"]]
    assert len(declared) == len(set(declared)), "存在重复声明的 ID"
    ids = set(declared)

    # 条件与效果中的引用：直接按键名收集
    refs: list[str] = []

    def collect(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k in ("k", "var", "scene", "ending", "event", "action") and isinstance(v, str):
                    refs.append(v)
                collect(v)
        elif isinstance(node, list):
            for v in node:
                collect(v)

    for s in raw["scenes"]:
        for a in s["actions"]:
            collect(a["visible_when"])
            collect(a["enabled_when"])
            collect(a["label"])
            for _, block in a["outcomes"]:
                collect(block["effects"])
                collect(block["cost_tags"])
                collect(block["disposition_tags"])
                collect(block["text"])
        collect(s["text"])
        # 局部 ID 的场景 slug 须对应其场景；行为前缀须为 AC_<场景slug>__
        slug = s["id"].removeprefix("SC_")
        for a in s["actions"]:
            assert a["id"].startswith(f"AC_{slug}__"), a["id"]
    for e in raw["events"]:
        collect(e["when"])
        collect(e["effects"])
        collect(e["cost_tags"])
        collect(e["disposition_tags"])
        collect(e["text"])
    for o in raw["overlays"]:
        collect(o["when"])
        refs.append(o["scene"])
    for t in q["tiered"]:
        refs += [c["event"] for c in t["cross_events"]]
    for entry in raw["clock"]["ticks"]:
        refs += entry["events"]
    refs.append(st["start_scene"])
    refs += st["progress_spines"]
    for a in st["acts"]:
        refs += a["interface_vars"]
    for k in q["knowledge"]:
        refs += k["fact_refs"]
    for c in arche["conclusions"]:
        refs += c["fact_refs"]
        for group in c["support_sets"]:
            refs += group
    for cp in arche["choice_points"]:
        refs += [cp["scene"], cp["consume_flag"], *cp["infer_from"]]
        refs += [c["action"] for c in cp["candidates"]]
    for tw in truth["twists"]:
        refs += tw["reinterprets"]
    for f in truth["facts"]:
        refs.append(f["entity"])
        if f["time"]:
            refs.append(f["time"])
    for a, b in truth["timeline"]["before"]:
        refs += [a, b]
    for s in raw["scenes"]:
        refs.append(s["act"])

    missing = [r for r in refs if r not in ids]
    assert not missing, f"引用了未声明的 ID：{missing}"

    # tick 事件恰好在 clock 出现一次；tier_cross 事件恰好被引用一次
    clocked = [e for entry in raw["clock"]["ticks"] for e in entry["events"]]
    ticks = [e["id"] for e in raw["events"] if e["kind"] == "tick"]
    assert sorted(clocked) == sorted(ticks)
    crossed = [c["event"] for t in q["tiered"] for c in t["cross_events"]]
    tier_events = [e["id"] for e in raw["events"] if e["kind"] == "tier_cross"]
    assert sorted(crossed) == sorted(tier_events)
    # 局部 ID 的场景 slug 存在
    slugs = {s["id"].removeprefix("SC_") for s in raw["scenes"]}
    for i in ids:
        if "__" in i:
            assert i.split("_", 1)[1].split("__")[0] in slugs, i
