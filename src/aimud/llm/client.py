"""结构化调用共用的校验、重试、预算与审计日志。"""

import json
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from threading import local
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
    ReasoningEffort,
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
from aimud.llm.budget import (
    DEFAULT_MAX_TOKENS,
    Attempt,
    BatchBudget,
    _usd,
    recover_balances,
    recover_lines,
    resolve_output_limit,
)

T = TypeVar("T", bound=BaseModel)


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
    output_limit: int = DEFAULT_MAX_TOKENS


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
            "Value error, 引文必须来自指定正文及序号": "核对 source、零基 index 与原文 quote",
        }.get(message, "")
    if code == "union_tag_invalid":
        return "判别字段必须使用对应分支声明的值"
    if code == "union_tag_not_found":
        return "缺少联合类型判别字段，请按 schema 填写对应的 op 或 type"
    return ""


_JSON_HINT = (
    "$:json_invalid 只输出一个严格合法的 JSON 对象。字符串内对白用「」或“”，"
    '不要使用未转义的英文双引号 "。不要附加说明或 Markdown。'
)
_TRUNCATED_HINT = "$:output_truncated 模型输出达到长度上限被截断"
_JOURNAL_KEY_HINT = (
    f"$.journals:{issues.E_ID_FORMAT} 键只抄本批 fixed_slots 笔记项的 knowledge 纯编号。"
    '槽位 KN_x/journal 应写成 {"KN_x":"笔记"}，去掉 /journal，不加 #0。'
)


def _parse[T: BaseModel](
    schema: type[T], data: object, audit: Attempt | None = None
) -> tuple[T | None, str]:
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
            except (ValueError, RecursionError) as exc:
                if audit is not None:
                    audit.parse_error(exc)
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

        summaries: list[str] = []
        for error in errors:
            if len(summaries) >= 12:
                break
            loc = error["loc"]
            code = error["type"]
            if code == issues.E_ID_FORMAT and loc[:1] == ("journals",) and loc[-1] == "[key]":
                if _JOURNAL_KEY_HINT not in summaries:
                    summaries.append(_JOURNAL_KEY_HINT)
                continue
            path = ".".join(["$", *map(safe_key, loc)])
            message = _safe_message(code, error["msg"])
            summaries.append(f"{path}:{code} {message}".rstrip())
        return None, " | ".join(summaries)[:1000]
    except (ValueError, RecursionError):
        # 非解码错误不切换传输模式，也不回显模型输入。
        return None, "$:E_SCHEMA 结构化对象校验失败，请核对字段和嵌套深度"


def _result_log(
    base: LLMCallLog, audit: Attempt, start: float, status: str, error: str
) -> LLMCallLog:
    tokens, output, cached, cost = audit.usage or (0, 0, 0, 0.0)
    return LLMCallLog.model_validate(
        {
            **base.model_dump(),
            "status": status,
            "error_summary": error,
            "cost_usd": cost,
            "input_tokens": tokens,
            "output_tokens": output,
            "cache_read_tokens": cached,
            "latency_ms": int((perf_counter() - start) * 1000),
        }
    )


def _validate_reply[T: BaseModel](
    schema: type[T], reply: Completion, audit: Attempt
) -> tuple[T | None, str]:
    known = {
        "stop",
        "length",
        "max_tokens",
        "tool_calls",
        "content_filter",
        "refusal",
        "end_turn",
        "tool_use",
        "stop_sequence",
        "function_call",
        "pause_turn",
        None,
    }
    reason = reply.finish_reason
    audit.details["finish_reason"] = reason if reason in known else "other"
    audit.details["result_kind"] = (
        type(reply.data).__name__ if type(reply.data) in (str, bytes, dict, list) else "other"
    )
    if isinstance(reply.data, (bytes, str)):
        audit.details["output_length"] = len(reply.data)
    if reply.refusal:
        return None, "content_filter"
    if reason in ("length", "max_tokens"):
        return None, _TRUNCATED_HINT
    if reply.used_tools and reply.data in ("", None):
        return None, "$:tool_output 请只调用一次 submit_result，填写完整非空参数"
    return _parse(schema, reply.data, audit)


