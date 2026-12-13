"""单进程、单输入。在 validate 的峰值封存后才可选运行角色矩阵。"""

import argparse
import gc
import json
import platform
import signal
import sys
from pathlib import Path
from time import perf_counter

from process_memory import peak_rss, rss

from aimud.contracts.archetypes.investigation import key_knowledge
from aimud.contracts.config import ACTS_TEST_SCALE, MetricsConfig
from aimud.contracts.enums import ScaleTier
from aimud.contracts.freeze import scenario_sha256
from aimud.contracts.meta import DEFAULT_META_CONFIG, Catalog
from aimud.contracts.migrations import migrate_v1_to_v2
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.sim import run_matrix, verify_matrix
from aimud.sim.metrics import evaluate_metrics
from aimud.sim.release import combine_reports
from aimud.validator import InvestigationPlugin, check_menu_plan, text_checks, validate

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "fixtures"
OUT = ROOT / "bench" / "p1_pre"


def inputs(name):
    if name in ("handwritten", "micro"):
        base = FIX / name
        supp = (base / "migration_v2.json").read_bytes()
        m = migrate_v1_to_v2(
            (base / "scenario.json").read_bytes(),
            supp,
            supp,
            old_scale=(base / "scale.json").read_bytes() if name == "micro" else None,
            old_metrics=(base / "metrics.json").read_bytes() if name == "micro" else None,
            validator_version="2.0.0",
            migrated_at="2026-12-13T00:00:00Z",
        )
        return m.scenario, m.scale, m.metrics, None
    base = FIX / "acts"
    sc = Scenario.model_validate_json((base / "positive_3acts.json").read_bytes())
    catalog = Catalog.model_validate_json((base / "catalog.json").read_bytes())
    if name == "stress":
        from stress_acts import amplify

        sc = amplify(sc)
    metrics = MetricsConfig(tier=ScaleTier.acts_test, thresholds=(), technical=True)
    return sc, ACTS_TEST_SCALE, metrics, catalog


def matrix(sc, plugin, analysis, report, metrics, catalog):
    idx = build_index(sc)
    config = DEFAULT_META_CONFIG
    catalog = catalog or Catalog(version=config.version, items=[])
    opts = dict(catalog=catalog, n=metrics.sim_runs, seed=metrics.sim_seed)
    records = run_matrix(sc, idx, analysis, plugin, **opts)
    verify_matrix(sc, records, **opts)
    keys = key_knowledge(sc)
    scoring = tuple(k.id for k in sc.qualities.knowledge if k.id in keys and not k.summary_of)
    m3 = evaluate_metrics(sc, idx, records, metrics, config=config, key_knowledge_ids=scoring)
    return combine_reports(
        report,
        m3,
        metrics,
        menu=check_menu_plan(sc, idx, analysis),
        text=text_checks(sc, idx, analysis, lengths_only=metrics.technical),
    )


def measure(name, simulate):
    sc, scale, metrics, catalog = inputs(name)
    plugin = InvestigationPlugin(scale)
    timings = {}
    acts = sorted(sc.structure.acts, key=lambda a: a.order)
    observed = [0] * len(acts)
    samples = [0] * len(acts)

    def sample(signum, frame):
        # 采样各源幕活动时的整进程 RSS，同驻页不作加法。短幕可能无采样。
        while frame:
            if frame.f_code.co_name in (
                "search",
                "_propagate",
                "solve",
                "rescue",
                "classify_doomed",
            ):
                local = frame.f_locals
                act = local.get("act")
                if act is None and "i" in local:
                    g = local["g"]
                    act = g.act[g.nodes[local["i"]][0]]
                if isinstance(act, int):
                    samples[act] += 1
                    observed[act] = max(observed[act], rss())
                return
            frame = frame.f_back

    gc.collect()
    start = rss()
    signal.signal(signal.SIGPROF, sample)
    interval = 0.0005 if name == "positive" else 0.01
    signal.setitimer(signal.ITIMER_PROF, interval, interval)
    try:
        t0 = perf_counter()
        report, analysis = validate(sc, scale, metrics, plugin, catalog, timings=timings)
        elapsed = perf_counter() - t0
    finally:
        signal.setitimer(signal.ITIMER_PROF, 0)
    peak = peak_rss()
    gc.collect()
    retained = rss() - start
    if not analysis:
        raise ValueError(report.issues)
    # 单列全图实测增量和按幕分解。节点列、边列按各自所占分量分摊，避免重复计算驻留对象。
    g = analysis._g
    arc_bytes = sum(map(sys.getsizeof, (g.leaves, g.targets, g.doom, g.timeout_mask)))
    rows = []
    for i, act in enumerate(acts):
        c = g.counts[i]
        size = round(
            (retained - arc_bytes) * c.states / len(g.nodes) + arc_bytes * c.edges / len(g.targets)
        )
        rows.append(
            dict(
                id=act.id,
                states=c.states,
                synthetic=c.synthetic,
                edges=c.edges,
                synthetic_edges=c.synthetic_edges,
                seconds=c.forward + c.reverse + c.synth_time,
                samples=samples[i],
                active_rss=observed[i] or None,
                retained_estimate=size,
            )
        )
    result = dict(
        system=platform.platform(),
        python=platform.python_version(),
        scenario_sha256=scenario_sha256(sc),
        acts=rows,
        timings=timings,
        elapsed=elapsed,
        shared=elapsed - sum(r["seconds"] for r in rows),
        start_rss=start,
        peak_rss=peak,
        retained_delta=retained,
        bytes_per_state=retained / analysis.state_count,
        issues=[i.code for i in report.issues],
    )
    data = json.dumps(result, ensure_ascii=False, indent=2)
    OUT.mkdir(exist_ok=True)
    (OUT / f"{name}-bench.json").write_text(data + "\n", encoding="utf-8")
    print(data, flush=True)
    if simulate:
        merged = matrix(sc, plugin, analysis, report, metrics, catalog)
        (OUT / f"{name}-v2.json").write_text(
            merged.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        print("matrix", merged.scenario_id, [i.code for i in merged.issues], flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("name", choices=("micro", "handwritten", "positive", "stress"))
    p.add_argument("--matrix", action="store_true")
    args = p.parse_args()
    measure(args.name, args.matrix)
