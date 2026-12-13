"""C0-v2 §8.4。重放后按序执行结算，所有账本改动只写入私有副本。"""

from random import Random

from aimud.contracts.constants import E_MAX, PROF_MAX, SCHEMA_VERSION
from aimud.contracts.enums import (
    Difficulty,
    EndingOutcome,
    EndingType,
    Outcome,
    Rarity,
    is_safe_outcome,
)
from aimud.contracts.freeze import ScenarioLoadError
from aimud.contracts.hashing import stable_hash
from aimud.contracts.ids import REQUIREMENT_TAG_IDS
from aimud.contracts.issues import E_VERSION_LOCK
from aimud.contracts.meta import (
    OUTCOME_EROSION,
    Catalog,
    CodexSnapshot,
    FirstClear,
    HeirSpec,
    ItemInstance,
    MetaConfig,
    Profile,
    RelicClaim,
    RunSave,
    SettlementSummary,
    World,
    XPClaim,
    rating,
    score,
)
from aimud.contracts.play import PlayPackage
from aimud.contracts.scenario import Ending
from aimud.contracts.state import (
    get_export_bank,
    get_item,
    get_tier,
    is_hook_spent,
    seen_knowledge_set,
)
from aimud.meta.operations import active_profile, checked, new_profile
from aimud.runtime.replay import Session, replay, run_identity


class HeirRequired(ValueError):
    """必须先持久化继承人的创角选择，才能完成本次结算。"""


def _check_versions(world: World, catalog: Catalog, config: MetaConfig) -> None:
    if (
        world.schema_version != SCHEMA_VERSION
        or world.catalog_version != catalog.version
        or world.rules_version != config.version
    ):
        raise ScenarioLoadError(E_VERSION_LOCK, "世界与当前目录或规则版本不一致")


def _consume(p: Profile, session: Session, summary: SettlementSummary) -> Profile:
    save, idx, state = session.save, session.idx, session.state
    spent = {
        save.hook_instance[h.id]
        for h in idx.scenario.structure.entry_hooks
        if h.id in save.hook_instance and h.consume_on_use and is_hook_spent(idx, state, h.id)
    }
    left: dict[str, int] = {}
    for item, reserved, remaining in zip(
        save.carried, save.reserved, save.numeric_state, strict=True
    ):
        if remaining is None:
            continue
        key = item.instance_id
        left[key] = remaining + reserved - int(reserved == 1 and key in spent)
        if left[key] != item.uses_left:
            summary.items_consumed.append(key)
    inventory = [
        item.model_copy(update={"uses_left": left[item.instance_id]})
        if item.instance_id in left
        else item
        for item in p.inventory
        if left.get(item.instance_id) != 0
    ]
    return p.model_copy(
        update={"inventory": inventory, "carry": [key for key in p.carry if left.get(key) != 0]}
    )


def _experience(
    world: World, p: Profile, session: Session, config: MetaConfig, summary: SettlementSummary
) -> Profile:
    actions = {a.id: a for scene in session.idx.scenario.scenes for a in scene.actions}
    levels, xp = list(p.proficiency), list(p.proficiency_xp)
    claimed = {c.xp_key for c in world.xp_claimed if c.scenario_id == summary.scenario_id}
    for log in session.logs:
        action = actions[log.action]
        key = action.xp_key or action.id
        if (
            not action.check
            or log.outcome != Outcome.success
            or not log.action_granted
            or key in claimed
        ):
            continue
        tag = action.check.tag
        pos = REQUIREMENT_TAG_IDS.index(tag)
        count = summary.xp_gained.get(tag, 0)
        if count >= config.XP_CAP_PER_RUN or levels[pos] == PROF_MAX:
            continue
        xp[pos] += 1
        if xp[pos] >= config.XP_PER_LEVEL[levels[pos]]:
            levels[pos] += 1
            xp[pos] = 0
        summary.xp_gained[tag] = count + 1
        world.xp_claimed.append(XPClaim(scenario_id=summary.scenario_id, xp_key=key))
        claimed.add(key)
    return p.model_copy(update={"proficiency": tuple(levels), "proficiency_xp": tuple(xp)})


