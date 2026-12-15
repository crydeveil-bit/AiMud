"""编译期联合规划和预验程序库。所有路线均走同一 G5.5 与正式预览门。"""

from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from random import Random
from time import perf_counter
from typing import Any, Literal

from aimud.compiler.common import GateError
from aimud.compiler.planner.capacity import Capacity, capacity_options, check_capacity
from aimud.compiler.planner.counterexamples import classify
from aimud.compiler.planner.gates import Measurement, verify_preview
from aimud.compiler.planner.intent import Intent, validate_intent
from aimud.compiler.planner.layout import Layout, arrange, narrate
from aimud.compiler.planner.lowering import capture, lower, verify
from aimud.compiler.planner.program import Program, assemble, decompose, solve
from aimud.contracts import issues
from aimud.contracts.hashing import stable_hash
from aimud.contracts.meta import Catalog
from aimud.contracts.pipeline import (
    GenSpec,
    LayerEnvelope,
    SeedCard,
    StructuralScenario,
    content_digest,
)
from aimud.seeder import sample_seed_card, structural_fingerprint

# 同预算 A/B 和单幕仍用三次。只有多幕联合规划可显式使用额外的本地预览，
# 不请求新语义稿，也不重新计算墙钟起点。
MULTIACT_ATTEMPTS = 6


@dataclass(frozen=True)
class Request:
    spec: GenSpec
    intent: Intent
    hook: bool


@dataclass(frozen=True)
class Certified:
    """A 的离线登记项。仅程序原件与匹配的题意、目录、难度一致时可选。"""

    content: StructuralScenario
    signature: str
    digest: str
    family: str


def signature(req: Request, catalog: Catalog) -> str:
    return content_digest([req.spec.scale, req.spec.difficulty, req.hook, req.intent, catalog])


def certify(sc: StructuralScenario, req: Request, catalog: Catalog, family: str) -> Certified:
    if (
        req.hook != bool(sc.structure.entry_hooks)
        or sc.meta.difficulty != req.spec.difficulty
        or sc.meta.scale != req.spec.scale
    ):
        raise GateError(issues.E_STRUCTURE, "登记条件与整剧程序不匹配")
    check_capacity(sc)
    candidate = lower(sc)
    measured = verify_preview(candidate.content, catalog, req.intent)
    if not measured.passed:
        raise GateError.from_issues(list(measured.errors))
    return Certified(candidate.content, signature(req, catalog), candidate.content_hash, family)


@dataclass
class Attempt:
    layout: Layout
    digest: str = ""
    program_hash: str = ""
    decision: str = ""
    codes: list[str] = field(default_factory=list)
    owners: list[str] = field(default_factory=list)
    m2: str = "skipped"
    m3: str = "skipped"
    evidence: dict[str, Any] = field(default_factory=dict)
    measurements: dict[str, Any] = field(default_factory=dict)
    elapsed: float = 0.0


@dataclass
class Result:
    route: Literal["A", "B"]
    seed: int
    attempts: list[Attempt] = field(default_factory=list)
    stop: str = ""
    semantic: bool = False
    fingerprint: str = ""
    elapsed: float = 0.0
    static_count: int = 0
    skipped: list[tuple[str, str]] = field(default_factory=list)
    product: LayerEnvelope[StructuralScenario] | None = None

    @property
    def passed(self) -> bool:
        return self.product is not None

    def summary(self) -> dict[str, Any]:
        return asdict(replace(self, product=None)) | {
            "passed": self.passed,
            "first_pass": self.passed and len(self.attempts) == 1,
        }


def _order(sc: StructuralScenario, seed: int) -> None:
    """先按候选声明恢复组内位置，再用 G5.5 的同一排列。量表和候选顺序均由代码持有。"""
    locations = {s.id: s for s in sc.scenes}
    for cp in sc.structure.archetype_data.choice_points:
        actions = locations[cp.scene].actions
        table = {a.id: a for a in actions}
        shuffled = [table[c.action] for c in cp.candidates]
        indices = [i for i, action in enumerate(actions) if action in shuffled]
        Random(stable_hash(seed, cp.id)).shuffle(shuffled)
        for i, action in zip(indices, shuffled, strict=True):
            actions[i] = action


def _spec(sc: StructuralScenario, req: Request) -> StructuralScenario:
    # 每个编译种子有自己的副本标识，结构去重仍使用正式六项指纹。
    identity = content_digest([req.intent, sc.truth, req.spec.world_anchors])[:12]
    meta = sc.meta.model_copy(
        update={
            "seed": req.spec.seed,
            "id": f"gen_{req.spec.seed}_{identity}",
            "world_anchors": req.spec.world_anchors,
        }
    )
    updated = sc.model_copy(deep=True, update={"meta": meta})
    _order(updated, req.spec.seed)
    return updated


