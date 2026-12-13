"""问题报告与错误码目录（C0 第 12 节）。

错误码以模块级常量集中定义，名字等于值；任何模块不得使用字面字符串。
"""

from typing import Literal

from aimud.contracts.constants import ContractModel
from aimud.contracts.enums import Severity
from aimud.contracts.ids import ActionId
from aimud.contracts.oracle import ChoiceTrace

# ---- V1 字段级
E_SCHEMA = "E_SCHEMA"
E_ID_FORMAT = "E_ID_FORMAT"
E_VARIANT_DEFAULT = "E_VARIANT_DEFAULT"
E_CHECK_DEF = "E_CHECK_DEF"
E_SCHEMA_VERSION = "E_SCHEMA_VERSION"
E_SEED_EMPTY = "E_SEED_EMPTY"
E_SEED_RANGE = "E_SEED_RANGE"
E_TEXT_CHARS = "E_TEXT_CHARS"
E_SUPPORT_EMPTY = "E_SUPPORT_EMPTY"

# ---- V2 单模型级（顺序即报告优先级）
E_OUTCOME_KEYS = "E_OUTCOME_KEYS"
E_DISPLAY_DEF = "E_DISPLAY_DEF"
E_EVENT_DEF = "E_EVENT_DEF"
E_RANGE_DEF = "E_RANGE_DEF"
E_TIER_DEF = "E_TIER_DEF"
E_EFFECT_AFTER_END = "E_EFFECT_AFTER_END"

# ---- V3 全剧本静态
E_ID_DUP = "E_ID_DUP"
E_REF_MISSING = "E_REF_MISSING"
E_LOCAL_SCOPE = "E_LOCAL_SCOPE"
E_LOCAL_EVENT_SCOPE = "E_LOCAL_EVENT_SCOPE"
E_TIMELINE_CYCLE = "E_TIMELINE_CYCLE"
E_FACT_CONFLICT = "E_FACT_CONFLICT"
E_CONCLUSION_CYCLE = "E_CONCLUSION_CYCLE"
E_TIER_EVENT_REF = "E_TIER_EVENT_REF"
E_CLOCK_KEYS = "E_CLOCK_KEYS"
E_TIME_COST = "E_TIME_COST"
E_CLOCK_END_UNBOUND = "E_CLOCK_END_UNBOUND"
E_TIMEOUT_OMEN_MISSING = "E_TIMEOUT_OMEN_MISSING"
E_NO_ALWAYS_ACTION = "E_NO_ALWAYS_ACTION"
E_INTERRUPT_NO_EXIT = "E_INTERRUPT_NO_EXIT"
E_INTERRUPT_EXIT = "E_INTERRUPT_EXIT"
E_NESTED_INTERRUPT = "E_NESTED_INTERRUPT"
E_POLARITY = "E_POLARITY"
E_EVENT_AT_INIT = "E_EVENT_AT_INIT"
E_STRUCTURE = "E_STRUCTURE"
E_DIM_LIMIT = "E_DIM_LIMIT"
E_CP_CANDIDATES = "E_CP_CANDIDATES"
E_CP_UNIFORM = "E_CP_UNIFORM"
E_CP_CONSUME = "E_CP_CONSUME"
E_CP_SHARED = "E_CP_SHARED"
E_CP_GATED = "E_CP_GATED"
E_CP_COUNT = "E_CP_COUNT"

# ---- LOAD 加载层
E_HASH_MISMATCH = "E_HASH_MISMATCH"
E_METRIC_UNKNOWN = "E_METRIC_UNKNOWN"

