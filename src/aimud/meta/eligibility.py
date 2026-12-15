"""发行包可核验的多幕取证资格。只读已重放的轨迹，不从行动名称猜答案。"""

import hmac
from dataclasses import dataclass

from aimud.contracts.commitments import tag
from aimud.contracts.enums import ScaleTier
from aimud.contracts.meta import ClearTier
from aimud.contracts.play import PlayPackage, verify_settlement
from aimud.contracts.state import cur_act, seen_knowledge_set
from aimud.runtime.replay import Session

LEGACY_GUESS = "猜中脱身 · "


def _legacy_gap(package: PlayPackage, session: Session) -> str:
    """换幕和终局之前须取得该幕关键原件，摘要、同一步新授或后补均不算。

    发行包没有候选正误和替代证据组。这里核验发布的关键原件集合，
    不推断各题是否答对。单幕与分幕技术夹具保留 §8.4 的记忆通关规则。
    """
    sc = package.play
    if sc.meta.scale != ScaleTier.medium:
        return ""
    keys = session.idx.owner_act
    remaining = set(package.key_knowledge_ids)
    before = session.initial
    for turn in session.steps:
        if turn.log.act_advanced or turn.log.ended:
            act = cur_act(session.idx, before)
            due = {k for k in remaining if keys[k] == act or turn.log.ended}
            if not due.issubset(seen_knowledge_set(session.idx, before)):
                return (
                    f"{LEGACY_GUESS}第 {session.idx.act_order[act] + 1} 幕提交前关键证据不全。"
                    "本局记录结局与消耗，不发通关收益，不登记首通、主线或档案。"
                )
            remaining.difference_update(due)
        before = turn.state
    return ""


@dataclass(frozen=True, slots=True)
class Qualification:
    tier: ClearTier | None = None
    reason: str = ""


def qualify(
    package: PlayPackage, session: Session, *, settlement_key: bytes | None = None
) -> Qualification:
    """仅对真结局调用。以真实候选提交为界，绝不从到达哪一幕或行动名推断正误。"""
    seal = package.settlement
    if seal is None:
        if settlement_key is not None:
            verify_settlement(package, settlement_key)
        gap = _legacy_gap(package, session)
        return Qualification("guess", gap) if gap else Qualification()
    key = verify_settlement(package, settlement_key)
    submitted: set[int] = set()
    recovered = False
    before = session.initial

    def missing(detail: str) -> Qualification:
        return Qualification(
            "guess",
            f"三档 · 缺证硬蒙 · {detail}。本局只记录经历和实际消耗，"
            "不发积分或实物，不登记首通、主线或档案。",
        )

    for step in session.steps:
        action = step.log.action
        for i, question in enumerate(seal.questions):
            if tag(key, i, "member", action) not in question.members:
                continue
            if i in submitted:
                return missing("重复提交抉择，无法核实完整推理")
            submitted.add(i)
            known = seen_knowledge_set(session.idx, before)
            if not any(
                set(group) <= {tag(key, i, f"group/{j}", k) for k in known}
                for j, group in enumerate(question.groups)
            ):
                act = session.idx.act_order[cur_act(session.idx, before)] + 1
                return missing(f"第 {act} 幕提交前未集齐任一组有效证据")
            if not hmac.compare_digest(tag(key, i, "answer", action), question.answer):
                if question.stage == "final":
                    return missing("终题没有正确作答")
                recovered = True
            break
        before = step.state
    if len(submitted) != len(seal.questions):
        return missing("有抉择未提交")
    if recovered:
        return Qualification(
            "recovered",
            "二档 · 足证带错补救通关 · 中题存在误选，按本轮积分的 50% 结算。"
            "已登记结局图鉴，首通、主线与核心档案需要全题正确。",
        )
    return Qualification(
        "perfect", "一档 · 足证完美通关 · 全题证据充分且作答正确，按正常规则计分。"
    )
