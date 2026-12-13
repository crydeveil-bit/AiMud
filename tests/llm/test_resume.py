from pathlib import Path

import pytest

from aimud.contracts.llm import BudgetLimitExceeded
from aimud.contracts.pipeline import ContentPrefs
from aimud.llm import Completion, FakeLLMClient


def test_restore_run_cost(tmp_path: Path):
    first = FakeLLMClient([Completion(data={}, cost_usd=1.25)], log_dir=tmp_path)

    def call(client):
        return client.generate_structured(
            ContentPrefs,
            run_id="a",
            layer="G1",
            tier="strong",
            system_prompt="",
            user_prompt="",
            prompt_version="G1/truth.v1",
        )

    call(first)
    second = FakeLLMClient([], config=first.config.model_copy(update={"run_budget_usd": 1.25}))
    second.restore_run("a")
    second.restore_run("a")
    assert second.batch.total_usd == 1.25
    assert second.logs == first.logs
    with pytest.raises(BudgetLimitExceeded):
        call(second)
    assert not second.calls
