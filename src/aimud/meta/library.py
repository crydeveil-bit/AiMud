"""世界选中的只读目录、规则和发行包。发布只添加对象，最后由 World 切换指针。"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

import rfc8785

from aimud.contracts import issues
from aimud.contracts.entry import witness
from aimud.contracts.freeze import ScenarioLoadError, canonical_bytes
from aimud.contracts.meta import Catalog, MetaConfig, SettlementSummary
from aimud.contracts.play import PlayPackage, load_play_package


def atomic_write(path: Path, data: bytes) -> None:
    """在目标目录刷盘后再替换。临时文件后缀不匹配局档扫描模式。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    scratch = Path(name)
    try:
        with os.fdopen(fd, "wb") as tmp:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(scratch, path)
        # 先持久化局档目录项，再允许后续的世界文件提交角色锁。
        # Windows 不支持通过 os.open 打开目录，保留文件刷盘与同卷原子替换。
        if os.name == "posix":
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        scratch.unlink(missing_ok=True)


def _version_path(root: Path, kind: str, version: str) -> Path:
    # 普通版本号原样保留。过长或含分隔符时以固定长度摘要命名，原值仍在对象内。
    name = (
        version
        if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}", version)
        else "~" + hashlib.sha256(version.encode()).hexdigest()
    )
    return root / kind / f"{name}.frozen.json"


def _manifest(packages: Mapping[str, PlayPackage]) -> bytes:
    return rfc8785.dumps({sid: p.sha256 for sid, p in packages.items()})


def library_sha256(packages: Mapping[str, PlayPackage]) -> str:
    return hashlib.sha256(_manifest(packages)).hexdigest()


def package_map(packages: Sequence[PlayPackage]) -> dict[str, PlayPackage]:
    selected: dict[str, PlayPackage] = {}
    for package in packages:
        if not isinstance(package, PlayPackage):
            raise TypeError("正式副本库只接收 PlayPackage")
        sid = package.play.meta.id
        if sid in selected:
            raise ScenarioLoadError(issues.E_SCHEMA, f"重复的副本 ID {sid}")
        selected[sid] = package
    return selected


def _immutable(path: Path, data: bytes, *, publish: bool) -> None:
    if not path.exists() and publish:
        atomic_write(path, data)
    elif not path.exists() or path.read_bytes() != data:
        raise ScenarioLoadError(issues.E_HASH_MISMATCH, f"只读对象缺失或被改写：{path.name}")


def _frozen_catalog(root: Path, version: str, current: Catalog) -> Catalog:
    if version == current.version:
        return current
    path = _version_path(root, "catalog", version)
    if not path.is_file():
        raise ScenarioLoadError(issues.E_CATALOG_REQUIRED, f"找不到冻结目录 {version}")
    raw = path.read_bytes()
    _immutable(path.with_suffix(".sha256"), hashlib.sha256(raw).hexdigest().encode(), publish=False)
    frozen = Catalog.model_validate_json(raw)
    current.check_upgrade(frozen)
    return frozen


def check_stable_keys(
    previous: Mapping[str, PlayPackage], current: Mapping[str, PlayPackage]
) -> None:
    """同一副本中保留原 ID 的行为与结局不可通过更新包重新领取奖励。"""
    for sid, new in current.items():
        if sid not in previous:
            continue
        if previous[sid].settlement and not new.settlement:
            raise ScenarioLoadError(issues.E_VERSION_LOCK, "已启用结算承诺的副本不允许降级")
        old = previous[sid].play
        xp = {a.id: a.xp_key or a.id for scene in old.scenes for a in scene.actions}
        rewards = {e.id: e.meta.reward_key for e in old.endings}
        for scene in new.play.scenes:
            for a in scene.actions:
                if a.id in xp and xp[a.id] != (a.xp_key or a.id):
                    raise ScenarioLoadError(issues.E_SCHEMA, f"{sid} 的 {a.id} 改变了 xp_key")
        for e in new.play.endings:
            if e.id in rewards and rewards[e.id] != e.meta.reward_key:
                raise ScenarioLoadError(issues.E_SCHEMA, f"{sid} 的 {e.id} 改变了 reward_key")


def check_history_keys(
    root: Path, history: Sequence[SettlementSummary], current: Mapping[str, PlayPackage]
) -> None:
    """下架后重发也不能重置曾结算的稳定键。忽略中途断电留下的未发布对象。"""
    reviewed: set[str] = set()
    for record in history:
        sid, digest = record.scenario_id, record.package_sha256
        if sid not in current or digest in reviewed or digest == current[sid].sha256:
            continue
        path = root / "packages" / f"{digest}.json"
        if not path.is_file():
            raise ScenarioLoadError(issues.E_HASH_MISMATCH, f"缺少历史发行包 {digest}")
        package = load_play_package(path.read_text(encoding="utf-8"))
        if package.sha256 != digest or package.play.meta.id != sid:
            raise ScenarioLoadError(issues.E_HASH_MISMATCH, f"历史发行包与记录不符 {digest}")
        check_stable_keys({sid: package}, {sid: current[sid]})
        reviewed.add(digest)


def prepare_library(
    root: Path, catalog: Catalog, packages: Mapping[str, PlayPackage], *, upgrading: bool = False
) -> dict[str, PlayPackage]:
    """旧包先按其原版目录核验。升级时缺失或改变见证的旧包退出在用清单。"""
    result: dict[str, PlayPackage] = {}
    for sid, package in packages.items():
        frozen = _frozen_catalog(root, package.catalog_version or catalog.version, catalog)
        checked = load_play_package(package.model_dump_json(), catalog=frozen)
        if checked.play.meta.id != sid:
            raise ScenarioLoadError(issues.E_SCHEMA, "清单与包内副本 ID 不同")
        # Catalog.check_upgrade 已保证原有导出物品和标签语义完整。
        for hook in checked.play.structure.entry_hooks:
            before = witness(hook, frozen)
            after = witness(hook, catalog)
            if before is None or after is None or before.id != after.id:
                if upgrading:
                    break
                raise ScenarioLoadError(issues.E_CATALOG_DEF, f"{sid} 的入口见证不适用")
        else:
            result[sid] = checked
    return result


def sync_library(
    root: Path,
    catalog: Catalog,
    config: MetaConfig,
    packages: Mapping[str, PlayPackage],
    *,
    publish: bool,
) -> None:
    """首次发布或显式升级才写新对象。重开时逐字节核对，不自动修复被替换的依赖。"""
    catalog_path = _version_path(root, "catalog", catalog.version)
    raw = canonical_bytes(catalog)
    _immutable(catalog_path, raw, publish=publish)
    _immutable(
        catalog_path.with_suffix(".sha256"),
        hashlib.sha256(raw).hexdigest().encode(),
        publish=publish,
    )
    _immutable(
        _version_path(root, "rules", config.version), canonical_bytes(config), publish=publish
    )
    for package in packages.values():
        path = root / "packages" / f"{package.sha256}.json"
        _immutable(path, canonical_bytes(package), publish=publish)
    path = root / "library" / f"{library_sha256(packages)}.json"
    _immutable(path, _manifest(packages), publish=publish)
