"""G7 轻模型审校。代码确定场景范围、许可事实与问题引用，模型只审文本。"""

import json
from collections.abc import Iterable, Sequence
from functools import lru_cache
from itertools import batched
from typing import Annotated

from pydantic import Field

from aimud.contracts import issues
from aimud.contracts.analysis import Analysis
from aimud.contracts.constants import ContractModel, NonNegInt
from aimud.contracts.enums import Severity
from aimud.contracts.issues import Issue
from aimud.contracts.llm import LLMClient
from aimud.contracts.pipeline import SceneContract, content_digest
from aimud.contracts.scenario import Scenario, Scene, StableKey
from aimud.contracts.state import ScenarioIndex
from aimud.contracts.text import text_slot_id
from aimud.llm import load_prompt
from aimud.text_gates.dispatch import CallSite, at_call, ordered
from aimud.validator.text_checks import _slots, _visible_knowledge


class _InteractableReview(ContractModel):
    undeclared: list[Annotated[StableKey, Field(pattern=r"\S")]]


class _SpoilerReview(ContractModel):
    flagged: list[NonNegInt]


@lru_cache(maxsize=12)
def _spoiler_schema(size: int) -> type[_SpoilerReview]:
    class SpoilerReview(_SpoilerReview):
        flagged: list[Annotated[NonNegInt, Field(lt=size)]]

    return SpoilerReview


def run_model_gates(
    sc: Scenario,
    idx: ScenarioIndex,
    analysis: Analysis,
    *,
    contracts: Sequence[SceneContract],
    llm_client: LLMClient,
    run_id: str,
    workers: int = 1,
) -> list[Issue]:
    """按场景审交互承诺，再按 M2 取样的每个变体审语义剧透。"""
    result: list[Issue] = []
    samples = {(u.slot, u.variant_index): u.min_knowledge for u in analysis.text_usage}
    entities = {
        entity.id: {"name": entity.name, "aliases": entity.aliases} for entity in sc.truth.entities
    }
    whitelist = {c.scene: [entities[e] for e in c.interactables] for c in contracts}
    version, prompt = load_prompt("M12a", "interactables", 1)

    def interact(scene: Scene) -> list[Issue]:
        findings: list[Issue] = []
        # 只给当前场景的实际菜单文字。M2 的取样包括显示但不可选的灰色选项。
        menu = [
            label.text
            for action in scene.actions
            for i, label in enumerate(action.label)
            if (text_slot_id("label", action.id), i) in samples
        ]
        passages = {
            "first_visit": [v.text for v in scene.text.first_visit],
            "revisit": [v.text for v in scene.text.revisit],
            "overlays": [o.text for o in sc.overlays if o.scene == scene.id],
            "outcomes": [
                v.text for a in scene.actions for _, block in a.outcomes for v in block.text
            ],
        }
        prose = [text for group in passages.values() for text in group]
        payload = {
            **passages,
            "interactables": whitelist.get(scene.id, []),
            "menu": menu,
        }
        with at_call(CallSite(scene.id)):
            review = llm_client.generate_structured(
                _InteractableReview,
                run_id=run_id,
                layer="G7",
                tier="light",
                system_prompt=prompt,
                user_prompt=json.dumps(payload, ensure_ascii=False),
                prompt_version=version,
                temperature=0.0,
            ).parsed
        if review.undeclared:
            # 同一场景的门禁按 code + refs 去重，合并所有定位，绝不回显模型自造的描述。
            names = [
                name
                for name in dict.fromkeys(review.undeclared)
                if len(name) <= 32 and any(name in text for text in prose)
            ]
            findings.append(
                Issue(
                    code=issues.M_UNDECLARED_INTERACTABLE,
                    severity=Severity.error,
                    layer="MODEL",
                    refs=[scene.id],
                    message="文本暗示未声明的交互对象" + ("：" + "、".join(names) if names else ""),
                )
            )

        return findings

    for findings in ordered(sc.scenes, interact, workers):
        result.extend(findings)
    refs = {k.id: k.fact_refs for k in sc.qualities.knowledge}

    def facts(knowledge: Iterable[str]) -> frozenset[str]:
        return frozenset(fact for key in knowledge for fact in refs[key])

    # 与 M2 一致，跨档事件先交各幕可见知识，再映射到事实集合。
    visible = {act: facts(ks) for act, ks in _visible_knowledge(sc, idx).items()}
    version, prompt = load_prompt("M12a", "spoiler", 1)
    locations: list[tuple[str, int]] = []
    groups: dict[tuple[str, ...], list[tuple[int, str]]] = {}
    for slot in _slots(sc, idx):
        if slot.fixed_facts is not None or slot.name.startswith("ED_"):
            continue
        for index, text in enumerate(slot.texts):
            minimum = samples.get((slot.name, index))
            if minimum is None:
                continue
            allowed = visible[slot.act] & facts(minimum)
            forbidden = tuple(f.statement for f in sc.truth.facts if f.id not in allowed)
            if not forbidden:
                continue
            groups.setdefault(forbidden, []).append((len(locations), text))
            locations.append((slot.name, index))

    type Batch = tuple[tuple[str, ...], tuple[tuple[int, str], ...]]

    def audit(grouped: Batch) -> list[int]:
        forbidden, chunk = grouped
        items = [{"id": i, "text": text} for i, (_, text) in enumerate(chunk)]
        keys = [locations[i] for i, _ in chunk]
        with at_call(CallSite("spoiler/" + content_digest(keys))):
            check = llm_client.generate_structured(
                _spoiler_schema(len(chunk)),
                run_id=run_id,
                layer="G7",
                tier="light",
                system_prompt=prompt,
                user_prompt=json.dumps(
                    {"items": items, "forbidden_facts": forbidden}, ensure_ascii=False
                ),
                prompt_version=version,
                temperature=0.0,
            ).parsed
        return [chunk[i][0] for i in check.flagged]

    jobs = [(fs, chunk) for fs, texts in groups.items() for chunk in batched(texts, 12)]
    flagged = {p for found in ordered(jobs, audit, workers) for p in found}
    for position in sorted(flagged):
        name, index = locations[position]
        result.append(
            Issue(
                code=issues.M_SEMANTIC_SPOILER,
                severity=Severity.error,
                layer="MODEL",
                refs=[name, str(index)],
                message="文本可能泄露当前尚未许可的事实。",
            )
        )
    return result