# ---- V4 可达性与性质
E_STATE_BUDGET = "E_STATE_BUDGET"
E_METRIC_MISSING = "E_METRIC_MISSING"
E_FAULT_REACHABLE = "E_FAULT_REACHABLE"
E_DEAD_SCENE = "E_DEAD_SCENE"
E_DEAD_ACTION = "E_DEAD_ACTION"
E_GREY_FOREVER = "E_GREY_FOREVER"
E_DEAD_EVENT = "E_DEAD_EVENT"
E_DEAD_ENDING = "E_DEAD_ENDING"
E_NO_SAFE_ENDING = "E_NO_SAFE_ENDING"
E_TRUE_END_UNREACHABLE = "E_TRUE_END_UNREACHABLE"
E_DOOM_UNCONTROLLED = "E_DOOM_UNCONTROLLED"
E_CP_UNINFERABLE = "E_CP_UNINFERABLE"
E_CP_MID_NO_EFFECT = "E_CP_MID_NO_EFFECT"
E_REDUNDANCY = "E_REDUNDANCY"
E_REDUNDANCY_FINAL = "E_REDUNDANCY_FINAL"
W_DEAD_DISPLAY = "W_DEAD_DISPLAY"
# E_METRIC_<NAME> / W_METRIC_<NAME> 是模板，见 metric_code()

# ---- TEXT 文本代码门禁（M12a）
E_TEXT_DEAD_VARIANT = "E_TEXT_DEAD_VARIANT"
E_SPOILER_TERM = "E_SPOILER_TERM"
E_INTERACTABLE_UNCOVERED = "E_INTERACTABLE_UNCOVERED"
E_CP_ASYMMETRIC = "E_CP_ASYMMETRIC"

# ---- MODEL 文本模型门禁（M12a，编译期）
M_UNDECLARED_INTERACTABLE = "M_UNDECLARED_INTERACTABLE"
M_SEMANTIC_SPOILER = "M_SEMANTIC_SPOILER"
M_OPTION_LEAK = "M_OPTION_LEAK"
M_BLIND_INFERENCE_FAIL = "M_BLIND_INFERENCE_FAIL"

# ---- 补丁（Phase 1）
E_PATCH_SCOPE = "E_PATCH_SCOPE"

# ---- 运行时故障码（由 ScenarioFault 携带）
F_PROGRESS_RANGE = "F_PROGRESS_RANGE"
F_ITEM_RANGE = "F_ITEM_RANGE"
F_FLAG_IRREVERSIBLE = "F_FLAG_IRREVERSIBLE"
F_MOVE_TO_INTERRUPT = "F_MOVE_TO_INTERRUPT"
F_ACT_BACKWARD = "F_ACT_BACKWARD"
F_NOT_INTERRUPT = "F_NOT_INTERRUPT"
F_NESTED_INTERRUPT = "F_NESTED_INTERRUPT"
F_NOT_IN_INTERRUPT = "F_NOT_IN_INTERRUPT"
F_CASCADE_DEPTH = "F_CASCADE_DEPTH"
F_ORACLE_CONTRACT = "F_ORACLE_CONTRACT"

