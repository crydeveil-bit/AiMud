"""G7 轻模型审校。代码确定场景范围、许可事实与问题引用，模型只审文本。"""

import json
from collections.abc import Sequence
from functools import lru_cache
from itertools import batched
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic.json_schema import SkipJsonSchema

from aimud.contracts import issues
from aimud.contracts.analysis import Analysis
from aimud.contracts.constants import ContractModel, NonNegInt
from aimud.contracts.effects import (
    AdvanceAct,
    EndScenario,
    EnterInterrupt,
    ExitInterrupt,
    GrantKnowledge,
    MoveTo,
)
from aimud.contracts.enums import Severity
from aimud.contracts.issues import Issue
from aimud.contracts.llm import LLMClient
from aimud.contracts.pipeline import SceneContract, content_digest
from aimud.contracts.scenario import Scenario, Scene, StableKey
from aimud.contracts.state import ScenarioIndex
from aimud.contracts.text import text_slot_id
from aimud.llm import load_prompt
from aimud.text_gates.dispatch import CallSite, at_call, ordered
from aimud.text_gates.guidance import slot_rules
from aimud.text_gates.interactions import MESSAGE_PREFIX, Passages, scene_passages
from aimud.text_gates.reading import Reading, reading_context
from aimud.validator.text_checks import _slots


class _Promise(ContractModel):
    source: Literal["first_visit", "revisit", "overlays", "outcomes", "events"]
    index: NonNegInt
    quote: Annotated[StableKey, Field(pattern=r"\S", max_length=32)]


class _InteractableReview(ContractModel):
    # 旧回复只有对象名。新请求的 JSON Schema 只允许带出处的引文。
    undeclared: list[_Promise] | SkipJsonSchema[list[Annotated[StableKey, Field(pattern=r"\S")]]]


def _interaction_schema(passages: Passages) -> type[_InteractableReview]:
    class InteractableReview(_InteractableReview):
        @field_validator("undeclared")
        @classmethod
        def _grounded(cls, rows: list[_Promise] | list[str]) -> list[_Promise] | list[str]:
            names = []
            for row in rows:
                if isinstance(row, str):
                    if len(row) <= 32 and any(
                        row in text for group in passages.values() for _, _, text in group
                    ):
                        names.append(row)
                    continue
                group = passages[row.source]
                if row.index >= len(group) or row.quote not in group[row.index][2]:
                    raise ValueError("引文必须来自指定正文及序号")
            if rows and isinstance(rows[0], str) and not names:
                raise ValueError("引文必须来自指定正文及序号")
            return names or rows

    return InteractableReview


