"""汇总每局一个文件的对局日志。可选提供冻结完整剧本，离线核对抉择答案。"""

import argparse
import json
from collections import Counter
from collections.abc import Iterable, Sequence
from pathlib import Path

from aimud.contracts.freeze import ScenarioLoadError, load_frozen
from aimud.contracts.scenario import FrozenScenario
from aimud.runtime.logs import read_log


def summarize(paths: Iterable[Path], sources: Iterable[FrozenScenario] = ()) -> dict[str, object]:
    """用来源摘要关联完整剧本。未提供匹配来源的局只计行为，不推测正确答案。"""
    answers = {
        source.sha256: {
            candidate.action: candidate.is_correct
            for cp in source.scenario.structure.archetype_data.choice_points
            for candidate in cp.candidates
        }
        for source in sources
    }
    runs: set[str] = set()
    endings: Counter[str] = Counter()
    actions: Counter[str] = Counter()
    scenes: Counter[str] = Counter()
    turns = display = active_ms = grants = choices = correct = 0
    for path in paths:
        header, rows = read_log(path)
        if header.run_id in runs:
            raise ValueError(f"重复局号 {header.run_id}")
        runs.add(header.run_id)
        key = answers.get(header.source_sha256, {})
        for row in rows:
            actions[row.action] += 1
            scenes[row.scene_before] += 1
            if row.time_cost:
                turns += 1
            else:
                display += 1
            active_ms += row.active_ms
            grants += len(row.knowledge_granted)
            if row.ended is not None:
                endings[row.ended] += 1
            if row.action in key:
                choices += 1
                correct += int(key[row.action])
    return {
        "runs": len(runs),
        "turns": turns,
        "display_actions": display,
        "active_ms": active_ms,
        "knowledge_granted": grants,
        "actions": dict(actions),
        "scenes": dict(scenes),
        "endings": dict(endings),
        "choices": choices,
        "correct": correct,
        "accuracy": correct / choices if choices else None,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", type=Path, nargs="+", help="JSONL 文件或其所在目录")
    parser.add_argument(
        "--source", type=Path, action="append", default=[], help="用于离线核对的冻结剧本，可重复"
    )
    args = parser.parse_args(argv)
    paths = [
        p for arg in args.logs for p in (sorted(arg.glob("*.jsonl")) if arg.is_dir() else [arg])
    ]
    try:
        sources = [load_frozen(p.read_text(encoding="utf-8")) for p in args.source]
        print(json.dumps(summarize(paths, sources), ensure_ascii=False, sort_keys=True))
    except (OSError, ValueError, ScenarioLoadError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
