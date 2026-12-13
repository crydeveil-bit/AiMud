"""state.py 测试：索引、位掩码、状态身份、派生量（C0 第 9 节，D9）。"""

import copy
import dataclasses
import json
import random
from collections.abc import Callable
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from aimud.contracts.scenario import Scenario
from aimud.contracts.state import (
    ScenarioIndex,
    State,
    build_index,
    completed_ticks,
    cur_act,
    get_flag,
    get_item,
    get_progress,
    get_tier,
    has_knowledge,
    is_fired,
    is_terminal,
    is_used,
    is_visited,
    knowledge_mask,
    knowledge_set,
    logical_key,
    logical_key_bytes,
)

Builders = dict[str, Callable[[], dict[str, Any]]]


def _variants(text: str) -> list[dict[str, Any]]:
    return [{"when": None, "text": text}]


def rich_dict(b: Builders) -> dict[str, Any]:
    """含多场景、多幕、打断场景、once 行为与各类事件的剧本（只需通过 V1/V2）。"""
    d = b["scenario"]()
    q = d["qualities"]
    q["knowledge"] = [
        {"id": "KN_a", "act": "AT_one", "journal": "j", "fact_refs": ["FC_a"], "note": "a"},
        {"id": "KN_b", "act": "AT_one", "journal": "j", "fact_refs": ["FC_a"], "note": "b"},
        {"id": "KN_hall__c", "act": None, "journal": "j", "fact_refs": ["FC_a"], "note": "c"},
        {"id": "KN_d", "act": "AT_one", "journal": "j", "fact_refs": ["FC_a"], "note": "d"},
    ]
    q["progress"] = [
        b["progress"](),
        {"id": "PG_aux", "act": "AT_one", "min": 0, "max": 5, "initial": 1, "note": "aux"},
    ]
    q["items"] = [
        b["item"](),
        {"id": "IT_coin", "act": "AT_one", "name": "钱", "max": 9, "initial": 2, "note": "n"},
    ]
    q["flags"] = [
        b["flag"](),
        {"id": "FL_door", "act": "AT_one", "reversible": True, "initial": False, "note": "n"},
    ]
    tiered2 = b["tiered"]()
    tiered2["id"] = "DP_town"
    tiered2.update(cost_class=None, disp_class="DC_folk", polarity="positive_up")
    tiered2["kind"] = "disposition"
    tiered2["cross_events"] = []
    q["tiered"] = [b["tiered"](), tiered2]
    time = {"ticks": 2, "steps_per_tick": 3}
    clock = {"ticks": [{"tick": 1, "events": ["EV_tick1"]}, {"tick": 2, "events": []}]}
    d["structure"]["acts"] = [
        {
            "id": "AT_one",
            "time": time,
            "clock": clock,
            "entry_scenes": ["SC_start"],
            "order": 0,
            "interface_vars": [],
        },
        {
            "id": "AT_two",
            "time": {"ticks": 3, "steps_per_tick": 2},
            "clock": {"ticks": []},
            "entry_scenes": ["SC_hall"],
            "order": 1,
            "interface_vars": [],
        },
    ]

    def once_action(id_: str) -> dict[str, Any]:
        a = b["display_action"]()
        a["id"] = id_
        a["repeat"] = "once"
        a["time_cost"] = 1
        return a

    start = d["scenes"][0]
    start["actions"].append(once_action("AC_start__once1"))
    hall = copy.deepcopy(start)
    hall["id"] = "SC_hall"
    hall["act"] = "AT_two"
    hall["actions"] = [
        {**b["display_action"](), "id": "AC_hall__look"},
        once_action("AC_hall__once2"),
    ]
    vision = copy.deepcopy(hall)
    vision["id"] = "SC_vision"
    vision["kind"] = "interrupt"
    vision["act"] = "AT_one"  # 打断场景自身的 act 只用于预算归属
    vision["actions"] = [{**b["display_action"](), "id": "AC_vision__look"}]
    d["scenes"] = [start, hall, vision]

    def cond_event(id_: str, mode: str) -> dict[str, Any]:
        e = b["conditional_event"]()
        e["id"] = id_
        if "__" in id_:
            e.pop("act")
        e["trigger_mode"] = mode
        return e

    d["events"] = [
        b["tick_event"](),
        cond_event("EV_c1", "once"),
        b["tier_cross_event"](),
        cond_event("EV_e1", "on_edge"),
        cond_event("EV_hall__c2", "once"),
    ]
    return d


