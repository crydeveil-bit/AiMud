"""``validate`` / ``issues_from_validation_error`` / ``load_and_validate`` / CLI。

为了把本模块与并行开发的 ``static.py`` / 插件隔离：除 F1 的整体用例外，小剧本用例用
``monkeypatch`` 把 ``aimud.validator.core.static_checks`` 换成返回 [] 的函数，并用空插件。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pydantic
import pytest
import vcore_helpers as h

import aimud.validator as pkg
from aimud.contracts.config import MetricsConfig, MetricThreshold, ScaleConfig
from aimud.contracts.enums import ScaleTier, Severity
from aimud.contracts.freeze import freeze
from aimud.contracts.issues import (
    E_DEAD_ACTION,
    E_DEAD_ENDING,
    E_DEAD_EVENT,
    E_DEAD_SCENE,
    E_DOOM_UNCONTROLLED,
    E_FAULT_REACHABLE,
    E_GREY_FOREVER,
    E_HASH_MISMATCH,
    E_NO_SAFE_ENDING,
    E_OUTCOME_KEYS,
    E_SCHEMA,
    E_SCHEMA_VERSION,
    E_STATE_BUDGET,
    E_TRUE_END_UNREACHABLE,
    W_DEAD_DISPLAY,
    Issue,
)
from aimud.contracts.scenario import Provenance, Scenario
from aimud.validator import core
from aimud.validator.__main__ import main
from aimud.validator.core import issues_from_validation_error, load_and_validate, validate


@pytest.fixture
def no_static(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(core, "static_checks", lambda sc, scale, catalog=None: [])
    monkeypatch.setattr(core, "_make_plugin", lambda sc, scale: h.NullPlugin(scale))


def codes(report: object) -> list[str]:
    return [i.code for i in report.issues]  # type: ignore[attr-defined]


_DEAD = {E_DEAD_SCENE, E_DEAD_ACTION, E_GREY_FOREVER, E_DEAD_EVENT, E_DEAD_ENDING, W_DEAD_DISPLAY}


def pcodes(report: object) -> list[str]:
    """除死代码以外的码（这些小剧本为了手算简单，常带死结局 / 死事件）。"""
    return [c for c in codes(report) if c not in _DEAD]


def run(d: h.D, metrics: MetricsConfig = h.NO_METRICS, scale: ScaleConfig = h.PERMISSIVE_SCALE):  # type: ignore[no-untyped-def]
    sc, _ = h.build(d)
    return validate(sc, scale, metrics, h.NullPlugin(scale))


# ---------------------------------------------------------------- 小剧本：S4 / S2 / S5 的复刻


def tight_s4(**kw: bool) -> h.D:
    """ticks=4：walk → (cross | wait) → exit；wait 置 flag。b1 的 wait 是超时型注定转移。"""
    return h.mk(
        {
            "SC_a": [h.action("AC_a__walk", effects=[h.e_move("SC_b")])],
            "SC_b": [
                h.action("AC_b__cross", time=2, effects=[h.e_move("SC_c")]),
                h.action("AC_b__wait", effects=[h.e_flag("FL_rev", True)]),
            ],
            "SC_c": [h.action("AC_c__exit", effects=[h.e_end("ED_safe")])],
        },
        ticks=4,
        **kw,
    )


def healthy() -> h.D:
    """三结局都可达、无死代码：solve → 真结局，flee → 幸存，wait 到时钟终点 → 失败。"""
    return h.mk(
        {
            "SC_a": [
                h.action("AC_a__solve", effects=[h.e_end("ED_true")]),
                h.action("AC_a__flee", effects=[h.e_end("ED_safe")]),
                h.action("AC_a__wait"),
            ]
        },
        ticks=3,
    )


def no_safe() -> h.D:
    return h.mk(
        {
            "SC_a": [
                h.action(
                    "AC_a__gamble",
                    check=["success", "failure"],
                    outcomes={"success": [h.e_end("ED_safe")], "failure": [h.e_end("ED_fail")]},
                ),
                h.action("AC_a__wait"),
            ]
        },
        ticks=3,
    )


def two_gambles() -> h.D:
    return h.mk(
        {
            "SC_a": [
                h.action(
                    "AC_a__g1",
                    check=["success", "failure"],
                    outcomes={"success": [h.e_move("SC_b")], "failure": [h.e_end("ED_fail")]},
                )
            ],
            "SC_b": [
                h.action(
                    "AC_b__g2",
                    check=["success", "failure"],
                    outcomes={"success": [h.e_end("ED_true")], "failure": [h.e_end("ED_fail")]},
                )
            ],
        },
        ticks=4,
    )


# ---------------------------------------------------------------- 确定性


def test_validate_deterministic_on_f1() -> None:
    sc, scale, mets = h.load_f1()
    first, _ = h.f1_validated()
    second, _ = validate(sc, scale, mets, h.NullPlugin(scale))
    assert first.model_dump_json() == second.model_dump_json()


def test_report_deterministic_across_hash_seeds(tmp_path: Path) -> None:
    """不同 PYTHONHASHSEED 下报告逐字节相同（防止对 set 迭代顺序的依赖）。"""
    outs = []
    script = (
        "import sys, json; sys.path.insert(0, sys.argv[1])\n"
        "import vcore_helpers as h\n"
        "from aimud.validator import core\n"
        "core.static_checks = lambda sc, scale, catalog=None: []\n"
        "from test_core import tight_s4, no_safe\n"
        "for d in (tight_s4(omen_last=True), no_safe()):\n"
        "    sc, _ = h.build(d)\n"
        "    r, _ = core.validate(sc, h.PERMISSIVE_SCALE, h.NO_METRICS, h.NULL_PLUGIN)\n"
        "    print(r.model_dump_json())\n"
    )
    here = str(Path(__file__).parent)
    for seed in ("1", "2", "12345"):
        env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONIOENCODING": "utf-8"}
        r = subprocess.run(
            [sys.executable, "-c", script, here],
            capture_output=True,
            env=env,
            check=True,
            encoding="utf-8",
        )
        outs.append(r.stdout)
    assert outs[0] == outs[1] == outs[2]
    assert "state_count" in outs[0]


def test_f1_passes_with_stub_plugin() -> None:
    report, analysis = h.f1_validated()
    assert analysis is not None
    assert not [i for i in report.issues if i.layer == "V4" and i.severity == Severity.error]
    names = [n for n, _ in report.stats]
    assert names[:4] == [
        "state_count",
        "transition_count",
        "fault_branch_count",
        "synthetic_state_count",
    ]


# ---------------------------------------------------------------- 流程：V3 门禁、预算


def test_v3_error_short_circuits(monkeypatch: pytest.MonkeyPatch) -> None:
    err = Issue(code="E_X", severity=Severity.error, message="m", refs=[], layer="V3")
    monkeypatch.setattr(core, "static_checks", lambda sc, scale, catalog=None: [err])
    sc, _ = h.build(tight_s4())
    report, analysis = validate(sc, h.PERMISSIVE_SCALE, h.NO_METRICS, h.NULL_PLUGIN)
    assert analysis is None
    assert report.issues == [err]
    assert report.stats == []
    assert report.scenario_id == "vcore_test"


def test_plugin_static_error_short_circuits(no_static: None) -> None:
    class P(h.NullPlugin):
        def static_checks(self, sc: Scenario) -> list[Issue]:
            return [Issue(code="E_P", severity=Severity.error, message="m", refs=[], layer="V3")]

    sc, _ = h.build(tight_s4())
    report, analysis = validate(sc, h.PERMISSIVE_SCALE, h.NO_METRICS, P())
    assert analysis is None
    assert codes(report) == ["E_P"]


def test_warnings_do_not_block_search(monkeypatch: pytest.MonkeyPatch) -> None:
    w = Issue(code="W_X", severity=Severity.warning, message="m", refs=[], layer="V3")
    monkeypatch.setattr(core, "static_checks", lambda sc, scale, catalog=None: [w])
    sc, _ = h.build(tight_s4())
    report, analysis = validate(sc, h.PERMISSIVE_SCALE, h.NO_METRICS, h.NULL_PLUGIN)
    assert analysis is not None
    assert codes(report)[0] == "W_X"


def test_state_budget_exceeded_in_search(no_static: None) -> None:
    scale = h.PERMISSIVE_SCALE.model_copy(update={"state_budget_per_act": 5})
    report, analysis = run(tight_s4(), scale=scale)
    assert analysis is None
    assert codes(report) == [E_STATE_BUDGET]
    assert dict(report.stats)["state_count"] == 6
    assert not report.passed


def test_state_budget_exceeded_by_synthetic_states(no_static: None) -> None:
    n = len(h.run_search(tight_s4()).nodes)
    # tight_s4 的注定转移需要 3 个合成状态（见 test_properties::s4）
    scale = h.PERMISSIVE_SCALE.model_copy(update={"state_budget_per_act": n + 2})
    report, analysis = run(tight_s4(), scale=scale)
    assert analysis is None
    assert codes(report)[-1] == E_STATE_BUDGET  # 之前产生的问题（死代码等）保留
    scale = h.PERMISSIVE_SCALE.model_copy(update={"state_budget_per_act": n + 3})
    report, analysis = run(tight_s4(), scale=scale)
    assert analysis is not None
    assert dict(report.stats)["synthetic_state_count"] == 3


def test_budget_exactly_at_limit_is_fine(no_static: None) -> None:
    n = len(h.run_search(tight_s4()).nodes)
    scale = h.PERMISSIVE_SCALE.model_copy(update={"state_budget_per_act": n + 3})
    _, analysis = run(tight_s4(), scale=scale)
    assert analysis is not None
    assert analysis.state_count == n


# ---------------------------------------------------------------- V4 问题


def test_property_issues(no_static: None) -> None:
    report, analysis = run(no_safe())
    assert analysis is not None
    assert pcodes(report) == [E_TRUE_END_UNREACHABLE, E_NO_SAFE_ENDING]
    assert all(i.layer == "V4" and i.severity == Severity.error for i in report.issues)
    assert not report.passed


def test_no_property_issues_on_healthy(no_static: None) -> None:
    report, _ = run(two_gambles())
    # 两连赌：真结局可达，但保底不成立
    assert pcodes(report) == [E_NO_SAFE_ENDING]


def test_doom_uncontrolled_issue_has_trace(no_static: None) -> None:
    d = h.mk(
        {
            "SC_a": [
                h.action("AC_a__trap", effects=[h.e_move("SC_b")]),
                h.action("AC_a__finish", effects=[h.e_end("ED_safe")]),
            ],
            "SC_b": [h.action("AC_b__wait")],
        },
        ticks=5,
    )
    report, _ = run(d)
    iss = [i for i in report.issues if i.code == E_DOOM_UNCONTROLLED]
    assert len(iss) == 1
    assert iss[0].refs == ["AC_a__trap"]
    assert iss[0].trace is not None
    assert [t.action for t in iss[0].trace] == ["AC_a__trap"]
    assert iss[0].trace[0].answers == ()


def test_fault_reachable_with_trace_and_dedup(no_static: None) -> None:
    # SC_b 的 bad 在 failure 分支 exit_interrupt（不在打断中 → F_NOT_IN_INTERRUPT）；
    # 同一 (故障码, 行为) 只报一次，即使有两个到达 bad 的状态
    d = h.mk(
        {
            "SC_a": [
                h.action("AC_a__go1", effects=[h.e_move("SC_b")]),
                h.action("AC_a__go2", effects=[h.e_move("SC_b"), h.e_flag("FL_rev", True)]),
            ],
            "SC_b": [
                h.action(
                    "AC_b__bad",
                    check=["success", "failure"],
                    outcomes={
                        "success": [h.e_end("ED_safe")],
                        "failure": [{"type": "exit_interrupt"}],
                    },
                )
            ],
        },
        ticks=4,
    )
    report, analysis = run(d)
    assert analysis is not None
    faults = [i for i in report.issues if i.code == E_FAULT_REACHABLE]
    assert len(faults) == 1
    f = faults[0]
    assert f.refs[0] == "AC_b__bad"
    assert "F_NOT_IN_INTERRUPT" in f.message
    assert f.trace is not None
    assert [t.action for t in f.trace] == ["AC_a__go1", "AC_b__bad"]
    assert f.trace[-1].answers == (("check:AC_b__bad", "failure"),)
    assert dict(report.stats)["fault_branch_count"] == 2.0
    # 故障分支保留答案，目标为空。
    faulty = [e for k in tuple(analysis.keys()) for e in analysis.edges(k) if e.fault]
    assert len(faulty) == 2
    assert all(e.target is None and e.trace == f.trace[-1].answers for e in faulty)
    assert f.trace[0].entry_context == analysis.entry_keys[0][0]
    assert f.trace[-1].entry_context is None


def test_dead_code_issues_in_declaration_order(no_static: None) -> None:
    d = h.mk(
        {
            "SC_a": [
                h.action("AC_a__go", effects=[h.e_end("ED_safe")]),
                h.action("AC_a__hidden", visible=h.c_has("KN_b")),  # 永不可见
                h.action("AC_a__grey", enabled=h.c_has("KN_b")),  # 可见但永不可选
                h.display("AC_a__look"),
                h.display("AC_a__peek", visible=h.c_has("KN_b")),  # 纯展示、永不可见
            ],
            "SC_x": [h.action("AC_x__never")],  # 不可达场景
        },
        ticks=3,
        events=[
            {
                "id": "EV_dead",
                "kind": "conditional",
                "when": h.c_has("KN_b"),
                "trigger_mode": "once",
                "effects": [],
                "cost_tags": [],
                "disposition_tags": [],
                "is_doom_omen": False,
                "narration_seed": "种子",
                "text": h.variants("事件。"),
            }
        ],
    )
    report, _ = run(d)
    got = [
        (i.code, i.refs[0], i.severity)
        for i in report.issues
        if i.code not in (E_NO_SAFE_ENDING, E_TRUE_END_UNREACHABLE)
    ]
    # 顺序：场景 → 行为（场景与声明顺序）→ 事件 → 结局；EV_last 与失败结局也是死的
    assert got == [
        (E_DEAD_SCENE, "SC_x", Severity.error),
        (E_DEAD_ACTION, "AC_a__hidden", Severity.error),
        (E_GREY_FOREVER, "AC_a__grey", Severity.error),
        (W_DEAD_DISPLAY, "AC_a__peek", Severity.warning),
        (E_DEAD_ACTION, "AC_x__never", Severity.error),
        (E_DEAD_EVENT, "EV_last", Severity.error),
        (E_DEAD_EVENT, "EV_dead", Severity.error),
        (E_DEAD_ENDING, "ED_true", Severity.error),
        (E_DEAD_ENDING, "ED_fail", Severity.error),
    ]


# ---------------------------------------------------------------- 指标


def _th(name: str, kind: str, lo: float | None = None, hi: float | None = None) -> MetricThreshold:
    return MetricThreshold(name=name, kind=kind, min=lo, max=hi)  # type: ignore[arg-type]


def mcfg(*ths: MetricThreshold) -> MetricsConfig:
    return MetricsConfig(tier=ScaleTier.small, thresholds=ths, technical=True)


def metric_scenario() -> h.D:
    """tight_s4 + 一个纯展示行为 + 一个带 heavy 代价且授予知识的行为（用于 cost_dilemmas）。

    非展示行为 5 个：walk、cross、wait、exit、probe；纯展示 1 个；总 6 个。
    action_changed 为真的非展示行为：wait（置 flag）、probe（授予知识）→ meaningful_ratio = 2/5。
    display_ratio = 1/6。cost_dilemmas = 1（probe）。
    """
    d = tight_s4()
    sc_a = d["scenes"][0]["actions"]
    sc_a.append(h.display("AC_a__look"))
    probe = h.action("AC_a__probe", effects=[h.e_grant("KN_a")])
    probe["outcomes"][0][1]["cost_tags"] = [{"var": "CS_a", "intensity": "heavy"}]
    sc_a.append(probe)
    d["qualities"]["tiered"] = [
        {
            "id": "CS_a",
            "kind": "cost",
            "cost_class": "CC_body",
            "tiers": [{"index": i, "name": f"档{i}"} for i in range(3)],
            "initial": 0,
            "cross_events": [],
            "note": "代价",
        }
    ]
    return d


def test_metric_values(no_static: None) -> None:
    report, _ = run(metric_scenario())
    stats = dict(report.stats)
    assert stats["meaningful_ratio"] == pytest.approx(2 / 5)
    assert stats["display_ratio"] == pytest.approx(1 / 6)
    assert stats["cost_dilemmas"] == 1.0
    assert stats["timeout_silent_turns"] >= 0.0
    # 无 true_end：没有 clock_pressure；运气依赖 ∞：没有 luck_dependency 值
    assert "clock_pressure" not in stats
    assert "luck_dependency" not in stats
    # 指标顺序固定
    names = [n for n, _ in report.stats]
    order = ["meaningful_ratio", "display_ratio", "cost_dilemmas", "safe_min_turns"]
    assert [n for n in names if n in order] == order


def test_metric_clock_pressure_and_luck(no_static: None) -> None:
    # two_gambles：dist_true[s0] = 2，total_steps = 4×1 → 0.5；L(s0) = 2
    report, _ = run(two_gambles())
    stats = dict(report.stats)
    assert stats["clock_pressure"] == 0.5
    assert stats["luck_dependency"] == 2.0
    assert "safe_min_turns" not in stats  # 两连赌没有保底


def test_metric_thresholds_hard_and_soft(no_static: None) -> None:
    m = mcfg(
        _th("clock_pressure", "hard", 0.6, 0.9),  # 0.5 < 0.6 → 违规
        _th("luck_dependency", "hard", None, 2),  # 2 不超过 → 通过
        _th("meaningful_ratio", "soft", 0.99, None),  # 0 < 0.99 → 软违规
        _th("option_density", "hard", 3, 7),  # 不归 M2，忽略
        _th("display_ratio", "hard", None, 0.1),  # 0 ≤ 0.1 通过
    )
    report, _ = run(two_gambles(), metrics=m)
    got = [(i.code, i.severity, i.layer) for i in report.issues if "METRIC" in i.code]
    assert got == [
        ("E_METRIC_CLOCK_PRESSURE", Severity.error, "V4"),
        ("W_METRIC_MEANINGFUL_RATIO", Severity.warning, "V4"),
    ]


def test_metric_luck_infinite_violates_max(no_static: None) -> None:
    m = mcfg(_th("luck_dependency", "hard", None, 3), _th("safe_min_turns", "soft", 8, None))
    report, _ = run(no_safe(), metrics=m)
    got = [i.code for i in report.issues if "METRIC" in i.code]
    # L(s0)=∞ 超过 max=3 → 硬违规；safe_min_turns 无值（s0 不在 safe_win）→ 跳过
    assert got == ["E_METRIC_LUCK_DEPENDENCY"]
    assert "luck_dependency" not in dict(report.stats)


def test_metric_soft_safe_min_turns(no_static: None) -> None:
    m = mcfg(_th("safe_min_turns", "soft", 8, None), _th("timeout_silent_turns", "soft", None, 1))
    report, _ = run(tight_s4(), metrics=m)
    got = [i.code for i in report.issues if "METRIC" in i.code]
    # safe_min_turns = 3 < 8；timeout_silent_turns = 2 > 1
    assert got == ["W_METRIC_SAFE_MIN_TURNS", "W_METRIC_TIMEOUT_SILENT_TURNS"]
    assert {i.severity for i in report.issues if "METRIC" in i.code} == {Severity.warning}


# ---------------------------------------------------------------- 插件钩子


def test_plugin_graph_checks_receive_analysis_and_order(no_static: None) -> None:
    seen: dict[str, object] = {}

    class P(h.NullPlugin):
        def graph_checks(self, sc, idx, analysis):  # type: ignore[no-untyped-def]
            seen["analysis"] = analysis
            return [Issue(code="E_PG", severity=Severity.error, message="m", refs=[], layer="V4")]

    sc, _ = h.build(no_safe())
    report, analysis = validate(
        sc, h.PERMISSIVE_SCALE, mcfg(_th("luck_dependency", "hard", None, 3)), P()
    )
    assert seen["analysis"] is analysis
    # 顺序 = 产生顺序：性质问题 → 插件图检查 → 指标
    assert pcodes(report) == [
        E_TRUE_END_UNREACHABLE,
        E_NO_SAFE_ENDING,
        "E_PG",
        "E_METRIC_LUCK_DEPENDENCY",
    ]


# ---------------------------------------------------------------- issues_from_validation_error


def _validation_error(d: h.D) -> pydantic.ValidationError:
    with pytest.raises(pydantic.ValidationError) as ei:
        Scenario.model_validate(d)
    return ei.value


def test_issues_from_v2_error() -> None:
    d = tight_s4()
    d["scenes"][0]["actions"][0]["outcomes"] = []  # 缺 success → E_OUTCOME_KEYS
    iss = issues_from_validation_error(_validation_error(d))
    assert [i.code for i in iss] == [E_OUTCOME_KEYS]
    assert iss[0].layer == "V2"
    assert iss[0].severity == Severity.error
    assert iss[0].refs == ["scenes.0.actions.0"]
    assert iss[0].trace is None


def test_issues_from_v1_errors() -> None:
    d = tight_s4()
    d["meta"]["schema_version"] = "9.9"
    del d["meta"]["title"]
    iss = issues_from_validation_error(_validation_error(d))
    by = {i.code: i for i in iss}
    assert set(by) == {E_SCHEMA, E_SCHEMA_VERSION}
    assert by[E_SCHEMA_VERSION].layer == "V1"
    assert by[E_SCHEMA].layer == "V1"
    assert by[E_SCHEMA].refs == ["meta.title"]  # Pydantic 内建 missing → E_SCHEMA


# ---------------------------------------------------------------- load_and_validate


def _write(path: Path, d: object) -> Path:
    path.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return path


def test_load_and_validate_ok(tmp_path: Path, no_static: None) -> None:
    p = _write(tmp_path / "s.json", healthy())
    report, analysis = load_and_validate(p, h.PERMISSIVE_SCALE, h.NO_METRICS)
    assert analysis is not None
    assert report.scenario_id == "vcore_test"
    assert report.passed


def test_load_and_validate_bad_json(tmp_path: Path) -> None:
    p = tmp_path / "broken.json"
    p.write_text("{ not json", encoding="utf-8")
    report, analysis = load_and_validate(p, h.PERMISSIVE_SCALE, h.NO_METRICS)
    assert analysis is None
    assert report.scenario_id == "broken.json"
    assert codes(report) == [E_SCHEMA]
    assert report.issues[0].layer == "V1"


def test_load_and_validate_pydantic_error(tmp_path: Path) -> None:
    d = tight_s4()
    d["scenes"][0]["actions"][0]["outcomes"] = []
    p = _write(tmp_path / "bad.json", d)
    report, analysis = load_and_validate(p, h.PERMISSIVE_SCALE, h.NO_METRICS)
    assert analysis is None
    assert report.scenario_id == "vcore_test"  # 读得到 meta.id 就用它
    assert codes(report) == [E_OUTCOME_KEYS]


def test_load_and_validate_frozen(tmp_path: Path, no_static: None) -> None:
    sc, _ = h.build(healthy())
    prov = Provenance(
        layer_hashes=[],
        prompt_versions=[],
        model_ids=[],
        created_at="2026-12-12",
        contracts_version="2.0",
        validator_version="test",
    )
    frozen = freeze(sc, prov)
    good = _write(tmp_path / "frozen.json", json.loads(frozen.model_dump_json()))
    report, analysis = load_and_validate(good, h.PERMISSIVE_SCALE, h.NO_METRICS)
    assert analysis is not None
    assert report.passed
    tampered = json.loads(frozen.model_dump_json())
    tampered["scenario"]["meta"]["title"] = "被改过"
    bad = _write(tmp_path / "tampered.json", tampered)
    report, analysis = load_and_validate(bad, h.PERMISSIVE_SCALE, h.NO_METRICS)
    assert analysis is None
    assert codes(report) == [E_HASH_MISMATCH]
    assert report.issues[0].layer == "LOAD"
    assert report.scenario_id == "vcore_test"


def test_package_lazy_exports() -> None:
    assert pkg.validate is core.validate
    assert pkg.load_and_validate is core.load_and_validate
    assert pkg.issues_from_validation_error is core.issues_from_validation_error
    with pytest.raises(AttributeError):
        _ = pkg.nope  # type: ignore[attr-defined]


def test_package_lazy_export_plugin() -> None:
    from aimud.validator.plugins.investigation import InvestigationPlugin

    assert pkg.InvestigationPlugin is InvestigationPlugin


# ---------------------------------------------------------------- CLI


def test_cli_exit_codes_and_json(
    tmp_path: Path, no_static: None, capsys: pytest.CaptureFixture[str]
) -> None:
    good = _write(tmp_path / "good.json", healthy())
    scale = _write(tmp_path / "scale.json", json.loads(h.PERMISSIVE_SCALE.model_dump_json()))
    mets = _write(tmp_path / "metrics.json", json.loads(h.NO_METRICS.model_dump_json()))
    rc = main([str(good), "--scale", str(scale), "--metrics", str(mets), "--json"])
    out = capsys.readouterr().out
    assert rc == 0
    data = json.loads(out)
    assert data["scenario_id"] == "vcore_test"
    assert data["issues"] == []
    assert data["stats"][0][0] == "state_count"

    bad = _write(tmp_path / "nosafe.json", no_safe())
    rc = main([str(bad), "--scale", str(scale), "--metrics", str(mets)])
    out = capsys.readouterr().out
    assert rc == 1
    assert E_NO_SAFE_ENDING in out
    assert "[V4]" in out
    assert "state_count" in out


def test_cli_text_summary_has_trace_and_grouping(
    tmp_path: Path, no_static: None, capsys: pytest.CaptureFixture[str]
) -> None:
    d = h.mk(
        {
            "SC_a": [
                h.action("AC_a__trap", effects=[h.e_move("SC_b")]),
                h.action("AC_a__finish", effects=[h.e_end("ED_safe")]),
            ],
            "SC_b": [h.action("AC_b__wait")],
        },
        ticks=5,
    )
    p = _write(tmp_path / "doom.json", d)
    scale = _write(tmp_path / "scale.json", json.loads(h.PERMISSIVE_SCALE.model_dump_json()))
    rc = main(
        [
            str(p),
            "--scale",
            str(scale),
            "--metrics",
            str(_write(tmp_path / "m.json", json.loads(h.NO_METRICS.model_dump_json()))),
        ]
    )
    out = capsys.readouterr().out
    assert rc == 1
    assert "== error ==" in out
    assert f"[V4] {E_DOOM_UNCONTROLLED} (1)" in out
    assert "路径：AC_a__trap" in out
    assert "结果：未通过" in out


def test_cli_state_budget_via_scale_file(
    tmp_path: Path, no_static: None, capsys: pytest.CaptureFixture[str]
) -> None:
    p = _write(tmp_path / "s.json", tight_s4())
    scale = _write(
        tmp_path / "scale.json",
        {**json.loads(h.PERMISSIVE_SCALE.model_dump_json()), "state_budget_per_act": 3},
    )
    rc = main(
        [
            str(p),
            "--scale",
            str(scale),
            "--metrics",
            str(_write(tmp_path / "m.json", json.loads(h.NO_METRICS.model_dump_json()))),
            "--json",
        ]
    )
    assert rc == 1
    assert json.loads(capsys.readouterr().out)["issues"][0]["code"] == E_STATE_BUDGET


def test_cli_defaults_use_small_config(
    tmp_path: Path, no_static: None, capsys: pytest.CaptureFixture[str]
) -> None:
    p = _write(tmp_path / "s.json", tight_s4())
    rc = main([str(p), "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc in (0, 1)
    assert data["scenario_id"] == "vcore_test"


def test_cli_module_entry_subprocess(tmp_path: Path) -> None:
    p = tmp_path / "broken.json"
    p.write_text("{", encoding="utf-8")
    r = subprocess.run(
        [sys.executable, "-m", "aimud.validator", str(p)],
        capture_output=True,
        encoding="utf-8",
    )
    assert r.returncode == 1
    assert E_SCHEMA in r.stdout


# ---------------------------------------------------------------- 插件 scale 一致性


def test_validate_plugin_scale_match_ok(no_static: None) -> None:
    sc, _ = h.build(tight_s4())
    scale = h.PERMISSIVE_SCALE
    report, _ = validate(sc, scale, h.NO_METRICS, h.NullPlugin(scale))
    assert report is not None


def test_validate_plugin_scale_mismatch_raises(no_static: None) -> None:
    sc, _ = h.build(tight_s4())
    other = h.PERMISSIVE_SCALE.model_copy(update={"redundancy_key": 3})
    with pytest.raises(ValueError, match="scale"):
        validate(sc, h.PERMISSIVE_SCALE, h.NO_METRICS, h.NullPlugin(other))


def test_validate_plugin_without_scale_attribute_raises(no_static: None) -> None:
    class Bare:
        archetype = h.NullPlugin.archetype

        def static_checks(self, sc: Scenario) -> list[Issue]:
            return []

        def graph_checks(self, sc, idx, analysis):  # type: ignore[no-untyped-def]
            return []

        def informed_choice(self, sc, idx, s, candidates):  # type: ignore[no-untyped-def]
            return None

    sc, _ = h.build(tight_s4())
    with pytest.raises(ValueError, match="scale"):
        validate(sc, h.PERMISSIVE_SCALE, h.NO_METRICS, Bare())  # type: ignore[arg-type]
