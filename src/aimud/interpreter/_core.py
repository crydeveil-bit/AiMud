"""解释器核心：initial_state / menu / step / successors / eval_condition（C0 9、11、11.1）。

唯一语义：step 是状态推进的唯一实现；successors 通过反复调用 step（配合穷举预言机）得到。
"""

from __future__ import annotations

from collections import deque

from aimud.contracts.conditions import Condition
from aimud.contracts.constants import MAX_CASCADE_DEPTH, MAX_TIER_STEP
from aimud.contracts.enums import Direction, Outcome
from aimud.contracts.interpreter_api import (
    Branch,
    IllegalAction,
    MenuItem,
    ScenarioFault,
    StepLog,
    StepResult,
)
from aimud.contracts.issues import (
    F_ACT_BACKWARD,
    F_CASCADE_DEPTH,
    F_FLAG_IRREVERSIBLE,
    F_ITEM_RANGE,
    F_MOVE_TO_INTERRUPT,
    F_NESTED_INTERRUPT,
    F_NOT_IN_INTERRUPT,
    F_NOT_INTERRUPT,
    F_ORACLE_CONTRACT,
    F_PROGRESS_RANGE,
)
from aimud.contracts.oracle import (
    ActorState,
    CheckQuery,
    CostQuery,
    DispositionQuery,
    Oracle,
    OracleAnswer,
)
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import ScenarioIndex, State
from aimud.contracts.text import TextRef

from ._compiled import (
    OP_ADD_PROGRESS,
    OP_END,
    OP_ENTER,
    OP_EXIT,
    OP_GIVE,
    OP_GRANT,
    OP_MOVE_TO,
    OP_SET_FLAG,
    OP_SET_PROGRESS,
    OP_TAKE,
    CAction,
    CEffect,
    CEvent,
    CompiledScenario,
    CTag,
    compile_scenario,
    select_compiled,
)

_NESTED_HINT = "把后一个打断改为在打断结束后由条件事件触发，或合并两个打断。"


class _Work:
    """单步内部的可变工作副本（C0 9.1）；只在返回时构造冻结的 State。"""

    __slots__ = (
        "edge_prev",
        "ended",
        "fired",
        "flags",
        "items",
        "knowledge",
        "progress",
        "return_scene",
        "scene",
        "step",
        "tiers",
        "used",
    )

    def __init__(self, s: State) -> None:
        self.scene: str = s.scene
        self.return_scene: str | None = s.return_scene
        self.step: int = s.step
        self.knowledge: int = s.knowledge
        self.progress: list[int] = list(s.progress)
        self.items: list[int] = list(s.items)
        self.flags: list[bool] = list(s.flags)
        self.tiers: list[int] = list(s.tiers)
        self.used: int = s.used
        self.fired: int = s.fired
        self.edge_prev: list[bool] = list(s.edge_prev)
        self.ended: str | None = s.ended


# ------------------------------------------------------------------ 初始状态与菜单


def initial_state(sc: Scenario, idx: ScenarioIndex) -> State:
    """C0 9.2。"""
    cs = compile_scenario(sc, idx)
    q = sc.qualities
    base = State(
        scene=sc.structure.start_scene,
        return_scene=None,
        step=0,
        knowledge=0,
        progress=tuple(p.initial for p in q.progress),
        items=tuple(i.initial for i in q.items),
        flags=tuple(f.initial for f in q.flags),
        tiers=tuple(t.initial for t in q.tiered),
        used=0,
        fired=0,
        edge_prev=tuple(False for _ in idx.edge_event_ids),
        ended=None,
        visited=1 << idx.pos(sc.structure.start_scene),
    )
    # C0 9.2：edge_prev[e] = 在初始状态上求值 e.when；不执行任何事件
    edge_prev: list[bool] = []
    for ce in cs.edge_events:
        assert ce.when is not None
        edge_prev.append(ce.when(base))
    return State(
        base.scene,
        None,
        0,
        0,
        base.progress,
        base.items,
        base.flags,
        base.tiers,
        0,
        0,
        tuple(edge_prev),
        None,
        base.visited,
    )


