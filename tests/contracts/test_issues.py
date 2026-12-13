"""错误码常量（C0 第 12.1 节）与 Report / Issue。"""

import pytest
from pydantic import ValidationError

from aimud.contracts import issues as I
from aimud.contracts.enums import Severity
from aimud.contracts.issues import Issue, Report, TraceStep, issue_code_for, metric_code

# C0 第 12.1 节原文逐码清单（手写，用于比对常量）
V1 = [
    "E_SCHEMA",
    "E_ID_FORMAT",
    "E_VARIANT_DEFAULT",
    "E_CHECK_DEF",
    "E_SCHEMA_VERSION",
    "E_SEED_EMPTY",
    "E_SEED_RANGE",
    "E_TEXT_CHARS",
    "E_SUPPORT_EMPTY",
    "E_TEXT_EMPTY",
]
V2 = [
    "E_OUTCOME_KEYS",
    "E_DISPLAY_DEF",
    "E_EVENT_DEF",
    "E_RANGE_DEF",
    "E_TIER_DEF",
    "E_EFFECT_AFTER_END",
    "E_ACT_FIELD",
    "E_OFFSET_DEF",
    "E_TERMINAL_TAGS",
]
V3 = [
    "E_ID_DUP",
    "E_REF_MISSING",
    "E_LOCAL_SCOPE",
    "E_LOCAL_EVENT_SCOPE",
    "E_TIMELINE_CYCLE",
    "E_FACT_CONFLICT",
    "E_CONCLUSION_CYCLE",
    "E_TIER_EVENT_REF",
    "E_CLOCK_KEYS",
    "E_TIME_COST",
    "E_CLOCK_END_UNBOUND",
    "E_TIMEOUT_OMEN_MISSING",
    "E_NO_ALWAYS_ACTION",
    "E_INTERRUPT_NO_EXIT",
    "E_INTERRUPT_EXIT",
    "E_NESTED_INTERRUPT",
    "E_POLARITY",
    "E_EVENT_AT_INIT",
    "E_STRUCTURE",
    "E_DIM_LIMIT",
    "E_CP_CANDIDATES",
    "E_CP_UNIFORM",
    "E_CP_CONSUME",
    "E_CP_SHARED",
    "E_CP_GATED",
    "E_CP_COUNT",
    "E_ACT_SCOPE",
    "E_ACT_ADVANCE",
    "E_ENDING_META",
    "E_HOOK_DEF",
    "E_HOOK_NO_WITNESS",
    "E_CODEX_DEF",
    "E_SUMMARY_DEF",
    "E_CATALOG_REQUIRED",
    "E_QUERY_LIMIT",
]
LOAD = [
    "E_HASH_MISMATCH",
    "E_METRIC_UNKNOWN",
    "E_ACTIVE_RUN_UPGRADE",
    "E_REPLAY_DIVERGED",
    "E_VERSION_LOCK",
]
V4 = [
    "E_BRANCH_BUDGET",
    "E_EDGE_BUDGET",
    "E_STATE_BUDGET",
    "E_FAULT_REACHABLE",
    "E_DEAD_SCENE",
    "E_DEAD_ACTION",
    "E_GREY_FOREVER",
    "E_DEAD_EVENT",
    "E_DEAD_ENDING",
    "E_NO_SAFE_ENDING",
    "E_TRUE_END_UNREACHABLE",
    "E_DOOM_UNCONTROLLED",
    "E_CP_UNINFERABLE",
    "E_CP_MID_NO_EFFECT",
    "E_REDUNDANCY",
    "E_REDUNDANCY_FINAL",
    "W_DEAD_DISPLAY",
    "E_SUMMARY_UNDELIVERED",
    "E_EVENT_AT_ENTRY",
    "E_CP_CROSS_ACT",
    "E_CP_FINAL_NO_EFFECT",
    "E_CP_FINAL_BYPASS",
    "W_HOOK_EXCLUSIVE",
    "W_ACT_STATES",
]
TEXT = [
    "E_TEXT_DEAD_VARIANT",
    "E_SPOILER_TERM",
    "E_INTERACTABLE_UNCOVERED",
    "E_CP_ASYMMETRIC",
    "E_TEXT_LENGTH",
    "E_RENDER_INCOMPLETE",
    "E_STYLE_FORBIDDEN",
]
MODEL = [
    "M_UNDECLARED_INTERACTABLE",
    "M_SEMANTIC_SPOILER",
    "M_OPTION_LEAK",
    "M_BLIND_INFERENCE_FAIL",
]
PATCH = ["E_PATCH_SCOPE"]
FAULT = [
    "F_PROGRESS_RANGE",
    "F_ITEM_RANGE",
    "F_FLAG_IRREVERSIBLE",
    "F_MOVE_TO_INTERRUPT",
    "F_ACT_BACKWARD",
    "F_NOT_INTERRUPT",
    "F_NESTED_INTERRUPT",
    "F_NOT_IN_INTERRUPT",
    "F_CASCADE_DEPTH",
    "F_ORACLE_CONTRACT",
    "F_ACT_SCOPE",
    "F_ACT_ADVANCE",
]
CATALOG = ["E_CATALOG_DEF"]
RELEASE = ["E_METRIC_MISSING", "E_NO_MENU_PLAN", "E_DRAFT_TEXT"]
ALL = V1 + V2 + V3 + LOAD + V4 + TEXT + MODEL + PATCH + FAULT + CATALOG + RELEASE


