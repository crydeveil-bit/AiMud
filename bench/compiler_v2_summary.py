"""核对登记分母、程序库、成对输入与真实门禁，并从逐种子记录重算汇总。"""

import argparse
import json
from collections import Counter
from math import ceil
from pathlib import Path
from statistics import mean, median


def read(folder, name):
    return [
        json.loads(line)
        for line in (folder / (name + ".jsonl")).read_text(encoding="utf-8").splitlines()
    ]


def summary(rows):
    valid = [r for r in rows if r["passed"]]
    attempts = [a for r in rows for a in r["attempts"]]
    times = sorted(r["elapsed"] for r in rows)
    retained = len({r["fingerprint"] for r in valid})
    records = [a["measurements"] for a in attempts if a["measurements"]]
    observations = [a for m in records for a in m["acts"]]
    by_act = []
    for i in range(rows[0]["acts"]):
        current = [r["attempts"][-1]["measurements"]["acts"][i] for r in valid]
        if current:
            by_act.append(
                {
                    "median_states": median(v["states"] for v in current),
                    "median_edges": median(v["edges"] for v in current),
                    "max_seconds": max(v["seconds"] for v in current),
                    "max_sample_rss": max((v["active_rss"] or 0 for v in current), default=0)
                    or None,
                }
            )
    return dict(
        n=len(rows),
        first=sum(x["first_pass"] for x in rows),
        passed=len(valid),
        retained=retained,
        retention=retained / len(rows),
        semantic=sum(r["passed"] and r["semantic"] for r in rows),
        attempts=len(attempts),
        m2=Counter(a["m2"] for a in attempts),
        m3=Counter(a["m3"] for a in attempts),
        rejected=Counter(c for a in attempts for c in a["codes"]),
        terminal=Counter(r["stop"] for r in rows),
        hooks=sum(r["hook"] for r in rows),
        spaces=Counter(r["space"] for r in rows),
        mean_seconds=mean(times),
        p50_seconds=median(times),
        p95_seconds=times[ceil(0.95 * len(times)) - 1],
        max_seconds=max(times),
        total_seconds=sum(times),
        seconds_per_retained=sum(times) / retained if retained else None,
        max_peak_rss=max(
            (m["peak_rss"] for m in records if m["peak_rss"] is not None), default=None
        ),
        max_act_seconds=max((a["seconds"] for a in observations), default=None),
        by_act=by_act,
    )


def compute(folder):
    plan = read(folder, "plan")
    pairs = read(folder, "ab")
    bank = read(folder, "library")
    index = {(r["acts"], r["seed"]): r for r in plan}
    expected = {(n, s) for n, count in ((1, 100), (3, 10), (4, 10)) for s in range(1, count + 1)}
    if expected != index.keys() or len(plan) != len(expected):
        raise ValueError("计划种子缺失、重复或改变")
    seen = {}
    programs = {item["digest"]: item for item in bank if "digest" in item}
    for r in pairs:
        key = (r["acts"], r["seed"])
        pair = seen.setdefault(key, {})
        if r["route"] in pair or any(index[key][k] != r[k] for k in ("hook", "alternate")):
            raise ValueError("重复种子或与预登记条件不符")
        pair[r["route"]] = r
        if r["first_pass"] != (r["passed"] and len(r["attempts"]) == 1):
            raise ValueError("首测口径不符")
        if r["passed"]:
            last = r["attempts"][-1]
            if (
                last["m2"] != "pass"
                or last["m3"] != "pass"
                or last["codes"]
                or not r["semantic"]
                or last["measurements"]["stats"]["release_eligible"] != 0
                or not r["fingerprint"]
                or r["elapsed"] > index[key]["limit"]
                or len(r["attempts"]) > 3
            ):
                raise ValueError("预览记录与实际判决不符")
        for a in r["attempts"]:
            if r["route"] == "A":
                item = programs[a["program_hash"]]
                if (
                    item["hook"] != r["hook"]
                    or item["alt"] != r["alternate"]
                    or item["acts"] != r["acts"]
                ):
                    raise ValueError("登记程序用途不匹配")
            elif a["program_hash"]:
                raise ValueError("B 引用了 A 的登记成品")
    if seen.keys() != expected or any(
        p.keys() != {"A", "B"} or any(p["A"][k] != p["B"][k] for k in ("intent", "space"))
        for p in seen.values()
    ):
        raise ValueError("A/B 输入不成对")
    return {
        "library": {
            "tested": len(bank),
            "accepted": len(bank) - sum("rejected" in item for item in bank),
            "distinct": len(programs),
            "rejected": Counter(c for item in bank for c in item.get("rejected", [])),
            "total_seconds": sum(item["seconds"] for item in bank),
        },
        "groups": {
            str(n) + route: summary([pair[route] for (acts, _), pair in seen.items() if acts == n])
            for n in (1, 3, 4)
            for route in ("A", "B")
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--folder", type=Path, default=Path(__file__).resolve().parent / "compiler_v2"
    )
    path = parser.parse_args().folder
    report = compute(path)
    (path / "summary.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    for name, group in report["groups"].items():
        print(name, group["first"], group["passed"], group["retained"], group["rejected"])