def build(program: Program, req: Request, layout: Layout) -> StructuralScenario:
    """只读开放模块、创作要求和显式布局决定。没有原件或固定解参数。"""
    if req.hook != layout.hook:
        raise GateError(issues.E_HOOK_DEF, "布局偏离委托的开局约束")
    placed = arrange(program, req.intent, layout)
    resolved = solve(placed, req.intent, layout.seed, offset=layout.offset, slack=layout.slack)
    narrate(placed, resolved.grants, req.intent)
    # 候选所有权与消费标记已由开放模块声明。保留原可见和可用条件，
    # 由 M2 如实检查门控、统一性与消费，不能通过覆盖条件让非法模块过关。
    sc = assemble(placed, resolved)
    sc = _spec(sc, req)
    check_capacity(sc)
    validate_intent(req.intent, sc)
    return sc


def _stratified(layouts: Sequence[Layout]) -> list[Layout]:
    """轮流提取各族下一项。按输入顺序打破同分，裁剪前让小族也有名额。"""
    groups: dict[str, list[Layout]] = {}
    for layout in layouts:
        groups.setdefault(layout.family, []).append(layout)
    return [
        group[i]
        for i in range(max(map(len, groups.values()), default=0))
        for group in groups.values()
        if i < len(group)
    ]


def proposals(req: Request, options: Sequence[Capacity]) -> list[Layout]:
    """有限的静态候选。优先匹配空间族、可用调查时长与积压的题目数。"""
    layouts = []
    for i, cap in enumerate(options):
        if req.hook and not cap.hook_witnesses:
            continue
        for n in range(8):
            key = stable_hash(req.spec.seed, i, n, cap.family)
            density = 1 + key % min(8, min(cap.scenes))
            layouts.append(
                Layout(cap.family, req.hook, key % (1 << 53), density, n % 2, (n % 3) - 1)
            )
    return _stratified(layouts)[:32]


def _rank(
    program: Program, layouts: list[Layout], options: Sequence[Capacity], req: Request
) -> list[Layout]:
    ideal = len(req.intent.questions) + int(req.hook)
    windows = min(a["time"]["ticks"] for a in program.body["structure"]["acts"])
    family = {cap.family: i for i, cap in enumerate(options)}

    def score(layout: Layout) -> tuple[int, ...]:
        # 非证明性估价。补充支路过多会压低时钟压力，过少会减少路线差异。
        return (
            family[layout.family],
            abs(layout.density - ideal),
            int(windows + layout.slack <= 2),
            abs(layout.slack),
            stable_hash(layout.seed, layout.offset),
        )

    return _stratified(sorted(layouts, key=score))


