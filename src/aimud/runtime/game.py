"""游戏循环核心：输入输出函数可注入，不依赖真实终端。"""

from collections.abc import Callable, Sequence
from pathlib import Path

from aimud.contracts.enums import EndingType
from aimud.contracts.interpreter_api import MenuItem, ScenarioFault, StepResult
from aimud.contracts.oracle import Oracle
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import (
    ScenarioIndex,
    State,
    build_index,
    completed_ticks,
    get_tier,
    knowledge_set,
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


def _show_menu(items: Sequence[MenuItem], output_fn: Callable[[str], None]) -> list[MenuItem]:
    output_fn(SEPARATOR)
    enabled: list[MenuItem] = []
    for it in items:
        if it.enabled:
            enabled.append(it)
            output_fn(f"{len(enabled)}. {it.label}")
        else:
            output_fn(f"· {it.label}（暂不可行）")
    return enabled


def _show_text(sc: Scenario, refs: Sequence[TextRef], output_fn: Callable[[str], None]) -> None:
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
            if raw.isascii() and raw.isdigit() and 1 <= int(raw) <= len(enabled):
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
