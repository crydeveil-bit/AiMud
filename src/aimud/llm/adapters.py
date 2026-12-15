"""编译期 HTTP 适配器。只拆解厂商外层协议，模型输出由统一客户端做 L0 校验。"""

import json
import math
import os
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from copy import deepcopy
from dataclasses import dataclass, replace
from hashlib import sha256
from http.client import IncompleteRead
from io import BytesIO
from itertools import chain, count
from threading import Lock
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request

from pydantic import BaseModel

from aimud.contracts.constants import SEED_MAX
from aimud.contracts.llm import ProviderEndpoint
from aimud.llm.budget import DEFAULT_MAX_TOKENS, Attempt, incomplete_json_object

Transport = Callable[[Request, int], tuple[int, bytes]]
_TOOL = "submit_result"
_MAX_STREAM_BYTES = 32 * 1024 * 1024
_RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})
_HTTP_400 = "模型请求返回 HTTP 400"
_WIRE_SCHEMA_OMIT = frozenset(
    {
        "pattern",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "minimum",
        "maximum",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "title",
        "description",
        "format",
    }
)


class AdapterError(RuntimeError):
    """可供客户端记录的错误，不包含请求头、请求正文或厂商原始响应。"""


@dataclass(frozen=True, slots=True)
class Completion:
    data: object
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0
    finish_reason: str | None = None
    refusal: bool = False
    used_tools: bool = False


class _StreamTimeout(TimeoutError):
    pass


class _StreamEOF(AdapterError):
    pass


def _http(request: Request, timeout: int, *, deadline: float | None = None) -> tuple[int, bytes]:
    with urllib.request.urlopen(request, timeout=timeout) as response:
        if request.get_header("Accept") != "text/event-stream":
            return response.status, response.read()
        # 在 transport 的重试范围内读取，收到结束标志后不等待连接关闭。
        body = bytearray()
        while True:
            try:
                line = response.readline(_MAX_STREAM_BYTES + 1 - len(body))
            except IncompleteRead as exc:
                # chunked 断流可能由 http.client 抛出，已收到的事件仍需检查厂商错误。
                body.extend(exc.partial)
                if body.lstrip().startswith(b"{"):
                    raise AdapterError("模型 HTTP 响应未完整接收") from None
                break
            if not line:
                break
            if deadline is not None and time.monotonic() >= deadline:
                raise _StreamTimeout
            body.extend(line)
            if len(body) > _MAX_STREAM_BYTES:
                raise AdapterError("模型流式响应过大")
            field, _, value = line.strip().partition(b":")
            if field == b"data" and value.strip() == b"[DONE]":
                break
        if len(body) > _MAX_STREAM_BYTES:
            raise AdapterError("模型流式响应过大")
        return response.status, bytes(body)


def _sse_chunks(body: bytes, audit: Attempt | None = None) -> Iterator[dict[str, Any]]:
    """按空行切分事件，多行 data 按 SSE 规范用换行连接。"""
    fields: list[bytes] = []
    received_choices = False
    # EOF 时也检查尚未用空行分隔的最后一帧，明确错误不能触发计费重发。
    for raw in chain(BytesIO(body), (None,)):
        line = raw.strip() if raw is not None else b""
        if line:
            if line.startswith(b"event:") and line[6:].strip() == b"error":
                raise AdapterError("模型 SSE 响应错误")
            if line.startswith(b"data:"):
                value = line[5:].lstrip()
                if value == b"[DONE]" and not fields:
                    return
                fields.append(value)
            continue
        if not fields:
            continue
        try:
            payload = b"\n".join(fields)
            if raw is None and (
                (received_choices and b"[DONE]".startswith(payload))
                or incomplete_json_object(payload)
            ):
                raise _StreamEOF("模型 SSE 响应未收到 [DONE]")
            chunk = json.loads(payload)
        except (ValueError, RecursionError) as exc:
            if audit is not None:
                audit.parse_error(exc)
            raise AdapterError("模型 SSE 数据不是合法 JSON") from None
        fields.clear()
        if not isinstance(chunk, dict) or chunk.get("error") is not None:
            raise AdapterError("模型 SSE 响应错误")
        received_choices |= "choices" in chunk
        yield chunk
    if not received_choices:
        raise AdapterError("模型 SSE 响应未收到 [DONE]")
    raise _StreamEOF("模型 SSE 响应未收到 [DONE]")


