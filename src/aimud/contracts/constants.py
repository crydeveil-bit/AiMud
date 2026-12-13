"""全局常量与共享基类（C0 第 1、2 节）。"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

CONTRACTS_VERSION = "1.0.0"
SCHEMA_VERSION = "1.0"

SEED_MAX = (1 << 53) - 1
EPSILON = 0.05
MAX_TIER_STEP = 1
MAX_CASCADE_DEPTH = 3
DOOM_TURN_LIMIT = 3
MAX_TIERS = 5
ID_MAX_LEN = 64

NonNegInt = Annotated[int, Field(ge=0)]
"""非负整数（C0 第 1 节：整数一律非负，除非另行注明）。"""


class ContractModel(BaseModel):
    """所有 I/O 模型的基类：冻结、禁止多余字段。"""

    model_config = ConfigDict(frozen=True, extra="forbid")
