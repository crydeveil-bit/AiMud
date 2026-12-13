"""模拟测试的共享辅助：F1 加载、剧本 dict 变异、构造状态、序列化。"""

from __future__ import annotations

import copy
import dataclasses
import json
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

import aimud.interpreter as interp
from aimud.contracts.meta import Catalog, Loadout
from aimud.contracts.migrations import migrate_v1_to_v2
from aimud.contracts.oracle import BASELINE_PROFILE
from aimud.contracts.scenario import Scenario
from aimud.contracts.simulation import RunRecord
from aimud.contracts.state import ScenarioIndex, State, build_index, knowledge_mask

D = dict[str, Any]

FIX = Path(__file__).resolve().parents[2] / "fixtures" / "micro"
_supplement = (FIX / "migration_v2.json").read_bytes()
_migration = migrate_v1_to_v2(
    (FIX / "scenario.json").read_bytes(),
    _supplement,
    _supplement,
    old_scale=(FIX / "scale.json").read_bytes(),
    old_metrics=(FIX / "metrics.json").read_bytes(),
    validator_version="test",
    migrated_at="2026-12-13T00:00:00Z",
)
_F1: D = _migration.scenario.model_dump(mode="json", by_alias=True)
F1_SCALE = _migration.scale
F1_METRICS = _migration.metrics
CATALOG = Catalog(version="test", items=[])
LOADOUT = Loadout(proficiency=BASELINE_PROFILE.proficiency, erosion_band=0, carried=())


def f1_dict() -> D:
    return copy.deepcopy(_F1)


def build(mutate: Callable[[D], None] | None = None) -> Scenario:
    d = f1_dict()
    if mutate is not None:
        mutate(d)
    return Scenario.model_validate(d)


def scene_dict(d: D, scene_id: str) -> D:
    return next(s for s in d["scenes"] if s["id"] == scene_id)


def state_at(
    sc: Scenario,
    scene: str,
    knowledge: Iterable[str] = (),
    *,
    step: int = 0,
    flags_on: Iterable[str] = (),
) -> tuple[ScenarioIndex, State]:
    """F1 类剧本上的手工状态：指定场景、知识、步数与已置位的 flag。"""
    idx = build_index(sc)
    s0 = interp.initial_state(sc, idx)
    on = set(flags_on)
    flags = tuple(True if f in on else v for f, v in zip(idx.flag_ids, s0.flags, strict=True))
    s = dataclasses.replace(
        s0, scene=scene, knowledge=knowledge_mask(idx, knowledge), step=step, flags=flags
    )
    return idx, s


def dump(records: list[RunRecord]) -> str:
    """RunRecord 序列的规范 JSON（逐字节比较用）。"""
    return TypeAdapter(list[RunRecord]).dump_json(records).decode()


def hub_dict() -> D:
    """枢纽剧本：把 F1 的终局抉择点（三个候选）从 SC_well 搬到起始场景 SC_platform。

    线索（KN_well_rope 等）仍分散在 SC_archive / SC_well / SC_whisper。
    """
    d = f1_dict()
    names = ("call_stationmaster", "call_child", "call_self")
    text = json.dumps(d, ensure_ascii=False)
    for n in names:
        text = text.replace(f"AC_well__{n}", f"AC_platform__{n}")
    d = json.loads(text)
    assert isinstance(d, dict)
    well, platform = scene_dict(d, "SC_well"), scene_dict(d, "SC_platform")
    moved = [a for a in well["actions"] if a["id"].startswith("AC_platform__call_")]
    well["actions"] = [a for a in well["actions"] if a not in moved]
    platform["actions"] += moved
    for cp in d["structure"]["archetype_data"]["choice_points"]:
        if cp["id"] == "CP_well":
            cp["scene"] = "SC_platform"
    return d