def _interaction_issue(scene: Scene, passages: Passages, review: _InteractableReview) -> Issue:
    # 不写入模型自由意见。用正文切片位置区分不同槽位中出现的相同词句。
    refs = [scene.id]
    names: list[str] = []
    seen: set[str | _Promise] = set()
    for row in review.undeclared:
        if row in seen:
            continue
        seen.add(row)
        if isinstance(row, str):
            names.append(row)
            continue
        slot, i, text = passages[row.source][row.index]
        start = text.index(row.quote)
        refs.extend([slot, str(i), str(start), str(start + len(row.quote))])
        names.append(row.quote)
    return Issue(
        code=issues.M_UNDECLARED_INTERACTABLE,
        severity=Severity.error,
        layer="MODEL",
        refs=refs,
        message=MESSAGE_PREFIX + "、".join(dict.fromkeys(names)),
    )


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
    reading: Reading | None = None,
) -> list[Issue]:
    """按场景审交互承诺，再按 M2 取样的每个变体审语义剧透。"""
    if reading is None:
        reading = reading_context(sc, idx, analysis)
    result: list[Issue] = []
    samples = {(u.slot, u.variant_index): u.min_knowledge for u in analysis.text_usage}
    entities = {
        entity.id: {"name": entity.name, "aliases": entity.aliases} for entity in sc.truth.entities
    }
    whitelist = {c.scene: [entities[e] for e in c.interactables] for c in contracts}
    version, prompt = load_prompt("M12a", "interactables", 1)

    def interact(scene: Scene) -> list[Issue]:
        # M2 的可见标签包括灰项。结果索引与其来源行动的菜单变体关联，不暴露机关。
        menu: list[str] = []
        contexts: list[dict[str, object]] = []
        for action in scene.actions:
            labels = []
            for i, label in enumerate(action.label):
                if (text_slot_id("label", action.id), i) in samples:
                    labels.append(len(menu))
                    menu.append(label.text)
            for _, block in action.outcomes:
                context = {
                    "from_menu": labels,
                    "observation": any(isinstance(e, GrantKnowledge) for e in block.effects),
                    "leaves_scene": any(
                        isinstance(e, AdvanceAct | EndScenario | EnterInterrupt | ExitInterrupt)
                        or (isinstance(e, MoveTo) and e.scene != scene.id)
                        for e in block.effects
                    ),
                }
                contexts.extend([context] * len(block.text))

        passages = scene_passages(sc, scene)
        if reading:
            passages["events"] = [
                (e.id + "/text", i, v.text)
                for e in sc.events
                if e.id in reading.events.get(scene.id, [])
                for i, v in enumerate(e.text)
            ]
        payload = {
            **{key: [text for _, _, text in group] for key, group in passages.items()},
            "interactables": whitelist.get(scene.id, []),
            "menu": menu,
            "outcome_context": contexts,
        }
        if reading:
            payload["screens"] = reading.screens.get(scene.id, [])
            payload["setting"] = [c.summary for c in contracts if c.scene == scene.id]
        with at_call(CallSite(scene.id)):
            review = llm_client.generate_structured(
                _interaction_schema(passages),
                run_id=run_id,
                layer="G7",
                tier="light",
                system_prompt=prompt,
                user_prompt=json.dumps(payload, ensure_ascii=False),
                prompt_version=version,
                temperature=0.0,
            ).parsed
        return [_interaction_issue(scene, passages, review)] if review.undeclared else []

    for findings in ordered(sc.scenes, interact, workers):
        result.extend(findings)
    version, prompt = load_prompt("M12a", "spoiler", 1)
    locations: list[tuple[str, int]] = []
    groups: dict[tuple[str, ...], list[tuple[int, str]]] = {}
    reading_rules = slot_rules(sc, analysis, contracts)
    slots = list(_slots(sc, idx))
    originals = {(s.name, i): text for s in slots for i, text in enumerate(s.texts)}
    extras: dict[int, dict[str, object]] = {}
    for slot in slots:
        ending = slot.name.startswith("ED_")
        for index, text in enumerate(slot.texts):
            minimum = samples.get((slot.name, index))
            if minimum is None and slot.fixed_facts is None:
                continue
            key = (slot.name, index)
            allowed = frozenset(reading_rules[key]["allowed_facts"] or ())
            extra: dict[str, object] = {"slot": slot.name, "variant_index": index}
            if prior := reading.previous.get(key, []):
                extra["preceding_alternatives"] = [originals[k] for k in prior]
            if ending:
                extra["entrances"] = reading.entrances.get(slot.name.partition("/")[0], [])
            if slot.fixed_facts is not None:
                extra["allowed"] = [f.statement for f in sc.truth.facts if f.id in allowed]
            extras[len(locations)] = extra
            forbidden = (
                () if ending else tuple(f.statement for f in sc.truth.facts if f.id not in allowed)
            )
            groups.setdefault(forbidden, []).append((len(locations), text))
            locations.append((slot.name, index))

    type Batch = tuple[tuple[str, ...], tuple[tuple[int, str], ...]]

    def audit(grouped: Batch) -> list[int]:
        forbidden, chunk = grouped
        items = [{"id": i, "text": text, **extras.get(p, {})} for i, (p, text) in enumerate(chunk)]
        request: dict[str, object] = {"forbidden_facts": forbidden}
        if reading:
            request["sealed"] = [x.statement for x in sc.truth.laws] + [
                t.statement for t in sc.truth.twists
            ]
            if any("entrances" in i for i in items):
                request["ending_truth"] = [f.statement for f in sc.truth.facts]
        request["items"] = items
        keys = [locations[i] for i, _ in chunk]
        with at_call(CallSite("spoiler/" + content_digest(keys))):
            check = llm_client.generate_structured(
                _spoiler_schema(len(chunk)),
                run_id=run_id,
                layer="G7",
                tier="light",
                system_prompt=prompt,
                user_prompt=json.dumps(request, ensure_ascii=False),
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
