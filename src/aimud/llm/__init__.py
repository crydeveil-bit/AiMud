"""可注入编译客户端。"""

from aimud.llm.adapters import (
    AdapterError,
    AnthropicAdapter,
    Completion,
    OpenAICompatibleAdapter,
    Transport,
)
from aimud.llm.budget import BatchBudget
from aimud.llm.client import (
    DefaultLLMClient,
    Request,
    StructuredOutputError,
    load_llm_config,
)
from aimud.llm.fake import FakeLLMClient
from aimud.llm.prompts import load_prompt

__all__ = [
    "AdapterError",
    "AnthropicAdapter",
    "BatchBudget",
    "Completion",
    "DefaultLLMClient",
    "FakeLLMClient",
    "OpenAICompatibleAdapter",
    "Request",
    "StructuredOutputError",
    "Transport",
    "load_llm_config",
    "load_prompt",
]
