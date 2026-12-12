"""校验器（M2）：V3 静态检查、V4 状态空间搜索与性质判定、指标。

公共入口惰性导出，避免导入包时连带导入尚未使用的模块。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from aimud.validator.core import (
        issues_from_validation_error,
        load_and_validate,
        validate,
    )
    from aimud.validator.plugins.investigation import InvestigationPlugin

__all__ = [
    "InvestigationPlugin",
    "issues_from_validation_error",
    "load_and_validate",
    "validate",
]


def __getattr__(name: str) -> Any:
    if name in ("validate", "issues_from_validation_error", "load_and_validate"):
        from aimud.validator import core

        return getattr(core, name)
    if name == "InvestigationPlugin":
        from aimud.validator.plugins.investigation import InvestigationPlugin

        return InvestigationPlugin
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
