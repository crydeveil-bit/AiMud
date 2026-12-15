"""厂商协议测试。全部使用注入的 transport 或替换 urllib 的离线响应。"""

import json
import traceback
from hashlib import sha256
from http.client import IncompleteRead
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock
from urllib.error import HTTPError, URLError
from urllib.request import Request
from uuid import uuid4

import pytest

from aimud.contracts.llm import BudgetLimitExceeded, LLMConfig, ProviderEndpoint
from aimud.contracts.patch import PatchSet
from aimud.contracts.pipeline import GlobalEventDraft, MacroPlan, TickPlan
from aimud.contracts.truth import Truth
from aimud.llm import AdapterError, AnthropicAdapter, DefaultLLMClient, OpenAICompatibleAdapter
from aimud.llm.adapters import _cyclic_defs, _simplify_wire_schema

_ENV = "AIMUD_STUB_CREDENTIAL"
_OUTPUT = {"tick": 1, "events": ["EV_bell"]}


@pytest.fixture
def credential(monkeypatch: pytest.MonkeyPatch) -> str:
    value = uuid4().hex
    monkeypatch.setenv(_ENV, value)
    return value


def _endpoint(adapter: str, url: str = "https://provider.invalid/v1/") -> ProviderEndpoint:
    return ProviderEndpoint(
        adapter=adapter,
        base_url=url,
        api_key_env=_ENV,
        model_id="offline",
        input_usd_per_mtok=2.0,
        output_usd_per_mtok=5.0,
        cache_read_usd_per_mtok=0.1,
        timeout_sec=42,
    )


def _encode(payload: object) -> bytes:
    return json.dumps(payload).encode()


def _openai(message: dict, **usage: object) -> bytes:
    return _encode(
        {
            "choices": [{"message": message}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20, **usage},
        }
    )


@pytest.fixture(params=["openai_compatible", "anthropic"])
def retry_target(
    request: pytest.FixtureRequest,
) -> tuple[type[OpenAICompatibleAdapter] | type[AnthropicAdapter], ProviderEndpoint, bytes, object]:
    if request.param == "openai_compatible":
        output = json.dumps(_OUTPUT)
        return (
            OpenAICompatibleAdapter,
            _endpoint(request.param),
            _openai({"content": output}),
            output,
        )
    body = _encode(
        {
            "content": [{"type": "tool_use", "input": _OUTPUT}],
            "usage": {"input_tokens": 100, "output_tokens": 20},
        }
    )
    return AnthropicAdapter, _endpoint(request.param), body, _OUTPUT


def test_http_503_retries_then_succeeds(credential: str, retry_target) -> None:
    adapter_class, endpoint, body, output = retry_target
    delays: list[float] = []
    transport = Mock(side_effect=[(503, b""), (503, b""), (200, body)])
    reply = adapter_class(transport, sleep=delays.append).send(
        endpoint, TickPlan, "system", "user", None
    )
    assert reply.data == output
    assert transport.call_count == 3
    assert delays == [2.0, 4.0]


@pytest.mark.parametrize("raised", [False, True])
def test_http_503_exhausts_retries(credential: str, retry_target, raised: bool) -> None:
    adapter_class, endpoint, _, _ = retry_target
    delays: list[float] = []
    error_bodies: list[BytesIO] = []

    def fail(request: Request, timeout: int) -> tuple[int, bytes]:
        headers = dict(request.header_items())
        body = str(headers).encode()
        if raised:
            stream = BytesIO(body)
            error_bodies.append(stream)
            raise HTTPError(request.full_url, 503, str(headers), headers, stream)
        return 503, body

    transport = Mock(side_effect=fail)
    with pytest.raises(AdapterError) as error:
        adapter_class(transport, sleep=delays.append).send(
            endpoint, TickPlan, "system", "user", None
        )
    assert str(error.value) == "模型请求返回 HTTP 503"
    assert error.value.__context__ is None
    assert transport.call_count == 5
    assert delays == [2.0, 4.0, 8.0, 16.0]
    assert all(stream.closed for stream in error_bodies)


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_non_retryable_http_status_does_not_back_off(
    credential: str, retry_target, status: int
) -> None:
    adapter_class, endpoint, _, _ = retry_target
    delays: list[float] = []
    transport = Mock(return_value=(status, credential.encode()))
    with pytest.raises(AdapterError) as error:
        adapter_class(transport, sleep=delays.append).send(
            endpoint, TickPlan, "system", "user", None
        )
    assert str(error.value) == f"模型请求返回 HTTP {status}"
    expected = 3 if status == 400 and adapter_class is OpenAICompatibleAdapter else 1
    assert transport.call_count == expected
    assert delays == []


@pytest.mark.parametrize("failure", [TimeoutError, URLError])
def test_transient_transport_error_retries_then_succeeds(
    credential: str, retry_target, failure: type[TimeoutError] | type[URLError]
) -> None:
    adapter_class, endpoint, body, output = retry_target
    delays: list[float] = []
    transport = Mock(side_effect=[failure(credential), (200, body)])
    reply = adapter_class(transport, sleep=delays.append).send(
        endpoint, TickPlan, "system", "user", None
    )
    assert reply.data == output
    assert transport.call_count == 2
    assert delays == [2.0]


