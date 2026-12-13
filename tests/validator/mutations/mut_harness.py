"""变异测试的运行器：加载 F1、对变异剧本跑 ``validate``，并按内容缓存结果。

同一剧本 + 配置只跑一次。
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mut_ops import OPERATORS, Gate, Operator

from aimud.contracts.config import MetricsConfig, ScaleConfig
from aimud.contracts.issues import Issue, Report
from aimud.contracts.meta import Catalog
from aimud.contracts.migrations import migrate_v1_to_v2
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.validator.core import validate
from aimud.validator.menu_plan import check_menu_plan
from aimud.validator.plugins.investigation import InvestigationPlugin
from aimud.validator.text_checks import text_checks

ROOT = Path(__file__).resolve().parents[3]
F1_DIR = ROOT / "fixtures" / "micro"


_SUPPLEMENT = (F1_DIR / "migration_v2.json").read_bytes()
_F1 = migrate_v1_to_v2(
    (F1_DIR / "scenario.json").read_bytes(),
    _SUPPLEMENT,
    _SUPPLEMENT,
    old_scale=(F1_DIR / "scale.json").read_bytes(),
    old_metrics=(F1_DIR / "metrics.json").read_bytes(),
    validator_version="test",
    migrated_at="2026-12-13T00:00:00Z",
)


def load_f1() -> dict[str, Any]:
    return _F1.scenario.model_dump(mode="json", by_alias=True)


def load_scale() -> ScaleConfig:
    return _F1.scale


def load_metrics() -> MetricsConfig:
    return _F1.metrics


@dataclass(frozen=True)
class Outcome:
    """一次变异校验的结果。"""

    report: Report
    has_analysis: bool  # 缓存报告即可，避免将各次变异的整张图留在内存里。

    @property
    def codes(self) -> frozenset[str]:
        return frozenset(i.code for i in self.report.issues)

    @property
    def issues(self) -> list[Issue]:
        return self.report.issues


_CACHE: dict[tuple[str, ...], Outcome] = {}


def validate_dict(
    d: dict[str, Any],
    scale: ScaleConfig,
    metrics: MetricsConfig,
    catalog: Catalog | None = None,
    gate: Gate = "",
) -> Outcome:
    """经 Pydantic（V1 / V2，失败直接抛）再 ``validate``；相同输入只算一次。"""
    key = (
        json.dumps(d, sort_keys=True, ensure_ascii=False),
        scale.model_dump_json(),
        metrics.model_dump_json(),
        catalog.model_dump_json() if catalog else "",
        gate,
    )
    hit = _CACHE.get(key)
    if hit is None:
        sc = Scenario.model_validate(d)
        report, analysis = validate(sc, scale, metrics, InvestigationPlugin(scale), catalog=catalog)
        if analysis is not None and gate:
            check = text_checks if gate == "TEXT" else check_menu_plan
            report.issues.extend(check(sc, build_index(sc), analysis))
        hit = _CACHE[key] = Outcome(report, analysis is not None)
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
    return expected, validate_dict(mutated, scale, metrics, op.catalog, op.gate)


__all__ = ["OPERATORS", "Outcome", "apply", "run_operator", "validate_dict"]