# ---- 分层集合（M2 据此把 Pydantic 内建错误类型映射为 E_SCHEMA，见 D5）
V1_CODES: frozenset[str] = frozenset(
    {
        E_SCHEMA,
        E_ID_FORMAT,
        E_VARIANT_DEFAULT,
        E_CHECK_DEF,
        E_SCHEMA_VERSION,
        E_SEED_EMPTY,
        E_SEED_RANGE,
        E_TEXT_CHARS,
        E_SUPPORT_EMPTY,
    }
)
V2_CODES: frozenset[str] = frozenset(
    {
        E_OUTCOME_KEYS,
        E_DISPLAY_DEF,
        E_EVENT_DEF,
        E_RANGE_DEF,
        E_TIER_DEF,
        E_EFFECT_AFTER_END,
    }
)
V3_CODES: frozenset[str] = frozenset(
    {
        E_ID_DUP,
        E_REF_MISSING,
        E_LOCAL_SCOPE,
        E_LOCAL_EVENT_SCOPE,
        E_TIMELINE_CYCLE,
        E_FACT_CONFLICT,
        E_CONCLUSION_CYCLE,
        E_TIER_EVENT_REF,
        E_CLOCK_KEYS,
        E_TIME_COST,
        E_CLOCK_END_UNBOUND,
        E_TIMEOUT_OMEN_MISSING,
        E_NO_ALWAYS_ACTION,
        E_INTERRUPT_NO_EXIT,
        E_INTERRUPT_EXIT,
        E_NESTED_INTERRUPT,
        E_POLARITY,
        E_EVENT_AT_INIT,
        E_STRUCTURE,
        E_DIM_LIMIT,
        E_CP_CANDIDATES,
        E_CP_UNIFORM,
        E_CP_CONSUME,
        E_CP_SHARED,
        E_CP_GATED,
        E_CP_COUNT,
    }
)
V4_CODES: frozenset[str] = frozenset(
    {
        E_STATE_BUDGET,
        E_METRIC_MISSING,
        E_FAULT_REACHABLE,
        E_DEAD_SCENE,
        E_DEAD_ACTION,
        E_GREY_FOREVER,
        E_DEAD_EVENT,
        E_DEAD_ENDING,
        E_NO_SAFE_ENDING,
        E_TRUE_END_UNREACHABLE,
        E_DOOM_UNCONTROLLED,
        E_CP_UNINFERABLE,
        E_CP_MID_NO_EFFECT,
        E_REDUNDANCY,
        E_REDUNDANCY_FINAL,
        W_DEAD_DISPLAY,
    }
)
LOAD_CODES: frozenset[str] = frozenset({E_HASH_MISMATCH, E_METRIC_UNKNOWN})
TEXT_CODES: frozenset[str] = frozenset(
    {E_TEXT_DEAD_VARIANT, E_SPOILER_TERM, E_INTERACTABLE_UNCOVERED, E_CP_ASYMMETRIC}
)
MODEL_CODES: frozenset[str] = frozenset(
    {M_UNDECLARED_INTERACTABLE, M_SEMANTIC_SPOILER, M_OPTION_LEAK, M_BLIND_INFERENCE_FAIL}
)
PATCH_CODES: frozenset[str] = frozenset({E_PATCH_SCOPE})
FAULT_CODES: frozenset[str] = frozenset(
    {
        F_PROGRESS_RANGE,
        F_ITEM_RANGE,
        F_FLAG_IRREVERSIBLE,
        F_MOVE_TO_INTERRUPT,
        F_ACT_BACKWARD,
        F_NOT_INTERRUPT,
        F_NESTED_INTERRUPT,
        F_NOT_IN_INTERRUPT,
        F_CASCADE_DEPTH,
        F_ORACLE_CONTRACT,
    }
)
ALL_CODES: frozenset[str] = (
    V1_CODES
    | V2_CODES
    | V3_CODES
    | V4_CODES
    | LOAD_CODES
    | TEXT_CODES
    | MODEL_CODES
    | PATCH_CODES
    | FAULT_CODES
)


def issue_code_for(error_type: str) -> str:
    """Pydantic 错误 type 转问题码：本项目码原样返回，内建错误一律 ``E_SCHEMA``（C0 第 1.1 节）。"""
    return error_type if error_type in ALL_CODES else E_SCHEMA


def metric_code(name: str, hard: bool) -> str:
    """指标问题的错误码：硬指标 ``E_METRIC_<NAME>``，软指标 ``W_METRIC_<NAME>``。"""
    return f"{'E' if hard else 'W'}_METRIC_{name.upper()}"


class TraceStep(ContractModel):
    action: ActionId
    answers: ChoiceTrace


class Issue(ContractModel):
    code: str
    severity: Severity
    message: str
    refs: list[str]
    trace: list[TraceStep] | None = None
    layer: Literal["V1", "V2", "V3", "V4", "LOAD", "TEXT", "MODEL"]


class Report(ContractModel):
    scenario_id: str
    issues: list[Issue]
    stats: list[tuple[str, float]]

    @property
    def passed(self) -> bool:
        """不存在 severity == error 的问题。"""
        return not any(i.severity == Severity.error for i in self.issues)
