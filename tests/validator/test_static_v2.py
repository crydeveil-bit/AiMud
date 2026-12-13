"""C0-v2 §3、§6.2、§11 的 V3 正反例。"""

import copy
from collections.abc import Callable

import pytest
from pydantic import ValidationError
from vstatic_helpers import (
    EXIT,
    SCALE,
    D,
    action,
    action_of,
    all_,
    base,
    codes_of,
    end,
    enter,
    event,
    event_of,
    grant,
    has,
    move,
    run,
    scene_of,
    set_flag,
    success_block,
    vw,
)

from aimud.contracts import issues as codes
from aimud.contracts.entry import witness
from aimud.contracts.meta import Catalog
from aimud.contracts.scenario import Scenario
from aimud.validator.static import static_checks


def advance(act: str = "AT_two", entry: str = "SC_b") -> D:
    return {"type": "advance_act", "act": act, "entry": entry}


def test_act_scope_scene_overlay_and_actions() -> None:
    d = base()
    scene_of(d, "SC_b")["text"]["first_visit"] = vw(has("KN_a"))
    scene_of(d, "SC_b")["actions"].append(
        action("AC_b__hint", label=vw(has("KN_a")), effects=[set_flag("FL_rev")])
    )
    d["overlays"].append(
        {"id": "OV_test", "scene": "SC_b", "order": 1, "text": "旁白", "when": has("KN_a")}
    )
    assert {tuple(i.refs) for i in run(d) if i.code == codes.E_ACT_SCOPE} == {
        ("SC_b", "KN_a", "AT_two"),
        ("AC_b__hint", "KN_a", "AT_two"),
        ("AC_b__hint", "FL_rev", "AT_two"),
        ("OV_test", "KN_a", "AT_two"),
    }
    d["structure"]["acts"][0]["interface_vars"] = ["KN_a", "FL_rev"]
    assert run(d) == []


@pytest.mark.parametrize("obj", ["EV_u3", "EV_cross", "EV_later", "ED_fail"])
def test_act_scope_intersection(obj: str) -> None:
    d = base()
    d["events"].append(event("EV_later", when=has("KN_a")) | {"act": "AT_two"})
    if obj != "EV_later":
        d["events"].pop()
        target = d["endings"][1] if obj == "ED_fail" else event_of(d, obj)
        target["text"] = vw(has("KN_a"))
    assert any(i.code == codes.E_ACT_SCOPE and i.refs == [obj, "KN_a", "AT_two"] for i in run(d))
    d["structure"]["acts"][0]["interface_vars"] = ["KN_a"]
    assert run(d) == []


def test_infer_closure_crosses_local_boundary_but_stops_at_summary() -> None:
    d = summary()
    data = d["structure"]["archetype_data"]
    data["conclusions"] = [
        {"id": "CN_root", "statement": "甲", "support_sets": [["CN_child"]], "fact_refs": ["FC_a"]},
        {
            "id": "CN_child",
            "statement": "乙",
            "support_sets": [["KN_a__loc"]],
            "fact_refs": ["FC_a"],
        },
    ]
    data["choice_points"] = [
        {
            "id": "CP_x",
            "stage": "mid",
            "infer_from": ["CN_root"],
            "scene": "SC_b",
            "candidates": [],
            "consume_flag": "FL_irr",
        }
    ]
    assert codes.E_ACT_SCOPE in codes_of(d)
    d["structure"]["acts"][0]["interface_vars"] = ["KN_a__loc"]
    assert run(d) == []
    data["conclusions"][1]["support_sets"] = [["KN_s"]]
    d["structure"]["acts"][0]["interface_vars"] = ["KN_s"]
    assert run(d) == []


@pytest.mark.parametrize("effect", [move("SC_b"), enter("SC_i")])
def test_move_or_interrupt_must_stay_inside_act(effect: D) -> None:
    d = base()
    obj = "EV_t3" if effect["scene"] == "SC_b" else "EV_u3"
    event_of(d, obj)["effects"] = [effect]
    assert codes.E_ACT_SCOPE in codes_of(d)


@pytest.mark.parametrize("effect", [move("SC_a"), enter("SC_i"), EXIT, advance()])
def test_tier_cross_spatial_effects(effect: D) -> None:
    d = base()
    event_of(d, "EV_cross")["effects"] = [effect]
    assert codes.E_ACT_SCOPE in codes_of(d)
    if effect["type"] == "advance_act":
        assert codes.E_ACT_ADVANCE in codes_of(d)
    else:
        d["structure"]["acts"].pop()
        d["scenes"].remove(scene_of(d, "SC_b"))
        d["events"] = [e for e in d["events"] if not e["id"].startswith("EV_u")]
        success_block(action_of(d, "AC_a__go"))["effects"] = [move("SC_a")]
        assert run(d) == []


