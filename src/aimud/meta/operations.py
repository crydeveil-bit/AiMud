"""C0-v2 §8.2、§8.4。主神空间的纯函数操作，最后一次性校验新世界。"""

from aimud.contracts.constants import PROF_MAX
from aimud.contracts.ids import REQUIREMENT_TAG_IDS
from aimud.contracts.meta import Catalog, HeirSpec, ItemInstance, MetaConfig, Profile, World


def checked(world: World, config: MetaConfig, catalog: Catalog | None = None) -> World:
    """重新解析完整候选存档，同时核对版本、世界主键和角色引用。"""
    return World.model_validate(world.model_dump(), context={"config": config, "catalog": catalog})


def active_profile(world: World, profile_id: str, *, locked: bool = False) -> Profile:
    profile = next((p for p in world.profiles if p.profile_id == profile_id), None)
    if profile is None or profile.status != "active":
        raise ValueError("角色不存在或已退场")
    if bool(profile.active_run) != locked:
        raise ValueError("角色未登记进行中的副本" if locked else "角色有进行中的副本")
    return profile


def _replace(
    world: World, profile: Profile, config: MetaConfig, catalog: Catalog | None = None
) -> World:
    profiles = [profile if p.profile_id == profile.profile_id else p for p in world.profiles]
    return checked(world.model_copy(update={"profiles": profiles}), config, catalog)


def new_profile(spec: HeirSpec, config: MetaConfig, *, hardcore: bool) -> Profile:
    # 背景只记录玩家采用的预设。选择预设后仍可微调，不再次添加其点数。
    spec = HeirSpec.model_validate(spec.model_dump(), context={"config": config})
    return Profile.model_validate(
        spec.model_dump()
        | dict(
            proficiency_xp=(0,) * 8,
            erosion=0,
            points=0,
            inventory=[],
            carry=[],
            status="active",
            hardcore=hardcore,
        ),
        context={"config": config},
    )


def create_profile(
    world: World, spec: HeirSpec, config: MetaConfig, *, hardcore: bool = False
) -> World:
    profile = new_profile(spec, config, hardcore=hardcore)
    return checked(world.model_copy(update={"profiles": [*world.profiles, profile]}), config)


def _pay(profile: Profile, amount: int) -> int:
    if profile.points < amount:
        raise ValueError("积分不足")
    return profile.points - amount


def train(world: World, profile_id: str, tag: str, config: MetaConfig) -> World:
    p = active_profile(world, profile_id)
    if tag not in REQUIREMENT_TAG_IDS:
        raise ValueError("未知熟练度标签")
    index = REQUIREMENT_TAG_IDS.index(tag)
    level = p.proficiency[index]
    if level >= PROF_MAX:
        raise ValueError("已达满级")
    levels, xp = list(p.proficiency), list(p.proficiency_xp)
    levels[index] += 1
    xp[index] = 0
    return _replace(
        world,
        p.model_copy(
            update={
                "points": _pay(p, config.TRAIN_COST[level]),
                "proficiency": tuple(levels),
                "proficiency_xp": tuple(xp),
            }
        ),
        config,
    )


def heal(world: World, profile_id: str, count: int, config: MetaConfig) -> World:
    p = active_profile(world, profile_id)
    if type(count) is not int or not 1 <= count <= p.erosion:
        raise ValueError("治疗点数必须为正整数且不能超过当前侵蚀")
    cost = sum(
        min(config.HEAL_CAP, config.HEAL_BASE + config.HEAL_STEP * level)
        for level in range(p.erosion, p.erosion - count, -1)
    )
    return _replace(
        world,
        p.model_copy(
            update={
                "points": _pay(p, cost),
                "erosion": p.erosion - count,
            }
        ),
        config,
    )


def exchange(
    world: World,
    profile_id: str,
    item: str,
    catalog: Catalog,
    config: MetaConfig,
    *,
    instance_id: str,
) -> World:
    p = active_profile(world, profile_id)
    definition = catalog.lookup(item)
    if definition.price is None:
        raise ValueError("道具未开放兑换")
    instance = ItemInstance(instance_id=instance_id, item=item, uses_left=definition.uses)
    return _replace(
        world,
        p.model_copy(
            update={
                "points": _pay(p, definition.price),
                "inventory": [*p.inventory, instance],
            }
        ),
        config,
        catalog,
    )


def equip(world: World, profile_id: str, carry: list[str], config: MetaConfig) -> World:
    p = active_profile(world, profile_id)
    return _replace(world, p.model_copy(update={"carry": carry}), config)
