"""E3 本地对局 JSONL、计时边界与离线统计。"""

import json
from pathlib import Path

import pytest
from runtime_helpers import Game

from aimud.interpreter import menu
from aimud.runtime.logs import Turn, read_log
from aimud.tools.playstats import main, summarize

P = "AC_platform__"


def test_header_turn_fields_and_replay_never_appends(tmp_path: Path) -> None:
    game = Game(tmp_path)
    game.run(P + "count_shoes", "存档", "读档", "退出")
    raw = game.path.read_bytes()
    assert len(raw.splitlines()) == 2
    header, rows = read_log(game.path)
    assert header.scenario_id == game.package.play.meta.id
    assert header.run_id == game.save.run_id and header.entry_context == game.save.entry_context
    assert header.source_sha256 == game.package.source_sha256
    assert header.package_sha256 == game.save.package_sha256
    assert header.catalog_version == game.catalog.version
    assert header.rules_version == game.config.version
    assert header.executor_version and header.contracts_version == game.save.contracts_version
    (row,) = rows
    session = game.session()
    log = session.logs[0]
    assert row.menu == menu(game.package.play, session.idx, session.initial)
    assert any(not m.enabled for m in row.menu)
    assert row.trace == log.trace and row.action == log.action
    assert row.turn == 1 and row.knowledge_granted == log.knowledge_granted
    assert row.scene_before == log.scene_before and row.scene_after == log.scene_after
    game.run("回顾", "读档", "笔记本", "退出")
    assert game.path.read_bytes() == raw
    game.run(P + "read_board", "退出")
    assert [r.turn for r in read_log(game.path)[1]] == [1, 2]


def test_active_time_boundaries_and_display_action(tmp_path: Path) -> None:
    game = Game(tmp_path)
    game.run(
        ("帮助", 30),
        ("读档", 15),
        ("暂停", 0.5),
        ("", 3600),
        (P + "to_archive", 2.25),
        ("退出", 100),
    )
    game.elapsed += 300
    game.run(("放弃", 1), ("n", 120), ("AC_archive__look_portrait", 0.25), "退出")
    _, (first, second) = read_log(game.path)
    assert first.active_ms == 2750
    assert second.time_cost == 0 and second.active_ms == 1250
    assert first.scene_after == second.scene_before == "SC_archive"
    saved = game.session()
    assert len(saved.steps) == 2 and saved.steps[0].state.step == saved.state.step
    stats = summarize([game.path])
    assert stats["turns"] == 1 and stats["display_actions"] == 1 and stats["active_ms"] == 4000


def test_offline_accuracy_requires_matching_source(tmp_path: Path, capsys) -> None:
    first = Game(tmp_path, run_id="a")
    second = Game(tmp_path, run_id="b")
    for game, answer in ((first, "stationmaster"), (second, "child")):
        assert game.run(P + "examine_stairs", P + "descend", "AC_well__call_" + answer) == "ended"
    bare = summarize([first.path, second.path])
    assert bare["runs"] == 2 and bare["turns"] == 6
    assert bare["accuracy"] is None
    source = tmp_path / "full.json"
    source.write_text(first.frozen.model_dump_json(), encoding="utf-8")
    assert main([str(tmp_path), "--source", str(source)]) == 0
    stats = json.loads(capsys.readouterr().out)
    assert stats["choices"] == 2 and stats["correct"] == 1 and stats["accuracy"] == 0.5
    assert sum(stats["endings"].values()) == 2
    unchanged = first.path.read_bytes()
    assert first.run() == "ended"
    assert first.path.read_bytes() == unchanged


@pytest.mark.parametrize("bad", [True, -1, float("inf"), float("nan")])
def test_reject_invalid_timing(tmp_path: Path, bad: object) -> None:
    game = Game(tmp_path)
    game.run(P + "read_board")
    raw = json.loads(game.path.read_bytes().splitlines()[1])
    with pytest.raises(ValueError):
        Turn.model_validate({**raw, "active_ms": bad})


def test_reject_duplicate_runs_or_out_of_order_turns(tmp_path: Path) -> None:
    game = Game(tmp_path)
    game.run(P + "read_board")
    with pytest.raises(ValueError, match="重复局号"):
        summarize([game.path, game.path])
    with game.path.open("ab") as stream:
        stream.write(game.path.read_bytes().splitlines(keepends=True)[1])
    with pytest.raises(ValueError, match="序号"):
        summarize([game.path])