@pytest.mark.parametrize(
    "effect", [advance("AT_one", "SC_a"), advance(entry="SC_i"), advance("AT_bad")]
)
def test_advance_must_target_next_entry(effect: D) -> None:
    d = base()
    scene_of(d, "SC_i")["actions"].append(action("AC_i__jump", effects=[effect]))
    assert codes.E_ACT_ADVANCE in codes_of(d)
    success_block(action_of(d, "AC_i__jump"))["effects"] = [advance()]
    assert run(d) == []


def test_clock_advance_waives_omens_only_outside_final_act() -> None:
    d = base()
    event_of(d, "EV_t4")["effects"] = [advance()]
    for eid in ("EV_t3", "EV_t4"):
        event_of(d, eid)["is_doom_omen"] = False
    assert run(d) == []
    event_of(d, "EV_u4")["effects"] = [advance()]
    assert {codes.E_CLOCK_END_UNBOUND, codes.E_ACT_ADVANCE} <= set(codes_of(d))


def test_clock_keys_across_acts_and_last_position() -> None:
    d = base()
    last = d["structure"]["acts"][1]["clock"]["ticks"][-1]["events"]
    last.append("EV_t3")
    assert {codes.E_CLOCK_KEYS, codes.E_CLOCK_END_UNBOUND} <= set(codes_of(d))
    last.pop()
    d["events"].append(event("EV_extra", kind="tick", effects=[end("ED_fail")]))
    last.insert(0, "EV_extra")
    assert codes.E_CLOCK_END_UNBOUND in codes_of(d)
    event_of(d, "EV_extra")["effects"] = []
    event_of(d, "EV_extra")["is_doom_omen"] = True
    event_of(d, "EV_u4")["is_doom_omen"] = False
    assert run(d) == []


def test_interface_cannot_reintroduce_dropped_variables() -> None:
    d = base()
    acts = d["structure"]["acts"]
    third = copy.deepcopy(acts[1])
    third.update(id="AT_three", order=2, entry_scenes=["SC_c"])
    third["clock"]["ticks"][2]["events"] = ["EV_v3"]
    third["clock"]["ticks"][3]["events"] = ["EV_v4"]
    acts.append(third)
    d["events"].extend(
        [
            event("EV_v3", kind="tick", omen=True),
            event("EV_v4", kind="tick", omen=True, effects=[end("ED_fail")]),
        ]
    )
    sc_c = copy.deepcopy(scene_of(d, "SC_b"))
    sc_c.update(id="SC_c", act="AT_three", actions=[action("AC_c__wait", label=vw(has("KN_a")))])
    d["scenes"].append(sc_c)
    acts[1]["interface_vars"] = ["KN_a"]
    assert codes.E_ACT_SCOPE in codes_of(d)
    acts[0]["interface_vars"] = ["KN_a"]
    assert run(d) == []
    acts[2]["interface_vars"] = ["KN_a"]
    assert codes.E_ACT_SCOPE in codes_of(d)
    acts[2]["interface_vars"] = []
    acts[1]["interface_vars"].append("CS_a")
    assert codes.E_ACT_SCOPE in codes_of(d)


def test_first_act_structure_and_key_knowledge() -> None:
    d = base()
    first, second = d["structure"]["acts"]
    first["entry_offset"] = {"thresholds": [], "offsets": [0]}
    first["entry_scenes"] = ["SC_a", "SC_i"]
    second["entry_scenes"] = ["SC_a"]
    action_of(d, "AC_a__go")["enabled_when"] = None
    assert codes_of(d).count(codes.E_STRUCTURE) == 4


@pytest.mark.parametrize(
    ("which", "outcome", "reward", "valid"),
    [
        ("true_end", "dead", "standard", False),
        ("true_end", "escaped_wounded", "major", True),
        ("true_end", "escaped", "minor", False),
        ("survive", "escaped", "major", False),
        ("survive", "lost", "none", False),
        ("survive", "escaped", "none", True),
        ("fail", "lost", "none", True),
        ("fail", "dead", "minor", False),
        ("hidden", "lost", "major", False),
        ("hidden", "dead", "none", True),
        ("hidden", "escaped", "major", True),
    ],
)
def test_ending_meta(which: str, outcome: str, reward: str, valid: bool) -> None:
    d = base()
    ed = next((e for e in d["endings"] if e["type"] == which), d["endings"][0])
    ed["type"] = which
    ed["meta"].update(outcome=outcome, reward_class=reward)
    assert (codes.E_ENDING_META not in codes_of(d)) == valid


def test_duplicate_effective_xp_and_reward_keys() -> None:
    d = base()
    action_of(d, "AC_b__wait")["xp_key"] = "AC_a__wait"
    d["endings"][0]["meta"]["reward_key"] = "ED_safe"
    assert codes_of(d).count(codes.E_ID_DUP) == 2


