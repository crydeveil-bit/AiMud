"""从 M2 的图提取创作所需的授证时机和实际终止原因。仅供编译阶段使用。"""

from collections import defaultdict
from typing import Any

from aimud.contracts.analysis import Analysis
from aimud.contracts.effects import GrantKnowledge
from aimud.contracts.pipeline import StructuralScenario, TextRenderBundle

type Row = dict[str, Any]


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
