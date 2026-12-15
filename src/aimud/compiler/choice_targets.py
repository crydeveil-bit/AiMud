"""只读的创作标的。绑定来自 G5.5 的 action → value，不读答案、后果或行动名。"""

import re
from collections.abc import Sequence

from aimud.compiler.planner.intent import Intent, IntentError, Question
from aimud.contracts import issues
from aimud.contracts.pipeline import StructuralScenario
from aimud.text_gates.code_gates import FORBIDDEN_TERMS

type ChoiceTargets = dict[str, dict[str, str]]  # CP → action → 中性标的

# 旧稿没有专门的标的字段。只认多条独立观察逐项明写且一致的序号，绝不从左右特征猜位置。
_ORDINAL = re.compile(r"第([一二三四五六七八九]|[1-9])([张幅只扇个件枚把本封条盏位间号排列格段组])")


def _ordinals(q: Question) -> dict[str, str]:
    values = [c.value for c in q.candidates]
    # 人名或地点等已通过 values 直接绑定。短词也可能是泄题特征，不能强制照抄。
    if len({o.knowledge for o in q.observations}) < 2:
        return {}
    result: dict[str, str] = {}
    for obs in q.observations:
        for value in values:
            cell = obs.cells.get(value)
            if not cell or not (m := _ORDINAL.match(cell.reason)):
                return {}
            subject = m[0]
            if (
                subject not in obs.claim
                or _ORDINAL.search(cell.reason, m.end())
                or (_ORDINAL.match(value) and not value.startswith(subject))
                or result.setdefault(value, subject) != subject
            ):
                return {}
    # 单一量词、完整且一一对应的同一序列。
    units = {s[-1] for s in result.values()}
    digits = {s[1] for s in result.values()}
    if (
        len(units) != 1
        or len(digits) != len(values)
        or not any(
            digits == set(series[: len(values)]) for series in ("一二三四五六七八九", "123456789")
        )
    ):
        return {}
    return result


def named_frame(q: Question) -> tuple[str, str] | None:
    """命题必须能分解为同一个动作框架和互不包含的显示名。"""
    frames = set()
    for c in q.candidates:
        before, name, after = c.proposition.partition(c.value)
        if (
            not name
            or name in after
            or any(other.value in c.proposition for other in q.candidates if other != c)
        ):
            return None
        frames.add((before, after))
    return next(iter(frames)) if len(frames) == 1 else None


def _subjects(q: Question) -> dict[str, str]:
    # 旧稿曾把“纸左镜右”等判别特征直接放进 value，此时只信多列证据一致的序号。
    if not _declared(q) and any(
        _ORDINAL.match(cell.reason) for o in q.observations for cell in o.cells.values()
    ):
        return _ordinals(q)
    if named_frame(q) is not None:
        return {c.value: c.value for c in q.candidates}
    return {}


def _declared(q: Question) -> bool:
    return any(o.criterion or any(c.detail for c in o.cells.values()) for o in q.observations)


def resolve_targets(
    draft: StructuralScenario, intent: Intent, content_prefs: Sequence[str] = ()
) -> ChoiceTargets:
    # 标的不能强迫任一变体写出禁词。
    banned = [
        *FORBIDDEN_TERMS,
        *content_prefs,
        *(t for f in draft.truth.facts for t in f.spoiler_terms),
    ]
    by_id = {q.id: q for q in intent.questions}
    targets: ChoiceTargets = {}
    for cp in draft.structure.archetype_data.choice_points:
        q = by_id.get(cp.id)
        if not q:
            continue
        subjects = _subjects(q)
        if (
            subjects.keys() != {c.value for c in cp.candidates}
            or len({c.action for c in cp.candidates}) != len(subjects)
            or any(t in v for v in subjects.values() for t in banned if t.strip())
        ):
            if _declared(q):
                raise IntentError(
                    issues.E_CP_CANDIDATES,
                    "每个候选须绑定不同且可展示的中性 value，命题保持同一动作框架",
                    cp.id,
                )
            continue
        targets[cp.id] = {c.action: subjects[c.value] for c in cp.candidates}
    return targets