def test_openai_tool_payload_cache_and_bad_arguments(credential: str) -> None:
    # 厂商外层 JSON 有效，但模型给出的 arguments 损坏，应留给 L0 校验并照常计费。
    tool = {"function": {"arguments": "{"}}
    body = _openai({"tool_calls": [tool]}, prompt_tokens_details={"cached_tokens": 60})
    transport = Mock(return_value=(200, body))
    reply = OpenAICompatibleAdapter(transport).send(
        _endpoint("openai_compatible"), TickPlan, "系统", "用户", 0.0
    )
    request, timeout = transport.call_args.args
    assert timeout == 42 and request.get_method() == "POST"
    assert request.full_url == "https://provider.invalid/v1/chat/completions"
    assert request.get_header("Authorization") == f"Bearer {credential}"
    assert request.get_header("Content-type") == "application/json"
    assert request.get_header("User-agent") == "AiMud/1.0"
    assert not request.has_header("X-opencode-session")
    assert credential.encode() not in request.data
    payload = json.loads(request.data)
    assert payload["model"] == "offline" and payload["temperature"] == 0.0
    assert "stream" not in payload and "stream_options" not in payload
    assert payload["messages"] == [
        {"role": "system", "content": "系统"},
        {"role": "user", "content": "用户"},
    ]
    function = payload["tools"][0]["function"]
    assert function["parameters"] == TickPlan.model_json_schema()
    assert payload["tool_choice"] == {"type": "function", "function": {"name": function["name"]}}
    assert reply.data == "{"
    assert (reply.input_tokens, reply.output_tokens, reply.cache_read_tokens) == (100, 20, 60)
    assert reply.cost_usd == pytest.approx((40 * 2 + 60 * 0.1 + 20 * 5) / 1e6)


@pytest.mark.parametrize(
    ("url", "with_audit", "session"),
    [
        ("https://opencode.ai/inference/go/openai/v1", True, "digest"),
        ("https://opencode.ai/zen/go/v1", False, "aimud-local"),
        ("https://Go.OpenCode.AI/zen/go/v1", True, "digest"),
        ("http://opencode.ai/zen/go/v1", True, None),
        ("https://opencode.ai@provider.invalid/v1", True, None),
        ("https://evil-opencode.ai/zen/go/v1", True, None),
        ("https://evil-opencode.ai.example.com/zen/go/v1", True, None),
    ],
)
def test_openai_request_session(
    credential: str, tmp_path: Path, url: str, with_audit: bool, session: str | None
) -> None:
    endpoint = _endpoint("openai_compatible", url)
    transport = Mock(return_value=(200, _openai({"content": json.dumps(_OUTPUT)})))
    run_id = "离线任务-offline-run"
    if with_audit:
        config = LLMConfig(
            tiers={"strong": endpoint},
            log_dir=str(tmp_path),
            run_budget_usd=1,
            batch_budget_usd=1,
        )
        DefaultLLMClient(config, transport=transport).generate_structured(
            TickPlan,
            run_id=run_id,
            layer="G2",
            tier="strong",
            system_prompt="system",
            user_prompt="user",
            prompt_version="G2/macro.v1",
        )
    else:
        OpenAICompatibleAdapter(transport).send(endpoint, TickPlan, "system", "user", None)

    transport.assert_called_once()
    request = transport.call_args.args[0]
    assert request.full_url == f"{url}/chat/completions"
    assert request.get_header("User-agent") == "AiMud/1.0"
    if session == "digest":
        session = "aimud-" + sha256(f"opencode:{run_id}".encode()).hexdigest()
    assert request.get_header("X-opencode-session") == session
    assert "X-opencode-session" not in request.headers