def _exports(
    world: World,
    p: Profile,
    session: Session,
    catalog: Catalog,
    ending: Ending,
    summary: SettlementSummary,
) -> Profile:
    idx, state = session.idx, session.state
    inventory = p.inventory.copy()
    for var in idx.scenario.qualities.items:
        if var.exportable is None:
            continue
        definition = catalog.lookup(var.exportable)
        if ending.type == EndingType.survive and definition.rarity != Rarity.common:
            continue
        count = get_export_bank(idx, state, var.id) + get_item(idx, state, var.id)
        if not count:
            continue
        if definition.rarity == Rarity.relic:
            claim = RelicClaim(
                scenario_id=summary.scenario_id,
                reward_key=ending.meta.reward_key,
                item=definition.id,
            )
            if claim in world.relics_claimed:
                continue
            world.relics_claimed.append(claim)
            count = 1
        for n in range(count):
            iid = f"{stable_hash(summary.run_id, 'export', var.id, n):x}"
            inventory.append(
                ItemInstance(instance_id=iid, item=definition.id, uses_left=definition.uses)
            )
            summary.items_gained.append(iid)
    return p.model_copy(update={"inventory": inventory})


def _rewards(
    world: World,
    p: Profile,
    session: Session,
    package: PlayPackage,
    catalog: Catalog,
    config: MetaConfig,
    ending: Ending,
    summary: SettlementSummary,
) -> tuple[Profile, SettlementSummary, bool]:
    """返回领取收益后的角色、结算条目和休整资格，保留本局开局时的评级。"""
    sc = package.play
    sid, difficulty = sc.meta.id, sc.meta.difficulty
    knowledge = seen_knowledge_set(session.idx, session.state)
    if ending.type in (EndingType.survive, EndingType.hidden):
        knowledge = knowledge.difference(session.logs[-1].knowledge_granted)
    total = len(package.key_knowledge_ids)
    seen = len(knowledge.intersection(package.key_knowledge_ids))
    if not is_safe_outcome(ending.meta.outcome) or (
        not seen and ending.type != EndingType.true_end
    ):
        return p, summary, False
    claim = FirstClear(scenario_id=sid, reward_key=ending.meta.reward_key)
    first = claim not in world.first_clears
    earned = score(ending.type, ending.meta, seen, total, difficulty, first, config)
    if first:
        world.first_clears.append(claim)
    points = min(10**9, p.points + earned)
    summary = summary.model_copy(
        update={"points_earned": earned, "points_delta": points - p.points}
    )
    p = p.model_copy(update={"points": points})
    p = _experience(world, p, session, config, summary)
    p = _exports(world, p, session, catalog, ending, summary)
    if ending.type == EndingType.true_end:
        known = {c.codex_id for c in world.codex if c.scenario_id == sid}
        for entry in sc.codex_entries:
            if ending.id in entry.unlock_on and entry.id not in known:
                world.codex.append(
                    CodexSnapshot(
                        scenario_id=sid,
                        codex_id=entry.id,
                        title=entry.title,
                        text=entry.text,
                        world_anchors=entry.world_anchors,
                    )
                )
        if sid not in world.main_arc_scenarios:
            world.main_arc_scenarios.append(sid)
    can_rest = (
        ending.meta.outcome == EndingOutcome.escaped
        and seen > 0
        and list(Difficulty).index(difficulty) + 1 >= rating(session.save.profile_at_entry)
        and sid not in world.rest_claimed
    )
    return p, summary, can_rest


