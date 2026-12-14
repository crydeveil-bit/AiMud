"""G0–G7 编排。所有回退都显式作废下游索引，已落盘的产物可供审计。"""

import logging
import re
from collections.abc import Callable, Collection
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any

from pydantic import BaseModel, ValidationError

from aimud.archetypes import get_plugin
from aimud.compiler import (
    GateError,
    generate_g3,
    generate_macro,
    generate_overlay,
    generate_scene,
    generate_truth,
    merge_structural,
    render_jobs,
    render_part,
)
from aimud.compiler.common import envelope
from aimud.compiler.g4_scene import validate_expansion
from aimud.compiler.g6_render import RenderJob
from aimud.compiler.preflight import check_sources
from aimud.contracts import issues as codes
from aimud.contracts.analysis import Analysis
from aimud.contracts.config import MEDIUM_SCALE, SMALL_SCALE, release_metrics_config
from aimud.contracts.constants import CONTRACTS_VERSION, ContractModel
from aimud.contracts.enums import ScaleTier, Severity
from aimud.contracts.freeze import ScenarioLoadError, freeze
from aimud.contracts.issues import Issue
from aimud.contracts.llm import BudgetLimitExceeded, LLMClient
from aimud.contracts.meta import RULES_VERSION, Catalog
from aimud.contracts.patch import RepairDirective
from aimud.contracts.pipeline import (
    BlindInferenceSummary,
    BlindInferenceTrial,
    CriticReport,
    DraftQualities,
    G3Artifact,
    GenSpec,
    LayerEnvelope,
    MacroPlan,
    OverlayArtifact,
    SceneExpansion,
    SeedCard,
    StructuralScenario,
    TextRenderBundle,
    assemble_scenario,
    content_digest,
    extract_text_bundle,
    materialize_structural_preview,
)
from aimud.contracts.play import project_for_play
from aimud.contracts.scenario import Provenance, Scenario
from aimud.contracts.state import build_index
from aimud.contracts.truth import Truth
from aimud.critic import review_with_stats
from aimud.llm import DefaultLLMClient, StructuredOutputError
from aimud.orchestrator.checkpoints import Checkpoints, atomic_write, run_directory
from aimud.orchestrator.meter import Meter
from aimud.orchestrator.result import CompileResult, Status
from aimud.repair import PatchScopeError, apply_patch_set, decide_repair
from aimud.repair.router import safe_issue_refs
from aimud.seeder import SeedExhaustedError, sample_seed_card, structural_fingerprint
from aimud.sim import check
from aimud.text_gates import run_blind_inference, run_model_gates, run_text_code_gates
from aimud.validator import validate
from aimud.validator.menu_plan import check_menu_plan
from aimud.validator.text_checks import text_checks


class Review(ContractModel):
    critic: CriticReport | None = None
    dropped_issues: int
    trials: tuple[BlindInferenceTrial, ...]
    summaries: tuple[BlindInferenceSummary, ...]
    issues: list[Issue]


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _errors(items: list[Issue]) -> list[Issue]:
    seen: set[tuple[str, tuple[str, ...]]] = set()
    result = []
    for issue in items:
        key = issue.code, tuple(issue.refs)
        if issue.severity == Severity.error and key not in seen:
            result.append(issue)
            seen.add(key)
    return result


_PRESSURE = codes.metric_code("clock_pressure", True)
_DENSITY = codes.metric_code("option_density", True)
_SCENE_HINTS = {
    _DENSITY: "可选非展示项中位数须为 3–7。过密时增加场景、减少常驻项，过稀时减少门槛。",
    codes.E_DEAD_EVENT: "检查变量写入和跨档方向标签，终止后不再触发监听消费标记的事件。",
    codes.E_DEAD_ENDING: "确保每个结局有可达的交付动作或事件，真结局交给终局正确候选。",
    codes.E_NO_MENU_PLAN: "相同可见历史须有同一安全菜单位置，或用可见叙事区分不同路线。",
    codes.M_BLIND_INFERENCE_FAIL: "笔记须足以推理候选差异，仅看选项不能猜中答案。",
    codes.E_TEXT_DEAD_VARIANT: "删除或调整永远无法命中的条件项，给后续项及默认项留出可达状态。",
    codes.E_CP_GATED: "移除候选对证据或伴随授证写入变量的门控。仅本题候选可将本题消费标记置真。",
    codes.E_DOOM_UNCONTROLLED: "普通 survive 出口只用时钟放行，移除中段消费或远程前置。",
    codes.E_EVENT_AT_INIT: "首幕条件事件须在所有入口初态为假，增加实际行动后才满足的条件。",
    codes.E_CP_MID_NO_EFFECT: "中段题正误分支须改变可达场景或触发不同事件，仅消费标记无效。",
    codes.E_CP_FINAL_NO_EFFECT: "终局题须在可推理状态下仅正确项能通往真结局。",
    codes.E_CP_CROSS_ACT: "中段题正误分支须通向不同且非空的后幕安全场景集合。",
    codes.E_CP_UNINFERABLE: "保证证据齐备时所有候选同时可用，禁止用知识限制候选。",
    codes.E_STATE_BUDGET: "减少局部计数器、标记和 once，幂等调查使用 repeatable。",
    codes.E_EDGE_BUDGET: "减少无用分支、局部变量和 once，幂等调查使用 repeatable。",
    _PRESSURE: "按真结局耗时调节中段消费标记与时钟门槛，目标 50%–70%，保留无检定安全路线。",
}


