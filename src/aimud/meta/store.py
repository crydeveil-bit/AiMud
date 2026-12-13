"""单进程世界存储。世界文件是角色锁、在用清单和全部账本的唯一提交点。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path

from aimud.contracts import issues
from aimud.contracts.constants import CONTRACTS_VERSION, SCHEMA_VERSION
from aimud.contracts.freeze import ScenarioLoadError, canonical_bytes
from aimud.contracts.meta import Catalog, HeirSpec, MetaConfig, RunSave, SettlementSummary, World
from aimud.contracts.play import PlayPackage
from aimud.meta.library import (
    atomic_write,
    check_history_keys,
    check_stable_keys,
    library_sha256,
    package_map,
    prepare_library,
    sync_library,
)
from aimud.meta.operations import active_profile, checked
from aimud.meta.settlement import HeirRequired, settle, settle_missing
from aimud.runtime.replay import (
    advance,
    make_run_id,
    new_run,
    pending_settlement,
    replay,
    run_identity,
)


def _locked(world: World) -> None:
    if any(p.active_run is not None for p in world.profiles):
        raise ScenarioLoadError(
            issues.E_ACTIVE_RUN_UPGRADE, "请先用原版本完成或放弃全部进行中的副本"
        )


class Store:
    def __init__(
        self, root: Path, catalog: Catalog, config: MetaConfig, packages: Sequence[PlayPackage]
    ) -> None:
        self.root = root
        self.world_path = root / "world.json"
        self.catalog = catalog.model_copy(deep=True)
        self.config = config.model_copy(deep=True)
        selected = package_map(packages)
        manifest = library_sha256(selected)
        existing = self.world_path.exists()
        if existing:
            data = json.loads(self.world_path.read_bytes())
            if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
                raise ScenarioLoadError(issues.E_VERSION_LOCK, "世界存档版本不匹配")
            if (
                data.get("catalog_version"),
                data.get("rules_version"),
                data.get("library_sha256"),
            ) != (catalog.version, config.version, manifest):
                if any(
                    isinstance(p, dict) and p.get("active_run") for p in data.get("profiles", [])
                ):
                    raise ScenarioLoadError(
                        issues.E_ACTIVE_RUN_UPGRADE, "请恢复有进行中副本的原版本"
                    )
                raise ScenarioLoadError(
                    issues.E_VERSION_LOCK, "当前世界使用其他版本或清单，请显式升级"
                )
            self.world = World.model_validate(data, context={"catalog": catalog, "config": config})
        else:
            self.world = World(
                profiles=[],
                rules_version=config.version,
                catalog_version=catalog.version,
                library_sha256=manifest,
            )
        self.packages = prepare_library(root, self.catalog, selected)
        sync_library(root, self.catalog, self.config, self.packages, publish=not existing)
        if not existing:
            atomic_write(self.world_path, canonical_bytes(self.world))

    def run_path(self, run_id: str) -> Path:
        # 局号包含可变长度的来源 ID；文件名保持固定长度，不接受路径分隔符。
        return self.root / "runs" / (hashlib.sha256(run_id.encode()).hexdigest() + ".json")

    def _current(self) -> None:
        if self.world_path.read_bytes() != canonical_bytes(self.world):
            raise ScenarioLoadError(issues.E_VERSION_LOCK, "世界文件已改变，请重新打开")
        if library_sha256(self.packages) != self.world.library_sha256:
            raise ScenarioLoadError(issues.E_VERSION_LOCK, "当前副本清单与世界登记不一致")

    def _write(self, world: World) -> None:
        world = checked(world, self.config, self.catalog)
        if (
            world.schema_version != SCHEMA_VERSION
            or world.library_sha256 != self.world.library_sha256
        ):
            raise ScenarioLoadError(issues.E_VERSION_LOCK, "只能通过升级切换世界版本")
        self._current()
        atomic_write(self.world_path, canonical_bytes(world))
        self.world = world

    def commit(self, world: World) -> None:
        """提交主神空间中的纯函数变更，不允许绕过局档登记或结算修改锁定角色。"""
        before = [p for p in self.world.profiles if p.active_run]
        after = [p for p in world.profiles if p.active_run]
        if before != after or self.world.history != world.history:
            raise ValueError("局内角色锁及历史只能由开局或结算修改")
        self._write(world)

    def upgrade(
        self,
        *,
        catalog: Catalog | None = None,
        config: MetaConfig | None = None,
        packages: Sequence[PlayPackage] | None = None,
        executor_version: str = CONTRACTS_VERSION,
    ) -> tuple[str, ...]:
        """原子发布，返回从在用清单移除的稳定副本 ID。"""
        _locked(self.world)
        self._current()
        if executor_version != CONTRACTS_VERSION:
            raise ScenarioLoadError(issues.E_VERSION_LOCK, "执行器版本与当前程序不符")
        new_catalog = (catalog or self.catalog).model_copy(deep=True)
        new_config = (config or self.config).model_copy(deep=True)
        new_catalog.check_upgrade(self.catalog)
        new_config.check_upgrade(self.config)
        proposed = self.packages if packages is None else package_map(packages)
        active = prepare_library(self.root, new_catalog, proposed, upgrading=True)
        check_stable_keys(self.packages, active)
        check_history_keys(self.root, self.world.history, active)
        removed = tuple(sorted((self.packages.keys() | proposed.keys()) - active.keys()))
        world = self.world.model_copy(
            update={
                "rules_version": new_config.version,
                "catalog_version": new_catalog.version,
                "library_sha256": library_sha256(active),
            }
        )
        world = checked(world, new_config, new_catalog)
        sync_library(self.root, new_catalog, new_config, active, publish=True)
        atomic_write(self.world_path, canonical_bytes(world))
        self.world, self.catalog, self.config, self.packages = (
            world,
            new_catalog,
            new_config,
            active,
        )
        return removed

    def start(
        self, profile_id: str, scenario_id: str, *, oracle_seed: int, saved_at: str
    ) -> RunSave:
        self._current()
        profile = active_profile(self.world, profile_id)
        if scenario_id not in self.packages:
            raise ValueError("副本不在当前在用清单中")
        package = self.packages[scenario_id]
        run_id = make_run_id(package)
        save = new_run(
            profile,
            package,
            self.catalog,
            self.config,
            run_id=run_id,
            oracle_seed=oracle_seed,
            saved_at=saved_at,
        )
        locked = profile.model_copy(update={"active_run": run_id})
        profiles = [locked if p.profile_id == profile_id else p for p in self.world.profiles]
        # 第一步中断只会留下孤立局档，绝不会留下无局档的锁。
        atomic_write(self.run_path(run_id), canonical_bytes(save))
        self._write(self.world.model_copy(update={"profiles": profiles}))
        return save

    def _read(self, profile_id: str) -> tuple[RunSave, PlayPackage]:
        self._current()
        profile = active_profile(self.world, profile_id, locked=True)
        run_id = profile.active_run
        assert run_id is not None
        path = self.run_path(run_id)
        if not path.is_file():
            raise FileNotFoundError("局存档缺失，请恢复匹配文件或确认按放弃结清")
        try:
            sid, digest = run_identity(run_id)
            package = self.packages.get(sid)
            if package is None or package.sha256 != digest:
                raise ScenarioLoadError(issues.E_VERSION_LOCK, "局号对应的发行包不在当前清单")
            raw = json.loads(path.read_bytes())
            locks = {
                "schema_version": SCHEMA_VERSION,
                "contracts_version": CONTRACTS_VERSION,
                "package_sha256": digest,
                "catalog_version": self.catalog.version,
                "rules_version": self.config.version,
            }
            if not isinstance(raw, dict) or any(raw.get(k) != v for k, v in locks.items()):
                raise ScenarioLoadError(issues.E_VERSION_LOCK, "局存档版本与当前环境不一致")
            save = RunSave.model_validate(
                raw, context={"config": self.config, "catalog": self.catalog}
            )
        except ValueError as exc:
            raise ScenarioLoadError(issues.E_REPLAY_DIVERGED, "局存档或局号不合法") from exc
        if save.run_id != run_id or save.profile_at_entry != profile.model_copy(
            update={"active_run": None}
        ):
            raise ScenarioLoadError(issues.E_REPLAY_DIVERGED, "局存档与锁定的角色快照不一致")
        return save, package

    def load(self, profile_id: str) -> RunSave:
        save, package = self._read(profile_id)
        return replay(save, package, self.catalog, self.config).save

    def play(self, profile_id: str, action: str, *, saved_at: str) -> RunSave:
        save, package = self._read(profile_id)
        updated = advance(save, package, self.catalog, self.config, action, saved_at=saved_at)
        atomic_write(self.run_path(save.run_id), canonical_bytes(updated))
        return updated

    def finish(
        self, profile_id: str, *, abandon: bool, settled_at: str, heir: HeirSpec | None = None
    ) -> SettlementSummary:
        save, package = self._read(profile_id)
        session = replay(save, package, self.catalog, self.config)
        if type(abandon) is not bool or abandon != (session.state.ended is None):
            raise ValueError("未到终局只能放弃，抵达终局后只能正常结算")
        if save.heir is not None and heir is not None and save.heir != heir:
            raise ValueError("不得替换已持久化的继承人")
        heir = save.heir or heir
        if heir and any(p.profile_id == heir.profile_id for p in self.world.profiles):
            raise ValueError("继承人 ID 已占用")
        # 一旦结算开始，未到终局即代表已确认放弃。重启时使用原时间和原继承人。
        settled_at = save.settled_at or settled_at
        pending = pending_settlement(
            session, self.catalog, self.config, settled_at=settled_at, heir=heir
        )
        if pending != save:
            atomic_write(self.run_path(save.run_id), canonical_bytes(pending))
        world, summary = settle(
            self.world,
            pending,
            package,
            self.catalog,
            self.config,
            abandon=abandon,
            settled_at=settled_at,
            heir=heir,
        )
        self._write(world)
        self.run_path(save.run_id).unlink(missing_ok=True)
        return summary

    def finish_missing(
        self, profile_id: str, *, settled_at: str, heir: HeirSpec | None = None
    ) -> SettlementSummary:
        """仅供玩家确认缺档无法恢复后调用。损坏或版本不符的现存文件不能走此路径。"""
        self._current()
        profile = active_profile(self.world, profile_id, locked=True)
        assert profile.active_run is not None
        if self.run_path(profile.active_run).exists():
            raise ValueError("局存档仍存在，不得按缺档放弃")
        world, summary = settle_missing(
            self.world, profile_id, self.catalog, self.config, settled_at=settled_at, heir=heir
        )
        self._write(world)
        return summary

    def recover(self, *, now: str) -> dict[str, str]:
        """只整理未引用局档与已终局/已确认放弃的局档，其他角色的锁独立保留。"""
        self._current()
        diagnostics: dict[str, str] = {}
        active = {
            self.run_path(p.active_run): p.profile_id for p in self.world.profiles if p.active_run
        }
        for path in sorted((self.root / "runs").glob("*.json")):
            if path not in active:
                # 孤立局档及已结算残留均不再读取，也不再次结算。
                path.unlink()
        for pid in active.values():
            try:
                save, package = self._read(pid)
                session = replay(save, package, self.catalog, self.config)
                terminal = session.state.ended is not None
                if terminal or save.settled_at is not None:
                    self.finish(pid, abandon=not terminal, settled_at=now, heir=save.heir)
            except (FileNotFoundError, ScenarioLoadError, HeirRequired) as exc:
                diagnostics[pid] = str(exc)
        return diagnostics
