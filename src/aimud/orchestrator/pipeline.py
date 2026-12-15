"""G0–G7 编排。所有回退都显式作废下游索引，已落盘的产物可供审计。"""

import logging
import re
from collections.abc import Callable, Collection
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from time import perf_counter
from typing import Any, Literal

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
from aimud.compiler.choice_targets import ChoiceTargets, resolve_targets
from aimud.compiler.common import envelope
from aimud.compiler.g4_scene import validate_expansion
from aimud.compiler.g6_budget import overlong_turns
from aimud.compiler.g6_context import changed_global_slots
from aimud.compiler.g6_render import (
    RenderJob,
    bind_terms,
    check_part,
    check_prefixes,
    combine_parts,
    global_refresh_job,
    render_groups,
    split_part,
)
from aimud.compiler.inscriptions import question_text
from aimud.compiler.planner.capacity import capacity_options
from aimud.compiler.planner.counterexamples import classify
from aimud.compiler.planner.criteria import journal_criteria, journal_evidence
from aimud.compiler.planner.engine import MULTIACT_ATTEMPTS, Request, plan
from aimud.compiler.planner.intent import validate_intent
from aimud.compiler.planner.lowering import materialize
from aimud.compiler.planner.semantic import (
    Semantic,
    bind_semantic,
    capacity_digest,
    check_room_table,
    generate_semantic,
    load_module,
    planning_intent,
    semantic_parents,
)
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
from aimud.critic.reviewer import review_with_paths
from aimud.llm import StructuredOutputError
from aimud.meta.keys import local_key
from aimud.orchestrator.checkpoints import Checkpoints, publish, run_directory
from aimud.orchestrator.diagnostics import route
from aimud.orchestrator.meter import Meter
from aimud.orchestrator.patch_history import guard, reapply
from aimud.orchestrator.render_delta import RenderDelta, changed_slots, restore_edits
from aimud.orchestrator.result import CompileResult, Status
from aimud.repair import PatchScopeError, apply_patch_set, decide_repair
from aimud.repair.router import safe_issue_refs
from aimud.seeder import SeedExhaustedError, sample_seed_card, structural_fingerprint
from aimud.sim import check, run_matrix
from aimud.text_gates import run_blind_inference, run_model_gates, run_text_code_gates
from aimud.text_gates.blind_test import confirm_controls
from aimud.text_gates.dispatch import CallSite, at_call, ordered
from aimud.text_gates.narrative import Evidence
from aimud.text_gates.player_audit import control_quality, player_paths
from aimud.text_gates.reading import reading_context
from aimud.validator import validate
from aimud.validator.menu_plan import check_menu_plan
from aimud.validator.text_checks import text_checks

type Engine = Literal["legacy", "v2", "v2-four"]
_TEXT_REPAIR_LIMIT = 6
_GLOBAL_HOLD = "G6/patch-global-hold"


def _text_bucket(errors: list[Issue]) -> str:
    # 同题双码、多题联修都只占一次盲测额度。切换题号不能重开额度。
    if any(i.code in {codes.M_OPTION_LEAK, codes.M_BLIND_INFERENCE_FAIL} for i in errors):
        return "blind"
    return "text"


class Review(ContractModel):
    critic: CriticReport | None = None
    dropped_issues: int
    trials: tuple[BlindInferenceTrial, ...]
    summaries: tuple[BlindInferenceSummary, ...]
    issues: list[Issue]


def _positions(trials: tuple[BlindInferenceTrial, ...]) -> dict[str, dict[str, list[int]]]:
    """只读观察九对试次的位置偏好，不改变预注册排列、抽样次数或通过判据。"""
    counts: dict[str, dict[str, list[int]]] = {}
    for trial in trials:
        group = counts.setdefault(
            trial.choice_point_id,
            {name: [0] * len(trial.permutation) for name in ("correct", "notes", "options")},
        )
        group["correct"][trial.correct_position] += 1
        group["notes"][trial.with_notes_pick] += 1
        group["options"][trial.options_only_pick] += 1
    return counts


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
    codes.M_OPTION_LEAK: "仅看候选即可猜中答案。按行动与笔记映射改写为中性标的，去除判别特征。",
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