@pytest.mark.parametrize("code", ALL)
def test_constant_exists_and_equals_name(code: str) -> None:
    assert getattr(I, code) == code


def test_no_duplicate_codes() -> None:
    assert len(ALL) == len(set(ALL))


def test_layer_sets_match_catalog() -> None:
    assert frozenset(CATALOG) == I.CATALOG_CODES
    assert frozenset(RELEASE) == I.RELEASE_CODES
    assert tuple(V2) == I.V2_ORDER
    assert frozenset(V1) == I.V1_CODES
    assert frozenset(V2) == I.V2_CODES
    assert frozenset(V3) == I.V3_CODES
    assert frozenset(V4) == I.V4_CODES
    assert frozenset(LOAD) == I.LOAD_CODES
    assert frozenset(TEXT) == I.TEXT_CODES
    assert frozenset(MODEL) == I.MODEL_CODES
    assert frozenset(PATCH) == I.PATCH_CODES
    assert frozenset(FAULT) == I.FAULT_CODES
    assert frozenset(ALL) == I.ALL_CODES


def test_no_unlisted_code_constants() -> None:
    consts = {
        n
        for n, v in vars(I).items()
        if isinstance(v, str) and n.isupper() and n == v and n[:2] in {"E_", "W_", "M_", "F_"}
    }
    assert consts == set(ALL)


def test_metric_code() -> None:
    assert metric_code("option_density", True) == "E_METRIC_OPTION_DENSITY"
    assert metric_code("safe_min_turns", False) == "W_METRIC_SAFE_MIN_TURNS"
    assert metric_code("LUCK", True) == "E_METRIC_LUCK"


def test_report_passed_and_roundtrip() -> None:
    warn = Issue(
        code=I.W_DEAD_DISPLAY,
        severity=Severity.warning,
        message="m",
        refs=["AC_a__b"],
        trace=None,
        layer="V4",
    )
    err = Issue(
        code=I.E_DEAD_SCENE,
        severity=Severity.error,
        message="m",
        refs=[],
        trace=[
            TraceStep(
                action="AC_a__b", answers=(("check:AC_a__b", "success"), ("cost:CS_x@AC_a__b", 1))
            )
        ],
        layer="V4",
    )
    assert Report(scenario_id="s", issues=[], stats=[]).passed
    assert Report(scenario_id="s", issues=[warn], stats=[("x", 1.0)]).passed
    r = Report(scenario_id="s", issues=[warn, err], stats=[("x", 1.0)])
    assert not r.passed
    again = Report.model_validate_json(r.model_dump_json())
    assert again == r
    assert again.issues[1].trace is not None
    assert again.issues[1].trace[0].answers[1][1] == 1


def test_issue_layer_and_frozen() -> None:
    with pytest.raises(ValidationError):
        Issue(code="x", severity=Severity.error, message="m", refs=[], trace=None, layer="V9")  # type: ignore[arg-type]
    i = Issue(code="x", severity=Severity.error, message="m", refs=[], trace=None, layer="V1")
    with pytest.raises(ValidationError):
        i.code = "y"


@pytest.mark.parametrize(
    "code",
    [
        "E_ID_FORMAT",
        "E_OUTCOME_KEYS",
        "E_EFFECT_AFTER_END",
        "E_REF_MISSING",
        "E_HASH_MISMATCH",
        "E_METRIC_UNKNOWN",
        "E_SCHEMA",
        "F_PROGRESS_RANGE",
    ],
)
def test_issue_code_for_known(code: str) -> None:
    assert code in I.ALL_CODES
    assert issue_code_for(code) == code


@pytest.mark.parametrize(
    "error_type", ["missing", "extra_forbidden", "int_parsing", "union_tag_invalid"]
)
def test_issue_code_for_builtin(error_type: str) -> None:
    assert issue_code_for(error_type) == "E_SCHEMA"