def _stream_completion(body: bytes, audit: Attempt | None = None) -> dict[str, Any]:
    content: list[str] = []
    arguments: dict[int, list[str]] = {}
    names: dict[int, str] = {}
    call_ids: dict[str, int] = {}
    index_ids: dict[int, str] = {}
    usage = None
    finish = None
    refusal = False
    has_choice = False
    for chunk in _sse_chunks(body, audit):
        if chunk.get("usage") is not None:
            usage = chunk["usage"]
            if not isinstance(usage, dict):
                raise AdapterError("模型 SSE 用量信息无效")
        choices = chunk.get("choices", [])
        if not isinstance(choices, list):
            raise AdapterError("模型 SSE 选项结构无效")
        if not choices:
            continue
        if not all(isinstance(c, dict) for c in choices):
            raise AdapterError("模型 SSE 选项结构无效")
        choice = next((c for c in choices if c.get("index", 0) == 0), None)
        if choice is None:
            continue
        has_choice = True
        if choice.get("finish_reason") is not None:
            finish = choice["finish_reason"]
        delta = choice.get("delta", {})
        if not isinstance(delta, dict):
            raise AdapterError("模型 SSE 增量结构无效")
        refusal |= bool(delta.get("refusal"))
        text = delta.get("content")
        if text is not None:
            if not isinstance(text, str):
                raise AdapterError("模型 SSE 文本无效")
            content.append(text)
        calls = delta.get("tool_calls")
        if calls is None:
            continue
        if not isinstance(calls, list):
            raise AdapterError("模型 SSE 工具调用无效")
        for position, call in enumerate(calls):
            if not isinstance(call, dict):
                raise AdapterError("模型 SSE 工具调用无效")
            call_id = call.get("id")
            index = call.get("index")
            if index is None:
                if isinstance(call_id, str) and call_id:
                    index = call_ids.get(call_id, position)
                    if call_id not in call_ids and index in index_ids:
                        index = len(arguments)
                        while index in arguments:
                            index += 1
                elif len(arguments) == 1 and len(calls) == 1:
                    index = next(iter(arguments))
                else:
                    index = position
            function = call.get("function", {})
            if type(index) is not int or index < 0 or not isinstance(function, dict):
                raise AdapterError("模型 SSE 工具调用无效")
            if (
                isinstance(call_id, str)
                and call_id
                and (
                    call_ids.setdefault(call_id, index) != index
                    or index_ids.setdefault(index, call_id) != call_id
                )
            ):
                raise AdapterError("模型 SSE 工具索引冲突")
            name = function.get("name")
            if isinstance(name, str) and name and names.setdefault(index, name) != name:
                raise AdapterError("模型 SSE 工具名称冲突")
            pieces = arguments.setdefault(index, [])
            fragment = function.get("arguments")
            if fragment is not None:
                if not isinstance(fragment, str):
                    raise AdapterError("模型 SSE 工具参数无效")
                pieces.append(fragment)
    if not has_choice:
        raise AdapterError("模型 SSE 缺少首个选项")
    message: dict[str, Any] = {"content": "".join(content) if content else None}
    message["refusal"] = refusal
    if arguments:
        message["tool_calls"] = [
            {"index": i, "function": {"name": names.get(i), "arguments": "".join(arguments[i])}}
            for i in sorted(arguments)
        ]
    return {"choices": [{"message": message, "finish_reason": finish}], "usage": usage}