def menu(sc: Scenario, idx: ScenarioIndex, s: State) -> list[MenuItem]:
    """C0 11 menu：已结束返回空；否则按声明顺序列出可见且（once 时）未用的行为。"""
    if s.ended is not None:
        return []
    cs = compile_scenario(sc, idx)
    out: list[MenuItem] = []
    for a in cs.scenes[s.scene].actions:
        if a.once and (s.used & a.once_bit):
            continue
        if not a.visible(s):
            continue
        enabled = a.enabled is None or a.enabled(s)
        out.append(MenuItem(a.id, enabled, a.label.texts[select_compiled(a.label, s)]))
    return out


def eval_condition(sc: Scenario, idx: ScenarioIndex, s: State, cond: Condition) -> bool:
    """C0 5.1 / 11。剧本外的条件对象现编并缓存。"""
    cs = compile_scenario(sc, idx)
    return cs.cond_fn(cond, idx)(s)


# ------------------------------------------------------------------ step


class _Run:
    """一次 step 的执行上下文（trace、缓冲区、工作副本）。"""

    __slots__ = (
        "cs",
        "ek_after",
        "ek_before",
        "enter_count",
        "events_fired",
        "oracle",
        "rendered",
        "tier_crossings",
        "trace",
        "w",
    )

    def __init__(self, cs: CompiledScenario, w: _Work, oracle: Oracle) -> None:
        self.cs = cs
        self.w = w
        self.oracle = oracle
        self.trace: list[tuple[str, OracleAnswer]] = []
        self.tier_crossings: list[tuple[str, int, Direction]] = []
        self.rendered: list[TextRef] = []
        self.events_fired: list[str] = []
        self.ek_before: list[int] = []
        self.ek_after: list[int] = []
        self.enter_count = 0  # C0 6：同一步内 enter_interrupt 的执行次数

    def fault(self, code: str, message: str, refs: list[str]) -> ScenarioFault:
        return ScenarioFault(code, message, refs, tuple(self.trace))

    # ---------------------------------------------------------- 效果（C0 6）

    def apply_effects(self, effects: tuple[CEffect, ...], owner: str) -> bool:
        """执行效果列表；遇 end_scenario 返回 True（已设置 ended）。"""
        w = self.w
        for e in effects:
            op = e.op
            if op in (OP_SET_PROGRESS, OP_ADD_PROGRESS):
                v = e.a if op == OP_SET_PROGRESS else w.progress[e.pos] + e.a
                if v < e.b or v > e.c:
                    raise self.fault(
                        F_PROGRESS_RANGE,
                        f"{owner} 的效果使进度 {e.id} 变为 {v}，越出 [{e.b}, {e.c}]",
                        [owner, e.id],
                    )
                w.progress[e.pos] = v
            elif op == OP_GRANT:
                w.knowledge |= e.a
            elif op == OP_GIVE:
                v = w.items[e.pos] + e.a
                if v > e.c:
                    raise self.fault(
                        F_ITEM_RANGE,
                        f"{owner} 的效果使物品 {e.id} 变为 {v}，超过上限 {e.c}",
                        [owner, e.id],
                    )
                w.items[e.pos] = v
            elif op == OP_TAKE:
                v = w.items[e.pos] - e.a
                if v < 0:
                    raise self.fault(
                        F_ITEM_RANGE,
                        f"{owner} 的效果使物品 {e.id} 变为 {v}，不足",
                        [owner, e.id],
                    )
                w.items[e.pos] = v
            elif op == OP_SET_FLAG:
                if e.a == 0 and e.b == 0 and w.flags[e.pos]:
                    raise self.fault(
                        F_FLAG_IRREVERSIBLE,
                        f"{owner} 试图把不可逆标记 {e.id} 由 true 设为 false",
                        [owner, e.id],
                    )
                w.flags[e.pos] = e.a == 1
            elif op == OP_MOVE_TO:
                if e.a:
                    raise self.fault(
                        F_MOVE_TO_INTERRUPT,
                        f"{owner} 的 move_to 目标 {e.id} 是打断场景",
                        [owner, e.id],
                    )
                cur_scene = w.return_scene if w.return_scene is not None else w.scene
                if e.b < self.cs.scenes[cur_scene].act_order:
                    raise self.fault(
                        F_ACT_BACKWARD,
                        f"{owner} 的 move_to 目标 {e.id} 所在幕早于当前幕",
                        [owner, e.id],
                    )
                w.scene = e.id
                w.return_scene = None
            elif op == OP_ENTER:
                if not e.a:
                    raise self.fault(
                        F_NOT_INTERRUPT,
                        f"{owner} 的 enter_interrupt 目标 {e.id} 不是打断场景",
                        [owner, e.id],
                    )
                if w.return_scene is not None or self.enter_count > 0:
                    raise self.fault(
                        F_NESTED_INTERRUPT,
                        f"{owner} 在已处于打断场景或同一步已进入过打断时再次 enter_interrupt。"
                        + _NESTED_HINT,
                        [owner, e.id],
                    )
                self.enter_count += 1
                w.return_scene = w.scene
                w.scene = e.id
            elif op == OP_EXIT:
                if w.return_scene is None:
                    raise self.fault(
                        F_NOT_IN_INTERRUPT,
                        f"{owner} 在非打断场景中执行 exit_interrupt",
                        [owner, w.scene],
                    )
                w.scene = w.return_scene
                w.return_scene = None
            elif op == OP_END:
                w.ended = e.id
                return True
        return False

    # ---------------------------------------------------------- tags（C0 11.1 步骤 5）

    def apply_tags(self, tags: tuple[CTag, ...], source: str, out: list[str]) -> None:
        """每个 tag 询问一次（饱和也问）；跨档触发请求按产生顺序追加到 out。"""
        w = self.w
        cs = self.cs
        for t in tags:
            actor = ActorState(tuple(w.tiers))
            key = t.key_prefix + source
            if t.is_disp:
                ans = self.oracle.disposition(
                    DispositionQuery(t.var, t.direction, t.intensity, actor, source)
                )
            else:
                ans = self.oracle.cost(CostQuery(t.var, t.intensity, actor, source))
            self.trace.append((key, ans))
            # C0 11.1 步骤 5 / C0 10：返回值必须是 0..MAX_TIER_STEP 的 int（bool 不算）
            if type(ans) is not int or ans < 0 or ans > MAX_TIER_STEP:
                raise self.fault(
                    F_ORACLE_CONTRACT,
                    f"数值层对 {key} 返回 {ans!r}，不在 0..{MAX_TIER_STEP}",
                    [source, t.var],
                )
            old = w.tiers[t.pos]
            new = min(max(old + t.sign * ans, 0), t.n - 1)
            w.tiers[t.pos] = new
            # C0 8.2 跨档语义：升档由低到高，降档由高到低；截断部分不产生跨档
            if new > old:
                for tier in range(old + 1, new + 1):
                    self.tier_crossings.append((t.var, tier, Direction.up))
                    ev = cs.cross_map.get((t.pos, tier, Direction.up))
                    if ev is not None:
                        out.append(ev)
            elif new < old:
                for tier in range(old - 1, new - 1, -1):
                    self.tier_crossings.append((t.var, tier, Direction.down))
                    ev = cs.cross_map.get((t.pos, tier, Direction.down))
                    if ev is not None:
                        out.append(ev)

    # ---------------------------------------------------------- 事件队列（C0 11.1 步骤 7）

    def run_events(self, cross_buf: list[str], tick_buf: list[str]) -> None:
        cs = self.cs
        w = self.w
        queue: deque[tuple[str, int]] = deque()
        pending: set[str] = set()
        executed: set[str] = set()  # 只做成员判断，顺序由 deque 决定

        def enqueue(e: str, d: int) -> None:  # C0 11.1 步骤 7.1
            if e in executed or e in pending:
                return  # 先去重
            if d > MAX_CASCADE_DEPTH:  # 后查深度
                raise self.fault(
                    F_CASCADE_DEPTH,
                    f"事件 {e} 的级联深度 {d} 超过上限 {MAX_CASCADE_DEPTH}",
                    [e],
                )
            queue.append((e, d))
            pending.add(e)

        def scan(d: int) -> None:  # C0 11.1 步骤 7.2
            for ce in cs.cond_events:
                assert ce.when is not None
                v = ce.when(w)
                if ce.is_once:
                    if v and not (w.fired & ce.once_bit):
                        enqueue(ce.id, d)
                else:
                    if v and not w.edge_prev[ce.edge_pos]:
                        enqueue(ce.id, d)
                    w.edge_prev[ce.edge_pos] = v

        # C0 11.1 步骤 7.3：初始化
        for x in cross_buf:
            enqueue(x, 1)
        for x in tick_buf:
            enqueue(x, 1)
        scan(1)

        # C0 11.1 步骤 7.4：循环
        while queue:
            eid, d = queue.popleft()
            pending.discard(eid)
            ev: CEvent = cs.events[eid]
            if ev.conditional:
                assert ev.when is not None
                if not ev.when(w):
                    continue  # 跳过：不执行、不记 fired、不再扫描
            executed.add(eid)  # 7.4.1
            if ev.is_once:
                w.fired |= ev.once_bit
            # 7.4.2：事件执行前状态选文本变体
            self.rendered.append(
                TextRef(slot=ev.text.slot, variant_index=select_compiled(ev.text, w))
            )
            self.events_fired.append(eid)
            self.ek_before.append(w.knowledge)
            if self.apply_effects(ev.effects, eid):  # 7.4.3
                self.ek_after.append(w.knowledge)
                return
            new_cross: list[str] = []  # 7.4.4
            self.apply_tags(ev.tags, eid, new_cross)
            for x in new_cross:
                enqueue(x, d + 1)
            scan(d + 1)  # 7.4.5
            self.ek_after.append(w.knowledge)