@pytest.fixture
def rich(builders: Builders) -> Scenario:
    return Scenario.model_validate(rich_dict(builders))


@pytest.fixture
def idx(rich: Scenario) -> ScenarioIndex:
    return build_index(rich)


def mk_state(idx: ScenarioIndex, **over: Any) -> State:
    base: dict[str, Any] = {
        "scene": "SC_start",
        "return_scene": None,
        "step": 0,
        "knowledge": 0,
        "progress": tuple(0 for _ in idx.progress_ids),
        "items": tuple(0 for _ in idx.item_ids),
        "flags": tuple(False for _ in idx.flag_ids),
        "tiers": tuple(0 for _ in idx.tiered_ids),
        "used": 0,
        "fired": 0,
        "edge_prev": tuple(False for _ in idx.edge_event_ids),
        "ended": None,
        "visited": 1,
    }
    base.update(over)
    return State(**base)


# ------------------------------------------------------------ build_index


def test_index_tuples_in_declaration_order(idx: ScenarioIndex) -> None:
    assert idx.knowledge_ids == ("KN_a", "KN_b", "KN_hall__c", "KN_d")
    assert idx.progress_ids == ("PG_main", "PG_aux")
    assert idx.item_ids == ("IT_key", "IT_coin")
    assert idx.flag_ids == ("FL_seen", "FL_door")
    assert idx.tiered_ids == ("CS_sanity", "DP_town")
    assert idx.scene_ids == ("SC_start", "SC_hall", "SC_vision")


def test_once_actions_across_scenes_in_order(idx: ScenarioIndex) -> None:
    assert idx.once_action_ids == ("AC_start__once1", "AC_hall__once2")


def test_event_split_once_vs_edge(idx: ScenarioIndex) -> None:
    assert idx.once_event_ids == ("EV_c1", "EV_hall__c2")
    assert idx.edge_event_ids == ("EV_e1",)
    for ev in ("EV_tick1", "EV_cs_up1"):
        assert ev not in idx.once_event_ids
        assert ev not in idx.edge_event_ids


def test_time_and_act_maps(idx: ScenarioIndex) -> None:
    assert idx.act_time["AT_one"].ticks == 2
    assert idx.act_time["AT_one"].steps_per_tick == 3
    assert dict(idx.scene_act) == {"SC_start": "AT_one", "SC_hall": "AT_two", "SC_vision": "AT_one"}
    assert dict(idx.act_order) == {"AT_one": 0, "AT_two": 1}


def test_pos(idx: ScenarioIndex) -> None:
    assert idx.pos("KN_a") == 0
    assert idx.pos("KN_d") == 3
    assert idx.pos("PG_aux") == 1
    assert idx.pos("IT_coin") == 1
    assert idx.pos("FL_door") == 1
    assert idx.pos("DP_town") == 1
    assert idx.pos("AC_hall__once2") == 1
    assert idx.pos("EV_hall__c2") == 1
    assert idx.pos("EV_e1") == 0
    assert idx.pos("SC_vision") == 2


def test_pos_unknown_raises(idx: ScenarioIndex) -> None:
    with pytest.raises(KeyError):
        idx.pos("KN_nope")


def test_duplicate_id_raises(builders: Builders) -> None:
    d = rich_dict(builders)
    d["qualities"]["knowledge"].append(
        {"id": "KN_a", "act": "AT_one", "journal": "j", "fact_refs": ["FC_a"], "note": "dup"}
    )
    with pytest.raises(ValueError, match="KN_a"):
        build_index(Scenario.model_validate(d))


