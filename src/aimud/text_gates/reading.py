"""玩家阅读顺序的证据。按真实可达状态归并菜单，拒绝跨时间或入口拼接。"""

from collections import defaultdict
from dataclasses import dataclass, field
from itertools import pairwise

from aimud.contracts.analysis import Analysis
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import ScenarioIndex, completed_ticks
from aimud.interpreter import active_overlays, render_turn, select_variant, step
from aimud.text_gates.witness import _TraceOracle

type Slot = tuple[str, int]


@dataclass
class Reading:
    # 每个屏幕的菜单编号指向交互审校原有的 menu 数组。不可选按钮单列。
    screens: dict[str, list[dict[str, object]]] = field(default_factory=lambda: defaultdict(list))
    events: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    previous: dict[Slot, list[Slot]] = field(default_factory=lambda: defaultdict(list))
    entrances: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))


def reading_context(sc: Scenario, idx: ScenarioIndex, analysis: Analysis) -> Reading:
    result = Reading()
    visible = {(u.slot, u.variant_index) for u in analysis.text_usage}
    scenes = {s.id: s for s in sc.scenes}
    actions = {a.id: a for s in sc.scenes for a in s.actions}
    menus = {
        s.id: {
            key: i
            for i, key in enumerate(
                (a.id, n)
                for a in s.actions
                for n in range(len(a.label))
                if (a.id + "/label", n) in visible
            )
        }
        for s in sc.scenes
    }
    clocks = {e.id for e in sc.events if e.kind == "tick"}
    conditional_endings = {e.id for e in sc.endings if len(e.text) > 1}
    conditional_events = {e.id for e in sc.events if len(e.text) > 1}
    conditional_actions = {
        a.id for a in actions.values() if any(len(b.text) > 1 for _, b in a.outcomes)
    }
    # 同一个动作可能有若干实际后继。只重放每种可见转场的一条真实见证，
    # 不把互斥时态、其他入口的标签或未发生的事件并入同一段。
    sampled: set[tuple[object, ...]] = set()
    seen: set[tuple[object, ...]] = set()
    for k in analysis.keys():  # noqa: SIM118
        s = analysis.state(k)
        if s.ended:
            continue
        room = scenes[s.scene]
        labels = {
            m.action: select_variant(sc, idx, s, actions[m.action].label) for m in analysis.menu(k)
        }
        enabled = tuple(
            (menus[s.scene][m.action, labels[m.action]], m.enabled) for m in analysis.menu(k)
        )
        first = select_variant(sc, idx, s, room.text.first_visit)
        again = select_variant(sc, idx, s, room.text.revisit)
        overlays = tuple(active_overlays(sc, idx, s))
        signature = (s.scene, first, again, overlays, enabled)
        if signature not in seen:
            seen.add(signature)
            result.screens[s.scene].append(
                dict(
                    first=first,
                    revisit=again,
                    overlays=[
                        i
                        for i, o in enumerate([v for v in sc.overlays if v.scene == s.scene])
                        if o.id in overlays
                    ],
                    enabled=[i for i, on in enabled if on],
                    disabled=[i for i, on in enabled if not on],
                )
            )
        for edge in analysis.edges(k):
            if edge.fault or edge.target is None:
                continue
            for eid in edge.events_fired:
                if eid not in result.events[s.scene]:
                    result.events[s.scene].append(eid)
            target = analysis.state(edge.target)
            if edge.ended:
                source = edge.terminated_by or edge.action
                if source in clocks:
                    source = idx.scene_act[s.scene] + " 时钟事件 " + source
                if source not in result.entrances[edge.ended]:
                    result.entrances[edge.ended].append(source)
            if not edge.events_fired and not edge.ended and target.scene == s.scene:
                continue
            sig = (
                edge.action,
                edge.outcome,
                edge.events_fired,
                target.scene,
                edge.ended,
                bool(s.visited & (1 << idx.pos(target.scene))),
                completed_ticks(idx, s),
            )
            # 同一时段、动作和去处也可能因知识等条件而有不同的终止前文。
            # 这种边逐条按真实轨迹重放，最后按相邻文本位对去重。
            if sig in sampled and not (
                edge.ended in conditional_endings
                or edge.action in conditional_actions
                or not conditional_events.isdisjoint(edge.events_fired)
            ):
                continue
            sampled.add(sig)
            turn = step(sc, idx, s, edge.action, _TraceOracle(edge.trace))
            refs = render_turn(sc, idx, s, turn)
            for a, b in pairwise(refs):
                before = (a.slot, a.variant_index)
                after = (b.slot, b.variant_index)
                if before not in result.previous[after]:
                    result.previous[after].append(before)
    return result
