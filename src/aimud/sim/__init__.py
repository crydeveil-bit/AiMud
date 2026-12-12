"""模拟玩家（M3）：C0 第 11.3、13.2、13.5 节的四种策略、``simulate`` 与 ``sim_metrics``。

公共入口惰性导出，避免导入包时连带导入解释器与校验器。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from aimud.sim.metrics import sim_metrics
    from aimud.sim.policies import (
        GreedyExplorerPolicy,
        InformedPolicy,
        RandomPolicy,
        SpeedrunnerPolicy,
        derive_seed,
    )
    from aimud.sim.runner import simulate

__all__ = [
    "GreedyExplorerPolicy",
    "InformedPolicy",
    "RandomPolicy",
    "SpeedrunnerPolicy",
    "derive_seed",
    "sim_metrics",
    "simulate",
]

_POLICIES = (
    "GreedyExplorerPolicy",
    "InformedPolicy",
    "RandomPolicy",
    "SpeedrunnerPolicy",
    "derive_seed",
)


def __getattr__(name: str) -> Any:
    if name in _POLICIES:
        from aimud.sim import policies

        return getattr(policies, name)
    if name == "simulate":
        from aimud.sim.runner import simulate

        return simulate
    if name == "sim_metrics":
        from aimud.sim.metrics import sim_metrics

        return sim_metrics
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
