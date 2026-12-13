"""结构化调用共用的校验、重试、预算与审计日志。"""

import json
import re
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from threading import RLock
from time import perf_counter
from typing import TypeVar
from uuid import uuid4

from pydantic import BaseModel, ValidationError

from aimud.contracts import issues
from aimud.contracts.llm import (
    BudgetLimitExceeded,
    LLMCallLog,
    LLMConfig,
    LLMResponse,
    ModelTier,
    ProviderEndpoint,
)
from aimud.contracts.pipeline import Layer
from aimud.llm.adapters import (
    AdapterError,
    AnthropicAdapter,
    Completion,
    OpenAICompatibleAdapter,
    Transport,
    _schema_nodes,
)

T = TypeVar("T", bound=BaseModel)


def _usd(*amounts: float) -> float:
    """十进制累加，避免 10 次 0.1 在熔断点下方多放行一笔。"""
    return float(sum(Decimal(str(value)) for value in amounts))


def load_llm_config(path: Path) -> LLMConfig:
    return LLMConfig.model_validate_json(path.read_bytes())


@dataclass(frozen=True)
class Request:
    schema: type[BaseModel]
    run_id: str
    layer: Layer
    tier: ModelTier
    system_prompt: str
    user_prompt: str
    prompt_version: str
    temperature: float | None
    attempt: int = 1
    prefer_json: bool = False


@dataclass
class BatchBudget:
    """共享账本。检查和记账在同一把锁内，避免并发请求越过熔断点。"""

    total_usd: float = 0.0
    runs: dict[str, float] = field(default_factory=dict)
    lock: RLock = field(default_factory=RLock, repr=False)


class StructuredOutputError(ValueError):
    def __init__(self, logs: tuple[LLMCallLog, ...]):
        self.logs = logs
        super().__init__(f"结构化输出校验失败，共 {len(logs)} 次尝试：{logs[-1].error_summary}")


# 只允许消息模板不插入原始值的错误。即使禁用 context，msg 仍可能含输入。
_STATIC_MESSAGES = {
    issues.E_TIER_DEF,
    issues.E_EVENT_DEF,
    issues.E_DISPLAY_DEF,
    issues.E_RANGE_DEF,
    issues.E_VARIANT_DEFAULT,
    issues.E_SEED_EMPTY,
    issues.E_SUPPORT_EMPTY,
    issues.E_EFFECT_AFTER_END,
    issues.E_TERMINAL_TAGS,
    issues.E_TEXT_EMPTY,
    "missing",
    "extra_forbidden",
    "int_type",
    "string_type",
    "bool_type",
    "list_type",
    "dict_type",
    "literal_error",
    "enum",
    "greater_than",
    "greater_than_equal",
    "less_than",
    "less_than_equal",
    "string_pattern_mismatch",
}


def _safe_message(code: str, message: str) -> str:
    if code in _STATIC_MESSAGES:
        return message
    if code == issues.E_ACT_FIELD:
        return (
            "全局 knowledge(含摘要)/progress/items/flags 必填 act；"
            "tiered 与局部(__)变量 act 须为 null；DraftEvent 仅全局 conditional 填 act"
            "（G2 GlobalEventDraft 的 tick 与 conditional 填 act，tier_cross 为 null）"
        )
    if code == issues.E_OFFSET_DEF:
        return (
            "entry_offset 须首幕为 null；thresholds 为 0-2 个严格降序正整数；"
            "offsets 长 len(thresholds)+1、首项 0、严格升序且均小于 steps_per_tick"
        )
    if code == issues.E_CHECK_DEF:
        # 标签校验与结果顺序共用错误码；标签错误原文包含输入值。
        return (
            "check.tag 须在全局标签表内，outcomes_allowed 须含 success、无重复"
            "且按 [success, failure, partial] 顺序排列"
        )
    if code == issues.E_TEXT_CHARS:
        return "文本不得含换行符以外的控制字符"
    if code == issues.E_SCHEMA:
        if message.startswith("attr 必须匹配"):
            return "attr 必须匹配 [a-z][a-z0-9_]*"
        if message == "笔记不得超过 60 字":
            return "笔记不得超过 60 字"
        return "请检查该字段的格式和长度限制"
    if code == issues.E_OUTCOME_KEYS:
        return "outcomes 的结果集合/顺序与检定声明不符"
    if code == issues.E_ID_FORMAT:
        return "ID 必须符合字段的 pattern 和 maxLength"
    if code == "value_error":
        return {
            "Value error, 仅跨档事件不指定幕": "G2 tick 和 conditional 必填 act，tier_cross 留空",
            "Value error, 预算下限不得大于上限": "预算二元组须先写下限，再写不小于下限的上限",
            "Value error, 标签补丁不得含默认变体": "G5 标签补丁每项必填非空 when，保留原默认项",
        }.get(message, "")
    if code == "union_tag_invalid":
        return "判别字段必须使用对应分支声明的值"
    return ""


