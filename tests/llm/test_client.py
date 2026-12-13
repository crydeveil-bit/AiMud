"""M4 离线调用。结构错误回喂、按尝试记账与请求前熔断。"""

from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from aimud.contracts.llm import (
    BudgetLimitExceeded,
    LLMCallLog,
    LLMClient,
    LLMConfig,
    ProviderEndpoint,
)
from aimud.contracts.pipeline import TickPlan
from aimud.llm import (
    AdapterError,
    BatchBudget,
    Completion,
    DefaultLLMClient,
    FakeLLMClient,
    StructuredOutputError,
    load_llm_config,
)

_ENV = "AIMUD_OFFLINE_CREDENTIAL"
_VALID = {"tick": 1, "events": ["EV_bell"]}
_PROMPT = "G2/macro.v1"


def _config(tmp_path: Path, *, run: float = 1.0, batch: float = 2.0) -> LLMConfig:
    endpoint = ProviderEndpoint(
        adapter="openai_compatible",
        base_url="http://localhost/v1",
        api_key_env=_ENV,
        model_id="offline",
        input_usd_per_mtok=1,
        output_usd_per_mtok=2,
    )
    return LLMConfig(
        tiers={"strong": endpoint},
        run_budget_usd=run,
        batch_budget_usd=batch,
        log_dir=str(tmp_path / "logs" / "llm"),
    )


def _call(client: LLMClient, **overrides: Any):
    params = dict(
        run_id="run-a",
        layer="G2",
        tier="strong",
        system_prompt="规划幕钟。",
        user_prompt="填写钟声事件。",
        prompt_version=_PROMPT,
    )
    return client.generate_structured(TickPlan, **(params | overrides))


def _persisted(directory: Path) -> list[LLMCallLog]:
    return [
        LLMCallLog.model_validate_json(line)
        for path in sorted(directory.rglob("*.jsonl"))
        for line in path.read_bytes().splitlines()
    ]


def test_load_config_without_reading_secrets(tmp_path, monkeypatch):
    monkeypatch.delenv(_ENV, raising=False)
    path = tmp_path / "llm_config.json"
    with pytest.raises(FileNotFoundError):
        load_llm_config(path)
    config = _config(tmp_path)
    path.write_text(config.model_dump_json(), encoding="utf-8")
    assert load_llm_config(path) == config
    path.write_text('{"tiers": {}, "run_budget_usd": -1, "batch_budget_usd": 1}', encoding="utf-8")
    with pytest.raises(ValidationError):
        load_llm_config(path)


def test_missing_env_stops_before_transport_and_records_error(tmp_path, monkeypatch):
    monkeypatch.delenv(_ENV, raising=False)

    def unexpected_transport(*args, **kwargs):
        pytest.fail("缺少凭据时不应进入 transport")

    client = DefaultLLMClient(_config(tmp_path), transport=unexpected_transport)
    with pytest.raises(RuntimeError, match=_ENV):
        _call(client)
    assert [log.status for log in client.logs] == ["error"]
    assert _persisted(tmp_path) == list(client.logs)


def test_schema_retry_feedback_cost_and_jsonl(tmp_path, monkeypatch):
    marker = uuid4().hex
    monkeypatch.setenv(_ENV, marker)
    client = FakeLLMClient(
        [
            Completion(data={"events": ["EV_bell"]}, cost_usd=0.1),
            Completion(data={"tick": marker, "events": ["EV_bell"]}, cost_usd=0.2),
            Completion(data=_VALID, cost_usd=0.3),
        ],
        config=_config(tmp_path),
    )
    response = _call(client)
    assert response.parsed == TickPlan.model_validate(_VALID)
    assert response.attempts == len(client.calls) == 3
    assert response.total_cost_usd == pytest.approx(0.6)
    assert response.total_latency_ms == sum(log.latency_ms for log in response.logs)
    assert response.logs == tuple(client.logs) == tuple(_persisted(tmp_path))
    assert [log.cost_usd for log in response.logs] == [0.1, 0.2, 0.3]
    assert [log.status for log in response.logs] == ["schema_retry", "schema_retry", "ok"]
    assert [log.attempt for log in response.logs] == [1, 2, 3]
    assert all(log.run_id == "run-a" and log.prompt_version == _PROMPT for log in response.logs)
    first, second, third = client.calls
    assert first.user_prompt == "填写钟声事件。"
    for request, code in ((second, "missing"), (third, "int_type")):
        assert first.user_prompt in request.user_prompt
        assert "tick" in request.user_prompt and code in request.user_prompt
        assert marker not in request.user_prompt
    assert marker not in response.model_dump_json()


def test_malformed_json_then_success_from_routed_callbacks(tmp_path):
    def callback(request):
        assert request.schema is TickPlan
        assert request.layer == "G2" and request.tier == "strong"
        assert "json_invalid" in request.user_prompt
        return _VALID

    other = "G2/tick.v1"
    client = FakeLLMClient(
        {
            ("G2", _PROMPT): ["{", callback],
            ("G2", other): [_VALID | {"tick": 2}],
        },
        log_dir=tmp_path,
    )
    assert _call(client, prompt_version=other).parsed.tick == 2
    response = _call(client)
    assert response.parsed.tick == 1
    assert response.attempts == 2
    assert [log.status for log in client.logs] == ["ok", "schema_retry", "ok"]
    assert _persisted(tmp_path) == list(client.logs)


