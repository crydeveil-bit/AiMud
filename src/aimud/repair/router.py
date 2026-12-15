"""只提出补丁或回退请求，重验与重跑由 M10 统一负责。"""

import json
import re
from collections import Counter
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, GetJsonSchemaHandler
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema

from aimud.compiler.choice_targets import ChoiceTargets
from aimud.compiler.preflight import bounds, possible
from aimud.contracts import issues as codes
from aimud.contracts.analysis import Analysis
from aimud.contracts.constants import ContractModel
from aimud.contracts.effects import EndScenario, EnterInterrupt, ExitInterrupt, MoveTo
from aimud.contracts.enums import EndingType
from aimud.contracts.ids import SceneId, local_scene_slug
from aimud.contracts.issues import Issue
from aimud.contracts.llm import LLMClient
from aimud.contracts.patch import PatchSet, RepairDirective, SetJournal, SetTextSlot
from aimud.contracts.pipeline import BlindInferenceSummary, Layer, SceneContract, StructuralScenario
from aimud.contracts.scenario import Scenario
from aimud.llm import load_prompt
from aimud.repair.deterministic import deterministic_fix
from aimud.repair.diagnostics import TextFocus, gap_only, text_focus, text_target
from aimud.repair.menu_conflict import Slot
from aimud.repair.patcher import PatchScopeError, validate_patch_scope
from aimud.text_gates.code_gates import FORBIDDEN_TERMS
from aimud.text_gates.dispatch import CallSite, at_call

type Target = StructuralScenario | Scenario
_DIAGNOSE = {codes.E_NO_MENU_PLAN, codes.M_BLIND_INFERENCE_FAIL}
_TEXT = {
    *_DIAGNOSE,
    codes.E_TEXT_LENGTH,
    codes.E_STYLE_FORBIDDEN,
    codes.E_SPOILER_TERM,
    codes.E_CP_ASYMMETRIC,
    codes.E_INTERACTABLE_UNCOVERED,
    codes.E_TEXT_EMPTY,
    codes.E_DRAFT_TEXT,
    codes.E_TEXT_CHARS,
    codes.E_RENDER_INCOMPLETE,
    codes.M_OPTION_LEAK,
    codes.M_UNDECLARED_INTERACTABLE,
    codes.M_SEMANTIC_SPOILER,
    codes.metric_code("turn_chars_p95", True),
}
_TRUTH = {codes.E_TIMELINE_CYCLE, codes.E_FACT_CONFLICT}
_MACRO = {
    codes.E_CLOCK_KEYS,
    codes.E_CLOCK_END_UNBOUND,
    codes.E_STATE_BUDGET,
    codes.E_EDGE_BUDGET,
    codes.E_NO_SAFE_ENDING,
    codes.E_TRUE_END_UNREACHABLE,
    codes.E_DEAD_ENDING,
    codes.E_ENDING_META,
    codes.E_CONCLUSION_CYCLE,
    codes.E_CP_COUNT,
    codes.E_SUMMARY_DEF,
    codes.E_SUMMARY_UNDELIVERED,
    codes.E_HOOK_DEF,
    codes.E_HOOK_NO_WITNESS,
    codes.metric_code("clock_pressure", True),
    codes.metric_code("option_density", True),
}
_CROSS = {
    codes.E_REDUNDANCY,
    codes.E_REDUNDANCY_FINAL,
    codes.E_CP_CROSS_ACT,
    codes.E_DEAD_SCENE,
    codes.E_CP_FINAL_NO_EFFECT,
    codes.E_CP_MID_NO_EFFECT,
    codes.E_CP_FINAL_BYPASS,
    codes.E_CP_UNINFERABLE,
    *_DIAGNOSE,
}


def safe_issue_refs(issue: Issue) -> list[str]:
    """只向重试传递编号、完整文本位路径及变体序号，不回传自由文本。"""
    return [
        ref
        for ref in issue.refs
        if re.fullmatch(r"[A-Z]{2}_[a-z0-9_]{1,64}(?:/[a-z_]{1,20}){0,3}|[0-9]{1,6}", ref)
    ]


def _affected(target: Target, issues: Sequence[Issue]) -> list[str]:
    owners = {s.id: s.id for s in target.scenes}
    owners.update({a.id: s.id for s in target.scenes for a in s.actions})
    owners.update({o.id: o.scene for o in target.overlays})
    owners.update({cp.id: cp.scene for cp in target.structure.archetype_data.choice_points})
    for item in (
        *target.events,
        *target.qualities.knowledge,
        *target.qualities.progress,
        *target.qualities.flags,
    ):
        if slug := local_scene_slug(item.id):
            owners[item.id] = "SC_" + slug
    found = set()
    for issue in issues:
        for ref in issue.refs:
            key = ref.partition("/")[0]
            if key in owners:
                found.add(owners[key])
        if issue.trace and issue.trace[-1].action in owners:
            found.add(owners[issue.trace[-1].action])
    return [s.id for s in target.scenes if s.id in found]


