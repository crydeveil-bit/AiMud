"""离线核对中档冻结件与发行包。输出含内部答案路径，只供审计，不随游戏发行。"""

import argparse
import json
from collections import Counter
from pathlib import Path

from aimud.archetypes import get_plugin
from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.enums import ScaleTier
from aimud.contracts.freeze import load_frozen
from aimud.contracts.ids import REQUIREMENT_TAG_IDS
from aimud.contracts.meta import DEFAULT_META_CONFIG, Catalog, HeirSpec, World
from aimud.contracts.play import load_play_package, project_for_play
from aimud.contracts.state import build_index
from aimud.meta import create_profile
from aimud.orchestrator.checkpoints import read_publication
from aimud.sim import check
from aimud.text_gates.player_audit import player_paths
from aimud.text_gates.reading_probe import compare_notes, measure_navigation, probe_reading
from aimud.validator import check_menu_plan, validate

ROOT = Path(__file__).resolve().parents[1]


def measure(folder: Path, catalog: Catalog, runs: int):
    if (folder / "release.json").exists():
        files = read_publication(folder)
    else:
        files = {name: (folder / name).read_bytes() for name in ("frozen.json", "play.json")}
    if "play.json" not in files:
        raise ValueError("当前发布未完成冻结")
    frozen = load_frozen(files["frozen.json"].decode(), catalog=catalog)
    package = load_play_package(files["play.json"].decode(), catalog=catalog)
    if package != project_for_play(frozen):
        raise ValueError("发行包与冻结件投影不一致")
    sc = frozen.scenario
    if sc.meta.scale != ScaleTier.medium:
        raise ValueError("本探针只接受正式 medium")
    config = DEFAULT_META_CONFIG
    metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, config.version)
    m2, graph = validate(
        sc, MEDIUM_SCALE, metrics, get_plugin(sc.meta.archetype, MEDIUM_SCALE), catalog
    )
    if not m2.passed or graph is None:
        raise ValueError(m2.issues)
    idx = build_index(sc)
    menu = check_menu_plan(sc, idx, graph)
    m3 = check(sc, catalog=catalog, full_text=True)
    audit = player_paths(sc, idx, graph)
    counts = Counter(a.check.tag for scene in sc.scenes for a in scene.actions if a.check)
    matrix = {tag: counts[tag] for tag in REQUIREMENT_TAG_IDS}
    reading = {}
    for sample in probe_reading(sc, idx, graph, compare_notes):
        row = reading.setdefault(sample.question, dict(samples=0, answered=0, correct=0))
        row["samples"] += 1
        row["answered"] += int(sample.answered)
        row["correct"] += int(sample.correct)
    world = World(
        rules_version=config.version,
        catalog_version=catalog.version,
        library_sha256="0" * 64,
        profiles=[],
    )
    heir = HeirSpec(
        profile_id="reader",
        name="调查员",
        created_at="2026-12-14T00:00:00Z",
        proficiency=(2, 2, 2, 2, 1, 1, 1, 1),
    )
    profile = create_profile(world, heir, config).profiles[0]
    navigator = measure_navigation(package, profile, catalog, config, runs=runs)
    return dict(
        source=frozen.sha256,
        states=graph.state_count,
        entries=len(graph.entry_keys),
        menu_errors=[e.code for e in menu],
        m3_passed=m3.passed,
        mechanical=dict(m3.stats),
        analysis=audit,
        checks_by_ability=matrix,
        reading=reading,
        navigation=dict(
            runs=runs,
            endings=Counter(navigator.endings),
            true_rate=navigator.true_rate,
            proven_rate=navigator.proven_rate,
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--catalog", type=Path, default=ROOT / "fixtures/catalog/v1.frozen.json")
    parser.add_argument("--runs", type=int, default=32)
    args = parser.parse_args()
    catalog = Catalog.model_validate_json(args.catalog.read_bytes())
    result = measure(args.folder, catalog, args.runs)
    print(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2))
    if result["menu_errors"] or not result["m3_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