def _render_feedback(error: GateError) -> str:
    """仅用于 check_part 的本地诊断，其他门禁的消息可能含原文。"""
    issue = error.issues[0]
    return f"{issue.code} {issue.message} {_safe_refs(issue)}".strip()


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
            "叠加文本位不存在",
            "幕目标或档案文本位不存在",
            "写入未授权或重复文本位",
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
        self,
        spec: GenSpec,
        catalog: Catalog,
        client: LLMClient,
        run_id: str,
        store: Checkpoints,
        workers: int = 1,
        engine: Engine = "legacy",
    ):
        self.settlement_key: bytes | None = None
        self.engine = engine
        if not 1 <= workers <= 8:
            raise ValueError("并发度应在 1..8 之间")
        self.workers = workers
        self.jobs: list[RenderJob] = []
        self.choice_targets: ChoiceTargets = {}
        self.evidence: Evidence = {}
        self.criteria: dict[str, list[str]] = {}
        self.started = perf_counter()
        self.spec = spec
        prefs = spec.content_prefs
        self.content_prefs = (*prefs.banned_motifs, *prefs.banned_elements)
        self.catalog = catalog
        self.run_id = run_id
        self.store = store
        self.state = store.state
        self.meter = Meter(client, run_id, store, engine=engine)
        self.audit = self.meter.audit
        self.audit.dependencies()
        self.audit.record(
            "start",
            engine=engine,
            workers=workers,
            seed=spec.seed,
            artifact=self.audit.local([spec, catalog]),
        )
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

    def _check_exhausted(self, key: str, digest: str) -> None:
        if previous := self.state.exhausted.get(key):
            if previous[0] == digest and self.state.retries.get(key, 0) >= 3:
                self.audit.record("exhausted", scope=key, context=digest, code=previous[1])
                raise GateError(previous[1], "同一输入已耗尽重试", key)
            del self.state.exhausted[key]
            self.state.prior_retries += self.state.retries.pop(key, 0)
            self.state.scene_feedback.pop(key, None)
            if self.state.feedback_target == key:
                self.state.feedback_target = self.state.feedback = ""
            self.store.flush()

    def _retry(self, key: str, reason: str, *, target: str = "", bucket: str = "") -> None:
        n = self.state.retries.get(key, 0)
        if key == "T":
            attempt = self.state.text_retries.get(bucket, 0) + 1
            if not bucket or attempt > 3 or self.state.text_total >= _TEXT_REPAIR_LIMIT:
                raise GateError(codes.E_SCHEMA, "文本修复次数已耗尽")
            self.state.text_retries[bucket] = attempt
        elif n >= 3:
            raise GateError(codes.E_SCHEMA, f"{key} 回退次数已耗尽：{reason}")
        self.audit.record(
            "retry",
            scope=key,
            attempt=n + 1,
            target=target,
            reason_hash=content_digest(reason),
            **(
                {"bucket": bucket, "bucket_attempt": self.state.text_retries[bucket]}
                if bucket
                else {}
            ),
        )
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
        self.audit.record(
            "checkpoint", scope=key, parents=parents, context=context, hit=previous is not None
        )
        if previous is not None:
            return previous
        if key == "G1/S1":
            self._check_exhausted(key, content_digest(parents))
        while True:
            try:
                with at_call(CallSite(key)):
                    result = make()
                if result.parents != parents or result.layer != self.stage:
                    raise ValueError(codes.E_HASH_MISMATCH)
                if self.state.feedback_target == key:
                    self.state.feedback = self.state.feedback_target = ""
                self.state.scene_feedback.pop(key, None)
                self.audit.gate(key, [], digest=result.content_hash)
                return self.store.save(key, result, context)
            except GateError as exc:
                self.audit.gate(key, exc.issues)
                if exc.code in (codes.E_HASH_MISMATCH, codes.E_PATCH_SCOPE):
                    raise
                if self.state.retries.get(key, 0) >= 3:
                    if key == "G1/S1":
                        self.state.exhausted[key] = content_digest(parents), exc.code
                        self.store.flush()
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
                content_digest(
                    [
                        truth.content_hash,
                        macro.content_hash,
                        contract,
                        [
                            e
                            for e in g3.content.bound_macro.bound_global_events
                            if e.act == contract.act
                        ],
                        {
                            c.scene: c.kind
                            for c in g3.content.contracts
                            if any(e.target_scene == c.scene for e in contract.exits)
                        },
                    ]
                ),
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
            lambda: reapply(
                merge_structural(s, card, truth, macro, g3, parts, overlay),
                self.audit,
                lambda sc, scope: self._check_local_patch(sc, g3.content, scope),
            ),
        )
        return g3, draft

    def _gates(
        self, sc: Scenario, graph: G3Artifact, full: bool
    ) -> tuple[Analysis | None, list[Issue]]:
        source = self.audit.local(sc)
        plugin = get_plugin(sc.meta.archetype, self.scale)
        report, analysis = validate(sc, self.scale, self.metrics, plugin, self.catalog)
        self.audit.gate("M2", report.issues, source=source, full=full, report=report)
        problems = list(report.issues)
        if analysis is not None and not full:
            dead = [
                issue
                for issue in text_checks(sc, build_index(sc), analysis)
                if issue.code == codes.E_TEXT_DEAD_VARIANT
            ]
            self.audit.gate("variants", dead, source=source)
            problems.extend(dead)
        if analysis is not None and full:
            idx = build_index(sc)
            text = run_text_code_gates(
                sc, idx, analysis, contracts=graph.contracts, content_prefs=self.spec.content_prefs
            )
            menu = check_menu_plan(sc, idx, analysis)
            self.audit.gate("text", text, source=source)
            self.audit.gate("menu", menu, source=source)
            problems.extend(text)
            problems.extend(menu)
        else:
            self.audit.skip("preview" if not full else "M2", "text", "menu")
        # 正式汇总器独立冷验。未进入矩阵的拒绝不能记作 M3 已执行。
        release = check(sc, catalog=self.catalog, full_text=full)
        if report.passed and analysis is not None:
            traces = []
            if _errors(release.issues):
                examples = run_matrix(
                    sc,
                    build_index(sc),
                    analysis,
                    plugin,
                    catalog=self.catalog,
                    n=1,
                    seed=self.metrics.sim_seed,
                )
                traces = [dict(cell=cell, run=records[0]) for cell, records in examples.items()]
            self.audit.gate(
                "M3", release.issues, source=source, full=full, report=release, examples=traces
            )
        else:
            self.audit.skip("M2", "M3")
        problems.extend(release.issues)
        errors = _errors(problems)
        if errors:
            self.audit.skip("full" if full else "preview", "light", "blind", "M9")
        if not errors and (
            analysis is None or (full and dict(release.stats).get("release_eligible") != 1)
        ):
            raise GateError(codes.E_METRIC_MISSING, "缺少完整的状态图或发行判决")
        return analysis, errors

    def _rollback(self, directive: RepairDirective, errors: list[Issue]) -> None:
        level = directive.level
        if level == "T":
            # 仅有候选泄题，没有否决整份布局的证据。停在最后一次 G7 判决，不动任何指针。
            self.audit.record(
                "exhausted", scope="T", bucket="blind", codes=[i.code for i in errors]
            )
            raise GateError.from_issues(errors)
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
            affected.update(self._owners(errors))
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
        if self.engine != "legacy" and not rerender:
            # 结构回退只交给 Python。语义错误才可重写 S1，且绝不把机械 DSL 回喂作者。
            if level == "L4":
                remove.append("G1/S1")
                self.state.feedback_target = "G1/S1"
                self.state.feedback = "\n".join(details) or codes.E_STRUCTURE
                self.state.rejected.clear()
            else:
                if ref := self.state.entries.get("G5.5"):
                    self.state.rejected[ref.digest] = classify([e.code for e in errors])
                self.state.feedback_target = self.state.feedback = ""
        # 盲测同时依赖候选和全局笔记。菜单歧义也需要渲染层保留可见差异。
        render_hints = [
            _scene_hint(i)
            for i in errors
            if i.code in {codes.M_BLIND_INFERENCE_FAIL, codes.M_OPTION_LEAK, codes.E_NO_MENU_PLAN}
        ]
        if render_hints:
            note = "\n".join(dict.fromkeys(render_hints))
            if affected:
                self.state.scene_feedback.update({f"G6/{scene}": note for scene in affected})
            else:
                self.state.scene_feedback["G6"] = note
            for owner in self._owners(errors):
                key = "G6/" + owner
                remove.append(key)
                self.state.scene_feedback[key] = note
        for key in self.state.entries:
            group, _, scene = key.partition("/")
            if (
                directive.target_layer != "G5"
                and (group == "G6" or (group == "G4" and not rerender))
                and (level != "L2" or not affected or scene in affected)
            ):
                remove.append(key)
        # 只重置作废阶段与局部修复的额度，保留各级回退上限及累计次数。
        self.state.reset_text_retries()
        if not rerender:
            remove.append("L1")
        for key in remove:
            self.state.prior_retries += self.state.retries.pop(key, 0)
        self.audit.record(
            "rollback",
            level=level,
            target=directive.target_layer,
            invalidated=remove,
            codes=[i.code for i in errors],
        )
        self.state.candidate += 1
        self.store.invalidate(remove)

    def _owners(self, errors: list[Issue]) -> list[str]:
        ids = {ref.split("/")[0] for i in errors for ref in i.refs}
        return [
            j.scope
            for j in self.jobs
            if ids.intersection(
                [
                    *j.journal_ids,
                    *(s.split("/")[0] for s, _ in j.slots),
                    *(v["slot"].split("/")[0] for v in j.payload["fixed_slots"]),
                    *(g["id"] for g in j.payload["candidate_groups"]),
                ]
            )
        ]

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
        self,
        target: T,
        errors: list[Issue],
        graph: G3Artifact,
        analysis: Analysis | None,
        *,
        blind_summaries: tuple[BlindInferenceSummary, ...] = (),
    ) -> T | None:
        stage = "T" if isinstance(target, Scenario) else "L1"
        bucket = _text_bucket(errors) if stage == "T" else ""
        feedback = ""
        turns = (
            overlong_turns(target, analysis, catalog=self.catalog)
            if (
                isinstance(target, Scenario)
                and analysis is not None
                and any(i.code == codes.metric_code("turn_chars_p95", True) for i in errors)
            )
            else []
        )
        while True:
            if bucket and self.state.text_total >= _TEXT_REPAIR_LIMIT:
                self.audit.record(
                    "exhausted",
                    scope="T",
                    bucket=bucket,
                    total=self.state.text_total,
                    codes=[i.code for i in errors],
                )
                raise GateError.from_issues(errors)
            tries = (
                self.state.text_retries.get(bucket, 0)
                if bucket
                else self.state.retries.get(stage, 0)
            )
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
                    turn_feedback=turns,
                    blind_summaries=blind_summaries,
                    content_prefs=self.content_prefs,
                    choice_targets=self.choice_targets,
                    criteria=self.criteria,
                    evidence=self.evidence,
                )
                if directive.action == "rollback":
                    self._rollback(directive, errors)
                    return None
                patch = directive.patch_set
                if patch is None or (stage == "T") != (patch.mode == "text_only"):
                    raise PatchScopeError()
                updated, changes = apply_patch_set(target, patch)
                if updated == target:
                    raise PatchScopeError("补丁没有改变目标")
                if isinstance(updated, StructuralScenario) and patch.scope != "global":
                    self._check_local_patch(updated, graph, patch.scope)
            except (PatchScopeError, ValidationError, StructuredOutputError) as exc:
                self.audit.record("patch_rejected", stage=stage, failure=type(exc).__name__)
                if stage == "T" and isinstance(exc, StructuredOutputError):
                    # L0 已在同一请求内回喂并用尽额度。保留失败审校供修正配置后续跑。
                    raise
                feedback = _repair_feedback(exc)
                self._retry(stage, feedback, bucket=bucket)
                continue
            if isinstance(updated, Scenario):
                try:
                    leaks = {i.refs[0] for i in errors if i.code == codes.M_OPTION_LEAK and i.refs}
                    for job, part in self._split(extract_text_bundle(updated)):
                        check_part(job, part, align_groups=leaks)
                    check_prefixes(self.jobs, extract_text_bundle(updated))
                except GateError as err:
                    self.audit.record("patch_rejected", stage=stage, failure=err.code)
                    feedback = f"{codes.E_PATCH_SCOPE} {_render_feedback(err)}"
                    self._retry(stage, feedback, bucket=bucket)
                    continue
            record = dict(
                before=self.audit.local(target),
                after=self.audit.local(updated),
                patch=patch,
                changes=changes,
                reasons=[i.code for i in errors],
            )
            if isinstance(updated, StructuralScenario) and isinstance(target, StructuralScenario):
                record.update(
                    guard=guard(target, patch.scope), post_guard=guard(updated, patch.scope)
                )
            key = self.audit.local(record)
            self.audit.record(
                "patch",
                stage=stage,
                artifact=key,
                scope=patch.scope,
                codes=record["reasons"],
                before=record["before"],
                after=record["after"],
            )
            # 指针和重试次数由调用者随新产物一起发布。
            self.pending_patch = key
            return updated

    def _joint(
        self, card: LayerEnvelope[SeedCard]
    ) -> tuple[LayerEnvelope[G3Artifact], LayerEnvelope[StructuralScenario], Analysis]:
        """S1 只做语义决策。规划、重排和反向核对均使用正式路线 B。"""
        self.stage = "G0.5"
        module = (
            load_module(self.spec, acts=4) if self.engine == "v2-four" else load_module(self.spec)
        )
        options = capacity_options(
            self.spec, card.content, self.catalog, acts=len(module.structure.acts)
        )
        if not options:
            raise GateError(codes.E_DIM_LIMIT, "没有可选容量方案")
        self.audit.record(
            "capacity", digest=capacity_digest(options), artifact=self.audit.local(options)
        )
        while True:
            restoring = "G1/S1" in self.state.entries
            semantic = self._get(
                "G1/S1",
                Semantic,
                semantic_parents(card, module, options),
                lambda: generate_semantic(
                    self.spec,
                    card,
                    module,
                    options,
                    llm_client=self.meter,
                    run_id=self.run_id,
                    feedback=self._feedback("G1/S1"),
                ),
            )
            try:
                bound = bind_semantic(module, semantic.content, self.spec, card.content)
                if restoring and self.spec.scale == ScaleTier.medium:
                    check_room_table(module, semantic.content)
                break
            except GateError as exc:
                if not restoring or exc.code in (codes.E_HASH_MISMATCH, codes.E_PATCH_SCOPE):
                    raise
                # 新证据或布景门禁否决旧稿时，沿用有上限的 L4，清除全部下游及旧补丁。
                self.audit.gate("G1/S1", exc.issues)
                self._rollback(
                    RepairDirective(
                        level="L4", action="rollback", target_layer="G1", reason="旧语义稿复核失败"
                    ),
                    exc.issues,
                )
        self.stage = "G5.5"
        intent = planning_intent(module, semantic.content.intent)
        parents = [*semantic.parents, semantic.content_hash]
        draft = self.store.load("G5.5", StructuralScenario, parents)
        self.audit.record("checkpoint", scope="G5.5", parents=parents, hit=draft is not None)
        if draft is None:
            result = plan(
                bound,
                Request(self.spec, intent, bool(bound.structure.entry_hooks)),
                self.catalog,
                attempts=MULTIACT_ATTEMPTS if len(bound.structure.acts) > 1 else 3,
                seed_card=card.content,
                rejected=self.state.rejected,
            )
            self.audit.record(
                "planner",
                route=result.route,
                stop=result.stop,
                artifact=self.audit.local(result.summary()),
                bindings=result.product.parents if result.product else [],
            )
            if result.product is None:
                self.audit.skip("planner", "G6", "G7")
                failures = [code for row in result.attempts for code in row.codes]
                code = (
                    failures[-1]
                    if failures
                    else (result.stop if result.stop in codes.ALL_CODES else codes.E_STRUCTURE)
                )
                raise GateError(code, "联合规划没有通过预览")
            draft = self.store.save("G5.5", envelope("G5.5", result.product.content, parents))
        if draft.content.truth != bound.truth or draft.content_hash in self.state.rejected:
            raise GateError(codes.E_HASH_MISMATCH, "规划与本轮意图或回退记录不一致")
        self.evidence = journal_evidence(semantic.content.intent, draft.content)
        self.criteria = journal_criteria(semantic.content.intent, draft.content)
        self.choice_targets = resolve_targets(
            draft.content, semantic.content.intent, self.content_prefs
        )
        # G3Artifact 是 G5.5 的确定性视图，不伪造模型调用。续跑时同样重建并复核。
        stages = materialize(draft.content)
        graph = envelope("G5.5", stages.graph, [draft.content_hash])
        preview = materialize_structural_preview(draft.content)
        check_sources(draft.content, preview=preview)
        analysis, errors = self._gates(preview, graph.content, False)
        if errors:
            raise GateError.from_issues(errors)
        if analysis is None:
            raise GateError(codes.E_METRIC_MISSING, "缺少预览分析")
        validate_intent(intent, preview, analysis)
        return graph, draft, analysis

    def _structure(
        self, card: LayerEnvelope[SeedCard]
    ) -> tuple[LayerEnvelope[G3Artifact], LayerEnvelope[StructuralScenario], Analysis]:
        if self.engine != "legacy":
            return self._joint(card)
        while True:
            graph, draft = self._generate(card)
            try:
                preview = materialize_structural_preview(draft.content)
                check_sources(draft.content, preview=preview)
            except GateError as exc:
                self.audit.gate("sources", exc.issues, source=self.audit.local(draft.content))
                self.audit.skip("sources", "M2", "M3", "G6", "G7")
                analysis, errors = None, exc.issues
            else:
                analysis, errors = self._gates(preview, graph.content, False)
            if not errors and analysis is not None:
                return graph, draft, analysis
            updated = self._repair(draft.content, errors, graph.content, analysis)
            if updated is not None:
                with self.store.publication():
                    self._retry("L1", self.pending_patch)
                    self.state.repairs.append(self.pending_patch)
                    self.store.save("G5.5", envelope("G5.5", updated, draft.parents))
                    self.store.invalidate(["G6", "G7"])
                self.audit.record("patch_committed", artifact=self.pending_patch)

    def _retain_global(
        self,
        job: RenderJob,
        part: TextRenderBundle,
        rendered: LayerEnvelope[TextRenderBundle],
        context: str,
    ) -> None:
        """局部授证或终止入口变更时，不重抽读集未变的时钟、目标和档案。"""
        previous = self.state.entries.get("G6/global")
        if not previous or previous.parents != rendered.parents:
            return
        original, text = self._split(rendered.content)[-1]
        if original.scope != "global" or previous.context != content_digest(original.payload):
            return
        changed = changed_global_slots(original.payload, job.payload)
        if not changed:
            return
        # 同次 T 补丁明确复写且通过 check_part 的槽，保留原修复权限与结果。
        edited = {(s, i) for s, i, _ in changed_slots(text, part).edits}
        pending = {
            (s, i)
            for s, i in [*job.slots, *((k + "/journal", 0) for k in job.journal_ids)]
            if s in changed and (s, i) not in edited
        }
        self.audit.record("global_refresh", pending=sorted(pending), context=context)
        held = part.model_copy(
            update={
                "journals": {
                    k: v for k, v in part.journals.items() if (k + "/journal", 0) not in pending
                },
                "variants": [v for v in part.variants if (v.slot, v.variant_index) not in pending],
            }
        )
        # 断点恢复必须同时匹配原结构、图和完整新读集。上游再次重绘时不得跨稿复用。
        self.store.save(
            _GLOBAL_HOLD,
            rendered.model_copy(
                update={
                    "content": held,
                    "content_hash": content_digest(held),
                    "parents": [*rendered.parents, context],
                }
            ),
        )

    def _render_group(
        self, jobs: list[RenderJob], parents: list[str]
    ) -> list[LayerEnvelope[TextRenderBundle]]:
        """只并行请求和分片检查。协调线程按计划顺序落盘，包括失败窗口内的成功项。"""
        parts: dict[str, LayerEnvelope[TextRenderBundle]] = {}
        missing = []
        for job in jobs:
            key = "G6/" + job.scope
            context = content_digest(job.payload)
            previous = self.store.load(key, TextRenderBundle, parents, context=context)
            if previous:
                try:
                    check_part(job, previous.content)
                except GateError as err:
                    self.audit.gate(key, err.issues)
                    self.state.scene_feedback[key] = _render_feedback(err)
                    self.store.invalidate([key])
                    previous = None
            self.audit.record("checkpoint", scope=key, context=context, hit=previous is not None)
            if previous:
                parts[key] = previous
            else:
                self._check_exhausted(key, context)
                missing.append(job)

        overlays = {
            j.scope: self.store.load("G6/patch-" + j.scope, RenderDelta, parents) for j in missing
        }

        def draw(job: RenderJob) -> LayerEnvelope[TextRenderBundle] | Exception:
            key = "G6/" + job.scope
            try:
                held = None
                if job.scope == "global":
                    held = self.store.load(
                        _GLOBAL_HOLD, TextRenderBundle, [*parents, content_digest(job.payload)]
                    )
                if (
                    held
                    and len(held.content.variants) == len(job.slots)
                    and len(held.content.journals) == len(job.journal_ids)
                ):
                    # 上游编辑与所有受影响的下游正文由同次补丁一并完成。
                    check_part(job, held.content)
                    return held.model_copy(update={"parents": parents})
                with at_call(CallSite(key)):
                    reply = render_part(
                        global_refresh_job(job, held.content) if held else job,
                        llm_client=self.meter,
                        run_id=self.run_id,
                        feedback=self._feedback(key),
                    )
                part = reply.parsed
                if held:
                    part = combine_parts([held.content, part])
                    # 仍按最初的槽位顺序合包，避免仅因局部重绘导致排列与摘要抖动。
                    order = {key: i for i, key in enumerate(job.slots)}
                    part.variants.sort(key=lambda v: order[v.slot, v.variant_index])
                if update := overlays[job.scope]:
                    part = restore_edits(part, update.content)
                if update or held:
                    check_part(job, part)
                return envelope("G6", part, parents, reply)
            except Exception as exc:
                return exc

        for window in batched(missing, self.workers):
            todo = list(window)
            while todo:
                results = ordered(todo, draw, self.workers)
                retry = []
                failures: list[Exception] = []
                for job, result in zip(todo, results, strict=True):
                    key = "G6/" + job.scope
                    if isinstance(result, GateError):
                        self.audit.gate(key, result.issues)
                        if self.state.retries.get(key, 0) >= 3:
                            self.state.exhausted[key] = content_digest(job.payload), result.code
                            self.store.flush()
                            failures.append(result)
                        else:
                            self._retry(key, _render_feedback(result), target=key)
                            self.state.scene_feedback[key] = self.state.feedback
                            self.state.feedback = self.state.feedback_target = ""
                            self.store.flush()
                            retry.append(job)
                    elif isinstance(result, Exception):
                        failures.append(result)
                    else:
                        self.audit.gate(key, [], digest=result.content_hash)
                        self.state.scene_feedback.pop(key, None)
                        if self.state.feedback_target == key:
                            self.state.feedback = self.state.feedback_target = ""
                        self.state.entries.pop("G6/patch-" + job.scope, None)
                        if job.scope == "global":
                            self.state.entries.pop(_GLOBAL_HOLD, None)
                        parts[key] = self.store.save(key, result, content_digest(job.payload))
                if failures:
                    raise next(
                        (e for e in failures if isinstance(e, BudgetLimitExceeded)), failures[0]
                    )
                todo = retry
        return [parts["G6/" + job.scope] for job in jobs]

    def _render(
        self,
        graph: LayerEnvelope[G3Artifact],
        draft: LayerEnvelope[StructuralScenario],
        analysis: Analysis,
    ) -> LayerEnvelope[TextRenderBundle]:
        self.stage = "G6"
        parents = [draft.content_hash, graph.content_hash]
        self.jobs = render_jobs(
            draft,
            graph,
            analysis,
            content_prefs=self.content_prefs,
            catalog=self.catalog,
            choice_targets=self.choice_targets,
            criteria=self.criteria,
            evidence=self.evidence,
        )
        prior = self.store.load("G6", TextRenderBundle, parents)
        if prior:
            try:
                for job, part in self._split(prior.content):
                    check_part(job, part)
                check_prefixes(self.jobs, prior.content)
            except GateError as err:
                self.audit.gate("G6/" + job.scope, err.issues)
                self.store.invalidate(["G6", "G7"])
            else:
                return prior
        parts: list[TextRenderBundle] = []
        for jobs in render_groups(self.jobs):
            locked = combine_parts(parts)
            group = [bind_terms(job, locked) for job in jobs]
            # 确定性排版可由父级重建，不写虚构的模型信封。仅保留 M8 相对基稿的增量。
            ready = {}
            pending = []
            for job in group:
                base = question_text(job.payload) if job.joint else None
                if base is None:
                    pending.append(job)
                    continue
                check_part(
                    job, base, align_groups=[g["id"] for g in job.payload["candidate_groups"]]
                )
                delta = self.store.load("G6/patch-" + job.scope, RenderDelta, parents)
                if delta:
                    base = restore_edits(base, delta.content)
                    check_part(job, base)
                ready[job.scope] = base
                self.audit.gate("G6/" + job.scope, [], digest=content_digest(base))
            written = self._render_group(pending, parents)
            ready.update({j.scope: p.content for j, p in zip(pending, written, strict=True)})
            parts.extend(ready[j.scope] for j in group)
        bundle = combine_parts(parts)
        check_prefixes(self.jobs, bundle)
        assemble_scenario(draft.content, bundle)
        self.state.scene_feedback.clear()
        return self.store.save(
            "G6",
            written[-1].model_copy(
                update={"content": bundle, "content_hash": content_digest(bundle)}
            ),
        )

    def _split(self, bundle: TextRenderBundle) -> list[tuple[RenderJob, TextRenderBundle]]:
        parts: list[tuple[RenderJob, TextRenderBundle]] = []
        for jobs in render_groups(self.jobs):
            locked = combine_parts([part for _, part in parts])
            parts.extend((bind_terms(j, locked), split_part(j, bundle)) for j in jobs)
        return parts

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
        context = self.meter.review_context(parents)
        prior = self.store.load("G7", Review, parents, context=context)
        self.audit.record("checkpoint", scope="G7", context=context, hit=prior is not None)
        self.meter.begin_review(parents)

        def persist(report: Review) -> Review:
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
                context=context,
            )
            self.audit.record(
                "review_saved",
                artifact=self.audit.local(report),
                dropped=report.dropped_issues,
                critic=report.critic is not None,
                parents=parents,
            )
            return report

        reading = None
        if prior:
            report = prior.content
            if report.critic is not None or _errors(report.issues):
                return report
        else:
            idx = build_index(sc)
            self.audit.record(
                "player_paths", artifact=self.audit.local(player_paths(sc, idx, analysis))
            )
            reading = reading_context(sc, idx, analysis)
            findings = run_model_gates(
                sc,
                idx,
                analysis,
                contracts=graph.content.contracts,
                reading=reading,
                llm_client=self.meter,
                run_id=self.run_id,
                workers=self.workers,
            )
            self.audit.gate("light", findings)
            if _errors(findings):
                self.audit.skip("light", "blind", "M9")
                return persist(Review(dropped_issues=0, trials=(), summaries=(), issues=findings))
            blind = run_blind_inference(
                sc, idx, analysis, llm_client=self.meter, run_id=self.run_id, workers=self.workers
            )
            report = persist(
                Review(
                    dropped_issues=0,
                    trials=blind.trials,
                    summaries=blind.summaries,
                    issues=[*findings, *blind.issues],
                )
            )
            self.audit.gate(
                "blind",
                blind.issues,
                summaries=blind.summaries,
                positions=_positions(blind.trials),
                controls=control_quality(blind.trials),
            )
            if _errors(report.issues):
                self.audit.skip("blind", "M9")
                return report
        if self.engine != "legacy" and self.spec.scale == ScaleTier.medium:
            locked = {
                cp for cp, c in control_quality(report.trials).items() if c["position_locked"]
            }
            if locked:
                checks = confirm_controls(
                    sc,
                    build_index(sc),
                    analysis,
                    locked,
                    llm_client=self.meter,
                    run_id=self.run_id,
                    workers=self.workers,
                )
                self.audit.record(
                    "control_retest", calibrated=bool(checks), artifact=self.audit.local(checks)
                )
                if len(checks) != len(locked) or any(
                    b.issues
                    or any(c["position_locked"] for c in control_quality(b.trials).values())
                    for b in checks
                ):
                    # 模型退化不能证明文本有问题，禁止用 T 或结构回退碰运气。
                    raise GateError(
                        codes.M_BLIND_INFERENCE_FAIL, "对照复测未通过，需独立校准", *sorted(locked)
                    )
        with at_call(CallSite("M9")):
            if reading is None:  # 从已完成盲测的 G7 检查点恢复
                reading = reading_context(sc, build_index(sc), analysis)
            critique, dropped = review_with_paths(
                sc, reading, llm_client=self.meter, run_id=self.run_id
            )
        self.audit.record("critic", dropped=dropped, artifact=self.audit.local(critique))
        return persist(report.model_copy(update={"critic": critique, "dropped_issues": dropped}))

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
                summaries: tuple[BlindInferenceSummary, ...] = ()
                if not problems and analysis is not None:
                    review = self._review(sc, analysis, g, draft, rendered)
                    problems = _errors(review.issues)
                    summaries = review.summaries
                    if not problems and review.critic is not None:
                        fatal = [x for x in review.critic.issues if x.severity == "error"]
                        if fatal:
                            self.stage = "M9"
                            self.audit.record(
                                "publication_blocked", artifact=self.audit.local(fatal)
                            )
                            return self.finish(
                                "failed",
                                "critic_review_required",
                                f"{len(fatal)} 条有效严重审稿意见待复核",
                            )
                if not problems:
                    self.fingerprint = structural_fingerprint(sc)
                    if self.fingerprint in banned:
                        return self.finish("duplicate_rejected", "duplicate", "成品结构指纹重复")
                    return self.finish("frozen", scenario=sc)
                fixed = self._repair(sc, problems, g.content, analysis, blind_summaries=summaries)
                if fixed is None:
                    break
                with self.store.publication():
                    self._retry("T", self.pending_patch, bucket=_text_bucket(problems))
                    bundle = extract_text_bundle(fixed)
                    # 同步已修复的分片。局部重绘或结构回退时不能把旧的坏文本再拼回来。
                    for job, part in self._split(bundle):
                        key = "G6/" + job.scope
                        local = question_text(job.payload) if job.joint else None
                        previous = self.state.entries.get(key)
                        digest = content_digest(part)
                        context = content_digest(job.payload)
                        if previous is None or previous.context != context:
                            if job.scope == "global":
                                self._retain_global(job, part, rendered, context)
                            # 上游锁词或直接入口已变，不能给未重新生成的正文换摘要。
                            self.audit.record(
                                "render_dependency_changed", scope=key, context=context
                            )
                            delta = changed_slots(local or split_part(job, rendered.content), part)
                            if local and not delta.edits:
                                self.state.entries.pop("G6/patch-" + job.scope, None)
                            if delta.edits:
                                self.store.save(
                                    "G6/patch-" + job.scope,
                                    LayerEnvelope[RenderDelta].model_validate(
                                        {
                                            **rendered.model_dump(
                                                exclude={"content", "content_hash"}
                                            ),
                                            "content": delta,
                                            "content_hash": content_digest(delta),
                                        }
                                    ),
                                )
                            self.store.invalidate([key])
                            continue
                        if previous.digest != digest:
                            self.store.save(
                                key,
                                rendered.model_copy(
                                    update={"content": part, "content_hash": digest}
                                ),
                                context,
                            )
                    self.store.invalidate(["G6", "G7"])
                self.audit.record("patch_committed", artifact=self.pending_patch)
                # 逐组复核真实依赖。仅重画读集已变的下游，崩溃后同样从分片恢复。
                rendered = self._render(g, draft, preview)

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
                model_ids=sorted(state.models),
                prompt_versions=sorted(state.prompts),
                created_at=_now(),
                contracts_version=CONTRACTS_VERSION,
                validator_version=CONTRACTS_VERSION,
                catalog_version=self.catalog.version,
                cost_usd=state.spent,
                wall_seconds=state.elapsed,
                retries=self.retries,
            )
            frozen = freeze(scenario, provenance, catalog=self.catalog)
            if scenario.meta.scale == ScaleTier.medium and self.settlement_key is None:
                raise ScenarioLoadError(codes.E_VERSION_LOCK, "中档发行缺少结算密钥")
            package = project_for_play(frozen, settlement_key=self.settlement_key)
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
        publish(
            self.store.root,
            result.model_dump_json(exclude={"frozen", "package"}).encode(),
            frozen.model_dump_json(by_alias=True).encode() if frozen else None,
            package.model_dump_json(by_alias=True).encode() if package else None,
        )
        self.audit.record(
            "finish",
            status=status,
            stage=self.stage,
            code=code,
            spent_usd=state.spent,
            pending_usd=state.pending_usd,
            retries=self.retries,
        )
        return result


