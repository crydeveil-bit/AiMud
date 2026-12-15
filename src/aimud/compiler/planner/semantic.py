"""S1 只向作者开放事实、推理和叙事槽。机械模块及每个行动的归属始终由 Python 持有。"""

import json
from pathlib import Path
from typing import Annotated

from pydantic import Field, GetJsonSchemaHandler, RootModel, model_validator
from pydantic.json_schema import JsonSchemaValue, SkipJsonSchema
from pydantic_core import CoreSchema, to_jsonable_python

from aimud.compiler.common import GateError, envelope
from aimud.compiler.g1_truth import _validate_truth
from aimud.compiler.planner.capacity import Capacity
from aimud.compiler.planner.criteria import check_criteria
from aimud.compiler.planner.draft import TableStory, independent
from aimud.compiler.planner.fixtures import four_acts
from aimud.compiler.planner.intent import Candidate, Intent, Question, support_sets, validate_intent
from aimud.compiler.planner.program import Doc
from aimud.contracts import issues
from aimud.contracts.constants import ContractModel
from aimud.contracts.enums import EndingType, ScaleTier
from aimud.contracts.hashing import stable_hash
from aimud.contracts.ids import ActId, EndingId
from aimud.contracts.llm import LLMClient
from aimud.contracts.pipeline import (
    GenSpec,
    LayerEnvelope,
    SeedCard,
    StructuralScenario,
    content_digest,
    strip_texts,
)
from aimud.contracts.scenario import Scenario
from aimud.contracts.text import NarrationSeed
from aimud.contracts.truth import Truth
from aimud.llm import load_prompt
from aimud.text_gates.narrative import check_places

_FIXTURES = Path(__file__).resolve().parents[4] / "fixtures"


class Semantic(ContractModel):
    """编译期私有。场景按幕内位置绑定，兼容历史素材表。"""

    title: NarrationSeed
    truth: Truth
    intent: Intent
    goals: dict[ActId, NarrationSeed]
    scenes: dict[ActId, Annotated[list[NarrationSeed], Field(min_length=2, max_length=64)]]
    endings: dict[EndingId, NarrationSeed]


