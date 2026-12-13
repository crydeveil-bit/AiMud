"""在 fe0dd68 源码环境运行原 1.0 基准，与新版本采用相同的 RSS 口径。"""

import gc
import json
import platform
from pathlib import Path

from process_memory import peak_rss, rss
from run_validate import load_scenario, run_once

from aimud.contracts.config import SMALL_METRICS, SMALL_SCALE
from aimud.contracts.constants import CONTRACTS_VERSION


def main():
    if CONTRACTS_VERSION != "1.0.0":
        raise ValueError("请先按 bench/results.md 设置 PYTHONPATH")
    sc = load_scenario(Path("fixtures/handwritten/scenario.json"))
    gc.collect()
    start = rss()
    report, view, timings, elapsed = run_once(sc, SMALL_SCALE, SMALL_METRICS)
    peak = peak_rss()
    gc.collect()
    retained = rss() - start
    assert view is not None and report.passed and view.state_count == 728004
    data = dict(
        system=platform.platform(),
        python=platform.python_version(),
        revision="fe0dd68",
        timings=timings,
        elapsed=elapsed,
        states=view.state_count,
        start_rss=start,
        peak_rss=peak,
        retained_delta=retained,
        bytes_per_state=retained / view.state_count,
    )
    text = json.dumps(data, indent=2)
    Path("bench/p1_pre/handwritten-bench-v1.json").write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
