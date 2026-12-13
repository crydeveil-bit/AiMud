"""原型工厂、校验器公共导出与旧插件路径共用同一个实现。"""

from typing import cast

import pytest

from aimud.archetypes import InvestigationPlugin, get_plugin
from aimud.archetypes.investigation import InvestigationPlugin as Implementation
from aimud.contracts.archetypes import ArchetypePlugin
from aimud.contracts.config import MEDIUM_SCALE, SMALL_SCALE, ScaleConfig
from aimud.contracts.enums import Archetype
from aimud.validator import InvestigationPlugin as PublicPlugin
from aimud.validator.plugins.investigation import InvestigationPlugin as LegacyPlugin


def test_investigation_imports_share_implementation() -> None:
    assert LegacyPlugin is PublicPlugin is InvestigationPlugin is Implementation


@pytest.mark.parametrize("scale", [SMALL_SCALE, MEDIUM_SCALE])
def test_get_investigation_plugin(scale: ScaleConfig) -> None:
    plugin: ArchetypePlugin = get_plugin(Archetype.investigation, scale)
    assert isinstance(plugin, InvestigationPlugin)
    assert plugin.archetype == Archetype.investigation
    assert plugin.scale is scale


def test_get_unknown_plugin() -> None:
    with pytest.raises(ValueError, match="unknown"):
        get_plugin(cast(Archetype, "unknown"), SMALL_SCALE)
