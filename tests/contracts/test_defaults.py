"""C0 第 1 节「默认值」：可空字段默认 None，几个列表字段默认 []，且不影响哈希。"""

import json
from typing import Any

import pytest

from aimud.contracts.config import MetricThreshold
from aimud.contracts.enums import Severity
from aimud.contracts.freeze import canonical_bytes, scenario_sha256
from aimud.contracts.issues import Issue
from aimud.contracts.pipeline import LayerEnvelope, TickPlan, content_digest
from aimud.contracts.qualities import TieredDef
from aimud.contracts.scenario import Action, Event, OutcomeBlock, Scenario
from aimud.contracts.text import TextVariant
from aimud.contracts.truth import Entity, Fact

F1_SHA256 = "56213d4200f84bbf373cad74fe646027b9849ab05a8cc1b5db1312df7f02a7bc"

# (构造器名 / 额外基底, 模型, 省略字段 -> 期望默认)
_CASES: list[tuple[str, Any, dict[str, Any]]] = [
    ("block", OutcomeBlock, {"cost_tags": [], "disposition_tags": []}),
    (
        "check_action",
        Action,
        {"enabled_when": None, "tags": []},
    ),
    ("display_action", Action, {"enabled_when": None, "check": None, "tags": []}),
    ("conditional_event", Event, {"cost_tags": [], "disposition_tags": []}),
    (
        "tick_event",
        Event,
        {"when": None, "trigger_mode": None, "cost_tags": [], "disposition_tags": []},
    ),
    ("tiered", TieredDef, {"cross_events": []}),
]


@pytest.mark.parametrize(("name", "model", "defaults"), _CASES)
def test_omitted_fields_get_defaults(
    name: str, model: Any, defaults: dict[str, Any], builders: Any
) -> None:
    d = builders[name]()
    for k in defaults:
        del d[k]
    obj = model.model_validate(d)
    for k, v in defaults.items():
        assert getattr(obj, k) == v


def test_default_lists_are_independent() -> None:
    a = Entity.model_validate({"id": "EN_a", "name": "n", "anchors": ["x"]})
    b = Entity.model_validate({"id": "EN_b", "name": "n", "anchors": ["x"]})
    assert a.aliases == [] and a.aliases is not b.aliases


def test_entity_fact_textvariant_defaults() -> None:
    e = Entity.model_validate({"id": "EN_a", "name": "n", "anchors": ["x"]})
    assert e.aliases == []
    f = Fact.model_validate(
        {
            "id": "FC_a",
            "entity": "EN_a",
            "attr": "state",
            "value": "v",
            "statement": "s",
            "spoiler_terms": [],
        }
    )
    assert f.time is None
    assert TextVariant.model_validate({"text": "t"}).when is None


def test_other_models_defaults() -> None:
    m = MetricThreshold(name="x", kind="hard")
    assert m.min is None and m.max is None
    i = Issue(code="c", severity=Severity.error, message="m", refs=[], layer="V1")
    assert i.trace is None
    assert TickPlan(tick=1, events=["EV_a"]).events == ["EV_a"]
    env = LayerEnvelope[str](
        layer="G0",
        content="c",
        content_hash=content_digest("c"),
        parents=[],
        created_at="2026-12-13T00:00:00Z",
    )
    assert env.prompt_version is None and env.model_id is None


_DEFAULT_LISTS = {"cost_tags", "disposition_tags", "tags", "aliases", "cross_events"}
_DEFAULT_NONES = {"enabled_when", "check", "when", "trigger_mode", "time"}


def _strip(o: Any) -> Any:
    if isinstance(o, dict):
        out: dict[str, Any] = {}
        for k, v in o.items():
            if k in _DEFAULT_LISTS and v == []:
                continue
            if k in _DEFAULT_NONES and v is None:
                continue
            out[k] = _strip(v)
        return out
    if isinstance(o, list):
        return [_strip(x) for x in o]
    return o


def test_omitting_defaults_does_not_change_hash(scenario_dict: Any) -> None:
    full = scenario_dict()
    slim = _strip(full)
    assert slim != full  # 确实精简了
    a = Scenario.model_validate_json(json.dumps(full))
    b = Scenario.model_validate_json(json.dumps(slim))
    assert a == b
    assert scenario_sha256(a) == scenario_sha256(b)
    assert canonical_bytes(a) == canonical_bytes(b)
    dumped = json.dumps(b.model_dump(mode="json"))
    for key in ('"cost_tags": []', '"enabled_when": null', '"check": null'):
        assert key in dumped
    assert '"when": null' in dumped


def test_f1_hash_and_slim_equivalence(migrated) -> None:
    raw = migrated["micro"].scenario.model_dump(mode="json")
    full = Scenario.model_validate(raw)
    slim = Scenario.model_validate(_strip(raw))
    assert scenario_sha256(full) == F1_SHA256
    assert scenario_sha256(slim) == F1_SHA256
    assert canonical_bytes(full) == canonical_bytes(slim)
