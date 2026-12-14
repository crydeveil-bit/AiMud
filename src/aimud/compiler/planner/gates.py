"""轨道 2 预览测量。M2 取图、逐证明核对，随后冷跑完整正式 sim.check。"""

import ctypes
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import Event, Thread, get_ident
from time import perf_counter
from typing import Any

from aimud.compiler.planner.counterexamples import diagnose
from aimud.compiler.planner.intent import Intent, IntentError, validate_intent
from aimud.contracts.analysis import Analysis
from aimud.contracts.config import MEDIUM_SCALE, SMALL_SCALE, release_metrics_config
from aimud.contracts.enums import ScaleTier, Severity
from aimud.contracts.issues import Issue, Report
from aimud.contracts.meta import RULES_VERSION, Catalog
from aimud.contracts.pipeline import StructuralScenario, materialize_structural_preview
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.repair.router import safe_issue_refs
from aimud.sim import check, run_matrix
from aimud.validator import InvestigationPlugin, validate


@dataclass(frozen=True, slots=True)
class Measurement:
    passed: bool
    m2_passed: bool
    m3_passed: bool
    errors: tuple[Issue, ...]
    stats: dict[str, int | float]
    acts: tuple[dict[str, Any], ...]
    m2_seconds: float
    m3_seconds: float
    peak_rss: int | None
    semantic: bool
    diagnostics: dict[str, Any]


class _ProcessMemoryCounters(ctypes.Structure):
    """PSAPI 的 PROCESS_MEMORY_COUNTERS。DWORD 固定 32 位，SIZE_T 跟随指针宽度。"""

    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("PageFaultCount", ctypes.c_uint32),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def _windows_memory() -> tuple[int | None, int | None]:
    """读取当前与峰值工作集，两者的原始单位均为字节。"""
    if sys.platform != "win32":
        return None, None
    try:
        current = ctypes.WinDLL("kernel32").GetCurrentProcess
        current.argtypes = []
        current.restype = ctypes.c_void_p
        query = ctypes.WinDLL("psapi").GetProcessMemoryInfo
        query.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ProcessMemoryCounters), ctypes.c_uint32]
        query.restype = ctypes.c_int32
        counters = _ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        # GetCurrentProcess 返回伪句柄，无需 CloseHandle。
        handle = current()
        if handle and query(handle, ctypes.byref(counters), counters.cb):
            return counters.WorkingSetSize or None, counters.PeakWorkingSetSize or None
    except (AttributeError, OSError):
        pass
    return None, None