def _local_target(
    target: StructuralScenario, scope: str, contract: SceneContract | None
) -> dict[str, object]:
    """结构修复只交付单场、局部资源、该场读取的全局定义及对应合同。"""
    scene = next(s for s in target.scenes if s.id == scope)
    slug = scope.removeprefix("SC_")
    events = [e for e in target.events if local_scene_slug(e.id) == slug]
    overlays = [o for o in target.overlays if o.scene == scope]
    points = [cp for cp in target.structure.archetype_data.choice_points if cp.scene == scope]
    source = [scene, *events, *overlays, *points]
    if contract:
        source.append(contract)
    refs = {
        ref
        for obj in source
        for ref in re.findall(r'"([A-Z]{2}_[a-z0-9_]+)"', obj.model_dump_json(by_alias=True))
    }
    return {
        "scenes": [scene.model_dump(mode="json", by_alias=True)],
        "events": [e.model_dump(mode="json", by_alias=True) for e in events],
        "overlays": [o.model_dump(mode="json", by_alias=True) for o in overlays],
        "choice_points": [cp.model_dump(mode="json", by_alias=True) for cp in points],
        "qualities": {
            kind: [row for row in rows if local_scene_slug(row["id"]) == slug or row["id"] in refs]
            for kind, rows in target.qualities.model_dump(mode="json", by_alias=True).items()
        },
    }


class _SlotOp(SetTextSlot):
    op: Literal["set_text_slot"] = Field(...)


class _JournalOp(SetJournal):
    op: Literal["set_journal"] = Field(...)


class _TextWire(ContractModel):
    """联合解析先读取判别字段，单个操作的 op 默认值在此不可用。"""

    scope: SceneId | Literal["global"]
    mode: Literal["text_only"]
    ops: list[Annotated[_SlotOp | _JournalOp, Field(discriminator="op")]] = Field(min_length=1)