def _scene_hint(issue: Issue) -> str:
    hint = _SCENE_HINTS.get(issue.code)
    if not hint:
        return ""
    if issue.code in {_PRESSURE, _DENSITY}:
        match = re.match(
            r"指标 (?:clock_pressure|option_density) = (\d{1,10}(?:/\d{1,10})?)，", issue.message
        )
        if match:
            hint = f"上轮为 {match[1]}。" + hint
    return f"{issue.code} {hint}"


def _safe_refs(issue: Issue) -> str:
    return " ".join(safe_issue_refs(issue)[:8])


def _repair_feedback(exc: PatchScopeError | ValidationError | StructuredOutputError) -> str:
    # 补丁异常可能包含模型自造的字段、路径和原始值，不能直接回传。
    if isinstance(exc, PatchScopeError):
        if str(exc).startswith(f"{codes.E_PATCH_SCOPE} 场景合同 "):
            return f"{codes.E_PATCH_SCOPE} 场景合同 {codes.issue_code_for(str(exc).split()[-1])}"
        for reason in (
            "补丁没有改变目标",
            "非法文本位",
            "结果不存在",
            "缺少可重写的笔记",
            "目标不存在",
            "目标不属于作用域",
            "无此字段",
            "找不到指定列表元素",
            "不能覆盖定义或更改归属",
            "文本变体不存在",
            "引用不存在",
            "引用他场局部变量",
            "新增 ID 冲突或位置错误",
            "纯文本修复混入结构操作",
        ):
            if str(exc).startswith(f"{codes.E_PATCH_SCOPE} {reason}"):
                return f"{codes.E_PATCH_SCOPE} {reason}，请按 target 中的实际定义修正。"
        return f"{codes.E_PATCH_SCOPE} 请核对 scope、mode、目标 ID、字段路径及局部归属。"
    if isinstance(exc, StructuredOutputError):
        return f"{codes.E_SCHEMA} 上次补丁不符合 PatchSet，请核对 ops 的类型及必填字段。"
    error = exc.errors(include_url=False, include_input=False, include_context=False)[0]
    code = codes.issue_code_for(error["type"])
    return f"{code} 应用补丁后剧本校验失败，请检查修改后的字段类型及关联约束。"


