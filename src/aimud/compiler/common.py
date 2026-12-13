"""生成层统一的版本标识、结构化调用和检查点封装。"""

import json
from typing import Any

from pydantic import BaseModel
from pydantic_core import to_jsonable_python

from aimud.contracts.enums import Severity
from aimud.contracts.issues import CODE_PRIORITY, Issue
from aimud.contracts.llm import LLMClient, LLMResponse, ModelTier
from aimud.contracts.pipeline import Layer, LayerEnvelope, content_digest
from aimud.llm import load_prompt
from aimud.seeder.sampler import LOGICAL_EPOCH


class GateError(ValueError):
    def __init__(self, code: str, message: str, *refs: str):
        self.code = code
        layer = next((k for k, v in CODE_PRIORITY.items() if code in v), "V3")
        self.issues = [
            Issue.model_validate(
                dict(code=code, severity=Severity.error, layer=layer, message=message, refs=refs)
            )
        ]
        super().__init__(f"{code} {message} {' '.join(refs)}")

    @classmethod
    def from_issues(cls, problems: list[Issue]) -> "GateError":
        first = problems[0]
        result = cls(first.code, first.message, *first.refs)
        result.issues = problems
        return result


def invoke[T: BaseModel](
    schema: type[T],
    layer: Layer,
    tier: ModelTier,
    name: str,
    payload: object,
    *,
    llm_client: LLMClient,
    run_id: str,
    feedback: str = "",
) -> LLMResponse[T]:
    version, prompt = load_prompt(layer, name, 1)
    data = to_jsonable_python(payload, by_alias=True)
    if feedback:
        data = {**data, "feedback": feedback}
    return llm_client.generate_structured(
        schema,
        run_id=run_id,
        layer=layer,
        tier=tier,
        system_prompt=prompt,
        user_prompt=json.dumps(data, ensure_ascii=False, separators=(",", ":")),
        prompt_version=version,
    )


def envelope[T](
    layer: Layer, content: T, parents: list[str], response: LLMResponse[Any] | None = None
) -> LayerEnvelope[T]:
    return LayerEnvelope[T](
        layer=layer,
        content=content,
        parents=parents,
        content_hash=content_digest(content),
        prompt_version=response.prompt_version if response else None,
        model_id=response.model_id if response else None,
        created_at=response.logs[-1].timestamp if response and response.logs else LOGICAL_EPOCH,
    )