def _post(
    endpoint: ProviderEndpoint,
    url: str,
    payload: dict[str, Any],
    transport: Transport,
    *,
    max_http_retries: int,
    max_timeout_retries: int = 1,
    backoff_base_sec: float,
    rate_limit_backoff_base_sec: float,
    sleep: Callable[[float], None],
    audit: Attempt | None = None,
    mode: str = "tools",
) -> dict[str, Any]:
    key = os.environ.get(endpoint.api_key_env)
    if not key or not key.strip():
        raise AdapterError(f"缺少模型密钥环境变量 {endpoint.api_key_env}")
    try:
        wire_bytes = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        request = Request(
            url,
            wire_bytes,
            {"Content-Type": "application/json", "User-Agent": "AiMud/1.0"},
            method="POST",
        )
        parsed = urllib.parse.urlparse(url)
        host = parsed.hostname or ""
        if parsed.scheme == "https" and (host == "opencode.ai" or host.endswith(".opencode.ai")):
            # run_id 可含本机任务名、中文等，同一运行跨进程保持稳定且不外发原文。
            session = "aimud-local"
            if audit is not None:
                session = "aimud-" + sha256(f"opencode:{audit.run}".encode()).hexdigest()
            request.add_unredirected_header("x-opencode-session", session)
        if payload.get("stream"):
            request.add_header("Accept", "text/event-stream")
        # 鉴权头只发送到配置的地址，不随 HTTP 重定向转发。
        if endpoint.adapter == "anthropic":
            request.add_unredirected_header("x-api-key", key)
            request.add_header("anthropic-version", "2023-06-01")
        else:
            request.add_unredirected_header("Authorization", f"Bearer {key}")
    except Exception:
        # 中转站或自定义 transport 的异常消息可能回显鉴权头。
        raise AdapterError("模型 HTTP 请求失败") from None
    timeout_retries = 0
    for attempt in count():
        timed_out = False
        stream_timeout = False
        deadline = None
        retry_after = None
        if audit is not None:
            audit.begin(mode, len(wire_bytes), payload["max_tokens"], attempt)
        try:
            timeout = endpoint.timeout_sec
            if payload.get("stream"):
                limit = endpoint.stream_deadline_sec or max(timeout * 4, 600)
                deadline = time.monotonic() + limit
                timeout = min(timeout, limit)
            if transport is _http:
                status, body = _http(request, timeout, deadline=deadline)
            else:
                status, body = transport(request, timeout)
            if deadline is not None and time.monotonic() >= deadline:
                raise _StreamTimeout
        except HTTPError as exc:
            if exc.code == 429 and exc.headers:
                header = exc.headers.get("Retry-After", "").strip()
                try:
                    seconds = float(header)
                except ValueError:
                    pass
                else:
                    if math.isfinite(seconds) and seconds >= 0:
                        retry_after = min(120.0, max(1.0, seconds))
            exc.close()
            status, body = exc.code, b""
        except (TimeoutError, URLError) as exc:
            cause = exc if isinstance(exc, TimeoutError) else exc.reason
            timed_out = isinstance(cause, TimeoutError)
            stream_timeout = isinstance(cause, _StreamTimeout) or (
                deadline is not None and time.monotonic() >= deadline
            )
            status, body = None, b""
        except Exception:
            if audit is not None:
                audit.rejected(None, "transport")
            raise AdapterError("模型 HTTP 请求失败") from None

        if status is not None and 200 <= status < 300:
            if audit is not None:
                audit.response(body, stream=bool(payload.get("stream")), status=status)
            try:
                if payload.get("stream") and not body.lstrip().startswith(b"{"):
                    envelope = _stream_completion(body, audit)
                else:
                    # 部分兼容端点即使请求流式输出也会返回完整 JSON。
                    envelope = json.loads(body)
            except _StreamEOF:
                if audit is not None:
                    audit.details.setdefault("parse_error", "invalid_sse")
                    audit.details["failure"] = "sse_eof"
                if (
                    status != 200
                    or timeout_retries >= max_timeout_retries
                    or attempt >= max_http_retries
                ):
                    raise
                if audit is not None:
                    audit.rejected(status, "sse_eof")
                timeout_retries += 1
                sleep(backoff_base_sec * (2**attempt))
                continue
            except AdapterError:
                if audit is not None:
                    audit.details.setdefault(
                        "parse_error", "invalid_sse" if body.strip() else "empty_sse"
                    )
                raise
            except (ValueError, RecursionError) as exc:
                if audit is not None:
                    audit.parse_error(exc)
                raise AdapterError("模型 HTTP 响应不是合法 JSON") from None
            break
        if audit is not None:
            cause_name = "http" if status is not None else "connection"
            if timed_out:
                cause_name = "stream_timeout" if stream_timeout else "timeout"
            audit.rejected(status, cause_name)
        if timed_out:
            if timeout_retries >= max_timeout_retries or attempt >= max_http_retries:
                if stream_timeout:
                    raise AdapterError("模型流式请求超时")
                raise AdapterError("模型 HTTP 请求超时")
            timeout_retries += 1
        if attempt >= max_http_retries or (
            status is not None and status not in _RETRYABLE_STATUSES
        ):
            if status is None:
                raise AdapterError("模型 HTTP 请求失败")
            raise AdapterError(f"模型请求返回 HTTP {status}")
        if status == 429:
            sleep(retry_after or min(60.0, rate_limit_backoff_base_sec * (2**attempt)))
        else:
            sleep(backoff_base_sec * (2**attempt))
    if isinstance(envelope, dict) and envelope.get("error") is not None:
        raise AdapterError("模型 HTTP 响应错误")
    if not isinstance(envelope, dict) or not isinstance(envelope.get("usage"), dict):
        if audit is not None:
            audit.details["parse_error"] = "missing_usage"
        raise AdapterError("模型 HTTP 响应缺少用量信息")
    return envelope


