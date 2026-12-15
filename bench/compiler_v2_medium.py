"""三幕离线预检。uv run python bench/compiler_v2_medium.py [--stress] [--output FILE]

固定 v2、medium、D2、seed=1、workers=4。仅将模型替换为本地 SSE 答卷，
经生产适配器、预算预占、结构化重试、全部编译门、冻结、投影和重放。
"""

import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from itertools import groupby
from pathlib import Path
from statistics import mean, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from aimud.compiler.planner.gates import _peak
from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.effects import AdvanceAct
from aimud.contracts.llm import LLMConfig, ProviderEndpoint
from aimud.contracts.meta import RULES_VERSION
from aimud.contracts.pipeline import GenSpec
from aimud.llm import DefaultLLMClient
from aimud.llm.budget import upper_cost
from aimud.orchestrator import compile_scenario
from aimud.orchestrator.diagnostics import replay
from aimud.validator import InvestigationPlugin, validate

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / "docs/reports/live-compile-2026-12-14/v2-live-small-s1-frozen"
WORKERS = 4
CNY_PER_USD = 7.24  # 任务书 ¥2.12 / $0.293，固定换算，不查实时汇率
RATES = dict(input_usd_per_mtok=0.30, cache_read_usd_per_mtok=0.006, output_usd_per_mtok=1.20)
S1 = "S1/intent.v1"
JOINT = "G6/joint.v1"
RENDER = "G6/render.v2"
BLIND = "M12a/blind.v1"
M8 = "M8/patch.v2"
M9 = "M9/critic.v1"


def compact(item):
    return json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode()


def usd(inputs, outputs, cached=0):
    return (
        (inputs - cached) * RATES["input_usd_per_mtok"]
        + cached * RATES["cache_read_usd_per_mtok"]
        + outputs * RATES["output_usd_per_mtok"]
    ) / 1_000_000


def historical():
    """按 call_id、attempt 连接明细，以全部历史账单逐笔核对单价。"""
    events = [json.loads(row) for row in (LIVE / "events.jsonl").read_bytes().splitlines()]
    prompts = {r["request"]: r["prompt"] for r in events if r["event"] == "request"}
    wires = {
        (r["call_id"], r["attempt"]): r
        for r in events
        if r["event"] == "transport" and r["phase"] == "attempt"
    }
    rows = defaultdict(list)
    for r in events:
        if r["event"] == "attempt":
            amount = usd(r["input_tokens"], r["output_tokens"], r["cache_read_tokens"])
            if abs(amount - r["cost_usd"]) > 1e-10:
                raise ValueError("实盘单价与归档账单不符")
            wire = wires[r["call_id"], r["attempt"]]
            rows[prompts[r["request"]]].append({**wire, **r})
    return rows


def projection(samples, history, calls):
    """各类请求按历史输入 token/HTTP 字节比估算。输出以同类成功调用均值计，
    S1 按答卷体积放大，联合共写按标签和独立笔记槽数放大。截断按当次上限计。
    """
    old = json.loads(next(LIVE.glob("G1-*.json")).read_bytes())["content"]
    questions = old["intent"]["questions"]
    notes = {obs["knowledge"] for q in questions for obs in q["observations"]}
    scale = {
        S1: max(1, samples[S1][0]["output_bytes"] / len(compact(old))),
        JOINT: mean(r["slots"] for r in samples[JOINT])
        / (sum(len(q["candidates"]) for q in questions) + len(notes)),
    }
    by_prompt = {}
    for name, group in samples.items():
        # 独立配置无实盘样本。复测按旧盲测的输入密度和输出均值估算。
        original = BLIND if name == "M12a/confirm.v1" else name
        ok = [r for r in history[original] if r["status"] == "ok"]
        ratio = sum(r["input_tokens"] for r in ok) / sum(r["request_bytes"] for r in ok)
        # 首次请求不能套用 length 重发的高前缀命中率。
        cache_rate = {}
        for retry in (False, True):
            batch = [r for r in history[original] if (r["attempt"] > 1) == retry]
            cache_rate[retry] = sum(r["cache_read_tokens"] for r in batch) / max(
                1, sum(r["input_tokens"] for r in batch)
            )
        success_tokens = round(mean(r["output_tokens"] for r in ok) * scale.get(name, 1))
        inputs = outputs = cached = 0
        for r in group:
            tokens = round(r["http_bytes"] * ratio)
            generated = r["limit"] if r["truncated"] else success_tokens
            inputs += tokens
            outputs += generated
            cached += round(tokens * cache_rate[r["retry"]])
            r["cold"] = usd(tokens, generated)
        by_prompt[name] = dict(
            input_tokens=inputs,
            output_tokens=outputs,
            per_success_tokens=success_tokens,
            cold_usd=usd(inputs, outputs),
            cached_usd=usd(inputs, outputs, cached),
        )
    # 连续同类请求之外各阶段串行。在每段末累计冷费用上，加上最多四个未结算
    # 请求的「预占 - 冷费用」最大差额，保守覆盖不同的线程调度与 M8 后复审。
    queues = {name: iter(rows) for name, rows in samples.items()}
    spent = peak = 0
    for name, batch in groupby(calls, key=lambda c: c.prompt_version):
        window = [next(queues[name]) for _ in batch]
        concurrent = 1 if name in (S1, M8, M9) else WORKERS
        spent += sum(r["cold"] for r in window)
        excess = sorted((max(0, r["reserve"] - r["cold"]) for r in window), reverse=True)
        peak = max(peak, spent + sum(excess[:concurrent]))
    cold = sum(r["cold_usd"] for r in by_prompt.values())
    cached = sum(r["cached_usd"] for r in by_prompt.values())
    p75 = quantiles([r["output_tokens"] for r in history[RENDER]], n=4, method="inclusive")[2]
    extra = usd(0, (p75 - by_prompt[RENDER]["per_success_tokens"]) * len(samples[RENDER]))
    slow = min(r["output_tokens"] * 1000 / r["latency_ms"] for r in history[M9])
    return dict(
        projection=by_prompt,
        cold_usd=cold,
        cold_cny=cold * CNY_PER_USD,
        cached_usd=cached,
        cached_cny=cached * CNY_PER_USD,
        render_p75_cold_usd=cold + extra,
        render_p75_cold_cny=(cold + extra) * CNY_PER_USD,
        budget_with_inflight_usd=peak,
        m9_half_speed_sec=max(r["limit"] for r in samples[M9]) * 2 / slow,
    )


