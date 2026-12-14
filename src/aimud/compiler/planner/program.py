"""编译器私有的开放机械决定。解除绑定时去掉写入、入口、时窗及候选结果，保留语义槽。"""

from collections import defaultdict, deque
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aimud.compiler.common import GateError
from aimud.contracts import issues
from aimud.contracts.archetypes.investigation import proof_closure
from aimud.contracts.hashing import stable_hash
from aimud.contracts.pipeline import (
    StructuralScenario,
    materialize_structural_preview,
)

if TYPE_CHECKING:
    from aimud.compiler.planner.intent import Intent

type Doc = dict[str, Any]


@dataclass(frozen=True)
class Program:
    body: Doc
    evidence: dict[str, tuple[str, ...]]
    entries: dict[str, int]


@dataclass(frozen=True)
class Decisions:
    """固定往返和自由求解使用同一装配入口。"""

    grants: dict[str, str]
    starts: dict[str, tuple[str, ...]]
    transitions: dict[str, str]
    windows: dict[str, int]
    choices: dict[str, list[Doc]]


def _blocks(scene: Doc) -> Iterator[tuple[str, Doc, Doc]]:
    for action in scene["actions"]:
        for outcome, block in action["outcomes"]:
            yield action["id"] + "/" + outcome, action, block


def _windows(cond: Doc) -> Iterator[Doc]:
    if cond["op"] == "clock_cmp" and cond["cmp"] == "lt":
        yield cond
    if cond["op"] == "all":
        for child in cond["args"]:
            yield from _windows(child)


def decompose(sc: StructuralScenario) -> tuple[Program, Decisions]:
    """不在求解输入保留另一份答案。普通支线与装饰线索留在原模块。"""
    body = sc.model_dump(mode="json", by_alias=True)
    preview = materialize_structural_preview(sc)
    cps = sc.structure.archetype_data.choice_points
    keys = set().union(*(proof_closure(preview, cp) for cp in cps))
    evidence = defaultdict(list)
    for k in sc.qualities.knowledge:
        if k.id in keys and not k.summary_of:
            if k.act is None:
                raise GateError(issues.E_ACT_SCOPE, "供证知识缺少归属", k.id)
            evidence[k.act].append(k.id)
    candidates = {c.action for cp in cps for c in cp.candidates}
    structure = body["structure"]
    structure.pop("start_scene")
    starts = {a["id"]: tuple(a.pop("entry_scenes")) for a in structure["acts"]}
    decided = Decisions({}, starts, {}, {}, {})
    for scene in body["scenes"]:
        for name, action, block in _blocks(scene):
            if action["id"] in candidates:
                decided.choices[name] = block.pop("effects")
                continue
            supplied = False
            for j, effect in enumerate(block["effects"]):
                key = f"{name}/{j}"
                if effect["type"] == "grant_knowledge" and effect["k"] in keys:
                    decided.grants[key] = effect.pop("k")
                    supplied = True
                elif effect["type"] == "advance_act":
                    decided.transitions[key] = effect.pop("entry")
            if supplied:
                for j, w in enumerate(_windows(action["visible_when"])):
                    if "value" in w:
                        decided.windows[action["id"] + f"/{j}"] = w.pop("value")
    return Program(
        body, {a: tuple(v) for a, v in evidence.items()}, {a: len(v) for a, v in starts.items()}
    ), decided


def assemble(program: Program, decisions: Decisions) -> StructuralScenario:
    body = deepcopy(program.body)
    structure = body["structure"]
    for act in structure["acts"]:
        act["entry_scenes"] = list(decisions.starts[act["id"]])
    structure["start_scene"] = structure["acts"][0]["entry_scenes"][0]
    for scene in body["scenes"]:
        for name, action, block in _blocks(scene):
            if "effects" not in block:
                block["effects"] = decisions.choices[name]
                continue
            for j, effect in enumerate(block["effects"]):
                key = f"{name}/{j}"
                if effect["type"] == "grant_knowledge" and "k" not in effect:
                    effect["k"] = decisions.grants[key]
                elif effect["type"] == "advance_act":
                    effect["entry"] = decisions.transitions[key]
            for j, w in enumerate(_windows(action["visible_when"])):
                if "value" not in w:
                    w["value"] = decisions.windows[action["id"] + f"/{j}"]
    return StructuralScenario.model_validate(body)


def _reach(graph: dict[str, list[str]], origin: str) -> dict[str, int]:
    """仅用于候选排序的静态最短路。真实状态和条件一律由 M1/M2 判。"""
    found = {origin: 0}
    queue = deque([origin])
    while queue:
        src = queue.popleft()
        for target in graph[src]:
            if target not in graph:
                raise GateError(issues.E_ACT_ADVANCE, "普通移动越出本幕", src, target)
            if target not in found:
                found[target] = found[src] + 1
                queue.append(target)
    return found


