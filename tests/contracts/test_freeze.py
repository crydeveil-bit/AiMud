"""规范化哈希、冻结与加载。"""

import json
from typing import Any

import pytest
import rfc8785
from pydantic import ValidationError

from aimud.contracts.constants import SEED_MAX
from aimud.contracts.freeze import (
    ScenarioLoadError,
    canonical_bytes,
    freeze,
    load_frozen,
    scenario_sha256,
)
from aimud.contracts.hashing import seed53, stable_hash
from aimud.contracts.issues import E_HASH_MISMATCH
from aimud.contracts.scenario import Provenance, Scenario


def _prov() -> Provenance:
    return Provenance(
        contracts_version="2.0.0",
        validator_version="test",
        layer_hashes=[("G1", "abc")],
        prompt_versions=[("truth", "v1")],
        model_ids=[("truth", "model-x")],
        created_at="2026-12-12T00:00:00Z",
    )


def test_hash_is_stable(scenario_dict: Any) -> None:
    a = Scenario.model_validate(scenario_dict())
    b = Scenario.model_validate(scenario_dict())
    h = scenario_sha256(a)
    assert h == scenario_sha256(b) == scenario_sha256(a)
    assert len(h) == 64
    assert h == h.lower()


def test_hash_changes_with_any_text_char(scenario_dict: Any) -> None:
    base = scenario_sha256(Scenario.model_validate(scenario_dict()))
    paths = [
        ("meta", "title"),
        ("truth", "agenda"),
        ("scenes", 0, "text", "first_visit", 0, "text"),
        ("scenes", 0, "actions", 1, "outcomes", 0, 1, "narration_seed"),
        ("overlays", 0, "text"),
        ("endings", 0, "text", 0, "text"),
    ]
    for path in paths:
        d = scenario_dict()
        node: Any = d
        for p in path[:-1]:
            node = node[p]
        node[path[-1]] += "。"
        assert scenario_sha256(Scenario.model_validate(d)) != base, path


def test_canonical_bytes_independent_of_dict_key_order(scenario_dict: Any) -> None:
    def reorder(x: Any) -> Any:
        if isinstance(x, dict):
            return {k: reorder(x[k]) for k in sorted(x, reverse=True)}
        if isinstance(x, list):
            return [reorder(i) for i in x]
        return x

    a = Scenario.model_validate(scenario_dict())
    b = Scenario.model_validate(reorder(scenario_dict()))
    assert canonical_bytes(a) == canonical_bytes(b)
    assert canonical_bytes(a) == rfc8785.dumps(json.loads(a.model_dump_json()))
    # 规范化输出的键是排序的
    assert canonical_bytes(a).startswith(b'{"codex_entries":')


def test_freeze_roundtrip(scenario_dict: Any) -> None:
    sc = Scenario.model_validate(scenario_dict())
    frozen = freeze(sc, _prov())
    assert frozen.sha256 == scenario_sha256(sc)
    loaded = load_frozen(frozen.model_dump_json())
    assert loaded == frozen
    assert loaded.provenance == _prov()


def test_load_frozen_detects_tampering(scenario_dict: Any) -> None:
    frozen = freeze(Scenario.model_validate(scenario_dict()), _prov())
    raw = json.loads(frozen.model_dump_json())
    raw["scenario"]["scenes"][0]["text"]["first_visit"][0]["text"] = "你站在门房外。"
    with pytest.raises(ScenarioLoadError) as ei:
        load_frozen(json.dumps(raw, ensure_ascii=False))
    assert ei.value.code == E_HASH_MISMATCH
    assert E_HASH_MISMATCH in str(ei.value)


def test_load_frozen_detects_single_char_flip(scenario_dict: Any) -> None:
    frozen = freeze(Scenario.model_validate(scenario_dict()), _prov())
    text = frozen.model_dump_json()
    assert "守夜人" in text
    tampered = text.replace("守夜人", "守夜八", 1)
    with pytest.raises(ScenarioLoadError) as ei:
        load_frozen(tampered)
    assert ei.value.code == E_HASH_MISMATCH


def test_load_frozen_wrong_hash(scenario_dict: Any) -> None:
    frozen = freeze(Scenario.model_validate(scenario_dict()), _prov())
    raw = json.loads(frozen.model_dump_json())
    raw["sha256"] = "0" * 64
    with pytest.raises(ScenarioLoadError):
        load_frozen(json.dumps(raw))


def test_load_frozen_invalid_model_raises_validation_error(scenario_dict: Any) -> None:
    from pydantic import ValidationError

    frozen = freeze(Scenario.model_validate(scenario_dict()), _prov())
    raw = json.loads(frozen.model_dump_json())
    raw["scenario"]["meta"]["schema_version"] = "9.9"
    with pytest.raises(ValidationError):
        load_frozen(json.dumps(raw))


@pytest.mark.parametrize("seed", [-1, SEED_MAX + 1])
def test_seed_out_of_range(scenario_dict: Any, seed: int) -> None:
    d = scenario_dict()
    d["meta"]["seed"] = seed
    with pytest.raises(ValidationError) as exc:
        Scenario.model_validate(d)
    assert exc.value.errors()[0]["type"] == "E_SEED_RANGE"


def test_seed53_freezes(scenario_dict: Any) -> None:
    raw = stable_hash("phase0")
    assert seed53(raw) == raw & SEED_MAX
    for seed in (SEED_MAX, seed53(raw)):
        assert 0 <= seed <= (1 << 53) - 1
        d = scenario_dict()
        d["meta"]["seed"] = seed
        frozen = freeze(Scenario.model_validate(d), _prov())
        assert load_frozen(frozen.model_dump_json()).scenario.meta.seed == seed
