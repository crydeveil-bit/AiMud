"""文本选择与渲染（C0 7、11.2）。"""

from __future__ import annotations

import contextlib
import weakref
from collections.abc import Sequence

from aimud.contracts.ids import OverlayId
from aimud.contracts.interpreter_api import StepResult
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import ScenarioIndex, State
from aimud.contracts.text import TextRef, TextVariant, text_slot_id

from ._compiled import compile_scenario, select_compiled


def select_variant(
    sc: Scenario, idx: ScenarioIndex, s: State, variants: Sequence[TextVariant]
) -> int:
    """C0 7：第一个 when 成立项的下标；都不成立返回 default（最后一项）的下标。"""
    cs = compile_scenario(sc, idx)
    for i, v in enumerate(variants):
        if v.when is None or cs.cond_fn(v.when, idx)(s):
            return i
    return len(variants) - 1


def active_overlays(sc: Scenario, idx: ScenarioIndex, s: State) -> list[OverlayId]:
    """C0 7：scene == s.scene 且 when 成立的叠加段落，按 (order, id) 升序。"""
    cs = compile_scenario(sc, idx)
    return [o.id for o in cs.scenes[s.scene].overlays if o.when(s)]


def render_opening(sc: Scenario, idx: ScenarioIndex, s0: State) -> list[TextRef]:
    """C0 11.2：起始场景 first_visit 选中的变体 + s0 下的全部叠加段落。"""
    cs = compile_scenario(sc, idx)
    scene = cs.scenes[s0.scene]
    out = [
        TextRef(slot=scene.first_visit.slot, variant_index=select_compiled(scene.first_visit, s0))
    ]
    out.extend(TextRef(slot=o, variant_index=0) for o in active_overlays(sc, idx, s0))
    return out


def render_turn(
    sc: Scenario, idx: ScenarioIndex, before: State, result: StepResult
) -> list[TextRef]:
    """C0 11.2：结果/事件文本 → 结局文本 或 新场景文本+叠加段落 或 新命中的叠加段落。"""
    cs = compile_scenario(sc, idx)
    after = result.state
    log = result.log
    out = list(log.rendered)  # 步骤 1
    if log.ended is not None:  # 步骤 2
        ed = cs.endings[log.ended]
        out.append(TextRef(slot=ed.slot, variant_index=select_compiled(ed, after)))
        return out
    if log.entered_new_scene:  # 步骤 3
        scene = cs.scenes[after.scene]
        first = not (before.visited >> idx.pos(after.scene)) & 1
        cv = scene.first_visit if first else scene.revisit
        out.append(TextRef(slot=cv.slot, variant_index=select_compiled(cv, after)))
        out.extend(TextRef(slot=o, variant_index=0) for o in active_overlays(sc, idx, after))
    else:  # 步骤 4：after 命中而 before 未命中，保持 after 中的顺序
        was = set(active_overlays(sc, idx, before))
        out.extend(
            TextRef(slot=o, variant_index=0)
            for o in active_overlays(sc, idx, after)
            if o not in was
        )
    return out


# ---- resolve_text：slot → 文本表（按 id(sc) 缓存，身份校验 + finalize 清理）

_SLOTS: dict[int, tuple[Scenario, dict[str, tuple[str, ...]]]] = {}


def _slot_table(sc: Scenario) -> dict[str, tuple[str, ...]]:
    key = id(sc)
    ent = _SLOTS.get(key)
    if ent is not None and ent[0] is sc:
        return ent[1]
    t: dict[str, tuple[str, ...]] = {}

    def put(slot: str, variants: Sequence[TextVariant]) -> None:
        t[slot] = tuple(v.text for v in variants)

    for scene in sc.scenes:
        put(text_slot_id("first_visit", scene.id), scene.text.first_visit)
        put(text_slot_id("revisit", scene.id), scene.text.revisit)
        for a in scene.actions:
            put(text_slot_id("label", a.id), a.label)
            for o, b in a.outcomes:
                put(text_slot_id("outcome", a.id, o), b.text)
    for e in sc.events:
        put(text_slot_id("event", e.id), e.text)
    for ed in sc.endings:
        put(text_slot_id("ending", ed.id), ed.text)
    for ov in sc.overlays:
        t[text_slot_id("overlay", ov.id)] = (ov.text,)
    if key not in _SLOTS:
        with contextlib.suppress(TypeError):  # 不可弱引用时放弃自动清理
            weakref.finalize(sc, _SLOTS.pop, key, None)
    _SLOTS[key] = (sc, t)
    return t


def resolve_text(sc: Scenario, ref: TextRef) -> str:
    """C0 7 文本位 ID：取 ``ref.slot`` 第 ``variant_index`` 个变体文本；slot 不存在抛 KeyError。"""
    return _slot_table(sc)[ref.slot][ref.variant_index]
