"""流水线 §2 与 §5 的模型边界，离线校验。"""

import inspect
from typing import Any

import pytest
from pydantic import ValidationError

from aimud.contracts.constants import SEED_MAX
from aimud.contracts.llm import LLMCallLog, LLMClient, LLMConfig, LLMResponse, ProviderEndpoint
from aimud.contracts.patch import (
    AddAction,
    AddEvent,
    AddQuality,
    PatchSet,
    RepairDirective,
    SetField,
    SetJournal,
    SetTextSlot,
)
from aimud.contracts.pipeline import DraftAction, DraftEvent
from aimud.contracts.scenario import Action, Event

ENDPOINT = {
    "adapter": "openai_compatible",
    "base_url": "http://localhost/v1",
    "api_key_env": "API_KEY",
    "model_id": "local",
    "input_usd_per_mtok": 1,
    "output_usd_per_mtok": 0.5,
}
LOG = {
    "call_id": "call",
    "run_id": "run",
    "layer": "G5.5",
    "tier": "mid",
    "provider": "anthropic",
    "model_id": "local",
    "prompt_version": "M8/patch.v1",
    "attempt": 1,
    "input_tokens": 10,
    "output_tokens": 5,
    "cost_usd": 0,
    "latency_ms": 100,
    "status": "ok",
    "timestamp": "2026-12-13T00:00:00Z",
}


@pytest.mark.parametrize("mode", ["enabled", "disabled", None])
def test_provider_endpoint_thinking(mode: str | None) -> None:
    assert ProviderEndpoint.model_validate(ENDPOINT | {"thinking": mode}).thinking == mode


def test_provider_endpoint_thinking_default_and_invalid() -> None:
    assert ProviderEndpoint.model_validate(ENDPOINT).thinking is None
    with pytest.raises(ValidationError, match="thinking"):
        ProviderEndpoint.model_validate(ENDPOINT | {"thinking": "auto"})


def test_provider_endpoint_reasoning_effort_default() -> None:
    assert ProviderEndpoint.model_validate(ENDPOINT).reasoning_effort is None


@pytest.mark.parametrize("effort", ["low", "medium", "high"])
def test_provider_endpoint_reasoning_effort_accepts_valid_values(effort: str) -> None:
    endpoint = ProviderEndpoint.model_validate({**ENDPOINT, "reasoning_effort": effort})
    assert endpoint.reasoning_effort == effort


def test_provider_endpoint_reasoning_effort_rejects_invalid_value() -> None:
    with pytest.raises(ValidationError, match="reasoning_effort"):
        ProviderEndpoint.model_validate({**ENDPOINT, "reasoning_effort": "invalid"})


