"""正式预览测量的通过、拒绝、未运行与实际策略样例。"""

import json

from aimud.compiler.planner.fixtures import load_intent
from aimud.compiler.planner.gates import verify_preview
from aimud.contracts import issues
from aimud.contracts.meta import Catalog
from aimud.contracts.pipeline import materialize_structural_preview
from aimud.sim import check

from .cases import ROOT, post_cases
from .test_lowering import draft

CATALOG = Catalog.model_validate_json((ROOT / "catalog/v1.frozen.json").read_bytes())


def test_preview_matches_official_structure_report():
    sc = draft(1)
    measured = verify_preview(sc, CATALOG, load_intent(1))
    expected = check(materialize_structural_preview(sc), catalog=CATALOG, full_text=False)
    assert measured.passed and measured.semantic and measured.m2_passed and measured.m3_passed
    assert not measured.errors and measured.stats == dict(expected.stats)
    assert measured.stats["release_eligible"] == 0 and "turn_chars_p95" not in measured.stats
    assert measured.m2_seconds > 0 and measured.m3_seconds > 0 and measured.peak_rss > 0
    (act,) = measured.acts
    assert act["seconds"] > 0
    for metric in ("states", "edges", "synthetic", "synthetic_edges"):
        assert act[metric] == measured.stats[act["id"] + "." + metric]
    assert measured.diagnostics["proofs"] == 2
    json.dumps(measured.diagnostics)


def test_static_rejection_and_m2_counterexamples():
    cases = dict(post_cases())
    for name in ("reset", "bypass", "preempt"):
        fault = cases[name]
        measured = verify_preview(fault.source, CATALOG, load_intent(1))
        assert not measured.passed and not measured.m2_passed and not measured.m3_passed
        assert measured.m3_seconds == 0 and measured.diagnostics["m3_skipped"] == "M2"
        assert fault.code in {e.code for e in measured.errors}
        if name == "reset":
            assert measured.acts[0]["states"] == 0 and measured.acts[0]["samples"] == 0
        elif name == "bypass":
            assert measured.diagnostics["shortest_trace"]["steps"][-1]["action"] == fault.owner
        else:
            assert "EV_t1" in measured.diagnostics["cause"]["owners"]
        json.dumps(measured.diagnostics)


def test_replay_for_m3_rejection_is_separate_from_full_matrix():
    case = dict(post_cases())["density"]
    measured = verify_preview(case.source, CATALOG, load_intent(1))
    assert not measured.passed and measured.m2_passed and not measured.m3_passed
    assert measured.stats["option_density"] == 8
    assert case.code in {e.code for e in measured.errors}
    runs = measured.diagnostics["policy_replay_n1"]
    assert len(runs) == 15 and all(r["run"] == 0 and r["steps"] and r["ending"] for r in runs)
    assert any(r["policy"] == "informed" and r["role"] == "baseline" for r in runs)
    json.dumps(measured.diagnostics)


def test_intent_conflict_does_not_change_actual_metrics():
    measured = verify_preview(draft(1), CATALOG, load_intent(3))
    assert measured.m2_passed and measured.m3_passed
    assert not measured.passed and not measured.semantic
    assert [e.code for e in measured.errors] == [issues.E_CP_COUNT]


def test_planner_import_without_posix_resource():
    import subprocess
    import sys

    # Windows 无 resource。新进程中阻止导入，避免已加载的模块遮蔽导入错误。
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.modules['resource']=None; import aimud.compiler.planner.__main__",
        ],
        check=True,
    )


def test_windows_memory_api_and_missing_samples(monkeypatch):
    import ctypes
    from types import SimpleNamespace
    from unittest.mock import Mock

    from aimud.compiler.planner import gates

    monkeypatch.setattr(gates, "sys", SimpleNamespace(platform="win32"))
    handle = ctypes.c_void_p(-1).value
    width = ctypes.sizeof(ctypes.c_size_t)
    current = (1 << 33) + 1024 if width == 8 else 1024
    peak = current + 4096

    def read(process, ptr, size):
        row = ctypes.cast(ptr, ctypes.POINTER(gates._ProcessMemoryCounters)).contents
        assert process == handle
        assert row.cb == size == 8 + 8 * width
        row.WorkingSetSize = current
        row.PeakWorkingSetSize = peak
        row.PagefileUsage = 99
        return 1

    get_handle = Mock(return_value=handle)
    query = Mock(side_effect=read)
    dlls = {
        "kernel32": SimpleNamespace(GetCurrentProcess=get_handle),
        "psapi": SimpleNamespace(GetProcessMemoryInfo=query),
    }
    monkeypatch.setattr(ctypes, "WinDLL", dlls.__getitem__, raising=False)
    assert gates._rss() == current
    assert gates._peak() == peak
    assert get_handle.restype is ctypes.c_void_p
    assert query.argtypes[0] is ctypes.c_void_p
    query.side_effect = None
    query.return_value = 0
    assert gates._rss() is gates._peak() is None
    query.side_effect = OSError("GetProcessMemoryInfo")
    assert gates._rss() is gates._peak() is None
    monkeypatch.setattr(ctypes, "WinDLL", Mock(side_effect=OSError("DLL")), raising=False)
    assert gates._rss() is gates._peak() is None


def test_preview_survives_missing_windows_counters(monkeypatch):
    from aimud.compiler.planner import gates

    monkeypatch.setattr(gates, "_rss", lambda: None)
    monkeypatch.setattr(gates, "_peak", lambda: None)
    measured = verify_preview(draft(1), CATALOG, load_intent(1))
    assert measured.passed and measured.peak_rss is None
    assert measured.diagnostics["retained_delta"] is None
    assert measured.diagnostics["m2_peak_rss"] is None
    assert all(row["active_rss"] is None for row in measured.acts)


def test_summary_is_utf8_lf_and_handles_missing_peaks(tmp_path):
    import subprocess
    import sys

    folder = ROOT.parent / "bench/compiler_v2"
    script = folder.parent / "compiler_v2_summary.py"

    def run():
        subprocess.run([sys.executable, str(script), "--folder", str(tmp_path)], check=True)
        return (tmp_path / "summary.json").read_bytes()

    # 模拟 Windows 检出的 CRLF。只读冻结的原始测量，汇总写入 pytest 临时目录。
    for key in ("plan", "ab", "library"):
        name = key + ".jsonl"
        (tmp_path / name).write_text(
            (folder / name).read_text(encoding="utf-8"), encoding="utf-8", newline="\r\n"
        )
    result = run()
    assert b"\r" not in result and result.endswith(b"\n")
    assert json.loads(result) == json.loads((folder / "summary.json").read_bytes())
    rows = [json.loads(line) for line in (tmp_path / "ab.jsonl").read_bytes().splitlines()]
    none = True
    for row in rows:
        for trial in row["attempts"]:
            if trial["measurements"]:
                trial["measurements"]["peak_rss"] = None if none or row["route"] == "A" else 4096
                none = not none
    (tmp_path / "ab.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )
    groups = json.loads(run())["groups"]
    assert groups["1A"]["max_peak_rss"] is None
    assert groups["1B"]["max_peak_rss"] == 4096
