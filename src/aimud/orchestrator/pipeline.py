"""G0–G7 编排。所有回退都显式作废下游索引，已落盘的产物可供审计。"""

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
from aimud.compiler.g6_render import RenderJob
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


def _repair_feedback(exc: PatchScopeError | ValidationError | StructuredOutputError) -> str:
    # 补丁异常可能包含模型自造的字段、路径和原始值，不能直接回传。
    if isinstance(exc, PatchScopeError):
        for reason in (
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
        return self.state.l0 + sum(self.state.retries.values())

    def _feedback(self, key: str) -> str:
        if self.state.feedback_target == key:
            return self.state.feedback
        return self.state.scene_feedback.get(key, "")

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
                self._retry(key, str(exc), target=key)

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
        self._retry(
            level,
            "\n".join(f"{i.code} {i.refs} {i.message}" for i in errors[:12]),
            target=directive.target_layer or "",
        )
        affected = set(directive.affected_scenes)
        # 保留累计重试数；新结构和随后的新渲染各自重新计算局部次数。
        for stage in ("L1", "T"):
            if count := self.state.retries.pop(stage, 0):
                self.state.retries["past_repairs"] = (
                    self.state.retries.get("past_repairs", 0) + count
                )
        remove = ["G5", "G5.5", "G6", "G7"]
        if directive.target_layer == "G4":
            self.state.scene_feedback = {f"G4/{scene}": self.state.feedback for scene in affected}
            self.state.feedback = self.state.feedback_target = ""
        elif directive.target_layer != "G5":
            remove.append("G3")
        if level in ("L3", "L4"):
            remove.append("G2")
        if level == "L4":
            remove.append("G1")
        for key in self.state.entries:
            group, _, scene = key.partition("/")
            if (
                directive.target_layer != "G5"
                and group in ("G4", "G6")
                and (level != "L2" or not affected or scene in affected)
            ):
                remove.append(key)
        self.store.invalidate(remove)

    def _repair[T: Scenario | StructuralScenario](self, target: T, errors: list[Issue]) -> T | None:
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
            analysis, errors = self._gates(
                materialize_structural_preview(draft.content), graph.content, False
            )
            if not errors and analysis is not None:
                return graph, draft, analysis
            updated = self._repair(draft.content, errors)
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
        except ValueError as exc:
            self._retry(
                "G6", f"{codes.E_RENDER_INCOMPLETE} {str(exc).splitlines()[0]}", target="G6/global"
            )
            self.store.invalidate(["G6/global"])
            return self._render(graph, draft, analysis)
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
        if prior:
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
                fixed = self._repair(sc, problems)
                if fixed is None:
                    break
                bundle = extract_text_bundle(fixed)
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
    routes = (
        {tier: (ep.adapter, ep.base_url, ep.model_id) for tier, ep in client.config.tiers.items()}
        if isinstance(client, DefaultLLMClient)
        else {}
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
        return run.finish("failed", exc.code, str(exc))
    except ValidationError as exc:
        error = exc.errors(include_input=False, include_context=False)[0]
        return run.finish("failed", codes.issue_code_for(error["type"]), str(error["loc"]))
    except (ValueError, RuntimeError, LookupError, OSError) as exc:
        return run.finish("failed", type(exc).__name__, str(exc).split("\n")[0][:500])
