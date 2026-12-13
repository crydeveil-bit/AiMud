"""十种 ID 操作的路径、逐步索引、作用域与原子性。"""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from aimud.contracts.issues import E_PATCH_SCOPE
from aimud.contracts.patch import PatchSet
from aimud.contracts.pipeline import assemble_scenario, extract_text_bundle, strip_texts
from aimud.contracts.scenario import Scenario
from aimud.repair.patcher import (
    PatchScopeError,
    apply_patch_set,
    translate_to_rfc6902,
    validate_patch_scope,
)


@pytest.fixture
def sc():
    raw = json.loads((Path(__file__).parents[2] / "fixtures/acts/positive_3acts.json").read_bytes())
    raw["codex_entries"] = [
        dict(
            id="CX_boat",
            title="旧志",
            text="前朝旧船。",
            fact_refs=["FC_a"],
            world_anchors=[],
            unlock_on=["ED_true"],
        )
    ]
    return Scenario.model_validate(raw)


def patch(*ops, scope="SC_a", mode="structural"):
    return PatchSet.model_validate(dict(scope=scope, mode=mode, ops=list(ops)))


def field(target, name, value):
    return dict(op="set_field", target=target, field=name, value=value)


def slot(name, i=0):
    return dict(op="set_text_slot", slot=name, variant_index=i, text="薄雾落在舷窗上。")


def action(sc):
    data = sc.scenes[0].actions[0].model_dump(mode="json")
    return dict(
        op="add_action", scene="SC_a", action={**data, "id": "AC_a__extra"}, after="AC_a__inspect"
    )


def event():
    return dict(
        op="add_event",
        event=dict(
            id="EV_a__mist",
            kind="conditional",
            trigger_mode="once",
            when=dict(op="all", args=[dict(op="at_scene", scene="SC_a")]),
            effects=[],
            narration_seed="雾",
            text=[dict(text="雾来了。")],
        ),
    )


def quality():
    return dict(
        op="add_quality",
        scene="SC_a",
        kind="flags",
        definition=dict(id="FL_a__mist", reversible=True, note="起雾"),
    )


def test_progressive_paths_after_insert_and_delete(sc):
    original = sc.model_dump(mode="json")
    add = action(sc)
    guard = dict(op="flag", var="FL_a__mist", value=True)
    batch = patch(
        add,
        field("SC_a", "actions.AC_a__stone.time_cost", 2),
        field("AC_a__extra", "outcomes.success.is_doom_omen", True),
        dict(op="replace_condition", target="AC_a__extra", field="enabled_when", condition=guard),
        quality(),
        event(),
        dict(op="remove_action", action="AC_a__extra"),
        field("AC_a__stone", "time_cost", 1),
        dict(op="remove_quality", id="FL_a__mist"),
        dict(op="remove_event", id="EV_a__mist"),
    )
    validate_patch_scope(sc, batch)
    new, changes = apply_patch_set(sc, batch)
    assert changes == translate_to_rfc6902(original, batch)
    assert [(op["op"], op["path"]) for op in changes] == [
        ("add", "/scenes/0/actions/1"),
        ("replace", "/scenes/0/actions/2/time_cost"),
        ("replace", "/scenes/0/actions/1/outcomes/0/1/is_doom_omen"),
        ("replace", "/scenes/0/actions/1/enabled_when"),
        ("add", "/qualities/flags/-"),
        ("add", "/events/-"),
        ("remove", "/scenes/0/actions/1"),
        ("replace", "/scenes/0/actions/1/time_cost"),
        ("remove", f"/qualities/flags/{len(sc.qualities.flags)}"),
        ("remove", f"/events/{len(sc.events)}"),
    ]
    assert "enabled_when" in changes[0]["value"] and changes[0]["value"]["enabled_when"] is None
    assert changes[3]["value"] == guard
    assert all("value" not in c for c in changes if c["op"] == "remove")
    assert sc.model_dump(mode="json") == original
    assert new == sc and new is not sc


@pytest.mark.parametrize("draft", [True, False])
def test_structural_additions_roundtrip(sc, draft):
    source = strip_texts(sc) if draft else sc
    add_evt = event()
    if draft:
        add_evt["event"]["text"] = [dict(seed="雾来了。")]
    new_action = action(source)
    new_action.pop("after")
    changed, ops = apply_patch_set(source, patch(new_action, add_evt, quality()))
    assert ops[0]["path"] == "/scenes/0/actions/-"
    assert changed.scenes[0].actions[-1].id == "AC_a__extra"
    assert changed.events[-1].id == "EV_a__mist"
    assert changed.qualities.flags[-1].id == "FL_a__mist"
    assert type(source).model_validate_json(changed.model_dump_json()) == changed


