"""G7 只读审校。以剧本中实际声明的 ID 核实模型引用。"""

import json

from aimud.contracts.enums import ScaleTier
from aimud.contracts.llm import LLMClient
from aimud.contracts.pipeline import CriticReport
from aimud.contracts.scenario import Scenario
from aimud.llm import load_prompt
from aimud.validator.static import _all_defined_ids

# 仅供 M9 阅读的中档简写，和 critic.v1 的说明一致。不能作为 Scenario 或游玩包落盘。
_ACTION_DEFAULTS = {"visible_when": {"op": "true"}, "repeat": "repeatable", "time_cost": 1}


def _review_input(sc: Scenario) -> str:
    """保留同场的动作、结果和效果。只合并重复值，条件变体不展平。"""
    if sc.meta.scale != ScaleTier.medium:
        return sc.model_dump_json(by_alias=True)
    story = sc.model_dump(mode="json", by_alias=True, exclude_defaults=True)
    for scene in story["scenes"]:
        for action in scene["actions"]:
            for key, value in _ACTION_DEFAULTS.items():
                if action[key] == value:
                    del action[key]
            label = action["label"]
            if len(label) == 1 and label[0].keys() == {"text"}:
                action["label"] = label[0]["text"]
            for _, block in action["outcomes"]:
                variants = block["text"]
                if len(variants) == 1 and variants[0].keys() == {"text"}:
                    block["text"] = variants[0]["text"]
                    if block["narration_seed"] == block["text"]:
                        del block["narration_seed"]
            if len(action["outcomes"]) == 1 and action["outcomes"][0][0] == "success":
                action["success"] = action.pop("outcomes")[0][1]
    return json.dumps(story, ensure_ascii=False, separators=(",", ":"))


def _restore_review_input(message: str) -> Scenario:
    """审计用逆变换。补回压缩项后仍须通过正式契约。"""
    story = json.loads(message)
    if story["meta"]["scale"] != ScaleTier.medium:
        return Scenario.model_validate(story)
    for scene in story["scenes"]:
        for action in scene["actions"]:
            for key, value in _ACTION_DEFAULTS.items():
                action.setdefault(key, value)
            if isinstance(action["label"], str):
                action["label"] = [{"text": action["label"]}]
            if "success" in action:
                action["outcomes"] = [["success", action.pop("success")]]
            for _, block in action["outcomes"]:
                if isinstance(block["text"], str):
                    block.setdefault("narration_seed", block["text"])
                    block["text"] = [{"text": block["text"]}]
    return Scenario.model_validate(story)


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
        user_prompt=_review_input(sc),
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