def test_duplicate_across_kinds_raises(builders: Builders) -> None:
    d = rich_dict(builders)
    # 场景 ID 与进度变量重名
    d["scenes"][1]["id"] = "SC_start"
    with pytest.raises(ValueError, match="SC_start"):
        build_index(Scenario.model_validate(d))


# ------------------------------------------------------------ 位掩码


@given(st.sets(st.sampled_from(["KN_a", "KN_b", "KN_hall__c", "KN_d"])))
def test_mask_roundtrip_from_set(ks: set[str]) -> None:
    idx = build_index(Scenario.model_validate(rich_dict(_builders())))
    s = mk_state(idx, knowledge=knowledge_mask(idx, ks))
    assert knowledge_set(idx, s) == frozenset(ks)
    for k in idx.knowledge_ids:
        assert has_knowledge(idx, s, k) == (k in ks)


def test_mask_roundtrip_all_masks(idx: ScenarioIndex) -> None:
    for mask in range(1 << len(idx.knowledge_ids)):
        s = mk_state(idx, knowledge=mask)
        assert knowledge_mask(idx, knowledge_set(idx, s)) == mask


def test_mask_bit_positions(idx: ScenarioIndex) -> None:
    assert knowledge_mask(idx, ["KN_b"]) == 0b0010
    assert knowledge_mask(idx, ["KN_a", "KN_d"]) == 0b1001
    assert knowledge_mask(idx, []) == 0
    with pytest.raises(KeyError):
        knowledge_mask(idx, ["KN_nope"])


def test_used_fired_visited(idx: ScenarioIndex) -> None:
    s = mk_state(idx, used=0b10, fired=0b01, visited=0b101)
    assert not is_used(idx, s, "AC_start__once1")
    assert is_used(idx, s, "AC_hall__once2")
    assert is_fired(idx, s, "EV_c1")
    assert not is_fired(idx, s, "EV_hall__c2")
    assert is_visited(idx, s, "SC_start")
    assert not is_visited(idx, s, "SC_hall")
    assert is_visited(idx, s, "SC_vision")


def test_getters(idx: ScenarioIndex) -> None:
    s = mk_state(
        idx,
        progress=(2, 4),
        items=(1, 7),
        flags=(False, True),
        tiers=(2, 1),
    )
    assert get_progress(idx, s, "PG_main") == 2
    assert get_progress(idx, s, "PG_aux") == 4
    assert get_item(idx, s, "IT_key") == 1
    assert get_item(idx, s, "IT_coin") == 7
    assert get_flag(idx, s, "FL_seen") is False
    assert get_flag(idx, s, "FL_door") is True
    assert get_tier(idx, s, "CS_sanity") == 2
    assert get_tier(idx, s, "DP_town") == 1


# ------------------------------------------------------------ logical_key


_LOGICAL_VARIANTS: dict[str, Any] = {
    "scene": "SC_hall",
    "return_scene": "SC_start",
    "step": 5,
    "knowledge": 3,
    "progress": (1, 1),
    "items": (1, 0),
    "flags": (True, False),
    "tiers": (1, 0),
    "used": 1,
    "fired": 2,
    "edge_prev": (True,),
    "ended": "ED_fail",
}


def test_logical_key_ignores_visited(idx: ScenarioIndex) -> None:
    a = mk_state(idx, visited=0b001)
    b = mk_state(idx, visited=0b111)
    assert a != b
    assert logical_key(a) == logical_key(b)


@pytest.mark.parametrize("name", list(_LOGICAL_VARIANTS))
def test_logical_key_differs_per_logical_field(idx: ScenarioIndex, name: str) -> None:
    a = mk_state(idx)
    b = mk_state(idx, **{name: _LOGICAL_VARIANTS[name]})
    assert logical_key(a) != logical_key(b)


def test_logical_key_hashable_and_order(idx: ScenarioIndex) -> None:
    s = mk_state(idx, **_LOGICAL_VARIANTS)
    k = logical_key(s)
    assert {k: 1}[logical_key(mk_state(idx, **_LOGICAL_VARIANTS))] == 1
    assert k == (
        s.scene,
        s.return_scene,
        s.step,
        s.knowledge,
        s.progress,
        s.items,
        s.flags,
        s.tiers,
        s.used,
        s.fired,
        s.edge_prev,
        s.ended,
    )
    assert len(k) == 12


