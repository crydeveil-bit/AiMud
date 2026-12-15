"""用同一场景的原文定位 M12a 交互承诺，M8 只接收核实过的片段。"""

from itertools import batched

from aimud.contracts import issues
from aimud.contracts.issues import Issue
from aimud.contracts.scenario import Scenario, Scene
from aimud.contracts.text import text_slot_id

MESSAGE_PREFIX = "文本暗示未声明的交互对象："
type Passage = tuple[str, int, str]
type Passages = dict[str, list[Passage]]


def scene_passages(sc: Scenario, scene: Scene) -> Passages:
    """每个输入数组的位置对应唯一 (slot, variant_index, text)，不含按钮与外场原文。"""
    return {
        "first_visit": [
            (text_slot_id("first_visit", scene.id), i, v.text)
            for i, v in enumerate(scene.text.first_visit)
        ],
        "revisit": [
            (text_slot_id("revisit", scene.id), i, v.text) for i, v in enumerate(scene.text.revisit)
        ],
        "overlays": [
            (text_slot_id("overlay", o.id), 0, o.text) for o in sc.overlays if o.scene == scene.id
        ],
        "outcomes": [
            (text_slot_id("outcome", a.id, outcome), i, v.text)
            for a in scene.actions
            for outcome, block in a.outcomes
            for i, v in enumerate(block.text)
        ],
    }


def grounded_mentions(sc: Scenario, issue: Issue) -> list[Passage]:
    """从当前版本重验场景、变体、字符区间和引文。旧归档只在同场原文中查找。"""
    if (
        issue.code != issues.M_UNDECLARED_INTERACTABLE
        or not issue.refs
        or not issue.message.startswith(MESSAGE_PREFIX)
    ):
        return []
    scene = next((s for s in sc.scenes if s.id == issue.refs[0]), None)
    if scene is None:
        return []
    texts = {
        (slot, i): text for group in scene_passages(sc, scene).values() for slot, i, text in group
    }
    texts.update({(e.id + "/text", i): v.text for e in sc.events for i, v in enumerate(e.text)})
    body = issue.message.removeprefix(MESSAGE_PREFIX)
    if len(issue.refs) == 1:
        return [
            (slot, i, quote)
            for quote in dict.fromkeys(body.split("、"))
            if quote.strip() and len(quote) <= 32
            for (slot, i), text in texts.items()
            if quote in text
        ]

    found: list[Passage] = []
    for ref in batched(issue.refs[1:], 4):
        if len(ref) != 4 or not all(n.isascii() and n.isdigit() and len(n) <= 6 for n in ref[1:]):
            return []
        slot = ref[0]
        i, start, stop = map(int, ref[1:])
        text = texts.get((slot, i), "")
        quote = text[start:stop]
        if not quote.strip() or len(quote) > 32 or stop > len(text):
            return []
        found.append((slot, i, quote))
    if body != "、".join(dict.fromkeys(quote for _, _, quote in found)):
        return []
    return list(dict.fromkeys(found))
