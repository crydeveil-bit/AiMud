"""从 M2 取样、见证、菜单反例与当前原文限定一次 T 的读写范围。"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from aimud.compiler.choice_targets import ChoiceTargets
from aimud.compiler.g6_guidance import _screens
from aimud.contracts import issues as codes
from aimud.contracts.analysis import Analysis
from aimud.contracts.archetypes.investigation import derivable, key_knowledge, proof_closure
from aimud.contracts.effects import (
    AdvanceAct,
    EndScenario,
    EnterInterrupt,
    ExitInterrupt,
    GrantKnowledge,
    MoveTo,
)
from aimud.contracts.ids import local_scene_slug
from aimud.contracts.issues import Issue
from aimud.contracts.pipeline import BlindInferenceSummary, SceneContract
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.contracts.text import text_length, text_slot_id
from aimud.repair.menu_conflict import Slot, explain_menu
from aimud.text_gates.blind_test import N_TRIALS, binomial_tail
from aimud.text_gates.code_gates import FORBIDDEN_TERMS
from aimud.text_gates.disclosure import disclosure
from aimud.text_gates.guidance import repair_target
from aimud.text_gates.interactions import grounded_mentions
from aimud.text_gates.narrative import identity
from aimud.text_gates.witness import build_witnesses
from aimud.validator.text_checks import _visible_knowledge


@dataclass
class TextFocus:
    slots: set[Slot] = field(default_factory=set)
    targets: ChoiceTargets = field(default_factory=dict)
    criteria: dict[str, list[str]] = field(default_factory=dict)
    evidence: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    diagnostics: dict[str, object] = field(default_factory=dict)
    mentions: set[Slot] = field(default_factory=set)
    spoilers: set[Slot] = field(default_factory=set)
    linked: dict[Slot, set[str]] = field(default_factory=dict)
    joint: bool = False


def _grant_outcomes(
    sc: Scenario,
    analysis: Analysis,
    contracts: Sequence[SceneContract],
    shared: set[str],
    visible: dict[str | None, set[str]],
    focus: TextFocus,
) -> None:
    """笔记只联动直接授证、实际可见且获同一事实许可的结果变体。"""
    samples = {
        (u.slot, u.variant_index): u.min_knowledge for u in analysis.text_usage if u.state_count
    }
    facts = {
        k.id: set(k.fact_refs) for k in sc.qualities.knowledge if k.id in shared and k.fact_refs
    }
    blocked = {c.scene: set(c.must_not_reveal) for c in contracts}
    outcomes: list[dict[str, object]] = []
    for scene in sc.scenes:
        permitted = {
            k
            for k, refs in facts.items()
            if k in visible[scene.act] and refs.isdisjoint(blocked.get(scene.id, ()))
        }
        if not permitted:
            continue
        for action in scene.actions:
            for result, block in action.outcomes:
                granted = {e.k for e in block.effects if isinstance(e, GrantKnowledge)} & permitted
                if not granted:
                    continue
                slot = text_slot_id("outcome", action.id, result)
                for i in range(len(block.text)):
                    linked = granted.intersection(samples.get((slot, i), ()))
                    if linked and (slot, i) not in focus.slots:
                        focus.linked[slot, i] = linked
                        outcomes.extend(
                            dict(knowledge=k, slot=slot, variant_index=i) for k in sorted(linked)
                        )
    owners = build_index(sc).owner_act
    for ev in sc.events:
        granted = {e.k for e in ev.effects if isinstance(e, GrantKnowledge)} & facts.keys()
        if slug := local_scene_slug(ev.id):
            granted = {k for k in granted if facts[k].isdisjoint(blocked.get("SC_" + slug, ()))}
        for i in range(len(ev.text)):
            key = (ev.id + "/text", i)
            linked = granted.intersection(samples.get(key, ()), visible[owners[ev.id]])
            if linked and key not in focus.slots:
                focus.linked[key] = linked
                outcomes.extend(
                    dict(knowledge=k, slot=key[0], variant_index=i) for k in sorted(linked)
                )
    if outcomes:
        focus.diagnostics["grant_outcomes"] = outcomes


def gap_only(summary: BlindInferenceSummary, size: int) -> bool:
    """两组各自显著但差距不足。只缩小补丁权限，不替代或放行盲测。"""
    notes, options = summary.with_notes_hits, summary.options_only_hits
    return (
        size >= 3
        and summary.n_trials == N_TRIALS
        and not summary.passed_inference
        and summary.flagged_option_leak
        and notes < options + 2
        and binomial_tail(min(notes, options), N_TRIALS, size) <= 0.05
    )


def _questions(
    sc: Scenario,
    analysis: Analysis | None,
    blind: set[str],
    labels_only: set[str],
    focus: TextFocus,
    contracts: Sequence[SceneContract],
) -> bool:
    """只用本题实际授予的证明材料。不同路径的证据不能拼在一起。"""
    if analysis is None:
        return not blind
    idx = build_index(sc)
    try:
        witnesses = build_witnesses(sc, idx, analysis)
    except ValueError:
        # 仅泄题时，见证是辅助只读材料。缺少它仍可沿用局部标签修复。
        return not blind
    ids = blind | labels_only
    if not ids <= witnesses.keys():
        return False
    visible = _visible_knowledge(sc, idx)
    data = sc.structure.archetype_data
    facts = {f.id for f in sc.truth.facts if f.statement.strip()}
    journals: set[str] = set()
    evidence: dict[str, list[str]] = {}
    for cp in data.choice_points:
        if cp.id not in blind:
            continue
        w = witnesses[cp.id]
        keys = proof_closure(sc, cp).intersection(w.knowledge_ids, visible[idx.scene_act[cp.scene]])
        if not set(cp.infer_from) <= derivable(data, keys):
            return False
        required = {f for c in data.conclusions if c.id in cp.infer_from for f in c.fact_refs}
        sources = {k.id: set(k.fact_refs) & facts for k in sc.qualities.knowledge if k.id in keys}
        if not required or not required <= {f for refs in sources.values() for f in refs}:
            return False
        evidence[cp.id] = sorted(required)
        # 另一道题若确实缺证，仍可修复它依赖的共享笔记。
        if cp.id not in labels_only:
            journals.update(k for k, refs in sources.items() if refs)
    focus.slots.update((k + "/journal", 0) for k in journals)
    if journals:
        _grant_outcomes(sc, analysis, contracts, journals, visible, focus)
    questions, shared = [], []
    for cp in data.choice_points:
        w = witnesses[cp.id]
        overlap = journals.intersection(w.knowledge_ids)
        if cp.id not in ids and not overlap:
            continue
        values = {c.action: c.value for c in cp.candidates}
        question: dict[str, object] = {
            "id": cp.id,
            "labels": [
                {"action": a, "variant_index": i, "text": label, "value": values[a]}
                for a, i, label in zip(w.action_ids, w.label_indices, w.labels, strict=True)
            ],
        }
        if cp.id not in ids:
            # 共享笔记会触发这些题的重抽。只说明依赖，不把别题的材料合并进来。
            shared.append(dict(question, shared_journals=sorted(overlap)))
            continue
        if cp.id in focus.targets:
            question["targets"] = focus.targets[cp.id]
        question["journals"] = dict(zip(w.knowledge_ids, w.notes, strict=True))
        if cp.id in labels_only:
            question["labels_only"] = True
        if cp.id in blind:
            question.update(actions=w.actions, evidence_facts=evidence[cp.id])
        if cp.id in blind and cp.id in labels_only:
            # 这些事实原本随可写笔记进入 target，现在只作为本题的只读证据。
            question["evidence"] = {
                f.id: f.statement for f in sc.truth.facts if f.id in evidence[cp.id]
            }
        questions.append(question)
    focus.diagnostics["questions"] = questions
    if shared:
        focus.diagnostics["shared_questions"] = shared
    if blind:
        focus.joint = True
    return True


def _buttons(sc: Scenario, analysis: Analysis | None, scene: str, outcome: str = "") -> list[Slot]:
    """只开放本场可见、确能承接交互的标签。动作结果只关联原动作。"""
    if analysis is None:
        return []
    sampled = {(u.slot, u.variant_index) for u in analysis.text_usage if u.state_count}
    choices = {c.action for cp in sc.structure.archetype_data.choice_points for c in cp.candidates}
    buttons: list[Slot] = []
    for s in sc.scenes:
        if s.id != scene:
            continue
        for a in s.actions:
            if outcome and a.id != outcome:
                continue
            if a.id in choices or (
                not outcome
                and any(
                    isinstance(
                        e, MoveTo | EnterInterrupt | ExitInterrupt | EndScenario | AdvanceAct
                    )
                    for _, block in a.outcomes
                    for e in block.effects
                )
            ):
                continue
            buttons.extend(
                (a.id + "/label", i) for i in range(len(a.label)) if (a.id + "/label", i) in sampled
            )
    return buttons


def text_focus(
    sc: Scenario,
    issues: Sequence[Issue],
    analysis: Analysis | None,
    turn_feedback: Sequence[dict[str, object]],
    blind_summaries: Sequence[BlindInferenceSummary],
    contracts: Sequence[SceneContract],
    choice_targets: ChoiceTargets | None = None,
) -> TextFocus | None:
    """返回 None 表示缺少可验证的修复前提，禁止盲改整场或整剧。"""
    focus = TextFocus(targets=choice_targets or {})
    data = sc.structure.archetype_data
    blind: set[str] = set()
    leaks: set[str] = set()
    candidates: set[str] = set()
    interactions = []
    for issue in issues:
        ref = issue.refs[0] if issue.refs else ""
        if issue.code == codes.M_UNDECLARED_INTERACTABLE:
            if not (mentions := grounded_mentions(sc, issue)):
                return None
            for slot, i, quote in mentions:
                action = slot.partition("/")[0] if "/outcome/" in slot else ""
                if slot.startswith("EV_"):
                    if analysis is None or not any(
                        analysis.state(k).scene == ref
                        and any(slot.partition("/")[0] in e.events_fired for e in analysis.edges(k))
                        for k in analysis.keys()  # noqa: SIM118
                    ):
                        return None
                    labels = []
                    focus.joint = True
                else:
                    labels = _buttons(sc, analysis, ref, action)
                focus.slots.add((slot, i))
                focus.slots.update(labels)
                focus.mentions.add((slot, i))
                interactions.append(
                    dict(scene=ref, slot=slot, variant_index=i, quote=quote, labels=labels)
                )
        elif issue.code == codes.E_INTERACTABLE_UNCOVERED:
            if len(issue.refs) < 2 or not any(
                c.scene == ref and issue.refs[1] in c.interactables for c in contracts
            ):
                return None
            if not (labels := _buttons(sc, analysis, ref)):
                return None
            focus.slots.update(labels)
        elif issue.code == codes.E_NO_MENU_PLAN:
            if analysis is None or not (conflict := explain_menu(sc, analysis, issue)):
                return None
            focus.diagnostics["histories"] = conflict.histories
            focus.slots.update(conflict.slots)
            focus.joint = True
        elif issue.code == codes.M_BLIND_INFERENCE_FAIL:
            blind.add(ref)
            candidates.add(ref)
        elif issue.code in {codes.M_OPTION_LEAK, codes.E_CP_ASYMMETRIC} and ref.startswith("CP_"):
            if issue.code == codes.M_OPTION_LEAK:
                leaks.add(ref)
            candidates.add(ref)
        elif issue.code == codes.metric_code("turn_chars_p95", True) and turn_feedback:
            focus.diagnostics["overlong_turns"] = turn_feedback
            focus.joint = True
            for turn in turn_feedback:
                slots = turn["slots"]
                if isinstance(slots, list):
                    focus.slots.update((s["slot"], s["variant_index"]) for s in slots)
        elif (
            len(issue.refs) >= 2 and (n := issue.refs[1]).isascii() and n.isdigit() and len(n) <= 6
        ):
            key = ref, int(n)
            focus.slots.add(key)
            if issue.code == codes.M_SEMANTIC_SPOILER:
                focus.spoilers.add(key)
        elif not ref.startswith("SC_") or analysis is not None:
            return None
    if interactions:
        focus.diagnostics["interactions"] = interactions
    if blind or leaks:
        labels_only = leaks - blind
        for cp in data.choice_points:
            if cp.id in blind and cp.id in leaks:
                results = [s for s in blind_summaries if s.choice_point_id == cp.id]
                if len(results) == 1 and gap_only(results[0], len(cp.candidates)):
                    labels_only.add(cp.id)
        if not _questions(sc, analysis, blind, labels_only, focus, contracts):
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
        if blind_summaries:
            focus.diagnostics["blind_summaries"] = [
                s.model_dump(mode="json")
                for s in blind_summaries
                if s.choice_point_id in candidates
            ]
        if analysis and any(i.code == codes.E_CP_ASYMMETRIC for i in issues):
            screens = _screens(sc, build_index(sc), analysis)
            lengths = {
                (a.id + "/label", i): text_length(v.text)
                for s in sc.scenes
                for a in s.actions
                for i, v in enumerate(a.label)
            }
            focus.diagnostics["asymmetric"] = [
                {
                    "id": cid,
                    "slots": screen,
                    "lengths": sizes,
                    "difference": max(sizes) - min(sizes),
                }
                for cid in sorted(candidates)
                for screen in screens[cid]
                if (sizes := [lengths[key] for key in screen]) and 10 * max(sizes) > 13 * min(sizes)
            ]
    return focus


def _spoiler_context(
    sc: Scenario, target: dict[str, Any], spoilers: set[Slot], contracts: Sequence[SceneContract]
) -> None:
    """保留逐槽禁揭边界。只读对照取本结果确实授予且已获许可的笔记，不能拿事实结论代写。"""
    grants = {
        text_slot_id("outcome", a.id, result): [
            e.k for e in block.effects if isinstance(e, GrantKnowledge)
        ]
        for scene in sc.scenes
        for a in scene.actions
        for result, block in a.outcomes
    }
    grants.update(
        {
            e.id + "/text": [x.k for x in e.effects if isinstance(x, GrantKnowledge)]
            for e in sc.events
        }
    )
    knowledge = {k.id: k for k in sc.qualities.knowledge}
    required = key_knowledge(sc)
    rooms = {c.scene: identity(c.summary) for c in contracts}
    actions = {a.id: (s.id, a) for s in sc.scenes for a in s.actions}
    groups: dict[tuple[str, ...], str] = {}
    for row in target["slots"]:
        slot, i = (
            (row["knowledge"] + "/journal", 0)
            if "knowledge" in row
            else (row["slot"], row["variant_index"])
        )
        if (slot, i) not in spoilers or row["allowed_facts"] is None:
            continue
        # 与 M12a 共用逐槽许可。不同场景可共用同一边界，不能把不同许可取并集。
        refs = tuple(row["allowed_facts"])
        if refs not in groups:
            groups[refs] = f"d{len(groups) + 1}"
            target.setdefault("disclosures", {})[groups[refs]] = disclosure(sc, refs)
        row["disclosure_group"] = groups[refs]
        allowed = set(refs)
        forbidden = {f.id: f.statement for f in sc.truth.facts if f.id not in allowed}
        row["do_not_reveal"] = list(forbidden)
        target.setdefault("forbidden_facts", {}).update(forbidden)
        # 只读按钮和所在房间。修补同一笔记的多个来源，也须承接各自动作及物件。
        if "/outcome/" in slot:
            action = slot.partition("/")[0]
            scene, owner = actions[action]
            if action not in target.get("action_context", {}):
                row["source_labels"] = [v.text for v in owner.label]
            if scene in rooms and rooms[scene][0]:
                row["setting"] = rooms[scene]
        for key in grants.get(slot, ()):
            k = knowledge[key]
            if key in row["min_knowledge"] and k.fact_refs and allowed.issuperset(k.fact_refs):
                row.setdefault("grants_knowledge", []).append(key)
                target.setdefault("grant_journals", {})[key] = k.journal
                if key not in required:
                    row.setdefault("supplementary", []).append(key)


def text_target(
    sc: Scenario,
    analysis: Analysis | None,
    contracts: Sequence[SceneContract],
    focus: TextFocus,
    content_prefs: Sequence[str],
) -> tuple[dict[str, Any], set[Slot]]:
    """用当前原文和硬门禁词表复算命中，不复制 issue.message 或自由模型意见。"""
    target = repair_target(sc, analysis, contracts, focus.slots.union(focus.linked), focus.evidence)
    if focus.spoilers:
        _spoiler_context(sc, target, focus.spoilers, contracts)
    allowed: set[Slot] = set()
    for row in target["slots"]:
        key: Slot = (
            (row["knowledge"] + "/journal", 0)
            if "knowledge" in row
            else (row["slot"], row["variant_index"])
        )
        if focus.evidence and (
            rows := [
                r
                for journal in (
                    [row["knowledge"]] if "knowledge" in row else sorted(focus.linked.get(key, ()))
                )
                for r in focus.evidence.get(journal, [])
            ]
        ):
            row["evidence_rows"] = rows
        if key in focus.mentions:
            row["check_interaction"] = True
        if "knowledge" in row and row["knowledge"] in focus.criteria:
            row["criteria"] = focus.criteria[row["knowledge"]]
        original = row.get("journal") or row.get("text", "")
        forbidden = (*FORBIDDEN_TERMS, *content_prefs, *row["forbidden_terms"], "[DRAFT:")
        if hits := [term for term in dict.fromkeys(forbidden) if term.strip() and term in original]:
            row["matched_terms"] = hits
        allowed.add(key)
    # 单个候选的剧透或风格修复也必须保留同组命题和长度，不给其余候选写权限。
    labels = {
        a.id + "/label": [v.text for v in a.label] for scene in sc.scenes for a in scene.actions
    }
    for scene in target["scenes"].values():
        for group in scene["candidate_groups"]:
            if any(
                (slot, i) in allowed for slot in group["labels"] for i in range(len(labels[slot]))
            ):
                if group["id"] in focus.targets:
                    group["targets"] = focus.targets[group["id"]]
                group["current_labels"] = {slot: labels[slot] for slot in group["labels"]}
    return target, allowed
