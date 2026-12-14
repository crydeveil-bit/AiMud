"""G7 只读审校。以剧本中实际声明的 ID 核实模型引用。"""

from aimud.contracts.enums import ScaleTier
from aimud.contracts.llm import LLMClient
from aimud.contracts.pipeline import CriticReport
from aimud.contracts.scenario import Scenario
from aimud.llm import load_prompt
from aimud.validator.static import _all_defined_ids


def review_with_stats(
    sc: Scenario, *, llm_client: LLMClient, run_id: str
) -> tuple[CriticReport, int]:
    """返回过滤后的报告与整条丢弃的问题数，部分无效的引用只移除无效项。"""
    version, prompt = load_prompt("M9", "critic", 1)
    report = llm_client.generate_structured(
        CriticReport,
        run_id=run_id,
        layer="G7",
        tier="strong",
        system_prompt=prompt,
        # 中档保留整剧与全部跨幕引用，只省略能由 Scenario 无损恢复的默认字段。
        user_prompt=sc.model_dump_json(
            by_alias=True, exclude_defaults=sc.meta.scale == ScaleTier.medium
        ),
        prompt_version=version,
    ).parsed
    known = frozenset(_all_defined_ids(sc))
    kept = []
    for issue in report.issues:
        refs = list(dict.fromkeys(ref for ref in issue.refs if ref in known))
        if refs:
            kept.append(issue.model_copy(update={"refs": refs}))
    return CriticReport(issues=kept, summary=report.summary), len(report.issues) - len(kept)


def review_scenario(sc: Scenario, *, llm_client: LLMClient, run_id: str) -> CriticReport:
    """审校完整剧本，只输出问题单。"""
    report, _ = review_with_stats(sc, llm_client=llm_client, run_id=run_id)
    return report
