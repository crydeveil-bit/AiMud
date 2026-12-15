"""python -m aimud.orchestrator compile / batch。"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from aimud.contracts.enums import Difficulty
from aimud.contracts.meta import Catalog
from aimud.contracts.pipeline import GenSpec
from aimud.llm import DefaultLLMClient, load_llm_config
from aimud.orchestrator.batch import run_batch
from aimud.orchestrator.pipeline import compile_scenario


def _numbers(value: str) -> list[int]:
    try:
        return [int(part) for part in value.split(",")]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("请用逗号分隔整数种子") from exc


def _seeds(value: str) -> int | list[int]:
    return _numbers(value) if "," in value else int(value)


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m aimud.orchestrator")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (("compile", "单剧本编译或续跑"), ("batch", "固定种子批量评测")):
        cmd = commands.add_parser(name, help=help_text)
        cmd.add_argument(
            "--engine",
            choices=("legacy", "v2", "v2-four"),
            default="legacy",
            help="v2 使用 S1 和路线 B 联合规划",
        )
        cmd.add_argument("--llm-config", type=Path, required=True, help="LLMConfig JSON 文件")
        cmd.add_argument(
            "--s1-effort",
            choices=("low", "medium", "high"),
            help="仅覆盖 v2/v2-four 的 S1 推理强度，要求 strong 为 OpenAI 兼容且已开启思考",
        )
        cmd.add_argument("--catalog", type=Path, required=True, help="冻结目录 JSON 文件")
        cmd.add_argument("--workdir", type=Path, default=Path("runs"), help="运行记录目录")
        cmd.add_argument(
            "--workers",
            type=int,
            choices=range(1, 9),
            default=1,
            help="G6 及 G7 独立任务的最大并发数",
        )
        cmd.add_argument("--run-id", required=True, help="重复使用同一编号可断点续跑")
        cmd.add_argument("--spec", type=Path, help="GenSpec JSON 文件，可用以下参数覆盖")
        cmd.add_argument("--scale", choices=("small", "medium"), help="默认 small")
        cmd.add_argument("--difficulty", choices=list(Difficulty), help="默认 D2")
        cmd.add_argument("--seed", type=int, help="单次种子或连续批次的起点，默认 1")
        if name == "batch":
            cmd.add_argument("--seeds", type=_seeds, default=100, help="数量（默认 100）或 3,7,11")
            cmd.add_argument(
                "--manual-waivers", type=_numbers, default=(), help="仅标记统计，逗号分隔种子"
            )
    return parser.parse_args(argv)


def _spec(args: argparse.Namespace, catalog: Catalog) -> GenSpec:
    base = (
        GenSpec.model_validate_json(args.spec.read_bytes()).model_dump()
        if args.spec
        else dict(scale="small", difficulty="D2", seed=1, catalog_version=catalog.version)
    )
    for field in ("seed", "difficulty", "scale"):
        if (value := getattr(args, field)) is not None:
            base[field] = value
    spec = GenSpec.model_validate(base)
    if spec.catalog_version != catalog.version:
        raise ValueError("生成规格与冻结目录版本不一致")
    return spec


def main(argv: Sequence[str] | None = None) -> int:
    args = _arguments(argv)
    try:
        catalog = Catalog.model_validate_json(args.catalog.read_bytes())
        spec = _spec(args, catalog)
        config = load_llm_config(args.llm_config)
        if args.s1_effort is None:
            client = DefaultLLMClient(config)
        else:
            strong = config.tiers.get("strong")
            if (
                args.engine == "legacy"
                or strong is None
                or strong.adapter != "openai_compatible"
                or strong.thinking != "enabled"
            ):
                raise ValueError(
                    "--s1-effort 要求 v2/v2-four 且 strong 为 openai_compatible、thinking=enabled"
                )
            client = DefaultLLMClient(config, s1_effort=args.s1_effort)
        if args.command == "compile":
            result = compile_scenario(
                spec,
                catalog=catalog,
                llm_client=client,
                workdir=args.workdir,
                run_id=args.run_id,
                workers=args.workers,
                engine=args.engine,
            )
            print(result.model_dump_json(exclude={"frozen", "package"}, indent=2))
            return 0 if result.status == "frozen" else 1
        report = run_batch(
            spec,
            catalog=catalog,
            llm_client=client,
            workdir=args.workdir,
            run_id=args.run_id,
            workers=args.workers,
            engine=args.engine,
            seeds=args.seeds,
            manual_waivers=args.manual_waivers,
        )
        print(report.model_dump_json(indent=2))
        return 0 if report.pass_rate >= 0.9 else 1
    except ValidationError as exc:
        # 配置异常可能包含用户误填的密钥。错误输出只报告字段位置。
        paths = ["/".join(map(str, e["loc"])) for e in exc.errors(include_input=False)]
        print("输入格式错误 " + "、".join(paths), file=sys.stderr)
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
    except KeyboardInterrupt:
        print("批次或编译已中断，请用原运行编号续跑", file=sys.stderr)
        return 130
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
