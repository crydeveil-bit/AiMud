"""编译私有的场景身份、行动与授证约束。所有机械信息从已规划结构和真实图获取。"""

import re
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from aimud.contracts import issues
from aimud.contracts.analysis import Analysis
from aimud.contracts.effects import AdvanceAct, EnterInterrupt, GrantKnowledge, MoveTo
from aimud.contracts.pipeline import SceneContract, TextRenderBundle
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index, completed_ticks

type Row = dict[str, Any]
type Evidence = dict[str, list[dict[str, str]]]


# 单字“到/向/入”等也能组成看到、望向、映入，不能凭词尾推断玩家移动。
_MOVE = re.compile(
    r"(?:前往|去往|进入|穿过|移至|[走赶来回退绕跑移转挪]到|[走转奔跑迈]向|"
    r"[走迈跨钻跑]进|[走步踏迈跨钻转]入)了?|(?:(?<!\w)|(?<=[你后再就先]))[去往进到入抵]"
)
_NOT_MOVING = re.compile(
    r"(?:不|未|没|别|勿|并非|禁止|不准|试图|无法|拒绝|放弃|打算|准备|想)"
    r"(?:[是有能曾要得再会想敢愿去法]|继续|来得及)*$"
)


def _moves_to(text: str, dest: str, places: Sequence[str]) -> bool:
    """按最后一次明确的位移核对落点。短地名可能是另一完整地名的前缀。"""
    compact = "".join(text.split())
    arrived = False
    for verb in _MOVE.finditer(compact):
        tail = compact[verb.end() :]
        target = max((p for p in places if tail.startswith(p)), key=len, default="")
        if not target:
            continue
        if _NOT_MOVING.search(compact, 0, verb.start()) or tail[len(target) :].startswith(
            ("的路", "的方向", "的通道", "失败", "未成功", "未果", "未遂", "不成")
        ):
            if target == dest:
                arrived = False
            continue
        arrived = target == dest
    return arrived


def identity(seed: str) -> tuple[str, str]:
    parts = seed.split("｜")
    return (parts[0], parts[1]) if len(parts) == 3 else ("", "")


def check_places(places: list[str]) -> None:
    from aimud.compiler.common import GateError

    names: set[str] = set()
    landmarks: set[str] = set()
    settings: set[str] = set()
    for seed in places:
        name, mark = identity(seed)
        setting = "".join(c for c in seed.rpartition("｜")[2] if c.isalnum())
        if (
            not 2 <= len(name) <= 6
            or not 2 <= len(mark) <= 8
            or not all(ch.isalpha() for ch in name + mark)
            or not setting
            or setting in settings
            or name in names
            or mark in landmarks
            or name == mark
            or any(x in mark or mark in x for x in landmarks)
        ):
            raise GateError(issues.E_FACT_CONFLICT, "每场须写不重复的短地名｜独有地标｜布景")
        names.add(name)
        landmarks.add(mark)
        settings.add(setting)


