"""解释器核心：initial_state / menu / step / successors / eval_condition（C0 9、11、11.1）。

唯一语义：step 是状态推进的唯一实现；successors 通过反复调用 step（配合穷举预言机）得到。
"""

from __future__ import annotations

from collections import deque

from aimud.contracts.conditions import Condition
from aimud.contracts.constants import MAX_CASCADE_DEPTH, MAX_TIER_STEP
from aimud.contracts.entry import EntryContext
from aimud.contracts.enums import Direction, DispClass, Outcome
from aimud.contracts.interpreter_api import (
    Branch,
    BranchLimitExceeded,
    IllegalAction,
    MenuItem,
    ScenarioFault,
    StepLog,
    StepResult,
)
from aimud.contracts.issues import (
    F_ACT_ADVANCE,
    F_ACT_BACKWARD,
    F_ACT_SCOPE,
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
    AppliedModifier,
    CheckQuery,
    CostQuery,
    DispositionQuery,
    Oracle,
    OracleAnswer,
)
from aimud.contracts.scenario import Act, RunnableScenario
from aimud.contracts.state import ScenarioIndex, State, cur_act, knowledge_mask
from aimud.contracts.text import TextRef

from ._compiled import (
    OP_ADD_PROGRESS,
    OP_ADVANCE,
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
        "export_bank",
        "fired",
        "flags",
        "hook_spent",
        "items",
        "knowledge",
        "progress",
        "return_scene",
        "scene",
        "seen_knowledge",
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
        self.seen_knowledge = s.seen_knowledge
        self.export_bank = s.export_bank
        self.hook_spent = s.hook_spent


# ------------------------------------------------------------------ 初始状态与菜单


def initial_state(
    sc: RunnableScenario, idx: ScenarioIndex, ctx: EntryContext | None = None
) -> State:
    """C0-v2 4.3：基线开局无钩子，绑定档位取 0，入口不预扫事件。"""
    q = sc.qualities
    items = [i.initial for i in q.items]
    if ctx is not None:
        for hook in sc.structure.entry_hooks:
            if hook.id in ctx.hooks:
                items[idx.pos(hook.grants_item)] = 1
    band = ctx.erosion_band if ctx is not None and ctx.erosion_band is not None else 0
    return State(
        scene=sc.structure.start_scene,
        return_scene=None,
        step=0,
        knowledge=0,
        progress=tuple(p.initial for p in q.progress),
        items=tuple(items),
        flags=tuple(f.initial for f in q.flags),
        tiers=tuple(band if t.entry_binding else t.initial for t in q.tiered),
        used=0,
        fired=0,
        edge_prev=(False,) * len(idx.edge_event_ids),
        ended=None,
        visited=1 << idx.pos(sc.structure.start_scene),
        export_bank=(0,) * len(idx.exportable_item_ids),
    )


def menu(sc: RunnableScenario, idx: ScenarioIndex, s: State) -> list[MenuItem]:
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


def eval_condition(sc: RunnableScenario, idx: ScenarioIndex, s: State, cond: Condition) -> bool:
    """C0 5.1 / 11。剧本外的条件对象现编并缓存。"""
    cs = compile_scenario(sc, idx)
    return cs.cond_fn(cond, idx)(s)


# ------------------------------------------------------------------ step


class _Run:
    """一次 step 的执行上下文（trace、缓冲区、工作副本）。"""

    __slots__ = (
        "act",
        "cs",
        "ek_after",
        "ek_before",
        "enter_count",
        "events_fired",
        "granted",
        "oracle",
        "pending_advance",
        "rendered",
        "terminated_by",
        "tier_crossings",
        "trace",
        "w",
    )

    def __init__(self, cs: CompiledScenario, act: Act, w: _Work, oracle: Oracle) -> None:
        self.cs = cs
        # 换幕只在 7.5 提交，此前所有合法的空间效果都留在本幕。
        self.act = act
        self.pending_advance: tuple[Act, str] | None = None
        self.terminated_by: str | None = None
        self.granted: list[str] = []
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
        """首个终止效果生效后立即返回 True，换幕延至第 7.5 步提交。"""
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
                if not w.seen_knowledge & e.a:
                    self.granted.append(e.id)
                    w.seen_knowledge |= e.a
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
                if v == 0:
                    w.hook_spent |= e.b
            elif op == OP_SET_FLAG:
                if e.a == 0 and e.b == 0 and w.flags[e.pos]:
                    raise self.fault(
                        F_FLAG_IRREVERSIBLE,
                        f"{owner} 试图把不可逆标记 {e.id} 由 true 设为 false",
                        [owner, e.id],
                    )
                w.flags[e.pos] = e.a == 1
            elif op in (OP_MOVE_TO, OP_ENTER):
                self.move(e.id, owner, interrupt=op == OP_ENTER)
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
                self.terminated_by = owner
                return True
            elif op == OP_ADVANCE:
                target = self.cs.acts.get(e.id)
                if (
                    target is None
                    or target.order != self.act.order + 1
                    or e.entry not in target.entry_scenes
                ):
                    raise self.fault(
                        F_ACT_ADVANCE,
                        f"{owner} 无法从 {self.act.id} 换幕至 {e.id} 的入口 {e.entry}",
                        [owner, self.act.id, e.id, e.entry],
                    )
                self.pending_advance = target, e.entry
                self.terminated_by = owner
                return True
        return False

    def move(self, scene: str, owner: str, *, interrupt: bool) -> None:
        w = self.w
        target = self.cs.scenes.get(scene)
        if target is None or target.act != self.act.id:
            backward = target is not None and self.cs.acts[target.act].order < self.act.order
            raise self.fault(
                F_ACT_BACKWARD if backward else F_ACT_SCOPE,
                f"{owner} 的目标 {scene} 不属于当前幕 {self.act.id}",
                [owner, scene],
            )
        if target.is_interrupt != interrupt:
            raise self.fault(
                F_NOT_INTERRUPT if interrupt else F_MOVE_TO_INTERRUPT,
                f"{owner} 的目标 {scene} 场景类型不符",
                [owner, scene],
            )
        if interrupt:
            if w.return_scene is not None or self.enter_count > 0:
                raise self.fault(
                    F_NESTED_INTERRUPT,
                    f"{owner} 在已处于打断场景或同一步已进入过打断时再次 enter_interrupt。"
                    + _NESTED_HINT,
                    [owner, scene],
                )
            self.enter_count += 1
        w.return_scene = w.scene if interrupt else None
        w.scene = scene

    # ---------------------------------------------------------- tags（C0 11.1 步骤 5）

    def apply_tags(self, tags: tuple[CTag, ...], source: str, out: list[str]) -> None:
        """每个 tag 询问一次（饱和也问）；跨档触发请求按产生顺序追加到 out。"""
        w = self.w
        cs = self.cs
        for t in tags:
            actor = ActorState(tuple(w.tiers))
            key = t.key_prefix + source
            old = w.tiers[t.pos]
            saturated = old == (t.n - 1 if t.sign > 0 else 0)
            if isinstance(t.category, DispClass):
                ans = self.oracle.disposition(
                    DispositionQuery(
                        t.var,
                        t.direction,
                        t.intensity,
                        actor,
                        source,
                        t.category,
                        t.beneficial,
                        saturated,
                    )
                )
            else:
                ans = self.oracle.cost(
                    CostQuery(t.var, t.intensity, actor, source, t.category, saturated)
                )
            self.trace.append((key, ans))
            # C0 11.1 步骤 5 / C0 10：返回值必须是 0..MAX_TIER_STEP 的 int（bool 不算）
            if type(ans) is not int or ans < 0 or ans > MAX_TIER_STEP:
                raise self.fault(
                    F_ORACLE_CONTRACT,
                    f"数值层对 {key} 返回 {ans!r}，不在 0..{MAX_TIER_STEP}",
                    [source, t.var],
                )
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
            for ce in cs.cond_events[self.act.id]:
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

    def advance(
        self, sc: RunnableScenario, idx: ScenarioIndex, projection: bool
    ) -> tuple[str, str, str, int] | None:
        """第 7.5 步：时间与快照已结清，入口不再扫描事件。"""
        if self.pending_advance is None:
            return None
        target, entry = self.pending_advance
        w = self.w
        remaining = max(0, self.act.total_steps - w.step)
        offset = target.entry_offset.offset(remaining) if target.entry_offset else 0
        if projection:
            # in(新幕) 是离开幕声明的接口。带出物按专用索引累加后再重置库存。
            keep = set(self.act.interface_vars)
            w.knowledge &= knowledge_mask(idx, keep.intersection(idx.knowledge_ids))
            bank = list(w.export_bank)
            for i, item in enumerate(idx.exportable_item_ids):
                if item not in keep:
                    bank[i] += w.items[idx.pos(item)]
            w.export_bank = tuple(bank)
            q = sc.qualities
            for j, progress in enumerate(q.progress):
                if progress.id not in keep:
                    w.progress[j] = progress.initial
            for j, obj in enumerate(q.items):
                if obj.id not in keep:
                    w.items[j] = obj.initial
            for j, flag in enumerate(q.flags):
                if flag.id not in keep:
                    w.flags[j] = flag.initial
            w.used = w.fired = 0
        w.edge_prev = [False] * len(idx.edge_event_ids)
        w.scene, w.return_scene, w.step = entry, None, offset
        return self.act.id, target.id, entry, offset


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
        w.seen_knowledge,
        w.export_bank,
        w.hook_spent,
    )


