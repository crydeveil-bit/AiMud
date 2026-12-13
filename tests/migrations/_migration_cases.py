"""T2-ACTS 只读输入。测试与模拟共用同一次 V4 建图。"""

from aimud.contracts.analysis import Analysis
from aimud.contracts.issues import Report
from aimud.contracts.migrations import MigrationResult, migrate_v1_to_v2
from aimud.validator import InvestigationPlugin, validate

from ._golden import ROOT

type Sample = tuple[str, MigrationResult, Report, Analysis]


def migrate_fixture(name: str) -> MigrationResult:
    folder = ROOT / "fixtures" / name
    supplement = (folder / "migration_v2.json").read_bytes()
    return migrate_v1_to_v2(
        (folder / "scenario.json").read_bytes(),
        supplement,
        supplement,
        old_scale=(folder / "scale.json").read_bytes() if name == "micro" else None,
        old_metrics=(folder / "metrics.json").read_bytes() if name == "micro" else None,
        validator_version="2.0.0",
        migrated_at="2026-12-13T00:00:00Z",
    )


def validate_fixture(name: str) -> tuple[MigrationResult, Report, Analysis]:
    result = migrate_fixture(name)
    report, view = validate(
        result.scenario, result.scale, result.metrics, InvestigationPlugin(result.scale)
    )
    assert view is not None, report.issues
    return result, report, view