def _tokens(value: object) -> int:
    if type(value) is not int or not 0 <= value <= SEED_MAX:
        raise AdapterError("模型返回的 token 数无效")
    return value


def _receipt(
    endpoint: ProviderEndpoint,
    audit: Attempt | None,
    total_input: int,
    output: int,
    cached: int,
) -> Completion:
    if cached > total_input or total_input > SEED_MAX:
        raise AdapterError("模型返回的输入与缓存 token 数矛盾")
    cost = (
        (total_input - cached) * endpoint.input_usd_per_mtok
        + cached * endpoint.cache_read_usd_per_mtok
        + output * endpoint.output_usd_per_mtok
    ) / 1_000_000
    if not math.isfinite(cost):
        raise AdapterError("模型调用费用超出范围")
    if audit is not None:
        audit.usage = total_input, output, cached, cost
    return Completion(None, total_input, output, cached, cost)


def _with_output(
    receipt: Completion, data: object, finish: object, refusal: bool = False
) -> Completion:
    reason = finish if isinstance(finish, str) else None
    return replace(
        receipt,
        data=data,
        finish_reason=reason,
        refusal=refusal or reason in ("content_filter", "refusal"),
    )


def _schema_nodes(node: object) -> Iterator[dict[str, Any]]:
    if not isinstance(node, dict):
        return
    yield node
    for key in ("$defs", "properties", "patternProperties", "dependentSchemas"):
        for child in node.get(key, {}).values():
            yield from _schema_nodes(child)
    for key in ("allOf", "anyOf", "oneOf", "prefixItems"):
        for child in node.get(key, []):
            yield from _schema_nodes(child)
    for key in (
        "items",
        "contains",
        "additionalProperties",
        "propertyNames",
        "not",
        "if",
        "then",
        "else",
        "unevaluatedItems",
        "unevaluatedProperties",
        "contentSchema",
    ):
        yield from _schema_nodes(node.get(key))


def _cyclic_defs(definitions: dict[str, Any]) -> set[str]:
    cyclic: set[str] = set()
    graph: dict[str, set[str]] = {}
    prefix = "#/$defs/"
    for name, definition in definitions.items():
        targets = graph[name] = set()
        for node in _schema_nodes(definition):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith(prefix):
                token = ref[len(prefix) :].split("/", 1)[0]
                target = token.replace("~1", "/").replace("~0", "~")
                if target in definitions:
                    targets.add(target)

    for name, targets in graph.items():
        pending = list(targets)
        seen: set[str] = set()
        while pending:
            target = pending.pop()
            if target == name:
                cyclic.add(name)
                break
            if target not in seen:
                seen.add(target)
                pending.extend(graph[target])

    return cyclic


def _simplify_wire_schema(raw: dict[str, Any]) -> dict[str, Any]:
    simplified = deepcopy(raw)
    definitions = simplified.get("$defs", {})
    for name in _cyclic_defs(definitions):
        definitions[name] = {"type": "object"}

    for node in _schema_nodes(simplified):
        for key in _WIRE_SCHEMA_OMIT:
            node.pop(key, None)
    return simplified


