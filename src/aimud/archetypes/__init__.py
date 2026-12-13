"""按剧本原型和规模创建供校验器与模拟玩家共用的插件。"""

from aimud.archetypes.investigation import InvestigationPlugin
from aimud.contracts.archetypes import ArchetypePlugin
from aimud.contracts.config import ScaleConfig
from aimud.contracts.enums import Archetype

__all__ = ["InvestigationPlugin", "get_plugin"]


def get_plugin(archetype: Archetype, scale: ScaleConfig) -> ArchetypePlugin:
    if archetype == Archetype.investigation:
        return InvestigationPlugin(scale)
    raise ValueError(f"未知原型：{archetype}")
