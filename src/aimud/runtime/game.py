"""游戏循环核心：输入输出函数可注入，不依赖真实终端。"""

from collections.abc import Callable, Sequence
from pathlib import Path
from time import monotonic
from typing import Literal

from aimud.contracts.enums import EndingType, ScaleTier
from aimud.contracts.interpreter_api import MenuItem, ScenarioFault, StepResult
from aimud.contracts.meta import Catalog, Loadout, MetaConfig, RunSave
from aimud.contracts.oracle import Oracle
from aimud.contracts.play import PlayPackage, PlayScenario
from aimud.contracts.scenario import RunnableScenario, Scenario
from aimud.contracts.state import (
    ScenarioIndex,
    State,
    build_index,
    completed_ticks,
    cur_act,
    get_item,
    get_tier,
    knowledge_set,
    seen_knowledge_set,
)
from aimud.contracts.text import TextRef
from aimud.interpreter import (
    initial_state,
    menu,
    render_opening,
    render_turn,
    resolve_text,
    step,
)
from aimud.meta.eligibility import qualify
from aimud.runtime.costs import preview, receipt, remaining_uses, spent_reservations
from aimud.runtime.logs import log_turn, start_log
from aimud.runtime.replay import Session, replay

SEPARATOR = "─" * 40
INVALID_HINT = "无效输入，请输入选项编号或 q 退出。"
QUIT_CONFIRM = "确定退出吗？(y/n) "
CANCEL_HINT = "已取消退出。"
GOODBYE = "已退出游戏。"
EOF_LINE = "（输入结束，退出游戏。）"

ENDING_NAMES: dict[EndingType, str] = {
    EndingType.true_end: "真结局",
    EndingType.survive: "生还",
    EndingType.fail: "失败",
    EndingType.hidden: "隐藏",
}


class TranscriptRecorder:
    """包装输入输出函数，记录玩家看到的全部内容（含输入回显）。"""

    def __init__(
        self,
        input_fn: Callable[[str], str],
        output_fn: Callable[[str], None],
    ) -> None:
        self._input = input_fn
        self._output = output_fn
        self.lines: list[str] = []

    def output(self, line: str) -> None:
        self.lines.append(line)
        self._output(line)

    def input(self, prompt: str) -> str:
        try:
            answer = self._input(prompt)
        except EOFError:
            self.lines.append(prompt.rstrip())
            raise
        self.lines.append(prompt + answer)
        return answer

    def write(self, path: str | Path) -> None:
        text = "".join(f"{line}\n" for line in self.lines)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)


def _show_menu(
    items: Sequence[MenuItem],
    output_fn: Callable[[str], None],
    previews: dict[str, str] | None = None,
    clock_line: str = "",
) -> list[MenuItem]:
    output_fn(SEPARATOR)
    if clock_line:
        output_fn(clock_line)
    enabled: list[MenuItem] = []
    for it in items:
        if it.enabled:
            enabled.append(it)
            suffix = f"　〔{previews[it.action]}〕" if previews else ""
            output_fn(f"{len(enabled)}. {it.label}{suffix}")
        else:
            output_fn(f"· {it.label}（暂不可行）")
    return enabled


def _show_text(
    sc: RunnableScenario, refs: Sequence[TextRef], output_fn: Callable[[str], None]
) -> None:
    first = True
    for ref in refs:
        if not first:
            output_fn("")
        first = False
        output_fn(resolve_text(sc, ref))


def _debug_block(
    sc: Scenario,
    idx: ScenarioIndex,
    s: State,
    last: StepResult | None,
    output_fn: Callable[[str], None],
) -> None:
    output_fn("[debug] ----")
    output_fn(f"[debug] step={s.step} completed_ticks={completed_ticks(idx, s)}")
    output_fn(f"[debug] scene={s.scene}")
    for tid in idx.tiered_ids:
        output_fn(f"[debug] {tid}={get_tier(idx, s, tid)}")
    output_fn(f"[debug] knowledge={sorted(knowledge_set(idx, s))}")
    if last is not None:
        log = last.log
        output_fn(f"[debug] action={log.action} outcome={log.outcome}")
        output_fn(f"[debug] trace={[(k, str(v)) for k, v in log.trace]}")
        output_fn(f"[debug] events_fired={list(log.events_fired)}")
        output_fn(f"[debug] ticks_crossed={list(log.ticks_crossed)}")
        output_fn(f"[debug] tier_crossings={[(a, b, str(c)) for a, b, c in log.tier_crossings]}")


