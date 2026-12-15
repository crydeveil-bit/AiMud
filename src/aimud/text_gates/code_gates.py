"""G6 文本硬门禁。逐变体复用 M2 的文本位、长度约束和可达性取样。"""

from collections.abc import Iterator, Mapping, Sequence

from aimud.contracts import issues
from aimud.contracts.analysis import Analysis
from aimud.contracts.enums import Severity
from aimud.contracts.issues import Issue
from aimud.contracts.pipeline import ContentPrefs, SceneContract
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import ScenarioIndex
from aimud.validator.text_checks import _slots, text_checks

# style-guide.md v1.0 §2.1。没有显式豁免时，不能仅凭引号或实体名称跳过检查。
FORBIDDEN_TERMS = (
    "！",
    "!",
    "恐怖",
    "诡异",
    "毛骨悚然",
    "不寒而栗",
    "令人发指",
    "胆战心惊",
    "魂飞魄散",
    "惊恐万状",
    "阴森森",
    "脊背发凉",
    "汗毛倒竖",
    "令人窒息的恐惧",
    "不可名状",
    "疯狂的嘶吼",
    "歇斯底里",
    "猛然扑来",
    "突然跳出",
    "凄厉的尖叫",
    "刺耳的尖叫",
    "血盆大口",
    "青面獠牙",
    "鬼影幢幢",
    "渗出鲜血",
    "嘴角勾起",
    "冷笑一声",
    "瞳孔骤缩",
    "倒吸一口凉气",
    "竟恐怖如斯",
    "系统提示",
    "属性提升",
    "理智值下降",
    "SAN值",
    "好感度",
    "触发隐藏任务",
)


def _style_checks(sc: Scenario, idx: ScenarioIndex, prefs: ContentPrefs | None) -> Iterator[Issue]:
    terms = dict.fromkeys(FORBIDDEN_TERMS)
    if prefs:
        for term in (*prefs.banned_elements, *prefs.banned_motifs):
            if term.strip():
                terms[term] = None
    for slot in _slots(sc, idx):
        for i, text in enumerate(slot.texts):
            if "[DRAFT:" in text:
                yield Issue(
                    code=issues.E_DRAFT_TEXT,
                    severity=Severity.error,
                    layer="RELEASE",
                    refs=[slot.name, str(i)],
                    message="含未渲染的占位文本",
                )
            if hits := [term for term in terms if term in text]:
                yield Issue(
                    code=issues.E_STYLE_FORBIDDEN,
                    severity=Severity.error,
                    layer="TEXT",
                    refs=[slot.name, str(i)],
                    message=f"命中画风或用户禁用词：{'、'.join(hits)}",
                )


def _coverage(
    sc: Scenario,
    analysis: Analysis,
    contracts: Sequence[SceneContract] | Mapping[str, SceneContract],
) -> Iterator[Issue]:
    # 同一入口下至少有一次真正可点，不能向另一个开局借按钮。具体时态另按屏审校。
    rows = list(contracts.values() if isinstance(contracts, Mapping) else contracts)
    wanted = {c.scene for c in rows if c.interactables}
    if not wanted:
        return
    labels: dict[str, dict[object, set[str]]] = {scene: {} for scene in wanted}
    for key in analysis.keys():  # noqa: SIM118
        state = analysis.state(key)
        if state.scene in wanted and not state.ended:
            choices = [m.label for m in analysis.menu(key) if m.enabled]
            for source in analysis.sources(key):
                labels[state.scene].setdefault(source, set()).update(choices)
    names = {e.id: (e.name, *e.aliases) for e in sc.truth.entities}
    for contract in rows:
        for entity in dict.fromkeys(contract.interactables):
            screens = labels[contract.scene]
            if not screens or not all(
                any(
                    name.strip() and name in label
                    for name in names.get(entity, ())
                    for label in menu
                )
                for menu in screens.values()
            ):
                yield Issue(
                    code=issues.E_INTERACTABLE_UNCOVERED,
                    severity=Severity.error,
                    layer="TEXT",
                    refs=[contract.scene, entity],
                    message=f"{contract.scene} 的可达菜单中没有引用 {entity} 的行为",
                )


def run_text_code_gates(
    sc: Scenario,
    idx: ScenarioIndex,
    analysis: Analysis,
    *,
    contracts: Sequence[SceneContract] | Mapping[str, SceneContract] | None = None,
    content_prefs: ContentPrefs | None = None,
) -> list[Issue]:
    """返回全部违规位置。手写剧本无 G3 合同时仍执行词表、画风和草稿检查。"""
    errors = text_checks(sc, idx, analysis)
    if contracts:
        errors.extend(_coverage(sc, analysis, contracts))
    errors.extend(_style_checks(sc, idx, content_prefs))
    order = {code: i for i, code in enumerate(issues.CODE_PRIORITY["TEXT"])}
    errors.sort(key=lambda issue: order.get(issue.code, len(order)))
    return errors
