"""独立结构规划入口。只读作者与程序输入，不启动 G6、发行或外部模型。"""

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from aimud.compiler.common import GateError
from aimud.compiler.planner.engine import Request, certify, plan
from aimud.compiler.planner.intent import Intent
from aimud.contracts import issues
from aimud.contracts.meta import Catalog
from aimud.contracts.pipeline import GenSpec, StructuralScenario
from aimud.orchestrator.checkpoints import atomic_write


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--structure", type=Path, required=True, help="供拆分的机械模块，StructuralScenario JSON"
    )
    parser.add_argument("--intent", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--hook", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--route", choices=("A", "B"), default="B")
    parser.add_argument(
        "--program", action="append", type=Path, default=[], help="A 可选整剧程序，每次重新认证"
    )
    parser.add_argument("--out", type=Path, required=True, help="新的本机工作目录")
    args = parser.parse_args(argv)
    try:
        sc = StructuralScenario.model_validate_json(args.structure.read_bytes())
        intent = Intent.model_validate_json(args.intent.read_bytes())
        catalog = Catalog.model_validate_json(args.catalog.read_bytes())
        spec = GenSpec(
            scale=sc.meta.scale,
            difficulty=sc.meta.difficulty,
            seed=args.seed,
            catalog_version=catalog.version,
            world_anchors=sc.meta.world_anchors,
        )
        request = Request(
            spec, intent, bool(sc.structure.entry_hooks) if args.hook is None else args.hook
        )
        args.out.mkdir(parents=True, exist_ok=False)
        bank = []
        rejected = []
        if args.route == "A":
            for file in args.program or [args.structure]:
                try:
                    program = StructuralScenario.model_validate_json(file.read_bytes())
                    bank.append(certify(program, request, catalog, "registered"))
                except GateError as exc:
                    rejected.append(exc.code)
        result = plan(sc, request, catalog, route=args.route, bank=bank)
        summary = {
            "preview_pass": result.passed,
            "seed": result.seed,
            "route": result.route,
            "stop": result.stop,
            "attempts": len(result.attempts),
            "bank_rejected": rejected,
        }
        if result.product is not None:
            summary["digest"] = result.product.content_hash
            atomic_write(
                args.out / "G5.5.json", result.product.model_dump_json(by_alias=True).encode()
            )
        atomic_write(
            args.out / "diagnostics.json", json.dumps(result.summary(), ensure_ascii=False).encode()
        )
        print(json.dumps(summary))
        return 0 if result.passed else 1
    except (OSError, ValueError, LookupError) as exc:
        print(
            json.dumps(
                {
                    "preview_pass": False,
                    "code": exc.code if isinstance(exc, GateError) else issues.E_SCHEMA,
                }
            )
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