class _Run:
    def __init__(
        self, spec: GenSpec, catalog: Catalog, client: LLMClient, run_id: str, store: Checkpoints
    ):
        self.started = perf_counter()
        self.spec = spec
        prefs = spec.content_prefs
        self.content_prefs = (*prefs.banned_motifs, *prefs.banned_elements)
        self.catalog = catalog
        self.run_id = run_id
        self.store = store
        self.state = store.state
        self.meter = Meter(client, run_id, store)
        self.overlay_variants: set[tuple[str, str]] = set()
        self.stage = "G0"
        self.scale = SMALL_SCALE if spec.scale == ScaleTier.small else MEDIUM_SCALE
        self.metrics = release_metrics_config(spec.scale, spec.difficulty, RULES_VERSION)
        self.card: SeedCard | None = None
        self.fingerprint: str | None = None
        self.elapsed = self.state.elapsed

    @property
    def retries(self) -> int:
        return self.state.l0 + self.state.prior_retries + sum(self.state.retries.values())

    def _feedback(self, key: str) -> str:
        parts = [self.state.scene_feedback.get(key, "")]
        if "/" in key:
            parts.append(self.state.scene_feedback.get(key.partition("/")[0], ""))
        if self.state.feedback_target == key:
            parts.append(self.state.feedback)
        return "\n".join(dict.fromkeys(filter(None, parts)))

    def _retry(self, key: str, reason: str, *, target: str = "") -> None:
        n = self.state.retries.get(key, 0)
        if n >= 3:
            raise GateError(codes.E_SCHEMA, f"{key} 回退次数已耗尽：{reason}")
        self.state.retries[key] = n + 1
        if target:
            self.state.feedback_target = target
            self.state.feedback = reason
        # 回滚与全局渲染重试由 invalidate 一并持久化。
        if not target or key == target:
            self.store.flush()

    def _get[T: BaseModel](
        self,
        key: str,
        schema: type[T],
        parents: list[str],
        make: Callable[[], LayerEnvelope[T]],
        context: str | None = None,
    ) -> LayerEnvelope[T]:
        self.stage = key.partition("/")[0]
        previous = self.store.load(key, schema, parents, context=context)
        if previous is not None:
            return previous
        while True:
            try:
                result = make()
                if result.parents != parents or result.layer != self.stage:
                    raise ValueError(codes.E_HASH_MISMATCH)
                if self.state.feedback_target == key:
                    self.state.feedback = self.state.feedback_target = ""
                self.state.scene_feedback.pop(key, None)
                return self.store.save(key, result, context)
            except GateError as exc:
                if self.state.retries.get(key, 0) >= 3:
                    raise
                code = codes.issue_code_for(exc.code)
                logging.getLogger(__name__).warning("%s %s", self.stage, code)
                issue = exc.issues[0]
                reason = f"{code} {issue.message} {_safe_refs(issue)}".strip()
                self._retry(key, reason, target=key)

    def _generate(
        self, card: LayerEnvelope[SeedCard]
    ) -> tuple[LayerEnvelope[G3Artifact], LayerEnvelope[StructuralScenario]]:
        s = self.spec

        def options(key: str) -> dict[str, Any]:
            return dict(llm_client=self.meter, run_id=self.run_id, feedback=self._feedback(key))

        truth = self._get(
            "G1", Truth, [card.content_hash], lambda: generate_truth(s, card, **options("G1"))
        )
        macro = self._get(
            "G2",
            MacroPlan,
            [card.content_hash, truth.content_hash],
            lambda: generate_macro(s, card, truth, self.catalog, self.scale, **options("G2")),
        )
        self.macro = macro.content
        g3 = self._get(
            "G3",
            G3Artifact,
            [card.content_hash, truth.content_hash, macro.content_hash],
            lambda: generate_g3(s, card, truth, macro, self.scale, **options("G3")),
        )
        parts = []
        for contract in g3.content.contracts:
            scene = contract.scene

            def make_scene(scene: str = scene) -> LayerEnvelope[SceneExpansion]:
                return generate_scene(scene, truth, macro, g3, **options(f"G4/{scene}"))

            part = self._get(
                f"G4/{scene}",
                SceneExpansion,
                [truth.content_hash, macro.content_hash, g3.content_hash],
                make_scene,
                content_digest([truth.content_hash, macro.content_hash, contract]),
            )
            parts.append(part)
        # G2 成功后仍保留跨层提示，直到所有场景（含断点续跑）完成。
        self.state.scene_feedback.pop("G4", None)
        hashes = [x.content_hash for x in parts]
        overlay = self._get(
            "G5",
            OverlayArtifact,
            [macro.content_hash, g3.content_hash, *hashes],
            lambda: generate_overlay(macro, g3, parts, **options("G5")),
        )
        # G5 的条件标签插在 G4 默认项之前，也可能遮蔽该默认项。
        patched: dict[str, int] = {}
        for patch in overlay.content.label_variants:
            patched[patch.action] = patched.get(patch.action, 0) + len(patch.variants)
        self.overlay_variants = {
            (f"{action.id}/label", str(i))
            for part in parts
            for action in part.content.actions
            if action.id in patched
            for i in range(len(action.label) - 1, len(action.label) + patched[action.id])
        }
        parents = [
            card.content_hash,
            truth.content_hash,
            macro.content_hash,
            g3.content_hash,
            *hashes,
            overlay.content_hash,
        ]
        draft = self._get(
            "G5.5",
            StructuralScenario,
            parents,
            lambda: merge_structural(s, card, truth, macro, g3, parts, overlay),
        )
        return g3, draft

    def _gates(
        self, sc: Scenario, graph: G3Artifact, full: bool
    ) -> tuple[Analysis | None, list[Issue]]:
        report, analysis = validate(
            sc, self.scale, self.metrics, get_plugin(sc.meta.archetype, self.scale), self.catalog
        )
        problems = list(report.issues)
        if analysis is not None and not full:
            problems.extend(
                issue
                for issue in text_checks(sc, build_index(sc), analysis)
                if issue.code == codes.E_TEXT_DEAD_VARIANT
            )
        if analysis is not None and full:
            idx = build_index(sc)
            problems.extend(
                run_text_code_gates(
                    sc,
                    idx,
                    analysis,
                    contracts=graph.contracts,
                    content_prefs=self.spec.content_prefs,
                )
            )
            problems.extend(check_menu_plan(sc, idx, analysis))
        # M3 正式汇总器独立执行 M2；结构态暂不产生 release_eligible。
        release = check(sc, catalog=self.catalog, full_text=full)
        problems.extend(release.issues)
        errors = _errors(problems)
        if not errors and (
            analysis is None or (full and dict(release.stats).get("release_eligible") != 1)
        ):
            raise GateError(codes.E_METRIC_MISSING, "缺少完整的状态图或发行判决")
        return analysis, errors

    def _rollback(self, directive: RepairDirective, errors: list[Issue]) -> None:
        level = directive.level
        if self.state.retries.get(level, 0) >= 3:
            raise GateError.from_issues(errors)
        hints = list(dict.fromkeys(h for i in errors if (h := _scene_hint(i))))
        metrics = {codes.metric_code(t.name, t.kind == "hard") for t in self.metrics.thresholds}
        details = [
            f"{i.code} {_safe_refs(i)}".strip()
            for i in errors[:12]
            if i.code in codes.ALL_CODES or i.code in metrics
        ]
        self._retry(
            level,
            "\n".join([*hints, *details]) or codes.E_SCHEMA,
            target=directive.target_layer or "",
        )
        affected = set(directive.affected_scenes)
        self.state.scene_feedback.clear()
        rerender = directive.target_layer == "G6"
        remove = ["G6", "G7"] if rerender else ["G5", "G5.5", "G6", "G7"]
        if rerender:
            # 笔记始终归 G6/global，即便其知识 ID 带有场景前缀。
            if any(
                issue.refs
                and (
                    issue.refs[0].startswith(("KN_", "CX_", "AT_", "ED_"))
                    or (issue.refs[0].startswith("EV_") and "__" not in issue.refs[0])
                )
                for issue in errors
            ):
                affected.add("global")
            if any(
                not i.refs or i.code == codes.metric_code("turn_chars_p95", True) for i in errors
            ):
                affected.clear()
            self.state.scene_feedback["G6"] = self.state.feedback
            self.state.feedback = self.state.feedback_target = ""
        elif directive.target_layer == "G4":
            self.state.scene_feedback = {f"G4/{scene}": self.state.feedback for scene in affected}
            self.state.feedback = self.state.feedback_target = ""
        elif directive.target_layer != "G5":
            remove.append("G3")
            if hints:
                self.state.scene_feedback["G4"] = "\n".join(hints)
        if level in ("L3", "L4"):
            remove.append("G2")
        if level == "L4":
            remove.append("G1")
        # 盲测同时依赖候选和全局笔记。菜单歧义也需要渲染层保留可见差异。
        render_hints = [
            _scene_hint(i)
            for i in errors
            if i.code in {codes.M_BLIND_INFERENCE_FAIL, codes.E_NO_MENU_PLAN}
        ]
        if render_hints:
            note = "\n".join(dict.fromkeys(render_hints))
            if affected:
                self.state.scene_feedback.update({f"G6/{scene}": note for scene in affected})
            else:
                self.state.scene_feedback["G6"] = note
            if any(i.code == codes.M_BLIND_INFERENCE_FAIL for i in errors):
                remove.append("G6/global")
                self.state.scene_feedback["G6/global"] = note
        for key in self.state.entries:
            group, _, scene = key.partition("/")
            if (
                directive.target_layer != "G5"
                and (group == "G6" or (group == "G4" and not rerender))
                and (level != "L2" or not affected or scene in affected)
            ):
                remove.append(key)
        # 只重置作废阶段与局部修复的额度，保留各级回退上限及累计次数。
        remove.extend(["T"] if rerender else ["L1", "T"])
        for key in remove:
            self.state.prior_retries += self.state.retries.pop(key, 0)
        self.store.invalidate(remove)

    def _check_local_patch(self, draft: StructuralScenario, graph: G3Artifact, scope: str) -> None:
        """用原合同重新验收 M8 修改的场景，防止绕过 G4 的出口、预算和证据约束。"""
        contract = next(c for c in graph.contracts if c.scene == scope)
        scene = next(s for s in draft.scenes if s.id == scope)
        prefix = scope[3:] + "__"
        cp = {c.id: c for c in draft.structure.archetype_data.choice_points}
        local = DraftQualities.model_validate(
            {
                key: [q for q in group if q["id"][3:].startswith(prefix)]
                for key, group in draft.qualities.model_dump(mode="json", by_alias=True).items()
            }
        )
        expansion = SceneExpansion(
            scene=scope,
            actions=scene.actions,
            first_visit_variants=scene.text.first_visit,
            revisit_variants=scene.text.revisit,
            local_qualities=local,
            local_events=[ev for ev in draft.events if ev.id[3:].startswith(prefix)],
            choice_candidates=[
                candidate for key in contract.choice_points for candidate in cp[key].candidates
            ],
        )
        try:
            validate_expansion(expansion, contract, self.macro, graph)
        except GateError as exc:
            raise PatchScopeError(f"场景合同 {codes.issue_code_for(exc.code)}") from None

    def _repair[T: Scenario | StructuralScenario](
        self, target: T, errors: list[Issue], graph: G3Artifact, analysis: Analysis | None
    ) -> T | None:
        stage = "T" if isinstance(target, Scenario) else "L1"
        feedback = ""
        while True:
            tries = self.state.retries.get(stage, 0)
            try:
                directive = decide_repair(
                    target,
                    errors,
                    llm_client=self.meter,
                    run_id=self.run_id,
                    retries_in_stage=tries,
                    overlay_variants=self.overlay_variants,
                    allow_rerender=True,
                    analysis=analysis,
                    contracts=graph.contracts,
                    feedback=feedback,
                    content_prefs=self.content_prefs,
                )
                if directive.action == "rollback":
                    self._rollback(directive, errors)
                    return None
                patch = directive.patch_set
                if patch is None or (stage == "T") != (patch.mode == "text_only"):
                    raise PatchScopeError()
                updated, _ = apply_patch_set(target, patch)
                if updated == target:
                    raise PatchScopeError("补丁没有改变目标")
                if isinstance(updated, StructuralScenario) and patch.scope != "global":
                    self._check_local_patch(updated, graph, patch.scope)
            except (PatchScopeError, ValidationError, StructuredOutputError) as exc:
                feedback = _repair_feedback(exc)
                self._retry(stage, feedback)
                continue
            self._retry(stage, directive.reason)
            return updated

    def _structure(
        self, card: LayerEnvelope[SeedCard]
    ) -> tuple[LayerEnvelope[G3Artifact], LayerEnvelope[StructuralScenario], Analysis]:
        while True:
            graph, draft = self._generate(card)
            try:
                preview = materialize_structural_preview(draft.content)
                check_sources(draft.content, preview=preview)
            except GateError as exc:
                analysis, errors = None, exc.issues
            else:
                analysis, errors = self._gates(preview, graph.content, False)
            if not errors and analysis is not None:
                return graph, draft, analysis
            updated = self._repair(draft.content, errors, graph.content, analysis)
            if updated is not None:
                self.store.save("G5.5", envelope("G5.5", updated, draft.parents))
                self.store.invalidate(["G6", "G7"])

    def _render(
        self,
        graph: LayerEnvelope[G3Artifact],
        draft: LayerEnvelope[StructuralScenario],
        analysis: Analysis,
    ) -> LayerEnvelope[TextRenderBundle]:
        self.stage = "G6"
        parents = [draft.content_hash, graph.content_hash]
        prior = self.store.load("G6", TextRenderBundle, parents)
        if prior:
            return prior
        parts = []
        for job in render_jobs(draft, graph, analysis, content_prefs=self.content_prefs):

            def make(job: RenderJob = job) -> LayerEnvelope[TextRenderBundle]:
                reply = render_part(
                    job,
                    llm_client=self.meter,
                    run_id=self.run_id,
                    feedback=self._feedback("G6/" + job.scope),
                )
                return envelope("G6", reply.parsed, parents, reply)

            parts.append(
                self._get(
                    "G6/" + job.scope, TextRenderBundle, parents, make, content_digest(job.payload)
                )
            )
        bundle = parts[-1].content.model_copy(
            update={"variants": [v for p in parts for v in p.content.variants]}
        )
        try:
            assemble_scenario(draft.content, bundle)
        except ValueError:
            self._retry(
                "G6",
                f"{codes.E_RENDER_INCOMPLETE} 请核对笔记、档案及幕目标的编号与长度",
                target="G6/global",
            )
            self.store.invalidate(["G6/global"])
            return self._render(graph, draft, analysis)
        self.state.scene_feedback.clear()
        return self.store.save(
            "G6",
            parts[-1].model_copy(
                update={"content": bundle, "content_hash": content_digest(bundle)}
            ),
        )

    def _review(
        self,
        sc: Scenario,
        analysis: Analysis,
        graph: LayerEnvelope[G3Artifact],
        draft: LayerEnvelope[StructuralScenario],
        bundle: LayerEnvelope[TextRenderBundle],
    ) -> Review:
        self.stage = "G7"
        parents = [draft.content_hash, graph.content_hash, bundle.content_hash]
        prior = self.store.load("G7", Review, parents)
        if prior and prior.content.critic is not None:
            return prior.content
        idx = build_index(sc)
        self.meter.begin_review(parents)
        findings = run_model_gates(
            sc,
            idx,
            analysis,
            contracts=graph.content.contracts,
            llm_client=self.meter,
            run_id=self.run_id,
        )
        if _errors(findings):
            return Review(dropped_issues=0, trials=(), summaries=(), issues=findings)
        blind = run_blind_inference(sc, idx, analysis, llm_client=self.meter, run_id=self.run_id)
        if _errors(list(blind.issues)):
            return Review(
                dropped_issues=0,
                trials=blind.trials,
                summaries=blind.summaries,
                issues=[*findings, *blind.issues],
            )
        critique, dropped = review_with_stats(sc, llm_client=self.meter, run_id=self.run_id)
        report = Review(
            critic=critique,
            dropped_issues=dropped,
            trials=blind.trials,
            summaries=blind.summaries,
            issues=[*findings, *blind.issues],
        )
        self.store.save(
            "G7",
            LayerEnvelope[Review](
                layer="G7",
                content=report,
                parents=parents,
                content_hash=content_digest(report),
                prompt_version=self.meter.last_prompt,
                model_id=self.meter.last_model,
                created_at=_now(),
            ),
        )
        return report

    def execute(self, banned: Collection[str]) -> CompileResult:
        if self.spec.catalog_version != self.catalog.version:
            raise GateError(codes.E_CATALOG_DEF, "指定的目录版本不匹配")
        card = self._get("G0", SeedCard, [], lambda: sample_seed_card(self.spec))
        self.card = card.content
        while True:
            g, draft, preview = self._structure(card)
            if banned and (fingerprint := structural_fingerprint(draft.content)) in banned:
                self.fingerprint = fingerprint
                return self.finish("duplicate_rejected", "duplicate", "成品结构指纹重复")
            rendered = self._render(g, draft, preview)
            while True:
                self.stage = "G6"
                sc = assemble_scenario(draft.content, rendered.content)
                analysis, problems = self._gates(sc, g.content, True)
                if not problems and analysis is not None:
                    review = self._review(sc, analysis, g, draft, rendered)
                    problems = _errors(review.issues)
                if not problems:
                    self.fingerprint = structural_fingerprint(sc)
                    if self.fingerprint in banned:
                        return self.finish("duplicate_rejected", "duplicate", "成品结构指纹重复")
                    return self.finish("frozen", scenario=sc)
                fixed = self._repair(sc, problems, g.content, analysis)
                if fixed is None:
                    break
                bundle = extract_text_bundle(fixed)
                # 同步已修复的分片。局部重绘或结构回退时不能把旧的坏文本再拼回来。
                for job in render_jobs(draft, g, preview, content_prefs=self.content_prefs):
                    keys = set(job.slots)
                    rows = [v for v in bundle.variants if (v.slot, v.variant_index) in keys]
                    part = (
                        bundle.model_copy(update={"variants": rows})
                        if job.scope == "global"
                        else TextRenderBundle(variants=rows, journals={}, act_goals={})
                    )
                    key = "G6/" + job.scope
                    previous = self.state.entries.get(key)
                    digest = content_digest(part)
                    if previous is None or previous.digest != digest:
                        self.store.save(
                            key,
                            rendered.model_copy(update={"content": part, "content_hash": digest}),
                            content_digest(job.payload),
                        )
                rendered = self.store.save(
                    "G6",
                    rendered.model_copy(
                        update={"content": bundle, "content_hash": content_digest(bundle)}
                    ),
                )
                self.store.invalidate(["G7"])

    def finish(
        self, status: Status, code: str = "", message: str = "", *, scenario: Scenario | None = None
    ) -> CompileResult:
        frozen = package = None
        state = self.state
        state.elapsed = self.elapsed + perf_counter() - self.started
        self.store.flush()
        if scenario is not None:
            provenance = Provenance(
                layer_hashes=[(key, ref.digest) for key, ref in state.entries.items()],
                model_ids=state.models,
                prompt_versions=state.prompts,
                created_at=_now(),
                contracts_version=CONTRACTS_VERSION,
                validator_version=CONTRACTS_VERSION,
                catalog_version=self.catalog.version,
                cost_usd=state.spent,
                wall_seconds=state.elapsed,
                retries=self.retries,
            )
            frozen = freeze(scenario, provenance, catalog=self.catalog)
            package = project_for_play(frozen)
            atomic_write(
                self.store.root / "frozen.json", frozen.model_dump_json(by_alias=True).encode()
            )
            atomic_write(
                self.store.root / "play.json", package.model_dump_json(by_alias=True).encode()
            )
        result = CompileResult(
            run_id=self.run_id,
            seed=self.spec.seed,
            status=status,
            stage=self.stage,
            error_code=code,
            message=message,
            cost_usd=state.spent,
            wall_seconds=state.elapsed,
            retries=self.retries,
            seed_card=self.card,
            structural_fingerprint=self.fingerprint,
            frozen=frozen,
            package=package,
        )
        atomic_write(
            self.store.root / "result.json",
            result.model_dump_json(exclude={"frozen", "package"}).encode(),
        )
        return result


