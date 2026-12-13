"""命令行：``python -m aimud.sim check <scenario.json> [--scale] [--metrics] [--runs N] [--json]``。

先跑 validate（V1–V4）；通过后用四种策略各模拟 N 局，合并模拟指标与统计到同一份 Report。
耗时只在文本模式的最后一行输出，不进 Report，保证 ``--json`` 输出可逐字节复现。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from aimud.contracts.config import SMALL_METRICS, SMALL_SCALE, MetricsConfig, ScaleConfig
from aimud.contracts.enums import Archetype, EndingType
from aimud.contracts.freeze import load_frozen
from aimud.contracts.issues import Report
from aimud.contracts.scenario import Scenario
from aimud.contracts.simulation import Policy, RunRecord
from aimud.contracts.state import build_index
from aimud.oracle import make_reference_oracle
from aimud.sim.metrics import coverage_issues, sim_metrics
from aimud.sim.policies import (
    GreedyExplorerPolicy,
    InformedPolicy,
    RandomPolicy,
    SpeedrunnerPolicy,
)
from aimud.sim.runner import simulate
from aimud.validator.__main__ import format_report
from aimud.validator.core import load_and_validate
from aimud.validator.plugins.investigation import InvestigationPlugin


def _load_scenario(path: Path) -> Scenario:
    text = path.read_text(encoding="utf-8")
    data = json.loads(text)
    if isinstance(data, dict) and "scenario" in data and "sha256" in data:
        return load_frozen(text).scenario
    return Scenario.model_validate_json(text)


def _policy_stats(sc: Scenario, records: dict[str, list[RunRecord]]) -> list[tuple[str, float]]:
    """每种策略的真结局率与平均回合数（确定性）。"""
    true_ids = {e.id for e in sc.endings if e.type == EndingType.true_end}
    out: list[tuple[str, float]] = []
    for name, rs in records.items():
        if not rs:
            continue
        out.append((f"sim.{name}.true_rate", sum(1 for r in rs if r.ending in true_ids) / len(rs)))
        out.append((f"sim.{name}.mean_turns", sum(len(r.logs) for r in rs) / len(rs)))
    return out


def _check(args: argparse.Namespace) -> int:
    if args.runs is not None and args.runs < 1:
        print("--runs 必须至少为 1", file=sys.stderr)
        return 2
    scale = (
        ScaleConfig.model_validate_json(args.scale.read_text(encoding="utf-8"))
        if args.scale
        else SMALL_SCALE
    )
    metrics = (
        MetricsConfig.model_validate_json(args.metrics.read_text(encoding="utf-8"))
        if args.metrics
        else SMALL_METRICS
    )
    runs: int = args.runs if args.runs is not None else metrics.sim_runs

    t0 = time.perf_counter()
    report, analysis = load_and_validate(args.scenario, scale, metrics)
    t_validate = time.perf_counter() - t0
    timings: list[str] = [f"validate {t_validate:.2f}s"]

    if analysis is None or not report.passed:
        _emit(report, args.json, timings)
        return 0 if report.passed else 1

    sc = _load_scenario(args.scenario)
    if sc.meta.archetype != Archetype.investigation:
        print(f"不支持的原型：{sc.meta.archetype}", file=sys.stderr)
        return 2
    idx = build_index(sc)
    plugin = InvestigationPlugin(scale)

    policies: list[Policy] = [
        RandomPolicy(),
        GreedyExplorerPolicy(),
        InformedPolicy(),
        SpeedrunnerPolicy(),
    ]
    records: dict[str, list[RunRecord]] = {}
    for policy in policies:
        t1 = time.perf_counter()
        records[policy.name] = simulate(
            sc, idx, policy, make_reference_oracle, runs, metrics.sim_seed, analysis, plugin
        )
        timings.append(f"{policy.name} {time.perf_counter() - t1:.2f}s")

    issues, stats = sim_metrics(sc, idx, records, metrics)
    merged = Report(
        scenario_id=report.scenario_id,
        issues=report.issues + issues,
        stats=report.stats + stats + _policy_stats(sc, records),
    )
    merged.issues.extend(coverage_issues(merged, metrics))
    _emit(merged, args.json, timings)
    return 0 if merged.passed else 1


def _emit(report: Report, as_json: bool, timings: list[str]) -> None:
    if as_json:
        sys.stdout.write(report.model_dump_json(indent=2) + "\n")
    else:
        sys.stdout.write(format_report(report) + "\n")
        sys.stdout.write("耗时：" + "，".join(timings) + "\n")


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="aimud.sim", description="模拟玩家")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ck = sub.add_parser("check", help="校验剧本并跑四种策略的模拟，输出合并报告")
    ck.add_argument("scenario", type=Path)
    ck.add_argument("--scale", type=Path, default=None, help="ScaleConfig JSON，默认 SMALL_SCALE")
    ck.add_argument(
        "--metrics", type=Path, default=None, help="MetricsConfig JSON，默认 SMALL_METRICS"
    )
    ck.add_argument("--runs", type=int, default=None, help="每种策略的局数，默认 metrics.sim_runs")
    ck.add_argument("--json", action="store_true", help="打印 Report 的 JSON")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.cmd == "check":
        return _check(args)
    return 2  # pragma: no cover


if __name__ == "__main__":
    raise SystemExit(main())
