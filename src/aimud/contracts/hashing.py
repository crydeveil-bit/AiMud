"""确定性哈希（C0 第 1.2 节）。全项目凡写 ``H(...)`` 处都指 :func:`stable_hash`。"""

import hashlib

from aimud.contracts.constants import SEED_MAX


def seed53(x: int) -> int:
    """保留低 53 位，确保种子可用 JSON 安全整数表示。"""
    return x & SEED_MAX


def stable_hash(*parts: str | int) -> int:
    """各参数转字符串后用 ``|`` 连接，UTF-8 编码，SHA-256 前 8 字节按大端解释为整数。"""
    data = "|".join(str(p) for p in parts).encode("utf-8")
    return int.from_bytes(hashlib.sha256(data).digest()[:8], "big")