def test_codex_anchors_and_unlocks() -> None:
    d = base()
    d["meta"]["world_anchors"] = ["山"]
    entry = {
        "id": "CX_a",
        "title": "档案",
        "text": "守夜人",
        "world_anchors": ["山"],
        "fact_refs": ["FC_a"],
        "unlock_on": ["ED_true"],
    }
    d["codex_entries"] = [entry]
    assert run(d) == []
    entry["world_anchors"] = ["海"]
    assert codes.E_CODEX_DEF in codes_of(d)
    entry["world_anchors"] = []
    entry["unlock_on"] = ["ED_safe"]
    assert codes.E_CODEX_DEF in codes_of(d)
    entry["fact_refs"] = ["FC_missing"]
    assert codes.E_REF_MISSING in codes_of(d)


def catalog() -> Catalog:
    common = {
        "tags": ["TG_key"],
        "kind": "passive",
        "name": "锁",
        "description": "道具",
        "numeric": [],
        "rarity": "common",
    }
    return Catalog.model_validate(
        {
            "version": "1",
            "items": [
                common | {"id": "CI_retired"},
                common | {"id": "CI_key", "price": 2},
                common | {"id": "CI_another", "price": 1},
            ],
        }
    )


def hooked() -> D:
    d = base()
    d["qualities"]["items"][0]["max"] = 1
    d["structure"]["entry_hooks"] = [
        {"id": "HK_key", "requires_tag": "TG_key", "grants_item": "IT_key", "consume_on_use": True}
    ]
    return d


def with_catalog(d: D) -> list[str]:
    return [i.code for i in static_checks(Scenario.model_validate(d), SCALE, catalog())]


def test_catalog_uses_first_purchasable_witness_and_checks_all_entries() -> None:
    d = hooked()
    assert codes.E_CATALOG_REQUIRED in codes_of(d)
    assert with_catalog(d) == []
    h = Scenario.model_validate(d).structure.entry_hooks[0]
    item = witness(h, catalog())
    assert item and item.id == "CI_key"
    d["events"].append(
        event("EV_has", when={"op": "item_cmp", "var": "IT_key", "cmp": "ge", "value": 1})
    )
    assert with_catalog(d) == [codes.E_EVENT_AT_INIT]
    d["structure"]["entry_hooks"][0]["requires_tag"] = "TG_light"
    assert with_catalog(d) == [codes.E_HOOK_NO_WITNESS]


def test_catalog_export_reference() -> None:
    d = base()
    d["qualities"]["items"][0]["exportable"] = "CI_unknown"
    assert codes.E_CATALOG_REQUIRED in codes_of(d)
    assert codes.E_REF_MISSING in with_catalog(d)
    d["qualities"]["items"][0]["exportable"] = "CI_retired"
    assert with_catalog(d) == []


@pytest.mark.parametrize(
    "changes", [{"max": 2}, {"initial": 1}, {"act": "AT_two"}, {"exportable": "CI_key"}]
)
def test_hook_item_definition(changes: D) -> None:
    d = hooked()
    d["qualities"]["items"][0].update(changes)
    assert codes.E_HOOK_DEF in with_catalog(d)


def test_hook_item_grants_and_hook_count() -> None:
    d = hooked()
    effect = {"type": "give_item", "var": "IT_key", "count": 1}
    event_of(d, "EV_t3")["effects"] = [effect]
    success_block(action_of(d, "AC_a__wait"))["effects"] = [effect]
    assert with_catalog(d).count(codes.E_HOOK_DEF) == 2
    hooks = d["structure"]["entry_hooks"]
    hooks.append(hooks[0] | {"id": "HK_other"})
    assert with_catalog(d).count(codes.E_HOOK_DEF) == 5


def summary() -> D:
    d = base()
    q = d["qualities"]["knowledge"]
    q.append(q[0] | {"id": "KN_s", "summary_of": ["KN_a", "KN_b"]})
    d["events"].append(
        event("EV_sum", when=all_(has("KN_a"), has("KN_b")), effects=[grant("KN_s")])
    )
    return d


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["qualities"]["knowledge"][-1].update(summary_of=["KN_a"]),
        lambda d: d["qualities"]["knowledge"][-1].update(summary_of=["KN_a", "KN_a"]),
        lambda d: d["qualities"]["knowledge"][-1].update(summary_of=["KN_a", "KN_a__loc"]),
        lambda d: d["qualities"]["knowledge"][-1].update(summary_of=["KN_a", "KN_s"]),
        lambda d: d["qualities"]["knowledge"][-1].update(act="AT_two"),
        lambda d: d["qualities"]["knowledge"][-1].update(fact_refs=["FC_missing"]),
        lambda d: event_of(d, "EV_sum").update(trigger_mode="on_edge"),
        lambda d: event_of(d, "EV_sum").update(when=all_(has("KN_b"), has("KN_a"))),
        lambda d: event_of(d, "EV_sum").update(act="AT_two"),
        lambda d: event_of(d, "EV_sum").update(cost_tags=[{"var": "CS_a", "intensity": "mid"}]),
        lambda d: event_of(d, "EV_sum")["effects"].append(grant("KN_a")),
        lambda d: success_block(action_of(d, "AC_a__wait"))["effects"].append(grant("KN_s")),
        lambda d: d["events"].pop(),
    ],
)
def test_summary_requires_exact_global_once_event(mutate: Callable[[D], object]) -> None:
    d = summary()
    assert run(d) == []
    mutate(d)
    assert codes.E_SUMMARY_DEF in codes_of(d)


