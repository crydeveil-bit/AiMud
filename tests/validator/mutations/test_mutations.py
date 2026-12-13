"""变异测试：每个 V3 / V4 / M2 指标错误码都必须被至少一个变异算子"杀死"（T-M2 任务书 1.4 节）。

* 算子见 ``mut_ops.py``：F1 的 dict → (变异后 dict, 预期错误码)，确定性、不改入参。
* 每个算子：变异后仍通过 V1 / V2（Pydantic）；``validate`` 报出预期码与声明的 ``also`` 码；
  且除这些之外不再报任何 V3 / V4 码（单点变异，指标码不计）。
* 覆盖表：自动生成"错误码 → 算子名列表"，写在同目录 ``coverage.md``；
  测试把现场生成的内容与已提交文件比对，**不一致则失败**；
  需要重写时用环境变量 ``UPDATE_COVERAGE=1`` 运行本测试（会改写 ``coverage.md`` 后通过）。
* 无误报：F1 原样用 micro 的 scale / metrics 校验，必须 0 个 issue。
* 同一剧本 + 配置只跑一次 ``validate``（见 ``mut_harness``）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import mut_harness as h
import pytest
from mut_ops import OPERATORS, SMALL_METRICS, Operator, text_basis

from aimud.contracts.issues import (
    E_CP_ASYMMETRIC,
    E_NO_MENU_PLAN,
    E_SPOILER_TERM,
    E_TEXT_DEAD_VARIANT,
    E_TEXT_LENGTH,
    V3_CODES,
    V4_CODES,
    metric_code,
)
from aimud.contracts.scenario import Scenario

# 从契约注册表取指标，增加或更换 M2 指标时自动要求变异覆盖。
_METRIC_KINDS = {t.name: t.kind for t in SMALL_METRICS.thresholds if t.producer == "M2"}
METRIC_CODES = frozenset(metric_code(n, kind == "hard") for n, kind in _METRIC_KINDS.items())
TEXT_TARGETS = frozenset({E_TEXT_DEAD_VARIANT, E_SPOILER_TERM, E_CP_ASYMMETRIC, E_TEXT_LENGTH})
TARGETS = V3_CODES | V4_CODES | METRIC_CODES | TEXT_TARGETS | {E_NO_MENU_PLAN}
COVERAGE_MD = Path(__file__).with_name("coverage.md")


def test_operator_names_unique() -> None:
    names = [op.name for op in OPERATORS]
    assert len(names) == len(set(names))


def test_f1_no_false_positive() -> None:
    """F1 原样（micro scale + metrics）：0 个 issue，自然也不含任何目标码。"""
    out = h.validate_dict(h.load_f1(), h.load_scale(), h.load_metrics())
    assert out.issues == []
    assert out.has_analysis
    assert out.report.passed
    assert not (out.codes & TARGETS)


def test_text_basis_and_menu_have_no_false_positive() -> None:
    config = h.load_scale(), h.load_metrics()
    assert h.validate_dict(text_basis(h.load_f1()), *config, gate="TEXT").issues == []
    assert h.validate_dict(h.load_f1(), *config, gate="RELEASE").issues == []


@pytest.mark.parametrize("op", OPERATORS, ids=[op.name for op in OPERATORS])
def test_operator_kills(op: Operator) -> None:
    f1 = h.load_f1()
    mutated, expected, scale, metrics = h.apply(op)
    # 确定性：再算一次结果相同
    again, expected2 = op.fn(h.load_f1())
    assert (again, expected2) == (mutated, expected)
    assert expected in TARGETS, f"{op.name}: 预期码 {expected} 不在目标集合"
    # 仍通过 V1 / V2
    Scenario.model_validate(mutated)
    if op.scale is None and op.metrics is None:
        assert mutated != f1, f"{op.name}: 变异没有改动剧本"

    out = h.validate_dict(mutated, scale, metrics, op.catalog, op.gate)
    must = {expected, *op.also}
    missing = must - out.codes
    assert not missing, f"{op.name}: 未报出 {sorted(missing)}；实际 {sorted(out.codes)}"
    # 单点变异：不应出现声明之外的 V3 / V4 码
    extra = (out.codes - METRIC_CODES) - must
    assert not extra, f"{op.name}: 多报了 {sorted(extra)}"
    # V3 层的变异在 V3 就应停止（无搜索产物）
    if expected in V3_CODES:
        assert not out.has_analysis


def _build_table() -> dict[str, list[str]]:
    """错误码 → 杀死它的算子名（按实际报出的目标码，算子名排序）。"""
    table: dict[str, list[str]] = {}
    for op in OPERATORS:
        _, out = h.run_operator(op)
        for code in sorted(out.codes & TARGETS):
            table.setdefault(code, []).append(op.name)
    return {c: sorted(ops) for c, ops in sorted(table.items())}


def _layer(code: str) -> str:
    if code in V3_CODES:
        return "V3"
    if code in V4_CODES:
        return "V4"
    if code in TEXT_TARGETS:
        return "TEXT"
    if code == E_NO_MENU_PLAN:
        return "RELEASE"
    return "指标"


def _render(table: dict[str, list[str]]) -> str:
    lines = [
        "# 变异测试覆盖表",
        "",
        "由 `test_mutations.py` 自动生成（`UPDATE_COVERAGE=1` 重写），不要手改。",
        "",
        f"算子 {len(OPERATORS)} 个；目标码 {len(TARGETS)} 个"
        f"（V3 {len(V3_CODES)}、V4 {len(V4_CODES)}、M2 指标 {len(METRIC_CODES)}、"
        f"TEXT {len(TEXT_TARGETS)}、菜单保底 1）。",
        "",
        "| 错误码 | 层 | 杀死它的算子 |",
        "|---|---|---|",
    ]
    for code in sorted(TARGETS, key=lambda c: (_layer(c), c)):
        ops = ", ".join(f"`{n}`" for n in table.get(code, []))
        lines.append(f"| `{code}` | {_layer(code)} | {ops} |")
    return "\n".join(lines) + "\n"


def test_coverage_complete_and_table_up_to_date() -> None:
    table = _build_table()
    # 目标码全集无遗漏
    assert TARGETS - set(table) == set(), f"未被杀死的码: {sorted(TARGETS - set(table))}"
    # 每个码至少有一个算子把它声明为预期码（不只是附带报出）
    declared: set[str] = set()
    for op in OPERATORS:
        expected, _ = h.run_operator(op)
        declared.add(expected)
    assert TARGETS - declared == set(), f"没有算子以其为预期码: {sorted(TARGETS - declared)}"

    text = _render(table)
    if os.environ.get("UPDATE_COVERAGE") == "1":
        COVERAGE_MD.write_text(text, encoding="utf-8", newline="\n")
    assert COVERAGE_MD.read_text(encoding="utf-8") == text, (
        "coverage.md 与现场生成的不一致；用 UPDATE_COVERAGE=1 重写后提交"
    )


def test_timeout_silent_turns_is_positive_in_mutant() -> None:
    """慢路径变异使 timeout_silent_turns 真正 > 0（手算为 2）（而不是靠负阈值硬触发）。"""
    op = next(o for o in OPERATORS if o.name == "metric_timeout_silent_turns")
    _, out = h.run_operator(op)
    stats = dict(out.report.stats)
    # 手算：站台 step 2 → 档案室 step 3 的状态注定；其后 3→4→5 两个无征兆回合，5→6 才有征兆
    assert stats["timeout_silent_turns"] == 2.0


def test_metric_stats_present_on_f1() -> None:
    out = h.validate_dict(h.load_f1(), h.load_scale(), h.load_metrics())
    stats = dict(out.report.stats)
    for name in _METRIC_KINDS:
        assert name in stats
    assert json.dumps(out.report.stats)  # 可序列化