class TableInput(RootModel[TableStory | SkipJsonSchema[Semantic]]):
    """只向新作者展示单表。兼容整份旧回答，旧字段逐项复验，禁止混合覆盖。"""

    @classmethod
    def __get_pydantic_json_schema__(
        cls, core_schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        # 工具协议要求根节点为 object，而非单独一个 $ref。
        return handler.resolve_ref_schema(handler(core_schema))

    @model_validator(mode="before")
    @classmethod
    def _input(cls, raw: object) -> object:
        if isinstance(raw, TableStory | Semantic):
            return raw
        # 只走一条解析路径，避免新稿 L0 纠错同时要求补齐旧格式的字段。
        if isinstance(raw, dict) and isinstance(intent := raw.get("intent"), dict):
            questions = intent.get("questions")
            if isinstance(questions, list | tuple) and questions and isinstance(questions[0], dict):
                rows = questions[0].get("observations")
                if (
                    isinstance(rows, list | tuple)
                    and rows
                    and isinstance(rows[0], dict)
                    and "claim" in rows[0]
                    and "sample" not in rows[0]
                ):
                    return Semantic.model_validate(raw)
        return TableStory.model_validate(raw)


def load_module(spec: GenSpec, *, acts: int | None = None) -> StructuralScenario:
    """读取受信任的模块原件。仅用其机械容量和槽分布，绝不将原剧本交给模型。"""
    allowed = (1,) if spec.scale == ScaleTier.small else (3, 4)
    if acts is not None and (type(acts) is not int or acts not in allowed):
        raise GateError(issues.E_DIM_LIMIT, "所选幕数与规模不符", str(acts))
    if spec.scale == ScaleTier.small:
        path = _FIXTURES / "compiler_v2/postoffice.structural.json"
        return StructuralScenario.model_validate_json(path.read_bytes())
    path = _FIXTURES / "handwritten_medium/scenario.json"
    base = Scenario.model_validate_json(path.read_bytes())
    # 四幕分出独立末幕与换幕时钟。默认三幕不随 seed 或存档恢复发生变化。
    return strip_texts(four_acts(base) if acts == 4 else base)


def capacity_digest(options: tuple[Capacity, ...]) -> str:
    return content_digest(options)


def semantic_parents(
    card: LayerEnvelope[SeedCard], module: StructuralScenario, options: tuple[Capacity, ...]
) -> list[str]:
    return [card.content_hash, capacity_digest(options), content_digest(module)]


def _materials(module: StructuralScenario) -> dict[str, dict[str, list[str]]]:
    """展开摘要和结论，以便作者逐条解释普通观察，不暴露授予位置或时窗。"""
    data = module.structure.archetype_data
    definitions = {k.id: k for k in module.qualities.knowledge}
    return {
        cp.id: {
            k: definitions[k].fact_refs
            for proof in support_sets(data, cp)
            for key in sorted(proof)
            for k in definitions[key].summary_of or [key]
        }
        for cp in data.choice_points
    }


def _brief(module: StructuralScenario, options: tuple[Capacity, ...]) -> Doc:
    materials = _materials(module)
    owner = {s.id: s.act for s in module.scenes}
    last = module.structure.acts[-1].id
    return {
        "space_families": [c.family for c in options],
        "acts": [a.id for a in module.structure.acts],
        "rooms": {
            a.id: [
                next(
                    (
                        cp.id
                        for cp in module.structure.archetype_data.choice_points
                        if cp.scene == s.id
                    ),
                    None,
                )
                for s in module.scenes
                if s.act == a.id
            ]
            for a in module.structure.acts
        },
        "timeouts": {
            a.id: [
                eff.ending
                for t in a.clock.ticks
                if t.tick == a.time.ticks
                for ev in module.events
                if ev.id in t.events
                for eff in ev.effects
                if eff.type == "end_scenario"
            ]
            for a in module.structure.acts
        },
        "material_acts": {
            k.id: k.act
            for k in module.qualities.knowledge
            if any(k.id in keys for keys in materials.values())
        },
        "fact_ids": [f.id for f in module.truth.facts],
        "summary_of": {k.id: k.summary_of for k in module.qualities.knowledge if k.summary_of},
        "ending_types": {e.id: e.type for e in module.endings},
        "ending_outcomes": {e.id: e.meta.outcome for e in module.endings},
        "questions": [
            {
                "id": cp.id,
                "act": owner[cp.scene],
                "stage": cp.stage,
                "next_act": owner[cp.scene] != last,
                "count": len(cp.candidates),
                "materials": materials[cp.id],
            }
            for cp in module.structure.archetype_data.choice_points
        ],
    }


def generate_semantic(
    spec: GenSpec,
    card: LayerEnvelope[SeedCard],
    module: StructuralScenario,
    options: tuple[Capacity, ...],
    *,
    llm_client: LLMClient,
    run_id: str,
    feedback: str = "",
) -> LayerEnvelope[Semantic]:
    """S1 沿用 G1 的模型信封与预算，不新增外部 Layer。"""
    if not options or any(len(c.scenes) != len(module.structure.acts) for c in options):
        raise GateError(issues.E_DIM_LIMIT, "容量包络与创作幕数不符")
    version, prompt = load_prompt("S1", "intent", 1)
    brief = _brief(module, options)
    brief.update(seed_card=card.content, content_prefs=spec.content_prefs)
    if feedback:
        brief["feedback"] = feedback
    materials = _materials(module)
    use_tables = independent(materials)
    brief["observation_format"] = "table" if use_tables else "full"
    if use_tables:
        derived = {f for group in materials.values() for refs in group.values() for f in refs}
        brief["fact_ids"] = [f for f in brief["fact_ids"] if f not in derived]
    schema: type[TableInput] | type[Semantic] = TableInput if use_tables else Semantic
    response = llm_client.generate_structured(
        schema,
        run_id=run_id,
        layer="G1",
        tier="strong",
        system_prompt=prompt,
        user_prompt=json.dumps(
            to_jsonable_python(brief), ensure_ascii=False, separators=(",", ":")
        ),
        prompt_version=version,
    )
    # 失败的创作不写检查点，编排器按原因回喂。缓存命中时重新绑定仍执行同一套检查。
    parsed = response.parsed
    story = parsed.root if isinstance(parsed, TableInput) else parsed
    if isinstance(story, TableStory):
        prefs = spec.content_prefs
        truth, intent = story.expand(materials, [*prefs.banned_motifs, *prefs.banned_elements])
        story = Semantic(
            title=story.title,
            truth=truth,
            intent=intent,
            goals=story.goals,
            scenes=story.scenes,
            endings=story.endings,
        )
    bind_semantic(module, story, spec, card.content)
    if spec.scale == ScaleTier.medium:
        check_room_table(module, story)
    return envelope("G1", story, semantic_parents(card, module, options), response)


def check_room_table(module: StructuralScenario, semantic: Semantic) -> None:
    for a in module.structure.acts:
        expected = sum(s.act == a.id for s in module.scenes)
        if len(semantic.scenes.get(a.id, ())) != expected:
            raise GateError(issues.E_REF_MISSING, f"本幕需要逐场 {expected} 份独立布景", a.id)
    check_places([seed for rows in semantic.scenes.values() for seed in rows])


def planning_intent(module: StructuralScenario, intent: Intent) -> Intent:
    """校验成功后规范化作者数组顺序，避免数组顺序操纵布局抽样或副本 ID。"""
    by_id = {q.id: q for q in intent.questions}
    questions = []
    for cp in module.structure.archetype_data.choice_points:
        q = by_id[cp.id]
        questions.append(
            q.model_copy(
                update={
                    "candidates": tuple(sorted(q.candidates, key=lambda c: c.value)),
                    "observations": tuple(sorted(q.observations, key=lambda o: o.knowledge)),
                }
            )
        )
    return intent.model_copy(update={"questions": tuple(questions)})


def _check_consequences(q: Question, cross: bool, true_ends: set[str]) -> None:
    """仅检查受信模块可承接的语义角色。真实后果仍由联合规划后的 M2 图证明。"""
    for c in q.candidates:
        correct = c.value == q.answer
        if (c.target in true_ends) != (q.stage == "final" and correct):
            raise GateError(issues.E_CP_FINAL_NO_EFFECT, "仅终题真解应指向真结局", q.id)
        if q.stage == "final":
            if c.outcome != "end":
                raise GateError(issues.E_CP_FINAL_NO_EFFECT, "终题各候选均须给出结局", q.id)
        elif cross:
            if (c.branch == "investigate") != correct or c.outcome == "continue":
                raise GateError(issues.E_CP_CROSS_ACT, "跨幕真解继续调查，误选撤离或结束", q.id)
        elif c.outcome != ("continue" if correct else "end"):
            raise GateError(issues.E_CP_MID_NO_EFFECT, "同幕真解继续，误选给出结局", q.id)
    if cross and not any(c.branch == "retreat" for c in q.candidates):
        raise GateError(issues.E_CP_CROSS_ACT, "跨幕误选须保留独立撤离机会", q.id)


def _bind_questions(
    body: Doc, module: StructuralScenario, intent: Intent, seed: int
) -> tuple[dict[str, tuple[str, Candidate]], dict[str, str]]:
    data = body["structure"]["archetype_data"]
    questions = {q.id: q for q in intent.questions}
    required = _materials(module)
    if questions.keys() != required.keys() or len(questions) != len(intent.questions):
        raise GateError(issues.E_CP_COUNT, "须逐题且仅一次提交创作意图", *required)
    labels = {}
    true_ends = {e.id for e in module.endings if e.type == EndingType.true_end}
    scenes = {s.id: s.act for s in module.scenes}
    claims: dict[str, str] = {}
    conclusions: dict[str, list[str]] = {}
    for cp in data["choice_points"]:
        q = questions[cp["id"]]
        if len(q.candidates) != len(cp["candidates"]) or q.stage != cp["stage"]:
            raise GateError(issues.E_CP_CANDIDATES, "候选数量或阶段不符", q.id)
        if {obs.knowledge for obs in q.observations} != required[q.id].keys():
            raise GateError(issues.E_CP_UNINFERABLE, "必须解释指定的独立观察", q.id)
        _check_consequences(q, scenes[cp["scene"]] != module.structure.acts[-1].id, true_ends)
        for obs in q.observations:
            if claims.setdefault(obs.knowledge, obs.claim) != obs.claim:
                raise GateError(issues.E_FACT_CONFLICT, "同一观察跨题陈述不一致", obs.knowledge)
        # 与模型的数组顺序和正确项无关。稍后仍由 G5.5 的固定算法打乱菜单。
        ordered = sorted(q.candidates, key=lambda c: (stable_hash(seed, q.id, c.value), c.value))
        for slot, c in zip(cp["candidates"], ordered, strict=True):
            slot.update(value=c.value, is_correct=c.value == q.answer)
            labels[slot["action"]] = (q.ask, c)
            if c.value == q.answer:
                for ref in cp["infer_from"]:
                    conclusions.setdefault(ref, []).append(c.proposition)
    covered = {c.target for q in intent.questions for c in q.candidates}
    missing = [e.id for e in module.endings if e.type == EndingType.hidden and e.id not in covered]
    if missing:
        raise GateError(issues.E_DEAD_ENDING, "遗漏隐藏结局对应的候选", *missing)
    for conclusion in data["conclusions"]:
        # 多题共用同一条结论时保留所有相关语义。
        conclusion["statement"] = " ".join(dict.fromkeys(conclusions.get(conclusion["id"], ())))
    return labels, claims


def _seeds(rows: list[Doc], text: str) -> None:
    for row in rows:
        row["seed"] = text


def _ordinary(effects: list[Doc], place: str, index: int) -> str:
    """按模块中可信的实际用途生成普通槽提示，绝不复制上一部作品的行为或结果描述。"""
    notes = []
    for effect in effects:
        match effect["type"]:
            case "grant_knowledge":
                notes.append("调查" + effect["k"])
            case "move_to" | "enter_interrupt":
                notes.append("前往" + effect["scene"])
            case "advance_act":
                notes.append("转入下一幕" + effect["act"])
            case "exit_interrupt":
                notes.append("回到先前的地方")
            case "take_item" | "give_item":
                notes.append(("使用" if effect["type"] == "take_item" else "拿取") + effect["var"])
            case "end_scenario":
                notes.append("结束调查，转入" + effect["ending"])
    return "，".join(notes) or f"留意周围的细节 {index + 1}，{place}"


def _narrate(
    body: Doc, semantic: Semantic, labels: dict[str, tuple[str, Candidate]], *, named: bool
) -> None:
    notes = {k["id"]: k["note"] for k in body["qualities"]["knowledge"]}
    rooms = {act: iter(rows) for act, rows in semantic.scenes.items()}
    for i, room in enumerate(body["scenes"]):
        motifs = semantic.scenes[room["act"]]
        place = next(rooms[room["act"]]) if named else motifs[i % len(motifs)]
        _seeds(room["text"]["first_visit"], place)
        _seeds(room["text"]["revisit"], "重访，" + place)
        for j, action in enumerate(room["actions"]):
            choice = labels.get(action["id"])
            seeds = []
            for _, block in action["outcomes"]:
                if choice:
                    ask, candidate = choice
                    label = ask + " " + candidate.proposition
                    narration = candidate.consequence
                else:
                    label = narration = _ordinary(block["effects"], place, j)
                    if named and not block["effects"]:
                        label = narration = (
                            "等待，时间流逝" if action["time_cost"] else "免费查看本地布景"
                        )
                    # 观察内容只传给取得它的结果，不能提前泄露到行动标签。
                    for effect in block["effects"]:
                        if effect["type"] == "grant_knowledge":
                            narration += " " + notes[effect["k"]]
                seeds.append(label)
                _seeds(block["text"], narration)
                block["narration_seed"] = narration
            _seeds(action["label"], seeds[0] if len(set(seeds)) == 1 else "尝试调查，不预告成败")
    for act in body["structure"]["acts"]:
        act["goal_seed"] = semantic.goals[act["id"]]
    for ending in body["endings"]:
        ending_seed = semantic.endings[ending["id"]]
        if ending["type"] == EndingType.survive:
            ending_seed += " " + semantic.intent.retreat
        _seeds(ending["text"], ending_seed)
    for event in body["events"]:
        note = _ordinary(event["effects"], "", 0) if event["effects"] else "时间流逝，环境异象加深"
        event["narration_seed"] = note
        _seeds(event["text"], note)
    for overlay in body["overlays"]:
        overlay["narration_seed"] = "已见过的细节发生细微变化"


def bind_semantic(
    module: StructuralScenario, semantic: Semantic, spec: GenSpec, card: SeedCard
) -> StructuralScenario:
    """只重写语义槽。供证、条件、候选后果、入口与时窗交给 B 重新求解。"""
    named = any("｜" in s for rows in semantic.scenes.values() for s in rows)
    if named:
        check_room_table(module, semantic)
    _validate_truth(semantic.truth, spec)
    if module.codex_entries and not semantic.truth.agenda.strip():
        raise GateError(issues.E_SEED_EMPTY, "truth.agenda 将用作档案叙事种子，须写明异常的目的")
    acts = {a.id for a in module.structure.acts}
    if (
        semantic.goals.keys() != acts
        or semantic.scenes.keys() != acts
        or semantic.endings.keys() != {e.id for e in module.endings}
    ):
        raise GateError(issues.E_REF_MISSING, "目标、素材和结局须逐槽覆盖")
    facts = {f.id: f.statement for f in semantic.truth.facts if f.statement.strip()}
    missing = [f.id for f in module.truth.facts if f.id not in facts]
    if missing:
        raise GateError(issues.E_REF_MISSING, "事实槽缺少完整陈述", *missing)
    body = module.model_dump(mode="json", by_alias=True)
    body["meta"].update(
        title=semantic.title,
        seed=spec.seed,
        difficulty=spec.difficulty,
        world_anchors=spec.world_anchors,
        genre_shell=card.genre_shell,
        style_profile="v1.0",
    )
    body["truth"] = semantic.truth
    labels, claims = _bind_questions(body, module, semantic.intent, spec.seed)
    qualities = body["qualities"]
    for k in qualities["knowledge"]:
        k["note"] = claims.get(k["id"]) or " ".join(facts[f] for f in k["fact_refs"])
    for flag in qualities["flags"]:
        flag["note"] = "已经作答"
    for progress in qualities["progress"]:
        progress["note"] = "已查验现场"
    # 旧版无房名的题表把钥匙与精神侵蚀约定为通用称谓。只处理相应绑定，
    # 不再凭道具总数把其他库存叫作钥匙，或把其他角色态度写成精神代价。
    keys = {h.grants_item for h in module.structure.entry_hooks if h.requires_tag == "TG_key"}
    for item in qualities["items"]:
        if not named and not item["exportable"] and item["id"] in keys:
            item["name"] = "备用钥匙"
        item["note"] = item["name"]
    for tier in qualities["tiered"]:
        if not named and tier["meta_binding"] == "erosion" and tier["cost_class"] == "CC_mind":
            tier["note"] = "记忆逐渐模糊"
        else:
            tier["note"] = "、".join(t["name"] for t in tier["tiers"])
    for codex in body["codex_entries"]:
        codex.update(seed=semantic.truth.agenda, world_anchors=spec.world_anchors)
    _narrate(body, semantic, labels, named=named)
    bound = StructuralScenario.model_validate(body)
    proofs = validate_intent(semantic.intent, bound)
    prefs = spec.content_prefs
    check_criteria(semantic.intent, bound, proofs, [*prefs.banned_motifs, *prefs.banned_elements])
    return bound
