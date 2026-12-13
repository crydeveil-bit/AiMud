"""校验器（M2）：V3 静态检查、V4 状态空间搜索与性质判定、指标。

公共入口惰性导出，避免导入包时连带导入尚未使用的模块。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aimud.validator.text_checks import text_checks

if TYPE_CHECKING:
    from aimud.validator.core import (
        issues_from_validation_error,
        load_and_validate,
        validate,
    )
    from aimud.validator.menu_plan import check_menu_plan
    from aimud.validator.plugins.investigation import InvestigationPlugin
    from aimud.validator.properties import export_proof_details

__all__ = [
    "InvestigationPlugin",
    "check_menu_plan",
    "export_proof_details",
    "issues_from_validation_error",
    "load_and_validate",
    "text_checks",
    "validate",
]


def __getattr__(name: str) -> Any:
    if name in ("validate", "issues_from_validation_error", "load_and_validate"):
        from aimud.validator import core

        return getattr(core, name)
    if name == "InvestigationPlugin":
        from aimud.validator.plugins.investigation import InvestigationPlugin

        return InvestigationPlugin
    if name == "export_proof_details":
        from aimud.validator.properties import export_proof_details

        return export_proof_details
    if name == "check_menu_plan":
        from aimud.validator.menu_plan import check_menu_plan

        return check_menu_plan
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