@pytest.mark.parametrize("retries", [None, 0, 1, 9])
def test_retry_exhaustion_attaches_all_attempts(tmp_path, retries):
    marker = uuid4().hex
    client = FakeLLMClient(lambda request: {"tick": marker, "events": []}, log_dir=tmp_path)
    kwargs = {} if retries is None else {"max_retries": retries}
    with pytest.raises(StructuredOutputError) as caught:
        _call(client, **kwargs)
    attempts = 4 if retries is None else min(3, retries) + 1
    assert len(client.calls) == len(caught.value.logs) == attempts
    assert list(caught.value.logs) == list(client.logs) == _persisted(tmp_path)
    assert all(log.status == "schema_retry" for log in client.logs[:-1])
    assert all(log.error_summary for log in client.logs)
    assert marker not in str(caught.value)
    assert all(marker not in log.model_dump_json() for log in client.logs)


def test_extra_field_does_not_leak_into_feedback_or_logs(tmp_path, monkeypatch):
    marker = uuid4().hex
    monkeypatch.setenv(_ENV, marker)
    client = FakeLLMClient(
        [_VALID | {f"Authorization: Bearer {marker}": "bad"}, _VALID], config=_config(tmp_path)
    )
    response = _call(client)
    assert response.attempts == 2
    feedback = client.calls[-1].user_prompt
    assert "extra_forbidden" in feedback
    for text in (feedback, response.model_dump_json(), _persisted(tmp_path)[0].error_summary):
        assert marker not in text and "Authorization" not in text


def test_run_budget_checked_before_retry_and_isolated_per_run(tmp_path):
    client = FakeLLMClient(
        [Completion(data={}, cost_usd=0.5), _VALID],
        config=_config(tmp_path, run=0.5),
    )
    with pytest.raises(BudgetLimitExceeded):
        _call(client)
    assert len(client.calls) == 1
    first, abort = client.logs
    assert (first.status, abort.status) == ("schema_retry", "budget_abort")
    assert abort.cost_usd == 0 and abort.attempt == 2
    assert _persisted(tmp_path) == list(client.logs)
    assert _call(client, run_id="run-b").parsed.tick == 1
    assert len(client.calls) == 2


def test_run_budget_accumulates_across_calls(tmp_path):
    client = FakeLLMClient(
        lambda request: Completion(data=_VALID, cost_usd=0.3),
        config=_config(tmp_path, run=0.5),
    )
    _call(client)
    _call(client)
    with pytest.raises(BudgetLimitExceeded):
        _call(client)
    assert len(client.calls) == 2
    assert [log.status for log in client.logs] == ["ok", "ok", "budget_abort"]
    assert _persisted(tmp_path) == list(client.logs)


@pytest.mark.parametrize("scope", ["run", "batch"])
def test_decimal_budget_stops_at_exact_limit(tmp_path, scope):
    # 直接累加二进制浮点数时，10 次 0.1 会略小于 1，错误放行第 11 次。
    client = FakeLLMClient(
        lambda request: Completion(data=_VALID, cost_usd=0.1),
        config=_config(tmp_path, run=1, batch=1 if scope == "batch" else 2),
    )
    for index in range(10):
        _call(client, run_id="single" if scope == "run" else f"run-{index}")
    with pytest.raises(BudgetLimitExceeded):
        _call(client, run_id="single" if scope == "run" else "another")
    assert len(client.calls) == 10
    assert client.logs[-1].status == "budget_abort"


def test_shared_batch_budget_stops_another_run_before_call(tmp_path):
    config = _config(tmp_path, batch=0.75)
    batch = BatchBudget()
    first = FakeLLMClient([Completion(data=_VALID, cost_usd=0.75)], config=config, batch=batch)
    second = FakeLLMClient([_VALID], config=config, batch=batch)
    _call(first)
    with pytest.raises(BudgetLimitExceeded):
        _call(second, run_id="run-b")
    assert not second.calls
    (abort,) = second.logs
    assert abort.run_id == "run-b" and abort.status == "budget_abort" and abort.cost_usd == 0
    assert sorted(_persisted(tmp_path), key=lambda log: log.run_id) == [*first.logs, abort]


def test_offset_feedback_is_static():
    from aimud.llm.client import _safe_message

    assert _safe_message("E_OFFSET_DEF", "untrusted input") == (
        "entry_offset 须首幕为 null；thresholds 为 0-2 个严格降序正整数；"
        "offsets 长 len(thresholds)+1、首项 0、严格升序且均小于 steps_per_tick"
    )


