"""Read-only reachable-state counter for a Scenario JSON (layered BFS).

Uses only public APIs (interpreter.menu / successors); never re-implements step.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

from aimud.contracts.scenario import Action, Scenario, is_display
from aimud.contracts.state import (
    LogicalKey,
    State,
    build_index,
    completed_ticks,
    logical_key,
)
from aimud.interpreter import initial_state, menu, successors


def count_states(sc: Scenario, cap: int, progress_every: int) -> dict[str, Any]:
    idx = build_index(sc)
    actions: dict[str, Action] = {a.id: a for sc_ in sc.scenes for a in sc_.actions}
    s0 = initial_state(sc, idx)
    layers: dict[int, dict[LogicalKey, State]] = {s0.step: {logical_key(s0): s0}}

    total = 1
    edges = 0
    capped = False
    next_progress = progress_every
    t0 = time.perf_counter()

    terminal = 0
    endings: Counter[str] = Counter()
    by_step: Counter[int] = Counter()
    by_scene: Counter[str] = Counter()
    by_ticks: Counter[int] = Counter()
    by_cell: Counter[tuple[str, int]] = Counter()
    knowledge: set[int] = set()
    tiers: Counter[tuple[int, ...]] = Counter()
    flags: Counter[tuple[bool, ...]] = Counter()
    used: set[int] = set()
    fault_count = 0
    faults: dict[tuple[str, str], dict[str, Any]] = {}

    while layers and not capped:
        step_no = min(layers)
        layer = layers.pop(step_no)
        for s in layer.values():
            by_step[s.step] += 1
            by_scene[s.scene] += 1
            by_ticks[completed_ticks(idx, s)] += 1
            by_cell[(s.scene, s.step)] += 1
            knowledge.add(s.knowledge)
            tiers[s.tiers] += 1
            flags[s.flags] += 1
            used.add(s.used)
            if s.ended is not None:
                terminal += 1
                endings[s.ended] += 1
                continue
            for item in menu(sc, idx, s):
                if not item.enabled:
                    continue
                act = actions.get(item.action)
                if act is None or is_display(act):
                    continue
                for br in successors(sc, idx, s, item.action):
                    if br.fault is not None:
                        fault_count += 1
                        key = (br.fault.code, item.action)
                        if key not in faults:
                            faults[key] = {
                                "code": br.fault.code,
                                "action": item.action,
                                "refs": list(br.fault.refs),
                                "scene": s.scene,
                                "step": s.step,
                                "count": 0,
                            }
                        faults[key]["count"] += 1
                        continue
                    assert br.result is not None
                    edges += 1
                    ns = br.result.state
                    tgt = layers.setdefault(ns.step, {})
                    k = logical_key(ns)
                    if k not in tgt:
                        tgt[k] = ns
                        total += 1
            if total > cap:
                capped = True
                break
            if progress_every and total >= next_progress:
                el = time.perf_counter() - t0
                print(
                    f"[progress] states={total} edges={edges} step={step_no} "
                    f"layers={len(layers)} t={el:.1f}s",
                    file=sys.stderr,
                    flush=True,
                )
                next_progress = total + progress_every

    elapsed = time.perf_counter() - t0
    return {
        "capped": capped,
        "cap": cap,
        "total_states": total,
        "processed_states": sum(by_step.values()),
        "terminal_states": terminal,
        "non_terminal_states": sum(by_step.values()) - terminal,
        "endings": dict(endings),
        "edges": edges,
        "fault_count": fault_count,
        "faults": list(faults.values())[:20],
        "distinct_faults": len(faults),
        "elapsed_sec": round(elapsed, 3),
        "states_per_sec": round(total / elapsed, 1) if elapsed > 0 else None,
        "by_step": {str(k): v for k, v in sorted(by_step.items())},
        "by_scene": dict(by_scene.most_common()),
        "by_completed_ticks": {str(k): v for k, v in sorted(by_ticks.items())},
        "distinct_knowledge_masks": len(knowledge),
        "distinct_tiers": len(tiers),
        "tiers": [[list(k), v] for k, v in tiers.most_common()],
        "distinct_flags": len(flags),
        "distinct_used_masks": len(used),
        "top_scene_step_cells": [[sc_, st, n] for (sc_, st), n in by_cell.most_common(15)],
    }


def print_report(r: dict[str, Any]) -> None:
    print(
        f"total states      : {r['total_states']}"
        + (f"  (CAPPED at cap={r['cap']})" if r["capped"] else "")
    )
    print(f"terminal states   : {r['terminal_states']}")
    for e, n in sorted(r["endings"].items()):
        print(f"  ending {e}: {n}")
    print(f"non-terminal      : {r['non_terminal_states']}")
    print(f"edges             : {r['edges']}")
    print(
        f"faults            : {r['fault_count']} ({r['distinct_faults']} distinct (code, action))"
    )
    for f in r["faults"]:
        print(
            f"  {f['code']} action={f['action']} scene={f['scene']} "
            f"step={f['step']} refs={f['refs']} n={f['count']}"
        )
    print(f"elapsed           : {r['elapsed_sec']} s")
    print(f"states/sec        : {r['states_per_sec']}")
    print("by step:")
    for k, v in r["by_step"].items():
        print(f"  step {k}: {v}")
    print("by scene:")
    for k, v in r["by_scene"].items():
        print(f"  {k}: {v}")
    print("by completed_ticks:")
    for k, v in r["by_completed_ticks"].items():
        print(f"  {k}: {v}")
    print("diagnostics:")
    print(f"  distinct knowledge masks: {r['distinct_knowledge_masks']}")
    print(f"  distinct tiers tuples   : {r['distinct_tiers']}")
    for t, n in r["tiers"][:20]:
        print(f"    {tuple(t)}: {n}")
    print(f"  distinct flags tuples   : {r['distinct_flags']}")
    print(f"  distinct used masks     : {r['distinct_used_masks']}")
    print("  top scene x step cells:")
    for scene, st, n in r["top_scene_step_cells"]:
        print(f"    {scene} @ step {st}: {n}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("path", nargs="?", default="fixtures/handwritten/scenario.json")
    ap.add_argument("--cap", type=int, default=3_000_000)
    ap.add_argument("--json", dest="json_out", default=None)
    ap.add_argument("--progress-every", type=int, default=100_000)
    args = ap.parse_args()
    sc = Scenario.model_validate_json(Path(args.path).read_text(encoding="utf-8"))
    report = count_states(sc, args.cap, args.progress_every)
    print_report(report)
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
