"""变异测试的运行器：加载 F1、对变异剧本跑 ``validate``，并按内容缓存结果。

同一剧本 + 配置只跑一次。
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mut_ops import OPERATORS, Operator

from aimud.contracts.analysis import Analysis
from aimud.contracts.config import MetricsConfig, ScaleConfig
from aimud.contracts.issues import Issue, Report
from aimud.contracts.scenario import Scenario
from aimud.sim.metrics import coverage_issues
from aimud.validator.core import validate
from aimud.validator.plugins.investigation import InvestigationPlugin

ROOT = Path(__file__).resolve().parents[3]
F1_DIR = ROOT / "fixtures" / "micro"


def load_f1() -> dict[str, Any]:
    return json.loads((F1_DIR / "scenario.json").read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def load_scale() -> ScaleConfig:
    return ScaleConfig.model_validate_json((F1_DIR / "scale.json").read_text(encoding="utf-8"))


def load_metrics() -> MetricsConfig:
    return MetricsConfig.model_validate_json((F1_DIR / "metrics.json").read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Outcome:
    """一次变异校验的结果。"""

    report: Report
    analysis: Analysis | None

    @property
    def codes(self) -> frozenset[str]:
        return frozenset(i.code for i in self.report.issues)

    @property
    def issues(self) -> list[Issue]:
        return self.report.issues


_CACHE: dict[tuple[str, str, str], Outcome] = {}


def validate_dict(d: dict[str, Any], scale: ScaleConfig, metrics: MetricsConfig) -> Outcome:
    """经 Pydantic（V1 / V2，失败直接抛）再 ``validate``；相同输入只算一次。"""
    key = (
        json.dumps(d, sort_keys=True, ensure_ascii=False),
        scale.model_dump_json(),
        metrics.model_dump_json(),
    )
    hit = _CACHE.get(key)
    if hit is None:
        sc = Scenario.model_validate(d)
        report, analysis = validate(sc, scale, metrics, InvestigationPlugin(scale))
        if report.passed:
            report.issues.extend(coverage_issues(report, metrics))
        hit = _CACHE[key] = Outcome(report, analysis)
    return hit


def apply(op: Operator) -> tuple[dict[str, Any], str, ScaleConfig, MetricsConfig]:
    """对 F1 的深拷贝应用算子，返回 (变异剧本, 预期码, scale, metrics)。"""
    f1 = load_f1()
    original = copy.deepcopy(f1)
    mutated, expected = op.fn(f1)
    assert f1 == original, f"算子 {op.name} 修改了入参"
    scale = load_scale()
    metrics = load_metrics()
    if op.scale is not None:
        scale = op.scale(scale)
    if op.metrics is not None:
        metrics = op.metrics(metrics)
    return mutated, expected, scale, metrics


def run_operator(op: Operator) -> tuple[str, Outcome]:
    mutated, expected, scale, metrics = apply(op)
    return expected, validate_dict(mutated, scale, metrics)


__all__ = ["OPERATORS", "Outcome", "apply", "run_operator", "validate_dict"]
