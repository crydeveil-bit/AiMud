"""从校验器的 ID 与反例轨迹生成最小补丁，不读问题文案，不执行补丁。"""

from collections.abc import Iterator, Sequence

from aimud.contracts import issues as codes
from aimud.contracts.archetypes.investigation import ChoicePoint
from aimud.contracts.conditions import CondAll, CondFlag, Condition, CondTrue, referenced_ids
from aimud.contracts.constants import ID_MAX_LEN
from aimud.contracts.effects import EnterInterrupt, ExitInterrupt
from aimud.contracts.enums import ActionTag, EventKind, Outcome, Repeat, SceneKind
from aimud.contracts.ids import local_scene_slug, scene_slug
from aimud.contracts.issues import Issue
from aimud.contracts.patch import AddAction, PatchOp, PatchSet, ReplaceCondition, SetField
from aimud.contracts.pipeline import DraftAction, DraftScene, StructuralScenario
from aimud.contracts.scenario import Action, Scenario, Scene

type Target = StructuralScenario | Scenario
type ScopedOp = tuple[str, PatchOp]


def _fallback(scene: Scene | DraftScene) -> AddAction | None:
    interrupt = scene.kind == SceneKind.interrupt
    for a in scene.actions:
        if (
            isinstance(a.visible_when, CondTrue)
            and a.enabled_when is None
            and a.repeat == Repeat.repeatable
            and a.time_cost >= 1
            and not any(isinstance(e, EnterInterrupt) for _, b in a.outcomes for e in b.effects)
            and (
                not interrupt
                or all(
                    b.effects and isinstance(b.effects[-1], ExitInterrupt) for _, b in a.outcomes
                )
            )
        ):
            return None

    prefix = f"AC_{scene_slug(scene.id)}__"
    stem = "exit" if interrupt else "wait"
    used = {a.id for a in scene.actions}
    aid = prefix + stem
    for i in range(1, len(used) + 3):
        if len(aid) <= ID_MAX_LEN and aid not in used:
            break
        aid = prefix + str(i)
    else:
        return None  # 场景名过长，无法再构造合法的局部 ID。

    draft = isinstance(scene, DraftScene)
    key = "seed" if draft else "text"
    text = "你退回了原处。" if interrupt else "你在原地等了片刻。"
    action = (DraftAction if draft else Action).model_validate(
        {
            "id": aid,
            "label": [{key: "退回原处" if interrupt else "等一等"}],
            "visible_when": {"op": "true"},
            "repeat": Repeat.repeatable,
            "time_cost": 1,
            "tags": [ActionTag.move if interrupt else ActionTag.wait],
            "outcomes": [
                [
                    Outcome.success,
                    {
                        "effects": [{"type": "exit_interrupt"}] if interrupt else [],
                        "text": [{key: text}],
                        "narration_seed": text,
                    },
                ]
            ],
        }
    )
    return AddAction(scene=scene.id, action=action)


def _uniform(scene: Scene | DraftScene, cp: ChoicePoint) -> Iterator[ReplaceCondition]:
    # 不猜测哪位候选的其他条件正确。只有去掉统一项后条件一致，才可无损补齐。
    actions = {a.id: a for a in scene.actions}
    guard = CondFlag(op="flag", var=cp.consume_flag, value=False)
    other: list[Condition] | None = None
    template: CondAll | None = None
    for candidate in cp.candidates:
        if candidate.action not in actions:
            return
        vis = actions[candidate.action].visible_when
        args = vis.args if isinstance(vis, CondAll) else [vis]
        rest: list[Condition] = [x for x in args if x != guard and not isinstance(x, CondTrue)]
        if (other is not None and other != rest) or any(
            cp.consume_flag in referenced_ids(x) for x in rest
        ):
            return
        other = rest
        if isinstance(vis, CondAll) and guard in args:
            template = vis
    condition = template or CondAll(op="all", args=[*(other or []), guard])
    for c in cp.candidates:
        if actions[c.action].visible_when != condition:
            yield ReplaceCondition(target=c.action, field="visible_when", condition=condition)