def _make_state(w: _Work, visited: int) -> State:
    return State(
        w.scene,
        w.return_scene,
        w.step,
        w.knowledge,
        tuple(w.progress),
        tuple(w.items),
        tuple(w.flags),
        tuple(w.tiers),
        w.used,
        w.fired,
        tuple(w.edge_prev),
        w.ended,
        visited,
    )


def _action_changed(s: State, w: _Work) -> bool:
    return (
        w.knowledge != s.knowledge
        or w.progress != list(s.progress)
        or w.items != list(s.items)
        or w.flags != list(s.flags)
        or w.tiers != list(s.tiers)
    )


def step(sc: Scenario, idx: ScenarioIndex, s: State, action: str, oracle: Oracle) -> StepResult:
    """C0 11.1：step 执行顺序（写死）。不修改入参 s。"""
    cs = compile_scenario(sc, idx)
    # C0 11.1 步骤 1：可选性
    a: CAction | None = cs.actions.get(action)
    if s.ended is not None:
        raise IllegalAction(f"剧本已结束，不能执行 {action}")
    if a is None or a.scene != s.scene:
        raise IllegalAction(f"行为 {action} 不属于当前场景 {s.scene}")
    if not a.visible(s):
        raise IllegalAction(f"行为 {action} 当前不可见")
    if a.enabled is not None and not a.enabled(s):
        raise IllegalAction(f"行为 {action} 当前不可用")
    if a.once and (s.used & a.once_bit):
        raise IllegalAction(f"一次性行为 {action} 已使用")

    w = _Work(s)
    run = _Run(cs, w, oracle)
    # C0 11.1 步骤 2
    if a.once:
        w.used |= a.once_bit

    # C0 11.1 步骤 3：检定
    outcome: Outcome
    if a.check is not None:
        chk = a.check
        q = CheckQuery(chk.tag, chk.risk, chk.allowed, ActorState(tuple(w.tiers)), a.id)
        ans = oracle.check(q)
        run.trace.append((f"check:{a.id}", ans))
        if ans not in chk.allowed:
            raise run.fault(
                F_ORACLE_CONTRACT,
                f"数值层对 check:{a.id} 返回 {ans!r}，不在 {list(chk.allowed)}",
                [a.id],
            )
        outcome = chk.allowed[chk.allowed.index(ans)]  # 规范为 Outcome 成员
    else:
        outcome = Outcome.success
    block = a.outcomes[outcome]
    # 结果文本：效果执行前状态选变体（C0 7）
    run.rendered.append(TextRef(slot=block.text.slot, variant_index=select_compiled(block.text, w)))

    spt = idx.steps_per_tick
    ticks = idx.ticks
    cross_buf: list[str] = []
    ticks_crossed: list[int] = []
    ended_early = False
    # C0 11.1 步骤 4：结果效果
    if run.apply_effects(block.effects, a.id):
        w.step += a.time_cost  # 先计入本步耗时，再跳第 8 步
        ended_early = True
    snap_changed = False
    snap_knowledge = 0
    if not ended_early:
        # C0 11.1 步骤 5：结果 tags
        run.apply_tags(block.tags, a.id, cross_buf)
        # C0 11.1 步骤 6：时间
        old = min(w.step // spt, ticks)
        snap_changed = _action_changed(s, w)
        snap_knowledge = w.knowledge
        w.step += a.time_cost
        new = min(w.step // spt, ticks)
        ticks_crossed = list(range(old + 1, new + 1))
        tick_buf: list[str] = []
        for t in ticks_crossed:
            tick_buf.extend(cs.tick_events[t - 1])
        # C0 11.1 步骤 7：事件队列
        run.run_events(cross_buf, tick_buf)
    else:
        snap_changed = _action_changed(s, w)
        snap_knowledge = w.knowledge

    # C0 11.1 步骤 8：返回
    visited = s.visited
    entered = w.scene != s.scene
    if entered:
        visited |= 1 << idx.pos(w.scene)
    log = StepLog(
        action=a.id,
        outcome=outcome,
        trace=tuple(run.trace),
        tier_crossings=run.tier_crossings,
        ticks_crossed=ticks_crossed,
        events_fired=run.events_fired,
        scene_before=s.scene,
        scene_after=w.scene,
        entered_new_scene=entered,
        ended=w.ended,
        rendered=run.rendered,
        action_changed=snap_changed,
        knowledge_before_action=s.knowledge,
        knowledge_after_action=snap_knowledge,
        event_knowledge_before=run.ek_before,
        event_knowledge_after=run.ek_after,
    )
    return StepResult(_make_state(w, visited), log)


# ------------------------------------------------------------------ successors


class _ExhaustiveOracle:
    """穷举预言机：前缀内按前缀作答，超出前缀时答值域第 0 项并记录值域大小。"""

    def __init__(self) -> None:
        self.choices: list[int] = []
        self.domains: list[int] = []
        self.pos = 0

    def reset(self) -> None:
        self.pos = 0

    def _ask[T](self, domain: tuple[T, ...]) -> T:
        p = self.pos
        self.pos += 1
        if p < len(self.choices):
            if self.domains[p] != len(domain):
                raise RuntimeError(
                    f"内部错误：位置 {p} 的值域大小 {len(domain)} 与前缀 {self.domains[p]} 不一致"
                )
            return domain[self.choices[p]]
        self.choices.append(0)
        self.domains.append(len(domain))
        return domain[0]

    def advance(self) -> bool:
        """回溯到最深的、还有下一个答案的位置；无则返回 False。"""
        i = len(self.choices) - 1
        while i >= 0 and self.choices[i] + 1 >= self.domains[i]:
            i -= 1
        if i < 0:
            return False
        del self.choices[i + 1 :]
        del self.domains[i + 1 :]
        self.choices[i] += 1
        return True

    def check(self, q: CheckQuery) -> Outcome:
        return self._ask(q.allowed)

    def cost(self, q: CostQuery) -> int:
        return self._ask(_TIER_DOMAIN)

    def disposition(self, q: DispositionQuery) -> int:
        return self._ask(_TIER_DOMAIN)


_TIER_DOMAIN: tuple[int, ...] = tuple(range(MAX_TIER_STEP + 1))


def successors(sc: Scenario, idx: ScenarioIndex, s: State, action: str) -> list[Branch]:
    """C0 11 successors：DFS 穷举预言机答案，每个组合都执行同一个 step。"""
    oracle = _ExhaustiveOracle()
    out: list[Branch] = []
    while True:
        oracle.reset()
        try:
            result = step(sc, idx, s, action, oracle)
        except ScenarioFault as f:
            out.append(Branch(f.trace, None, f))
        else:
            out.append(Branch(result.log.trace, result, None))
        if not oracle.advance():
            return out