class Probe(DefaultLLMClient):
    def __init__(self, log_dir, key, offline, stress):
        tiers = {
            tier: ProviderEndpoint(
                adapter="openai_compatible",
                base_url="https://offline.invalid",
                api_key_env=key,
                model_id="deepseek-flash",
                structured_mode="json_object",
                stream=True,
                stream_deadline_sec=480,
                thinking="enabled" if effort else "disabled",
                reasoning_effort=effort,
                max_tokens=32768,
                **RATES,
            )
            for tier, effort in [("strong", "high"), ("mid", "low"), ("light", None)]
        }
        config = LLMConfig(
            tiers=tiers, log_dir=str(log_dir), run_budget_usd=0.6, batch_budget_usd=1
        )
        super().__init__(config, transport=self._reply)
        self.offline = offline
        self.stress = stress
        self.repaired = False
        self.calls = []
        self.samples = defaultdict(list)

    def _send(self, endpoint, req):
        self._local.request = req
        return super()._send(endpoint, req)

    def _answer(self, req, data):
        if req.prompt_version == M8:
            assert self.stress and data["scope"] == "global"
            self.repaired = True
            return dict(
                scope="global",
                mode="text_only",
                ops=[
                    dict(
                        op="set_text_slot",
                        slot=label["action"] + "/label",
                        variant_index=label["variant_index"],
                        text=label["text"].replace("选定", "确定"),
                    )
                    for question in data["diagnostics"]["questions"]
                    for label in question["labels"]
                ],
            )
        if req.prompt_version == M9:
            return {"issues": [], "summary": "仅验证审校传输与格式。"}
        answer = self.offline(req)
        if self.stress and not self.repaired and req.prompt_version == BLIND and "notes" in data:
            answer["pick"] = (answer["pick"] + 1) % len(data["options"])
        return answer

    def _reply(self, http, timeout):
        req = self._local.request
        wire = json.loads(http.data)
        assert wire["response_format"]["type"] == "json_object" and wire["stream"]
        name = req.prompt_version
        data, _ = json.JSONDecoder().raw_decode(req.user_prompt)
        truncated = self.stress and name in (M8, M9) and req.attempt < 3
        payload = b"" if truncated else compact(self._answer(req, data))
        sample = dict(
            user_bytes=len(req.user_prompt.encode()),
            http_bytes=len(http.data),
            output_bytes=len(payload),
            limit=wire["max_tokens"],
            reserve=upper_cost(self.config.tiers[req.tier], len(http.data), wire["max_tokens"]),
            retry=req.attempt > 1,
            truncated=truncated,
            scope=data.get("scope", ""),
            slots=len(data.get("target", data).get("slots", ())) + len(data.get("fixed_slots", ())),
        )
        with self.batch.lock:
            self.calls.append(req)
            self.samples[name].append(sample)
        # 合成答卷不伪造计费。估算单列，用真实 HTTP 请求体和历史计费率复算。
        chunk = dict(
            choices=[
                dict(
                    delta=dict(content=payload.decode()),
                    finish_reason="length" if truncated else "stop",
                )
            ],
            usage=dict(prompt_tokens=0, completion_tokens=0),
        )
        return 200, b"data: " + compact(chunk) + b"\n\ndata: [DONE]\n\n"


def validate_full(sc, catalog):
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    times = {}
    start = perf_counter()
    report, graph = validate(
        sc, MEDIUM_SCALE, metrics, InvestigationPlugin(MEDIUM_SCALE), catalog, timings=times
    )
    elapsed = perf_counter() - start
    assert report.passed and graph is not None
    stats = dict(report.stats)
    return dict(
        seconds=elapsed,
        states=stats["state_count"],
        edges=stats["edge_count"],
        acts={
            act.id: dict(
                states=stats[f"{act.id}.states"],
                edges=stats[f"{act.id}.edges"],
                seconds=sum(
                    times.get(f"{act.id}.{phase}", 0)
                    for phase in ("forward", "reverse", "synth_time")
                ),
            )
            for act in sc.structure.acts
        },
    )


