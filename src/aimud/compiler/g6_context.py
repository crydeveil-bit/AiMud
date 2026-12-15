"""从 M2 的图提取创作所需的授证时机和实际终止原因。仅供编译阶段使用。"""

from collections import defaultdict, deque
from typing import Any

from aimud.contracts.analysis import Analysis
from aimud.contracts.effects import GrantKnowledge, MoveTo
from aimud.contracts.pipeline import StructuralScenario, TextRenderBundle

type Row = dict[str, Any]


def wayfinding(
    sc: StructuralScenario, rooms: dict[str, tuple[str, str]], forbidden: tuple[str, ...]
) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """只给出同幕地理方向。不推断玩家是否来得及、已经集齐证据或能安全抵达。"""
    choices = sc.structure.archetype_data.choice_points
    blocked = [*forbidden, *(c.value for cp in choices for c in cp.candidates)]
    blocked.extend(t for f in sc.truth.facts for t in f.spoiler_terms)
    names = {
        key: name for key, (name, _) in rooms.items() if not any(t and t in name for t in blocked)
    }
    normal = {s.id: s.act for s in sc.scenes if s.kind == "normal" and s.id in names}
    reverse: dict[str, list[str]] = defaultdict(list)
    for scene in sc.scenes:
        if scene.id not in normal:
            continue
        for a in scene.actions:
            if (
                a.visible_when.op != "true"
                or a.enabled_when is not None
                or a.check
                or a.repeat != "repeatable"
                or len(a.outcomes) != 1
            ):
                continue
            outcome, b = a.outcomes[0]
            if (
                outcome != "success"
                or len(b.effects) != 1
                or b.cost_tags
                or b.disposition_tags
                or b.is_doom_omen
                or not isinstance(b.effects[0], MoveTo)
            ):
                continue
            dest = b.effects[0].scene
            if dest in normal and normal[dest] == scene.act:
                reverse[dest].append(scene.id)

    goals = {}
    directions = {}
    for act in sc.structure.acts:
        scenes = {s.id for s in sc.scenes if s.act == act.id}
        candidates = [cp.scene for cp in choices if cp.scene in scenes]
        if len(candidates) != 1 or candidates[0] not in normal:
            continue
        goal = candidates[0]
        seen = {goal}
        queue = deque([goal])
        while queue:
            via = queue.popleft()
            for origin in reverse[via]:
                if origin in seen:
                    continue
                seen.add(origin)
                queue.append(origin)
                goals[act.id] = names[goal]
                directions[origin] = {"via": names[via], "goal": names[goal]}
    return goals, directions


def changed_global_slots(before: Row, after: Row) -> set[str]:
    """仅把已知可变的授权原文按目标分离。入口归属、许可、术语等变化仍须全量重绘。"""

    def separate(payload: Row) -> tuple[Row, dict[str, list[Row]]]:
        readings = {}

        def detach(slot: str, sources: list[Row], fields: tuple[str, ...]) -> list[Row]:
            readings[slot] = [{k: v for k, v in row.items() if k in fields} for row in sources]
            return [{k: None if k in fields else v for k, v in row.items()} for row in sources]

        fixed = []
        for row in payload["fixed_slots"]:
            if "knowledge" in row and "sources" in row:
                sources = detach(row["slot"], row["sources"], ("observations",))
                row = {**row, "sources": sources}
            fixed.append(row)
        entrances = {
            key: detach(key + "/text", rows, ("labels", "results", "first_visit", "local_texts"))
            for key, rows in payload["entrances"].items()
        }
        return {**payload, "fixed_slots": fixed, "entrances": entrances}, readings

    old, sources = separate(before)
    new, updated = separate(after)
    if old != new:
        return set()
    return {k for k, texts in updated.items() if texts != sources[k]}


