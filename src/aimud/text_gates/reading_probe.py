"""独立离线读题审计。按真实可见笔记分层，不改变正式盲测的取样、计票或发行指标。"""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import pairwise

from aimud.compiler.planner.intent import support_sets
from aimud.contracts import issues
from aimud.contracts.analysis import Analysis, Edge
from aimud.contracts.entry import EntryContext
from aimud.contracts.enums import EndingType
from aimud.contracts.hashing import stable_hash
from aimud.contracts.meta import Catalog, MetaConfig, Profile
from aimud.contracts.play import PlayPackage
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import (
    LogicalKey,
    ScenarioIndex,
    State,
    knowledge_set,
    logical_key,
    seen_knowledge_set,
)
from aimud.interpreter import (
    initial_state,
    menu,
    render_opening,
    render_turn,
    resolve_text,
    select_variant,
    step,
)
from aimud.meta.eligibility import qualify
from aimud.runtime.replay import advance_verified, new_run, replay
from aimud.text_gates.witness import _TraceOracle


@dataclass(frozen=True, slots=True)
class Reading:
    """策略唯一输入。逐回合正文、按首次取得顺序的笔记和含灰项的当下菜单。"""

    paragraphs: tuple[str, ...]
    journals: tuple[str, ...]
    options: tuple[tuple[str, bool], ...]


# 同终端，返回可选项从 1 开始的编号。None 表示无法判断。
type Reader = Callable[[Reading], int | None]


def compare_notes(view: Reading) -> int | None:
    """可见文本对照基线。只读“样本：甲、乙某属性，丙另一属性”式分栏笔记。

    在菜单中寻找前缀相同的平行标签。每份完整对照只保留与样本共享相邻字对最多
    的标的，最后求交集。不能唯一定位就弃答；此策略不能估计真人通关率。
    """
    prefixes: dict[str, dict[str, int]] = {}
    labels = [label for label, enabled in view.options if enabled]
    if len(set(labels)) != len(labels):
        return None
    for i, label in enumerate(labels, start=1):
        for n in range(1, len(label)):
            prefixes.setdefault(label[:n], {})[label[n:]] = i
    choices = set()
    for names in prefixes.values():
        if len(names) < 3:
            continue
        remaining = set(names)
        for note in view.journals:
            for sentence in re.split("[。；]", note):
                sample, sep, body = sentence.partition("：")
                if not sep:
                    continue
                pairs = set(pairwise(sample))
                scores = {}
                for clause in body.split("，"):
                    subjects = re.split("[、和与]", clause)
                    tail = subjects.pop()
                    last = [name for name in names if tail.startswith(name)]
                    if len(last) != 1 or not all(n in names for n in subjects):
                        continue
                    detail = tail.removeprefix(last[0])
                    score = len(pairs.intersection(pairwise(detail)))
                    for name in (*subjects, last[0]):
                        scores[name] = score
                if scores.keys() == names.keys():
                    best = max(scores.values())
                    remaining.intersection_update(n for n, score in scores.items() if score == best)
        if len(remaining) == 1:
            choices.add(names[remaining.pop()])
    return choices.pop() if len(choices) == 1 else None


@dataclass(frozen=True, slots=True)
class Sample:
    """仅供审计。每种入口、投影、最小证明族、历史笔记集合、标签变体取一条实路径。"""

    question: str
    entry: EntryContext
    projected: frozenset[str]
    seen: frozenset[str]
    proofs: tuple[frozenset[str], ...]
    variants: tuple[int, ...]
    answered: bool
    correct: bool


@dataclass(frozen=True, slots=True)
class _Path:
    previous: "_Path | None"
    edge: Edge


def _replay(
    sc: Scenario,
    idx: ScenarioIndex,
    start: State,
    path: _Path | None,
    seen: frozenset[str],
    reader: Reader,
) -> str | None:
    edges = []
    while path:
        edges.append(path.edge)
        path = path.previous
    state = start
    refs = render_opening(sc, idx, state)
    granted: list[str] = []
    for edge in reversed(edges):
        result = step(sc, idx, state, edge.action, _TraceOracle(edge.trace))
        if result.log.trace != edge.trace or logical_key(result.state) != edge.target:
            raise ValueError(issues.E_REPLAY_DIVERGED)
        refs.extend(render_turn(sc, idx, state, result))
        granted.extend(result.log.knowledge_granted)
        state = result.state
    if seen != seen_knowledge_set(idx, state) or set(granted) != seen:
        raise ValueError(issues.E_REPLAY_DIVERGED)
    notes = {k.id: k.journal for k in sc.qualities.knowledge}
    items = menu(sc, idx, state)
    choice = reader(
        Reading(
            tuple(resolve_text(sc, ref) for ref in refs),
            tuple(notes[k] for k in granted),
            tuple((i.label, i.enabled) for i in items),
        )
    )
    if choice is None:
        return None
    enabled = [i.action for i in items if i.enabled]
    if type(choice) is not int or not 1 <= choice <= len(enabled):
        raise ValueError("须返回可选项编号或 None")
    return enabled[choice - 1]


