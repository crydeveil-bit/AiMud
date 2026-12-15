"""按 M2 的实际文本位和取样生成 G6、M8 共用的写作约束。"""

from collections.abc import Iterable, Sequence
from typing import Any

from aimud.contracts.analysis import Analysis
from aimud.contracts.effects import EndScenario
from aimud.contracts.ids import local_scene_slug
from aimud.contracts.pipeline import SceneContract, extract_text_bundle, strip_texts
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.contracts.text import text_length
from aimud.validator.text_checks import _slots, _visible_knowledge


def slot_rules(
    sc: Scenario, analysis: Analysis | None, contracts: Sequence[SceneContract] = ()
) -> dict[tuple[str, int], dict[str, Any]]:
    blocked = {c.scene: frozenset(c.must_not_reveal) for c in contracts}
    owners = {s.id: s.id for s in sc.scenes}
    owners.update({a.id: s.id for s in sc.scenes for a in s.actions})
    owners.update({o.id: o.scene for o in sc.overlays})
    owners.update({e.id: "SC_" + slug for e in sc.events if (slug := local_scene_slug(e.id))})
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
            scene = owners.get(slot.name.partition("/")[0])
            if scene and scene in blocked:
                allowed = allowed.difference(blocked[scene])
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
    slots: set[tuple[str, int]],
    evidence: dict[str, list[dict[str, str]]] | None = None,
) -> dict[str, Any]:
    """仅取已定位的原文。逐槽收紧场景禁事实、词表和事实素材的并集。"""
    rules = slot_rules(sc, analysis, contracts)
    from aimud.text_gates.narrative import enrich

    enrich(sc, analysis, contracts, rules, evidence)
    owners = {s.id: s.id for s in sc.scenes}
    owners.update({a.id: s.id for s in sc.scenes for a in s.actions})
    owners.update({o.id: o.scene for o in sc.overlays})
    scenes: dict[str, Any] = {}
    facts: set[str] = set()
    rows = []
    for slot in _slots(sc, build_index(sc)):
        key = slot.name.partition("/")[0]
        owner = owners.get(key)
        if owner is None and (slug := local_scene_slug(key)):
            owner = "SC_" + slug
        for i, text in enumerate(slot.texts):
            if (slot.name, i) not in slots:
                continue
            if owner and owner not in scenes:
                scenes[owner] = scene_rules(sc, contracts, owner)
            row = rules[slot.name, i]
            if row["allowed_facts"] is None:
                facts.update(f.id for f in sc.truth.facts)
            else:
                row["forbidden_terms"] = sorted(row["forbidden_terms"])
                facts.update(row["allowed_facts"])
            row["chars"] = text_length(text)
            if row["chars"] > row["limit"]:
                row["over_by"] = row["chars"] - row["limit"]
            if slot.name.endswith("/journal"):
                del row["slot"], row["variant_index"]
                row.update(op="set_journal", knowledge=key, journal=text)
            else:
                row.update(op="set_text_slot", text=text)
            rows.append(row)
    target: dict[str, Any] = {
        "slots": rows,
        "scenes": scenes,
        "facts": {f.id: f.statement for f in sc.truth.facts if f.id in facts},
    }
    # 保留选项、结果和终止动作的因果关系。只读对照不进入补丁白名单。
    touched = {slot.partition("/")[0] for slot, _ in slots}
    if analysis and any(e.id in touched for e in sc.endings):
        from aimud.compiler.g6_context import bind_global, global_context

        world = global_context(strip_texts(sc), analysis)
        bound = bind_global({**world, "fixed_slots": []}, extract_text_bundle(sc))
        target["entrances"] = {k: v for k, v in bound["entrances"].items() if k in touched}
        target["ending_only"] = world["ending_only"]
    choices = {c.action for cp in sc.structure.archetype_data.choice_points for c in cp.candidates}
    endings = {e.id: [v.text for v in e.text] for e in sc.endings}
    context = {}
    for scene in sc.scenes:
        for action in scene.actions:
            if action.id not in touched:
                continue
            ends = {
                e.ending: endings[e.ending]
                for _, block in action.outcomes
                for e in block.effects
                if isinstance(e, EndScenario)
            }
            if ends or action.id in choices:
                context[action.id] = {
                    "labels": [v.text for v in action.label],
                    "results": {k: [v.text for v in b.text] for k, b in action.outcomes},
                    "endings": ends,
                }
    if context:
        target["action_context"] = context
    return target