def _entries(program: Program, seed: int, offset: int) -> dict[str, tuple[str, ...]]:
    starts = {}
    body = program.body
    all_cps = body["structure"]["archetype_data"]["choice_points"]
    safe = {ed["id"] for ed in body["endings"] if ed["type"] == "survive"}
    for act, n in program.entries.items():
        scenes = [s for s in body["scenes"] if s["act"] == act and s["kind"] == "normal"]
        graph = {
            s["id"]: [
                e["scene"]
                for _, _, b in _blocks(s)
                for e in b.get("effects", [])
                if e["type"] == "move_to"
            ]
            for s in scenes
        }
        exits = {
            s["id"]
            for s in scenes
            if any(e.get("ending") in safe for _, _, b in _blocks(s) for e in b.get("effects", []))
        }
        cps = {cp["scene"] for cp in all_cps if cp["scene"] in graph}
        dist = {s: _reach(graph, s) for s in graph}
        remaining = set(graph)
        roots = []
        for i in range(n):
            # 独占支路优先。首幕留出保底，后幕优先覆盖尚未到达的子图。
            scores = {
                s: (
                    len(remaining.intersection(dist[s])),
                    int((s in exits) == (n == 1)),
                    int(s not in cps),
                    min((dist[s].get(cp, 0) for cp in cps), default=0),
                    stable_hash(seed, offset, i, s),
                )
                for s in graph
                if s not in roots
            }

            if not scores:
                raise GateError(issues.E_ACT_ADVANCE, "没有足够的独立入口", act)
            best = max(scores, key=scores.__getitem__)
            remaining.difference_update(dist[best])
            roots.append(best)
        if remaining:
            raise GateError(issues.E_STRUCTURE, "入口未覆盖全部普通场景", act, *sorted(remaining))
        starts[act] = tuple(sorted(roots, key=lambda s: s in exits))
    return starts


def _candidates(
    program: Program, intent: "Intent", starts: dict[str, tuple[str, ...]]
) -> dict[str, list[Doc]]:
    """正确命题和错误后果属作者，接线、消费、撤退分配属 Python。"""
    body = program.body
    next_act = {
        a["id"]: b["id"]
        for a, b in zip(body["structure"]["acts"], body["structure"]["acts"][1:], strict=False)
    }
    by_scene = {s["id"]: s["act"] for s in body["scenes"]}
    questions = {q.id: q for q in intent.questions}
    result = {}
    for cp in body["structure"]["archetype_data"]["choice_points"]:
        q = questions[cp["id"]]
        by_value = {c.value: c for c in q.candidates}
        for c in cp["candidates"]:
            consequence = by_value[c["value"]]
            effects: list[Doc] = [dict(type="set_flag", var=cp["consume_flag"], value=True)]
            if consequence.outcome == "end":
                effects.append(dict(type="end_scenario", ending=consequence.target))
            if consequence.outcome == "advance":
                if by_scene[cp["scene"]] not in next_act:
                    raise GateError(issues.E_ACT_ADVANCE, "末幕不可换幕", cp["id"])
                target = next_act[by_scene[cp["scene"]]]
                idx = 0 if consequence.branch == "investigate" else 1
                if idx >= len(starts[target]):
                    raise GateError(issues.E_CP_CROSS_ACT, "缺少独占入口", cp["id"])
                effects.append(dict(type="advance_act", act=target, entry=starts[target][idx]))
            result[c["action"]] = effects
    return result


def solve(
    program: Program, intent: "Intent", seed: int, *, offset: int = 0, slack: int = 0
) -> Decisions:
    starts = _entries(program, seed, offset)
    consequences = _candidates(program, intent, starts)
    dec = Decisions({}, starts, {}, {}, {})
    body = program.body
    times = {a["id"]: a["time"]["ticks"] for a in body["structure"]["acts"]}
    sources: dict[str, dict[str, list[str]]] = defaultdict(dict)
    transfers: dict[str, list[str]] = defaultdict(list)
    for scene in body["scenes"]:
        act = scene["act"]
        for name, action, block in _blocks(scene):
            if "effects" not in block:
                dec.choices[name] = consequences[action["id"]]
                continue
            for i, e in enumerate(block["effects"]):
                key = f"{name}/{i}"
                if e["type"] == "advance_act":
                    transfers[e["act"]].append(key)
                if e["type"] == "grant_knowledge" and "k" not in e:
                    sources[act].setdefault(scene["id"], []).append(key)
            for i, w in enumerate(_windows(action["visible_when"])):
                if "value" not in w:
                    dec.windows[action["id"] + f"/{i}"] = max(
                        1, min(times[act], times[act] - 1 + slack)
                    )
    for target, paths in transfers.items():
        for i, key in enumerate(paths):
            dec.transitions[key] = starts[target][(i + offset) % len(starts[target])]
    for act, groups in sources.items():
        # 先分配行动同时供证的场景，再分配多个独立结果。每份材料都有独立名额。
        keys = program.evidence[act]
        if len(keys) > len(groups):
            raise GateError(issues.E_REDUNDANCY, "调查位置少于必要材料", act)
        for i, slots in enumerate(groups.values()):
            for j, slot in enumerate(slots):
                dec.grants[slot] = keys[(i + offset + (j if offset % 2 else 0)) % len(keys)]
    return dec