def _report_fault(fault: ScenarioFault, output_fn: Callable[[str], None]) -> None:
    output_fn(f"运行时故障：{fault.code}")
    output_fn(f"refs：{fault.refs}")
    output_fn(f"message：{fault.message}")
    output_fn(f"trace：{[(k, str(v)) for k, v in fault.trace]}")


def _valid_number(raw: str, count: int) -> bool:
    return raw.isascii() and raw.isdigit() and len(raw) <= 16 and 1 <= int(raw) <= count


def run_game(
    sc: Scenario,
    oracle: Oracle,
    *,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
    debug: bool = False,
    header_lines: Sequence[str] = (),
) -> int:
    """运行一局。返回 0 正常结束或退出，2 运行时故障。"""
    idx = build_index(sc)
    s = initial_state(sc, idx)
    for line in header_lines:
        output_fn(line)
    output_fn(f"《{sc.meta.title}》")
    output_fn("")
    _show_text(sc, render_opening(sc, idx, s), output_fn)
    last: StepResult | None = None
    while True:
        if debug:
            _debug_block(sc, idx, s, last, output_fn)
        enabled = _show_menu(menu(sc, idx, s), output_fn)
        while True:
            try:
                raw = input_fn("> ").strip()
            except EOFError:
                output_fn(EOF_LINE)
                return 0
            if raw in ("q", "Q"):
                try:
                    ans = input_fn(QUIT_CONFIRM).strip()
                except EOFError:
                    output_fn(EOF_LINE)
                    return 0
                if ans in ("y", "Y"):
                    output_fn(GOODBYE)
                    return 0
                output_fn(CANCEL_HINT)
                _show_menu(menu(sc, idx, s), output_fn)
                continue
            if _valid_number(raw, len(enabled)):
                action = enabled[int(raw) - 1].action
                break
            output_fn(INVALID_HINT)
            _show_menu(menu(sc, idx, s), output_fn)
        before = s
        try:
            result = step(sc, idx, before, action, oracle)
        except ScenarioFault as fault:
            _report_fault(fault, output_fn)
            return 2
        s = result.state
        last = result
        output_fn("")
        _show_text(sc, render_turn(sc, idx, before, result), output_fn)
        if s.ended is not None:
            ending = next(e for e in sc.endings if e.id == s.ended)
            output_fn("")
            output_fn(f"【结局：{ENDING_NAMES[ending.type]}】")
            return 0
        output_fn("")


type _Output = Callable[[str], None]

COMMANDS = "笔记本、状态、携带、回顾、存档、读档、暂停、放弃、帮助、退出"
ABANDON_CONFIRM = "放弃将按失踪结算，可能遗失道具并增加侵蚀。确定放弃吗？(y/n) "


def _notes(sc: PlayScenario, session: Session, out: _Output) -> None:
    journal = {k.id: k.journal for k in sc.qualities.knowledge}
    seen = seen_knowledge_set(session.idx, session.state)
    out("【笔记本】")
    if not seen:
        out("还没有获得线索。")
    for log in session.logs:
        for key in log.knowledge_granted:
            if key in seen:
                out(f"· {journal[key]}")


def _status(sc: PlayScenario, session: Session, out: _Output) -> None:
    out("【状态】")
    band = Loadout.from_profile(session.save.profile_at_entry).erosion_band
    out(("思绪清晰。", "耳边时有杂音。", "眼前的字迹时聚时散。")[band])
    for tier in sc.qualities.tiered:
        if tier.kind == "cost":
            out(tier.tiers[get_tier(session.idx, session.state, tier.id)].name)