def _action_changed(s: State, w: _Work) -> bool:
    return (
        w.knowledge != s.knowledge
        or w.progress != list(s.progress)
        or w.items != list(s.items)
        or w.flags != list(s.flags)
        or w.tiers != list(s.tiers)
    )


def step(
    sc: RunnableScenario,
    idx: ScenarioIndex,
    s: State,
    action: str,
    oracle: Oracle,
    *,
    _projection: bool = True,
) -> StepResult:
    """C0-v2 §4.2。仅分幕对照测试以 _projection=False 保留历史变量。"""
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
    run = _Run(cs, cs.acts[cur_act(idx, s)], w, oracle)
    # C0 11.1 步骤 2
    if a.once:
        w.used |= a.once_bit

    try:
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
        run.rendered.append(
            TextRef(slot=block.text.slot, variant_index=select_compiled(block.text, w))
        )

        # 第 4–5 步：首个终止效果跳过 tags 和事件，但仍结清耗时。
        cross_buf: list[str] = []
        terminal = run.apply_effects(block.effects, a.id)
        if not terminal:
            run.apply_tags(block.tags, a.id, cross_buf)
        snap_changed = _action_changed(s, w)
        snap_knowledge = w.knowledge
        action_granted = run.granted.copy()

        # 第 6–7 步：先收集所有跨过的格，队列只执行到首个终止效果。
        w.step += a.time_cost
        ticks_crossed: list[int] = []
        if not terminal:
            time = run.act.time
            old = min(s.step // time.steps_per_tick, time.ticks)
            new = min(w.step // time.steps_per_tick, time.ticks)
            ticks_crossed = list(range(old + 1, new + 1))
            tick_buf: list[str] = []
            for t in ticks_crossed:
                tick_buf.extend(cs.tick_events.get((run.act.id, t), ()))
            run.run_events(cross_buf, tick_buf)
        advanced = run.advance(sc, idx, _projection)
    finally:
        # 故障步也必须取走本步记录，防止泄漏至下次调用。
        modifiers = oracle.applied()

    # C0 11.1 步骤 8：返回
    visited = s.visited
    entered = advanced is not None or w.scene != s.scene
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
        act_advanced=advanced,
        terminated_by=run.terminated_by,
        knowledge_granted=run.granted,
        action_granted=action_granted,
        modifiers_applied=list(modifiers),
    )
    return StepResult(_make_state(w, visited), log)


# ------------------------------------------------------------------ successors


class _ExhaustiveOracle:
    """穷举预言机：前缀内按前缀作答，超出前缀时答值域第 0 项并记录值域大小。"""

    def __init__(self) -> None:
        self.choices: list[int] = []
        self.domains: list[int] = []
        self.pos = 0

    def applied(self) -> tuple[AppliedModifier, ...]:
        return ()

    def numeric_state(self) -> tuple[int | None, ...]:
        return ()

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


def successors(
    sc: RunnableScenario,
    idx: ScenarioIndex,
    s: State,
    action: str,
    *,
    branch_limit: int | None = None,
    _projection: bool = True,
) -> list[Branch]:
    """DFS 穷举答案，每个叶子执行同一个 step。超限叶的 trace 在异常 args[0] 中。"""
    oracle = _ExhaustiveOracle()
    out: list[Branch] = []
    while True:
        oracle.reset()
        try:
            result = step(sc, idx, s, action, oracle, _projection=_projection)
        except ScenarioFault as f:
            branch = Branch(f.trace, None, f.with_traceback(None))
        else:
            branch = Branch(result.log.trace, result, None)
        if branch_limit is not None and len(out) >= branch_limit:
            raise BranchLimitExceeded(branch.trace)
        out.append(branch)
        if not oracle.advance():
            return out
