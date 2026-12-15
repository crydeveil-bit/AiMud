"""按真实重放的局内存量结算带出物，领取记录与世界同一事务提交。"""

from aimud.contracts.enums import EndingType, Rarity, ScaleTier, is_safe_outcome
from aimud.contracts.hashing import stable_hash
from aimud.contracts.meta import (
    Catalog,
    ExportClaim,
    ItemInstance,
    Profile,
    RelicClaim,
    SettlementSummary,
    World,
)
from aimud.contracts.scenario import Ending
from aimud.contracts.state import get_export_bank, get_item
from aimud.runtime.replay import Session


def exports(
    world: World,
    p: Profile,
    session: Session,
    catalog: Catalog,
    ending: Ending,
    summary: SettlementSummary,
) -> Profile:
    if ending.type == EndingType.fail or not is_safe_outcome(ending.meta.outcome):
        return p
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
            relic = RelicClaim(
                scenario_id=summary.scenario_id,
                reward_key=ending.meta.reward_key,
                item=definition.id,
            )
            if relic in world.relics_claimed:
                continue
            world.relics_claimed.append(relic)
            count = 1
        elif idx.scenario.meta.scale == ScaleTier.medium:
            # 只按作品内物品槽去重，换结局、换包或耗尽已领实例都不能重置名额。
            claim = ExportClaim(
                profile_id=p.profile_id, scenario_id=summary.scenario_id, slot=var.id
            )
            if claim in world.exports_claimed:
                continue
            world.exports_claimed.append(claim)
            count = 1
        for n in range(count):
            iid = f"{stable_hash(summary.run_id, 'export', var.id, n):x}"
            inventory.append(
                ItemInstance(instance_id=iid, item=definition.id, uses_left=definition.uses)
            )
            summary.items_gained.append(iid)
    return p.model_copy(update={"inventory": inventory})
