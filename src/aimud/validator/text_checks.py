"""C0-v2 §7 文本门禁。使用 M2 在真实图上按文本位、变体分别累计的知识交集。"""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

from aimud.contracts import issues
from aimud.contracts.analysis import Analysis
from aimud.contracts.enums import Severity
from aimud.contracts.issues import Issue
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import ScenarioIndex
from aimud.contracts.text import TextVariant, text_length, text_slot_id


@dataclass(frozen=True, slots=True)
class _Slot:
    name: str
    texts: tuple[str, ...]
    limit: int
    act: str | None = None  # None 为跨幕事件；结局不查词表
    fixed_facts: frozenset[str] | None = None  # 笔记、幕目标、档案，无图上取样


def _texts(variants: Sequence[TextVariant]) -> tuple[str, ...]:
    return tuple(v.text for v in variants)


def _slots(sc: Scenario, idx: ScenarioIndex) -> Iterator[_Slot]:
    for scene in sc.scenes:
        yield _Slot(
            text_slot_id("first_visit", scene.id), _texts(scene.text.first_visit), 220, scene.act
        )
        yield _Slot(text_slot_id("revisit", scene.id), _texts(scene.text.revisit), 80, scene.act)
        for a in scene.actions:
            yield _Slot(text_slot_id("label", a.id), _texts(a.label), 24, scene.act)
            for outcome, block in a.outcomes:
                yield _Slot(
                    text_slot_id("outcome", a.id, outcome), _texts(block.text), 120, scene.act
                )
    for e in sc.events:
        yield _Slot(text_slot_id("event", e.id), _texts(e.text), 100, idx.owner_act[e.id])
    for ov in sc.overlays:
        yield _Slot(text_slot_id("overlay", ov.id), (ov.text,), 80, idx.scene_act[ov.scene])
    for ending in sc.endings:
        yield _Slot(text_slot_id("ending", ending.id), _texts(ending.text), 600)
    for knowledge in sc.qualities.knowledge:
        yield _Slot(
            f"{knowledge.id}/journal",
            (knowledge.journal,),
            60,
            fixed_facts=frozenset(knowledge.fact_refs),
        )
    for act in sc.structure.acts:
        yield _Slot(f"{act.id}/goal_text", (act.goal_text,), 60, fixed_facts=frozenset())
    for entry in sc.codex_entries:
        allowed = frozenset(entry.fact_refs)
        yield _Slot(f"{entry.id}/title", (entry.title,), 20, fixed_facts=allowed)
        yield _Slot(f"{entry.id}/text", (entry.text,), 200, fixed_facts=allowed)


def _issue(code: str, message: str, *refs: str) -> Issue:
    return Issue(code=code, severity=Severity.error, message=message, refs=list(refs), layer="TEXT")


def _visible_knowledge(sc: Scenario, idx: ScenarioIndex) -> dict[str | None, set[str]]:
    visible: dict[str | None, set[str]] = {}
    incoming: set[str] = set()
    common = set(idx.knowledge_ids)
    for act in sorted(sc.structure.acts, key=lambda a: a.order):
        current = incoming | {k for k in idx.knowledge_ids if idx.owner_act[k] == act.id}
        visible[act.id] = current
        common.intersection_update(current)
        incoming = set(act.interface_vars).intersection(idx.knowledge_ids)
    # tier_cross 必须先交知识再取事实，不能由各幕不同的知识分别许可同一事实。
    visible[None] = common
    return visible


def _asymmetric(lengths: Sequence[int]) -> bool:
    return len(lengths) > 1 and 10 * max(lengths) > 13 * min(lengths)


def _candidate_checks(sc: Scenario, analysis: Analysis) -> Iterator[Issue]:
    labels = {a.id: a.label for scene in sc.scenes for a in scene.actions}
    pending: dict[str, frozenset[str]] = {}
    for cp in sc.structure.archetype_data.choice_points:
        actions = tuple(c.action for c in cp.candidates)
        # 若所有变体的极值都符合比例，无需遍历真实图。
        if _asymmetric([text_length(v.text) for a in actions for v in labels[a]]):
            pending[cp.id] = frozenset(actions)
    if not pending:
        return
    for key in analysis.keys():  # noqa: SIM118 - Analysis 只通过 keys() 暴露有序键
        menu = analysis.menu(key)
        for cp_id, group in tuple(pending.items()):
            candidates = [item for item in menu if item.action in group]
            lengths = [text_length(item.label) for item in candidates]
            if _asymmetric(lengths):
                yield _issue(
                    issues.E_CP_ASYMMETRIC,
                    f"同一菜单的候选字数不对称：{lengths}",
                    cp_id,
                    *(item.action for item in candidates),
                )
                del pending[cp_id]
        if not pending:
            break


def text_checks(
    sc: Scenario, idx: ScenarioIndex, analysis: Analysis, *, lengths_only: bool = False
) -> list[Issue]:
    """校验全部文本位；技术样板可以单独调用字数检查。"""
    errors: list[Issue] = []
    terms: dict[str, set[str]] = {}
    if not lengths_only:
        for fact in sc.truth.facts:
            for term in fact.spoiler_terms:
                if not term:
                    errors.append(_issue(issues.E_SPOILER_TERM, "剧透词不得为空", fact.id))
                else:
                    terms.setdefault(term, set()).add(fact.id)

    refs = {k.id: k.fact_refs for k in sc.qualities.knowledge}

    def facts(ks: Iterable[str]) -> frozenset[str]:
        return frozenset(f for k in ks for f in refs[k])

    visible = {act: facts(ks) for act, ks in _visible_knowledge(sc, idx).items()}
    samples = {} if lengths_only else {(u.slot, u.variant_index): u for u in analysis.text_usage}
    sampled_slots = {name for name, _ in samples}
    for slot in _slots(sc, idx):
        for i, value in enumerate(slot.texts):
            size = text_length(value)
            if size > slot.limit:
                errors.append(
                    _issue(
                        issues.E_TEXT_LENGTH,
                        f"文本 {size} 字，超过上限 {slot.limit} 字",
                        slot.name,
                        str(i),
                    )
                )
            if lengths_only:
                continue
            allowed = slot.fixed_facts
            if allowed is None:
                sample = samples.get((slot.name, i))
                if sample is None:
                    # C0 §11.4 只有全图未重入的场景才整段豁免 revisit。
                    if not (slot.name.endswith("/revisit") and slot.name not in sampled_slots):
                        errors.append(
                            _issue(
                                issues.E_TEXT_DEAD_VARIANT,
                                "真实图中未命中此变体",
                                slot.name,
                                str(i),
                            )
                        )
                    continue
                if slot.name.startswith("ED_"):
                    continue
                allowed = visible[slot.act] & facts(sample.min_knowledge)
            for term, owners in terms.items():
                if term in value and not owners <= allowed:
                    errors.append(
                        _issue(
                            issues.E_SPOILER_TERM,
                            f"未获准的剧透词 {term!r}",
                            slot.name,
                            str(i),
                            *sorted(owners - allowed),
                        )
                    )
    if not lengths_only:
        errors.extend(_candidate_checks(sc, analysis))
    errors.sort(key=lambda err: issues.CODE_PRIORITY["TEXT"].index(err.code))
    return errors
