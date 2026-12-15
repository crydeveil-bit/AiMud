"""离线核对中档冻结件与发行包。输出含内部答案路径，只供审计，不随游戏发行。"""

import argparse
import json
import secrets
from collections import Counter
from pathlib import Path

from aimud.archetypes import get_plugin
from aimud.contracts.archetypes.investigation import derivable
from aimud.contracts.config import MEDIUM_SCALE, release_metrics_config
from aimud.contracts.constants import CONTRACTS_VERSION
from aimud.contracts.effects import MoveTo
from aimud.contracts.enums import EndingType, ScaleTier
from aimud.contracts.freeze import freeze, load_frozen
from aimud.contracts.ids import REQUIREMENT_TAG_IDS
from aimud.contracts.meta import DEFAULT_META_CONFIG, Catalog, HeirSpec, World
from aimud.contracts.play import load_play_package, project_for_play
from aimud.contracts.scenario import Provenance, Scenario
from aimud.contracts.state import build_index, knowledge_set
from aimud.meta import create_profile
from aimud.meta.keys import local_key
from aimud.orchestrator.checkpoints import read_publication
from aimud.sim import check
from aimud.text_gates.player_audit import player_paths
from aimud.text_gates.reading_probe import compare_notes, measure_navigation, probe_reading
from aimud.validator import check_menu_plan, validate

ROOT = Path(__file__).resolve().parents[1]


def movement_cost(sc, idx, graph):
    """按 M2 拓扑顺序找全证答对的最短路，另算不走调查兼移动按钮的步数。"""
    data = sc.structure.archetype_data
    answers = {
        c.action: (1 << n, cp, c.is_correct)
        for n, cp in enumerate(data.choice_points)
        for c in cp.candidates
    }
    complete = (1 << len(data.choice_points)) - 1
    wins = {e.id for e in sc.endings if e.type == EndingType.true_end}
    moves = {
        (a.id, outcome)
        for s in sc.scenes
        for a in s.actions
        if "investigate" in a.tags
        for outcome, block in a.outcomes
        if any(isinstance(e, MoveTo) and e.scene != s.id for e in block.effects)
    }
    # 每个答题历史分别保留从未走过组合行动，以及已经走过的最优代价。
    pending = {graph.entry_keys[0][1]: {(0, False): (0, 0)}}
    goals = []
    for key in graph.keys():  # noqa: SIM118
        if not (costs := pending.pop(key, None)):
            continue
        known = derivable(data, knowledge_set(idx, graph.state(key)))
        for edge in graph.edges(key):
            if edge.fault or edge.target is None:
                continue
            bit = 0
            if edge.action in answers:
                bit, question, correct = answers[edge.action]
                if not correct or not set(question.infer_from) <= known:
                    continue
            movement = (edge.action, edge.outcome) in moves
            for (mask, _), (steps, count) in costs.items():
                price = (steps + 1, count + int(movement))
                if edge.ended:
                    if edge.ended in wins and mask | bit == complete:
                        goals.append(price)
                    continue
                table = pending.setdefault(edge.target, {})
                state = (mask | bit, bool(price[1]))
                table[state] = min(price, table.get(state, price))
    if pending:
        raise ValueError("状态图未按拓扑顺序遍历")
    return dict(
        shortest_steps_and_combined=min(goals, default=None),
        without_combined=min((s for s, m in goals if not m), default=None),
    )


def measure(folder: Path, catalog: Catalog, runs: int):
    if (folder / "release.json").exists():
        files = read_publication(folder)
    else:
        files = {name: (folder / name).read_bytes() for name in ("frozen.json", "play.json")}
    if "play.json" not in files:
        raise ValueError("当前发布未完成冻结")
    frozen = load_frozen(files["frozen.json"].decode(), catalog=catalog)
    package = load_play_package(files["play.json"].decode(), catalog=catalog)
    key = local_key() if package.settlement else None
    if package != project_for_play(frozen, settlement_key=key):
        raise ValueError("发行包与冻结件投影不一致")
    return _measure(frozen, package, key, catalog, runs)


def measure_assembled(path: Path, catalog: Catalog, runs: int):
    """仅在内存中投影未发布稿。临时密钥不读写发行端存储，无文件可供上架。"""
    sc = Scenario.model_validate_json(path.read_bytes())
    source = Provenance(
        layer_hashes=[],
        prompt_versions=[],
        model_ids=[],
        created_at="1970-01-01T00:00:00Z",
        contracts_version=CONTRACTS_VERSION,
        validator_version=CONTRACTS_VERSION,
        catalog_version=catalog.version,
    )
    frozen = freeze(sc, source, catalog=catalog)
    key = secrets.token_bytes(32)
    package = project_for_play(frozen, settlement_key=key)
    report = _measure(frozen, package, key, catalog, runs)
    report["mode"] = "unpublished_diagnostic"
    return report


def _measure(frozen, package, key, catalog, runs):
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

    def navigation(prefer_movement):
        result = measure_navigation(
            package,
            profile,
            catalog,
            config,
            runs=runs,
            settlement_key=key,
            prefer_movement=prefer_movement,
        )
        return dict(
            runs=runs,
            endings=Counter(result.endings),
            true_rate=result.true_rate,
            proven_rate=result.proven_rate,
        )

    return dict(
        source=frozen.sha256,
        states=graph.state_count,
        edges=sum(len(graph.edges(k)) for k in graph.keys()),  # noqa: SIM118
        entries=len(graph.entry_keys),
        menu_errors=[e.code for e in menu],
        m3_passed=m3.passed,
        mechanical=dict(m3.stats),
        analysis=audit,
        movement=movement_cost(sc, idx, graph),
        checks_by_ability=matrix,
        reading=reading,
        navigation=navigation(False),
        movement_tiebreak=navigation(True),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--assembled", action="store_true", help="位置参数改为未发布的组装 JSON")
    parser.add_argument("--catalog", type=Path, default=ROOT / "fixtures/catalog/v1.frozen.json")
    parser.add_argument("--runs", type=int, default=32)
    args = parser.parse_args()
    catalog = Catalog.model_validate_json(args.catalog.read_bytes())
    result = (measure_assembled if args.assembled else measure)(args.folder, catalog, args.runs)
    print(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2))
    if result["menu_errors"] or not result["m3_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