def test_openai_response_format_and_urllib(
    credential: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = json.dumps(_OUTPUT)
    response = BytesIO(
        _openai({"content": text}, prompt_tokens_details=None, prompt_cache_hit_tokens=20)
    )
    response.status = 200
    urlopen = Mock(return_value=response)
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    reply = OpenAICompatibleAdapter(use_tools=False).send(
        _endpoint("openai_compatible"), TickPlan, "系统", "用户", None
    )
    assert response.closed and urlopen.call_args.kwargs["timeout"] == 42
    payload = json.loads(urlopen.call_args.args[0].data)
    assert "temperature" not in payload and "tools" not in payload
    assert payload["response_format"]["type"] == "json_schema"
    assert payload["response_format"]["json_schema"]["schema"] == TickPlan.model_json_schema()
    assert reply.data == text and reply.cache_read_tokens == 20


def test_simplify_macro_plan_wire_schema() -> None:
    raw = MacroPlan.model_json_schema()
    simplified = _simplify_wire_schema(raw)
    assert raw == MacroPlan.model_json_schema()
    assert simplified["properties"]["title"]["type"] == "string"
    assert "title" not in simplified["properties"]["title"]
    assert "minItems" in raw["properties"]["acts"]
    assert "minItems" not in simplified["properties"]["acts"]
    for name in ("CondAll", "CondAny", "CondNot"):
        assert simplified["$defs"][name] == {"type": "object"}
    has_knowledge = simplified["$defs"]["CondHas"]["properties"]["k"]
    assert "pattern" in raw["$defs"]["CondHas"]["properties"]["k"]
    assert has_knowledge == {"type": "string"}


def test_cyclic_tools_fall_back_directly_to_cached_json(credential: str) -> None:
    raw = MacroPlan.model_json_schema()
    assert _cyclic_defs(raw["$defs"]) == {"CondAll", "CondAny", "CondNot"}
    ok = (200, _openai({"content": "{}"}))
    transport = Mock(side_effect=[(400, b""), ok, ok])
    adapter = OpenAICompatibleAdapter(transport)
    for _ in range(2):
        adapter.send(_endpoint("openai_compatible"), MacroPlan, "系统", "用户", None)
    first, fallback, cached = [json.loads(c.args[0].data) for c in transport.call_args_list]
    assert first["tools"][0]["function"]["parameters"] == raw
    assert fallback == cached
    assert fallback["response_format"] == {"type": "json_object"}
    assert "tools" not in fallback and "tool_choice" not in fallback
    assert fallback["messages"][0]["content"] == (
        "系统\n\n请严格遵守以下完整 JSON Schema 规范：\n"
        + json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
    )


@pytest.mark.parametrize("use_tools, failures", [(True, 1), (True, 2), (False, 1)])
def test_openai_complex_schema_falls_back(credential: str, use_tools: bool, failures: int) -> None:
    text = json.dumps({"title": "离线测试"})
    success_message = (
        {"tool_calls": [{"function": {"arguments": text}}]}
        if use_tools and failures == 1
        else {"content": text}
    )
    transport = Mock(side_effect=[(400, b"")] * failures + [(200, _openai(success_message))])
    sleep = Mock()
    reply = OpenAICompatibleAdapter(transport, use_tools=use_tools, sleep=sleep).send(
        _endpoint("openai_compatible"), Truth, "系统", "用户", None
    )
    assert reply.data == text
    sleep.assert_not_called()
    initial, *fallbacks = [json.loads(call.args[0].data) for call in transport.call_args_list]
    raw = Truth.model_json_schema()
    assert not _cyclic_defs(raw["$defs"])
    assert initial["messages"][0]["content"] == "系统"
    if use_tools:
        assert initial["tools"][0]["function"]["parameters"] == raw
        simplified = fallbacks[0]
        assert simplified["tools"][0]["function"]["parameters"] == _simplify_wire_schema(raw)
        assert simplified["tool_choice"] == initial["tool_choice"]
        assert "response_format" not in simplified
    else:
        assert initial["response_format"]["type"] == "json_schema"
        assert initial["response_format"]["json_schema"]["schema"] == raw

    assert len(fallbacks) == failures
    for payload in fallbacks:
        assert payload["messages"] == [
            {
                "role": "system",
                "content": "系统\n\n请严格遵守以下完整 JSON Schema 规范：\n"
                + json.dumps(raw, ensure_ascii=False, separators=(",", ":")),
            },
            {"role": "user", "content": "用户"},
        ]
    if not use_tools or failures == 2:
        assert fallbacks[-1]["response_format"] == {"type": "json_object"}
        assert "tools" not in fallbacks[-1]
        assert "tool_choice" not in fallbacks[-1]


@pytest.mark.parametrize("initial_failures", [0, 1])
def test_openai_complex_schema_fails_on_non_400(credential: str, initial_failures: int) -> None:
    transport = Mock(side_effect=[(400, b"")] * initial_failures + [(401, b"")])
    with pytest.raises(AdapterError, match=r"HTTP 401$"):
        OpenAICompatibleAdapter(transport).send(
            _endpoint("openai_compatible"), MacroPlan, "system", "user", None
        )
    assert transport.call_count == initial_failures + 1


@pytest.mark.parametrize("effort", ["medium", None])
def test_openai_reasoning_effort_payload(credential: str, effort: str | None) -> None:
    endpoint = ProviderEndpoint.model_validate(
        {**_endpoint("openai_compatible").model_dump(), "reasoning_effort": effort}
    )
    transport = Mock(return_value=(200, _openai({"content": json.dumps(_OUTPUT)})))
    OpenAICompatibleAdapter(transport).send(endpoint, TickPlan, "system", "user", None)
    payload = json.loads(transport.call_args.args[0].data)
    if effort is None:
        assert "reasoning_effort" not in payload
    else:
        assert payload["reasoning_effort"] == "medium"


@pytest.mark.parametrize("suffix", ["", "/v1", "/v1/"])
def test_anthropic_tool_and_cache_cost(credential: str, suffix: str) -> None:
    body = _encode(
        {
            "content": [{"type": "text", "text": "..."}, {"type": "tool_use", "input": _OUTPUT}],
            "usage": {
                "input_tokens": 30,
                "cache_creation_input_tokens": 10,
                "cache_read_input_tokens": 60,
                "output_tokens": 20,
            },
        }
    )
    transport = Mock(return_value=(200, body))
    reply = AnthropicAdapter(transport).send(
        _endpoint("anthropic", f"https://provider.invalid{suffix}"), TickPlan, "系统", "用户", None
    )
    request, timeout = transport.call_args.args
    assert request.full_url == "https://provider.invalid/v1/messages"
    assert timeout == 42 and request.get_method() == "POST"
    assert request.get_header("X-api-key") == credential
    assert request.get_header("Anthropic-version") == "2023-06-01"
    assert request.get_header("Authorization") is None
    assert credential.encode() not in request.data
    payload = json.loads(request.data)
    assert payload["system"] == "系统" and "temperature" not in payload
    assert payload["messages"] == [{"role": "user", "content": "用户"}]
    assert payload["model"] == "offline" and payload["max_tokens"] > 0
    tool = payload["tools"][0]
    assert tool["input_schema"] == TickPlan.model_json_schema()
    assert payload["tool_choice"] == {"type": "tool", "name": tool["name"]}
    assert reply.data == _OUTPUT
    assert (reply.input_tokens, reply.output_tokens, reply.cache_read_tokens) == (100, 20, 60)
    assert reply.cost_usd == pytest.approx((40 * 2 + 60 * 0.1 + 20 * 5) / 1e6)


@pytest.mark.parametrize("adapter", ["openai_compatible", "anthropic"])
@pytest.mark.parametrize("failure", ["status", "urlopen", "transport", "not_json", "bad_envelope"])
def test_no_secret_in_http_error_or_log(
    credential: str, tmp_path: Path, adapter: str, failure: str
) -> None:
    def transport(request: Request, timeout: int) -> tuple[int, bytes]:
        echo = str(request.header_items())
        if failure == "status":
            return 401, echo.encode()
        if failure == "urlopen":
            raise HTTPError(request.full_url, 401, echo, {}, BytesIO(echo.encode()))
        if failure == "transport":
            raise RuntimeError(echo)
        if failure == "not_json":
            return 200, echo.encode()
        return 200, _encode({"usage": {}, "echo": echo})

    config = LLMConfig(
        tiers={"strong": _endpoint(adapter)},
        log_dir=str(tmp_path),
        run_budget_usd=1,
        batch_budget_usd=1,
    )
    client = DefaultLLMClient(config, transport=transport)
    with pytest.raises(AdapterError) as error:
        client.generate_structured(
            TickPlan,
            run_id="offline",
            layer="G2",
            tier="strong",
            system_prompt="系统",
            user_prompt="用户",
            prompt_version="G2/macro.v1",
        )
    if failure in ("status", "urlopen"):
        assert "401" in str(error.value)
    assert [row.status for row in client.logs] == ["error"]
    log = next(tmp_path.glob("*.jsonl")).read_text(encoding="utf-8")
    for text in (log, "".join(traceback.format_exception(error.value))):
        assert credential not in text
        assert "authorization" not in text.lower() and "x-api-key" not in text.lower()


@pytest.mark.parametrize("cached", [-1, 101, False, "90"])
def test_bad_usage_cannot_reduce_spending(credential: str, cached: object) -> None:
    body = _openai({"content": "{}"}, prompt_tokens_details={"cached_tokens": cached})
    adapter = OpenAICompatibleAdapter(Mock(return_value=(200, body)))
    with pytest.raises(AdapterError, match="token"):
        adapter.send(_endpoint("openai_compatible"), TickPlan, "系统", "用户", None)


def test_cached_mode_recovers_from_new_400(credential):
    ok = (200, _openai({"content": "{}"}))
    transport = Mock(side_effect=[(400, b""), ok, ok, (400, b""), ok, ok])
    adapter = OpenAICompatibleAdapter(transport)
    for expected in (2, 3, 5, 6):
        adapter.send(_endpoint("openai_compatible"), Truth, "sys", "user", None)
        assert transport.call_count == expected
    bodies = [json.loads(c.args[0].data) for c in transport.call_args_list]
    assert bodies[1] == bodies[2] == bodies[3]
    assert bodies[4] == bodies[5]
    assert bodies[5]["response_format"] == {"type": "json_object"}


@pytest.mark.parametrize(
    "headers, expected",
    [
        (["0", "17", "500", "NaN"], [1, 17, 120, 60]),
        ([None, "bad", None, None], [10, 20, 40, 60]),
    ],
)
def test_rate_limit_delays(credential, retry_target, headers, expected):
    cls, endpoint, body, _ = retry_target
    errors = [
        HTTPError("https://provider.invalid", 429, "", {"Retry-After": h}, BytesIO())
        if h
        else (429, b"")
        for h in headers
    ]
    delays = []
    cls(Mock(side_effect=[*errors, (200, body)]), sleep=delays.append).send(
        endpoint, TickPlan, "system", "user", None
    )
    assert delays == expected


@pytest.mark.parametrize("use_tools", [True, False])
def test_simple_schema_fallback_and_cache(credential, use_tools):
    from pydantic import ValidationError

    from aimud.text_gates.model_gates import _spoiler_schema

    schema = _spoiler_schema(3)
    raw = schema.model_json_schema()
    assert "$defs" not in raw and raw["properties"]["flagged"]["items"]["exclusiveMaximum"] == 3
    simplified = _simplify_wire_schema(raw)
    assert simplified["properties"]["flagged"]["items"] == {"type": "integer"}
    assert _simplify_wire_schema({"type": "number", "exclusiveMinimum": 0}) == {"type": "number"}
    ok = (200, _openai({"content": '{"flagged":[1]}'}))
    failures = 2 if use_tools else 1
    transport = Mock(side_effect=[(400, b"")] * failures + [ok, ok])
    adapter = OpenAICompatibleAdapter(transport, use_tools=use_tools)
    for _ in range(2):
        adapter.send(_endpoint("openai_compatible"), schema, "system", "user", None)
    payloads = [json.loads(c.args[0].data) for c in transport.call_args_list]
    if use_tools:
        assert payloads[1]["tools"][0]["function"]["parameters"] == simplified
    assert payloads[-2] == payloads[-1]
    assert payloads[-1]["response_format"] == {"type": "json_object"}
    assert "exclusiveMaximum" in payloads[-1]["messages"][0]["content"]
    with pytest.raises(ValidationError):
        schema.model_validate({"flagged": [3]})


def _tool_reply(schema, payload):
    message = {"tool_calls": [{"function": {"arguments": json.dumps(payload)}}]}
    return (
        OpenAICompatibleAdapter(Mock(return_value=(200, _openai(message))))
        .send(_endpoint("openai_compatible"), schema, "system", "user", None)
        .data
    )


def test_encoded_truth_containers_preserve_text(credential):
    payload = dict(
        timeline=json.dumps({"points": "[]", "before": []}),
        entities=json.dumps([dict(id="EN_a", name="[1]", anchors='["anchor"]')]),
        facts=[
            dict(
                id="FC_a",
                entity="EN_a",
                attr="mark",
                value="{}",
                statement="[1, 2]",
                spoiler_terms=[],
            )
        ],
        laws=[],
        twists=[],
        agenda="{}",
    )
    truth = Truth.model_validate(_tool_reply(Truth, payload))
    assert truth.timeline.points == []
    assert truth.entities[0].anchors == ["anchor"]
    assert truth.entities[0].name == "[1]"
    assert truth.facts[0].statement == "[1, 2]"
    assert truth.agenda == "{}"

    content = json.dumps(payload)
    adapter = OpenAICompatibleAdapter(Mock(return_value=(200, _openai({"content": content}))))
    assert adapter.send(_endpoint("openai_compatible"), Truth, "s", "u", None).data == content


def test_encoded_recursive_condition(credential):
    seed = '{"not": "unwrapped"}'
    payload = dict(
        id="EV_a",
        act="AT_a",
        kind="conditional",
        trigger_mode="once",
        when=json.dumps({"op": "all", "args": json.dumps([{"op": "not", "arg": '{"op":"true"}'}])}),
        effects=[],
        narration_seed=seed,
        text_variants=[dict(seed=seed)],
    )
    event = GlobalEventDraft.model_validate(_tool_reply(GlobalEventDraft, payload))
    assert event.when.args[0].arg.op == "true"
    assert event.narration_seed == event.text_variants[0].seed == seed


def test_patch_free_json_and_malformed_container(credential):
    from pydantic import ValidationError

    value = '{"op":"true"}'
    patch = PatchSet.model_validate(
        _tool_reply(
            PatchSet,
            dict(
                scope="global",
                mode="structural",
                ops=json.dumps([dict(op="set_field", target="EV_a", field="when", value=value)]),
            ),
        )
    )
    assert patch.ops[0].value == value
    data = _tool_reply(Truth, {"timeline": "{broken", "entities": "[]", "facts": "{}"})
    assert data == {"timeline": "{broken", "entities": [], "facts": "{}"}
    with pytest.raises(ValidationError):
        Truth.model_validate(data)


def test_tool_json_tuple_map_and_string_union():
    from aimud.llm.adapters import _unwrap_tool_json

    schema = {
        "type": "array",
        "prefixItems": [
            {"type": "object", "additionalProperties": {"type": "array"}},
            {"anyOf": [{"type": "string"}, {"type": "object"}]},
        ],
    }
    assert _unwrap_tool_json([{"rows": "[1,2]"}, "{}"], schema, {}) == [{"rows": [1, 2]}, "{}"]


@pytest.mark.parametrize("mode", ["enabled", "disabled", None])
def test_thinking_payload(credential: str, mode: str | None) -> None:
    endpoint = _endpoint("openai_compatible").model_copy(update={"thinking": mode})
    transport = Mock(return_value=(200, _openai({"content": "{}"})))
    OpenAICompatibleAdapter(transport).send(endpoint, TickPlan, "system", "user", None)
    payload = json.loads(transport.call_args.args[0].data)
    if mode is None:
        assert "thinking" not in payload
    else:
        assert payload["thinking"] == {"type": mode}


@pytest.mark.parametrize("wrapped", [False, True])
def test_timeout_retry_limit(credential: str, retry_target, wrapped: bool) -> None:
    cls, endpoint, _, _ = retry_target
    timeout = TimeoutError(f"read timed out {credential}")
    transport = Mock(side_effect=URLError(timeout) if wrapped else timeout)
    delays = []
    with pytest.raises(AdapterError, match=r"^模型 HTTP 请求超时$") as error:
        cls(transport, sleep=delays.append).send(endpoint, TickPlan, "system", "user", None)
    assert error.value.__context__ is None
    assert transport.call_count == 2
    assert delays == [2.0]


def test_timeout_override_and_network_retry_budget(credential: str, retry_target) -> None:
    cls, endpoint, body, _ = retry_target
    transport = Mock(
        side_effect=[URLError("temporary"), TimeoutError(), TimeoutError(), (503, b""), (200, body)]
    )
    delays = []
    cls(transport, max_timeout_retries=2, sleep=delays.append).send(
        endpoint, TickPlan, "system", "user", None
    )
    assert transport.call_count == 5
    assert delays == [2.0, 4.0, 8.0, 16.0]


def _stream_endpoint(adapter="openai_compatible"):
    return _endpoint(adapter).model_copy(update={"stream": True})


def _sse(*chunks):
    return (
        b": keep-alive\r\n\r\n"
        + b"".join(b"data:" + _encode(chunk) + b"\r\n\r\n" for chunk in chunks)
        + b"data: [DONE]\n\n"
    )


def _delta(**fields):
    return {"choices": [{"index": 0, "delta": fields}]}


def test_stream_tools_reassemble_before_unwrapping(credential):
    body = _sse(
        _delta(reasoning_content="先思考"),
        _delta(tool_calls=[{"index": 0, "function": {"name": "submit_result"}}]),
        _delta(
            tool_calls=[
                {"index": 1, "function": {"arguments": "other"}},
                {"index": 0, "function": {"arguments": '{"tick":1,"events":'}},
            ]
        ),
        _delta(tool_calls=[{"function": {"arguments": json.dumps('["EV_bell"]') + "}"}}])
        | {"usage": None},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        {
            "choices": [],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "prompt_tokens_details": {"cached_tokens": 60},
            },
        },
    )
    transport = Mock(return_value=(200, body + b"data: invalid\n\n"))
    reply = OpenAICompatibleAdapter(transport).send(_stream_endpoint(), TickPlan, "s", "u", None)
    assert reply.data == _OUTPUT
    assert (reply.input_tokens, reply.output_tokens, reply.cache_read_tokens) == (100, 20, 60)
    assert reply.cost_usd == pytest.approx((40 * 2 + 60 * 0.1 + 20 * 5) / 1e6)
    assert transport.call_args.args[0].get_header("Accept") == "text/event-stream"