def probe_reading(
    sc: Scenario, idx: ScenarioIndex, graph: Analysis, reader: Reader, *, limit: int = 100_000
) -> Iterator[Sample]:
    """遍历已验收的 M2 拓扑图。按真实历史集合区分被逻辑键投影合并的作答路径。

    同一幕内知识只增不减，故每个键只须携带前幕记录。换幕时通过 M1 取得投影前的
    最后授证。每个等价类从真实入口重放，任何不一致或预算不足均显式失败。
    """
    data = sc.structure.archetype_data
    proofs = {cp.id: support_sets(data, cp) for cp in data.choice_points}
    labels = {a.id: a.label for s in sc.scenes for a in s.actions}
    count = 0
    for context, first in graph.entry_keys:
        start = initial_state(sc, idx, context)
        if logical_key(start) != first:
            raise ValueError(issues.E_REPLAY_DIVERGED)
        pending: dict[LogicalKey, dict[frozenset[str], _Path | None]] = {first: {frozenset(): None}}
        tested = set()
        for key in graph.keys():  # noqa: SIM118
            if not (histories := pending.pop(key, None)):
                continue
            state = graph.state(key)
            held = knowledge_set(idx, state)
            for cp in data.choice_points:
                if cp.scene != state.scene:
                    continue
                active = tuple(p for p in proofs[cp.id] if p <= held)
                enabled = {item.action for item in graph.menu(key) if item.enabled}
                if not active or any(c.action not in enabled for c in cp.candidates):
                    continue
                variants = tuple(
                    select_variant(sc, idx, state, labels[c.action]) for c in cp.candidates
                )
                answer = next(c.action for c in cp.candidates if c.is_correct)
                for prior, path in histories.items():
                    seen = prior | held
                    group = cp.id, held, seen, variants
                    if group in tested:
                        continue
                    tested.add(group)
                    count += 1
                    if count > limit:
                        raise ValueError(issues.E_QUERY_LIMIT)
                    picked = _replay(sc, idx, start, path, seen, reader)
                    yield Sample(
                        cp.id,
                        context,
                        held,
                        seen,
                        active,
                        variants,
                        picked is not None,
                        picked == answer,
                    )

            for edge in graph.edges(key):
                if edge.fault or edge.ended or edge.target is None:
                    continue
                target = pending.setdefault(edge.target, {})
                add = frozenset[str]()
                if edge.advanced:
                    boundary = step(sc, idx, state, edge.action, _TraceOracle(edge.trace))
                    add = held.union(boundary.log.knowledge_granted)
                for prior, path in histories.items():
                    carried = prior | add if add else prior
                    if carried not in target:
                        target[carried] = _Path(path, edge)
                if len(target) > limit:
                    raise ValueError(issues.E_QUERY_LIMIT)
        if pending:
            raise ValueError(issues.E_REPLAY_DIVERGED)


def navigate(
    view: Reading, tried: tuple[str, ...], seed: int, *, prefer_movement: bool = False
) -> int:
    """可见导航基线。优先对表作答，其次探索新按钮。仅用局序和字面稳定打破平局。"""
    if answer := compare_notes(view):
        return answer
    labels = [label for label, enabled in view.options if enabled]

    def rank(index: int) -> tuple[int, bool, bool, bool, int]:
        label = labels[index]
        return (
            tried.count(label),
            bool(re.search("等待|静候|撤离|退出|结束调查", label)),
            not re.search("查|翻|核对|阅读|端详|观察|看|检视|辨认", label),
            # 额外离线对照只在同级标签间改变平局规则，不读取地图、答案或行动效果。
            prefer_movement and not re.search("前往|进入|走到", label),
            stable_hash(seed, len(tried), label, index),
        )

    return 1 + min(range(len(labels)), key=rank)


@dataclass(frozen=True, slots=True)
class NavigationReport:
    endings: tuple[str, ...]
    true_ends: int
    proven_true_ends: int

    @property
    def runs(self) -> int:
        return len(self.endings)

    @property
    def true_rate(self) -> float:
        return self.true_ends / self.runs

    @property
    def proven_rate(self) -> float:
        return self.proven_true_ends / self.runs


def measure_navigation(
    package: PlayPackage,
    profile: Profile,
    catalog: Catalog,
    config: MetaConfig,
    *,
    runs: int = 32,
    max_steps: int = 512,
    settlement_key: bytes | None = None,
    prefer_movement: bool = False,
) -> NavigationReport:
    """从空白历史开始独立运行。仅终局重放成功后由裁判读取结局和取证资格。"""
    if runs < 1 or max_steps < 1:
        raise ValueError("样本数和步数上限须为正")
    sc = package.play
    args = package, catalog, config
    now = profile.created_at
    endings = []
    won = proven = 0
    for seed in range(1, runs + 1):
        save = new_run(profile, *args, run_id=f"reading-{seed}", oracle_seed=seed, saved_at=now)
        session = replay(save, *args)
        refs = render_opening(sc, session.idx, session.state)
        tried: list[str] = []
        notes: list[str] = []
        while session.state.ended is None:
            if len(tried) >= max_steps:
                raise ValueError(issues.E_QUERY_LIMIT)
            before = session.state
            items = menu(sc, session.idx, before)
            view = Reading(
                tuple(resolve_text(sc, r) for r in refs),
                tuple(notes),
                tuple((i.label, i.enabled) for i in items),
            )
            number = navigate(view, tuple(tried), seed, prefer_movement=prefer_movement)
            chosen = [i for i in items if i.enabled][number - 1]
            tried.append(chosen.label)
            session = advance_verified(session, *args, chosen.action, saved_at=now)
            turn = session.steps[-1]
            refs.extend(render_turn(sc, session.idx, before, turn))
            for key in turn.log.knowledge_granted:
                notes.append(sc.qualities.knowledge[session.idx.pos(key)].journal)
        final = replay(session.save, *args)
        ending = next(e for e in sc.endings if e.id == final.state.ended)
        endings.append(ending.id)
        if ending.type == EndingType.true_end:
            won += 1
            proven += int(qualify(package, final, settlement_key=settlement_key).tier != "guess")
    return NavigationReport(tuple(endings), won, proven)
