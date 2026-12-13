"""python -m aimud.sim check。默认核对正式注册表，技术配置与调整局数只产生调试报告。"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

import pydantic

from aimud.contracts import issues as codes
from aimud.contracts.config import (
    ACTS_TEST_SCALE,
    MEDIUM_SCALE,
    SMALL_SCALE,
    MetricsConfig,
    ScaleConfig,
    release_metrics_config,
)
from aimud.contracts.enums import ScaleTier, Severity
from aimud.contracts.freeze import ScenarioLoadError, load_frozen
from aimud.contracts.issues import Issue, Report
from aimud.contracts.meta import DEFAULT_META_CONFIG, Catalog, MetaConfig
from aimud.contracts.scenario import Scenario
from aimud.sim.release import check
from aimud.validator import issues_from_validation_error
from aimud.validator.__main__ import format_report


def _input(args: argparse.Namespace, timings: dict[str, float]) -> Report:
    path: Path = args.scenario

    def fail(code: str, message: str, *refs: str) -> Report:
        issue = Issue(
            code=code, severity=Severity.error, message=message, refs=list(refs), layer="LOAD"
        )
        return Report(scenario_id=path.name, issues=[issue], stats=[])

    try:
        catalog = Catalog.model_validate_json(args.catalog.read_bytes()) if args.catalog else None
        config = (
            MetaConfig.model_validate_json(args.config.read_bytes())
            if args.config
            else DEFAULT_META_CONFIG
        )
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        if isinstance(data, dict) and "scenario" in data and "sha256" in data:
            sc = load_frozen(raw, catalog=catalog).scenario
        else:
            sc = Scenario.model_validate_json(raw)
        scale = (
            ScaleConfig.model_validate_json(args.scale.read_bytes())
            if args.scale
            else {
                ScaleTier.small: SMALL_SCALE,
                ScaleTier.medium: MEDIUM_SCALE,
                ScaleTier.acts_test: ACTS_TEST_SCALE,
            }[sc.meta.scale]
        )
        if args.metrics:
            metrics = MetricsConfig.model_validate_json(args.metrics.read_bytes())
        elif sc.meta.scale == ScaleTier.acts_test:
            metrics = MetricsConfig(tier=ScaleTier.acts_test, thresholds=(), technical=True)
        else:
            metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, config.version)
        if args.runs is not None:
            metrics = MetricsConfig.model_validate(
                {**metrics.model_dump(), "sim_runs": args.runs, "technical": True}
            )
    except ScenarioLoadError as exc:
        return fail(exc.code, exc.message)
    except pydantic.ValidationError as exc:
        if any(e["type"] == codes.E_METRIC_UNKNOWN for e in exc.errors()):
            return fail(codes.E_METRIC_UNKNOWN, "配置包含未注册的指标", str(args.metrics))
        return Report(scenario_id=path.name, issues=issues_from_validation_error(exc), stats=[])
    except (ValueError, OSError) as exc:
        return fail(codes.E_SCHEMA, str(exc))
    return check(
        sc,
        catalog=catalog,
        config=config,
        scale=scale,
        metrics=metrics,
        full_text=not args.structure_only,
        timings=timings,
    )


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="aimud.sim", description="模拟玩家")
    ck = ap.add_subparsers(dest="cmd", required=True).add_parser("check", help="校验剧本与模拟矩阵")
    ck.add_argument("scenario", type=Path)
    ck.add_argument("--scale", type=Path, help="规模配置，正式档须等于契约值")
    ck.add_argument("--metrics", type=Path, help="指标配置，technical 仅供调试")
    ck.add_argument("--config", type=Path, help="元层规则配置")
    ck.add_argument("--catalog", type=Path, help="冻结目录快照")
    ck.add_argument("--runs", type=int, help="覆盖每组局数，标记为调试")
    ck.add_argument("--structure-only", action="store_true", help="只验结构阶段")
    ck.add_argument("--json", action="store_true", help="输出 Report JSON")
    args = ap.parse_args(argv)
    if args.runs is not None and args.runs < 1:
        print("--runs 必须至少为 1", file=sys.stderr)
        return 2
    timings = {"validate": 0.0}
    report = _input(args, timings)
    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        print(format_report(report))
        for name, reason in report.stats_missing:
            print(f"{name} 缺值（{reason}）")
        if dict(report.stats).get("debug"):
            print("调试批次，不可发行")
        if args.structure_only:
            print("仅检查结构阶段")
        print("耗时：" + "，".join(f"{phase} {seconds:.2f}s" for phase, seconds in timings.items()))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
