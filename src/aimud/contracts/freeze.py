"""规范化哈希、冻结与加载（C0 第 8.8 节，D12）。"""

import hashlib

import rfc8785

from aimud.contracts.constants import ContractModel
from aimud.contracts.issues import E_CATALOG_DEF, E_CATALOG_REQUIRED, E_DRAFT_TEXT, E_HASH_MISMATCH
from aimud.contracts.meta import Catalog
from aimud.contracts.scenario import FrozenScenario, Provenance, RunnableScenario, Scenario
from aimud.contracts.text import VariantList, text_slot_id


class ScenarioLoadError(Exception):
    """加载冻结剧本失败（如哈希不一致）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def canonical_bytes(sc: ContractModel) -> bytes:
    """按模型声明写出默认值和集合，生成 RFC 8785 规范化 JSON 字节。"""
    return rfc8785.dumps(
        sc.model_dump(mode="json", by_alias=True, exclude_none=False, exclude_defaults=False)
    )


def scenario_sha256(sc: Scenario) -> str:
    """规范化字节的 SHA-256（小写十六进制）。"""
    return hashlib.sha256(canonical_bytes(sc)).hexdigest()


def verify_rendered(sc: RunnableScenario) -> None:
    """检查所有发行文本位，包括条件变体；编译专用的叙事种子不属于正文。"""

    def check(slot: str, text: str) -> None:
        if "[DRAFT:" in text:
            raise ScenarioLoadError(E_DRAFT_TEXT, f"{slot} 含未渲染的占位文本")

    def variants(slot: str, values: VariantList) -> None:
        for index, variant in enumerate(values):
            check(f"{slot}#{index}", variant.text)

    for scene in sc.scenes:
        variants(text_slot_id("first_visit", scene.id), scene.text.first_visit)
        variants(text_slot_id("revisit", scene.id), scene.text.revisit)
        for action in scene.actions:
            variants(text_slot_id("label", action.id), action.label)
            for outcome, block in action.outcomes:
                variants(text_slot_id("outcome", action.id, outcome), block.text)
    for event in sc.events:
        variants(text_slot_id("event", event.id), event.text)
    for ending in sc.endings:
        variants(text_slot_id("ending", ending.id), ending.text)
    for overlay in sc.overlays:
        check(text_slot_id("overlay", overlay.id), overlay.text)
    for knowledge in sc.qualities.knowledge:
        check(f"{knowledge.id}/journal", knowledge.journal)
    for entry in sc.codex_entries:
        check(f"{entry.id}/title", entry.title)
        check(f"{entry.id}/text", entry.text)
    for act in sc.structure.acts:
        check(f"{act.id}/goal_text", act.goal_text)


def verify_catalog(
    sc: RunnableScenario, version: str | None, catalog: Catalog | None, expected_sha256: str | None
) -> None:
    """对照冻结时的目录。跨版本上架兼容性由元层另验。"""
    exports = {i.exportable for i in sc.qualities.items if i.exportable is not None}
    if (exports or sc.structure.entry_hooks) and not version:
        raise ScenarioLoadError(E_CATALOG_REQUIRED, "含目录引用的剧本缺少目录版本")
    if catalog is None:
        if expected_sha256 is not None:
            raise ScenarioLoadError(E_CATALOG_REQUIRED, "校验目录摘要需要目录快照")
        return
    if version is not None and version != catalog.version:
        raise ScenarioLoadError(E_CATALOG_DEF, "冻结目录版本不匹配")
    if (
        expected_sha256 is not None
        and hashlib.sha256(canonical_bytes(catalog)).hexdigest() != expected_sha256
    ):
        raise ScenarioLoadError(E_HASH_MISMATCH, "冻结目录摘要不匹配")
    if exports - {i.id for i in catalog.items}:
        raise ScenarioLoadError(E_CATALOG_DEF, "带出物在冻结目录不存在")


def freeze(
    sc: Scenario,
    provenance: Provenance,
    *,
    catalog: Catalog | None = None,
    catalog_sha256: str | None = None,
) -> FrozenScenario:
    """封装为冻结剧本（不做 V3 校验）。"""
    if not isinstance(sc, Scenario):
        raise ScenarioLoadError(E_DRAFT_TEXT, "冻结需要完整剧本")
    verify_rendered(sc)
    verify_catalog(sc, provenance.catalog_version, catalog, catalog_sha256)
    return FrozenScenario(scenario=sc, sha256=scenario_sha256(sc), provenance=provenance)


def load_frozen(
    json_text: str, *, catalog: Catalog | None = None, catalog_sha256: str | None = None
) -> FrozenScenario:
    """加载冻结剧本：先做模型校验，再核对哈希；不符抛 ``ScenarioLoadError``。"""
    # 仅支持写入版本 2.0，版本条件由 Meta 检查。后续次版本须在此分派旧模型，校验摘要后再升级。
    frozen = FrozenScenario.model_validate_json(json_text)
    actual = scenario_sha256(frozen.scenario)
    if actual != frozen.sha256:
        raise ScenarioLoadError(E_HASH_MISMATCH, f"哈希不一致：声明 {frozen.sha256}，实际 {actual}")
    verify_rendered(frozen.scenario)
    verify_catalog(frozen.scenario, frozen.provenance.catalog_version, catalog, catalog_sha256)
    return frozen
