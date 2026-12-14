"""固定种子批量评测。首次请求前登记计划，每个种子结束后更新报告。"""

from collections import Counter, deque
from collections.abc import Collection, Sequence
from decimal import Decimal
from pathlib import Path
from time import perf_counter
from typing import Literal

from aimud.contracts.constants import SEED_MAX, ContractModel, FiniteNumber, NonNegInt
from aimud.contracts.llm import BudgetLimitExceeded, LLMClient
from aimud.contracts.meta import Catalog
from aimud.contracts.pipeline import GenSpec, RecentSeedTuple, content_digest
from aimud.llm import DefaultLLMClient
from aimud.orchestrator.checkpoints import Manifest, atomic_write, run_directory
from aimud.orchestrator.meter import restore_cost
from aimud.orchestrator.pipeline import Engine, compile_scenario
from aimud.orchestrator.result import Status


class _Plan(ContractModel):
    engine: Engine = "legacy"
    spec: GenSpec
    catalog_hash: str
    seeds: list[NonNegInt]


class BatchRow(ContractModel):
    seed: NonNegInt
    run_id: str
    status: Status | Literal["unfinished"] = "unfinished"
    stage: str = ""
    error_code: str = ""
    retries: NonNegInt = 0
    cost_usd: FiniteNumber = 0.0
    pending_usd: FiniteNumber = 0.0


class FailureGroup(ContractModel):
    stage: str
    error_code: str
    count: NonNegInt


class BatchReport(ContractModel):
    run_id: str
    planned_seeds: NonNegInt
    unique_frozen_seeds: NonNegInt
    manual_waivers: list[NonNegInt]
    pass_rate: FiniteNumber
    total_cost_usd: FiniteNumber
    pending_usd: FiniteNumber = 0.0
    cost_per_passed_usd: FiniteNumber | None
    wall_seconds: FiniteNumber
    failures: list[FailureGroup]
    runs: list[BatchRow]

    def markdown(self) -> str:
        price = self.cost_per_passed_usd
        lines = [
            f"# 批量生成报告 · {self.run_id}",
            "",
            "| 计划种子 | 自动合格 | 人工豁免 | 自动通过率 |",
            "| ---: | ---: | ---: | ---: |",
            f"| {self.planned_seeds} | {self.unique_frozen_seeds} | {len(self.manual_waivers)} "
            f"| {self.pass_rate:.2%} |",
            "",
            f"- 尚待核对的敞口 {self.pending_usd} USD",
            f"- 全批费用 {self.total_cost_usd} USD",
            f"- 每份合格剧本均摊 {price} USD"
            if price is not None
            else "- 未产生合格剧本，均摊费用无定义",
            f"- 墙钟时间 {self.wall_seconds:.3f} 秒",
            "- 人工豁免不计入自动通过率，未完成种子保留在分母。",
            "",
            "## 失败归因",
            "",
            "| 阶段 | 错误码或状态 | 数量 |",
            "| --- | --- | ---: |",
            *(f"| {f.stage} | {f.error_code} | {f.count} |" for f in self.failures),
            "",
            "## 计划明细",
            "",
            "| 种子 | 状态 | 末阶段 | 重试 | 费用 USD | 人工豁免 |",
            "| ---: | --- | --- | ---: | ---: | --- |",
        ]
        for row in self.runs:
            waived = "是" if row.seed in self.manual_waivers else ""
            lines.append(
                f"| {row.seed} | {row.status} | {row.stage} | {row.retries} | "
                f"{row.cost_usd} | {waived} |"
            )
        return "\n".join(lines) + "\n"


def _publish(
    directory: Path,
    rows: list[BatchRow],
    waived: Collection[int],
    elapsed: float,
) -> BatchReport:
    # 每个计划种子恰占一行。免审种子只单列，不可把一次失败改写成自动通过。
    passed = sum(r.status == "frozen" and r.seed not in waived for r in rows)
    failures = Counter(
        (r.stage or "—", r.error_code or r.status) for r in rows if r.status != "frozen"
    )
    total = sum((Decimal(str(r.cost_usd)) for r in rows), Decimal(0))
    report = BatchReport(
        run_id=directory.name,
        planned_seeds=len(rows),
        unique_frozen_seeds=passed,
        manual_waivers=[r.seed for r in rows if r.seed in waived],
        pass_rate=passed / len(rows),
        total_cost_usd=float(total),
        pending_usd=sum(r.pending_usd for r in rows),
        cost_per_passed_usd=float(total / passed) if passed else None,
        wall_seconds=elapsed,
        failures=[
            FailureGroup(stage=stage, error_code=code, count=count)
            for (stage, code), count in sorted(failures.items())
        ],
        runs=rows,
    )
    atomic_write(directory / "report.json", report.model_dump_json(indent=2).encode())
    atomic_write(directory / "report.md", report.markdown().encode())
    return report