def enrich(
    sc: Scenario,
    analysis: Analysis | None,
    contracts: Sequence[SceneContract],
    rules: dict[tuple[str, int], Row],
    evidence: Evidence | None = None,
) -> None:
    """G6、M8 复用相同的逐槽读集。计时区间是执行前的保守包络。"""
    places = {c.scene: identity(c.summary) for c in contracts}
    times: dict[str, set[int]] = defaultdict(set)
    if analysis:
        idx = build_index(sc)
        for key in analysis.keys():  # noqa: SIM118
            state = analysis.state(key)
            if state.ended is None:
                tick = completed_ticks(idx, state)
                times[state.scene].add(tick)
                for item in analysis.menu(key):
                    if item.enabled:
                        times[item.action].add(tick)
    details: dict[str, Row] = {}
    bindings = {k.id: set(k.fact_refs) for k in sc.qualities.knowledge}
    granted = {
        e.id + "/text": [x.k for x in e.effects if isinstance(x, GrantKnowledge)] for e in sc.events
    }
    for scene in sc.scenes:
        name, mark = places.get(scene.id, ("", ""))
        if name:
            details[scene.id + "/first_visit"] = dict(place=name, landmark=mark)
            details[scene.id + "/revisit"] = dict(place=name)
        for action in scene.actions:
            label = details[action.id + "/label"] = dict(time_cost=action.time_cost)
            destinations = []
            for outcome, b in action.outcomes:
                slot = f"{action.id}/outcome/{outcome}/text"
                granted[slot] = [x.k for x in b.effects if isinstance(x, GrantKnowledge)]
                info = details[slot] = dict(time_cost=action.time_cost)
                for x in b.effects:
                    if isinstance(x, MoveTo | EnterInterrupt | AdvanceAct):
                        dest = x.entry if isinstance(x, AdvanceAct) else x.scene
                        info["destination"] = places.get(dest, ("", ""))[0] or dest
                        info["transition"] = x.type
                        if isinstance(x, MoveTo | EnterInterrupt) and dest != scene.id:
                            destinations.append(info["destination"])
                if not b.effects and action.time_cost and action.check is None:
                    info["wait"] = True
            if destinations:
                label["possible_destinations"] = sorted(set(destinations))
                if len(action.outcomes) == 1 and name:
                    label["destination"] = destinations[0]
            if (
                action.check is None
                and action.time_cost
                and all(not b.effects for _, b in action.outcomes)
            ):
                label["wait"] = True
    for (slot, _), row in rules.items():
        owner = slot.partition("/")[0]
        row.update(details.get(slot, {}))
        if ticks := times.get(owner):
            row["tick_range"] = [min(ticks), max(ticks)]
        if evidence:
            granted_ids = (
                [owner]
                if slot.endswith("/journal")
                else [
                    k
                    for k in granted.get(slot, [])
                    if k in row["min_knowledge"]
                    and bindings[k].issubset(row["allowed_facts"] or ())
                ]
            )
            if rows := [entry for k in granted_ids for entry in evidence.get(k, [])]:
                row["evidence_rows"] = rows


def check_narrative(payload: Row, part: TextRenderBundle) -> None:
    """写作和补丁共用。新式场景的位移和地标必须见于玩家文本。"""
    from aimud.compiler.common import GateError

    texts = {(v.slot, v.variant_index): v.text for v in part.variants}
    places = payload.get("places", {})
    for row in payload["slots"]:
        slot, i = row["slot"], row["variant_index"]
        text = texts[slot, i]

        def reject(reason: str, slot: str = slot, i: int = i) -> None:
            raise GateError(issues.E_RENDER_INCOMPLETE, reason, slot, str(i))

        if any(row.get(k) and row[k] not in text for k in ("place", "landmark")):
            reject("按本场 place、landmark 逐字写地名与地标")
        if places:
            if slot.endswith("/first_visit"):
                if any(m in text for m in payload.get("foreign_landmarks", ())):
                    reject("不得搬用其他房间独有的地标")
                if any(t not in text for t in payload.get("stage_objects", ())):
                    reject("须在首访布景中逐一放置全部 stage_objects")
            dest = row.get("destination")
            if (
                dest
                and row.get("transition") != "advance_act"
                and not _moves_to(text, dest, (dest, *places.values()))
            ):
                reject(f"按钮及结果须明确移动到{dest}")
            if (
                row.get("wait")
                and slot.endswith("/label")
                and not any(w in text for w in ("等", "稍候", "停留", "静候", "守候"))
            ):
                reject("耗时无实质效果，须明确等待")
            if row.get("tick_range", [None])[0] == 0 and any(
                p in text for p in ("计时牌停在末格附近", "时钟已到末格", "时钟只剩最后一格")
            ):
                reject("开场即可能读到此段，不可断言时钟即将耗尽")
        if slot.startswith("ED_"):
            for entry in payload.get("entrances", {}).get(slot.partition("/")[0], []):
                if any(
                    len(s.strip()) >= 8 and text.lstrip().startswith(s.strip())
                    for s in entry.get("results", ())
                ):
                    reject("结局不得逐字复述上一行动的整段结果")
