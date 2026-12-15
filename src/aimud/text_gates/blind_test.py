"""每题九次配对的独立作答，输入只含当时玩家实际能看到的文字。"""

import json
import math
from dataclasses import dataclass
from functools import lru_cache
from random import Random

from pydantic import Field, create_model

from aimud.contracts.analysis import Analysis
from aimud.contracts.archetypes.investigation import ChoicePoint
from aimud.contracts.constants import ContractModel, NonNegInt
from aimud.contracts.enums import Severity
from aimud.contracts.hashing import stable_hash
from aimud.contracts.issues import M_BLIND_INFERENCE_FAIL, M_OPTION_LEAK, Issue
from aimud.contracts.llm import LLMClient
from aimud.contracts.pipeline import BlindInferenceSummary, BlindInferenceTrial, content_digest
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import ScenarioIndex
from aimud.llm import load_prompt
from aimud.text_gates.dispatch import CallSite, at_call, ordered
from aimud.text_gates.witness import Witness, build_witnesses

N_TRIALS = 9


class BlindPick(ContractModel):
    pick: NonNegInt


@lru_cache(maxsize=32)
def _schema(size: int) -> type[BlindPick]:
    return create_model("BlindPick", __base__=BlindPick, pick=(NonNegInt, Field(lt=size)))


@dataclass(frozen=True)
class BlindReport:
    trials: tuple[BlindInferenceTrial, ...]
    summaries: tuple[BlindInferenceSummary, ...]
    issues: tuple[Issue, ...]


def binomial_tail(hits: int, n: int, m: int) -> float:
    """H0 为均匀随机选 m 个选项之一。分子分母均用整数求和。"""
    if m < 3 or n < 1 or not 0 <= hits <= n:
        raise ValueError("无效的候选数、试验数或命中数")
    numerator: int = sum(math.comb(n, k) * (m - 1) ** (n - k) for k in range(hits, n + 1))
    denominator: int = m**n
    return numerator / denominator


def wilson_lower(hits: int, n: int) -> float:
    if n < 1 or not 0 <= hits <= n:
        raise ValueError("无效的试验数或命中数")
    z = 1.959963984540054
    p = hits / n
    return max(
        0.0,
        (p + z * z / (2 * n) - z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n))
        / (1 + z * z / n),
    )