def _finish(
    world: World,
    p: Profile,
    summary: SettlementSummary,
    catalog: Catalog,
    config: MetaConfig,
    heir: HeirSpec | None,
    *,
    increase: int = 0,
    can_rest: bool = False,
) -> tuple[World, SettlementSummary]:
    """第 4–7 步。缺失局档也按遗失、侵蚀、退场、解锁的顺序处理。"""
    relics = {i.instance_id for i in p.inventory if catalog.lookup(i.item).rarity == Rarity.relic}
    if summary.outcome in (EndingOutcome.dead, EndingOutcome.lost):
        candidates = [key for key in p.carry if key not in relics]
        if candidates:
            lost = Random(stable_hash(summary.run_id, "loss")).choice(candidates)
            summary.items_lost.append(lost)
            p = p.model_copy(
                update={
                    "inventory": [i for i in p.inventory if i.instance_id != lost],
                    "carry": [key for key in p.carry if key != lost],
                }
            )
    raw = p.erosion + increase + OUTCOME_EROSION[summary.outcome]
    erosion = min(E_MAX, raw)
    rested = max(0, raw - config.REST_RELIEF)
    if can_rest and rested < erosion:
        erosion = rested
        world.rest_claimed.append(summary.scenario_id)
    summary = summary.model_copy(update={"erosion_delta": erosion - p.erosion})
    p = p.model_copy(update={"active_run": None, "erosion": erosion})
    if p.hardcore and erosion == E_MAX:
        if heir is None:
            raise HeirRequired("该角色已退场，请先选择继承人")
        successor = new_profile(heir, config, hardcore=True)
        kept = [i for i in p.inventory if i.instance_id in relics]
        summary.items_transferred.extend(i.instance_id for i in kept)
        summary.items_destroyed.extend(
            i.instance_id for i in p.inventory if i.instance_id not in relics
        )
        world.profiles.append(
            successor.model_copy(
                update={
                    "points": p.points * config.HARDCORE_KEEP_POINTS_PCT // 100,
                    "inventory": kept,
                }
            )
        )
        p = p.model_copy(update={"status": "retired", "inventory": [], "carry": []})
    profiles = [p if old.profile_id == p.profile_id else old for old in world.profiles]
    world = world.model_copy(
        update={
            "profiles": profiles,
            "main_arc": len(world.main_arc_scenarios),
            "history": [*world.history, summary],
        }
    )
    result = checked(world, config, catalog)
    return result, result.history[-1]


def settle(
    world: World,
    run_save: RunSave,
    package: PlayPackage,
    catalog: Catalog,
    config: MetaConfig,
    *,
    abandon: bool,
    settled_at: str,
    heir: HeirSpec | None,
) -> tuple[World, SettlementSummary]:
    """只根据已锁定档案和实际重放结果结算。历史中同一局直接返回原记录。"""
    for previous in world.history:
        if previous.run_id == run_save.run_id:
            return world, previous
    _check_versions(world, catalog, config)
    p = active_profile(world, run_save.profile_id, locked=True)
    if (
        p.active_run != run_save.run_id
        or p.model_copy(update={"active_run": None}) != run_save.profile_at_entry
    ):
        raise ValueError("角色锁或开局快照不匹配")
    if (run_save.settled_at is not None and run_save.settled_at != settled_at) or (
        run_save.heir is not None and run_save.heir != heir
    ):
        raise ValueError("结算时间或继承人与存档不符")
    session = replay(run_save, package, catalog, config)
    ended = session.state.ended
    if type(abandon) is not bool or abandon != (ended is None):
        raise ValueError("终局只能正常结算，未到终局只能按放弃结清")
    ending = next(e for e in package.play.endings if e.id == ended) if ended else None
    summary = SettlementSummary(
        run_id=run_save.run_id,
        profile_id=p.profile_id,
        scenario_id=package.play.meta.id,
        package_sha256=package.sha256,
        ending=ended or "ABANDON",
        outcome=ending.meta.outcome if ending else EndingOutcome.lost,
        points_earned=0,
        points_delta=0,
        erosion_delta=0,
        settled_at=settled_at,
    )
    local = world.model_copy(deep=True)
    p = _consume(p, session, summary)
    can_rest = False
    if ending:
        p, summary, can_rest = _rewards(
            local, p, session, package, catalog, config, ending, summary
        )
    increase = sum(
        max(
            0,
            get_tier(session.idx, session.state, v.id)
            - get_tier(session.idx, session.initial, v.id),
        )
        for v in package.play.qualities.tiered
        if v.meta_binding == "erosion"
    )
    return _finish(local, p, summary, catalog, config, heir, increase=increase, can_rest=can_rest)


def settle_missing(
    world: World,
    profile_id: str,
    catalog: Catalog,
    config: MetaConfig,
    *,
    settled_at: str,
    heir: HeirSpec | None,
) -> tuple[World, SettlementSummary]:
    """仅供已确认无法恢复局档的诊断流程调用，保留剩余次数，不猜测局内消耗。"""
    _check_versions(world, catalog, config)
    p = active_profile(world, profile_id, locked=True)
    assert p.active_run is not None
    sid, digest = run_identity(p.active_run)
    summary = SettlementSummary(
        run_id=p.active_run,
        profile_id=p.profile_id,
        scenario_id=sid,
        package_sha256=digest,
        ending="ABANDON",
        outcome=EndingOutcome.lost,
        reason="局存档缺失",
        points_earned=0,
        points_delta=0,
        erosion_delta=0,
        settled_at=settled_at,
    )
    return _finish(world.model_copy(deep=True), p, summary, catalog, config, heir)
