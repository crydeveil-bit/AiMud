"""跨进程串行事务。世界文件是角色锁、在用清单和全部账本的唯一提交点。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import replace
from functools import wraps
from pathlib import Path
from typing import Concatenate

from aimud.contracts import issues
from aimud.contracts.constants import CONTRACTS_VERSION, SCHEMA_VERSION
from aimud.contracts.freeze import ScenarioLoadError, canonical_bytes
from aimud.contracts.meta import Catalog, HeirSpec, MetaConfig, RunSave, SettlementSummary, World
from aimud.contracts.play import PlayPackage, verify_settlement
from aimud.meta.keys import local_key
from aimud.meta.library import (
    atomic_write,
    check_history_keys,
    check_stable_keys,
    library_sha256,
    package_map,
    prepare_library,
    sync_library,
)
from aimud.meta.locking import world_lock
from aimud.meta.operations import active_profile, checked
from aimud.meta.settlement import HeirRequired, settle, settle_missing
from aimud.meta.turn_log import recover_turn, stage_turn
from aimud.runtime.replay import (
    Session,
    advance_verified,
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


def _transaction[**P, T](
    method: Callable[Concatenate[Store, P], T],
) -> Callable[Concatenate[Store, P], T]:
    @wraps(method)
    def run(store: Store, /, *args: P.args, **kwargs: P.kwargs) -> T:
        with world_lock(store.root):
            return method(store, *args, **kwargs)

    return run


class Store:
    def __init__(
        self,
        root: Path,
        catalog: Catalog,
        config: MetaConfig,
        packages: Sequence[PlayPackage],
        *,
        settlement_key: bytes | None = None,
    ) -> None:
        self.root = root
        self._require_settlement = settlement_key is not None
        self._settlement_key = settlement_key
        self.world_path = root / "world.json"
        # 每个观察者独立跟踪局档版本。字节摘要覆盖动作序号、检查点和结算意向，
        # 同回合不同轨迹也不会被当成同一个版本。只有显式读档才能接收外部推进。
        self._observed: dict[str, bytes] = {}
        self._session: Session | None = None
        self._session_context = ""
        self._open(catalog, config, packages)

    def key_for(self, package: PlayPackage) -> bytes | None:
        # 同一世界允许历史包与新版包并存。历史包不接收强制验签参数。
        return self._settlement_key if package.settlement else None

    def _authenticate(self, packages: Sequence[PlayPackage]) -> None:
        for package in packages:
            if package.settlement or self._require_settlement:
                if self._settlement_key is None:
                    self._settlement_key = local_key()
                verify_settlement(package, self._settlement_key)

    @_transaction
    def _open(self, catalog: Catalog, config: MetaConfig, packages: Sequence[PlayPackage]) -> None:
        root = self.root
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
        self._authenticate(list(self.packages.values()))
        sync_library(root, self.catalog, self.config, self.packages, publish=not existing)
        if not existing:
            atomic_write(self.world_path, canonical_bytes(self.world))

        for profile in self.world.profiles:
            run_id = profile.active_run
            if run_id and (path := self.run_path(run_id)).is_file():
                self._observed[run_id] = hashlib.sha256(path.read_bytes()).digest()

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

    @_transaction
    def commit(self, world: World) -> None:
        """提交主神空间中的纯函数变更，不允许绕过局档登记或结算修改锁定角色。"""
        before = [p for p in self.world.profiles if p.active_run]
        after = [p for p in world.profiles if p.active_run]
        if self.world.exports_claimed != world.exports_claimed:
            raise ValueError("带出记录只能由结算修改")
        if before != after or self.world.history != world.history:
            raise ValueError("局内角色锁及历史只能由开局或结算修改")
        self._write(world)

    @_transaction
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
        self._authenticate(list(active.values()))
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

    @_transaction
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
        self._put(save)
        self._write(self.world.model_copy(update={"profiles": profiles}))
        return save

    def _put(self, save: RunSave) -> None:
        data = canonical_bytes(save)
        atomic_write(self.run_path(save.run_id), data)
        self._observed[save.run_id] = hashlib.sha256(data).digest()

    def _read(
        self, profile_id: str, *, refresh: bool = False, incremental: bool = False
    ) -> tuple[Session, PlayPackage]:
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
            data = path.read_bytes()
            raw = json.loads(data)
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
        revision = hashlib.sha256(data).digest()
        cached = self._session
        # 命中条件包含完整包、目录和规则，不能只信任对象上自报的版本或摘要。
        context = hashlib.sha256()
        for obj in (package, self.catalog, self.config):
            context.update(obj.model_dump_json().encode())
        if (
            incremental
            and cached is not None
            and self._session_context == context.hexdigest()
            and cached.save == save
        ):
            session = cached
        else:
            session = replay(save, package, self.catalog, self.config)
        if not refresh and revision != self._observed.get(run_id, revision):
            raise ScenarioLoadError(issues.E_VERSION_LOCK, "局存档已改变，请重新读档后选择行动")
        recover_turn(self.root, save)
        self._observed[run_id] = revision
        self._session, self._session_context = session, context.hexdigest()
        return session, package

    @_transaction
    def load(self, profile_id: str) -> RunSave:
        session, _ = self._read(profile_id, refresh=True)
        return session.save.model_copy(deep=True)

    def play(self, profile_id: str, action: str, *, saved_at: str) -> RunSave:
        return self.play_turn(profile_id, action, saved_at=saved_at, active_ms=0).save

    @_transaction
    def play_turn(
        self,
        profile_id: str,
        action: str,
        *,
        saved_at: str,
        active_ms: int,
        expected: RunSave | None = None,
    ) -> Session:
        """在显示的版本上推进一步。待提交日志先落盘，局档的替换是唯一提交点。"""
        before, package = self._read(profile_id, incremental=True)
        if expected is not None and before.save != expected:
            raise ScenarioLoadError(issues.E_VERSION_LOCK, "菜单已过期，请重新读档")
        # 消费前清除可变的随机流，写入中断后只能从已提交的旧/新局档重新验证。
        self._session = None
        updated = advance_verified(
            before, package, self.catalog, self.config, action, saved_at=saved_at
        )
        stage_turn(self.root, package, before, updated, active_ms)
        self._put(updated.save)
        recover_turn(self.root, updated.save)
        self._session = updated
        # UI 不持有缓存的可变随机流或日志列表。
        return replace(
            updated,
            save=updated.save.model_copy(deep=True),
            steps=deepcopy(updated.steps),
            oracle=deepcopy(updated.oracle),
        )

    @_transaction
    def finish(
        self, profile_id: str, *, abandon: bool, settled_at: str, heir: HeirSpec | None = None
    ) -> SettlementSummary:
        session, package = self._read(profile_id)
        return self._finish(session, package, abandon=abandon, settled_at=settled_at, heir=heir)

    def _finish(
        self,
        session: Session,
        package: PlayPackage,
        *,
        abandon: bool,
        settled_at: str,
        heir: HeirSpec | None,
    ) -> SettlementSummary:
        save = session.save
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
            self._put(pending)
        world, summary = settle(
            self.world,
            pending,
            package,
            self.catalog,
            self.config,
            settlement_key=self.key_for(package),
            abandon=abandon,
            settled_at=settled_at,
            heir=heir,
        )
        self._write(world)
        self._observed.pop(save.run_id, None)
        self._session = None
        self.run_path(save.run_id).unlink(missing_ok=True)
        return summary

    @_transaction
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

    @_transaction
    def recover(
        self, *, now: str, show_ending: Callable[[PlayPackage, Session], None] | None = None
    ) -> dict[str, str]:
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
                session, package = self._read(pid)
                save = session.save
                terminal = session.state.ended is not None
                if terminal and save.settled_at is None and show_ending is not None:
                    show_ending(package, session)
                if terminal or save.settled_at is not None:
                    self._finish(
                        session, package, abandon=not terminal, settled_at=now, heir=save.heir
                    )
            except (FileNotFoundError, ScenarioLoadError, HeirRequired) as exc:
                diagnostics[pid] = str(exc)
        return diagnostics