def _input_hash(spec: GenSpec, catalog: Catalog, client: LLMClient) -> str:
    # 审校模型须预先固定。同一批次可以补充额度或迁移日志，不能混用两套模型的作答。
    routes: dict[str, tuple[str, ...]] = {}
    if isinstance(client, DefaultLLMClient):
        for tier, ep in client.config.tiers.items():
            # 旧配置沿用原摘要。显式更换生成策略时，不能把两组回答混为同一批。
            route = (ep.adapter, ep.base_url, ep.model_id)
            options = (
                ep.structured_mode or "auto",
                ep.thinking,
                ep.reasoning_effort,
                ep.max_tokens,
            )
            routes[tier] = (
                route
                if options == ("auto", None, None, None)
                else (*route, content_digest(options))
            )
    return content_digest([spec, catalog, CONTRACTS_VERSION, RULES_VERSION, routes])


def compile_scenario(
    spec: GenSpec,
    *,
    catalog: Catalog,
    llm_client: LLMClient,
    workdir: Path,
    run_id: str,
    banned_structural: Collection[str] = (),
) -> CompileResult:
    store = Checkpoints(run_directory(workdir, run_id), _input_hash(spec, catalog, llm_client))
    store.archive_outputs()
    run = _Run(spec, catalog, llm_client, run_id, store)
    try:
        return run.execute(banned_structural)
    except BudgetLimitExceeded:
        return run.finish("budget_aborted", "budget_abort", "编译预算已耗尽")
    except SeedExhaustedError as exc:
        return run.finish("duplicate_rejected", "seed_exhausted", str(exc))
    except (GateError, ScenarioLoadError, PatchScopeError) as exc:
        refs = _safe_refs(exc.issues[0]) if isinstance(exc, GateError) else ""
        return run.finish("failed", exc.code, f"{exc.code} {refs}".strip())
    except ValidationError as exc:
        error = exc.errors(include_input=False, include_context=False)[0]
        return run.finish("failed", codes.issue_code_for(error["type"]), "产物字段未通过校验")
    except (ValueError, RuntimeError, LookupError, OSError) as exc:
        return run.finish("failed", type(exc).__name__, str(exc).split("\n")[0][:500])
