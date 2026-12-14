"""从 M2 的见证、菜单反例和实测超长回合限定一次 T 的读写范围。"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from aimud.contracts import issues as codes
from aimud.contracts.analysis import Analysis
from aimud.contracts.archetypes.investigation import derivable, proof_closure
from aimud.contracts.ids import local_scene_slug
from aimud.contracts.issues import Issue
from aimud.contracts.pipeline import SceneContract
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.repair.menu_conflict import Slot, explain_menu
from aimud.text_gates.guidance import repair_target
from aimud.text_gates.witness import build_witnesses
from aimud.validator.text_checks import _visible_knowledge


@dataclass
class TextFocus:
    slots: set[Slot] = field(default_factory=set)
    diagnostics: dict[str, object] = field(default_factory=dict)
    scene_scope: set[str] = field(default_factory=set)
    joint: bool = False


def _questions(sc: Scenario, analysis: Analysis | None, ids: set[str], focus: TextFocus) -> bool:
    """只用本题实际授予的证明材料。不同路径的证据不能拼在一起。"""
    if analysis is None:
        return False
    idx = build_index(sc)
    try:
        witnesses = build_witnesses(sc, idx, analysis)
    except ValueError:
        return False
    if not ids <= witnesses.keys():
        return False
    visible = _visible_knowledge(sc, idx)
    data = sc.structure.archetype_data
    facts = {f.id for f in sc.truth.facts if f.statement.strip()}
    questions = []
    for cp in data.choice_points:
        if cp.id not in ids:
            continue
        w = witnesses[cp.id]
        keys = proof_closure(sc, cp).intersection(w.knowledge_ids, visible[idx.scene_act[cp.scene]])
        if not set(cp.infer_from) <= derivable(data, keys):
            return False
        required = {f for c in data.conclusions if c.id in cp.infer_from for f in c.fact_refs}
        sources = {k.id: set(k.fact_refs) & facts for k in sc.qualities.knowledge if k.id in keys}
        if not required or not required <= {f for refs in sources.values() for f in refs}:
            return False
        focus.slots.update((k + "/journal", 0) for k, refs in sources.items() if refs)
        questions.append(
            {
                "id": cp.id,
                "actions": w.actions,
                "journals": dict(zip(w.knowledge_ids, w.notes, strict=True)),
                "labels": [
                    {"action": a, "variant_index": i, "text": label}
                    for a, i, label in zip(w.action_ids, w.label_indices, w.labels, strict=True)
                ],
                "evidence_facts": sorted(required),
            }
        )
    focus.diagnostics["questions"] = questions
    focus.joint = True
    return True


def text_focus(
    sc: Scenario,
    issues: Sequence[Issue],
    analysis: Analysis | None,
    turn_feedback: Sequence[dict[str, object]],
) -> TextFocus | None:
    """返回 None 表示已缺结构前提，不能通过尝试改文案来绕过。"""
    focus = TextFocus()
    data = sc.structure.archetype_data
    blind: set[str] = set()
    candidates: set[str] = set()
    for issue in issues:
        ref = issue.refs[0] if issue.refs else ""
        if issue.code == codes.E_NO_MENU_PLAN:
            if analysis is None or not (conflict := explain_menu(sc, analysis, issue)):
                return None
            focus.diagnostics["histories"] = conflict.histories
            focus.slots.update(conflict.slots)
            focus.joint = True
        elif issue.code == codes.M_BLIND_INFERENCE_FAIL:
            blind.add(ref)
            candidates.add(ref)
        elif issue.code in {codes.M_OPTION_LEAK, codes.E_CP_ASYMMETRIC} and ref.startswith("CP_"):
            candidates.add(ref)
        elif issue.code == codes.metric_code("turn_chars_p95", True) and turn_feedback:
            focus.diagnostics["overlong_turns"] = turn_feedback
            focus.joint = True
            for turn in turn_feedback:
                slots = turn["slots"]
                if isinstance(slots, list):
                    focus.slots.update((s["slot"], s["variant_index"]) for s in slots)
        elif len(issue.refs) >= 2 and issue.refs[1].isdigit():
            focus.slots.add((ref, int(issue.refs[1])))
        elif ref.startswith("SC_"):
            focus.scene_scope.add(ref)
    if blind and not _questions(sc, analysis, blind, focus):
        return None
    if candidates:
        groups = {cp.id: cp.candidates for cp in data.choice_points}
        if not candidates <= groups.keys():
            return None
        actions = {c.action for cp in candidates for c in groups[cp]}
        focus.slots.update(
            (a.id + "/label", i)
            for scene in sc.scenes
            for a in scene.actions
            if a.id in actions
            for i in range(len(a.label))
        )
    return focus


def text_target(
    sc: Scenario,
    analysis: Analysis | None,
    contracts: Sequence[SceneContract],
    scope: str,
    issues: Sequence[Issue],
    scenes: Sequence[str],
    focus: TextFocus,
) -> tuple[dict[str, Any], set[Slot]]:
    """全局补丁仅授予本次故障所涉文本位，跨场景也不扩大写权限。"""
    owners = {s.id: s.id for s in sc.scenes}
    owners.update({a.id: s.id for s in sc.scenes for a in s.actions})
    owners.update({o.id: o.scene for o in sc.overlays})
    if focus.joint:
        # 菜单冲突可能出在更早的回合，作答所需笔记也可能在别处授予。
        target = repair_target(sc, analysis, contracts, "global", (), ())
    else:
        target = repair_target(sc, analysis, contracts, scope, issues, scenes)
    relevant = set(scenes)
    allowed: set[Slot] = set()
    facts: set[str] = set()
    rows = []
    for row in target["slots"]:
        key: Slot = (
            (row["knowledge"] + "/journal", 0)
            if "knowledge" in row
            else (row["slot"], row["variant_index"])
        )
        name = key[0].partition("/")[0]
        owner = owners.get(name)
        if owner is None and (slug := local_scene_slug(name)):
            owner = "SC_" + slug
        if (
            (focus.slots or focus.scene_scope)
            and key not in focus.slots
            and owner not in focus.scene_scope
        ):
            continue
        if owner:
            relevant.add(owner)
        if row["allowed_facts"] is None:
            facts.update(target["facts"])
        else:
            excluded = target["scenes"].get(owner, {}).get("must_not_reveal", [])
            row["allowed_facts"] = [f for f in row["allowed_facts"] if f not in excluded]
            facts.update(row["allowed_facts"])
        allowed.add(key)
        rows.append(row)
    target["slots"] = rows
    target["scenes"] = {s: v for s, v in target["scenes"].items() if s in relevant}
    target["facts"] = {f: v for f, v in target["facts"].items() if f in facts}
    return target, allowed
