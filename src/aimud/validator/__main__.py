"""命令行：``python -m aimud.validator <scenario.json> [--scale] [--metrics] [--json]``。"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from aimud.contracts.config import SMALL_SCALE, MetricsConfig, ScaleConfig
from aimud.contracts.enums import Severity
from aimud.contracts.issues import Issue, Report
from aimud.validator.core import load_and_validate


def _format_trace(issue: Issue) -> str:
    assert issue.trace is not None
    return " -> ".join(step.action for step in issue.trace) or "(空)"


def format_report(report: Report) -> str:
    """摘要：按严重度 → 层 → 错误码分组，含 trace 的行为序列，最后是统计值。"""
    lines: list[str] = [f"剧本：{report.scenario_id}"]
    errors = sum(1 for i in report.issues if i.severity == Severity.error)
    lines.append(f"问题：{errors} 个 error，{len(report.issues) - errors} 个 warning")
    for sev in (Severity.error, Severity.warning):
        sel = [i for i in report.issues if i.severity == sev]
        if not sel:
            continue
        lines.append(f"== {sev.value} ==")
        for layer in sorted({i.layer for i in sel}):
            for code in sorted({i.code for i in sel if i.layer == layer}):
                group = [i for i in sel if i.layer == layer and i.code == code]
                lines.append(f"[{layer}] {code} ({len(group)})")
                for i in group:
                    refs = f" ({', '.join(i.refs)})" if i.refs else ""
                    lines.append(f"  - {i.message}{refs}")
                    if i.trace is not None:
                        lines.append(f"    路径：{_format_trace(i)}")
    if report.stats:
        lines.append("== 统计 ==")
        for name, value in report.stats:
            lines.append(f"{name} = {value:g}")
    lines.append("结果：通过" if report.passed else "结果：未通过")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="aimud.validator", description="校验剧本（V1–V4 与指标）")
    ap.add_argument("scenario", type=Path)
    ap.add_argument("--scale", type=Path, default=None, help="ScaleConfig JSON，默认 SMALL_SCALE")
    ap.add_argument(
        "--metrics", type=Path, default=None, help="MetricsConfig JSON，默认按剧本难度生成"
    )
    ap.add_argument("--catalog", type=Path, help="冻结目录快照")
    ap.add_argument("--json", action="store_true", help="打印 Report 的 JSON")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    scale = (
        ScaleConfig.model_validate_json(args.scale.read_text(encoding="utf-8"))
        if args.scale
        else SMALL_SCALE
    )
    metrics = (
        MetricsConfig.model_validate_json(args.metrics.read_text(encoding="utf-8"))
        if args.metrics
        else None
    )
    from aimud.contracts.meta import Catalog

    catalog = Catalog.model_validate_json(args.catalog.read_bytes()) if args.catalog else None
    report, _ = load_and_validate(args.scenario, scale, metrics, catalog)
    if args.json:
        sys.stdout.write(report.model_dump_json(indent=2) + "\n")
    else:
        sys.stdout.write(format_report(report) + "\n")
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
