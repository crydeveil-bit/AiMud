"""规范化哈希、冻结与加载（C0 第 8.8 节，D12）。"""

import hashlib

import rfc8785

from aimud.contracts.issues import E_HASH_MISMATCH
from aimud.contracts.scenario import FrozenScenario, Provenance, Scenario


class ScenarioLoadError(Exception):
    """加载冻结剧本失败（如哈希不一致）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def canonical_bytes(sc: Scenario) -> bytes:
    """剧本的 RFC 8785 规范化 JSON 字节。"""
    return rfc8785.dumps(
        sc.model_dump(mode="json", by_alias=True, exclude_none=False, exclude_defaults=False)
    )


def scenario_sha256(sc: Scenario) -> str:
    """规范化字节的 SHA-256（小写十六进制）。"""
    return hashlib.sha256(canonical_bytes(sc)).hexdigest()


def freeze(sc: Scenario, provenance: Provenance) -> FrozenScenario:
    """封装为冻结剧本（不做 V3 校验）。"""
    return FrozenScenario(scenario=sc, sha256=scenario_sha256(sc), provenance=provenance)


def load_frozen(json_text: str) -> FrozenScenario:
    """加载冻结剧本：先做模型校验，再核对哈希；不符抛 ``ScenarioLoadError``。"""
    frozen = FrozenScenario.model_validate_json(json_text)
    actual = scenario_sha256(frozen.scenario)
    if actual != frozen.sha256:
        raise ScenarioLoadError(E_HASH_MISMATCH, f"哈希不一致：声明 {frozen.sha256}，实际 {actual}")
    return frozen