def test_text_slots_and_render_seeds(sc):
    draft = strip_texts(sc)
    labels = draft.scenes[0].actions[0].label
    labels[0] = labels[0].model_copy(update={"seed": "原始种子"})
    source = assemble_scenario(draft, extract_text_bundle(sc))
    batch = patch(
        slot("SC_a/first_visit"),
        slot("SC_c/first_visit", 1),
        slot("SC_a/revisit"),
        slot("AC_a__inspect/label"),
        slot("AC_a__inspect/outcome/success/text"),
        slot("EV_a1/text"),
        slot("ED_true/text"),
        slot("OV_bell"),
        slot("CX_boat/title"),
        slot("CX_boat/text"),
        slot("AT_a/goal_text"),
        dict(op="set_journal", knowledge="KN_a", journal="缆柱上的印记。"),
        scope="global",
        mode="text_only",
    )
    rewritten, ops = apply_patch_set(source, batch)
    assert [op["path"] for op in ops] == [
        "/scenes/0/text/first_visit/0/text",
        "/scenes/5/text/first_visit/1/text",
        "/scenes/0/text/revisit/0/text",
        "/scenes/0/actions/0/label/0/text",
        "/scenes/0/actions/0/outcomes/0/1/text/0/text",
        "/events/0/text/0/text",
        "/endings/0/text/0/text",
        "/overlays/0/text",
        "/codex_entries/0/title",
        "/codex_entries/0/text",
        "/structure/acts/0/goal_text",
        "/qualities/knowledge/0/journal",
    ]
    assert all(op["op"] == "replace" for op in ops)
    assert strip_texts(rewritten) == strip_texts(source) == draft
    assert rewritten.scenes[5].text.first_visit[0] == source.scenes[5].text.first_visit[0]
    assert rewritten.scenes[5].text.first_visit[1].text == ops[1]["value"]
    assert rewritten.qualities.knowledge[0].journal == "缆柱上的印记。"
    assert source.qualities.knowledge[0].journal != rewritten.qualities.knowledge[0].journal


@pytest.mark.parametrize(
    "bad",
    [
        field("AC_b__ring", "time_cost", 2),
        field("AC_a__missing", "time_cost", 2),
        field("SC_a", "actions", []),
        field("SC_a", "actions.0.time_cost", 1),
        field("SC_a", "actions/AC_a__inspect/id", "AC_b__stolen"),
        field("SC_a", "actions/AC_a__inspect", {}),
        field("SC_a", "act", "AT_c"),
        field("AC_a__inspect", "id", "AC_b__ring"),
        field("AC_a__inspect", "visible_when", dict(op="has", k="KN_unknown")),
        dict(op="remove_quality", id="AC_a__inspect"),
        dict(op="remove_quality", id="KN_a"),
        dict(op="remove_action", action="AC_a__stone"),  # CP_mid 仍在引用
        dict(op="remove_event", id="EV_a1"),
        dict(op="set_journal", knowledge="KN_a", journal="越界"),
        slot("OV_bell"),
        slot("SC_b/revisit"),
        slot("SC_a/first_visit", 9),
        slot("AC_a__inspect/outcome/failure/text"),
        slot("SC_a/act"),
        slot("AC_a__inspect/label/../../time_cost"),
        slot("AC_a__inspect/enabled_when"),
    ],
)
def test_atomic_scope_rejection(sc, bad):
    original = sc.model_dump_json()
    batch = patch(field("AC_a__inspect", "time_cost", 2), bad)
    for fn in (validate_patch_scope, apply_patch_set):
        with pytest.raises(PatchScopeError, match=E_PATCH_SCOPE) as error:
            fn(sc, batch)
        assert error.value.code == E_PATCH_SCOPE
        assert sc.model_dump_json() == original


@pytest.mark.parametrize(
    "case",
    ["foreign_id", "foreign_parent", "anchor", "event", "where", "flag", "duplicate", "overlay"],
)
def test_new_objects_cannot_change_ownership(sc, case):
    scope = "SC_a"
    if case == "event":
        op = event()
        op["event"]["id"] = "EV_b__mist"
    elif case == "where":
        op = event()
        op["event"]["when"]["args"][0]["scene"] = "SC_b"
    elif case == "flag":
        op = quality()
        op["definition"]["id"] = "FL_b__mist"
    elif case == "overlay":
        scope = "SC_b"
        op = field("OV_bell", "scene", "SC_a")
    else:
        op = action(sc)
        if case == "foreign_id":
            op["action"]["id"] = "AC_b__extra"
        elif case == "foreign_parent":
            op["scene"] = "SC_b"
        elif case == "anchor":
            scope = "global"
            op["after"] = "AC_b__display"
        else:
            op["action"]["id"] = "AC_a__inspect"
    with pytest.raises(PatchScopeError, match=E_PATCH_SCOPE):
        validate_patch_scope(sc, patch(op, scope=scope))


@pytest.mark.parametrize(
    "extra",
    [
        field("AC_a__inspect", "label", [dict(text="改名")]),
        dict(
            op="replace_condition",
            target="AC_a__inspect",
            field="visible_when",
            condition={"op": "true"},
        ),
    ],
)
def test_text_gate_rejects_mixed_package(sc, extra):
    batch = patch(slot("SC_a/first_visit"), extra, mode="text_only")
    with pytest.raises(PatchScopeError, match=E_PATCH_SCOPE):
        apply_patch_set(sc, batch)


@pytest.mark.parametrize("value", [-1, 0])
def test_v1_v2_failure_does_not_mutate_target(sc, value):
    original = sc.model_dump_json()
    batch = patch(action(sc), field("AC_a__inspect", "time_cost", value))
    with pytest.raises(ValidationError):
        apply_patch_set(sc, batch)
    assert sc.model_dump_json() == original


def test_json_pointer_escaping(sc):
    data = sc.model_dump(mode="json")
    data["scenes"][0]["x/y~z"] = 1
    saved = deepcopy(data)
    translated = translate_to_rfc6902(data, patch(field("SC_a", "x/y~z", 2)))
    assert translated == [{"op": "replace", "path": "/scenes/0/x~1y~0z", "value": 2}]
    assert data == saved


def test_global_patch_cannot_modify_truth(sc):
    fact = sc.truth.facts[0]
    op = field(fact.id, "statement", "伪造真相")
    with pytest.raises(PatchScopeError):
        apply_patch_set(strip_texts(sc), patch(op, scope="global"))