def test_state_field_order_matches_c0() -> None:
    names = [f.name for f in dataclasses.fields(State)]
    assert names == [
        "scene",
        "return_scene",
        "step",
        "knowledge",
        "progress",
        "items",
        "flags",
        "tiers",
        "used",
        "fired",
        "edge_prev",
        "ended",
        "visited",
        "seen_knowledge",
        "export_bank",
        "hook_spent",
    ]


# ------------------------------------------------------------ logical_key_bytes


def test_bytes_is_valid_json_with_expanded_masks(idx: ScenarioIndex) -> None:
    s = mk_state(
        idx,
        knowledge=knowledge_mask(idx, ["KN_d", "KN_a"]),
        used=0b11,
        fired=0b10,
        progress=(1, 2),
        flags=(True, False),
        edge_prev=(True,),
        step=4,
    )
    obj = json.loads(logical_key_bytes(idx, s).decode("utf-8"))
    assert obj["knowledge"] == ["KN_a", "KN_d"]
    assert obj["used"] == ["AC_hall__once2", "AC_start__once1"]
    assert obj["fired"] == ["EV_hall__c2"]
    assert obj["progress"] == {"PG_main": 1, "PG_aux": 2}
    assert obj["flags"] == {"FL_seen": True, "FL_door": False}
    assert obj["edge_prev"] == {"EV_e1": True}
    assert obj["step"] == 4
    assert obj["scene"] == "SC_start"
    assert obj["return_scene"] is None
    assert obj["ended"] is None
    assert set(obj) == {
        "scene",
        "return_scene",
        "step",
        "knowledge",
        "progress",
        "items",
        "flags",
        "tiers",
        "used",
        "fired",
        "edge_prev",
        "ended",
    }


def test_bytes_ignores_visited(idx: ScenarioIndex) -> None:
    assert logical_key_bytes(idx, mk_state(idx, visited=1)) == logical_key_bytes(
        idx, mk_state(idx, visited=7)
    )


def test_bytes_differs_on_logical_change(idx: ScenarioIndex) -> None:
    assert logical_key_bytes(idx, mk_state(idx)) != logical_key_bytes(idx, mk_state(idx, step=1))


def _shuffled_dict(b: Builders, seed: int) -> dict[str, Any]:
    d = rich_dict(b)
    rng = random.Random(seed)
    for key in ("knowledge", "progress", "items", "flags", "tiered"):
        rng.shuffle(d["qualities"][key])
    rng.shuffle(d["events"])
    d["scenes"][0]["actions"].reverse()
    d["scenes"][1]["actions"].reverse()
    return d


def _named_state(idx: ScenarioIndex) -> State:
    """用名字描述的同一逻辑状态，按任意索引顺序构造。"""
    progress = {"PG_main": 2, "PG_aux": 3}
    items = {"IT_key": 1, "IT_coin": 5}
    flags = {"FL_seen": True, "FL_door": False}
    tiers = {"CS_sanity": 2, "DP_town": 1}
    edge = {"EV_e1": True}
    return mk_state(
        idx,
        scene="SC_hall",
        step=4,
        knowledge=knowledge_mask(idx, ["KN_b", "KN_d"]),
        progress=tuple(progress[i] for i in idx.progress_ids),
        items=tuple(items[i] for i in idx.item_ids),
        flags=tuple(flags[i] for i in idx.flag_ids),
        tiers=tuple(tiers[i] for i in idx.tiered_ids),
        used=sum(1 << idx.pos(a) for a in ("AC_hall__once2",)),
        fired=sum(1 << idx.pos(e) for e in ("EV_hall__c2",)),
        edge_prev=tuple(edge[i] for i in idx.edge_event_ids),
    )


