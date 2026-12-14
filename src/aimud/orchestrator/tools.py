"""只读 JSON 工具。宿主固定输入、版本和可写清单，模型仅能提供 PatchSet 数据。"""

import argparse
import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

from aimud.archetypes import get_plugin
from aimud.contracts import issues
from aimud.contracts.config import MEDIUM_SCALE, SMALL_SCALE, release_metrics_config
from aimud.contracts.enums import ScaleTier
from aimud.contracts.freeze import ScenarioLoadError, load_frozen, scenario_sha256, verify_rendered
from aimud.contracts.meta import RULES_VERSION, Catalog
from aimud.contracts.patch import PatchSet, SetJournal, SetTextSlot
from aimud.contracts.pipeline import ContentPrefs, G3Artifact, LayerEnvelope, strip_texts
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.orchestrator.diagnostics import replay
from aimud.repair import PatchScopeError, apply_patch_set
from aimud.repair.router import safe_issue_refs
from aimud.sim import check
from aimud.text_gates import run_text_code_gates
from aimud.validator import validate


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # 不回显未知参数，保证出错时仍输出机器可读的脱敏 JSON。
        raise ValueError


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = _Parser(prog="python -m aimud.orchestrator.tools")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("validate", "sim-check", "text-gates", "patch"):
        command = commands.add_parser(name, allow_abbrev=False)
        command.add_argument("scenario", type=Path, help="Scenario 或 FrozenScenario JSON")
        command.add_argument("--catalog", type=Path, help="冻结目录 JSON")
        if name == "text-gates":
            command.add_argument("--g3", type=Path, help="G3 检查点 JSON，附加交互实体覆盖检查")
            command.add_argument("--prefs", type=Path, help="ContentPrefs JSON，附加禁用词")
        if name == "patch":
            command.add_argument("proposal", type=Path, help="只预览 text_only PatchSet")
            command.add_argument("--base-sha256", required=True, help="validate 返回的 sha256")
            command.add_argument("--scope", required=True, help="主机指定的场景 ID 或 global")
            command.add_argument(
                "--allow", action="append", required=True, help="文本位#变体序号 或 KN_x/journal"
            )
    commands.add_parser("replay").add_argument("root", type=Path, help="含 events.jsonl 的运行目录")
    return parser.parse_args(argv)


def _read(path: Path) -> str:
    if path.suffix != ".json" or path.is_symlink() or not path.is_file():
        raise ValueError
    return path.read_text(encoding="utf-8")


def _preview(sc: Scenario, digest: str, args: argparse.Namespace) -> dict[str, object]:
    if args.base_sha256 != digest:
        raise ScenarioLoadError(issues.E_HASH_MISMATCH, "补丁基线已过期")
    patch = PatchSet.model_validate_json(_read(args.proposal))
    if patch.scope != args.scope or patch.mode != "text_only":
        raise PatchScopeError
    allowed = set(args.allow)
    targets = []
    for op in patch.ops:
        if isinstance(op, SetJournal):
            key = f"{op.knowledge}/journal"
        elif isinstance(op, SetTextSlot):
            key = f"{op.slot}#{op.variant_index}"
        else:
            raise PatchScopeError
        if key not in allowed:
            raise PatchScopeError
        allowed.remove(key)
        targets.append(key)
    candidate, changes = apply_patch_set(sc, patch)
    verify_rendered(candidate)
    after = scenario_sha256(candidate)
    if after == digest or strip_texts(sc) != strip_texts(candidate):
        raise PatchScopeError
    return {
        "preview_only": True,
        "sha256": digest,
        "candidate_sha256": after,
        "changes": [
            dict(target=key, op=change["op"], path=change["path"])
            for key, change in zip(targets, changes, strict=True)
        ],
    }


def _replay(root: Path) -> dict[str, object]:
    events = root / "events.jsonl"
    private = root / "private"
    if root.is_symlink() or events.is_symlink() or not events.is_file() or private.is_symlink():
        raise ValueError
    # 禁止把私有判决重定向到其他文件或设备。重放只返回统计，不导出答卷。
    if any(p.is_symlink() or not p.is_file() for p in private.glob("*.json")):
        raise ValueError
    rows = replay(root)
    if not rows:
        raise ValueError
    counts: Counter[str] = Counter()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("event"), str):
            raise ValueError
        if row["event"] == "gate":
            verdict = row["verdict"]
            if verdict not in ("pass", "fail", "skip") or (
                verdict != "skip" and "artifact" not in row
            ):
                raise ValueError
            counts[verdict] += 1
    return {"events": len(rows), "gates": counts}


def _run(args: argparse.Namespace) -> tuple[bool, dict[str, object]]:
    if args.command == "replay":
        return True, _replay(args.root)
    catalog = Catalog.model_validate_json(_read(args.catalog)) if args.catalog else None
    raw = _read(args.scenario)
    data = json.loads(raw)
    if isinstance(data, dict) and "scenario" in data:
        sc = load_frozen(raw, catalog=catalog).scenario
    else:
        sc = Scenario.model_validate_json(raw)
    digest = scenario_sha256(sc)
    if args.command == "patch":
        return True, _preview(sc, digest, args)
    result: dict[str, object] = {"sha256": digest}
    if args.command == "sim-check":
        report = check(sc, catalog=catalog)
    else:
        scale = {ScaleTier.small: SMALL_SCALE, ScaleTier.medium: MEDIUM_SCALE}[sc.meta.scale]
        metrics = release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
        report, analysis = validate(
            sc, scale, metrics, get_plugin(sc.meta.archetype, scale), catalog
        )
        if args.command == "text-gates":
            result["code_gates_run"] = analysis is not None
            if analysis is not None:
                contracts = None
                if args.g3:
                    g3 = LayerEnvelope[G3Artifact].model_validate_json(_read(args.g3))
                    contracts = g3.content.contracts
                    if g3.layer != "G3" or sorted(c.scene for c in contracts) != sorted(
                        s.id for s in sc.scenes
                    ):
                        raise ValueError
                prefs = ContentPrefs.model_validate_json(_read(args.prefs)) if args.prefs else None
                extra = run_text_code_gates(
                    sc, build_index(sc), analysis, contracts=contracts, content_prefs=prefs
                )
                report = report.model_copy(update={"issues": [*report.issues, *extra]})
    result["stats"] = dict(report.stats)
    result["issues"] = [
        dict(code=i.code, layer=i.layer, severity=i.severity, refs=safe_issue_refs(i))
        for i in report.issues
    ]
    return report.passed, result


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = _arguments(argv)
        ok, result = _run(args)
        print(json.dumps(dict(command=args.command, ok=ok, **result), allow_nan=False))
        return 0 if ok else 1
    except (PatchScopeError, ScenarioLoadError) as exc:
        print(json.dumps({"ok": False, "code": exc.code}))
        return 1
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        print(json.dumps({"ok": False, "code": issues.E_SCHEMA}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
