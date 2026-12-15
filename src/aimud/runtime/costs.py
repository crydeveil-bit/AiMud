"""发行菜单的成本预览和回执。仅公开消耗，不公开候选正误或结局后果。"""

from collections import Counter

from aimud.contracts.config import MEDIUM_SCALE
from aimud.contracts.effects import EnterInterrupt, ExitInterrupt, GrantKnowledge, MoveTo, TakeItem
from aimud.contracts.enums import Outcome
from aimud.contracts.interpreter_api import StepResult
from aimud.contracts.meta import Catalog, Loadout
from aimud.contracts.oracle import (
    ActorProfile,
    CheckQuery,
    ChoiceTrace,
    CostQuery,
    DispositionQuery,
)
from aimud.contracts.scenario import PlayAction
from aimud.contracts.state import State, get_tier, is_hook_spent, seen_knowledge_set
from aimud.interpreter import step, successors
from aimud.oracle import ReferenceOracle
from aimud.runtime.replay import Session


def spent_reservations(session: Session, state: State) -> set[str]:
    """同一实例匹配多个钩子时最多花一次预留。"""
    return {
        session.save.hook_instance[h.id]
        for h in session.idx.scenario.structure.entry_hooks
        if h.id in session.save.hook_instance
        and h.consume_on_use
        and is_hook_spent(session.idx, state, h.id)
    }


def remaining_uses(session: Session) -> dict[str, int]:
    """与结算共用同一份余额，包含尚未花掉的预留。"""
    save = session.save
    spent = spent_reservations(session, session.state)
    return {
        item.instance_id: left + int(reserve and item.instance_id not in spent)
        for item, left, reserve in zip(save.carried, save.numeric_state, save.reserved, strict=True)
        if left is not None
    }


class _Probe(ReferenceOracle):
    """穷举叶没有数值道具扣次。只在副本上用 M13 记账，始终按该叶作答。"""

    def __init__(self, session: Session, trace: ChoiceTrace, catalog: Catalog) -> None:
        save = session.save
        profile = Loadout.from_profile(save.profile_at_entry)
        # 只复制数值层尚可用的次数，不把钩子的预留再交给 M13。
        carried = tuple(
            item.model_copy(update={"uses_left": left})
            for item, left in zip(save.carried, save.numeric_state, strict=True)
            if left != 0
        )
        actor = ActorProfile(
            profile.proficiency, carried, (0,) * len(carried), profile.erosion_band
        )
        super().__init__(0, actor, catalog)
        self.answers = iter(answer for _, answer in trace)

    def check(self, q: CheckQuery) -> Outcome:
        super().check(q)
        answer = next(self.answers)
        assert isinstance(answer, Outcome)
        return answer

    def cost(self, q: CostQuery) -> int:
        super().cost(q)
        return int(next(self.answers))

    def disposition(self, q: DispositionQuery) -> int:
        super().disposition(q)
        return int(next(self.answers))


def _charges(session: Session, action: PlayAction, before: State, turn: StepResult) -> Counter[str]:
    """按实际执行的效果数局内扣除，避免换幕投影清空或同一步补发制造假差额。"""
    idx, after, log = session.idx, turn.state, turn.log
    sc = idx.scenario
    counts: Counter[str] = Counter()
    for key in sorted(spent_reservations(session, after) - spent_reservations(session, before)):
        counts[key] += 1
    for modifier in log.modifiers_applied:
        if modifier.uses_left_after is not None:
            counts[modifier.instance_id] += 1
    local: Counter[str] = Counter()
    blocks = [dict(action.outcomes)[log.outcome].effects]
    events = {e.id: e for e in sc.events}
    blocks.extend(events[e].effects for e in log.events_fired)
    for effects in blocks:
        for effect in effects:
            if isinstance(effect, TakeItem):
                local[effect.var] += effect.count
    # 实例 ID 由存档提供，和局内 ID、显示名必须分开命名。
    result = Counter({"carry:" + key: n for key, n in counts.items()})
    result.update({"local:" + key: n for key, n in local.items()})
    result["erosion"] = sum(
        max(0, get_tier(idx, after, v.id) - get_tier(idx, before, v.id))
        for v in sc.qualities.tiered
        if v.meta_binding == "erosion"
    )
    return result


def _describe(
    session: Session,
    action: PlayAction,
    catalog: Catalog,
    paths: list[Counter[str]],
    *,
    receipt: bool,
) -> str:
    parts = [f"耗时 {action.time_cost} 步"]
    if not receipt:
        moves = [
            any(isinstance(e, MoveTo | EnterInterrupt | ExitInterrupt) for e in b.effects)
            for _, b in action.outcomes
        ]
        if any(moves):
            parts.append("将换场" if all(moves) else "可能换场")
        if (
            action.time_cost
            and action.check is None
            and all(not b.effects for _, b in action.outcomes)
        ):
            parts.append("等待")
        notes = [
            e.k for _, b in action.outcomes for e in b.effects if isinstance(e, GrantKnowledge)
        ]
        if notes and set(notes) <= seen_knowledge_set(session.idx, session.state):
            parts.append("复查已有笔记")

    def add(key: str, name: str, unit: str, suffix: str = "") -> None:
        amounts = [path[key] for path in paths]
        lo, hi = min(amounts), max(amounts)
        if hi:
            prefix = "" if lo else "可能"
            amount = str(hi) if lo == hi else f"{lo}–{hi}"
            parts.append(f"{prefix}{name} {amount} {unit}{suffix}")

    left = remaining_uses(session)
    for item in session.save.carried:
        key = item.instance_id
        if key in left:
            suffix = f"（余 {left[key]} 次）" if receipt else ""
            add("carry:" + key, f"消耗跨局道具「{catalog.lookup(item.item).name}」", "次", suffix)
    for var in session.idx.scenario.qualities.items:
        add("local:" + var.id, f"消耗副本物品「{var.name}」", "件")
    add("erosion", "侵蚀增加", "档")
    return " · ".join(parts)


def preview(session: Session, action: PlayAction, catalog: Catalog) -> str:
    """穷举本步实际可达分支，含触发事件。绝不推进本局随机流或影响存档。"""
    idx, before = session.idx, session.state
    sc = idx.scenario
    paths = []
    for branch in successors(
        sc, idx, before, action.id, branch_limit=MEDIUM_SCALE.max_step_branches
    ):
        if branch.fault:
            raise branch.fault
        turn = branch.result
        assert turn is not None
        if branch.trace and any(session.save.numeric_state):
            turn = step(sc, idx, before, action.id, _Probe(session, branch.trace, catalog))
        paths.append(_charges(session, action, before, turn))
    return _describe(session, action, catalog, paths, receipt=False)


def receipt(session: Session, action: PlayAction, catalog: Catalog) -> str:
    before = session.steps[-2].state if len(session.steps) > 1 else session.initial
    costs = _charges(session, action, before, session.steps[-1])
    return _describe(session, action, catalog, [costs], receipt=True)
