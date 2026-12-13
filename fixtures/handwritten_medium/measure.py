"""从仓库根目录执行 uv run python -m fixtures.handwritten_medium.measure。"""

import gc
import json
import platform
import signal
from pathlib import Path
from time import perf_counter

from bench.process_memory import peak_rss, rss

from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.freeze import scenario_sha256
from aimud.contracts.meta import RULES_VERSION, Catalog
from aimud.contracts.scenario import Scenario
from aimud.validator import InvestigationPlugin, validate


def measure():
    root = Path(__file__).resolve().parent
    sc = Scenario.model_validate_json((root / "scenario.json").read_bytes())
    catalog = Catalog.model_validate_json((root.parent / "catalog/v1.frozen.json").read_bytes())
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    plugin = InvestigationPlugin(MEDIUM_SCALE)
    acts = sorted(sc.structure.acts, key=lambda a: a.order)
    peaks = [0] * len(acts)
    samples = [0] * len(acts)
    timings = {}

    def sample(signum, frame):
        # 与 bench/run_p1_pre.py 一样，按当前源幕归属进程 RSS 样本。
        while frame:
            if frame.f_globals.get("__name__") in {
                "aimud.validator.search",
                "aimud.validator.properties",
            } and frame.f_code.co_name in {
                "search",
                "_propagate",
                "solve",
                "_early",
                "rescue",
                "classify_doomed",
            }:
                local = frame.f_locals
                act = local.get("act")
                if act is None and "g" in local and "i" in local:
                    graph = local["g"]
                    act = graph.act[graph.nodes[local["i"]][0]]
                if isinstance(act, int):
                    samples[act] += 1
                    peaks[act] = max(peaks[act], rss())
                return
            frame = frame.f_back

    gc.collect()
    previous = signal.signal(signal.SIGPROF, sample)
    signal.setitimer(signal.ITIMER_PROF, 0.005, 0.005)
    try:
        start = perf_counter()
        report, analysis = validate(sc, MEDIUM_SCALE, metrics, plugin, catalog, timings=timings)
        elapsed = perf_counter() - start
    finally:
        signal.setitimer(signal.ITIMER_PROF, 0)
        signal.signal(signal.SIGPROF, previous)
    peak = peak_rss()
    if not report.passed or analysis is None:
        raise ValueError(report.issues)
    if not all(samples):
        raise RuntimeError("未能采集每一幕的 RSS，请检查采样周期和校验器调用栈")
    rows = []
    for i, act in enumerate(acts):
        rows.append(
            {
                "id": act.id,
                "states": analysis.act_state_counts[i],
                "synthetic": analysis.act_synthetic_counts[i],
                "seconds": sum(
                    timings[f"{act.id}.{p}"] for p in ("forward", "reverse", "synth_time")
                ),
                "samples": samples[i],
                "active_peak_rss_bytes": peaks[i],
            }
        )
    return {
        "system": platform.platform(),
        "python": platform.python_version(),
        "scenario_sha256": scenario_sha256(sc),
        "acts": rows,
        "validate_seconds": elapsed,
        "shared_seconds": elapsed - sum(row["seconds"] for row in rows),
        "peak_rss_bytes": peak,
    }


if __name__ == "__main__":
    print(json.dumps(measure(), indent=2))
