from __future__ import annotations

import pytest
from runtime_helpers import ScriptedOracle, assert_in_order, load_sc, plan, play

from aimud.contracts.enums import Outcome
from aimud.contracts.issues import F_ORACLE_CONTRACT
from aimud.oracle import ReferenceOracle
from aimud.runtime.game import ENDING_NAMES, INVALID_HINT, QUIT_CONFIRM, SEPARATOR

P = "AC_platform__"
TRUE_PATH = [
    P + "read_board",
    P + "examine_stairs",
    P + "descend",
    "AC_well__measure_rope",
    "AC_well__call_stationmaster",
]
SURVIVE_PATH = [P + "examine_stairs", P + "descend", "AC_well__cut_rope"]
TIMEOUT_PATH = [P + "to_archive", "AC_archive__back"] * 4
WRONG_PATH = [P + "examine_stairs", P + "descend", "AC_well__call_child"]


@pytest.mark.parametrize(
    ("path", "ending"),
    [(TRUE_PATH, "真结局"), (SURVIVE_PATH, "生还"), (TIMEOUT_PATH, "失败"), (WRONG_PATH, "失败")],
)
def test_replay(path: list[str], ending: str) -> None:
    sc = load_sc()
    inputs, menus, texts = plan(sc, path, ScriptedOracle())
    code, out = play(sc, ScriptedOracle(), inputs)
    assert code == 0
    flat = [t for ts in texts for t in ts]
    assert_in_order(out, flat)
    assert out[-1] == f"【结局：{ending}】"
    # 每一步展示的菜单标签（启用项带编号、灰色项带前缀）依次出现
    for m in menus:
        for label in m:
            assert any(label in line for line in out)
    assert out.count(SEPARATOR) == len(path)


def test_menu_rendering_and_numbering_skips_disabled() -> None:
    sc = load_sc()
    import aimud.interpreter as interp
    from aimud.contracts.state import build_index

    idx = build_index(sc)
    items = interp.menu(sc, idx, interp.initial_state(sc, idx))
    dis = [i for i in items if not i.enabled]
    assert any(i.action == P + "descend" for i in dis)
    code, out = play(sc, ScriptedOracle(), [])
    assert code == 0
    n = 0
    for it in items:
        if it.enabled:
            n += 1
            assert f"{n}. {it.label}" in out
        else:
            assert f"· {it.label}（暂不可行）" in out
            assert not any(line.startswith(f"{n + 1}. {it.label}") for line in out)
    enabled_count = sum(i.enabled for i in items)
    # 选择“假如灰色项被计入”的编号（n+1 超出启用数）无效
    assert enabled_count < len(items)
    code, out = play(sc, ScriptedOracle(), [str(len(items))])
    assert INVALID_HINT in out


def test_invalid_inputs_do_not_advance() -> None:
    sc = load_sc()
    inputs, _, texts = plan(sc, [P + "read_board"], ScriptedOracle())
    bad = ["abc", "0", "99", "", "  ", "-1", "１"]
    code1, clean = play(sc, ScriptedOracle(), inputs)
    code2, noisy = play(sc, ScriptedOracle(), [*bad, *inputs])
    assert code1 == code2 == 0
    assert noisy.count(INVALID_HINT) == len(bad)
    # 无效输入后叙事文本不重复，状态未推进：有效输入产生同样的回合文本
    for t in texts[1]:
        assert noisy.count(t) == clean.count(t)
    opening = texts[0][0]
    assert noisy.count(opening) == 1


def test_quit_cancel_and_confirm() -> None:
    sc = load_sc()
    inputs, _, texts = plan(sc, [P + "read_board"], ScriptedOracle())
    code, out = play(sc, ScriptedOracle(), ["q", "n", *inputs])
    assert QUIT_CONFIRM in out
    assert code == 0
    assert_in_order(out, texts[1])  # 取消后仍可继续
    code, out = play(sc, ScriptedOracle(), ["Q", "y", *inputs])
    assert code == 0
    assert not any(t in out for t in texts[1])  # 未推进
    assert not any(line.startswith("【结局") for line in out)


def test_eof_is_quit() -> None:
    code, out = play(load_sc(), ScriptedOracle(), [])
    assert code == 0
    assert not any(line.startswith("【结局") for line in out)


def test_ending_names_cover_all() -> None:
    from aimud.contracts.enums import EndingType

    assert set(ENDING_NAMES) == set(EndingType)


def test_determinism_reference_oracle() -> None:
    sc = load_sc()
    inputs = ["1", "1", "1", "2", "1", "1", "1", "1", "2", "3", "1", "1"]
    a = play(sc, ReferenceOracle(7), inputs)
    b = play(sc, ReferenceOracle(7), inputs)
    assert a == b


def test_fault_exit_code_2() -> None:
    sc = load_sc()
    oracle = ScriptedOracle({"AC_archive__read_ledger": Outcome.partial})
    inputs, _, _ = plan(sc, [P + "to_archive"], ScriptedOracle())
    import aimud.interpreter as interp
    from aimud.contracts.state import build_index

    idx = build_index(sc)
    s = interp.step(sc, idx, interp.initial_state(sc, idx), P + "to_archive", oracle).state
    enabled = [i.action for i in interp.menu(sc, idx, s) if i.enabled]
    inputs.append(str(enabled.index("AC_archive__read_ledger") + 1))
    code, out = play(sc, oracle, inputs)
    assert code == 2
    assert any(line.startswith(f"运行时故障：{F_ORACLE_CONTRACT}") for line in out)


def test_default_output_has_no_debug_or_numbers() -> None:
    sc = load_sc()
    inputs, _, _ = plan(sc, TRUE_PATH, ScriptedOracle())
    _, out = play(sc, ScriptedOracle(), inputs)
    blob = "\n".join(out)
    for bad in ("[debug]", "RQ_", "risk", "CS_", "DP_"):
        assert bad not in blob


def test_debug_mode_blocks() -> None:
    sc = load_sc()
    inputs, _, _ = plan(sc, [P + "read_board"], ScriptedOracle())
    _, out = play(sc, ScriptedOracle(), inputs, debug=True)
    dbg = [line for line in out if line.startswith("[debug]")]
    assert any("completed_ticks=" in line for line in dbg)
    assert any("scene=SC_platform" in line for line in dbg)
    assert any("CS_dread=" in line for line in dbg)
    assert any("KN_ledger_names" in line for line in dbg)
    assert any("outcome=" in line for line in dbg)
    assert any("trace=" in line for line in dbg)
