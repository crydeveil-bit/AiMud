"""原型插件接口（C0 第 8.10 节）：只含 Protocol。"""

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from aimud.contracts.analysis import Analysis
    from aimud.contracts.enums import Archetype
    from aimud.contracts.ids import ActionId
    from aimud.contracts.issues import Issue
    from aimud.contracts.scenario import Scenario
    from aimud.contracts.state import ScenarioIndex, State


class ArchetypePlugin(Protocol):
    archetype: "Archetype"

    def static_checks(self, sc: "Scenario") -> "list[Issue]":
        """V3 静态检查。"""
        ...

    def graph_checks(
        self, sc: "Scenario", idx: "ScenarioIndex", analysis: "Analysis"
    ) -> "list[Issue]":
        """V4 图检查。"""
        ...

    def informed_choice(
        self,
        sc: "Scenario",
        idx: "ScenarioIndex",
        s: "State",
        candidates: "list[ActionId]",
    ) -> "ActionId | None":
        """知情型策略的抉择逻辑：可推出时返回正确候选，否则返回 None。"""
        ...
