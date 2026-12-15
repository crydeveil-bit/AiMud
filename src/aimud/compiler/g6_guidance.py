"""G6 私有题组、写作许可与同屏约束。所有引用都基于真实预览图。"""

from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from aimud.compiler.choice_targets import ChoiceTargets
from aimud.compiler.g6_budget import Slot, turn_budget
from aimud.compiler.g6_context import bind_global, global_context, journal_sources, wayfinding
from aimud.compiler.inscriptions import inscription
from aimud.contracts.analysis import Analysis
from aimud.contracts.archetypes.investigation import ChoicePoint, key_knowledge, proof_closure
from aimud.contracts.effects import AdvanceAct, EndScenario, GrantKnowledge, MoveTo
from aimud.contracts.ids import local_scene_slug
from aimud.contracts.meta import Catalog
from aimud.contracts.pipeline import (
    G3Artifact,
    LayerEnvelope,
    StructuralScenario,
    TextRenderBundle,
    _slots,
    materialize_structural_preview,
)
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import ScenarioIndex, build_index
from aimud.interpreter import select_variant
from aimud.text_gates.code_gates import FORBIDDEN_TERMS
from aimud.text_gates.guidance import scene_rules, slot_rules
from aimud.text_gates.narrative import Evidence, enrich, identity
from aimud.text_gates.witness import Witness, build_witnesses


@dataclass(frozen=True)
class RenderJob:
    scope: str
    slots: tuple[Slot, ...]
    payload: dict[str, Any]
    journal_ids: tuple[str, ...] = ()
    joint: bool = False


def render_groups(jobs: Sequence[RenderJob]) -> Iterator[list[RenderJob]]:
    """同组内可并发。结局最后读取实际成文的入口，不要求场景预测彼此的文案。"""
    yield [j for j in jobs if j.joint]
    yield [j for j in jobs if not j.joint and j.scope != "global"]
    yield [j for j in jobs if j.scope == "global"]


def _groups(sc: Scenario) -> Iterator[tuple[list[ChoicePoint], set[str]]]:
    """仅按共享证明材料分组，历史读集不合并写权限，每条笔记仅一个作者。"""
    pending = list(sc.structure.archetype_data.choice_points)
    reads = {cp.id: proof_closure(sc, cp) for cp in pending}
    while pending:
        group = [pending.pop(0)]
        keys = set(reads[group[0].id])
        while linked := [cp for cp in pending if not keys.isdisjoint(reads[cp.id])]:
            group.extend(linked)
            for cp in linked:
                keys.update(reads[cp.id])
                pending.remove(cp)
        yield group, keys


def _screens(
    sc: Scenario, idx: ScenarioIndex, analysis: Analysis
) -> dict[str, list[tuple[Slot, ...]]]:
    """条件标签可能只在灰项或非基线开局出现。按实际同屏组合检查，避免比较互斥变体。"""
    by_scene: dict[str, list[ChoicePoint]] = defaultdict(list)
    labels = {a.id: a.label for s in sc.scenes for a in s.actions}
    screens: dict[str, dict[tuple[Slot, ...], None]] = {}
    for cp in sc.structure.archetype_data.choice_points:
        by_scene[cp.scene].append(cp)
        screens[cp.id] = {}
    for key in analysis.keys():  # noqa: SIM118
        state = analysis.state(key)
        if state.scene not in by_scene:
            continue
        menu = analysis.menu(key)
        for cp in by_scene[state.scene]:
            ids = {c.action for c in cp.candidates}
            refs = tuple(
                (item.action + "/label", select_variant(sc, idx, state, labels[item.action]))
                for item in menu
                if item.action in ids
            )
            if refs:
                screens[cp.id][refs] = None
    return {cid: list(rows) for cid, rows in screens.items()}


def _question(cp: ChoicePoint, witness: Witness, screens: list[tuple[Slot, ...]]) -> dict[str, Any]:
    return {
        "id": cp.id,
        "scene": cp.scene,
        "values": {c.action + "/label": c.value for c in cp.candidates},
        "infer_from": cp.infer_from,
        "screens": screens,
        "prefix": {
            "actions": witness.actions,
            "journals": witness.knowledge_ids,
            "labels": dict(zip(witness.action_ids, witness.label_indices, strict=True)),
            "path_hash": witness.path_hash,
        },
    }


