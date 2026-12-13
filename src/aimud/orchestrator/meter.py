"""在协议边界记录成功调用及底层客户端抛出前已计费的尝试。"""

from decimal import Decimal
from typing import Any, TypeVar

from pydantic import BaseModel

from aimud.compiler.common import envelope
from aimud.contracts.llm import LLMCallLog, LLMClient, LLMResponse, ModelTier
from aimud.contracts.pipeline import Layer, LayerEnvelope, content_digest
from aimud.llm import DefaultLLMClient, StructuredOutputError
from aimud.orchestrator.checkpoints import Checkpoints, atomic_write, run_directory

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
    def __init__(self, client: LLMClient, run_id: str, store: Checkpoints):
        self.last_model = ""
        self.last_prompt = ""
        self._review = ""
        self._position = 0
        self.client = client
        self.store = store
        if isinstance(client, DefaultLLMClient):
            store.state.spent = restore_cost(client, run_id, store.state.spent)
            history = [log for log in client.logs if log.run_id == run_id]
            store.state.l0 = max(
                store.state.l0, sum(log.status == "schema_retry" for log in history)
            )
            for row in history:
                self._identity(row.layer, row.prompt_version, row.model_id)

    def begin_review(self, parents: list[str]) -> None:
        # 同一排列的不同试次仍是独立调用。只有同一轮审校中断后才可恢复已完成的试次。
        self._review = content_digest([self.store.state.inputs, parents, self.store.state.retries])
        self._position = 0

    def _identity(self, layer: Layer, prompt: str, model: str) -> None:
        self.last_model = model
        self.last_prompt = prompt
        state = self.store.state
        if (layer, prompt) not in state.prompts:
            state.prompts.append((layer, prompt))
        if (layer, model) not in state.models:
            state.models.append((layer, model))

    def _charge(self, logs: tuple[LLMCallLog, ...], cost: float) -> None:
        state = self.store.state
        state.spent = float(Decimal(str(state.spent)) + Decimal(str(cost)))
        state.l0 += sum(log.status == "schema_retry" for log in logs)
        for log in logs:
            self._identity(log.layer, log.prompt_version, log.model_id)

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
        path = None
        if self._review and layer == "G7" and not prompt_version.startswith("M8/"):
            self._position += 1
            # 轻审校仅依赖当次可见材料；局部修文无需重新付费审查完全相同的批次。
            # 保留位置区分各场景，盲测和总评仍严格按轮次隔离。
            light = (
                tier == "light"
                and temperature == 0
                and prompt_version in {"M12a/interactables.v1", "M12a/spoiler.v1"}
            )
            key = content_digest(
                [
                    self.store.state.inputs if light else self._review,
                    self._position,
                    tier,
                    prompt_version,
                    temperature,
                    system_prompt,
                    user_prompt,
                ]
            )
            path = run_directory(self.store.root, "reviews") / f"{key}.json"
            if path.is_file():
                record = LayerEnvelope[LLMResponse[Any]].model_validate_json(path.read_bytes())
                if record.parents != [key] or record.layer != layer:
                    raise ValueError("审校记录与请求不符")
                cached = record.content
                self._identity(layer, cached.prompt_version, cached.model_id)
                return LLMResponse[T].model_validate(
                    {**cached.model_dump(), "parsed": schema.model_validate(cached.parsed)}
                )
        offset = len(self.client.logs) if isinstance(self.client, DefaultLLMClient) else 0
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
        except Exception as exc:
            logs: tuple[LLMCallLog, ...] = ()
            if isinstance(self.client, DefaultLLMClient):
                logs = tuple(row for row in self.client.logs[offset:] if row.run_id == run_id)
            elif isinstance(exc, StructuredOutputError):
                logs = exc.logs
            self._charge(logs, sum(log.cost_usd for log in logs))
            raise
        self._identity(layer, response.prompt_version, response.model_id)
        self._charge(response.logs, response.total_cost_usd)
        if path is not None:
            record = envelope(layer, response, [key], response)
            atomic_write(path, record.model_dump_json(by_alias=True).encode())
        return response
