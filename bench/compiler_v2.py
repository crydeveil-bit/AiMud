"""离线开发集。python bench/compiler_v2.py，单进程可用 --workers 1。"""

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from multiprocessing import get_context
from pathlib import Path
from time import perf_counter

from aimud.compiler import GateError
from aimud.compiler.planner.engine import Certified, Request, build, certify, plan
from aimud.compiler.planner.fixtures import alternate_post, four_acts, load_intent
from aimud.compiler.planner.gates import verify_preview
from aimud.compiler.planner.layout import Layout
from aimud.compiler.planner.lowering import lower
from aimud.compiler.planner.program import assemble, decompose
from aimud.contracts.meta import Catalog
from aimud.contracts.pipeline import GenSpec, StructuralScenario, content_digest, strip_texts
from aimud.contracts.scenario import Scenario
from aimud.seeder import sample_seed_card

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "fixtures"
CAT = Catalog.model_validate_json((DATA / "catalog/v1.frozen.json").read_bytes())
OUT = ROOT / "bench/compiler_v2"
LIMIT = 90
GROUPS = ((1, 100), (3, 10), (4, 10))
# 整剧程序登记与开发种子分离，机械修改不得进入 A 的在线选择。
RECIPES = (
    ("ring", 31001, 0),
    ("linear", 31002, 2),
    ("hub_spoke", 31003, 4),
    ("open", 31004, 3),
    ("layered", 31005, 1),
)


def story(acts, alternate=False):
    if acts == 1:
        sc = StructuralScenario.model_validate_json(
            (DATA / "compiler_v2/postoffice.structural.json").read_bytes()
        )
        if alternate:
            return alternate_post(sc)
    else:
        source = Scenario.model_validate_json(
            (DATA / "handwritten_medium/scenario.json").read_bytes()
        )
        sc = strip_texts(four_acts(source) if acts == 4 else source)
    return sc, load_intent(acts)


def prepare(acts, seed, alternate, hook):
    sc, intent = story(acts, alternate)
    req = Request(
        GenSpec(
            scale=sc.meta.scale,
            difficulty=sc.meta.difficulty,
            seed=seed,
            catalog_version=CAT.version,
            world_anchors=sc.meta.world_anchors,
        ),
        intent,
        hook,
    )
    return sc, req


def register(task):
    (acts, alt, hook, i), store = task
    family, seed, density = RECIPES[i]
    sc, req = prepare(acts, seed, alt, hook)
    row = dict(acts=acts, alt=alt, hook=hook, index=i, family=family, seed=seed, density=density)
    start = perf_counter()
    try:
        program, _ = decompose(sc)
        draft = build(program, req, Layout(family, hook, seed, density))
        certificate = certify(draft, req, CAT, family)
        row.update(digest=certificate.digest, signature=certificate.signature)
        (store / (certificate.digest + ".json")).write_text(
            draft.model_dump_json(by_alias=True), encoding="utf-8", newline="\n"
        )
    except GateError as err:
        row.update(rejected=sorted({issue.code for issue in err.issues}))
    row["seconds"] = perf_counter() - start
    return row


def _load(registered, store):
    for c in registered:
        sc = StructuralScenario.model_validate_json((store / (c["digest"] + ".json")).read_bytes())
        yield Certified(sc, c["signature"], c["digest"], c["family"])


def measure(task):
    (acts, seed, alt, hook), route, bank, store = task
    sc, req = prepare(acts, seed, alt, hook)
    library = (
        []
        if route == "B"
        else list(
            _load(
                [
                    c
                    for c in bank
                    if "digest" in c and (acts, alt, hook) == (c["acts"], c["alt"], c["hook"])
                ],
                store,
            )
        )
    )
    outcome = plan(sc, req, CAT, route=route, bank=library, seconds=LIMIT)
    row = outcome.summary()
    row.update(
        acts=acts,
        alternate=alt,
        hook=hook,
        space=sample_seed_card(req.spec).content.spatial_structure,
        intent=content_digest(req.intent),
    )
    for original, item in zip(outcome.attempts, row["attempts"], strict=True):
        # 不提交本机轨迹或角色材料。失败决定与原始样例在本机目录按摘要保存。
        if original.codes:
            key = content_digest(original.evidence)
            (store / ("diagnostic-" + key + ".json")).write_text(
                json.dumps(original.evidence, ensure_ascii=False), encoding="utf-8", newline="\n"
            )
            item["diagnostic"] = key
        item.pop("evidence")
        stats = item["measurements"].get("stats", {})
        item["measurements"]["stats"] = {
            k: stats[k]
            for k in (
                "option_density",
                "clock_pressure",
                "knowledge_gap",
                "informed_true_rate",
                "release_eligible",
            )
            if k in stats
        }
    row.pop("product")
    return row


