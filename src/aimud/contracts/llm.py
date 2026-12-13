"""编译期模型路由、结构化调用与计费契约（C0-v2 流水线 §2）。"""

from typing import Annotated, Generic, Literal, Protocol, TypeVar

from pydantic import BaseModel, Field, WithJsonSchema

from aimud.contracts.constants import ContractModel, FiniteNumber, NonNegInt, PositiveInt
from aimud.contracts.meta import Timestamp
from aimud.contracts.pipeline import Layer
from aimud.contracts.scenario import StableKey
from aimud.contracts.text import Text

ModelTier = Literal["strong", "mid", "light"]
ThinkingMode = Literal["enabled", "disabled"]
ReasoningEffort = Literal["low", "medium", "high"]
# FiniteNumber 自带输入校验器，Pydantic 默认会把其后的 ge 原样写入 Schema。
_USD = Annotated[FiniteNumber, Field(ge=0), WithJsonSchema({"type": "number", "minimum": 0})]
T = TypeVar("T", bound=BaseModel)


class ProviderEndpoint(ContractModel):
    adapter: Literal["openai_compatible", "anthropic"]
    base_url: Text
    api_key_env: StableKey
    model_id: StableKey
    input_usd_per_mtok: _USD
    output_usd_per_mtok: _USD
    cache_read_usd_per_mtok: _USD = 0.0
    timeout_sec: PositiveInt = 120
    stream_deadline_sec: PositiveInt | None = None
    max_tokens: PositiveInt | None = None
    reasoning_effort: ReasoningEffort | None = None
    thinking: ThinkingMode | None = None
    stream: bool = False
    structured_mode: Literal["auto", "tools", "json_object"] | None = None


class LLMConfig(ContractModel):
    tiers: dict[ModelTier, ProviderEndpoint]
    run_budget_usd: _USD
    batch_budget_usd: _USD
    log_dir: Text = "logs/llm"


class LLMCallLog(ContractModel):
    call_id: StableKey
    run_id: StableKey
    layer: Layer
    tier: ModelTier
    provider: StableKey
    model_id: StableKey
    prompt_version: StableKey
    attempt: PositiveInt
    input_tokens: NonNegInt
    output_tokens: NonNegInt
    cache_read_tokens: NonNegInt = 0
    cost_usd: _USD
    latency_ms: NonNegInt
    status: Literal["ok", "schema_retry", "error", "budget_abort"]
    error_summary: Text = ""
    timestamp: Timestamp


class LLMResponse(ContractModel, Generic[T]):  # noqa: UP046
    parsed: T
    model_id: StableKey
    provider: StableKey
    prompt_version: StableKey
    attempts: PositiveInt
    total_cost_usd: _USD
    total_latency_ms: NonNegInt
    logs: tuple[LLMCallLog, ...]


class BudgetLimitExceeded(Exception):
    """编译预算已耗尽，编排器须保存检查点后中止。"""


class LLMClient(Protocol):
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
    ) -> LLMResponse[T]: ...
