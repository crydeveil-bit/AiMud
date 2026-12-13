"""面向单次编译与批量统计的结果。"""

from typing import Literal

from aimud.contracts.constants import ContractModel, FiniteNumber, NonNegInt
from aimud.contracts.pipeline import SeedCard
from aimud.contracts.play import PlayPackage
from aimud.contracts.scenario import FrozenScenario

type Status = Literal["frozen", "failed", "budget_aborted", "duplicate_rejected"]


class CompileResult(ContractModel):
    run_id: str
    seed: NonNegInt
    status: Status
    stage: str = ""
    error_code: str = ""
    message: str = ""
    cost_usd: FiniteNumber = 0.0
    wall_seconds: FiniteNumber = 0.0
    retries: NonNegInt = 0
    seed_card: SeedCard | None = None
    structural_fingerprint: str | None = None
    frozen: FrozenScenario | None = None
    package: PlayPackage | None = None