def reconstruction(acts):
    sc, intent = story(acts)
    program, fixed = decompose(sc)
    q = prepare(acts, sc.meta.seed, False, bool(sc.structure.entry_hooks))[1]
    rows = []
    for kind in ("fixed", "unbound"):
        candidate = (
            assemble(program, fixed)
            if kind == "fixed"
            else build(program, q, Layout("linear", q.hook, q.spec.seed, 1))
        )
        merged = lower(candidate)
        if kind == "fixed":
            assert merged.content == sc
        result = verify_preview(merged.content, CAT, intent)
        _, actual = decompose(merged.content)
        rows.append(
            dict(
                acts=acts,
                mode=kind,
                digest=merged.content_hash,
                passed=result.passed,
                semantic=result.semantic,
                changed={
                    k: sum(v != asdict(actual)[k].get(name) for name, v in bucket.items())
                    for k, bucket in asdict(fixed).items()
                },
                by_act=result.acts,
                m2=result.m2_seconds,
                m3=result.m3_seconds,
                peak=result.peak_rss,
                errors=[i.code for i in result.errors],
            )
        )
    return rows


def write(path, rows):
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows),
        encoding="utf-8",
        newline="\n",
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=5, choices=range(1, 9))
    parser.add_argument("--output", type=Path, default=OUT)
    parser.add_argument("--store", type=Path, default=ROOT / "runs/planner")
    parser.add_argument("--step", choices=("all", "library", "rebuild", "ab"), default="all")
    args = parser.parse_args()
    out = args.output
    store = args.store
    out.mkdir(exist_ok=True, parents=True)
    store.mkdir(exist_ok=True, parents=True)
    # 小档 2 份作者意图 × 有无钩子，各 25 个。各中档有无钩子各 5 个。
    tasks = [
        (acts, seed, acts == 1 and (seed - 1) % 4 >= 2, seed % 2 == 0)
        for acts, count in GROUPS
        for seed in range(1, count + 1)
    ]
    start = perf_counter()
    with ProcessPoolExecutor(
        args.workers, mp_context=get_context("spawn"), max_tasks_per_child=1
    ) as pool:
        if args.step in ("library", "all"):
            entries = [
                (a, alt, h, i)
                for a, _ in GROUPS
                for alt in ((False, True) if a == 1 else (False,))
                for h in (False, True)
                for i in range(len(RECIPES))
            ]
            registry = list(pool.map(register, ((t, store) for t in entries)))
            write(out / "library.jsonl", registry)
            print(
                "certified",
                sum("digest" in r for r in registry),
                len(entries),
                perf_counter() - start,
                flush=True,
            )
        if args.step in ("rebuild", "all"):
            rows = [r for pair_rows in pool.map(reconstruction, [1, 3, 4]) for r in pair_rows]
            write(out / "rebuild.jsonl", rows)
            print(
                "rebuild",
                [(r["acts"], r["mode"], r["passed"], r["errors"][:3]) for r in rows],
                flush=True,
            )
        if args.step in ("ab", "all"):
            bank = [
                json.loads(line)
                for line in (out / "library.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            write(
                out / "plan.jsonl",
                [
                    dict(acts=a, seed=s, alternate=alt, hook=h, limit=LIMIT)
                    for a, s, alt, h in tasks
                ],
            )
            results = []
            # 每组种子和路线单独进程，避免共享 RSS 高水位，按奇偶交错派发。
            calls = (
                (t, route, bank, store)
                for t in tasks
                for route in (("A", "B") if t[1] % 2 else ("B", "A"))
            )
            for i, result in enumerate(pool.map(measure, calls), 1):
                results.append(result)
                if i % 20 == 0:
                    write(out / "ab.jsonl", results)
                    print(
                        "completed", i // 2, "pairs", round(perf_counter() - start, 2), flush=True
                    )
    print("wall", perf_counter() - start, flush=True)


if __name__ == "__main__":
    main()
