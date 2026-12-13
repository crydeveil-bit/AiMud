"""发行模式只显示玩家能看到的文本，常驻命令不占编号、不推进存档。"""

from pathlib import Path

import pytest
from runtime_helpers import Game, assert_in_order

from aimud.contracts.freeze import ScenarioLoadError
from aimud.contracts.issues import E_VERSION_LOCK
from aimud.interpreter import render_turn, resolve_text
from aimud.runtime.game import ABANDON_CONFIRM, COMMANDS, SEPARATOR

P = "AC_platform__"


def test_commands_do_not_create_steps_or_leak_private_fields(tmp_path: Path) -> None:
    game = Game(tmp_path)
    start = game.save.model_dump_json()
    assert (
        game.run("帮助", "笔记本", "状态", "携带", "回顾", "存档", "读档", "9" * 5000, "退出")
        == "quit"
    )
    assert game.save.model_dump_json() == start
    assert COMMANDS in game.out and "还没有获得线索。" in game.out
    status = game.out.index("【状态】")
    lines = game.out[status + 1 : game.out.index(SEPARATOR, status)]
    assert "平静" in lines and all(not c.isdigit() for c in "".join(lines))
    assert "没有携带物品。" in game.out
    assert any("进度已自动保存" in line for line in game.out)
    assert "已读取最新进度。" in game.out
    assert not any(raw in "\n".join(game.out) for raw in ("SC_", "KN_", "RQ_", "DP_", "CS_", "FC_"))
    assert len(game.path.read_text().splitlines()) == 1


def test_confirm_or_cancel_abandon_and_eof(tmp_path: Path) -> None:
    game = Game(tmp_path)
    assert game.run("放弃", "n", P + "read_board") == "quit"
    assert ABANDON_CONFIRM in game.out and "已取消放弃。" in game.out
    before = game.save
    assert game.run("放弃") == "quit"
    assert game.run("放弃", "是") == "abandon"
    assert game.save == before


def test_modifier_is_shown_immediately_after_result_and_survives_reload(tmp_path: Path) -> None:
    game = Game(tmp_path, equipped=True)
    game.run("携带", P + "count_shoes", "携带", "读档", "携带", "退出")
    session = game.session()
    log = session.logs[0]
    assert log.modifiers_applied[0].uses_left_after == 0
    text = resolve_text(game.package.play, log.rendered[0])
    i = game.out.index(text)
    assert game.out[i + 1] == "[护符生效，余 0 次]"
    assert_in_order(
        game.out,
        ["· 护符（余 1 次）", text, "· 护符（余 0 次）", "已读取最新进度。", "· 护符（余 0 次）"],
    )
    assert game.save.numeric_state == [0]


def test_journal_first_grant_order_after_resume(tmp_path: Path) -> None:
    game = Game(tmp_path)
    game.run(P + "count_shoes", P + "read_board", "退出")
    game.run("读档", "笔记本", "退出")
    session = game.session()
    entries = {k.id: k.journal for k in game.package.play.qualities.knowledge}
    expected = [f"· {entries[k]}" for log in session.logs for k in log.knowledge_granted]
    assert len(expected) >= 2
    index = game.out.index("【笔记本】")
    assert game.out[index + 1 : game.out.index(SEPARATOR, index)] == expected


def test_recap_replays_only_last_three_with_arrivals_and_actual_edges(tmp_path: Path) -> None:
    game = Game(tmp_path)
    game.run(P + "read_board", P + "examine_stairs", P + "descend", "AC_well__measure_rope", "退出")
    game.run("读档", "回顾", "退出")
    start = game.out.index("【回顾】")
    recap = game.out[start : game.out.index("【笔记本】", start)]
    assert "当前目标　查明失踪者的姓名。" in recap
    (edge,) = [line for line in recap if " → " in line]
    assert edge.startswith("地点 1") and " → 地点 2" in edge
    session = game.session()
    actual = [s for s in recap[recap.index("最近回合") + 1 :] if s]
    sc = game.package.play
    expected = [
        resolve_text(sc, ref)
        for i in range(1, 4)
        for ref in render_turn(sc, session.idx, session.steps[i - 1].state, session.steps[i])
    ]
    assert actual == expected
    assert game.run("AC_well__call_stationmaster") == "ended"
    assert "【结局：真结局】" in game.out


def test_version_mismatch_prevents_abandon_or_logging(tmp_path: Path) -> None:
    game = Game(tmp_path)
    game.save = game.save.model_copy(update={"rules_version": "other"})
    with pytest.raises(ScenarioLoadError) as exc:
        game.run("放弃", "y")
    assert exc.value.code == E_VERSION_LOCK
    assert not game.path.exists()
