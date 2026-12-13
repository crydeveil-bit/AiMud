"""迁移第二层。实跑每格 500 局，固定角色、策略、开局与经济观察条目。"""

from unittest.mock import patch

from aimud.contracts import issues
from aimud.contracts.issues import Report
from aimud.sim import release

from ._golden import ROOT
from ._migration_cases import Sample


def test_new_numeric_baseline(migrated_graph: Sample) -> None:
    name, migration, m2, analysis = migrated_graph
    # 复用同一原件已经通过的全量 V4，保留正式汇总器的配置检查、矩阵与全文门。
    with patch.object(release, "validate", return_value=(m2, analysis)) as checked:
        kwargs = {"scale": migration.scale, "metrics": migration.metrics} if name == "micro" else {}
        report = release.check(migration.scenario, **kwargs)
        checked.assert_called_once()
        assert checked.call_args.args[:3] == (
            migration.scenario,
            migration.scale,
            migration.metrics,
        )
    path = ROOT / "bench" / "p1_pre" / f"{name}-v2.json"
    expected = Report.model_validate_json(path.read_bytes())
    assert report == expected
    values = dict(report.stats)
    assert values["release_eligible"] == 0
    for role in ("baseline", "weak", "strong"):
        for policy in ("random", "greedy", "informed", "speedrunner", "evacuate"):
            assert values[f"sim.{role}.c0.{policy}.runs"] == 500
    if name == "micro":
        assert report.passed and values["debug"] == 1
    else:
        assert not report.passed and values["debug"] == 0
        assert [i.code for i in report.issues] == [issues.W_ACT_STATES, issues.E_TEXT_DEAD_VARIANT]