@pytest.mark.parametrize("seed", range(8))
def test_bytes_invariant_under_declaration_order(builders: Builders, seed: int) -> None:
    base = build_index(Scenario.model_validate(rich_dict(builders)))
    shuf = build_index(Scenario.model_validate(_shuffled_dict(builders, seed)))
    sa, sb = _named_state(base), _named_state(shuf)
    assert logical_key_bytes(base, sa) == logical_key_bytes(shuf, sb)


def test_shuffle_actually_changes_index(builders: Builders) -> None:
    base = build_index(Scenario.model_validate(rich_dict(builders)))
    changed = any(
        build_index(Scenario.model_validate(_shuffled_dict(builders, s))).knowledge_ids
        != base.knowledge_ids
        for s in range(8)
    )
    assert changed


# ------------------------------------------------------------ 派生量


def test_completed_ticks(idx: ScenarioIndex) -> None:
    # ticks=2, steps_per_tick=3
    expect = {0: 0, 1: 0, 2: 0, 3: 1, 4: 1, 5: 1, 6: 2, 7: 2, 100: 2}
    for step, n in expect.items():
        assert completed_ticks(idx, mk_state(idx, step=step)) == n


def test_cur_act_normal_scene(idx: ScenarioIndex) -> None:
    assert cur_act(idx, mk_state(idx, scene="SC_start")) == "AT_one"
    assert cur_act(idx, mk_state(idx, scene="SC_hall")) == "AT_two"


def test_cur_act_in_interrupt_uses_return_scene(idx: ScenarioIndex) -> None:
    # 打断场景自身 act 为 AT_one，但返回点在 AT_two
    s = mk_state(idx, scene="SC_vision", return_scene="SC_hall")
    assert cur_act(idx, s) == "AT_two"
    s2 = mk_state(idx, scene="SC_vision", return_scene="SC_start")
    assert cur_act(idx, s2) == "AT_one"


def test_is_terminal(idx: ScenarioIndex) -> None:
    assert not is_terminal(mk_state(idx))
    assert is_terminal(mk_state(idx, ended="ED_fail"))


def test_state_frozen_slots(idx: ScenarioIndex) -> None:
    s = mk_state(idx)
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.step = 1  # type: ignore[misc]
    assert not hasattr(s, "__dict__")
    assert hasattr(State, "__slots__")


def test_index_frozen(idx: ScenarioIndex) -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        idx.act_ids = ()  # type: ignore[misc]


def _builders() -> Builders:
    """供 hypothesis 测试使用（hypothesis 不允许函数作用域夹具）。"""
    import conftest

    return {k: (lambda f=f: copy.deepcopy(f())) for k, f in conftest._BUILDERS.items()}  # type: ignore[misc]


def test_act_and_display_fields(builders):
    from aimud.contracts.state import get_export_bank, is_hook_spent, seen_knowledge_set

    d = rich_dict(builders)
    d["qualities"]["items"][0]["exportable"] = "CI_lamp"
    d["structure"]["entry_hooks"] = [
        dict(id="HK_lamp", requires_tag="TG_light", grants_item="IT_coin", consume_on_use=True)
    ]
    d["structure"]["acts"].reverse()
    idx = build_index(Scenario.model_validate(d))
    assert idx.act_ids == ("AT_one", "AT_two")
    assert idx.owner_act["KN_hall__c"] == idx.owner_act["EV_hall__c2"] == "AT_two"
    assert idx.owner_act["EV_tick1"] == "AT_one"
    assert idx.owner_act["CS_sanity"] is idx.owner_act["EV_cs_up1"] is None
    before = mk_state(idx, scene="SC_hall", step=2, export_bank=(0,))
    after = dataclasses.replace(before, seen_knowledge=3, hook_spent=1, export_bank=(2,))
    assert completed_ticks(idx, before) == 1
    assert completed_ticks(idx, dataclasses.replace(before, step=33)) == 3
    assert seen_knowledge_set(idx, after) == {"KN_a", "KN_b"}
    assert get_export_bank(idx, after, "IT_key") == 2 and is_hook_spent(idx, after, "HK_lamp")
    assert logical_key(before) == logical_key(after)
    assert logical_key_bytes(idx, before) == logical_key_bytes(idx, after)
