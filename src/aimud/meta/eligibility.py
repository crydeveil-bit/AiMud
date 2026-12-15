"""发行包可核验的多幕取证资格。只读已重放的轨迹，不从行动名称猜答案。"""

from aimud.contracts.enums import ScaleTier
from aimud.contracts.play import PlayPackage
from aimud.contracts.state import cur_act, seen_knowledge_set
from aimud.runtime.replay import Session


def incomplete_evidence(package: PlayPackage, session: Session) -> str:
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
                    f"猜中脱身 · 第 {session.idx.act_order[act] + 1} 幕提交前关键证据不全。"
                    "本局记录结局与消耗，不发通关收益，不登记首通、主线或档案。"
                )
            remaining.difference_update(due)
        before = turn.state
    return ""