def journal_sources(sc: StructuralScenario, analysis: Analysis) -> dict[str, list[Row]]:
    """同一笔记在所有来源共用正文。保留非基线入口，不能把一条见证当成必经路径。"""
    opening = {
        (edge.action, edge.outcome)
        for _, key in analysis.entry_keys
        for edge in analysis.edges(key)
    }
    events = {
        event
        for _, key in analysis.entry_keys
        for edge in analysis.edges(key)
        for event in edge.events_fired
    }
    paths = {(p.src, p.knowledge): p.effective for p in analysis.path_usage}
    result: dict[str, list[Row]] = defaultdict(list)
    for scene in sc.scenes:
        for action in scene.actions:
            for outcome, block in action.outcomes:
                for effect in block.effects:
                    if isinstance(effect, GrantKnowledge):
                        result[effect.k].append(
                            {
                                "act": scene.act,
                                "scene": scene.id,
                                "slot": f"{action.id}/outcome/{outcome}/text",
                                "opening": (action.id, outcome) in opening,
                                "baseline_effective": paths[action.id, effect.k],
                                "setting": [v.seed for v in scene.text.first_visit],
                            }
                        )
    for ev in sc.events:
        for effect in ev.effects:
            if isinstance(effect, GrantKnowledge):
                result[effect.k].append(
                    {
                        "slot": ev.id + "/text",
                        "opening": ev.id in events,
                        "baseline_effective": paths[ev.id, effect.k],
                        "kind": ev.kind,
                    }
                )
    return result


def global_context(sc: StructuralScenario, analysis: Analysis) -> Row:
    """超时等事件可能跟在任意动作之后。只归因给实际终止源，不能借用最后一键。"""
    entrances: dict[str, list[Row]] = {e.id: [] for e in sc.endings}
    origins = {a.id: s for s in sc.scenes for a in s.actions}
    choices = {
        c.action: cp.id for cp in sc.structure.archetype_data.choice_points for c in cp.candidates
    }
    events = {e.id: e for e in sc.events}
    seen: set[tuple[str, str, str | None]] = set()
    for key in analysis.keys():  # noqa: SIM118
        for edge in analysis.edges(key):
            source = edge.terminated_by
            if not edge.ended or not source or edge.fault:
                continue
            outcome = edge.outcome if source in origins else None
            identity = (edge.ended, source, outcome)
            if identity in seen:
                continue
            seen.add(identity)
            if source in events:
                event = events[source]
                row: Row = {"event": source, "kind": event.kind, "seed": event.narration_seed}
            else:
                scene = origins[source]
                row = {"act": scene.act, "scene": scene.id, "action": source, "outcome": outcome}
                if source in choices:
                    row["question"] = choices[source]
            entrances[edge.ended].append(row)
    return {
        "entrances": entrances,
        "settings": {
            a.id: list(
                dict.fromkeys(
                    v.seed for s in sc.scenes if s.act == a.id for v in s.text.first_visit
                )
            )
            for a in sc.structure.acts
        },
        "ending_only": {
            "agenda": sc.truth.agenda,
            "facts": {f.id: f.statement for f in sc.truth.facts},
            "laws": [x.statement for x in sc.truth.laws],
            "twists": [t.statement for t in sc.truth.twists],
        },
    }


def bind_global(payload: Row, written: TextRenderBundle) -> Row:
    """结局和剩余笔记按来源读取实际正文。全局事件在本片共写，避免自引用。"""
    texts: dict[str, list[str]] = defaultdict(list)
    for variant in sorted(written.variants, key=lambda v: v.variant_index):
        texts[variant.slot].append(variant.text)

    def bind(row: Row) -> Row:
        if "event" in row:
            return {**row, "local_texts": texts[row["event"] + "/text"]}
        action = row["action"]
        # 抉择要核对本场可见的命题依据。普通撤离只依赖所选动作和结果，
        # 不能让开场白的局部重绘连带重抽全局事件、幕目标和结局。
        if "question" in row:
            row = {**row, "first_visit": texts[row["scene"] + "/first_visit"]}
        return {
            **row,
            "labels": texts[action + "/label"],
            "results": texts[f"{action}/outcome/{row['outcome']}/text"],
        }

    fixed = []
    for row in payload["fixed_slots"]:
        if "sources" in row:
            row = {
                **row,
                "sources": [
                    {**source, "observations": texts[source["slot"]]} for source in row["sources"]
                ],
            }
        fixed.append(row)
    return {
        **payload,
        "fixed_slots": fixed,
        "entrances": {
            eid: [bind(row) for row in rows] for eid, rows in payload["entrances"].items()
        },
    }