def measure(folder, key, stress):
    # 复用原样本替身和运行时回放断言，不在产品代码中导入测试模块。
    sys.path.insert(0, str(ROOT / "tests"))
    try:
        from compiler.sample import CATALOG
        from orchestrator.test_v2 import Offline, play_to_end
    finally:
        sys.path.pop(0)
    spec = GenSpec(scale="medium", difficulty="D2", seed=1, catalog_version=CATALOG.version)
    client = Probe(folder / "logs", key, Offline(spec, blind_limit=8192), stress)
    run = folder / "medium"
    start = perf_counter()
    result = compile_scenario(
        spec,
        catalog=CATALOG,
        engine="v2",
        workers=WORKERS,
        run_id=run.name,
        workdir=folder,
        llm_client=client,
    )
    elapsed = perf_counter() - start
    if result.status != "frozen":
        raise RuntimeError(f"{result.stage} {result.error_code} {result.message}")
    play_to_end(run, result, client)
    sc = result.frozen.scenario
    events = replay(run)

    def passed(name):
        gate = next(r for r in reversed(events) if r.get("gate") == name and r["verdict"] == "pass")
        return json.loads((run / "private" / (gate["artifact"] + ".json")).read_bytes())

    stats = dict(passed("M3")["report"]["stats"])
    global_job = next(
        json.loads(req.user_prompt)
        for req in client.calls
        if req.prompt_version == RENDER and json.loads(req.user_prompt)["scope"] == "global"
    )
    grants = {
        row["knowledge"]: sum(bool(src["observations"]) for src in row["sources"])
        for row in global_job["fixed_slots"]
        if "knowledge" in row
    }
    m2 = validate_full(sc, CATALOG)
    choices = {cp.id: cp for cp in sc.structure.archetype_data.choice_points}
    scenes = {scene.id: scene for scene in sc.scenes}
    return dict(
        platform=sys.platform,
        stress=stress,
        elapsed=elapsed,
        peak_rss_bytes=_peak(),
        m2=m2,
        scenario_bytes=len(sc.model_dump_json(by_alias=True).encode()),
        previous_critic_bytes=len(
            sc.model_dump_json(by_alias=True, exclude_defaults=True).encode()
        ),
        blind_positions=passed("blind")["positions"],
        global_journal_sources=grants,
        p95=stats["turn_chars_p95"],
        release_eligible=stats["release_eligible"],
        acts=[act.id for act in sc.structure.acts if act.goal_text],
        scenes=Counter(scene.kind for scene in sc.scenes),
        codex=len(sc.codex_entries),
        overlays=len(sc.overlays),
        knowledge=len(sc.qualities.knowledge),
        advance_act=sum(
            isinstance(e, AdvanceAct)
            for scene in sc.scenes
            for a in scene.actions
            for _, block in a.outcomes
            for e in block.effects
        ),
        questions=[
            dict(
                id=q["id"],
                stage=choices[q["id"]].stage,
                act=scenes[choices[q["id"]].scene].act,
                notes=q["prefix"]["journals"],
                evidence=list(q["evidence"]),
            )
            for q in sorted(
                (
                    q
                    for req in client.calls
                    if req.prompt_version == JOINT
                    for q in json.loads(req.user_prompt)["candidate_groups"]
                ),
                key=lambda q: list(choices).index(q["id"]),
            )
        ],
        **projection(client.samples, historical(), client.calls),
        billed_usd=result.cost_usd,
        peak_reserve_usd=max(e["reserved_usd"] for e in events if e.get("phase") == "reserved"),
        by_prompt={
            name: dict(
                requests=len(rows),
                logical_calls=sum(not r["retry"] for r in rows),
                max_reserve_usd=max(r["reserve"] for r in rows),
                limits=[r["limit"] for r in rows] if name in (M8, M9) else rows[0]["limit"],
                max_user_bytes=max(r["user_bytes"] for r in rows),
                max_http_bytes=max(r["http_bytes"] for r in rows),
                max_output_bytes=max(r["output_bytes"] for r in rows),
                total_http_bytes=sum(r["http_bytes"] for r in rows),
                max_slots=max(r["slots"] for r in rows),
                largest=max(rows, key=lambda r: r["http_bytes"])["scope"],
            )
            for name, rows in sorted(client.samples.items())
        },
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stress", action="store_true", help="三题盲测失败并让 M8、M9 各截断两次")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="medium-") as directory:
        key = "AIMUD_OFFLINE_" + uuid4().hex
        env = {key: uuid4().hex, "AIMUD_SETTLEMENT_KEY_FILE": str(Path(directory) / "issuer.key")}
        with patch.dict(os.environ, env):
            result = measure(Path(directory), key, args.stress)
    body = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(body, encoding="utf-8", newline="\n")
    else:
        print(body, end="")


if __name__ == "__main__":
    main()
