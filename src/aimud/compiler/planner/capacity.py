"""G0.5 只给出可替换的容量和时钟。没有入口、供证点或可玩性结论。"""

from collections import Counter
from dataclasses import dataclass
from math import floor

from aimud.compiler.common import GateError
from aimud.contracts import issues
from aimud.contracts.config import MEDIUM_SCALE, SMALL_SCALE, ScaleConfig, release_metrics_config
from aimud.contracts.enums import ItemTag, ScaleTier, SceneKind
from aimud.contracts.hashing import stable_hash
from aimud.contracts.meta import DEFAULT_META_CONFIG, Catalog
from aimud.contracts.pipeline import (
    GenSpec,
    SeedCard,
    StructuralScenario,
    materialize_structural_preview,
)
from aimud.contracts.scenario import Scenario
from aimud.validator.static_acts import ActScopes, check_act_scope, check_dimensions

type Clock = tuple[int, int]


@dataclass(frozen=True, slots=True)
class Capacity:
    scale: ScaleConfig
    family: str
    scenes: tuple[int, ...]
    actions: tuple[int, ...]
    clocks: tuple[Clock, ...]  # 每幕首选 (ticks, steps_per_tick)
    clock_options: tuple[Clock, ...]
    interface_room: tuple[int, ...]
    hook_witnesses: tuple[tuple[ItemTag, str], ...]
    question_types: tuple[str, ...]
    max_investigation_steps: tuple[int, ...]
    max_luck: int


def _spread(total: int, acts: int) -> tuple[int, ...]:
    base, extra = divmod(total, acts)
    return tuple(base + (i < extra) for i in range(acts))


def _scale(tier: ScaleTier) -> ScaleConfig:
    if tier == ScaleTier.small:
        return SMALL_SCALE
    if tier == ScaleTier.medium:
        return MEDIUM_SCALE
    raise GateError(issues.E_DIM_LIMIT, "仅为正式小档和中档试算")


def capacity_options(
    spec: GenSpec, card: SeedCard, catalog: Catalog, *, acts: int | None = None
) -> tuple[Capacity, ...]:
    """先列平衡、紧凑和长短幕三类配额，不以路径估价淘汰语义意图。"""
    if spec.catalog_version != catalog.version:
        raise GateError(issues.E_CATALOG_DEF, "冻结目录与规格版本不符")
    if spec.difficulty != card.difficulty or card.world_anchors != spec.world_anchors:
        raise GateError(issues.E_STRUCTURE, "种子卡与规格的难度或世界锚点不符")
    scale = _scale(spec.scale)
    counts = range(scale.acts[0], scale.acts[1] + 1)
    if acts is not None and acts not in counts:
        raise GateError(issues.E_DIM_LIMIT, "指定幕数超过规格", str(acts))
    banned = (*spec.content_prefs.banned_elements, *spec.content_prefs.banned_motifs)
    families = [
        f
        for f in ("linear", "hub_spoke", "ring", "layered", "open")
        if not any(term and term in f for term in banned)
    ]
    if card.spatial_structure not in families:
        raise GateError(issues.E_STRUCTURE, "种子卡空间偏好与禁用项冲突")
    families.sort(
        key=lambda f: (f != card.spatial_structure, stable_hash(spec.seed, card.fingerprint, f))
    )
    witnesses = []
    for tag in ItemTag:
        for item in catalog.items:
            if (
                tag in item.tags
                and item.price is not None
                and not any(term and term in item.name for term in banned)
            ):
                witnesses.append((tag, item.id))
                break
    catalog_choices = tuple(witnesses) if scale.max_hooks else ()
    registry = release_metrics_config(spec.scale, spec.difficulty, DEFAULT_META_CONFIG.version)
    limits = {t.name: t.max for t in registry.thresholds}
    pressure, luck = limits["clock_pressure"], limits["luck_dependency"]
    assert pressure is not None and luck is not None
    clocks = tuple(
        (tick, step)
        for tick in range(scale.ticks_per_act[0], scale.ticks_per_act[1] + 1)
        for step in range(1, scale.max_steps_per_act // tick + 1)
    )
    options = []
    for count in counts:
        if acts is not None and count != acts:
            continue
        # 试算示例可以替换。少量分支幕应允许和入口更多的长幕共存。
        low, high = scale.scenes
        balanced = _spread(min(count * 10, high), count)
        compact = _spread(low, count)
        varied = list(_spread(high, count))
        if count > 1:
            delta = max(1, varied[-1] // 3)
            varied[-1] -= delta
            varied[0] += delta
        for i, rooms in enumerate((balanced, compact, tuple(varied))):
            first = (5, 2) if count == 1 else (4, 3)
            primary = first if i == 0 else clocks[-i]
            floor_actions, cap = scale.actions
            actions = min(cap, max(floor_actions, sum(rooms) * (6 if count == 1 else 7)))
            extra = _spread(actions % sum(rooms), count)
            routes = tuple(
                n * (actions // sum(rooms)) + x for n, x in zip(rooms, extra, strict=True)
            )
            windows = (primary,) * count
            options.append(
                Capacity(
                    scale=scale,
                    family=families[i % len(families)],
                    scenes=rooms,
                    actions=routes,
                    clocks=windows,
                    clock_options=clocks,
                    interface_room=(scale.max_interface_vars,) * (count - 1) + (0,),
                    hook_witnesses=catalog_choices,
                    question_types=("mid", "final", "cross_act")
                    if scale.requires_cross_act_cp
                    else ("mid", "final"),
                    # 仅用于估价。一条真路径上尚需作答和移动，不能假定每个证据各占一步。
                    max_investigation_steps=tuple(floor(t * s * pressure) for t, s in windows),
                    max_luck=int(luck),
                )
            )
    return tuple(options)


def check_capacity(target: Scenario | StructuralScenario) -> None:
    """解出后用正式静态检查复核维数、接口和抉择依赖，不重复实现计数规则。"""
    sc = target if isinstance(target, Scenario) else materialize_structural_preview(target)
    scale = _scale(sc.meta.scale)
    scope = ActScopes(sc)
    problems = check_dimensions(sc, scale, scope) + check_act_scope(sc, scope, ())
    if problems:
        raise GateError.from_issues(problems)
    if len(sc.structure.entry_hooks) > scale.max_hooks:
        raise GateError(issues.E_HOOK_DEF, "超出开局钩子上限")
    if len(sc.structure.archetype_data.choice_points) < scale.min_choice_points:
        raise GateError(issues.E_CP_COUNT, "抉择点低于最小值")
    interrupts = Counter(s.act for s in sc.scenes if s.kind == SceneKind.interrupt)
    for act, n in interrupts.items():
        if n > 1:
            raise GateError(issues.E_STRUCTURE, "每幕至多有一个打断场景", act)
