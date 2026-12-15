"""聚合按调用归属的账单，并按实际审校单元缓存。只有本机受控目录保存答卷。"""

from dataclasses import asdict
from decimal import Decimal
from threading import RLock
from typing import Any, TypeVar

from pydantic import BaseModel

from aimud.compiler.common import envelope
from aimud.contracts.llm import LLMCallLog, LLMClient, LLMResponse, ModelTier
from aimud.contracts.pipeline import Layer, LayerEnvelope, content_digest
from aimud.llm import DefaultLLMClient, StructuredOutputError, load_prompt
from aimud.llm.budget import resolve_output_limit
from aimud.orchestrator.checkpoints import Checkpoints, atomic_write, run_directory
from aimud.orchestrator.diagnostics import Audit, route
from aimud.orchestrator.playback import playback_key
from aimud.text_gates.dispatch import CallSite, site

T = TypeVar("T", bound=BaseModel)


def restore_cost(client: DefaultLLMClient, run_id: str, spent: float) -> float:
    """日志、报告、检查点记录的是同一累计值，只补账本尚未包含的差额。"""
    client.restore_run(run_id)
    ledger = client.batch
    with ledger.lock:
        old = ledger.runs.get(run_id, 0.0)
        prior = max(old, spent)
        delta = Decimal(str(prior)) - Decimal(str(old))
        ledger.total_usd = float(Decimal(str(ledger.total_usd)) + delta)
        ledger.runs[run_id] = prior
        return prior


