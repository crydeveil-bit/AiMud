"""JSON Schema 导出（C0 第 1 节，D12）。

用法：``uv run python -m aimud.contracts.schema_export <输出目录>``
"""

import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from aimud.contracts.config import MetricsConfig, ScaleConfig
from aimud.contracts.issues import Report
from aimud.contracts.llm import LLMConfig
from aimud.contracts.meta import Catalog, MetaConfig, RunSave, World
from aimud.contracts.migrations import MigrationResult, MigrationSupplement
from aimud.contracts.patch import PatchSet
from aimud.contracts.pipeline import (
    CriticReport,
    G3Artifact,
    GenSpec,
    MacroPlan,
    SeedCard,
    StructuralScenario,
    TextRenderBundle,
)
from aimud.contracts.play import PlayPackage, PlayScenario
from aimud.contracts.scenario import FrozenScenario, Scenario

EXPORTED_MODELS: tuple[type[BaseModel], ...] = (
    Scenario,
    FrozenScenario,
    Report,
    ScaleConfig,
    MetricsConfig,
    Catalog,
    MetaConfig,
    World,
    RunSave,
    PlayScenario,
    PlayPackage,
    MigrationSupplement,
    MigrationResult,
    GenSpec,
    SeedCard,
    MacroPlan,
    G3Artifact,
    StructuralScenario,
    TextRenderBundle,
    CriticReport,
    PatchSet,
    LLMConfig,
)


def export_schemas() -> dict[str, dict[str, Any]]:
    """模型名 -> JSON Schema（validation 模式）。"""
    return {m.__name__: m.model_json_schema(mode="validation") for m in EXPORTED_MODELS}


def dumps_schema(schema: dict[str, Any]) -> str:
    """快照与 CLI 共用的序列化方式。"""
    return json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("用法：python -m aimud.contracts.schema_export <输出目录>", file=sys.stderr)
        return 2
    out = Path(args[0])
    out.mkdir(parents=True, exist_ok=True)
    for name, schema in export_schemas().items():
        (out / f"{name}.schema.json").write_text(
            dumps_schema(schema), encoding="utf-8", newline="\n"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