def render_jobs(
    structural: LayerEnvelope[StructuralScenario],
    g3: LayerEnvelope[G3Artifact],
    analysis: Analysis,
    *,
    content_prefs: Sequence[str] = (),
    catalog: Catalog | None = None,
    choice_targets: ChoiceTargets | None = None,
    criteria: dict[str, list[str]] | None = None,
    evidence: Evidence | None = None,
) -> list[RenderJob]:
    """先返回可并行的题组，后返回待绑定术语的普通场景和全局分片。"""
    sc = structural.content
    style = (Path(__file__).resolve().parents[3] / "docs/design/style-guide.md").read_text(
        encoding="utf-8"
    )
    contracts = {c.scene: c for c in g3.content.contracts}
    preview = materialize_structural_preview(sc)
    idx = build_index(preview)
    witnesses = build_witnesses(preview, idx, analysis)
    screens = _screens(preview, idx, analysis)
    budget = turn_budget(preview, analysis, catalog=catalog)
    rules = slot_rules(preview, analysis, g3.content.contracts)
    enrich(preview, analysis, g3.content.contracts, rules, evidence)
    rooms = {c.scene: identity(c.summary) for c in contracts.values() if identity(c.summary)[0]}
    goals, directions = wayfinding(sc, rooms, (*FORBIDDEN_TERMS, *content_prefs))
    owner = {s.id: s.id for s in sc.scenes}
    owner.update({a.id: s.id for s in sc.scenes for a in s.actions})
    owner.update({ov.id: ov.scene for ov in sc.overlays})
    owner.update({ev.id: "SC_" + slug for ev in sc.events if (slug := local_scene_slug(ev.id))})
    knowledge_facts = {k.id: set(k.fact_refs) for k in sc.qualities.knowledge}
    required = key_knowledge(preview)
    sources = journal_sources(sc, analysis)
    notes = {k.id: k.note for k in sc.qualities.knowledge}
    statements = {f.id: f.statement for f in sc.truth.facts}
    choices = {
        c.action: cp.stage
        for cp in sc.structure.archetype_data.choice_points
        for c in cp.candidates
    }
    targets = choice_targets or {}
    subjects = {a: subject for group in targets.values() for a, subject in group.items()}
    destinations = {
        f"{a.id}/outcome/{outcome}/text": next(
            (e.type for e in block.effects if isinstance(e, EndScenario | AdvanceAct)), "continue"
        )
        for scene in sc.scenes
        for a in scene.actions
        if a.id in choices
        for outcome, block in a.outcomes
    }
    narration = {e.id + "/text": e.narration_seed for e in sc.events}
    narration.update(
        {
            f"{a.id}/outcome/{outcome}/text": block.narration_seed
            for scene in sc.scenes
            for a in scene.actions
            for outcome, block in a.outcomes
        }
    )
    repeats = {a.id: a.repeat for scene in sc.scenes for a in scene.actions}
    grants = {
        f"{a.id}/outcome/{outcome}/text": [
            e.k for e in block.effects if isinstance(e, GrantKnowledge)
        ]
        for scene in sc.scenes
        for a in scene.actions
        for outcome, block in a.outcomes
    }
    grants.update(
        {
            e.id + "/text": [x.k for x in e.effects if isinstance(x, GrantKnowledge)]
            for e in sc.events
        }
    )
    # 有检定、消耗道具、其他副作用或叙事分支时不能用纯授证正文代替。
    simple = {
        f"{a.id}/outcome/{outcome}/text"
        for scene in sc.scenes
        if scene.id in rooms
        for a in scene.actions
        if a.check is None and len(a.outcomes) == 1
        for outcome, block in a.outcomes
        if len(block.text) == 1
        and not block.cost_tags
        and not block.disposition_tags
        and not block.is_doom_omen
        and all(isinstance(x, GrantKnowledge | MoveTo) for x in block.effects)
        and sum(isinstance(x, MoveTo) for x in block.effects) <= 1
    }
    simple.update(
        e.id + "/text"
        for e in sc.events
        if rooms
        and len(e.text) == 1
        and len(e.effects) == 1
        and isinstance(e.effects[0], GrantKnowledge)
        and not e.cost_tags
        and not e.disposition_tags
        and not e.is_doom_omen
        and e.narration_seed == e.text[0].seed == "调查" + e.effects[0].k
    )
    # 标签里不能承诺没有对应调查效果的操作。与授证后移动、条件结果分开提示。
    plain_moves = {
        a.id
        for scene in sc.scenes
        for a in scene.actions
        if a.id not in choices and len(a.outcomes) == 1
        for outcome, block in a.outcomes
        if f"{a.id}/outcome/{outcome}/text" in simple
        and len(block.effects) == 1
        and isinstance(block.effects[0], MoveTo)
    }
    expected: dict[Slot, str] = {}
    for key, row, _ in _slots(sc.model_dump(mode="json", by_alias=True)):
        expected[key] = row["seed"] if "seed" in row else row["narration_seed"]
        rule = rules[key]
        rule.update(seed=expected[key], budget=budget.targets.get(key, rule["limit"]))
        if key[0].partition("/")[0] in plain_moves and rule.get("destination"):
            rule["move_only"] = True
        plain_grant = False
        if key[0] in narration:
            rule["narration_seed"] = narration[key[0]]
        if key[0].startswith("AC_") and not key[0].endswith("/label"):
            action = key[0].partition("/")[0]
            rule["repeat"] = repeats[action]
            rule["grants_knowledge"] = grants[key[0]]
            if action in choices:
                rule["choice_stage"] = choices[action]
                if action in subjects:
                    rule["subject"] = subjects[action]
                rule["flow"] = destinations[key[0]]
                if rule["seed"] == rule["narration_seed"]:
                    rule["author_consequence"] = rule.pop("narration_seed")
                    rule["seed"] = "承接该选项的动作，写可见的即时反应"
            # 规划器复制 claim，普通调查还会拼上动作前缀。后者仅去掉与绑定事实
            # 逐字重复的材料，保留额外的现场叙述、复合行动和独立变体。
            elif rule["seed"] == rule["narration_seed"] and any(
                rule["seed"] == notes[k]
                or (
                    rule["seed"] == f"调查{k} {notes[k]}"
                    and any(statements[f] == notes[k] for f in knowledge_facts[k])
                )
                for k in grants[key[0]]
            ):
                rule["seed"] = "呈现本场可核验的笔记细节"
                del rule["narration_seed"]
                plain_grant = True
        if (
            rooms
            and criteria
            and len(grants.get(key[0], ())) == 1
            and (plain_grant or (key[0] in simple and key[0].startswith("EV_")))
            and (
                not rule.get("destination")
                or rule["destination"] in {name for name, _ in rooms.values()}
            )
        ):
            quotes = criteria.get(grants[key[0]][0], [])
            # 复合槽只锁表，扣物、代价等附加后果仍由作者负责。M8 和续跑也复核前缀。
            note = inscription(rule.get("evidence_rows", []), quotes, rule["limit"])
            if note:
                rule["criteria"] = quotes
                suffix = (
                    "核对后前往" + rule["destination"] + "。" if rule.get("destination") else ""
                )
                if key[0] in simple and len(note + suffix) <= rule["limit"]:
                    rule["inscription"] = note + suffix
                elif len(note) < rule["limit"]:
                    rule["recorded_before"] = note
        contract = contracts.get(owner.get(key[0].partition("/")[0], ""))
        if contract and contract.must_not_reveal:
            blocked = set(contract.must_not_reveal)
            if evidence and any(
                k in evidence and not knowledge_facts[k].isdisjoint(blocked)
                for k in grants.get(key[0], ())
            ):
                from aimud.compiler.common import GateError
                from aimud.contracts import issues

                raise GateError(issues.E_FACT_CONFLICT, "授证与场景禁揭条款矛盾", key[0])
        if supplementary := [
            k
            for k in grants.get(key[0], ())
            if k not in required
            and k in rule["min_knowledge"]
            and knowledge_facts[k]
            and knowledge_facts[k].issubset(rule["allowed_facts"])
        ]:
            rule["supplementary"] = supplementary
    label_owner: dict[str, str] = {}
    journal_owner: dict[str, str] = {}
    questions: dict[str, list[dict[str, Any]]] = {}
    for group, knowledge in _groups(preview):
        group_id = "questions-" + group[0].id
        questions[group_id] = []
        for cp in group:
            witness = witnesses[cp.id]
            question = _question(cp, witness, screens[cp.id])
            if cp.id in targets:
                question["targets"] = targets[cp.id]
            place = next(s for s in sc.scenes if s.id == cp.scene)
            question["setting"] = [v.seed for v in place.text.first_visit]
            # 分组按读集并集，作答只能用本题见证实际取得的证明材料。
            materials = proof_closure(preview, cp)
            question["evidence"] = {
                k: rules[k + "/journal", 0]["allowed_facts"]
                for k in witness.knowledge_ids
                if k in materials
            }
            question["history_only"] = sorted(set(witness.knowledge_ids) - knowledge)
            questions[group_id].append(question)
        label_owner.update({c.action + "/label": group_id for cp in group for c in cp.candidates})
        journal_owner.update({k: group_id for k in sorted(knowledge)})

    def writer(slot: str) -> str:
        head = slot.partition("/")[0]
        if slot.endswith("/journal"):
            return journal_owner.get(head, "global")
        return label_owner.get(slot, owner.get(head, "global"))

    jobs = []
    settings = [v.seed for scene in sc.scenes for v in scene.text.first_visit]
    for scope in [*questions, *(s.id for s in sc.scenes), "global"]:
        slots = tuple(key for key in expected if writer(key[0]) == scope)
        fixed = [
            row for key, row in rules.items() if key not in expected and writer(key[0]) == scope
        ]
        # 保留 slot 供定位和本地门禁使用。模型可直接复制与 M8 一致的纯知识编号。
        for row in fixed:
            if row["slot"].endswith("/journal"):
                row["knowledge"] = row["slot"].removesuffix("/journal")
                row["sources"] = sources[row["knowledge"]]
                if criteria and row["knowledge"] in criteria:
                    row["criteria"] = criteria[row["knowledge"]]
                # 仅提示核对。场景种子不穷举所有在场人，不能据此设实体黑名单。
                row["check_presence"] = [
                    entity.name
                    for entity in sc.truth.entities
                    if entity.name in notes[row["knowledge"]]
                    and any(entity.name in seed for seed in settings)
                    and any(
                        not all(entity.name in seed for seed in src["setting"])
                        for src in row["sources"]
                        if "setting" in src
                    )
                ]
                row["supports"] = [
                    q["id"] for q in questions.get(scope, []) if row["knowledge"] in q["evidence"]
                ]
        journals = [k for k in sc.qualities.knowledge if journal_owner.get(k.id, "global") == scope]
        rows = [rules[key] for key in slots]
        permitted = {f for row in [*rows, *fixed] for f in row["allowed_facts"] or []}
        facts = [f for f in sc.truth.facts if f.id in permitted]
        entity_ids = {f.entity for f in facts}
        payload: dict[str, Any] = {
            "style_guide": style,
            "forbidden_terms": FORBIDDEN_TERMS,
            "content_prefs": list(content_prefs),
            "scope": scope,
            "slots": rows,
            "fixed_slots": fixed,
            "candidate_groups": questions.get(scope, []),
            "knowledge": journals,
            "facts": {f.id: f.statement for f in facts},
            "codex": sc.codex_entries if scope == "global" else [],
            "acts": sc.structure.acts if scope == "global" else [],
        }
        if scope == "global":
            payload.update(global_context(sc, analysis))
            if goals:
                payload["goal_places"] = goals
            # hidden 并不等于遇难。多入口结局尤其不能拿某个行动的结果当作共同起因。
            outcomes = {e.id: e for e in sc.endings}
            for row in rows:
                ending = row["slot"].partition("/")[0]
                if ending in outcomes:
                    entries = payload["entrances"][ending]
                    row["ending_outcome"] = outcomes[ending].meta.outcome
                    row["ending_type"] = outcomes[ending].type
                    row["common_only"] = len(entries) > 1
                    # tick 事件没有 act 字段，归属取各幕时钟实际引用的终止事件。
                    ticks = {e["event"] for e in entries if e.get("kind") == "tick"}
                    row["timeout_acts"] = [
                        act.id
                        for act in sorted(sc.structure.acts, key=lambda a: a.order)
                        if any(
                            t.tick == act.time.ticks and ticks.intersection(t.events)
                            for t in act.clock.ticks
                        )
                    ]
        if scope in questions:
            # 只转发相关证明关系。正确位、结论原文和后续结果不参与共写。
            support = {c.id: c.support_sets for c in sc.structure.archetype_data.conclusions}
            todo = [cid for q in questions[scope] for cid in q["infer_from"]]
            proofs = {}
            while todo:
                cid = todo.pop()
                if cid in proofs:
                    continue
                proofs[cid] = support[cid]
                todo.extend(item for ss in support[cid] for item in ss if item in support)
            payload["support_sets"] = proofs
        else:
            # 已经见过旧幕笔记，不代表本幕有权复述它。摘要涉及的事实必须全部获准。
            payload["known_journals"] = sorted(
                {
                    k
                    for row in rows
                    for k in row["min_knowledge"]
                    if knowledge_facts[k].issubset(row["allowed_facts"] or [])
                }
            )
            touched = set(slots)
            payload["turns"] = [
                {"count": count, "refs": refs, "budget": budget.limit}
                for refs, count in budget.counts.most_common()
                if not touched.isdisjoint(refs)
            ][:12]
            if scope != "global":
                payload["locked_labels"] = [
                    slot for slot in label_owner if owner[slot.partition("/")[0]] == scope
                ]
                payload["sampled_labels"] = [
                    key
                    for key in expected
                    if key[0].endswith("/label")
                    and owner[key[0].partition("/")[0]] == scope
                    and rules[key]["sampled"]
                ]
            if scope in contracts:
                if scope in directions:
                    payload["wayfinding"] = directions[scope]
                if scope in rooms:
                    payload["places"] = {
                        s: rooms[s][0]
                        for s in sorted({scope, *(e.target_scene for e in contracts[scope].exits)})
                        if s in rooms
                    }
                    payload["foreign_landmarks"] = [m for s, (_, m) in rooms.items() if s != scope]
                    payload["stage_objects"] = [
                        t
                        for cp in sc.structure.archetype_data.choice_points
                        if cp.scene == scope
                        for t in targets.get(cp.id, {}).values()
                    ]
                guidance = scene_rules(preview, g3.content.contracts, scope)
                payload["interactables"] = guidance["interactables"]
                payload["must_not_reveal"] = guidance["must_not_reveal"]
                payload["contract"] = contracts[scope]
                entity_ids.update(contracts[scope].interactables)
        payload["anchors"] = [e for e in sc.truth.entities if e.id in entity_ids]
        jobs.append(
            RenderJob(scope, slots, payload, tuple(k.id for k in journals), scope in questions)
        )
    return jobs


def bind_terms(job: RenderJob, joint_bundle: TextRenderBundle) -> RenderJob:
    """只向场景传递已许可的笔记与同场候选，结局另读直接入口。"""
    if job.joint:
        return job
    written = joint_bundle  # global 的前置合包还包含所有已写场景。
    labels = set(job.payload.get("locked_labels", []))
    known = set(job.payload["known_journals"])
    journals = {k: v for k, v in written.journals.items() if k in known}
    variants = [v for v in written.variants if v.slot in labels]
    payload = {**job.payload, "locked_terms": {"journals": journals, "labels": variants}}
    if job.scope == "global":
        payload = bind_global(payload, written)
    return replace(job, payload=payload)
