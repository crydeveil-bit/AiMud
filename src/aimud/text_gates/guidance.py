"""按 M2 的实际文本位和取样生成 G6、M8 共用的写作约束。"""

from collections.abc import Iterable, Sequence
from typing import Any

from aimud.contracts.analysis import Analysis
from aimud.contracts.ids import local_scene_slug
from aimud.contracts.issues import M_UNDECLARED_INTERACTABLE, Issue
from aimud.contracts.pipeline import SceneContract
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.validator.text_checks import _slots, _visible_knowledge


def slot_rules(sc: Scenario, analysis: Analysis | None) -> dict[tuple[str, int], dict[str, Any]]:
    idx = build_index(sc)
    samples = {(u.slot, u.variant_index): u for u in analysis.text_usage} if analysis else {}
    refs = {k.id: k.fact_refs for k in sc.qualities.knowledge}

    def facts(keys: Iterable[str]) -> frozenset[str]:
        return frozenset(f for k in keys for f in refs[k])

    visible = {act: facts(keys) for act, keys in _visible_knowledge(sc, idx).items()}
    terms: dict[str, set[str]] = {}
    for fact in sc.truth.facts:
        for term in fact.spoiler_terms:
            if term:
                terms.setdefault(term, set()).add(fact.id)

    rules = {}
    for slot in _slots(sc, idx):
        for i in range(len(slot.texts)):
            sample = samples.get((slot.name, i))
            minimum = sorted(sample.min_knowledge) if sample else []
            allowed = slot.fixed_facts
            if allowed is None:
                allowed = visible[slot.act] & facts(minimum)
            ending = slot.name.startswith("ED_")
            rules[slot.name, i] = {
                "slot": slot.name,
                "variant_index": i,
                "limit": slot.limit,
                "sampled": bool(sample and sample.state_count),
                "min_knowledge": minimum,
                "allowed_facts": None if ending else sorted(allowed),
                "forbidden_terms": []
                if ending
                else [term for term, owners in terms.items() if not owners <= allowed],
            }
    return rules


def scene_rules(sc: Scenario, contracts: Sequence[SceneContract], scope: str) -> dict[str, Any]:
    entities = {e.id: e for e in sc.truth.entities}
    actions = [a.id for scene in sc.scenes if scene.id == scope for a in scene.actions]
    groups = []
    for cp in sc.structure.archetype_data.choice_points:
        if cp.scene == scope:
            by_id = {c.action: c.value for c in cp.candidates}
            labels = {a + "/label": by_id[a] for a in actions if a in by_id}
            groups.append({"id": cp.id, "labels": list(labels), "values": labels})
    return {
        "candidate_groups": groups,
        "must_not_reveal": [f for c in contracts if c.scene == scope for f in c.must_not_reveal],
        "interactables": {
            eid: [entities[eid].name, *entities[eid].aliases]
            for contract in contracts
            if contract.scene == scope
            for eid in contract.interactables
            if eid in entities
        },
    }


def repair_target(
    sc: Scenario,
    analysis: Analysis | None,
    contracts: Sequence[SceneContract],
    scope: str,
    issues: Sequence[Issue],
    scenes: Sequence[str],
) -> dict[str, Any]:
    """只列出本次可编辑的成品文字，保留同场候选、叙事和交互上下文。"""
    rules = slot_rules(sc, analysis)
    owners = {s.id: s.id for s in sc.scenes}
    owners.update({a.id: s.id for s in sc.scenes for a in s.actions})
    owners.update({o.id: o.scene for o in sc.overlays})
    refs = {ref.partition("/")[0] for issue in issues for ref in issue.refs}
    # 全局笔记、档案、幕目标只需列出被定位的对象，指标类无定位问题仍提供全部文字。
    located = refs.intersection(slot.partition("/")[0] for slot, _ in rules)
    mentions = {
        issue.refs[0]: issue.message.partition("：")[2].split("、")
        for issue in issues
        if issue.code == M_UNDECLARED_INTERACTABLE and issue.refs
    }
    rows = []
    for slot in _slots(sc, build_index(sc)):
        key = slot.name.partition("/")[0]
        owner = owners.get(key)
        if owner is None and (slug := local_scene_slug(key)):
            owner = "SC_" + slug
        if scope != "global" and scope != owner:
            continue
        if scope == "global" and (scenes or located) and owner not in scenes and key not in refs:
            continue
        for i, text in enumerate(slot.texts):
            row = rules[slot.name, i].copy()
            # 交互审校只标记原文对应位置，不转发自由生成的模型意见。
            if owner and any(n and n in text for n in mentions.get(owner, [])):
                row["check_interaction"] = True
            if slot.name.endswith("/journal"):
                del row["slot"], row["variant_index"]
                row.update(op="set_journal", knowledge=key, journal=text)
            else:
                row.update(op="set_text_slot", text=text)
            rows.append(row)
    return {
        "slots": rows,
        "scenes": {
            s.id: scene_rules(sc, contracts, s.id)
            for s in sc.scenes
            if (not scenes and not located) or s.id in scenes
        },
        "facts": {f.id: f.statement for f in sc.truth.facts},
    }