class Meter:
    def __init__(
        self, client: LLMClient, run_id: str, store: Checkpoints, *, engine: str = "legacy"
    ):
        self.engine = engine
        self.last_model = ""
        self.last_prompt = ""
        self._review = False
        self._lock = RLock()
        self.client = client
        self.store = store
        self.audit = Audit(store, run_id)
        if isinstance(client, DefaultLLMClient):
            store.state.spent = restore_cost(client, run_id, store.state.spent)
            client.restore_pending(run_id, store.state.pending_usd)
            store.state.pending_usd = client.pending_usd(run_id)
            history = [log for log in client.logs if log.run_id == run_id]
            store.state.l0 = max(
                store.state.l0, sum(log.status == "schema_retry" for log in history)
            )
            for row in history:
                self._identity(row.layer, row.prompt_version, row.model_id)

    def begin_review(self, parents: list[str]) -> None:
        self._review = True
        self.audit.record("review", parents=parents)

    def _limit(self, tier: ModelTier, prompt_version: str) -> int | None:
        if isinstance(self.client, DefaultLLMClient) and tier in self.client.config.tiers:
            endpoint = self.client.endpoint_for(tier, prompt_version)
            return resolve_output_limit(endpoint, prompt_version)
        return None

    def review_context(self, parents: list[str]) -> str:
        """汇总命中须覆盖全部审校输入，单次答卷仍只绑定自己的实际读集。"""
        stages: tuple[tuple[ModelTier, str, str], ...] = (
            ("light", "M12a", "interactables"),
            ("light", "M12a", "spoiler"),
            ("mid", "M12a", "blind"),
            ("strong", "M12a", "confirm"),
            ("strong", "M9", "critic"),
        )
        prompts = []
        for tier, layer, name in stages:
            version, prompt = load_prompt(layer, name, 1)
            prompts.append(
                (
                    tier,
                    route(self.client, tier, version),
                    self._limit(tier, version),
                    version,
                    prompt,
                )
            )
        return content_digest([self.engine, parents, prompts])

    def _identity(self, layer: Layer, prompt: str, model: str) -> None:
        self.last_model = model
        self.last_prompt = prompt
        state = self.store.state
        if (layer, prompt) not in state.prompts:
            state.prompts.append((layer, prompt))
        if (layer, model) not in state.models:
            state.models.append((layer, model))

    def _charge(self, logs: tuple[LLMCallLog, ...], cost: float, run_id: str, key: str) -> None:
        state = self.store.state
        state.spent = float(Decimal(str(state.spent)) + Decimal(str(cost)))
        state.l0 += sum(log.status == "schema_retry" for log in logs)
        for log in logs:
            self._identity(log.layer, log.prompt_version, log.model_id)
        if isinstance(self.client, DefaultLLMClient):
            state.pending_usd = self.client.pending_usd(run_id)
            for event in self.client.last_call_events():
                # 仅复制 M4 明确允许导出的标量，不写原请求、密钥、错误原文、URL。
                details = {
                    k: v
                    for k, v in event.items()
                    if k
                    in {
                        "call_id",
                        "attempt",
                        "wire",
                        "mode",
                        "request_bytes",
                        "output_limit",
                        "http_retry",
                        "estimate_usd",
                        "response_format",
                        "finish_reason",
                        "parse_error",
                        "parse_position",
                        "failure",
                        "http_status",
                        "above_estimate",
                        "uncertain",
                        "result_kind",
                        "output_length",
                        "reasoning_tokens",
                        "status",
                        "spent_usd",
                        "pending_usd",
                        "reserved_usd",
                        "run_remaining_usd",
                        "batch_remaining_usd",
                        "layer",
                        "tier",
                    }
                }
                self.audit.record("transport", phase=event["event"], request=key, **details)
        for log in logs:
            self.audit.record(
                "attempt",
                request=key,
                call_id=log.call_id,
                attempt=log.attempt,
                layer=log.layer,
                status=log.status,
                latency_ms=log.latency_ms,
                input_tokens=log.input_tokens,
                output_tokens=log.output_tokens,
                cache_read_tokens=log.cache_read_tokens,
                cost_usd=log.cost_usd,
            )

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
        point = site.get(CallSite(layer))
        model_prompt = content_digest(
            [
                route(self.client, tier, prompt_version),
                self._limit(tier, prompt_version),
                tier,
                prompt_version,
                system_prompt,
                temperature,
                schema.model_json_schema(),
            ]
        )
        # 只隔离引擎，不把整剧或检查点的输入摘要混入单题的实际读集。
        request = content_digest([self.engine, run_id, point, layer, model_prompt, user_prompt])
        path = None
        if self._review and layer == "G7" and not prompt_version.startswith("M8/"):
            # 正式试次始终有题、路径、笔记与选项、组别、序号。轻审校按场景或实际槽集缓存。
            path = run_directory(self.store.root, "reviews") / f"{request}.json"
        with self._lock:
            cached_on_disk = path is not None and path.is_file()
            self.audit.record(
                "request",
                layer=layer,
                request=request,
                prompt=prompt_version,
                route_prompt_hash=model_prompt,
                playback_key=playback_key(
                    layer, tier, prompt_version, system_prompt, user_prompt, schema, temperature
                ),
                hit=cached_on_disk,
                **asdict(point),
            )
            if path is not None and cached_on_disk:
                record = LayerEnvelope[LLMResponse[Any]].model_validate_json(path.read_bytes())
                if record.parents != [request] or record.layer != layer:
                    raise ValueError("审校记录与请求不符")
                cached = record.content
                self._identity(layer, cached.prompt_version, cached.model_id)
                return LLMResponse[T].model_validate(
                    {**cached.model_dump(), "parsed": schema.model_validate(cached.parsed)}
                )
        try:
            response = self.client.generate_structured(
                schema,
                run_id=run_id,
                layer=layer,
                tier=tier,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                prompt_version=prompt_version,
                max_retries=max_retries,
                temperature=temperature,
            )
        except BaseException as exc:
            logs: tuple[LLMCallLog, ...] = ()
            if isinstance(self.client, DefaultLLMClient):
                logs = self.client.last_call_logs()
            elif isinstance(exc, StructuredOutputError):
                logs = exc.logs
            with self._lock:
                self._charge(logs, sum(log.cost_usd for log in logs), run_id, request)
                self.audit.record("call_failed", request=request, failure=type(exc).__name__)
            raise
        with self._lock:
            self._identity(layer, response.prompt_version, response.model_id)
            self._charge(response.logs, response.total_cost_usd, run_id, request)
            if path is not None:
                record = envelope(layer, response, [request], response)
                atomic_write(path, record.model_dump_json(by_alias=True).encode())
            self.audit.record(
                "response", request=request, artifact=self.audit.local(response.parsed)
            )
        return response
