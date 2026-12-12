"""命令行入口：``python -m aimud.runtime play <scenario.json>``。"""

import argparse
import contextlib
import sys
import time
from collections.abc import Sequence

from pydantic import ValidationError

from aimud.contracts.freeze import ScenarioLoadError
from aimud.contracts.issues import E_SCHEMA
from aimud.oracle import ReferenceOracle
from aimud.runtime.game import TranscriptRecorder, run_game
from aimud.runtime.loader import load_scenario


def _setup_console() -> None:
    for stream in (sys.stdout, sys.stderr, sys.stdin):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            with contextlib.suppress(OSError, ValueError):
                reconfigure(encoding="utf-8")


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="aimud.runtime", description="AiMud 命令行运行时")
    sub = p.add_subparsers(dest="command", required=True)
    play = sub.add_parser("play", help="试玩剧本")
    play.add_argument("scenario", help="冻结剧本或裸剧本 JSON 文件")
    play.add_argument("--seed", type=int, default=None, help="数值层种子")
    play.add_argument("--debug", action="store_true", help="打印调试信息（会剧透）")
    play.add_argument("--transcript", default=None, help="把全部内容写入该 UTF-8 文件")
    return p


def _err(msg: str) -> None:
    print(msg, file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    _setup_console()
    args = _build_parser().parse_args(argv)
    try:
        loaded = load_scenario(args.scenario)
    except ScenarioLoadError as e:
        _err(f"加载失败：{e.code}：{e.message}")
        return 1
    except ValidationError as e:
        _err(f"加载失败：{E_SCHEMA}：{e}")
        return 1
    except FileNotFoundError:
        _err(f"加载失败：找不到文件：{args.scenario}")
        return 1
    except (OSError, ValueError) as e:
        _err(f"加载失败：{e}")
        return 1

    seed: int = args.seed if args.seed is not None else time.time_ns() % 2**31
    header = [f"种子：{seed}"]
    if not loaded.frozen:
        header.append("（未冻结剧本：未校验哈希，仅供开发）")

    rec = TranscriptRecorder(input, print)
    try:
        code = run_game(
            loaded.scenario,
            ReferenceOracle(seed),
            input_fn=rec.input,
            output_fn=rec.output,
            debug=args.debug,
            header_lines=header,
        )
    except KeyboardInterrupt:
        rec.output("")
        rec.output("（已中断。）")
        code = 0
    finally:
        if args.transcript:
            rec.write(args.transcript)
    return code
