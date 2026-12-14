"""当前进程 RSS 与历史峰值，单位为字节。"""

import ctypes
import os
import sys
from pathlib import Path


def peak_rss():
    if sys.platform == "win32":
        from aimud.compiler.planner.gates import _windows_memory

        return _windows_memory()[1]
    try:
        import resource
    except ImportError:
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024


def rss():
    if sys.platform == "win32":
        from aimud.compiler.planner.gates import _windows_memory

        return _windows_memory()[0]
    if sys.platform == "darwin":
        # Darwin rusage_info_v0.ri_resident_size, in bytes.
        buf = (ctypes.c_uint64 * 64)()
        if ctypes.CDLL(None).proc_pid_rusage(os.getpid(), 0, buf):
            raise OSError("proc_pid_rusage")
        return buf[8]
    return int(Path("/proc/self/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