def _carry(sc: PlayScenario, session: Session, catalog: Catalog, out: _Output) -> None:
    out("【携带】")
    save = session.save
    left = remaining_uses(session)
    spent = spent_reservations(session, session.state)
    for item, reserve in zip(save.carried, save.reserved, strict=True):
        name = catalog.lookup(item.item).name
        if item.instance_id not in left:
            out(f"· {name}（被动）")
        else:
            held = bool(reserve and item.instance_id not in spent)
            note = "，含预留 1 次" if held else ""
            out(f"· {name}（余 {left[item.instance_id]} 次{note}）")
    items = [
        f"{it.name} × {n}"
        for it in sc.qualities.items
        if (n := get_item(session.idx, session.state, it.id))
    ]
    if items:
        out("副本物品　" + "、".join(items))
    elif not save.carried:
        out("没有携带物品。")


def _recap(sc: PlayScenario, session: Session, out: _Output) -> None:
    idx = session.idx
    act = next(a for a in sc.structure.acts if a.id == cur_act(idx, session.state))
    out("【回顾】")
    if act.goal_text:
        out(f"当前目标　{act.goal_text}")

    # 发行包没有单独的地点名。用实际读过的首访首句标记地点，避免泄露隐藏 ID。
    def location(n: int, ref: TextRef) -> str:
        text = " ".join(resolve_text(sc, ref).split())
        return f"地点 {n}（{text[:16]}{'…' if len(text) > 16 else ''}）"

    names = {session.initial.scene: location(1, render_opening(sc, idx, session.initial)[0])}
    edges: dict[tuple[str, str], None] = {}
    recent: list[list[TextRef]] = []
    before = session.initial
    for i, result in enumerate(session.steps):
        log = result.log
        if log.entered_new_scene:
            edges[log.scene_before, log.scene_after] = None
        if log.scene_after not in names or i >= len(session.steps) - 3:
            refs = render_turn(sc, idx, before, result)
            if log.scene_after not in names:
                names[log.scene_after] = location(len(names) + 1, refs[len(log.rendered)])
            if i >= len(session.steps) - 3:
                recent.append(refs)
        before = result.state
    out("所在地点　" + names[session.state.scene])
    for start, end in edges:
        out(f"{names[start]} → {names[end]}")
    if recent:
        out("最近回合")
        for turn in recent:
            _show_text(sc, turn, out)
    _notes(sc, session, out)


def _show_latest(sc: PlayScenario, session: Session, catalog: Catalog, out: _Output) -> None:
    if not session.steps:
        _show_text(sc, render_opening(sc, session.idx, session.initial), out)
        return
    before = session.steps[-2].state if len(session.steps) > 1 else session.initial
    result = session.steps[-1]
    refs = render_turn(sc, session.idx, before, result)
    _show_text(sc, refs[:1], out)
    for effect in result.log.modifiers_applied:
        item = next(i for i in session.save.carried if i.instance_id == effect.instance_id)
        left = remaining_uses(session).get(effect.instance_id)
        suffix = "" if left is None else f"，余 {left} 次"
        out(f"[{catalog.lookup(item.item).name}生效{suffix}]")
    action = next(a for scene in sc.scenes for a in scene.actions if a.id == result.log.action)
    out(f"〔本次行动 · {receipt(session, action, catalog)}〕")
    if len(refs) > 1:
        out("")
        _show_text(sc, refs[1:], out)


def _clock_line(session: Session) -> str:
    idx, state = session.idx, session.state
    act = cur_act(idx, state)
    time = idx.act_time[act]
    ticks = completed_ticks(idx, state)
    line = f"第 {idx.act_order[act] + 1} 幕 · 时钟 {ticks}/{time.ticks} 格"
    if ticks < time.ticks:
        line += f" · 距下一格 {time.steps_per_tick - state.step % time.steps_per_tick} 步"
    return line


TIER_NAMES = {"perfect": "足证完美通关", "recovered": "足证带错补救通关", "guess": "缺证硬蒙"}


def ending_label(
    package: PlayPackage, session: Session, *, settlement_key: bytes | None = None
) -> str:
    ending = next(e for e in package.play.endings if e.id == session.state.ended)
    if ending.type == EndingType.true_end:
        decision = qualify(package, session, settlement_key=settlement_key)
        if package.settlement and decision.tier:
            return f"【结局：{TIER_NAMES[decision.tier]}】"
        if decision.tier == "guess":
            return "【结局：猜中脱身】"
    return f"【结局：{ENDING_NAMES[ending.type]}】"