class _TextProposal(PatchSet):
    """T 仅下发文本 schema。仍按完整 PatchSet 解析，越权提案统一交作用域门禁拒绝。"""

    @classmethod
    def __get_pydantic_json_schema__(
        cls, core_schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        return handler(_TextWire.__pydantic_core_schema__)


def _compact_terms(target: dict[str, Any]) -> dict[str, Any]:
    """仅在送模副本中复用完全相同的逐槽禁词表。小包保持就地可读。"""
    rows = target["slots"]
    counts = Counter(tuple(row["forbidden_terms"]) for row in rows)
    repeated = [terms for terms, n in counts.items() if n > 1 and terms]
    if not repeated:
        return target
    names = {terms: f"g{i}" for i, terms in enumerate(repeated, 1)}
    compact = dict(target, forbidden_groups={name: terms for terms, name in names.items()})
    slots = []
    for row in rows:
        if group := names.get(tuple(row["forbidden_terms"])):
            row = dict(row, forbidden_group=group)
            del row["forbidden_terms"]
        slots.append(row)
    compact["slots"] = slots

    def size(doc: dict[str, Any]) -> int:
        return len(json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    return compact if size(target) - size(compact) >= 1024 else target


def _ask(
    target: Target,
    issues: Sequence[Issue],
    scope: str,
    mode: Literal["structural", "text_only"],
    llm_client: LLMClient,
    run_id: str,
    *,
    feedback: str = "",
    content_prefs: Sequence[str] = (),
    analysis: Analysis | None = None,
    contracts: Sequence[SceneContract] = (),
    focus: TextFocus | None = None,
) -> PatchSet:
    payload: dict[str, object] = {
        "scope": scope,
        "mode": mode,
        "issues": [
            {"code": i.code, "layer": i.layer, "severity": i.severity, "refs": safe_issue_refs(i)}
            for i in issues
        ],
    }
    if feedback:
        payload["feedback"] = feedback
    writable: set[Slot] = set()
    if mode == "structural":
        assert isinstance(target, StructuralScenario)
        version, prompt = load_prompt("M8", "structural", 1)
        contract = next((c for c in contracts if c.scene == scope), None)
        payload["target"] = _local_target(target, scope, contract)
        if contract:
            payload["contract"] = contract.model_dump(mode="json", by_alias=True)
    else:
        assert isinstance(target, Scenario) and focus is not None
        version, prompt = load_prompt("M8", "patch", 2)
        view, writable = text_target(target, analysis, contracts, focus, content_prefs)
        if not writable or writable != focus.slots.union(focus.linked):
            raise PatchScopeError("写入未授权或重复文本位")
        if any(i.code == codes.M_BLIND_INFERENCE_FAIL for i in issues) and any(
            s.endswith("/journal") for s, _ in writable
        ):
            view = _compact_terms(view)
        payload["target"] = view
        payload["diagnostics"] = focus.diagnostics
        # 把每轮共用的写作规范置于可变的场景、错误和原文之前，便于供应商复用前缀。
        prefix: dict[str, object] = {
            "style_guide": (
                Path(__file__).resolve().parents[3] / "docs/design/style-guide.md"
            ).read_text(encoding="utf-8"),
            "forbidden_terms": FORBIDDEN_TERMS,
        }
        if content_prefs:
            prefix["content_prefs"] = list(content_prefs)
        payload = prefix | payload
    with at_call(CallSite(scope)):
        patch = llm_client.generate_structured(
            _TextProposal if mode == "text_only" else PatchSet,
            run_id=run_id,
            layer="G7" if mode == "text_only" else "G5.5",
            tier="mid",
            system_prompt=prompt,
            user_prompt=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            prompt_version=version,
        ).parsed
    if patch.mode != mode or patch.scope != scope:
        raise PatchScopeError(codes.E_PATCH_SCOPE)
    validate_patch_scope(target, patch)
    if mode == "text_only":
        assert focus is not None and isinstance(target, Scenario)
        original = {k.id: k.journal for k in target.qualities.knowledge}
        journals = {
            op.knowledge
            for op in patch.ops
            if isinstance(op, SetJournal) and original[op.knowledge] != op.journal
        }
        for op in patch.ops:
            assert isinstance(op, SetJournal | SetTextSlot)
            key = (
                (op.knowledge + "/journal", 0)
                if isinstance(op, SetJournal)
                else (op.slot, op.variant_index)
            )
            if key not in writable or (
                key in focus.linked and focus.linked[key].isdisjoint(journals)
            ):
                raise PatchScopeError("写入未授权或重复文本位")
            writable.remove(key)
    return patch


def _gated_retreats(target: StructuralScenario, issues: Sequence[Issue]) -> list[str]:
    """仅当 M2 已证实移动会陷入结构死局，且所有普通生还出口都依赖中段题时重做出口。"""
    if len(target.structure.acts) != 1:
        return []
    points = target.structure.archetype_data.choice_points
    candidates = {c.action for cp in points for c in cp.candidates}
    mid = {cp.consume_flag: (0, 0) for cp in points if cp.stage == "mid"}
    survive = {e.id for e in target.endings if e.type == EndingType.survive}
    if not mid or not survive:
        return []
    domain = bounds(target.structure.acts[0].time.ticks - 1, target.qualities) | mid
    exits: set[str] = set()
    moves: set[str] = set()
    for scene in target.scenes:
        for action in scene.actions:
            if action.id in candidates:
                continue
            effects = [e for _, block in action.outcomes for e in block.effects]
            if action.check is None and any(
                isinstance(e, MoveTo | EnterInterrupt | ExitInterrupt) for e in effects
            ):
                moves.add(action.id)
            if not any(isinstance(e, EndScenario) and e.ending in survive for e in effects):
                continue
            if (
                possible(domain, action.visible_when, action.enabled_when, scene=scene.id)
                is not False
            ):
                return []  # 至少有一条替代路线，或无法证明中段消费是必要条件。
            exits.add(scene.id)
    if not all(moves.intersection(i.refs) for i in issues):
        return []
    return [s.id for s in target.scenes if s.id in exits]


def _labels_only(
    target: Target, issues: Sequence[Issue], summaries: Sequence[BlindInferenceSummary]
) -> bool:
    """仅候选泄露，含同题有笔记组已显著、只差组间差距而伴报推理失败的情形。"""
    if not all(i.code in {codes.M_OPTION_LEAK, codes.M_BLIND_INFERENCE_FAIL} for i in issues):
        return False
    leaks = {i.refs[0] for i in issues if i.code == codes.M_OPTION_LEAK and i.refs}
    sizes = {cp.id: len(cp.candidates) for cp in target.structure.archetype_data.choice_points}
    for issue in issues:
        if issue.code != codes.M_BLIND_INFERENCE_FAIL:
            continue
        if not issue.refs or issue.refs[0] not in leaks:
            return False
        cp = issue.refs[0]
        rows = [s for s in summaries if s.choice_point_id == cp]
        if len(rows) != 1 or not gap_only(rows[0], sizes.get(cp, 0)):
            return False
    return True


def decide_repair(
    target: Target,
    issues: Sequence[Issue],
    *,
    llm_client: LLMClient,
    run_id: str,
    retries_in_stage: int,
    feedback: str = "",
    content_prefs: Sequence[str] = (),
    analysis: Analysis | None = None,
    contracts: Sequence[SceneContract] = (),
    overlay_variants: Collection[tuple[str, str]] = (),
    allow_rerender: bool = False,
    turn_feedback: Sequence[dict[str, object]] = (),
    blind_summaries: Sequence[BlindInferenceSummary] = (),
    choice_targets: ChoiceTargets | None = None,
    criteria: dict[str, list[str]] | None = None,
    evidence: dict[str, list[dict[str, str]]] | None = None,
) -> RepairDirective:
    if not issues or retries_in_stage < 0:
        raise ValueError("修复需要非空问题列表和非负轮次")
    kinds = {i.code for i in issues}
    reason = ", ".join(sorted(kinds))
    scenes = _affected(target, issues)

    def rollback(level: Literal["L2", "L3", "L4"], owner: Layer | None = None) -> RepairDirective:
        if _labels_only(target, issues, blind_summaries):
            # T 退回最后已发布的 G7，交编排器保留失败检查点，不重做题组或结构。
            return RepairDirective(
                level="T",
                action="rollback",
                reason=reason,
                affected_scenes=scenes,
                target_layer="G7",
            )
        return RepairDirective(
            level=level,
            action="rollback",
            reason=reason,
            affected_scenes=scenes,
            target_layer=owner or ("G3" if level == "L2" else "G2" if level == "L3" else "G1"),
        )

    if retries_in_stage >= 3 or kinds & _TRUTH:
        if kinds <= _TEXT and kinds & (_DIAGNOSE | {codes.M_OPTION_LEAK}):
            return rollback("L2")
        if allow_rerender and kinds <= _TEXT and isinstance(target, Scenario):
            return rollback("L2", "G6")
        return rollback("L4")
    if kinds <= _TEXT and isinstance(target, Scenario):
        focus = text_focus(
            target, issues, analysis, turn_feedback, blind_summaries, contracts, choice_targets
        )
        if focus is None:
            return rollback("L2")
        focus.criteria = criteria or {}
        focus.evidence = evidence or {}
        scope = (
            scenes[0]
            if not focus.joint
            and len(scenes) == 1
            and all(_affected(target, [i]) == scenes for i in issues)
            else "global"
        )
        patch = _ask(
            target,
            issues,
            scope,
            "text_only",
            llm_client,
            run_id,
            feedback=feedback,
            content_prefs=content_prefs,
            analysis=analysis,
            contracts=contracts,
            focus=focus,
        )
        return RepairDirective(
            level="T", action="llm_patch", reason=reason, affected_scenes=scenes, patch_set=patch
        )
    if kinds & _MACRO:
        return rollback("L3")
    if kinds == {codes.E_CP_GATED}:
        # 改候选门槛即可解除跨场景的变相门控，保留供证行为和其他场景。
        owners = {cp.id: cp.scene for cp in target.structure.archetype_data.choice_points}
        if all(i.refs and i.refs[0] in owners for i in issues):
            scenes = list(dict.fromkeys(owners[i.refs[0]] for i in issues))
            return rollback("L2", "G4")
    if (
        kinds == {codes.E_DOOM_UNCONTROLLED}
        and isinstance(target, StructuralScenario)
        and (retreats := _gated_retreats(target, issues))
    ):
        scenes = retreats
        return rollback("L2", "G4")
    if len(scenes) == 1 and kinds <= {codes.E_CP_MID_NO_EFFECT, codes.E_CP_FINAL_NO_EFFECT}:
        return rollback("L2", "G4")
    if kinds == {codes.E_TEXT_DEAD_VARIANT}:
        overlays = {o.id for o in target.overlays}
        local = [
            i
            for i in issues
            if not i.refs or (i.refs[0] not in overlays and tuple(i.refs) not in overlay_variants)
        ]
        if not local:
            return rollback("L2", "G5")
        if any(not _affected(target, [issue]) for issue in local):
            return rollback("L3")
        scenes = _affected(target, local)
        return rollback("L2", "G4")
    if isinstance(target, Scenario):
        return rollback("L2" if scenes else "L3")
    if kinds & _CROSS or len(scenes) > 1:
        return rollback("L2")
    if not feedback and (fixed := deterministic_fix(target, issues)):
        validate_patch_scope(target, fixed)
        return RepairDirective(
            level="L1",
            action="deterministic_patch",
            reason=reason,
            affected_scenes=scenes,
            patch_set=fixed,
        )
    if not scenes:
        return rollback("L3")
    patch = _ask(
        target,
        issues,
        scenes[0],
        "structural",
        llm_client,
        run_id,
        feedback=feedback,
        contracts=contracts,
    )
    return RepairDirective(
        level="L1", action="llm_patch", reason=reason, affected_scenes=scenes, patch_set=patch
    )