def _branches(
    schema: dict[str, Any], defs: dict[str, Any], data: object, seen: frozenset[str] = frozenset()
) -> Iterator[dict[str, Any]]:
    """仅展开当前值的候选类型；进入子字段时重新允许递归引用。"""
    ref = schema.get("$ref")
    if isinstance(ref, str):
        name = ref.removeprefix("#/$defs/").replace("~1", "/").replace("~0", "~")
        if name in seen or name not in defs:
            yield {}
        else:
            yield from _branches(defs[name], defs, data, seen | {name})
        return
    union = schema.get("anyOf") or schema.get("oneOf")
    if not union:
        yield schema
        return
    discriminator = schema.get("discriminator")
    if discriminator and isinstance(data, dict):
        tag = data.get(discriminator["propertyName"])
        if not isinstance(tag, str):
            return
        target = discriminator.get("mapping", {}).get(tag)
        if target:
            yield from _branches({"$ref": target}, defs, data, seen)
            return
    for branch in union:
        yield from _branches(branch, defs, data, seen)


def _unwrap_tool_json(data: object, schema: dict[str, Any], defs: dict[str, Any]) -> object:
    """仅解码明确要求容器的工具参数。自由 JSON 和含字符串的联合保留原文。"""
    if isinstance(data, str):
        if not data.lstrip().startswith(("{", "[")):
            return data
        types: set[str] = set()
        for branch in _branches(schema, defs, data):
            kind = branch.get("type")
            if not kind:
                return data
            types.update([kind] if isinstance(kind, str) else kind)
        if "string" in types or not types.intersection({"object", "array"}):
            return data
        try:
            decoded = json.loads(data)
        except (ValueError, RecursionError):
            return data
        if (isinstance(decoded, dict) and "object" in types) or (
            isinstance(decoded, list) and "array" in types
        ):
            return _unwrap_tool_json(decoded, schema, defs)
        return data
    if not isinstance(data, dict | list):
        return data

    def child(value: object, candidates: list[Any]) -> object:
        # 未约束的候选允许字符串；禁止的字段留给 L0 拒绝。
        choices = [c for c in candidates if c is not False]
        if not choices or any(c is True or not c for c in choices):
            return value
        return _unwrap_tool_json(value, {"anyOf": choices}, defs)

    expected = "object" if isinstance(data, dict) else "array"
    branches = []
    for branch in _branches(schema, defs, data):
        kind = branch.get("type")
        if not kind:
            return data
        if kind == expected or (isinstance(kind, list) and expected in kind):
            branches.append(branch)
    if not branches:
        return data
    if isinstance(data, dict):
        return {
            key: child(
                value,
                [
                    b.get("properties", {}).get(key, b.get("additionalProperties", True))
                    for b in branches
                ],
            )
            for key, value in data.items()
        }
    return [
        child(
            value,
            [
                b["prefixItems"][i] if i < len(b.get("prefixItems", [])) else b.get("items", True)
                for b in branches
            ],
        )
        for i, value in enumerate(data)
    ]


def _tool_arguments(arguments: object, schema: dict[str, Any]) -> object:
    try:
        parsed = json.loads(arguments) if isinstance(arguments, str) else arguments
        if isinstance(parsed, dict | list):
            normalized = _unwrap_tool_json(parsed, schema, schema.get("$defs", {}))
            if normalized != parsed:
                return normalized
    except (ValueError, RecursionError):
        pass
    # 保留正常响应的原始表示，畸形 JSON 由 L0 记账并重试。
    return arguments


def _message_data(message: dict[str, Any], schema: dict[str, Any]) -> object:
    calls = message.get("tool_calls")
    if not calls:
        return message.get("content")
    # 只接受唯一的目标函数。部分兼容端点省略函数名，或只发工具头、正文放在 content。
    if not isinstance(calls, list) or not all(isinstance(call, dict) for call in calls):
        raise AdapterError("模型工具调用结构无效")
    functions = [call.get("function", {}) for call in calls]
    named = [fn for fn in functions if fn.get("name") == _TOOL]
    candidates = named or [fn for fn in functions if not fn.get("name")]
    if len(candidates) != 1:
        return ""  # 歧义输出交给 L0 记账重试，不能拼接不同调用。
    arguments = candidates[0].get("arguments")
    if arguments is None or (isinstance(arguments, str) and not arguments.strip()):
        return message.get("content") or ""
    return _tool_arguments(arguments, schema)