_JSON_HINT = (
    "$:json_invalid 只输出一个严格合法的 JSON 对象。字符串内对白用「」或“”，"
    '不要使用未转义的英文双引号 "。不要附加说明或 Markdown。'
)


def _parse[T: BaseModel](schema: type[T], data: object) -> tuple[T | None, str]:
    try:
        if isinstance(data, BaseModel):
            data = data.model_dump(mode="json", by_alias=True)
        elif isinstance(data, (str, bytes)):
            if isinstance(data, str):
                fence = re.fullmatch(
                    r"```[ \t]*(?:json)?[ \t]*\r?\n(.*)\r?\n```", data.strip(), re.S | re.I
                )
                if fence:
                    data = fence[1]
            try:
                data = json.loads(data)
            except (ValueError, RecursionError):
                return None, _JSON_HINT
        return schema.model_validate(data), ""
    except ValidationError as exc:
        errors = exc.errors(include_url=False, include_input=False, include_context=False)
        names: set[str] = set()
        for node in _schema_nodes(schema.model_json_schema()):
            names.update(node.get("properties", {}))
            names.update(node.get("$defs", {}))
            names.update(node.get("discriminator", {}).get("mapping", {}))
            if isinstance(node.get("const"), str):
                names.add(node["const"])
            names.update(v for v in node.get("enum", []) if isinstance(v, str))

        def safe_key(key: str | int) -> str:
            return str(key) if isinstance(key, int) or key in names else "*"

        summaries = []
        for error in errors[:12]:
            path = ".".join(["$", *map(safe_key, error["loc"])])
            code = error["type"]
            message = _safe_message(code, error["msg"])
            summaries.append(f"{path}:{code} {message}".rstrip())
        return None, " | ".join(summaries)[:1000]
    except (ValueError, RecursionError):
        # 非解码错误不切换传输模式，也不回显模型输入。
        return None, "$:E_SCHEMA 结构化对象校验失败，请核对字段和嵌套深度"


