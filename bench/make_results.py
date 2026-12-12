"""把 bench/results/*.json 汇总成 markdown 表（打印到 stdout，供写入 results.md）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

R = Path(__file__).resolve().parent / "results"


def load(name: str, mode: str) -> dict[str, Any]:
    p = R / f"{name}.{mode}.json"
    if not p.exists():
        return {"status": "missing"}
    try:
        d: dict[str, Any] = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"status": "timeout_or_error"}
    return d


def _f(d: dict[str, Any], k: str, nd: int = 0) -> str:
    return f"{d[k]:.{nd}f}" if k in d else "-"


def main() -> None:
    names = sorted({p.name.split(".")[0] for p in R.glob("*.time.json")})
    head = (
        "| 名称 | 场景 | 行为 | flag | ticks | 状态 | 转移 | 合成 | 总耗时 s | "
        "tracemalloc 峰值 MB | tracemalloc Analysis MB | RSS 峰值 MB | RSS Analysis MB | error |"
    )
    print(head)
    print("|" + "---|" * 14)
    for n in names:
        t, m, r = load(n, "time"), load(n, "mem"), load(n, "rss")
        if "state_count" not in t:
            print(f"| {n} | 超时/失败 ({t.get('status')}) |" + " |" * 12)
            continue
        sc = t["state_count"]
        print(
            f"| {n} | {t['scenes']} | {t['actions']} | {t['flags']} | {t['ticks']} | "
            f"{int(sc) if sc is not None else '-'} | {int(t['transition_count'] or 0)} | "
            f"{int(t['synthetic_state_count'] or 0)} | {t['total_s']:.1f} | "
            f"{_f(m, 'peak_mb') if 'peak_mb' in m else 'timeout'} | {_f(m, 'analysis_mb')} | "
            f"{_f(r, 'rss_peak_mb')} | {_f(r, 'rss_analysis_mb')} | "
            f"{','.join(t['errors']) or '-'} |"
        )
    print()
    print("各阶段耗时（秒）：")
    for n in names:
        t = load(n, "time")
        if "timings_s" in t:
            print(f"- {n}: " + ", ".join(f"{k}={v:.2f}" for k, v in t["timings_s"].items()))


if __name__ == "__main__":
    main()
