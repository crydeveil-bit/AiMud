"""仅在编译时持有的决定索引。任何重排都要先和计划的绑定核对。"""

from dataclasses import dataclass

from aimud.compiler.common import GateError
from aimud.contracts import issues
from aimud.contracts.conditions import CondClockCmp, _walk
from aimud.contracts.effects import (
    AdvanceAct,
    EndScenario,
    EnterInterrupt,
    ExitInterrupt,
    GiveItem,
    GrantKnowledge,
    MoveTo,
)
from aimud.contracts.pipeline import StructuralScenario, content_digest


@dataclass(frozen=True, slots=True)
class Bindings:
    provisions: tuple[tuple[str, str, int, str], ...]
    # 抉择（若有）、行动、结果、效果位置、移动种类、幕、场景或终局。
    routes: tuple[tuple[str, str, str, int, str, str, str], ...]
    choices: tuple[tuple[str, str, str], ...]
    clocks: tuple[tuple[str, str, str, int], ...]
    windows: tuple[tuple[str, str], ...]
    entries: tuple[tuple[str, tuple[str, ...]], ...]
    displays: tuple[tuple[str, str], ...]


def capture(sc: StructuralScenario) -> Bindings:
    """按来源、结果和效果序号记录，区分同一目标上的不同路线。"""
    grants = []
    routes = []
    clocks: list[tuple[str, str, str, int]] = []
    displays = [(o.id, content_digest((o.scene, o.order, o.when))) for o in sc.overlays]
    windows = [
        (sc.structure.start_scene, content_digest(sc.structure.entry_hooks)),
        *(
            (k.id, content_digest((k.act, k.fact_refs, k.summary_of)))
            for k in sc.qualities.knowledge
        ),
    ]
    cp_by_action = {
        c.action: cp.id for cp in sc.structure.archetype_data.choice_points for c in cp.candidates
    }
    for act in sc.structure.acts:
        windows.append(
            (act.id, content_digest((act.time, act.entry_offset, act.clock, act.interface_vars)))
        )
    for scene in sc.scenes:
        windows.append(
            (scene.id, content_digest((scene.act, scene.kind, [a.id for a in scene.actions])))
        )
        for a in scene.actions:
            displays.append((a.id, content_digest([v.when for v in a.label])))
            for field, condition in (("visible", a.visible_when), ("enabled", a.enabled_when)):
                if condition is not None:
                    clocks.extend(
                        (a.id, field, node.cmp.value, node.value)
                        for node in _walk(condition)
                        if isinstance(node, CondClockCmp)
                    )
            windows.append(
                (
                    a.id,
                    content_digest(
                        (
                            a.visible_when,
                            a.enabled_when,
                            a.repeat,
                            a.time_cost,
                            a.check,
                            [
                                (outcome, b.effects, b.cost_tags, b.disposition_tags)
                                for outcome, b in a.outcomes
                            ],
                        )
                    ),
                )
            )
            for outcome, block in a.outcomes:
                for i, effect in enumerate(block.effects):
                    if isinstance(effect, GrantKnowledge | GiveItem):
                        grants.append(
                            (
                                a.id,
                                outcome.value,
                                i,
                                effect.k if isinstance(effect, GrantKnowledge) else effect.var,
                            )
                        )
                    if isinstance(
                        effect, MoveTo | EnterInterrupt | ExitInterrupt | AdvanceAct | EndScenario
                    ):
                        if isinstance(effect, AdvanceAct):
                            target_act, target = effect.act, effect.entry
                        elif isinstance(effect, MoveTo | EnterInterrupt):
                            target_act, target = scene.act, effect.scene
                        elif isinstance(effect, EndScenario):
                            target_act, target = scene.act, effect.ending
                        else:
                            target_act, target = scene.act, ""
                        routes.append(
                            (
                                cp_by_action.get(a.id, ""),
                                a.id,
                                outcome.value,
                                i,
                                effect.type,
                                target_act,
                                target,
                            )
                        )
    for event in sc.events:
        windows.append(
            (
                event.id,
                content_digest(
                    (event.act, event.when, event.kind, event.trigger_mode, event.effects)
                ),
            )
        )
        for i, effect in enumerate(event.effects):
            if isinstance(effect, GrantKnowledge | GiveItem):
                grants.append(
                    (
                        event.id,
                        "event",
                        i,
                        effect.k if isinstance(effect, GrantKnowledge) else effect.var,
                    )
                )
    return Bindings(
        tuple(grants),
        tuple(routes),
        tuple(
            (cp.id, cp.scene, content_digest(cp))
            for cp in sc.structure.archetype_data.choice_points
        ),
        tuple(clocks),
        tuple(windows),
        tuple((act.id, tuple(act.entry_scenes)) for act in sc.structure.acts),
        tuple(displays),
    )


def verify(sc: StructuralScenario, bindings: Bindings) -> None:
    observed = capture(sc)
    for field, code in (
        ("choices", issues.E_CP_CANDIDATES),
        ("entries", issues.E_ACT_ADVANCE),
        ("provisions", issues.E_REDUNDANCY),
        ("routes", issues.E_STRUCTURE),
        ("clocks", issues.E_STRUCTURE),
        ("windows", issues.E_STRUCTURE),
        ("displays", issues.E_STRUCTURE),
    ):
        old = getattr(bindings, field)
        new = getattr(observed, field)
        if old == new:
            continue
        # 不回传正文、完整条件或哈希，只指向第一项发生漂移的决定。
        i = next(
            (i for i, (a, b) in enumerate(zip(old, new, strict=False)) if a != b),
            min(len(old), len(new)),
        )
        row = old[i] if i < len(old) else new[i]
        refs = [key for key in row[:2] if key] if field == "routes" else [row[0]]
        raise GateError(code, f"私有绑定与合并结果不符（{field}）", *refs)