def _register(
    directory: Path, spec: GenSpec, catalog: Catalog, seeds: int | Sequence[int], engine: Engine
) -> _Plan:
    if isinstance(seeds, int):
        if isinstance(seeds, bool) or seeds <= 0 or spec.seed + seeds - 1 > SEED_MAX:
            raise ValueError("种子数量或范围无效")
        seeds = range(spec.seed, spec.seed + seeds)
    if not seeds or len(seeds) != len(set(seeds)):
        raise ValueError("计划种子必须非空且不重复")
    plan = _Plan(engine=engine, spec=spec, catalog_hash=content_digest(catalog), seeds=list(seeds))
    path = directory / "plan.json"
    if path.exists():
        if _Plan.model_validate_json(path.read_bytes()) != plan:
            raise ValueError("该批次已经登记了不同的计划，请更换 run_id")
    else:
        atomic_write(path, plan.model_dump_json(indent=2).encode())
    return plan


def run_batch(
    spec: GenSpec,
    *,
    catalog: Catalog,
    llm_client: LLMClient,
    workdir: Path,
    run_id: str,
    seeds: int | Sequence[int] = 100,
    workers: int = 1,
    engine: Engine = "legacy",
    manual_waivers: Collection[int] = (),
) -> BatchReport:
    """数量表示从 spec.seed 连续取种子，序列则原样登记。人工豁免只用于统计。"""
    started = perf_counter()
    directory = run_directory(workdir, run_id)
    plan = _register(directory, spec, catalog, seeds, engine)
    if not set(manual_waivers).issubset(plan.seeds):
        raise ValueError("人工豁免必须属于本批计划")
    rows = [BatchRow(seed=s, run_id=f"{run_id}-{s}") for s in plan.seeds]
    # 续跑的墙钟时间累计各次实际运行，扣除中断期间的等待。旧行在重验后逐条替换。
    previous = directory / "report.json"
    if previous.exists():
        prior = BatchReport.model_validate_json(previous.read_bytes())
        if [(r.seed, r.run_id) for r in prior.runs] != [(r.seed, r.run_id) for r in rows]:
            raise ValueError("历史报告与计划种子不符")
        started -= prior.wall_seconds
        rows = prior.runs
    # 续跑时先恢复整批账本，防止前面的种子提前花掉后面种子已用的预算。
    if isinstance(llm_client, DefaultLLMClient):
        for i, row in enumerate(rows):
            prior_cost = row.cost_usd
            pending = row.pending_usd
            if (directory.parent / row.run_id).exists():
                path = run_directory(workdir, row.run_id) / "checkpoints.json"
                if path.is_file():
                    manifest = Manifest.model_validate_json(path.read_bytes())
                    prior_cost = max(prior_cost, manifest.spent)
                    pending = max(pending, manifest.pending_usd)
            llm_client.restore_pending(row.run_id, pending)
            paid = restore_cost(llm_client, row.run_id, prior_cost)
            rows[i] = row.model_copy(
                update={"cost_usd": paid, "pending_usd": llm_client.pending_usd(row.run_id)}
            )
    report = _publish(directory, rows, manual_waivers, perf_counter() - started)
    banned = list(spec.banned_fingerprints)
    recent = deque(spec.recent_tuples, maxlen=5)
    structural: set[str] = set()
    for i, row in enumerate(rows):
        current = spec.model_copy(
            update={
                "seed": row.seed,
                "banned_fingerprints": banned.copy(),
                "recent_tuples": list(recent),
            }
        )
        try:
            result = compile_scenario(
                current,
                catalog=catalog,
                llm_client=llm_client,
                workdir=workdir,
                run_id=row.run_id,
                banned_structural=frozenset(structural),
                workers=workers,
                engine=engine,
            )
        except (BudgetLimitExceeded, TimeoutError, KeyboardInterrupt) as exc:
            status = "budget_aborted" if isinstance(exc, BudgetLimitExceeded) else "failed"
            stage, paid = "", row.cost_usd
            if isinstance(llm_client, DefaultLLMClient):
                paid = llm_client.batch.runs.get(row.run_id, paid)
                stage = next(
                    (r.layer for r in reversed(llm_client.logs) if r.run_id == row.run_id), ""
                )
            rows[i] = BatchRow(
                seed=row.seed,
                run_id=row.run_id,
                status="unfinished" if isinstance(exc, KeyboardInterrupt) else status,
                error_code=type(exc).__name__,
                stage=stage,
                cost_usd=paid,
                pending_usd=llm_client.pending_usd(row.run_id)
                if isinstance(llm_client, DefaultLLMClient)
                else 0.0,
            )
            if isinstance(exc, KeyboardInterrupt):
                _publish(directory, rows, manual_waivers, perf_counter() - started)
                raise
        else:
            if (result.run_id, result.seed) != (row.run_id, row.seed):
                raise ValueError("编译结果与登记的种子或运行编号不一致")
            card = result.seed_card
            if card is not None:
                banned.append(card.fingerprint)
                recent.append(
                    RecentSeedTuple(
                        genre_shell=card.genre_shell,
                        anomaly_nature=card.anomaly_nature,
                        emotional_motif=card.emotional_motif,
                    )
                )
            if result.status == "frozen" and result.structural_fingerprint:
                structural.add(result.structural_fingerprint)
            rows[i] = BatchRow(
                seed=row.seed,
                run_id=row.run_id,
                status=result.status,
                stage=result.stage,
                error_code=result.error_code,
                retries=result.retries,
                cost_usd=result.cost_usd,
                pending_usd=llm_client.pending_usd(row.run_id)
                if isinstance(llm_client, DefaultLLMClient)
                else 0.0,
            )
        report = _publish(directory, rows, manual_waivers, perf_counter() - started)
    return report