class DefaultLLMClient:
    def __init__(
        self,
        config: LLMConfig,
        *,
        transport: Transport | None = None,
        batch: BatchBudget | None = None,
    ):
        self.config = config
        self.batch = batch or BatchBudget()
        self.logs: list[LLMCallLog] = []
        self._adapters: dict[str, OpenAICompatibleAdapter | AnthropicAdapter] = {
            "openai_compatible": OpenAICompatibleAdapter(transport=transport),
            "anthropic": AnthropicAdapter(transport=transport),
        }

    def _send(self, endpoint: ProviderEndpoint, req: Request) -> Completion:
        adapter = self._adapters[endpoint.adapter]
        args = (endpoint, req.schema, req.system_prompt, req.user_prompt, req.temperature)
        if isinstance(adapter, OpenAICompatibleAdapter) and req.prefer_json:
            return adapter.send(*args, prefer_json=True)
        return adapter.send(*args)

    def _path(self, run_id: str) -> Path:
        return Path(self.config.log_dir) / f"{sha256(run_id.encode()).hexdigest()}.jsonl"

    def restore_run(self, run_id: str) -> None:
        """由编排器在断点续跑前调用。已计入共享账本的开销不重复累加。"""
        with self.batch.lock:
            path = self._path(run_id)
            if not path.exists():
                return
            with path.open("rb") as f:
                history = [LLMCallLog.model_validate_json(line) for line in f]
            if any(row.run_id != run_id for row in history):
                raise ValueError("调用日志与运行编号不符")
            self.logs[:] = [r for r in self.logs if r.run_id != run_id] + history
            total = _usd(*(row.cost_usd for row in history))
            previous = self.batch.runs.get(run_id, 0.0)
            self.batch.total_usd = _usd(self.batch.total_usd, max(_usd(total, -previous), 0.0))
            self.batch.runs[run_id] = max(total, previous)

    def _write(self, log: LLMCallLog) -> None:
        path = self._path(log.run_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(log.model_dump_json() + "\n")
        self.logs.append(log)

    def generate_structured(
        self,
        schema: type[T],
        *,
        run_id: str,
        layer: Layer,
        tier: ModelTier,
        system_prompt: str,
        user_prompt: str,
        prompt_version: str,
        max_retries: int = 3,
        temperature: float | None = None,
    ) -> LLMResponse[T]:
        if max_retries < 0:
            raise ValueError("max_retries 不得为负")
        endpoint = self.config.tiers[tier]
        call_id = uuid4().hex
        req = Request(
            schema, run_id, layer, tier, system_prompt, user_prompt, prompt_version, temperature
        )
        logs: list[LLMCallLog] = []
        tried_json = False
        for attempt in range(1, min(3, max_retries) + 2):
            with self.batch.lock:
                spent = self.batch.runs.get(run_id, 0.0)
                abort = (
                    spent >= self.config.run_budget_usd
                    or self.batch.total_usd >= self.config.batch_budget_usd
                )
                log = LLMCallLog(
                    call_id=call_id,
                    run_id=run_id,
                    layer=layer,
                    tier=tier,
                    provider=endpoint.adapter,
                    model_id=endpoint.model_id,
                    prompt_version=prompt_version,
                    attempt=attempt,
                    input_tokens=0,
                    output_tokens=0,
                    cost_usd=0.0,
                    latency_ms=0,
                    status="budget_abort" if abort else "error",
                    timestamp=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                )
                if abort:
                    self._write(log)
                    raise BudgetLimitExceeded("单次或批量编译预算已耗尽")
                start = perf_counter()
                try:
                    reply = self._send(endpoint, req)
                except Exception:
                    self._write(
                        log.model_copy(
                            update={
                                "latency_ms": int((perf_counter() - start) * 1000),
                                "error_summary": "provider_error",
                            }
                        )
                    )
                    raise
                elapsed = int((perf_counter() - start) * 1000)
                self.batch.runs[run_id] = _usd(spent, reply.cost_usd)
                self.batch.total_usd = _usd(self.batch.total_usd, reply.cost_usd)
                if reply.refusal:
                    parsed, error, status = None, "content_filter", "error"
                elif reply.finish_reason in ("length", "max_tokens"):
                    status = "schema_retry"
                    parsed, error = None, "$:output_truncated 模型输出达到长度上限被截断"
                elif reply.used_tools and reply.data in ("", None):
                    status = "schema_retry"
                    parsed, error = (
                        None,
                        "$:tool_output 请只调用一次 submit_result，填写完整非空参数",
                    )
                else:
                    parsed, error = _parse(schema, reply.data)
                    status = "ok" if parsed is not None else "schema_retry"
                # 保留已发布的日志错误码和用户消息后缀，静态修复说明仅附在下一轮系统消息。
                invalid = error == _JSON_HINT
                if invalid:
                    error = "$:json_invalid"
                log = LLMCallLog.model_validate(
                    {
                        **log.model_dump(),
                        "status": status,
                        "latency_ms": elapsed,
                        "input_tokens": reply.input_tokens,
                        "output_tokens": reply.output_tokens,
                        "cache_read_tokens": reply.cache_read_tokens,
                        "cost_usd": reply.cost_usd,
                        "error_summary": error,
                    }
                )
                self._write(log)
                if reply.refusal:
                    raise AdapterError("模型因安全审查拒绝输出")
                logs.append(log)
            if parsed is not None:
                return LLMResponse[T](
                    parsed=parsed,
                    provider=endpoint.adapter,
                    model_id=endpoint.model_id,
                    prompt_version=prompt_version,
                    attempts=attempt,
                    logs=tuple(logs),
                    total_cost_usd=_usd(*(row.cost_usd for row in logs)),
                    total_latency_ms=sum(row.latency_ms for row in logs),
                )
            prefer_json = req.prefer_json and not reply.used_tools
            if (
                invalid
                and reply.used_tools
                and not tried_json
                and endpoint.structured_mode in (None, "auto")
            ):
                prefer_json = tried_json = True
            req = replace(
                req,
                attempt=attempt + 1,
                prefer_json=prefer_json,
                system_prompt=system_prompt + ("\n" + _JSON_HINT if invalid else ""),
                user_prompt=f"{user_prompt}\n{error}",
            )
        raise StructuredOutputError(tuple(logs))
