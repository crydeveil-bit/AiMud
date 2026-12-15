"""结算承诺 v1。只有发行端读冻结源，验收端只接触发行包与可信重放。"""

import hmac
from collections.abc import Iterable, Sequence
from typing import Annotated, Literal

import rfc8785
from pydantic import Field

from aimud.contracts import issues
from aimud.contracts.archetypes.investigation import ChoicePoint, InvestigationData
from aimud.contracts.constants import ContractModel
from aimud.contracts.freeze import ScenarioLoadError
from aimud.contracts.meta import Digest
from aimud.contracts.scenario import Scenario


class SupportError(ValueError):
    def __init__(self, code: str, reason: str, item: str):
        self.code, self.reason, self.item = code, reason, item
        super().__init__(reason)


type _Family = tuple[frozenset[str], ...]


def _minimal(options: Iterable[frozenset[str]]) -> _Family:
    # 先比较短证明，避免将另一条独立证明算入本条消融。
    kept: list[frozenset[str]] = []
    for item in sorted(set(options), key=lambda keys: (len(keys), sorted(keys))):
        if not any(prior <= item for prior in kept):
            kept.append(item)
    return tuple(kept)


def minimal_supports(data: InvestigationData, cp: ChoicePoint) -> _Family:
    """组内和 infer_from 取与，各组之间取或。逐次合取后即去掉真超集。"""
    definitions = {c.id: c.support_sets for c in data.conclusions}
    memo: dict[str, _Family] = {}
    visiting: set[str] = set()

    def conjunct(items: Sequence[str]) -> _Family:
        paths: _Family = (frozenset(),)
        for item in items:
            if item.startswith("KN_"):
                choices: _Family = (frozenset([item]),)
            else:
                if item in visiting:
                    raise SupportError(issues.E_CONCLUSION_CYCLE, "结论依赖成环", item)
                if item not in definitions:
                    raise SupportError(issues.E_REF_MISSING, "结论不存在", item)
                if item not in memo:
                    visiting.add(item)
                    memo[item] = _minimal(
                        path for group in definitions[item] for path in conjunct(group)
                    )
                    visiting.remove(item)
                choices = memo[item]
            paths = _minimal(a | b for a in paths for b in choices)
        return paths

    return conjunct(cp.infer_from)


class QuestionSeal(ContractModel):
    stage: Literal["mid", "final"]
    members: tuple[Digest, ...] = Field(min_length=3)
    answer: Digest
    groups: tuple[Annotated[tuple[Digest, ...], Field(min_length=1)], ...] = Field(min_length=1)


class SettlementSeal(ContractModel):
    version: Literal["v1"]
    questions: tuple[QuestionSeal, ...] = Field(min_length=1)
    mac: Digest


def package_key(secret: bytes | None, base_digest: str) -> bytes:
    """只在可信端派生。公开盐或摘要自身无法保护三选一的小字典。"""
    if not isinstance(secret, bytes) or len(secret) != 32:
        raise ScenarioLoadError(issues.E_VERSION_LOCK, "需要匹配的 32 字节结算密钥")
    return hmac.digest(secret, b"aimud/settlement/v1\0" + bytes.fromhex(base_digest), "sha256")


def tag(key: bytes, index: int, purpose: str, value: str) -> str:
    # 候选归属、正误、原件各自独立。不能通过找成员数组中相等的摘要得到答案位置。
    return hmac.digest(key, rfc8785.dumps([index, purpose, value]), "sha256").hex()


def signature(key: bytes, questions: Sequence[QuestionSeal]) -> str:
    body = rfc8785.dumps([q.model_dump(mode="json") for q in questions])
    return hmac.digest(key, b"manifest\0" + body, "sha256").hex()


def seal(sc: Scenario, key: bytes) -> SettlementSeal:
    data = sc.structure.archetype_data
    knowledge = {k.id: k.summary_of for k in sc.qualities.knowledge}
    scenes = {s.id: {a.id for a in s.actions} for s in sc.scenes}
    assigned: set[str] = set()
    questions = []
    if not any(cp.stage == "final" for cp in data.choice_points):
        raise ScenarioLoadError(issues.E_CP_FINAL_BYPASS, "缺少终题")
    for i, cp in enumerate(data.choice_points):
        actions = {c.action for c in cp.candidates}
        answers = [c.action for c in cp.candidates if c.is_correct]
        if (
            len(answers) != 1
            or len(actions) != len(cp.candidates)
            or len(actions) < 3
            or actions & assigned
            or not actions <= scenes.get(cp.scene, set())
        ):
            raise ScenarioLoadError(issues.E_CP_CANDIDATES, "候选归属或答案不唯一")
        assigned.update(actions)
        try:
            supports = minimal_supports(data, cp)
        except SupportError as exc:
            raise ScenarioLoadError(exc.code, exc.reason) from exc
        # §3.8 保留摘要及其全部原件。合取仅在本组内展开，再去掉真超集。
        expanded = []
        for group in supports:
            if not group <= knowledge.keys():
                raise ScenarioLoadError(issues.E_REF_MISSING, "证明引用未知知识")
            materials = {m for k in group for m in knowledge[k]}
            if any(m not in knowledge or knowledge[m] for m in materials):
                raise ScenarioLoadError(issues.E_SUMMARY_DEF, "摘要材料须为原件")
            expanded.append(group | materials)
        questions.append(
            QuestionSeal(
                stage=cp.stage,
                members=tuple(sorted(tag(key, i, "member", a) for a in actions)),
                answer=tag(key, i, "answer", answers[0]),
                groups=tuple(
                    tuple(sorted(tag(key, i, f"group/{j}", k) for k in group))
                    for j, group in enumerate(_minimal(expanded))
                ),
            )
        )
    return SettlementSeal(version="v1", questions=tuple(questions), mac=signature(key, questions))