def _rss() -> int | None:
    # 同 bench/process_memory.py 的进程 RSS 字节口径。未取到样本时不假报 0。
    try:
        if sys.platform == "win32":
            return _windows_memory()[0]
        if sys.platform == "darwin":
            buf = (ctypes.c_uint64 * 64)()
            if ctypes.CDLL(None).proc_pid_rusage(os.getpid(), 0, buf):
                return None
            return int(buf[8])
        if sys.platform.startswith("linux"):
            return int(Path("/proc/self/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, OSError, ValueError, IndexError):
        return None
    return None


def _peak() -> int | None:
    if sys.platform == "win32":
        return _windows_memory()[1]
    try:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return (peak if sys.platform == "darwin" else peak * 1024) or None
    except (ImportError, OSError):
        return None


def _active(thread_id: int) -> int | None:
    frame = sys._current_frames().get(thread_id)
    while frame is not None:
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
            fields = frame.f_locals
            act = fields.get("act")
            if act is None and "g" in fields and "i" in fields:
                graph = fields["g"]
                i = fields["i"]
                if isinstance(i, int) and 0 <= i < len(graph.nodes):
                    act = graph.act.get(graph.nodes[i][0])
            if isinstance(act, int):
                return act
        frame = frame.f_back
    return None


@contextmanager
def _observe(rows: list[dict[str, Any]]) -> Iterator[None]:
    """对所在工作线程只读采样，避免占用调用方的信号及进程计时器。"""
    caller = get_ident()
    stop = Event()

    def sample() -> None:
        while not stop.wait(0.005):
            act = _active(caller)
            if act is not None and 0 <= act < len(rows) and (rss := _rss()) is not None:
                rows[act]["samples"] += 1
                rows[act]["active_rss"] = max(rss, rows[act]["active_rss"] or 0)

    thread = Thread(target=sample, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


def _samples(
    sc: Scenario,
    analysis: Analysis,
    catalog: Catalog,
    plugin: InvestigationPlugin,
    seed: int,
) -> list[dict[str, Any]]:
    # 额外重放每格的第 0 局；仅作定位样例，绝不回填统计或当作失败轨迹。
    matrix = run_matrix(sc, build_index(sc), analysis, plugin, catalog=catalog, n=1, seed=seed)
    return [
        dict(
            role=role,
            policy=policy,
            entry=ctx.model_dump(mode="json"),
            run=r.run_index,
            ending=r.ending,
            steps=[
                dict(
                    action=log.action,
                    outcome=log.outcome.value,
                    events=log.events_fired,
                    knowledge=log.knowledge_granted,
                    advance=log.act_advanced,
                )
                for log in r.logs
            ],
        )
        for (role, ctx, policy), runs in matrix.items()
        for r in runs
    ]


def _diagnose(
    sc: Scenario, analysis: Analysis | None, errors: tuple[Issue, ...], info: dict[str, Any]
) -> None:
    info["counterexamples"] = [dict(code=e.code, refs=safe_issue_refs(e)) for e in errors[:12]]
    if analysis is not None:
        info["cause"] = asdict(diagnose(sc, errors[0], analysis))
    trace = min((e for e in errors if e.trace), key=lambda e: len(e.trace or []), default=None)
    if trace and trace.trace:
        info["shortest_trace"] = dict(
            code=trace.code,
            refs=safe_issue_refs(trace),
            steps=[step.model_dump(mode="json") for step in trace.trace],
        )


def verify_preview(sc: StructuralScenario, catalog: Catalog, intent: Intent) -> Measurement:
    """结构通过位取正式报告和语义核对的交集。预览永远不能发行。"""
    preview = materialize_structural_preview(sc)
    scale = SMALL_SCALE if sc.meta.scale == ScaleTier.small else MEDIUM_SCALE
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    plugin = InvestigationPlugin(scale)
    rows: list[dict[str, Any]] = [
        dict(id=a.id, samples=0, active_rss=None)
        for a in sorted(sc.structure.acts, key=lambda a: a.order)
    ]
    tm: dict[str, float] = {}
    start_rss = _rss()
    with _observe(rows):
        start = perf_counter()
        m2, analysis = validate(preview, scale, metrics, plugin, catalog, timings=tm)
        m2_seconds = perf_counter() - start
    after_rss = _rss()
    details: dict[str, Any] = {
        "m2_peak_rss": _peak(),
        "retained_delta": after_rss - start_rss
        if start_rss is not None and after_rss is not None
        else None,
        "m2_timings": tm,
        "m2_passed": m2.passed,
        "warnings": [i.code for i in m2.issues if i.severity != Severity.error],
    }
    # validate._stats 与 timings 直接取 g.counts；预算失败也可能保留部分计数。
    stats = dict(m2.stats)
    for row in rows:
        prefix = row["id"] + "."
        for name in ("states", "edges", "synthetic", "synthetic_edges"):
            row[name] = int(stats.get(prefix + name, 0))
        row["seconds"] = sum(
            tm.get(prefix + name, 0.0) for name in ("forward", "reverse", "synth_time")
        )
    semantic = False
    problems: list[Issue] = []
    if analysis is not None:
        details["entries"] = [ctx.model_dump(mode="json") for ctx, _ in analysis.entry_keys]
        try:
            proofs = validate_intent(intent, preview, analysis)
            details["proofs"] = len(proofs)
            semantic = True
        except IntentError as exc:
            problems.extend(exc.issues)
    result: Report = m2
    m3_seconds = 0.0
    if analysis is not None and m2.passed:
        m3_timings: dict[str, float] = {}
        start = perf_counter()
        result = check(preview, catalog=catalog, full_text=False, timings=m3_timings)
        m3_seconds = perf_counter() - start
        details["m3_timings"] = m3_timings
        if not result.passed:
            details["policy_replay_n1"] = _samples(
                preview, analysis, catalog, plugin, metrics.sim_seed
            )
    else:
        details["m3_skipped"] = "M2"
    errors = tuple(i for i in (*result.issues, *problems) if i.severity == Severity.error)
    if errors:
        _diagnose(preview, analysis, errors, details)
    return Measurement(
        passed=result.passed and semantic,
        m2_passed=m2.passed and analysis is not None,
        m3_passed=m2.passed and analysis is not None and result.passed,
        errors=errors,
        stats=dict(result.stats),
        acts=tuple(rows),
        m2_seconds=m2_seconds,
        m3_seconds=m3_seconds,
        peak_rss=_peak(),
        semantic=semantic,
        diagnostics=details,
    )