def run_paired_trials(
    cp: ChoicePoint,
    witness: Witness,
    *,
    seed: int,
    llm_client: LLMClient,
    run_id: str,
    workers: int = 1,
    confirm: bool = False,
) -> BlindReport:
    m = len(cp.candidates)
    if len(witness.labels) != m or m < 3 or sum(c.is_correct for c in cp.candidates) != 1:
        raise ValueError("候选与见证不符")
    version, prompt = load_prompt("M12a", "confirm" if confirm else "blind", 1)

    # 同一题任一相关文字改变，两组九对一起失效。相同排列也不能合并试次。
    materials = content_digest([witness.knowledge_ids, witness.notes, witness.labels])
    # 均衡正确项的展示位置，避免固定位置偏好被误判为文案泄题。
    correct_idx = next(j for j, c in enumerate(cp.candidates) if c.is_correct)
    targets = [i % m for i in range(N_TRIALS)]
    Random(stable_hash(seed, cp.id, "positions")).shuffle(targets)
    orders = []
    for i, position in enumerate(targets):
        others = [j for j in range(m) if j != correct_idx]
        Random(stable_hash(seed, cp.id, i)).shuffle(others)
        others.insert(position, correct_idx)
        orders.append(tuple(others))

    def choose(job: tuple[int, str]) -> int:
        index, group = job
        payload: dict[str, object] = {"options": [witness.labels[j] for j in orders[index]]}
        if group == "notes":
            payload["notes"] = witness.notes
        with at_call(CallSite(cp.id, seed, witness.path_hash, materials, index, group)):
            return llm_client.generate_structured(
                _schema(m),
                run_id=run_id,
                layer="G7",
                tier="strong" if confirm else "mid",
                system_prompt=prompt,
                user_prompt=json.dumps(payload, ensure_ascii=False),
                prompt_version=version,
            ).parsed.pick

    jobs = [(i, group) for i in range(N_TRIALS) for group in ("notes", "options")]
    picks = ordered(jobs, choose, workers)
    trials = [
        BlindInferenceTrial(
            choice_point_id=cp.id,
            trial_index=i,
            permutation=perm,
            with_notes_pick=picks[2 * i],
            options_only_pick=picks[2 * i + 1],
            correct_position=perm.index(correct_idx),
        )
        for i, perm in enumerate(orders)
    ]
    hits = sum(t.with_notes_pick == t.correct_position for t in trials)
    control = sum(t.options_only_pick == t.correct_position for t in trials)
    passed = binomial_tail(hits, N_TRIALS, m) <= 0.05 and hits >= control + 2
    leak = binomial_tail(control, N_TRIALS, m) <= 0.05
    summary = BlindInferenceSummary(
        choice_point_id=cp.id,
        n_trials=N_TRIALS,
        with_notes_hits=hits,
        options_only_hits=control,
        with_notes_ci_low=wilson_lower(hits, N_TRIALS),
        options_only_ci_low=wilson_lower(control, N_TRIALS),
        passed_inference=passed,
        flagged_option_leak=leak,
    )
    findings = []
    if not passed:
        findings.append(
            Issue(
                code=M_BLIND_INFERENCE_FAIL,
                layer="MODEL",
                severity=Severity.error,
                message=f"有笔记命中 {hits}/9，仅候选命中 {control}/9，未通过配对盲测",
                refs=[cp.id],
            )
        )
    if leak:
        findings.append(
            Issue(
                code=M_OPTION_LEAK,
                layer="MODEL",
                severity=Severity.error,
                message=f"仅候选命中 {control}/9，显著高于随机",
                refs=[cp.id],
            )
        )
    return BlindReport(tuple(trials), (summary,), tuple(findings))


def run_blind_inference(
    sc: Scenario,
    idx: ScenarioIndex,
    analysis: Analysis,
    *,
    llm_client: LLMClient,
    run_id: str,
    workers: int = 1,
) -> BlindReport:
    witnesses = build_witnesses(sc, idx, analysis)
    reports = [
        run_paired_trials(
            cp,
            witnesses[cp.id],
            seed=sc.meta.seed,
            llm_client=llm_client,
            run_id=run_id,
            workers=workers,
        )
        for cp in sc.structure.archetype_data.choice_points
    ]
    return BlindReport(
        tuple(t for r in reports for t in r.trials),
        tuple(s for r in reports for s in r.summaries),
        tuple(i for r in reports for i in r.issues),
    )


def confirm_controls(
    sc: Scenario,
    idx: ScenarioIndex,
    analysis: Analysis,
    locked: set[str],
    *,
    llm_client: LLMClient,
    run_id: str,
    workers: int = 1,
) -> list[BlindReport]:
    """只补测锁位的对照，绝不以复测覆盖正式不通过的九对。"""
    version, prompt = load_prompt("M12a", "confirm", 1)
    # 先作三次有唯一直接线索的校准，轮换正确位置。不合格直接停止，无需再请求整批。
    for position in range(3):
        options = ["取出破损的凭证", "取出空白的凭证"]
        options.insert(position, "取出盖有圆章的凭证")
        with at_call(CallSite("control-calibration", trial=position, group="calibration")):
            reply = llm_client.generate_structured(
                _schema(3),
                run_id=run_id,
                layer="G7",
                tier="strong",
                system_prompt=prompt,
                user_prompt=json.dumps(
                    {"options": options, "notes": ["只接收盖有圆章的凭证。"]}, ensure_ascii=False
                ),
                prompt_version=version,
            )
        if reply.parsed.pick != position:
            return []
    witnesses = build_witnesses(sc, idx, analysis)
    return [
        run_paired_trials(
            cp,
            witnesses[cp.id],
            seed=sc.meta.seed,
            llm_client=llm_client,
            run_id=run_id,
            workers=workers,
            confirm=True,
        )
        for cp in sc.structure.archetype_data.choice_points
        if cp.id in locked
    ]
