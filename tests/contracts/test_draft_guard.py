"""结构预览及手工重算摘要的草稿均不得进入发行链路。"""

import hashlib
import json
from typing import Any

import pytest
import rfc8785

from aimud.contracts.freeze import ScenarioLoadError, freeze, load_frozen, scenario_sha256
from aimud.contracts.issues import E_DRAFT_TEXT
from aimud.contracts.play import load_play_package, project_for_play
from aimud.contracts.scenario import FrozenScenario, Scenario


@pytest.mark.parametrize(
    ("path", "slot"),
    [
        (("scenes", 0, "text", "first_visit", 0, "text"), "SC_start/first_visit#0"),
        (("scenes", 0, "text", "first_visit", 1, "text"), "SC_start/first_visit#1"),
        (("scenes", 0, "text", "revisit", 0, "text"), "SC_start/revisit#0"),
        (("scenes", 0, "actions", 1, "label", 0, "text"), "AC_start__search/label#0"),
        (
            ("scenes", 0, "actions", 1, "outcomes", 1, 1, "text", 0, "text"),
            "AC_start__search/outcome/failure/text#0",
        ),
        (("events", 1, "text", 0, "text"), "EV_cs_up1/text#0"),
        (("endings", 2, "text", 0, "text"), "ED_safe/text#0"),
        (("overlays", 0, "text"), "OV_start__a"),
        (("qualities", "knowledge", 0, "journal"), "KN_a/journal"),
        (("codex_entries", 0, "title"), "CX_card/title"),
        (("codex_entries", 0, "text"), "CX_card/text"),
        (("structure", "acts", 0, "goal_text"), "AT_one/goal_text"),
    ],
)
def test_draft_rejected_in_every_slot(
    scenario_dict: Any, migrated: Any, path: tuple[str | int, ...], slot: str
) -> None:
    data = scenario_dict()
    data["scenes"][0]["text"]["first_visit"].insert(
        0, {"when": {"op": "has", "k": "KN_a"}, "text": "灯熄了。"}
    )
    data["codex_entries"] = [
        {
            "id": "CX_card",
            "title": "门房",
            "text": "门房里挂着一盏灯。",
            "world_anchors": [],
            "unlock_on": ["ED_true"],
            "fact_refs": ["FC_a"],
        }
    ]
    node = data
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = "前文[DRAFT:x]"
    sc = Scenario.model_validate(data)
    provenance = migrated["micro"].provenance
    with pytest.raises(ScenarioLoadError) as exc:
        freeze(sc, provenance)
    assert exc.value.code == E_DRAFT_TEXT and slot in exc.value.message

    forged = FrozenScenario(scenario=sc, sha256=scenario_sha256(sc), provenance=provenance)
    with pytest.raises(ScenarioLoadError) as exc:
        project_for_play(forged)
    assert exc.value.code == E_DRAFT_TEXT and slot in exc.value.message
    with pytest.raises(ScenarioLoadError) as exc:
        load_frozen(forged.model_dump_json())
    assert exc.value.code == E_DRAFT_TEXT


def test_rehashed_play_package_rejects_draft(migrated: Any) -> None:
    result = migrated["micro"]
    package = project_for_play(freeze(result.scenario, result.provenance))
    data = package.model_dump(mode="json", exclude={"sha256"})
    data["play"]["qualities"]["knowledge"][0]["journal"] = "[DRAFT:KN_a]"
    data["sha256"] = hashlib.sha256(rfc8785.dumps(data)).hexdigest()
    with pytest.raises(ScenarioLoadError) as exc:
        load_play_package(json.dumps(data))
    assert exc.value.code == E_DRAFT_TEXT


def test_narration_seed_is_not_rendered_text(migrated: Any) -> None:
    result = migrated["micro"]
    data = result.scenario.model_dump(mode="json")
    data["scenes"][0]["actions"][0]["outcomes"][0][1]["narration_seed"] = "[DRAFT:x]"
    package = project_for_play(freeze(Scenario.model_validate(data), result.provenance))
    assert "[DRAFT:" not in package.model_dump_json()