def _input_hash(
    spec: GenSpec, catalog: Catalog, client: LLMClient, engine: Engine = "legacy"
) -> str:
    # 审校模型须预先固定。同一批次可以补充额度或迁移日志，不能混用两套模型的作答。
    routes = [route(client, "strong"), route(client, "mid"), route(client, "light")]
    if engine not in ("legacy", "v2", "v2-four"):
        raise ValueError("未知编译引擎")
    # 与原端点相同的显式档位不改变旧任务身份。S1 的独立配置不影响 legacy。
    if engine != "legacy" and (author := route(client, "strong", "S1/intent.v1")) != routes[0]:
        routes.append(author)
    return content_digest([spec, catalog, CONTRACTS_VERSION, RULES_VERSION, routes, engine])


def compile_scenario(
    spec: GenSpec,
    *,
    catalog: Catalog,
    llm_client: LLMClient,
    workdir: Path,
    run_id: str,
    banned_structural: Collection[str] = (),
    workers: int = 1,
    engine: Engine = "legacy",
) -> CompileResult:
    store = Checkpoints(
        run_directory(workdir, run_id), _input_hash(spec, catalog, llm_client, engine)
    )
    store.archive_outputs()
    run = _Run(spec, catalog, llm_client, run_id, store, workers, engine)
    try:
        if spec.scale == ScaleTier.medium:
            run.settlement_key = local_key(create=True)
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
