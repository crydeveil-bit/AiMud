"""编译期 HTTP 适配器。只拆解厂商外层协议，模型输出由统一客户端做 L0 校验。"""

import json
import math
import os
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from itertools import count
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request

from pydantic import BaseModel

from aimud.contracts.constants import SEED_MAX
from aimud.contracts.llm import ProviderEndpoint

Transport = Callable[[Request, int], tuple[int, bytes]]
_TOOL = "submit_result"
_RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})


class AdapterError(RuntimeError):
    """可供客户端记录的错误，不包含请求头、请求正文或厂商原始响应。"""


@dataclass(frozen=True, slots=True)
class Completion:
    data: object
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0


def _http(request: Request, timeout: int) -> tuple[int, bytes]:
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, response.read()


def _post(
    endpoint: ProviderEndpoint,
    url: str,
    payload: dict[str, Any],
    transport: Transport,
    *,
    max_http_retries: int,
    backoff_base_sec: float,
    sleep: Callable[[float], None],
) -> dict[str, Any]:
    key = os.environ.get(endpoint.api_key_env)
    if not key or not key.strip():
        raise AdapterError(f"缺少模型密钥环境变量 {endpoint.api_key_env}")
    try:
        request = Request(
            url,
            json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"),
            {"Content-Type": "application/json"},
            method="POST",
        )
        # 鉴权头只发送到配置的地址，不随 HTTP 重定向转发。
        if endpoint.adapter == "anthropic":
            request.add_unredirected_header("x-api-key", key)
            request.add_header("anthropic-version", "2023-06-01")
        else:
            request.add_unredirected_header("Authorization", f"Bearer {key}")
    except Exception:
        # 中转站或自定义 transport 的异常消息可能回显鉴权头。
        raise AdapterError("模型 HTTP 请求失败") from None
    for attempt in count():
        try:
            status, body = transport(request, endpoint.timeout_sec)
        except HTTPError as exc:
            exc.close()
            status, body = exc.code, b""
        except (TimeoutError, URLError):
            status, body = None, b""
        except Exception:
            raise AdapterError("模型 HTTP 请求失败") from None

        if status is not None and 200 <= status < 300:
            break
        if attempt >= max_http_retries or (
            status is not None and status not in _RETRYABLE_STATUSES
        ):
            if status is None:
                raise AdapterError("模型 HTTP 请求失败")
            raise AdapterError(f"模型请求返回 HTTP {status}")
        sleep(backoff_base_sec * (2**attempt))
    try:
        envelope = json.loads(body)
    except (ValueError, RecursionError):
        raise AdapterError("模型 HTTP 响应不是合法 JSON") from None
    if not isinstance(envelope, dict) or not isinstance(envelope.get("usage"), dict):
        raise AdapterError("模型 HTTP 响应缺少用量信息")
    return envelope


def _tokens(value: object) -> int:
    if type(value) is not int or not 0 <= value <= SEED_MAX:
        raise AdapterError("模型返回的 token 数无效")
    return value


def _completion(
    endpoint: ProviderEndpoint,
    data: object,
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
    return Completion(data, total_input, output, cached, cost)


class OpenAICompatibleAdapter:
    """默认强制函数调用；支持原生 response_format 的端点也可选择 JSON Schema。"""

    def __init__(
        self,
        transport: Transport | None = None,
        *,
        use_tools: bool = True,
        max_http_retries: int = 4,
        backoff_base_sec: float = 2.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._transport = transport or _http
        self._use_tools = use_tools
        self._max_http_retries = max_http_retries
        self._backoff_base_sec = backoff_base_sec
        self._sleep = sleep

    def send(
        self,
        endpoint: ProviderEndpoint,
        schema: type[BaseModel],
        system_prompt: str,
        user_prompt: str,
        temperature: float | None,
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
        if self._use_tools:
            function = {"name": _TOOL, "parameters": schema.model_json_schema()}
            payload["tools"] = [{"type": "function", "function": function}]
            payload["tool_choice"] = {"type": "function", "function": {"name": _TOOL}}
        else:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": _TOOL, "schema": schema.model_json_schema()},
            }
        url = f"{endpoint.base_url.rstrip('/')}/chat/completions"
        envelope = _post(
            endpoint,
            url,
            payload,
            self._transport,
            max_http_retries=self._max_http_retries,
            backoff_base_sec=self._backoff_base_sec,
            sleep=self._sleep,
        )
        try:
            usage = envelope["usage"]
            cached = (usage.get("prompt_tokens_details") or {}).get(
                "cached_tokens", usage.get("prompt_cache_hit_tokens", 0)
            )
            message = envelope["choices"][0]["message"]
            if message.get("tool_calls"):
                data = message["tool_calls"][0]["function"]["arguments"]
            else:
                data = message.get("content")
            # OpenAI 的 prompt_tokens 已含缓存命中量。
            return _completion(
                endpoint,
                data,
                _tokens(usage["prompt_tokens"]),
                _tokens(usage["completion_tokens"]),
                _tokens(cached),
            )
        except (AttributeError, KeyError, IndexError, TypeError):
            raise AdapterError("OpenAI 响应结构无效") from None


class AnthropicAdapter:
    def __init__(
        self,
        transport: Transport | None = None,
        *,
        max_tokens: int = 8192,
        max_http_retries: int = 4,
        backoff_base_sec: float = 2.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._transport = transport or _http
        self._max_tokens = max_tokens
        self._max_http_retries = max_http_retries
        self._backoff_base_sec = backoff_base_sec
        self._sleep = sleep

    def send(
        self,
        endpoint: ProviderEndpoint,
        schema: type[BaseModel],
        system_prompt: str,
        user_prompt: str,
        temperature: float | None,
    ) -> Completion:
        if endpoint.adapter != "anthropic":
            raise AdapterError("端点与 Anthropic 适配器不匹配")
        payload: dict[str, Any] = {
            "model": endpoint.model_id,
            "max_tokens": self._max_tokens,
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
            backoff_base_sec=self._backoff_base_sec,
            sleep=self._sleep,
        )
        try:
            usage = envelope["usage"]
            # Anthropic 的 input_tokens 不含缓存。契约未提供写缓存单价，按普通输入估算。
            cached = _tokens(usage.get("cache_read_input_tokens", 0))
            created = _tokens(usage.get("cache_creation_input_tokens", 0))
            total_input = _tokens(usage["input_tokens"]) + created + cached
            data = next(
                (
                    block.get("input")
                    for block in envelope["content"]
                    if block["type"] == "tool_use"
                ),
                None,
            )
            return _completion(endpoint, data, total_input, _tokens(usage["output_tokens"]), cached)
        except (AttributeError, KeyError, TypeError):
            raise AdapterError("Anthropic 响应结构无效") from None
