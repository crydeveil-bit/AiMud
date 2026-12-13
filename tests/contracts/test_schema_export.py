"""JSON Schema 快照测试。更新快照：环境变量 UPDATE_SNAPSHOTS=1。"""

import os
from pathlib import Path

import pytest

from aimud.contracts.schema_export import dumps_schema, export_schemas, main

SNAP_DIR = Path(__file__).parent / "snapshots"
NAMES = [
    "Scenario",
    "FrozenScenario",
    "Report",
    "ScaleConfig",
    "MetricsConfig",
    "Catalog",
    "MetaConfig",
    "World",
    "RunSave",
    "PlayScenario",
    "PlayPackage",
    "MigrationSupplement",
    "MigrationResult",
    "GenSpec",
    "SeedCard",
    "MacroPlan",
    "G3Artifact",
    "StructuralScenario",
    "TextRenderBundle",
    "CriticReport",
    "PatchSet",
    "LLMConfig",
]


def test_export_names() -> None:
    assert sorted(export_schemas()) == sorted(NAMES)


@pytest.mark.parametrize("name", NAMES)
def test_schema_snapshot(name: str) -> None:
    actual = dumps_schema(export_schemas()[name])
    path = SNAP_DIR / f"{name}.schema.json"
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        SNAP_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(actual, encoding="utf-8", newline="\n")
    assert path.exists(), f"缺少快照 {path}；用 UPDATE_SNAPSHOTS=1 生成"
    assert path.read_text(encoding="utf-8") == actual, (
        f"{name} 的 JSON Schema 与快照不一致（契约变更？UPDATE_SNAPSHOTS=1 更新并交 L1 审阅）"
    )


def test_cli_writes_all_files(tmp_path: Path) -> None:
    out = tmp_path / "schemas"
    assert main([str(out)]) == 0
    files = sorted(p.name for p in out.iterdir())
    assert files == sorted(f"{n}.schema.json" for n in NAMES)
    for n in NAMES:
        assert (out / f"{n}.schema.json").read_text(encoding="utf-8") == dumps_schema(
            export_schemas()[n]
        )


def test_cli_usage_error() -> None:
    assert main([]) == 2


def test_scenario_schema_sanity() -> None:
    s = export_schemas()["Scenario"]
    assert "properties" in s
    assert s["additionalProperties"] is False
    assert "$defs" in s
