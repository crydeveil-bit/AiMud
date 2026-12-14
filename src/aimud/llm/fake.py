"""离线注入结构化结果。与真实客户端共用计费、重试和日志路径。"""

from collections import deque
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from aimud.contracts.llm import LLMConfig, ModelTier, ProviderEndpoint
from aimud.llm.adapters import Completion
from aimud.llm.budget import DEFAULT_MAX_TOKENS, Attempt, BatchBudget
from aimud.llm.client import DefaultLLMClient, Request

type Responses = (
    Sequence[object] | Mapping[tuple[str, str], Sequence[object]] | Callable[[Request], object]
)


class FakeLLMClient(DefaultLLMClient):
    def __init__(
        self,
        responses: Responses,
        *,
        config: LLMConfig | None = None,
        batch: BatchBudget | None = None,
        log_dir: Path | None = None,
    ):
        if config is None:
            if log_dir is None:
                self._temp = TemporaryDirectory(prefix="aimud-llm-")
                log_dir = Path(self._temp.name)
            tiers: tuple[ModelTier, ...] = ("strong", "mid", "light")
            config = LLMConfig(
                tiers={
                    t: ProviderEndpoint(
                        adapter="openai_compatible",
                        base_url="offline",
                        api_key_env="UNUSED",
                        model_id=f"fake-{t}",
                        input_usd_per_mtok=0,
                        output_usd_per_mtok=0,
                    )
                    for t in tiers
                },
                log_dir=str(log_dir),
                run_budget_usd=1e6,
                batch_budget_usd=1e6,
            )
        elif log_dir is not None:
            config = config.model_copy(update={"log_dir": str(log_dir)})
        super().__init__(config, batch=batch)
        self.calls: list[Request] = []
        self._callback = responses if callable(responses) else None
        self._queues = (
            {k: deque(v) for k, v in responses.items()} if isinstance(responses, Mapping) else {}
        )
        self._queue: deque[object] = (
            deque(responses) if isinstance(responses, Sequence) else deque()
        )

    def _send(self, endpoint: ProviderEndpoint, req: Request) -> Completion:
        # 离线桩没有 HTTP 载荷，仍按配置模拟保守预占。回调在锁外运行。
        audit: Attempt = self._local.audit
        size = len(req.user_prompt.encode()) + len(req.system_prompt.encode())
        audit.begin("offline", size, endpoint.max_tokens or DEFAULT_MAX_TOKENS)
        with self.batch.lock:
            self.calls.append(req)
            result: Any = self._callback
            if result is None:
                queue = self._queues.get((req.layer, req.prompt_version), self._queue)
                if not queue:
                    raise LookupError(f"缺少离线响应 {req.layer} {req.prompt_version}")
                result = queue.popleft()
        if callable(result):
            result = result(req)
        if isinstance(result, Exception):
            raise result
        return result if isinstance(result, Completion) else Completion(data=result)
