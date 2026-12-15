"""发行白名单。共享子模型只含运行字段，编译字段仅存在于其完整子类。"""

import hashlib
import hmac

import rfc8785
from pydantic import Field, StrictBool

from aimud.contracts.archetypes.investigation import key_knowledge
from aimud.contracts.commitments import SettlementSeal, package_key, seal, signature
from aimud.contracts.constants import ContractModel
from aimud.contracts.enums import ScaleTier
from aimud.contracts.freeze import (
    ScenarioLoadError,
    scenario_sha256,
    verify_catalog,
    verify_rendered,
)
from aimud.contracts.ids import KnowledgeId
from aimud.contracts.issues import E_DRAFT_TEXT, E_HASH_MISMATCH, E_SCHEMA
from aimud.contracts.meta import Catalog, Digest
from aimud.contracts.qualities import PlayFlag, PlayItem, PlayKnowledge, PlayProgress, PlayTiered
from aimud.contracts.scenario import (
    Ending,
    FrozenScenario,
    Meta,
    PlayCodexEntry,
    PlayEvent,
    PlayScene,
    PlayStructure,
    Scenario,
)
from aimud.contracts.text import SceneOverlay


class PublishedKnowledge(PlayKnowledge):
    # 保留 summary_of 以排除摘要。抉择依赖随 archetype_data 剥离，故逐项保存计分资格。
    is_key: StrictBool


class PlayQualities(ContractModel):
    knowledge: list[PublishedKnowledge]
    progress: list[PlayProgress]
    items: list[PlayItem]
    flags: list[PlayFlag]
    tiered: list[PlayTiered]


class PlayScenario(ContractModel):
    meta: Meta
    qualities: PlayQualities
    structure: PlayStructure
    scenes: list[PlayScene]
    events: list[PlayEvent]
    endings: list[Ending]
    overlays: list[SceneOverlay]
    codex_entries: list[PlayCodexEntry]


class PlayPackage(ContractModel):
    play: PlayScenario
    key_knowledge_ids: tuple[KnowledgeId, ...]
    catalog_version: str | None = None
    source_sha256: Digest
    sha256: Digest
    # 省略空字段，保证老包的规范字节、库清单与在途局档保持原摘要。
    settlement: SettlementSeal | None = Field(default=None, exclude_if=lambda x: x is None)


def _digest(package: PlayPackage) -> str:
    data = package.model_dump(mode="json", exclude={"sha256"})
    return hashlib.sha256(rfc8785.dumps(data)).hexdigest()


def verify_settlement(package: PlayPackage, secret: bytes | None) -> bytes:
    """校验包内容和整份结算承诺，返回仅供本包验题的派生密钥。"""
    commitment = package.settlement
    if commitment is None or _digest(package) != package.sha256:
        raise ScenarioLoadError(E_HASH_MISMATCH, "发行包或承诺缺失、不匹配")
    base = _digest(package.model_copy(update={"settlement": None}))
    key = package_key(secret, base)
    if not hmac.compare_digest(commitment.mac, signature(key, commitment.questions)):
        raise ScenarioLoadError(E_HASH_MISMATCH, "结算密钥或发行承诺不匹配")
    return key


def _check(
    package: PlayPackage, catalog: Catalog | None = None, catalog_sha256: str | None = None
) -> None:
    play = package.play
    if package.settlement and play.meta.scale != ScaleTier.medium:
        raise ScenarioLoadError(E_SCHEMA, "结算承诺只适用于中档发行包")
    knowledge = play.qualities.knowledge
    expected = tuple(k.id for k in knowledge if k.is_key and not k.summary_of)
    if (
        not expected
        or expected != package.key_knowledge_ids
        or len({k.id for k in knowledge}) != len(knowledge)
        or any(k.is_key and k.summary_of for k in knowledge)
    ):
        raise ScenarioLoadError(E_SCHEMA, "关键知识清单与发行剧本不一致")
    verify_catalog(play, package.catalog_version, catalog, catalog_sha256)


def project_for_play(frozen: FrozenScenario, *, settlement_key: bytes | None = None) -> PlayPackage:
    """不传密钥可重建历史投影。正式中档编排器始终传入包外密钥。"""
    if not isinstance(frozen, FrozenScenario) or not isinstance(frozen.scenario, Scenario):
        raise ScenarioLoadError(E_DRAFT_TEXT, "发行需要完整的冻结剧本")
    sc = frozen.scenario
    verify_rendered(sc)
    if scenario_sha256(sc) != frozen.sha256:
        raise ScenarioLoadError(E_HASH_MISMATCH, "来源摘要不匹配")
    # 使用独立发行类型作白名单。从字典重新构造，保证内存中也没有编译子类实例。
    data = sc.model_dump(mode="json")
    keys = key_knowledge(sc)
    for k in data["qualities"]["knowledge"]:
        k["is_key"] = k["id"] in keys and not k["summary_of"]
    play = PlayScenario.model_validate(data, extra="ignore")
    package = PlayPackage(
        play=play,
        key_knowledge_ids=tuple(k.id for k in play.qualities.knowledge if k.is_key),
        catalog_version=frozen.provenance.catalog_version,
        source_sha256=frozen.sha256,
        sha256="0" * 64,
    )
    _check(package)
    if sc.meta.scale == ScaleTier.medium and settlement_key is not None:
        commitment = seal(sc, package_key(settlement_key, _digest(package)))
        package = package.model_copy(update={"settlement": commitment})
    return package.model_copy(update={"sha256": _digest(package)})


def load_play_package(
    json_text: str,
    *,
    catalog: Catalog | None = None,
    catalog_sha256: str | None = None,
    settlement_key: bytes | None = None,
) -> PlayPackage:
    # 2.0 是当前唯一写入版本。新增次版本时先保留此模型核验旧摘要，再升级。
    package = PlayPackage.model_validate_json(json_text)
    if _digest(package) != package.sha256:
        raise ScenarioLoadError(E_HASH_MISMATCH, "发行包摘要不匹配")
    verify_rendered(package.play)
    _check(package, catalog, catalog_sha256)
    if settlement_key is not None:
        verify_settlement(package, settlement_key)
    return package
