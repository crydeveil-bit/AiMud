"""编译与运行共用的本机私钥。只在发布端创建，不属于发行物、世界或日志。"""

import os
import secrets
from pathlib import Path

from aimud.contracts.freeze import ScenarioLoadError
from aimud.contracts.issues import E_VERSION_LOCK
from aimud.meta.library import atomic_write
from aimud.meta.locking import world_lock


def local_key(*, create: bool = False) -> bytes:
    location = os.environ.get("AIMUD_SETTLEMENT_KEY_FILE")
    path = Path(location).expanduser() if location else Path.home() / ".aimud" / "settlement.key"
    if create and not path.exists():
        # 复用同一目录的跨进程互斥与刷盘原语。并发首发不得互相覆盖密钥。
        with world_lock(path.parent):
            if not path.exists():
                atomic_write(path, secrets.token_bytes(32))
    try:
        key = path.read_bytes()
    except FileNotFoundError as exc:
        raise ScenarioLoadError(
            E_VERSION_LOCK, "缺少原发行密钥，请恢复密钥或设置 AIMUD_SETTLEMENT_KEY_FILE"
        ) from exc
    if len(key) != 32:
        raise ScenarioLoadError(E_VERSION_LOCK, "结算密钥格式错误，应为 32 字节二进制文件")
    return key
