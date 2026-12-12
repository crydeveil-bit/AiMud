"""对给定剧本跑 validate 并记录规模、耗时与内存。

用法：``uv run python bench/run_validate.py <scenario.json> [--scale s.json]
[--metrics m.json] [--no-memory] [--json]``

耗时与内存分两次运行：第一次不开 tracemalloc（计时），第二次开 tracemalloc（峰值内存）。
Analysis 内存口径：第二次运行中，validate 返回后的 ``tracemalloc`` 当前值，减去
丢弃 Analysis / Report 并 ``gc.collect()`` 之后的当前值（即只被 Analysis 持有的存活对象）。
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any

from aimud.contracts.config import SMALL_METRICS, SMALL_SCALE, MetricsConfig, ScaleConfig
from aimud.contracts.freeze import load_frozen
from aimud.contracts.issues import Report
from aimud.contracts.scenario import Scenario
from aimud.validator.core import _make_plugin, validate

MB = 1024 * 1024


def load_scenario(path: Path) -> Scenario:
    text = path.read_text(encoding="utf-8")
    data = json.loads(text)
    if isinstance(data, dict) and "scenario" in data and "sha256" in data:
        return load_frozen(text).scenario
    return Scenario.model_validate_json(text)


def _stat(report: Report, name: str) -> float | None:
    for n, v in report.stats:
        if n == name:
            return v
    return None


def run_once(
    sc: Scenario, scale: ScaleConfig, metrics: MetricsConfig
) -> tuple[Report, Any, dict[str, float], float]:
    timings: dict[str, float] = {}
    plugin = _make_plugin(sc, scale)
    t0 = time.perf_counter()
    report, analysis = validate(sc, scale, metrics, plugin, timings)
    return report, analysis, timings, time.perf_counter() - t0


def bench(path: Path, scale: ScaleConfig, metrics: MetricsConfig) -> dict[str, Any]:
    sc = load_scenario(path)
    gc.collect()
    report, analysis, timings, total = run_once(sc, scale, metrics)
    res: dict[str, Any] = {
        "scenario": str(path),
        "sha256_12": hashlib.sha256(path.read_bytes()).hexdigest()[:12],
        "scenes": len(sc.scenes),
        "actions": sum(len(s.actions) for s in sc.scenes),
        "flags": len(sc.qualities.flags),
        "knowledge": len(sc.qualities.knowledge),
        "events": len(sc.events),
        "ticks": sc.time.ticks,
        "errors": sorted({i.code for i in report.issues if i.severity.value == "error"}),
        "warnings": sorted({i.code for i in report.issues if i.severity.value != "error"}),
        "state_count": _stat(report, "state_count"),
        "transition_count": _stat(report, "transition_count"),
        "synthetic_state_count": _stat(report, "synthetic_state_count"),
        "total_s": total,
        "timings_s": timings,
        "stats": dict(report.stats),
    }
    if analysis is not None and res["state_count"] is None:
        res["state_count"] = float(analysis.state_count)
    del report, analysis
    gc.collect()
    return res


def bench_memory(path: Path, scale: ScaleConfig, metrics: MetricsConfig) -> dict[str, float]:
    sc = load_scenario(path)
    gc.collect()
    tracemalloc.start()
    base = tracemalloc.get_traced_memory()[0]
    tracemalloc.reset_peak()
    report, analysis, _, _ = run_once(sc, scale, metrics)
    cur, peak = tracemalloc.get_traced_memory()
    out = {"peak_mb": (peak - base) / MB, "retained_mb": (cur - base) / MB}
    del report, analysis
    gc.collect()
    after = tracemalloc.get_traced_memory()[0]
    out["analysis_mb"] = (cur - after) / MB
    tracemalloc.stop()
    return out


def _rss() -> tuple[int, int]:
    """(WorkingSetSize, PeakWorkingSetSize) 字节；仅 Windows（psapi，ctypes，无额外依赖）。"""
    import ctypes
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ps = ctypes.WinDLL("psapi", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    ps.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    if not ps.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
        raise OSError("GetProcessMemoryInfo failed")
    return int(pmc.WorkingSetSize), int(pmc.PeakWorkingSetSize)


def bench_rss(path: Path, scale: ScaleConfig, metrics: MetricsConfig) -> dict[str, float]:
    """轻量内存口径：不开 tracemalloc，用进程工作集（RSS）。

    * ``rss_peak_mb``：进程生命周期内的 PeakWorkingSetSize（含解释器与剧本加载底噪）；
    * ``rss_before_mb``：validate 调用前的 WorkingSetSize；
    * ``rss_after_mb``：validate 返回后（Analysis 仍被持有，Graph 已释放）的 WorkingSetSize；
    * ``rss_analysis_mb`` = after - before，近似 Analysis 占用（含未归还 OS 的碎片，故为近似）。
    同时返回本次（无 tracemalloc 开销）的总耗时。
    """
    sc = load_scenario(path)
    gc.collect()
    before, _ = _rss()
    report, analysis, _, total = run_once(sc, scale, metrics)
    after, peak = _rss()
    out = {
        "rss_before_mb": before / MB,
        "rss_after_mb": after / MB,
        "rss_peak_mb": peak / MB,
        "rss_analysis_mb": (after - before) / MB,
        "rss_run_total_s": total,
    }
    del report, analysis
    return out


def render(res: dict[str, Any]) -> str:
    lines = [f"剧本: {res['scenario']} (sha256[:12]={res['sha256_12']})"]
    lines.append(
        f"规模: 场景 {res['scenes']} / 行为 {res['actions']} / flag {res['flags']} / "
        f"知识 {res['knowledge']} / 事件 {res['events']} / ticks {res['ticks']}"
    )
    lines.append(f"error: {res['errors']}  warning: {res['warnings']}")

    def n(x: float | None) -> str:
        return "-" if x is None else f"{int(x):,}"

    lines.append(
        f"可达状态 {n(res['state_count'])}  转移 {n(res['transition_count'])}  "
        f"合成状态 {n(res['synthetic_state_count'])}"
    )
    lines.append(f"总耗时 {res['total_s']:.2f} s")
    for k, v in res["timings_s"].items():
        lines.append(f"  {k:<28}{v:8.2f} s")
    if "peak_mb" in res:
        lines.append(f"峰值内存(tracemalloc) {res['peak_mb']:.1f} MB")
        lines.append(
            f"validate 返回后保留 {res['retained_mb']:.1f} MB，"
            f"其中 Analysis {res['analysis_mb']:.1f} MB"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario", type=Path)
    ap.add_argument("--scale", type=Path, default=None)
    ap.add_argument("--metrics", type=Path, default=None)
    ap.add_argument("--no-memory", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument(
        "--rss", action="store_true", help="只用进程工作集（RSS）测内存，不用 tracemalloc"
    )
    ap.add_argument("--memory-only", action="store_true", help="只跑 tracemalloc 那一次")
    a = ap.parse_args(argv)
    scale = (
        ScaleConfig.model_validate_json(a.scale.read_text(encoding="utf-8"))
        if a.scale
        else SMALL_SCALE
    )
    metrics = (
        MetricsConfig.model_validate_json(a.metrics.read_text(encoding="utf-8"))
        if a.metrics
        else SMALL_METRICS
    )
    if a.rss or a.memory_only:
        mem: dict[str, Any] = {"scenario": str(a.scenario)}
        if a.rss:
            mem.update(bench_rss(a.scenario, scale, metrics))
        else:
            mem.update(bench_memory(a.scenario, scale, metrics))
        print(json.dumps(mem, ensure_ascii=False, indent=2))
        return 0
    res = bench(a.scenario, scale, metrics)
    if not a.no_memory:
        res.update(bench_memory(a.scenario, scale, metrics))
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2) if a.json else render(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