class DefaultLLMClient:
    def __init__(
        self,
        config: LLMConfig,
        *,
        transport: Transport | None = None,
        batch: BatchBudget | None = None,
        s1_effort: ReasoningEffort | None = None,
    ):
        if s1_effort is not None and s1_effort not in ("low", "medium", "high"):
            raise ValueError("S1 推理强度仅支持 low、medium 或 high")
        self._s1_effort = s1_effort
        self._local = local()
        self.injected_transport = transport is not None
        self.config = config
        self.batch = batch or BatchBudget()
        self.logs: list[LLMCallLog] = []
        self._adapters: dict[str, OpenAICompatibleAdapter | AnthropicAdapter] = {
            "openai_compatible": OpenAICompatibleAdapter(transport=transport),
            "anthropic": AnthropicAdapter(transport=transport),
        }

    def endpoint_for(self, tier: ModelTier, prompt_version: str = "") -> ProviderEndpoint:
        """出站和路由摘要共用同一份有效参数。S1 不改写共用 strong 的终审与复核。"""
        endpoint = self.config.tiers[tier]
        if (
            self._s1_effort is not None
            and tier == "strong"
            and prompt_version == "S1/intent.v1"
            and endpoint.adapter == "openai_compatible"
            and endpoint.thinking == "enabled"
        ):
            return endpoint.model_copy(update={"reasoning_effort": self._s1_effort})
        return endpoint

    def _send(self, endpoint: ProviderEndpoint, req: Request) -> Completion:
        adapter = self._adapters[endpoint.adapter]
        args = (endpoint, req.schema, req.system_prompt, req.user_prompt, req.temperature)
        if isinstance(adapter, OpenAICompatibleAdapter):
            return adapter.send(*args, prefer_json=req.prefer_json, audit=self._local.audit)
        return adapter.send(*args, audit=self._local.audit)

    def last_call_logs(self) -> tuple[LLMCallLog, ...]:
        """本线程刚完成或抛错的一次调用的结构化尝试，含中止行。"""
        return tuple(getattr(self._local, "logs", ()))

    def last_call_events(self) -> tuple[dict[str, object], ...]:
        """该调用的预占、传输和结算细节，不含提示或响应原文。"""
        return tuple(getattr(self._local, "events", ()))

    def pending_usd(self, run_id: str) -> float:
        with self.batch.lock:
            return self.batch.pending.get(run_id, 0.0)

    def restore_pending(self, run_id: str, prior: float) -> None:
        """迁移日志目录时恢复尚未对账的风险额，重复恢复不累加。"""
        if not 0 <= prior < float("inf"):
            raise ValueError("待核额度无效")
        with self.batch.lock:
            self.batch.pending[run_id] = max(prior, self.pending_usd(run_id))

    def _path(self, run_id: str) -> Path:
        return Path(self.config.log_dir) / f"{sha256(run_id.encode()).hexdigest()}.jsonl"

    def restore_run(self, run_id: str) -> None:
        """由编排器在断点续跑前调用。已计入共享账本的开销不重复累加。"""
        with self.batch.lock:
            path = self._path(run_id)
            if self.batch.in_flight(run_id):
                raise RuntimeError("运行中不能恢复账本")
            spent, pending = recover_balances(path.with_suffix(".audit"), run_id)
            self.restore_pending(run_id, pending)
            history = [LLMCallLog.model_validate_json(line) for line in recover_lines(path)]
            if any(row.run_id != run_id for row in history):
                raise ValueError("调用日志与运行编号不符")
            self.logs[:] = [r for r in self.logs if r.run_id != run_id] + history
            total = max(spent, _usd(*(row.cost_usd for row in history)))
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
        output_limit: int | None = None,
    ) -> LLMResponse[T]:
        logs: list[LLMCallLog] = []
        self._local.logs = logs
        self._local.events = []
        if max_retries < 0:
            raise ValueError("max_retries 不得为负")
        endpoint = self.endpoint_for(tier, prompt_version)
        truncations = 0
        limit = resolve_output_limit(endpoint, prompt_version, output_limit)
        call_id = uuid4().hex
        req = Request(
            schema,
            run_id,
            layer,
            tier,
            system_prompt,
            user_prompt,
            prompt_version,
            temperature,
            output_limit=limit,
        )
        tried_json = False
        for attempt in range(1, min(3, max_retries) + 2):
            base = LLMCallLog(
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
                status="error",
                timestamp=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            )
            audit = Attempt(
                self.batch,
                self.config,
                base,
                self._path(run_id).with_suffix(".audit"),
                self._local.events,
            )
            self._local.audit = audit
            start = perf_counter()
            try:
                # 这里仅快速排除零预算。适配器会按最终请求体在每次发送前真正预占。
                self.batch.require(self.config, run_id, 0.0)
                # 每次尝试独立复制端点，预占、传输和审计共用这次的输出上限。
                reply = self._send(
                    endpoint.model_copy(update={"max_tokens": req.output_limit}), req
                )
                audit.usage = (
                    reply.input_tokens,
                    reply.output_tokens,
                    reply.cache_read_tokens,
                    reply.cost_usd,
                )
                parsed, error = _validate_reply(schema, reply, audit)
            except BaseException as exc:
                abort = isinstance(exc, BudgetLimitExceeded)
                log = _result_log(
                    base,
                    audit,
                    start,
                    "budget_abort" if abort else "error",
                    "" if abort else "provider_error",
                )
                with self.batch.lock:
                    audit.settle(log, uncertain=audit.hold is not None and audit.usage is None)
                    logs.append(log)
                    self._write(log)
                raise
            invalid = error == _JSON_HINT
            if invalid:
                error = "$:json_invalid"
            status = "ok" if parsed is not None else "schema_retry"
            log = _result_log(base, audit, start, "error" if reply.refusal else status, error)
            with self.batch.lock:
                audit.settle(log)
                logs.append(log)
                self._write(log)
            if reply.refusal:
                raise AdapterError("模型因安全审查拒绝输出")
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
            if error == _TRUNCATED_HINT:
                truncations += 1
                limit = resolve_output_limit(
                    endpoint, prompt_version, output_limit, truncations=truncations
                )
            req = replace(
                req,
                attempt=attempt + 1,
                output_limit=limit,
                prefer_json=prefer_json,
                system_prompt=system_prompt + ("\n" + _JSON_HINT if invalid else ""),
                user_prompt=f"{user_prompt}\n{error}",
            )
        raise StructuredOutputError(tuple(logs))