def _reprioritize(
    pool: list[Layout],
    prev: Layout,
    failure: str,
    used: set[str],
    shortest_act: int | None = None,
) -> None:
    """只改变未尝试队列的优先级，同等接近目标时偏好换族。"""

    def penalty(candidate: Layout) -> tuple[int, ...]:
        same = int(candidate.family in used)
        if failure in ("capacity", "clock"):
            return abs(candidate.density - max(1, prev.density - 2)), same, abs(candidate.slack)
        if failure == "delivery":
            # 先留一格给摘要事件。直接从末格放宽跳至提前两格会令仍在场的玩家
            # 无法取证。保留原分配方向和相近的支路数量，同分沿用静态排序。
            # density 用于每一幕。短幕每两房约一条捷径即可，避免过密压低时钟压力。
            target = prev.density
            if shortest_act is not None:
                target = min(target, max(1, shortest_act // 2))
            return (
                abs(candidate.slack),
                same,
                int(candidate.offset != prev.offset),
                abs(candidate.density - target),
            )
        if failure in ("guard", "evidence", "variant"):
            return int(candidate.offset == prev.offset), -candidate.slack, same
        return same, int(candidate.offset == prev.offset), abs(candidate.slack)

    pool.sort(key=penalty)


def _measure(log: Attempt, metrics: Measurement) -> None:
    log.m2 = "pass" if metrics.m2_passed else "fail"
    log.m3 = ("pass" if metrics.m3_passed else "fail") if metrics.m2_passed else "skipped"
    log.measurements = dict(
        acts=metrics.acts,
        stats=metrics.stats,
        m2=metrics.m2_seconds,
        m3=metrics.m3_seconds,
        peak_rss=metrics.peak_rss,
    )
    log.evidence = metrics.diagnostics
    if not metrics.passed:
        raise GateError.from_issues(list(metrics.errors))


def _templates(
    bank: Sequence[Certified],
    req: Request,
    catalog: Catalog,
    options: Sequence[Capacity],
    acts: int,
) -> Iterator[Certified]:
    exact = signature(req, catalog)
    for item in sorted(
        bank, key=lambda x: (x.family != options[0].family, stable_hash(req.spec.seed, x.digest))
    ):
        if item.signature == exact and len(item.content.structure.acts) == acts:
            if content_digest(item.content) != item.digest:
                raise GateError(issues.E_HASH_MISMATCH, "预验程序被改写")
            yield item


def plan(
    sc: StructuralScenario,
    req: Request,
    catalog: Catalog,
    *,
    route: Literal["A", "B"] = "B",
    bank: Sequence[Certified] = (),
    seconds: float = 90.0,
    attempts: int = 3,
    seed_card: SeedCard | None = None,
    rejected: Mapping[str, str] | None = None,
) -> Result:
    """最多 32 个静态提案，默认 3 次完整门禁。所有尝试共享同一墙钟额度。"""
    acts = len(sc.structure.acts)
    limit = MULTIACT_ATTEMPTS if route == "B" and acts > 1 else 3
    if (
        type(attempts) is not int
        or not 1 <= attempts <= limit
        or not 0 < seconds < float("inf")
        or route not in ("A", "B")
    ):
        raise ValueError("规划参数越界")
    started = perf_counter()
    result = Result(route, req.spec.seed)
    shortest_act = min(Counter(s.act for s in sc.scenes if s.kind == "normal").values(), default=0)
    tried: set[str] = set()
    used: set[str] = set()
    try:
        card = seed_card if seed_card is not None else sample_seed_card(req.spec).content
        options = capacity_options(req.spec, card, catalog, acts=acts)
        if not options or (req.spec.scale, req.spec.difficulty) != (
            sc.meta.scale,
            sc.meta.difficulty,
        ):
            raise GateError(issues.E_DIM_LIMIT, "规格与容量不符")
        validate_intent(req.intent, sc)
        if any(
            (a.time.ticks, a.time.steps_per_tick) not in options[0].clock_options
            for a in sc.structure.acts
        ):
            raise GateError(issues.E_TIME_COST, "模块时钟超出容量包络")
        library = []
        pool = []
        if route == "B":
            program, _ = decompose(sc)
            pool = _rank(program, proposals(req, options), options, req)
        else:
            library = list(_templates(bank, req, catalog, options, acts))
        result.static_count = len(pool) if route == "B" else len(library)
        if not result.static_count:
            result.stop = "no_match"
            return result
        for i in range(result.static_count):
            if perf_counter() - started >= seconds:
                result.stop = "timeout"
                break
            if len(result.attempts) >= attempts:
                result.stop = "search_exhausted"
                break
            if route == "A":
                selected = library[i]
                layout = Layout(selected.family, req.hook, req.spec.seed, 0)
            else:
                layout = pool.pop(0)
            t = perf_counter()
            row = Attempt(layout)
            result.attempts.append(row)
            try:
                if route == "A":
                    row.program_hash = selected.digest
                    base = selected.content
                    if (
                        base.structure.archetype_data != sc.structure.archetype_data
                        or base.qualities.knowledge != sc.qualities.knowledge
                        or bool(base.structure.entry_hooks) != req.hook
                    ):
                        raise GateError(issues.E_STRUCTURE, "登记程序与当前创意证明不一致")
                    # 预验程序只提供机械决定，不能替换当前命名表、真相或作品元数据。
                    bound = base.model_copy(update={"truth": sc.truth, "meta": sc.meta})
                    draft = _spec(bound, req)
                    check_capacity(draft)
                else:
                    draft = build(program, req, layout)
                if (
                    draft.truth != sc.truth
                    or draft.structure.archetype_data != sc.structure.archetype_data
                ):
                    raise GateError(issues.E_FACT_CONFLICT, "不允许改写真相、证明或候选")
                bindings = capture(draft)
                row.digest = content_digest(draft)
                if row.digest in tried:
                    result.attempts.pop()
                    result.skipped.append((row.digest, "repeat"))
                    continue
                tried.add(row.digest)
                # M8 已用全文反例否决的解不能再次发行。复用既有有限重排，
                # 即使上次进程已退出，也无需为同一结构再请求一次共写。
                if rejected and row.digest in rejected:
                    row.decision = rejected[row.digest]
                    result.attempts.pop()
                    result.skipped.append((row.digest, row.decision))
                    continue
                merged = lower(draft)
                verify(merged.content, bindings)
                if perf_counter() - started >= seconds:
                    result.stop = "timeout"
                    break
                metrics = verify_preview(merged.content, catalog, req.intent)
                result.semantic = metrics.semantic
                _measure(row, metrics)
                if perf_counter() - started > seconds:
                    result.stop = "timeout"
                    break
                result.product = merged
                result.fingerprint = structural_fingerprint(merged.content)
                result.stop = "preview_pass"
                break
            except GateError as err:
                row.codes = list(dict.fromkeys(issue.code for issue in err.issues))
                row.owners = list(dict.fromkeys(r for issue in err.issues for r in issue.refs))
                row.decision = classify(row.codes)
                if perf_counter() - started >= seconds:
                    result.stop = "timeout"
                    break
            finally:
                row.elapsed = perf_counter() - t
                if row.decision and pool:
                    used.add(layout.family)
                    _reprioritize(pool, layout, row.decision, used, shortest_act)
        else:
            result.stop = "library_exhausted" if route == "A" else "search_exhausted"
    except GateError as err:
        result.stop = err.code
    finally:
        result.elapsed = perf_counter() - started
    return result
