"""存储测试专用发行包与断电注入器。"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from aimud.contracts.freeze import freeze
from aimud.contracts.meta import Catalog, HeirSpec, MetaConfig
from aimud.contracts.migrations import migrate_v1_to_v2
from aimud.contracts.play import PlayPackage, project_for_play
from aimud.contracts.scenario import Scenario
from aimud.meta.operations import create_profile
from aimud.meta.store import Store

NOW = "2026-12-13T06:10:00Z"
LATER = "2026-12-13T06:20:00Z"
CONFIG = MetaConfig()
CATALOG = Catalog(version="v1", items=[])
READ = "AC_platform__read_board"
CHECK = "AC_platform__count_shoes"
WIN = "AC_platform__light_lamp"
ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "micro"
SUPPLEMENT = (ROOT / "migration_v2.json").read_bytes()
SOURCE = migrate_v1_to_v2(
    (ROOT / "scenario.json").read_bytes(),
    SUPPLEMENT,
    SUPPLEMENT,
    old_scale=(ROOT / "scale.json").read_bytes(),
    old_metrics=(ROOT / "metrics.json").read_bytes(),
    validator_version="test",
    migrated_at=NOW,
)


def package(
    sid: str = "micro",
    *,
    catalog: Catalog | None = None,
    title: str = "首版",
    changed_key: str | None = None,
) -> PlayPackage:
    d = SOURCE.scenario.model_dump(mode="json")
    d["meta"].update(id=sid, title=title)
    # 只缩短抵达真结局的路径，保留真实检定、触发器和目录消费者。
    action = next(a for a in d["scenes"][0]["actions"] if a["id"] == WIN)
    action["outcomes"][0][1].update(
        effects=[{"type": "end_scenario", "ending": "ED_true_name"}],
        cost_tags=[],
        disposition_tags=[],
    )
    if changed_key == "xp_key":
        d["scenes"][0]["actions"][0]["xp_key"] = "reset"
    if changed_key == "reward_key":
        d["endings"][0]["meta"]["reward_key"] = "reset"
    if catalog:
        d["qualities"]["items"].append(d["qualities"]["items"][0] | {"id": "IT_hook"})
        d["structure"]["entry_hooks"] = [
            {
                "id": "HK_key",
                "requires_tag": "TG_key",
                "grants_item": "IT_hook",
                "consume_on_use": True,
            }
        ]
    provenance = SOURCE.provenance.model_copy(
        update={"catalog_version": catalog.version if catalog else None}
    )
    return project_for_play(freeze(Scenario.model_validate(d), provenance, catalog=catalog))


def spec(pid: str) -> HeirSpec:
    return HeirSpec(
        profile_id=pid, created_at=NOW, name="路人", proficiency=(2, 2, 2, 2, 1, 1, 1, 1)
    )


def opened(root: Path, *, hardcore: bool = False) -> Store:
    store = Store(root, CATALOG, CONFIG, [package()])
    if not store.world.profiles:
        store.commit(create_profile(store.world, spec("p"), CONFIG, hardcore=hardcore))
    return store


class Interrupted(Exception):
    pass


@contextmanager
def interrupt(
    monkeypatch: pytest.MonkeyPatch, dest: Path, *, after: bool = False
) -> Iterator[None]:
    real = os.replace

    def replace(src: Path, target: Path) -> None:
        assert src.parent == target.parent and src != target and src.is_file()
        if target == dest and not after:
            raise Interrupted
        real(src, target)
        if target == dest:
            raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", replace)
        with pytest.raises(Interrupted):
            yield
