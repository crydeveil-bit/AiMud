"""G7 只读审校。以剧本中实际声明的 ID 核实模型引用。"""

import json

from aimud.contracts.archetypes.investigation import proof_closure
from aimud.contracts.enums import ScaleTier
from aimud.contracts.llm import LLMClient
from aimud.contracts.pipeline import CriticReport
from aimud.contracts.scenario import Scenario
from aimud.llm import load_prompt
from aimud.text_gates.reading import Reading
from aimud.validator.static import _all_defined_ids

# 仅供 M9 阅读的中档简写，和 critic.v1 的说明一致。不能作为 Scenario 或游玩包落盘。
_ACTION_DEFAULTS = {"visible_when": {"op": "true"}, "repeat": "repeatable", "time_cost": 1}


def _single_mentions(sc: Scenario) -> dict[str, list[str]]:
    """非证明笔记单独点名某个候选仅供强审复核，不以提及或正确位作判据。"""
    order = {a.id: a.order for a in sc.structure.acts}
    rooms = {s.id: order[s.act] for s in sc.scenes if s.act}
    result = {}
    for cp in sc.structure.archetype_data.choice_points:
        proof = proof_closure(sc, cp)
        values = [c.value for c in cp.candidates]
        mentions = [
            k.id
            for k in sc.qualities.knowledge
            if k.id not in proof
            and (not k.act or order[k.act] <= rooms[cp.scene])
            and sum(v in k.journal for v in values) == 1
            and any(len(v) >= 2 and v in k.journal for v in values)
        ]
        if mentions:
            result[cp.id] = mentions
    return result


def _review_input(sc: Scenario, reading: Reading | None = None) -> str:
    """保留同场的动作、结果和效果。只合并重复值，条件变体不展平。"""
    medium = sc.meta.scale == ScaleTier.medium
    story = sc.model_dump(mode="json", by_alias=True, exclude_defaults=medium)
    if reading is not None:
        # 引用同一份剧本中的实际前文，不能拿上一个按钮替代时钟导致的终止。
        story["single_mentions"] = _single_mentions(sc)
        story["ending_paths"] = {
            e.id: {
                "entrances": reading.entrances.get(e.id, []),
                "preceding_alternatives": [
                    reading.previous.get((e.id + "/text", i), []) for i in range(len(e.text))
                ],
            }
            for e in sc.endings
        }
    if not medium:
        return json.dumps(story, ensure_ascii=False, separators=(",", ":"))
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
    story.pop("ending_paths", None)
    story.pop("single_mentions", None)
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
    return review_with_paths(sc, None, llm_client=llm_client, run_id=run_id)


def review_with_paths(
    sc: Scenario, reading: Reading | None, *, llm_client: LLMClient, run_id: str
) -> tuple[CriticReport, int]:
    version, prompt = load_prompt("M9", "critic", 1)
    report = llm_client.generate_structured(
        CriticReport,
        run_id=run_id,
        layer="G7",
        tier="strong",
        system_prompt=prompt,
        user_prompt=_review_input(sc, reading),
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