def test_llm_config_defaults_and_json() -> None:
    config = LLMConfig.model_validate(
        {
            "tiers": {"mid": ENDPOINT, "light": {**ENDPOINT, "adapter": "anthropic"}},
            "run_budget_usd": 0,
            "batch_budget_usd": 1.5,
        }
    )
    assert config.log_dir == "logs/llm"
    assert config.tiers["mid"].cache_read_usd_per_mtok == 0.0
    assert config.tiers["light"].timeout_sec == 120
    assert LLMConfig.model_validate_json(config.model_dump_json()) == config
    for invalid in (
        {"tiers": {"fast": ENDPOINT}},
        {"run_budget_usd": -1},
        {"batch_budget_usd": True},
    ):
        with pytest.raises(ValidationError):
            LLMConfig.model_validate({**config.model_dump(), **invalid})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("adapter", "unknown"),
        ("api_key_env", ""),
        ("api_key", "forbidden"),
        ("input_usd_per_mtok", float("nan")),
        ("output_usd_per_mtok", float("inf")),
        ("cache_read_usd_per_mtok", -1),
        ("input_usd_per_mtok", SEED_MAX + 1),
        ("input_usd_per_mtok", True),
        ("timeout_sec", 0),
        ("timeout_sec", SEED_MAX + 1),
    ],
)
def test_invalid_llm_config(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        LLMConfig.model_validate(
            {
                "tiers": {"mid": {**ENDPOINT, field: value}},
                "run_budget_usd": 1,
                "batch_budget_usd": 2,
            }
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("attempt", 0),
        ("input_tokens", SEED_MAX + 1),
        ("output_tokens", -1),
        ("cost_usd", -0.1),
        ("latency_ms", False),
        ("timestamp", "2026-12-13"),
        ("status", "skip"),
        ("tier", "fast"),
        ("layer", "M8"),
    ],
)
def test_invalid_log(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        LLMCallLog.model_validate({**LOG, field: value})


def test_response_is_typed_frozen_and_roundtrips() -> None:
    data = {
        "parsed": ENDPOINT,
        "model_id": LOG["model_id"],
        "provider": LOG["provider"],
        "prompt_version": LOG["prompt_version"],
        "attempts": 1,
        "total_cost_usd": 0,
        "total_latency_ms": LOG["latency_ms"],
        "logs": [LOG],
    }
    response = LLMResponse[ProviderEndpoint].model_validate(data)
    assert response.parsed == ProviderEndpoint.model_validate(ENDPOINT)
    assert response.logs[0].cache_read_tokens == 0 and response.logs[0].error_summary == ""
    assert LLMResponse[ProviderEndpoint].model_validate_json(response.model_dump_json()) == response
    with pytest.raises(ValidationError):
        response.attempts = 2
    for invalid in ({"parsed": {}}, {"total_cost_usd": -1}, {"attempts": False}, {"extra": 1}):
        with pytest.raises(ValidationError):
            LLMResponse[ProviderEndpoint].model_validate({**data, **invalid})


def test_structured_call_signature() -> None:
    params = inspect.signature(LLMClient.generate_structured).parameters
    assert list(params) == [
        "self",
        "schema",
        "run_id",
        "layer",
        "tier",
        "system_prompt",
        "user_prompt",
        "prompt_version",
        "max_retries",
        "temperature",
    ]
    assert all(p.kind == inspect.Parameter.KEYWORD_ONLY for p in list(params.values())[2:])
    assert params["max_retries"].default == 3 and params["temperature"].default is None


def test_text_patches_and_repair_directives() -> None:
    patch = PatchSet.model_validate(
        {
            "scope": "global",
            "mode": "text_only",
            "ops": [
                {"op": "set_text_slot", "slot": "AC_a__b/label", "text": "看表"},
                {"op": "set_journal", "knowledge": "KN_time", "journal": "钟面停在四时。"},
            ],
        }
    )
    assert patch.ops == [
        SetTextSlot(slot="AC_a__b/label", text="看表", variant_index=0),
        SetJournal(knowledge="KN_time", journal="钟面停在四时。"),
    ]
    rewrite = RepairDirective(level="T", action="llm_patch", patch_set=patch, reason="超长")
    assert rewrite.target_layer is None and rewrite.affected_scenes == []
    assert RepairDirective.model_validate_json(rewrite.model_dump_json()) == rewrite
    rollback = RepairDirective(
        level="L2", action="rollback", target_layer="G5.5", affected_scenes=["SC_a"], reason="重验"
    )
    assert rollback.patch_set is None
    for invalid in ({"level": "L5"}, {"action": "skip"}, {"affected_scenes": ["bad"]}):
        with pytest.raises(ValidationError):
            RepairDirective.model_validate({**rollback.model_dump(), **invalid})


@pytest.mark.parametrize(
    "invalid",
    [
        {"ops": []},
        {"ops": [{"op": "set_text", "slot": "x", "text": "a"}]},
        {"ops": [{"op": "set_text_slot", "slot": "", "text": "a"}]},
        {"ops": [{"op": "set_text_slot", "slot": "x", "text": "a", "variant_index": -1}]},
        {"ops": [{"op": "set_journal", "knowledge": "KN_a", "journal": "字" * 61}]},
        {"mode": "both"},
        {"scope": "bad"},
    ],
)
def test_invalid_patch_set(invalid: dict[str, object]) -> None:
    base = {"scope": "global", "ops": [{"op": "remove_event", "id": "EV_a"}]}
    with pytest.raises(ValidationError):
        PatchSet.model_validate({**base, "mode": "structural", **invalid})


def test_patch_mode_required() -> None:
    with pytest.raises(ValidationError):
        PatchSet.model_validate({"scope": "global", "ops": [{"op": "remove_event", "id": "EV_a"}]})


def test_scope_error_is_handled_by_m8() -> None:
    # 合法的结构操作由 M8 结合目标与 mode 判定越界，不能在 L0 丢失错误上下文。
    op = SetField(target="AC_b__look", field="time_cost", value=0)
    assert PatchSet(scope="SC_a", mode="text_only", ops=[op]).ops == [op]


@pytest.mark.parametrize("value", [SEED_MAX + 1, -SEED_MAX - 1, float("inf"), float("nan")])
def test_free_json_respects_jcs_domain(value: object) -> None:
    nested = {"a": [True, None, {"n": value}]}
    with pytest.raises(ValidationError):
        SetField.model_validate({"target": "SC_a", "field": "actions", "value": nested})
    with pytest.raises(ValidationError):
        AddQuality.model_validate({"scene": "SC_a", "kind": "flags", "definition": nested})


@pytest.mark.parametrize(
    ("action_type", "event_type"), [(Action, Event), (DraftAction, DraftEvent)]
)
def test_add_actions_and_events_at_both_stages(
    builders: Any, action_type: type, event_type: type
) -> None:
    action = builders["display_action"]()
    event = builders["conditional_event"]()
    if action_type is DraftAction:
        action["label"] = [{"seed": "环顾四周"}]
        action["outcomes"][0][1]["text"] = [{"seed": "结果"}]
        event["text"] = [{"seed": "条件事件"}]
    patch = PatchSet(
        scope="global",
        mode="structural",
        ops=[AddAction(scene="SC_start", action=action), AddEvent(event=event)],
    )
    assert isinstance(patch.ops[0], AddAction) and isinstance(patch.ops[0].action, action_type)
    assert isinstance(patch.ops[1], AddEvent) and isinstance(patch.ops[1].event, event_type)
    assert PatchSet.model_validate_json(patch.model_dump_json()) == patch


def test_provider_stream_is_opt_in() -> None:
    assert ProviderEndpoint.model_validate(ENDPOINT).stream is False
    assert ProviderEndpoint.model_validate(ENDPOINT | {"stream": True}).stream is True
    with pytest.raises(ValidationError, match="stream"):
        ProviderEndpoint.model_validate(ENDPOINT | {"stream": "invalid"})


@pytest.mark.parametrize("name", ["max_tokens", "stream_deadline_sec"])
def test_optional_positive_limits(name):
    assert getattr(ProviderEndpoint.model_validate(ENDPOINT), name) is None
    assert getattr(ProviderEndpoint.model_validate(ENDPOINT | {name: 120}), name) == 120
    with pytest.raises(ValidationError):
        ProviderEndpoint.model_validate(ENDPOINT | {name: 0})
