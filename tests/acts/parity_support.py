"""分幕对照用独立投影与按真实答案重放的见证。"""

from collections.abc import Sequence
from dataclasses import replace

from aimud.contracts.interpreter_api import Branch
from aimud.contracts.issues import TraceStep
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import (
    LogicalKey,
    ScenarioIndex,
    State,
    cur_act,
    is_fired,
    is_used,
    knowledge_mask,
    knowledge_set,
    logical_key,
)
from aimud.interpreter import initial_state, menu, successors


def walk(
    sc: Scenario, idx: ScenarioIndex, steps: Sequence[TraceStep], *, projection: bool
) -> list[Branch]:
    """轨迹必须由合法菜单选择和相应答案组成，不能在故障或终局之后继续。"""
    assert steps and steps[0].entry_context is not None
    s = initial_state(sc, idx, steps[0].entry_context)
    path = []
    for i, step in enumerate(steps):
        assert (step.entry_context is not None) == (i == 0)
        assert any(m.action == step.action and m.enabled for m in menu(sc, idx, s))
        (selected,) = [
            b
            for b in successors(sc, idx, s, step.action, _projection=projection)
            if b.trace == step.answers
        ]
        path.append(selected)
        if selected.result is None:
            assert selected.fault is not None and i == len(steps) - 1
        else:
            s = selected.result.state
    return path


class Projection:
    """仅使用剧本声明、公共状态访问器与索引，独立计算 §10 的 π。"""

    def __init__(self, sc: Scenario, idx: ScenarioIndex) -> None:
        self.idx = idx
        self.q = sc.qualities
        self.visible = {}
        self.owner = {a.id: scene.act for scene in sc.scenes for a in scene.actions}
        incoming = set()
        for act in sorted(sc.structure.acts, key=lambda a: a.order):
            own = {var for var, owner in idx.owner_act.items() if owner == act.id}
            self.visible[act.id] = own.union(incoming, idx.tiered_ids)
            incoming = set(act.interface_vars)

    def clip(self, s: State, mask: int) -> frozenset[str]:
        """取样幕由当时的状态决定。结果/事件用步前的幕，场景/结局用到达幕。"""
        return (
            knowledge_set(self.idx, replace(s, knowledge=mask)) & self.visible[cur_act(self.idx, s)]
        )

    def key(self, s: State) -> LogicalKey:
        idx, q = self.idx, self.q
        act = cur_act(idx, s)
        visible = self.visible[act]

        def reset(defs, values):
            return tuple(
                value if v.id in visible else v.initial
                for v, value in zip(defs, values, strict=True)
            )

        # 读位只用 C0 访问器，按公开索引位置构造当前幕的一次性记录。
        used = sum(
            1 << idx.pos(a)
            for a in idx.once_action_ids
            if self.owner[a] == act and is_used(idx, s, a)
        )
        fired = sum(
            1 << idx.pos(e)
            for e in idx.once_event_ids
            if idx.owner_act[e] == act and is_fired(idx, s, e)
        )
        return logical_key(
            replace(
                s,
                knowledge=knowledge_mask(idx, self.clip(s, s.knowledge)),
                progress=reset(q.progress, s.progress),
                items=reset(q.items, s.items),
                flags=reset(q.flags, s.flags),
                used=used,
                fired=fired,
                edge_prev=tuple(
                    idx.owner_act[e] == act and prev
                    for e, prev in zip(idx.edge_event_ids, s.edge_prev, strict=True)
                ),
            )
        )
