"""``python -m aimud.sim check`` 的端到端测试（F1 微型剧本，小局数）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from aimud.contracts.config import MetricsConfig
from aimud.contracts.issues import Report
from aimud.sim.__main__ import main

MICRO = Path(__file__).resolve().parents[2] / "fixtures" / "micro"
SCENARIO = str(MICRO / "scenario.json")
SCALE = str(MICRO / "scale.json")
METRICS = str(MICRO / "metrics.json")
BASE = ["check", SCENARIO, "--scale", SCALE, "--metrics", METRICS, "--runs", "20"]

SIM_NAMES = (
    "option_density",
    "info_drought_p90",
    "knowledge_gap",
    "informed_true_rate",
    "ending_diversity",
    "route_diversity",
)


@pytest.fixture(scope="module")
def json_runs(tmp_path_factory: pytest.TempPathFactory) -> tuple[int, str, str]:
    """同一命令跑两次 --json，缓存 (退出码, 输出1, 输出2)。"""
    import contextlib
    import io

    outs: list[str] = []
    code = 0
    for _ in range(2):
        buf = io.StringIO()
        buf.reconfigure = lambda **_: None  # type: ignore[attr-defined]
        with contextlib.redirect_stdout(buf):
            code = main([*BASE, "--json"])
        outs.append(buf.getvalue())
    return code, outs[0], outs[1]


def test_json_ok_and_reproducible(json_runs: tuple[int, str, str]) -> None:
    code, a, b = json_runs
    assert code == 0
    assert a == b
    report = Report.model_validate_json(a)
    assert report.passed
    names = [n for n, _ in report.stats]
    for n in SIM_NAMES:
        assert n in names
    for p in ("random", "greedy", "informed", "speedrunner"):
        assert f"sim.{p}.true_rate" in names
        assert f"sim.{p}.mean_turns" in names


def test_text_output(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(BASE) == 0
    out = capsys.readouterr().out
    for n in SIM_NAMES:
        assert n in out
    assert "结果：通过" in out
    assert out.rstrip().splitlines()[-1].startswith("耗时：")


def test_threshold_violation_exit_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    m = json.loads(Path(METRICS).read_text(encoding="utf-8"))
    m["thresholds"] = [{"name": "option_density", "kind": "hard", "min": 1000.0}]
    mp = tmp_path / "metrics.json"
    mp.write_text(json.dumps(m), encoding="utf-8")
    code = main(["check", SCENARIO, "--scale", SCALE, "--metrics", str(mp), "--runs", "20"])
    assert code == 1
    assert "E_METRIC_OPTION_DENSITY" in capsys.readouterr().out


def test_bad_json_skips_simulation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{ not json", encoding="utf-8")
    code = main(["check", str(bad), "--scale", SCALE, "--metrics", METRICS, "--runs", "20"])
    out = capsys.readouterr().out
    assert code == 1
    assert "结果：未通过" in out
    assert "耗时：validate" in out
    assert "random" not in out.split("耗时：")[1]
    assert "sim." not in out


@pytest.mark.parametrize("runs", [0, -1])
def test_nonpositive_runs(runs: int, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(ValidationError):
        MetricsConfig.model_validate({"tier": "small", "thresholds": [], "sim_runs": runs})
    assert main([*BASE[:-1], str(runs)]) != 0
    assert "--runs" in capsys.readouterr().err


def test_merged_thresholds(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    m = json.loads(Path(METRICS).read_text(encoding="utf-8"))
    m["thresholds"] = [
        {"name": "typo", "kind": "soft"},
        {"name": "route_diversity", "kind": "hard"},
        {"name": "mid_divergence", "kind": "soft"},
        {"name": "clock_pressure", "kind": "hard"},
    ]
    mp = tmp_path / "metrics.json"
    mp.write_text(json.dumps(m), encoding="utf-8")
    assert (
        main(["check", SCENARIO, "--scale", SCALE, "--metrics", str(mp), "--runs", "1", "--json"])
        == 1
    )
    report = Report.model_validate_json(capsys.readouterr().out)
    assert [(i.code, i.layer, i.refs) for i in report.issues if i.severity == "error"] == [
        ("E_METRIC_UNKNOWN", "LOAD", ["typo"]),
        ("E_METRIC_MISSING", "V4", ["route_diversity"]),
    ]