def test_stream_content_after_schema_fallback(credential):
    body = (
        b'data: {"choices":[{"delta":\n'
        b'data: {"content":"{"}}],"usage":{"prompt_tokens":1,"completion_tokens":1}}\n\n'
        + _sse(
            {
                "choices": [{"delta": {"content": "}"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 15, "completion_tokens": 3},
            },
            {"choices": [], "usage": None},
        )
    )
    transport = Mock(side_effect=[(400, b""), (200, body)])
    reply = OpenAICompatibleAdapter(transport).send(_stream_endpoint(), MacroPlan, "s", "u", None)
    assert (reply.data, reply.input_tokens, reply.output_tokens) == ("{}", 15, 3)
    raw, fallback = [json.loads(c.args[0].data) for c in transport.call_args_list]
    for payload in (raw, fallback):
        assert payload["stream"] is True
        assert payload["stream_options"] == {"include_usage": True}
    assert "tools" in raw and fallback["response_format"] == {"type": "json_object"}


@pytest.mark.parametrize("wrapped", [True, False])
def test_timeout_during_stream_read_is_retried_once(credential, monkeypatch, wrapped):
    class Stalled(BytesIO):
        status = 200

        def readline(self, size=-1):
            if self.tell():
                error = TimeoutError(credential)
                raise URLError(error) if wrapped else error
            return super().readline(size)

    streams = [Stalled(b": ping\n") for _ in range(2)]
    urlopen = Mock(side_effect=streams)
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    delays = []
    with pytest.raises(AdapterError, match=r"^模型 HTTP 请求超时$"):
        OpenAICompatibleAdapter(sleep=delays.append).send(
            _stream_endpoint(), TickPlan, "s", "u", None
        )
    assert urlopen.call_count == 2 and delays == [2.0]
    assert all(stream.closed for stream in streams)
    assert urlopen.call_args.kwargs["timeout"] == 42


def test_stream_stops_reading_at_done(credential, monkeypatch):
    body = _sse(_delta(content="{}"), {"usage": {"prompt_tokens": 1, "completion_tokens": 2}})

    class Live(BytesIO):
        status = 200

        def readline(self, size=-1):
            if self.tell() >= body.index(b"[DONE]") + 6:
                pytest.fail("read past [DONE]")
            return super().readline(size)

    response = Live(body)
    monkeypatch.setattr("urllib.request.urlopen", Mock(return_value=response))
    reply = OpenAICompatibleAdapter().send(_stream_endpoint(), TickPlan, "s", "u", None)
    assert reply.data == "{}" and response.closed


@pytest.mark.parametrize(
    "body, reason",
    [
        (_sse(_delta(content="{}")), "用量"),
        (_sse(_delta(content="{"), {"error": {"message": "secret"}}), "SSE"),
        (b"data: {secret\n\ndata: [DONE]\n\n", "JSON"),
        (_sse(_delta(content="{}")).split(b"data: [DONE]")[0], "DONE"),
        (
            _sse(_delta(content="{}"), {"usage": {"prompt_tokens": 1, "completion_tokens": -1}}),
            "token",
        ),
        (b'{"error":"secret"}', "响应错误"),
    ],
)
def test_stream_rejects_incomplete_or_invalid_data(credential, body, reason):
    adapter = OpenAICompatibleAdapter(Mock(return_value=(200, body)), sleep=lambda _: None)
    with pytest.raises(AdapterError, match=reason) as error:
        adapter.send(_stream_endpoint(), TickPlan, "s", "u", None)
    assert "secret" not in str(error.value)


@pytest.mark.parametrize(
    "body",
    [
        b"<html>proxy error</html>",
        b": heartbeat\n\n",
        b"data: {secret",
        b'data: {"error":"secret"}',
        b'data: {"choices":[]}\n\nevent: error\ndata: {"message":"secret"}',
        b'data: {"choices":[]}\n\ndata: {"error":"secret"}',
        b'data: {"choices":[]}\n\ndata: {bad',
    ],
)
def test_invalid_or_error_stream_not_retried_as_eof(credential, body):
    transport = Mock(return_value=(200, body))
    with pytest.raises(AdapterError) as error:
        OpenAICompatibleAdapter(transport, sleep=lambda _: pytest.fail("错误响应不能重发")).send(
            _stream_endpoint(), TickPlan, "s", "u", None
        )
    assert "secret" not in str(error.value)
    transport.assert_called_once()


@pytest.mark.parametrize("chunked", [False, True])
def test_stream_first_frame_eof_including_chunked_read(credential, monkeypatch, chunked):
    partial = b'data: {"choices":[{"delta":{"content":"' + "中".encode()[:2]

    class Stream(BytesIO):
        status = 200

    class Broken(Stream):
        def readline(self, size=-1):
            raise IncompleteRead(partial)

    first = Broken() if chunked else Stream(partial)
    last = Stream(
        _sse(_delta(content="{}"), {"usage": {"prompt_tokens": 1, "completion_tokens": 2}})
    )
    urlopen = Mock(side_effect=[first, last])
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    delays = []
    reply = OpenAICompatibleAdapter(sleep=delays.append).send(
        _stream_endpoint(), TickPlan, "s", "u", None
    )
    assert reply.data == "{}" and first.closed and last.closed
    assert urlopen.call_count == 2 and delays == [2.0]


def test_stream_partial_done_never_accepts_first_result(credential):
    usage = {"usage": {"prompt_tokens": 1, "completion_tokens": 2}}
    first = _sse(_delta(content="truncated"), usage).split(b"NE]")[0]
    transport = Mock(side_effect=[(200, first), (200, _sse(_delta(content="{}"), usage))])
    result = OpenAICompatibleAdapter(transport, sleep=lambda _: None).send(
        _stream_endpoint(), TickPlan, "s", "u", None
    )
    assert result.data == "{}" and transport.call_count == 2


@pytest.mark.parametrize("timeout_first", [True, False])
def test_stream_eof_shares_timeout_retry_limit(credential, timeout_first):
    sequence = [TimeoutError(), (200, b'data: {"choices":[')]
    transport = Mock(side_effect=sequence if timeout_first else sequence[::-1])
    delays = []
    with pytest.raises(AdapterError, match="DONE" if timeout_first else "超时"):
        OpenAICompatibleAdapter(transport, sleep=delays.append).send(
            _stream_endpoint(), TickPlan, "s", "u", None
        )
    assert transport.call_count == 2 and delays == [2.0]


@pytest.mark.parametrize("limited", ["run", "batch"])
def test_stream_eof_cannot_exceed_budget_even_after_resume(credential, tmp_path, limited):
    transport = Mock(return_value=(200, b'data: {"choices":['))
    endpoint = _stream_endpoint().model_copy(
        update={"input_usd_per_mtok": 0.0, "cache_read_usd_per_mtok": 0.0, "max_tokens": 1000}
    )
    config = LLMConfig(
        tiers={"strong": endpoint},
        log_dir=str(tmp_path),
        run_budget_usd=0.009 if limited == "run" else 1,
        batch_budget_usd=0.009 if limited == "batch" else 1,
    )
    for _ in range(2):
        client = DefaultLLMClient(config, transport=transport)
        client._adapters["openai_compatible"] = OpenAICompatibleAdapter(
            transport, sleep=lambda _: None
        )
        client.restore_run("offline")
        with pytest.raises(BudgetLimitExceeded):
            client.generate_structured(
                TickPlan,
                run_id="offline",
                layer="G2",
                tier="strong",
                system_prompt="system",
                user_prompt="user",
                prompt_version="G2/macro.v1",
            )
        assert client.pending_usd("offline") == 0.005
        assert client.batch.total_usd == client.batch.reserved.get("offline", 0) == 0
        assert client.logs[-1].status == "budget_abort"
        transport.assert_called_once()


@pytest.mark.parametrize("complete", [True, False])
def test_stream_eof_retries_with_uncertain_exposure(credential, tmp_path, complete):
    body = _sse(
        _delta(content=json.dumps(_OUTPUT)),
        {"usage": {"prompt_tokens": 1, "completion_tokens": 2}},
    )
    first_frame = _sse(_delta(content="{")).split(b"data: [DONE]")[0]
    transport = Mock(side_effect=[(200, first_frame), (200, body if complete else first_frame)])
    config = LLMConfig(
        tiers={"strong": _stream_endpoint()},
        log_dir=str(tmp_path),
        run_budget_usd=1,
        batch_budget_usd=1,
    )
    client = DefaultLLMClient(config, transport=transport)
    delays = []
    client._adapters["openai_compatible"] = OpenAICompatibleAdapter(transport, sleep=delays.append)

    def generate():
        return client.generate_structured(
            TickPlan,
            run_id="offline",
            layer="G2",
            tier="strong",
            system_prompt="system",
            user_prompt="user",
            prompt_version="G2/macro.v1",
        )

    if complete:
        generate()
        assert client.logs[-1].status == "ok"
    else:
        with pytest.raises(AdapterError, match=r"\[DONE\]"):
            generate()
        assert client.last_call_events()[-1]["parse_error"] == "invalid_sse"

    assert transport.call_count == 2 and delays == [2.0]
    reserved, interrupted, retried, settled = client.last_call_events()
    assert interrupted["event"] == "transport_failure"
    assert interrupted["failure"] == "sse_eof" and interrupted["uncertain"]
    assert interrupted["http_status"] == 200
    if not complete:
        assert settled["failure"] == "sse_eof" and settled["http_status"] == 200
    assert interrupted["pending_usd"] == pytest.approx(reserved["estimate_usd"])
    assert retried["http_retry"] == 1
    pending = reserved["estimate_usd"] + (0 if complete else retried["estimate_usd"])
    assert settled["pending_usd"] == pytest.approx(pending)


def test_stream_accepts_normal_completion(credential):
    adapter = OpenAICompatibleAdapter(Mock(return_value=(200, b"  " + _openai({"content": "{}"}))))
    reply = adapter.send(_stream_endpoint(), TickPlan, "s", "u", None)
    assert (reply.data, reply.input_tokens, reply.output_tokens) == ("{}", 100, 20)


def test_anthropic_rejects_stream_before_request():
    transport = Mock()
    with pytest.raises(AdapterError, match="stream=True"):
        AnthropicAdapter(transport).send(_stream_endpoint("anthropic"), TickPlan, "s", "u", None)
    transport.assert_not_called()


def test_stream_deadline_caps_continuous_heartbeats(credential, monkeypatch):
    class Live(BytesIO):
        status = 200

    streams = [Live(b":ping\n" * 10) for _ in range(2)]
    urlopen = Mock(side_effect=streams)
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    monkeypatch.setattr("aimud.llm.adapters.time.monotonic", iter(range(20)).__next__)
    endpoint = _stream_endpoint().model_copy(update={"stream_deadline_sec": 3})
    delays = []
    with pytest.raises(AdapterError, match=r"^模型流式请求超时$"):
        OpenAICompatibleAdapter(sleep=delays.append).send(endpoint, TickPlan, "s", "u", None)
    assert delays == [2] and urlopen.call_count == 2
    assert all(stream.closed for stream in streams)


@pytest.mark.parametrize(
    "reason,refusal", [("length", False), ("content_filter", True), ("stop", True)]
)
def test_stream_terminal_metadata(credential, reason, refusal):
    body = _sse(
        _delta(refusal="blocked" if reason == "stop" else None),
        {
            "choices": [{"finish_reason": reason}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 3},
        },
    )
    transport = Mock(return_value=(200, body))
    endpoint = _stream_endpoint().model_copy(update={"max_tokens": 5000})
    reply = OpenAICompatibleAdapter(transport).send(endpoint, TickPlan, "s", "u", None)
    assert reply.finish_reason == reason and reply.refusal is refusal
    assert json.loads(transport.call_args.args[0].data)["max_tokens"] == 5000


def test_anthropic_terminal_metadata(credential):
    body = _encode(
        {"stop_reason": "refusal", "content": [], "usage": {"input_tokens": 10, "output_tokens": 3}}
    )
    transport = Mock(return_value=(200, body))
    endpoint = _endpoint("anthropic").model_copy(update={"max_tokens": 5000})
    reply = AnthropicAdapter(transport).send(endpoint, TickPlan, "s", "u", None)
    assert reply.finish_reason == "refusal" and reply.refusal
    assert json.loads(transport.call_args.args[0].data)["max_tokens"] == 5000


def test_structured_mode_explicit_policy_isolated_from_cache(credential):
    transport = Mock(return_value=(200, _openai({"content": "{}"})))
    adapter = OpenAICompatibleAdapter(transport, use_tools=False)
    endpoint = _endpoint("openai_compatible")
    for mode in ("json_object", "tools", "auto", None):
        adapter.send(
            endpoint.model_copy(update={"structured_mode": mode}), MacroPlan, "s", "u", None
        )
    direct, forced, auto, default = [json.loads(c.args[0].data) for c in transport.call_args_list]
    assert direct["response_format"] == {"type": "json_object"} and "tools" not in direct
    assert (
        json.loads(direct["messages"][0]["content"].splitlines()[-1])
        == MacroPlan.model_json_schema()
    )
    assert forced["tool_choice"]["function"]["name"] == "submit_result"
    assert auto == default and auto["response_format"]["type"] == "json_schema"


def test_forced_tools_never_falls_back_to_json(credential):
    transport = Mock(return_value=(400, b""))
    endpoint = _endpoint("openai_compatible").model_copy(update={"structured_mode": "tools"})
    with pytest.raises(AdapterError, match="400"):
        OpenAICompatibleAdapter(transport).send(endpoint, Truth, "s", "u", None)
    assert transport.call_count == 2
    assert all("tools" in json.loads(c.args[0].data) for c in transport.call_args_list)


def test_stream_missing_indices_split_calls_by_id(credential):
    body = _sse(
        _delta(tool_calls=[{"id": "a", "function": {"name": "other", "arguments": "wrong"}}]),
        _delta(
            tool_calls=[{"id": "b", "function": {"name": "submit_result", "arguments": '{"tick":'}}]
        ),
        _delta(tool_calls=[{"id": "b", "function": {"arguments": "1}"}}]),
        {"usage": {"prompt_tokens": 10, "completion_tokens": 2}},
    )
    reply = OpenAICompatibleAdapter(Mock(return_value=(200, body))).send(
        _stream_endpoint(), TickPlan, "s", "u", None
    )
    assert reply.data == '{"tick":1}'


@pytest.mark.parametrize("stream", [False, True])
def test_empty_tool_arguments_use_content_only_when_unambiguous(credential, stream):
    endpoint = _endpoint("openai_compatible").model_copy(update={"stream": stream})

    def send(args):
        message = {
            "content": "{}",
            "tool_calls": [{"function": {"name": "submit_result", "arguments": a}} for a in args],
        }
        body = (
            _sse(_delta(**message), {"usage": {"prompt_tokens": 10, "completion_tokens": 2}})
            if stream
            else _openai(message)
        )
        return OpenAICompatibleAdapter(Mock(return_value=(200, body))).send(
            endpoint, TickPlan, "s", "u", None
        )

    assert send([" "]).data == "{}"
    assert send(["{"]).data == "{"
    ambiguous = send(["{}", "{}"])
    assert ambiguous.data == "" and ambiguous.output_tokens > 0


def test_concurrent_json_preference_does_not_change_cached_wire(credential):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    barrier = Barrier(2)
    wires = {}

    def send(request, timeout):
        payload = json.loads(request.data)
        key = payload["messages"][1]["content"]
        wires[key] = payload
        if key != "after":
            barrier.wait(timeout=5)
        return 200, _openai({"content": "{}"})

    adapter = OpenAICompatibleAdapter(send)
    endpoint = _endpoint("openai_compatible")
    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [
            pool.submit(
                adapter.send, endpoint, TickPlan, "s", key, None, prefer_json=key == "retry"
            )
            for key in ("retry", "normal")
        ]
        for call in calls:
            call.result()
    adapter.send(endpoint, TickPlan, "s", "after", None)
    assert wires["retry"]["response_format"] == {"type": "json_object"}
    assert "tools" in wires["normal"] and "tools" in wires["after"]