class OpenAICompatibleAdapter:
    """默认强制函数调用；支持原生 response_format 的端点也可选择 JSON Schema。"""

    def __init__(
        self,
        transport: Transport | None = None,
        *,
        use_tools: bool = True,
        max_http_retries: int = 4,
        max_timeout_retries: int = 1,
        backoff_base_sec: float = 2.0,
        rate_limit_backoff_base_sec: float = 10.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._transport = transport or _http
        self._use_tools = use_tools
        self._modes: dict[tuple[str, str, str, bool, str], str] = {}
        self._mode_lock = Lock()
        self._max_http_retries = max_http_retries
        self._max_timeout_retries = max_timeout_retries
        self._backoff_base_sec = backoff_base_sec
        self._rate_limit_base = rate_limit_backoff_base_sec
        self._sleep = sleep

    def send(
        self,
        endpoint: ProviderEndpoint,
        schema: type[BaseModel],
        system_prompt: str,
        user_prompt: str,
        temperature: float | None,
        *,
        prefer_json: bool = False,
        audit: Attempt | None = None,
    ) -> Completion:
        if endpoint.adapter != "openai_compatible":
            raise AdapterError("端点与 OpenAI 适配器不匹配")
        payload: dict[str, Any] = {
            "model": endpoint.model_id,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if temperature is not None:
            payload["temperature"] = temperature
        if endpoint.reasoning_effort is not None:
            payload["reasoning_effort"] = endpoint.reasoning_effort
        if endpoint.max_tokens is not None or audit is not None:
            payload["max_tokens"] = endpoint.max_tokens or DEFAULT_MAX_TOKENS
        if endpoint.thinking is not None:
            payload["thinking"] = {"type": endpoint.thinking}
        if endpoint.stream:
            payload["stream"] = True
            payload["stream_options"] = {"include_usage": True}
        raw_schema = schema.model_json_schema()
        url = f"{endpoint.base_url.rstrip('/')}/chat/completions"
        policy = endpoint.structured_mode or "auto"
        tools = policy == "tools" or (policy == "auto" and self._use_tools)
        key = (endpoint.base_url, endpoint.model_id, schema.__qualname__, tools, policy)
        modes = ["raw"]
        if policy == "json_object":
            modes = ["json"]
        elif "$defs" in raw_schema or _simplify_wire_schema(raw_schema) != raw_schema:
            # 递归分支简化为空对象时，受限解码器可能禁止输出 args 等必填字段。
            if tools and not _cyclic_defs(raw_schema.get("$defs", {})):
                modes.append("simplified")
            if policy == "auto":
                modes.append("json")
        with self._mode_lock:
            cached = self._modes.get(key)
        if cached in modes:
            start = modes.index(cached)
            modes = modes[start:] + modes[:start]

        # 语法重试只影响此次生成；端点拒绝 JSON 模式时仍可走原工具路径。
        if prefer_json and policy == "auto":
            modes = ["json", *(m for m in modes if m != "json")]
        for mode in modes:
            wire = payload.copy()
            if mode != "raw":
                full = json.dumps(raw_schema, ensure_ascii=False, separators=(",", ":"))
                wire["messages"] = [
                    {
                        "role": "system",
                        "content": system_prompt
                        + "\n\n请严格遵守以下完整 JSON Schema 规范：\n"
                        + full,
                    },
                    payload["messages"][1],
                ]
            if mode == "json":
                wire["response_format"] = {"type": "json_object"}
            elif tools:
                params = raw_schema if mode == "raw" else _simplify_wire_schema(raw_schema)
                function = {"name": _TOOL, "parameters": params}
                wire["tools"] = [{"type": "function", "function": function}]
                wire["tool_choice"] = {"type": "function", "function": {"name": _TOOL}}
            else:
                wire["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": _TOOL, "schema": raw_schema},
                }
            try:
                envelope = _post(
                    endpoint,
                    url,
                    wire,
                    self._transport,
                    max_http_retries=self._max_http_retries,
                    max_timeout_retries=self._max_timeout_retries,
                    backoff_base_sec=self._backoff_base_sec,
                    rate_limit_backoff_base_sec=self._rate_limit_base,
                    sleep=self._sleep,
                    audit=audit,
                    mode=("tools_" if "tools" in wire else "schema_") + mode
                    if mode != "json"
                    else "json_object",
                )
            except AdapterError as exc:
                if str(exc) != _HTTP_400 or mode == modes[-1]:
                    raise
                continue
            reply = self._parse_completion(endpoint, envelope, raw_schema, audit)
            if not prefer_json:
                with self._mode_lock:
                    self._modes[key] = mode
            return replace(reply, used_tools="tools" in wire)
        raise AssertionError("缺少请求模式")

    @staticmethod
    def _parse_completion(
        endpoint: ProviderEndpoint,
        envelope: dict[str, Any],
        schema: dict[str, Any],
        audit: Attempt | None = None,
    ) -> Completion:
        try:
            usage = envelope["usage"]
            cached = (usage.get("prompt_tokens_details") or {}).get(
                "cached_tokens", usage.get("prompt_cache_hit_tokens", 0)
            )
            # OpenAI 的 prompt_tokens 已含缓存命中量。
            receipt = _receipt(
                endpoint,
                audit,
                _tokens(usage["prompt_tokens"]),
                _tokens(usage["completion_tokens"]),
                _tokens(cached),
            )
            # 只导出厂商明确给出的思考用量，不采集思考原文，不重复计费。
            details = usage.get("completion_tokens_details")
            if audit is not None and isinstance(details, dict):
                reasoning = details.get("reasoning_tokens")
                if type(reasoning) is int and 0 <= reasoning <= receipt.output_tokens:
                    audit.details["reasoning_tokens"] = reasoning
            message = envelope["choices"][0]["message"]
            return _with_output(
                receipt,
                _message_data(message, schema),
                envelope["choices"][0].get("finish_reason"),
                bool(message.get("refusal")),
            )
        except (AttributeError, KeyError, IndexError, TypeError):
            raise AdapterError("OpenAI 响应结构无效") from None


class AnthropicAdapter:
    def __init__(
        self,
        transport: Transport | None = None,
        *,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        max_http_retries: int = 4,
        max_timeout_retries: int = 1,
        backoff_base_sec: float = 2.0,
        rate_limit_backoff_base_sec: float = 10.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._transport = transport or _http
        self._max_tokens = max_tokens
        self._max_http_retries = max_http_retries
        self._max_timeout_retries = max_timeout_retries
        self._backoff_base_sec = backoff_base_sec
        self._rate_limit_base = rate_limit_backoff_base_sec
        self._sleep = sleep

    def send(
        self,
        endpoint: ProviderEndpoint,
        schema: type[BaseModel],
        system_prompt: str,
        user_prompt: str,
        temperature: float | None,
        *,
        audit: Attempt | None = None,
    ) -> Completion:
        if endpoint.adapter != "anthropic":
            raise AdapterError("端点与 Anthropic 适配器不匹配")
        if endpoint.structured_mode == "json_object":
            raise AdapterError("Anthropic 适配器不支持 json_object")
        if endpoint.stream:
            raise AdapterError("Anthropic 适配器不支持 stream=True")
        payload: dict[str, Any] = {
            "model": endpoint.model_id,
            "max_tokens": endpoint.max_tokens or self._max_tokens,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
            "tools": [{"name": _TOOL, "input_schema": schema.model_json_schema()}],
            "tool_choice": {"type": "tool", "name": _TOOL},
        }
        if temperature is not None:
            payload["temperature"] = temperature
        base = endpoint.base_url.rstrip("/")
        url = f"{base}/messages" if base.endswith("/v1") else f"{base}/v1/messages"
        envelope = _post(
            endpoint,
            url,
            payload,
            self._transport,
            max_http_retries=self._max_http_retries,
            max_timeout_retries=self._max_timeout_retries,
            backoff_base_sec=self._backoff_base_sec,
            rate_limit_backoff_base_sec=self._rate_limit_base,
            sleep=self._sleep,
            audit=audit,
            mode="anthropic_tools",
        )
        try:
            usage = envelope["usage"]
            # Anthropic 的 input_tokens 不含缓存。契约未提供写缓存单价，按普通输入估算。
            cached = _tokens(usage.get("cache_read_input_tokens", 0))
            created = _tokens(usage.get("cache_creation_input_tokens", 0))
            total_input = _tokens(usage["input_tokens"]) + created + cached
            receipt = _receipt(
                endpoint, audit, total_input, _tokens(usage["output_tokens"]), cached
            )
            data = next(
                (
                    block.get("input")
                    for block in envelope["content"]
                    if block["type"] == "tool_use"
                ),
                None,
            )
            return _with_output(receipt, data, envelope.get("stop_reason"))
        except (AttributeError, KeyError, TypeError):
            raise AdapterError("Anthropic 响应结构无效") from None