def test_duplicate_summary_set_even_when_order_differs() -> None:
    d = summary()
    q = d["qualities"]["knowledge"]
    q.append(q[-1] | {"id": "KN_s2", "summary_of": ["KN_b", "KN_a"]})
    d["events"].append(
        event("EV_sum2", when=all_(has("KN_b"), has("KN_a")), effects=[grant("KN_s2")])
    )
    assert codes_of(d) == [codes.E_SUMMARY_DEF]


def test_c2_flag_counts_by_owner_knowledge_by_visibility_events_not_actions() -> None:
    d = summary()
    scale = SCALE.model_copy(
        update={
            "max_reversible_flags": 1,
            "max_knowledge_per_act": 4,
            "max_interface_vars": 1,
            "max_effectful_once": 1,
        }
    )
    d["qualities"]["flags"][1]["act"] = "AT_two"
    d["structure"]["acts"][0]["interface_vars"] = ["KN_a"]
    q = d["qualities"]["knowledge"]
    q.extend([q[0] | {"id": f"KN_other{i}", "act": "AT_two"} for i in range(3)])
    assert run(d, scale) == []
    d["structure"]["acts"][0]["interface_vars"].append("KN_b")
    assert [i.refs for i in run(d, scale) if i.code == codes.E_DIM_LIMIT] == [
        ["interface_vars", "AT_one"],
        ["knowledge", "AT_two"],
    ]
    d["structure"]["acts"][0]["interface_vars"].append("KN_b")
    with pytest.raises(ValidationError):
        Scenario.model_validate(d)


def test_all_erosion_bands_first_act_only() -> None:
    d = base()
    d["qualities"]["tiered"][0]["entry_binding"] = "erosion"
    cond = {"op": "tier_cmp", "var": "CS_a", "cmp": "ge", "value": 1}
    d["events"].append(event("EV_early", when=cond))
    d["events"].append(event("EV_late", when=cond) | {"act": "AT_two"})
    assert codes.E_DIM_LIMIT in codes_of(d)
    issues = run(d, SCALE.model_copy(update={"max_entry_bindings": 1}))
    assert [i.refs for i in issues if i.code == codes.E_EVENT_AT_INIT] == [
        ["EV_early"],
        ["EV_early"],
    ]
    assert "erosion_band=1" in issues[0].message and "erosion_band=2" in issues[1].message


def test_c5_tag_count_per_event_or_outcome() -> None:
    d = base()
    d["qualities"]["tiered"].append(
        d["qualities"]["tiered"][0]
        | {
            "id": "DP_test",
            "kind": "disposition",
            "cost_class": None,
            "disp_class": "DC_folk",
            "polarity": "negative_up",
            "cross_events": [],
        }
    )
    for obj in [event_of(d, "EV_t3"), success_block(action_of(d, "AC_a__wait"))]:
        obj["cost_tags"] = [{"var": "CS_a", "intensity": "mid"}] * 2
        obj["disposition_tags"] = [{"var": "DP_test", "intensity": "mid", "direction": "up"}] * 2
    assert run(d) == []
    for obj in [event_of(d, "EV_t3"), success_block(action_of(d, "AC_a__wait"))]:
        obj["cost_tags"].append({"var": "CS_a", "intensity": "mid"})
    assert codes_of(d) == [codes.E_QUERY_LIMIT, codes.E_QUERY_LIMIT]


def test_f13_time_cost_limit_is_per_act() -> None:
    d = base()
    d["structure"]["acts"][1]["time"]["steps_per_tick"] = 1
    action_of(d, "AC_b__wait")["time_cost"] = 4
    action_of(d, "AC_a__wait")["time_cost"] = 8
    assert run(d) == []
    for value in (5, 2**53 - 1):
        action_of(d, "AC_b__wait")["time_cost"] = value
        assert codes_of(d) == [codes.E_TIME_COST]