def _outcome_omen(action: Action | DraftAction, issue: Issue) -> SetField | None:
    # 检定行为仅给反例实际选中的结果加征兆，绝不能把所有结果一并标记。
    selected = {name for name, _ in action.outcomes if name.value in issue.refs}
    if issue.trace and issue.trace[-1].action == action.id:
        for key, answer in issue.trace[-1].answers:
            if key == f"check:{action.id}" and isinstance(answer, Outcome):
                selected.add(answer)
    if not selected and len(action.outcomes) == 1:
        selected.add(action.outcomes[0][0])
    for name, block in action.outcomes:
        if selected == {name} and not block.is_doom_omen:
            return SetField(
                target=action.id, field=f"outcomes.{name.value}.is_doom_omen", value=True
            )
    return None


def _event_omens(target: Target, issue: Issue) -> Iterator[ScopedOp]:
    events = {e.id: e for e in target.events}
    refs = [ref for ref in issue.refs if ref.startswith("EV_")]
    if issue.code == codes.E_TIMEOUT_OMEN_MISSING:
        # 每个缺征兆的时钟格只改一个已有 tick 事件。空格需要重做时钟计划。
        missing = []
        for act in target.structure.acts:
            for cell in act.clock.ticks[-2:]:
                if not refs and act.id not in issue.refs:
                    continue
                if any(events[e].is_doom_omen for e in cell.events if e in events):
                    continue
                for eid in reversed(cell.events):
                    if (
                        (not refs or eid in refs)
                        and eid in events
                        and events[eid].kind == EventKind.tick
                    ):
                        missing.append(eid)
                        break
        refs = missing
    for eid in refs:
        if eid in events and not events[eid].is_doom_omen:
            slug = local_scene_slug(eid)
            yield (
                f"SC_{slug}" if slug else "global",
                SetField(target=eid, field="is_doom_omen", value=True),
            )


def _time_cost(a: Action | DraftAction, capacity: int) -> int:
    # 合法的耗时等待也可没有 effects。仅处理校验明确指向的行为，保留 wait。
    if a.check is None and a.repeat == Repeat.repeatable and len(a.outcomes) == 1:
        name, block = a.outcomes[0]
        if (
            name == Outcome.success
            and not block.effects
            and not block.cost_tags
            and not block.disposition_tags
            and ActionTag.wait not in a.tags
        ):
            return 0
    return min(capacity, max(1, a.time_cost))


def _fixes(target: Target, issue: Issue) -> Iterator[ScopedOp]:
    refs = set(issue.refs)
    if issue.code == codes.E_TIMEOUT_OMEN_MISSING:
        yield from _event_omens(target, issue)
    elif issue.code == codes.E_DOOM_UNCONTROLLED:
        if not refs and issue.trace:
            refs.add(issue.trace[-1].action)
        if not any(r.startswith("AC_") for r in refs):
            yield from _event_omens(target, issue)
        for scene in target.scenes:
            for a in scene.actions:
                if a.id in refs and (omen := _outcome_omen(a, issue)):
                    yield scene.id, omen
    elif issue.code == codes.E_CP_UNIFORM:
        for cp in target.structure.archetype_data.choice_points:
            if cp.id in refs or any(c.action in refs for c in cp.candidates):
                for scene in target.scenes:
                    if scene.id == cp.scene:
                        for op in _uniform(scene, cp):
                            yield scene.id, op
    elif issue.code in {codes.E_NO_ALWAYS_ACTION, codes.E_INTERRUPT_NO_EXIT}:
        for scene in target.scenes:
            if scene.id in refs and (add := _fallback(scene)):
                yield scene.id, add
    elif issue.code in {codes.E_DISPLAY_DEF, codes.E_TIME_COST}:
        limits = {a.id: a.time.ticks * a.time.steps_per_tick for a in target.structure.acts}
        for scene in target.scenes:
            if scene.act in limits:
                for a in scene.actions:
                    if a.id in refs and (cost := _time_cost(a, limits[scene.act])) != a.time_cost:
                        yield scene.id, SetField(target=a.id, field="time_cost", value=cost)


def deterministic_fix(target: Target, issues: Sequence[Issue]) -> PatchSet | None:
    """一次只修复首个可处理作用域，重验后再处理其他作用域。"""
    scope: str | None = None
    ops: list[PatchOp] = []
    for issue in issues:
        for owner, op in _fixes(target, issue):
            if scope is None:
                scope = owner
            if owner == scope and op not in ops:
                ops.append(op)
    return PatchSet(scope=scope, mode="structural", ops=ops) if scope else None
