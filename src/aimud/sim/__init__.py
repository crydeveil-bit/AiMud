"""模拟玩家、角色实验与发行验收。"""

from aimud.sim.matrix import loadouts, run_matrix, verify_matrix
from aimud.sim.metrics import sim_metrics
from aimud.sim.policies import (
    EvacuatePolicy,
    GreedyExplorerPolicy,
    InformedPolicy,
    RandomPolicy,
    SpeedrunnerPolicy,
    derive_seed,
    evacuation,
)
from aimud.sim.release import check, combine_reports
from aimud.sim.runner import simulate

__all__ = [
    "EvacuatePolicy",
    "GreedyExplorerPolicy",
    "InformedPolicy",
    "RandomPolicy",
    "SpeedrunnerPolicy",
    "check",
    "combine_reports",
    "derive_seed",
    "evacuation",
    "loadouts",
    "run_matrix",
    "sim_metrics",
    "simulate",
    "verify_matrix",
]