def test_safe_union_and_custom_rule_feedback(tmp_path):
    from aimud.contracts.pipeline import DraftEvent

    secret = f"Authorization: Bearer {uuid4().hex}"
    valid = dict(id="EV_a", kind="tick", effects=[], text=[{"seed": "声"}], narration_seed="声")
    bad = valid | {
        "when": {"op": "all", "args": [{"op": secret}]},
        "effects": [{"type": "give_item", "var": secret, secret: secret}],
    }
    client = FakeLLMClient([bad, valid | {"act": "AT_a"}, valid], log_dir=tmp_path)
    response = client.generate_structured(
        DraftEvent,
        run_id="run-a",
        layer="G2",
        tier="strong",
        system_prompt="system",
        user_prompt="user",
        prompt_version=_PROMPT,
    )
    assert "$.when.all.args.0:union_tag_invalid" in client.calls[1].user_prompt
    assert "$.effects.0.give_item.var:E_ID_FORMAT" in client.calls[1].user_prompt
    assert (
        "E_ACT_FIELD 全局 knowledge(含摘要)/progress/items/flags 必填 act；"
        "tiered 与局部(__)变量 act 须为 null；DraftEvent 仅全局 conditional 填 act"
        "（G2 GlobalEventDraft 的 tick 与 conditional 填 act，tier_cross 为 null）"
    ) in client.calls[2].user_prompt
    for text in [response.model_dump_json(), *(r.user_prompt for r in client.calls)]:
        assert "Authorization" not in text and secret.split()[-1] not in text


@pytest.mark.parametrize("failure", [ValueError, RecursionError])
def test_json_parser_failure_is_charged_and_retried(tmp_path, monkeypatch, failure):
    import json

    malformed = "9" * 5000
    original = json.loads

    def decode(data, *args, **kwargs):
        if data == malformed:
            raise failure("secret")
        return original(data, *args, **kwargs)

    monkeypatch.setattr(json, "loads", decode)
    client = FakeLLMClient(
        [
            Completion(malformed, input_tokens=12, output_tokens=35, cost_usd=0.25),
            Completion(_VALID, cost_usd=0.1),
        ],
        config=_config(tmp_path),
    )
    response = _call(client)
    assert response.attempts == 2
    assert response.total_cost_usd == client.batch.runs["run-a"] == client.batch.total_usd == 0.35
    first, second = _persisted(tmp_path)
    assert (first.status, second.status) == ("schema_retry", "ok")
    assert (first.input_tokens, first.output_tokens, first.cost_usd) == (12, 35, 0.25)
    assert first.error_summary == "$:json_invalid"
    assert client.calls[1].user_prompt == client.calls[0].user_prompt + "\n$:json_invalid"


def test_check_order_and_secret_tag_share_safe_retry_hint(tmp_path):
    from aimud.contracts.scenario import Check

    secret = f"Authorization: Bearer {uuid4().hex}"
    valid = dict(tag="RQ_lore", risk="mid", outcomes_allowed=["success", "failure", "partial"])
    client = FakeLLMClient(
        [
            valid | {"outcomes_allowed": ["success", "partial", "failure"]},
            valid | {"tag": secret},
            valid,
        ],
        log_dir=tmp_path / "logs" / "llm",
    )
    result = client.generate_structured(
        Check,
        run_id="run-a",
        layer="G4",
        tier="mid",
        system_prompt="system",
        user_prompt="user",
        prompt_version="G4/scene.v1",
    )
    assert result.attempts == 3
    hint = (
        "check.tag 须在全局标签表内，outcomes_allowed 须含 success、无重复"
        "且按 [success, failure, partial] 顺序排列"
    )
    logs = _persisted(tmp_path)
    for i, field in enumerate(("outcomes_allowed", "tag")):
        expected = f"$.{field}:E_CHECK_DEF {hint}"
        assert logs[i].error_summary == expected
        assert client.calls[i + 1].user_prompt == f"user\n{expected}"
    assert secret.split()[-1] not in result.model_dump_json()


@pytest.mark.parametrize("reason", ["length", "max_tokens"])
def test_truncated_valid_output_is_charged_and_retried(tmp_path, reason):
    client = FakeLLMClient(
        [Completion(_VALID, 20, 30, cost_usd=0.2, finish_reason=reason), _VALID], log_dir=tmp_path
    )
    result = _call(client)
    assert result.attempts == 2 and result.total_cost_usd == 0.2
    row = _persisted(tmp_path)[0]
    assert row.status == "schema_retry" and row.output_tokens == 30
    assert row.error_summary == "$:output_truncated 模型输出达到长度上限被截断"


def test_refusal_charged_once_without_retry(tmp_path):
    client = FakeLLMClient(
        [Completion(_VALID, 20, 30, cost_usd=0.2, refusal=True)], log_dir=tmp_path
    )
    with pytest.raises(AdapterError, match="模型因安全审查拒绝输出"):
        _call(client)
    (row,) = _persisted(tmp_path)
    assert row.status == "error" and row.error_summary == "content_filter"
    assert row.cost_usd == client.batch.total_usd == 0.2 and row.input_tokens == 20


@pytest.mark.parametrize("lang", ["json", ""])
def test_single_outer_fence_only(tmp_path, lang):
    block = f'```{lang}\n{{"tick":1,"events":["EV_bell"]}}\n```'
    client = FakeLLMClient(
        ["intro " + block, block + " tail", block + "\n" + block, block], log_dir=tmp_path
    )
    assert _call(client).attempts == 4