def play_session(
    package: PlayPackage,
    catalog: Catalog,
    config: MetaConfig,
    *,
    load: Callable[[], RunSave],
    act: Callable[[str], RunSave],
    log_path: Path,
    settlement_key: bytes | None = None,
    commit_turn: Callable[[RunSave, str, int], Session] | None = None,
    input_fn: Callable[[str], str] = input,
    output_fn: _Output = print,
    clock: Callable[[], float] = monotonic,
) -> Literal["quit", "abandon", "ended"]:
    """发行入口。正式世界由同一事务提交存档和日志。内存试玩保留独立日志回调。

    活跃耗时只累计菜单等待输入的时间，含思考、查看笔记和输错后的等待。
    暂停等待、确认、重放及磁盘 I/O 不计。读档、退出时丢弃尚未提交的计时。
    纯展示也保存并记录，但 time_cost 为零，不算耗时回合。
    """
    current = replay(load(), package, catalog, config)
    if commit_turn is None:
        start_log(log_path, package, current.save)
    sc = package.play
    actions = {a.id: a for scene in sc.scenes for a in scene.actions}
    out = output_fn
    out(f"《{sc.meta.title}》")
    out("输入编号行动，输入“帮助”查看常驻命令。")
    out("菜单列出本步消耗。结局另计侵蚀，死亡或失踪还可能遗失携带物。")
    if package.settlement:
        out("每题作答前集齐任一组证据。全对可登记首通，中题误选折半计分，缺证只记经历和消耗。")
    elif sc.meta.scale == ScaleTier.medium:
        out("每幕提交前请集齐本幕关键证据。猜中脱身不会获得真相通关奖励。")
    _show_latest(sc, current, catalog, out)
    active = 0.0
    try:
        while current.state.ended is None:
            items = menu(sc, current.idx, current.state)
            previews = {
                it.action: preview(current, actions[it.action], catalog)
                for it in items
                if it.enabled
            }
            enabled = _show_menu(items, out, previews, _clock_line(current))
            start = clock()
            raw = input_fn("> ").strip()
            active += clock() - start
            if _valid_number(raw, len(enabled)):
                action = enabled[int(raw) - 1].action
                active_ms = round(active * 1000)
                if commit_turn is not None:
                    current = commit_turn(current.save, action, active_ms)
                else:
                    current = replay(act(action), package, catalog, config)
                    log_turn(
                        log_path,
                        current.save,
                        items,
                        current.steps[-1].log,
                        actions[action].time_cost,
                        active_ms,
                    )
                active = 0
                _show_latest(sc, current, catalog, out)
            elif raw == "笔记本":
                _notes(sc, current, out)
            elif raw == "状态":
                _status(sc, current, out)
            elif raw == "携带":
                _carry(sc, current, catalog, out)
            elif raw == "回顾":
                _recap(sc, current, out)
            elif raw == "存档":
                out(f"进度已自动保存于 {current.save.saved_at}。每局仅保留最新进度。")
            elif raw == "读档":
                current = replay(load(), package, catalog, config)
                active = 0
                out("已读取最新进度。")
                _show_latest(sc, current, catalog, out)
            elif raw == "暂停":
                input_fn("已暂停，按回车继续。")
            elif raw == "放弃":
                if input_fn(ABANDON_CONFIRM).strip().lower() in ("y", "yes", "是", "确认"):
                    return "abandon"
                out("已取消放弃。")
            elif raw in ("帮助", "?"):
                out(COMMANDS)
                out("每次行动自动存档。退出保留进度，放弃按失踪结算。")
            elif raw in ("退出", "q", "Q"):
                out("已退出，保留本局进度。")
                return "quit"
            else:
                out("输入无效，请选择可用编号或输入“帮助”。")
    except EOFError:
        out(EOF_LINE)
        return "quit"
    out(ending_label(package, current, settlement_key=settlement_key))
    return "ended"
