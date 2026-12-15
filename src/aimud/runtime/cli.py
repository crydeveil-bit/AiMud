"""正式命令只读 PlayPackage。独立 dev-play 命令不触碰世界存档。"""

from __future__ import annotations

import argparse
import secrets
import sys
from collections.abc import Sequence
from pathlib import Path

import pydantic

from aimud.contracts.constants import SEED_MAX
from aimud.contracts.freeze import ScenarioLoadError
from aimud.contracts.interpreter_api import IllegalAction, ScenarioFault
from aimud.contracts.issues import E_SCHEMA
from aimud.contracts.meta import DEFAULT_META_CONFIG, Catalog, MetaConfig
from aimud.contracts.play import PlayPackage
from aimud.meta.keys import local_key
from aimud.meta.store import Store
from aimud.oracle import ReferenceOracle
from aimud.runtime.game import TranscriptRecorder, _show_latest, ending_label, run_game
from aimud.runtime.hub import Hub, utc_now
from aimud.runtime.loader import load_development_scenario, load_scenario
from aimud.runtime.replay import Session


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aimud.runtime", description="AiMud 本地世界")
    sub = parser.add_subparsers(dest="command", required=True)
    for command, help_text in (
        ("hub", "从主神空间进入副本库"),
        ("play", "继续或开始一局"),
        ("dev-play", "开发试玩裸剧本或冻结源，不存档"),
    ):
        cli = sub.add_parser(command, help=help_text)
        cli.add_argument("packages", type=Path, nargs="+" if command == "hub" else 1)
        cli.add_argument("--seed", type=int)
        cli.add_argument("--transcript", type=Path)
        if command == "dev-play":
            cli.add_argument("--debug", action="store_true")
        else:
            cli.add_argument("--world", type=Path, default=Path("aimud-world"), help="世界目录")
            cli.add_argument("--catalog", type=Path)
            cli.add_argument("--config", type=Path)
            cli.add_argument(
                "--require-settlement",
                action="store_true",
                help="仅接收可用本机密钥验证的承诺版发行包",
            )
            cli.add_argument("--profile", help="起始调查员 ID")
    return parser


def _run(args: argparse.Namespace, rec: TranscriptRecorder) -> int:
    seed = args.seed
    if seed is not None and not 0 <= seed <= SEED_MAX:
        raise ValueError("种子超出范围")
    if args.command == "dev-play":
        loaded = load_development_scenario(args.packages[0])
        if seed is None:
            seed = secrets.randbelow(SEED_MAX + 1)
        header = [f"种子：{seed}", "（开发试玩，不写入世界。）"]
        if not loaded.frozen:
            header.append("（未冻结剧本：未校验哈希，仅供开发）")
        return run_game(
            loaded.scenario,
            ReferenceOracle(seed),
            input_fn=rec.input,
            output_fn=rec.output,
            debug=args.debug,
            header_lines=header,
        )
    packages = [load_scenario(p) for p in args.packages]
    catalog = (
        Catalog.model_validate_json(args.catalog.read_bytes())
        if args.catalog
        else Catalog(version="empty", items=[])
    )
    config = (
        MetaConfig.model_validate_json(args.config.read_bytes())
        if args.config
        else DEFAULT_META_CONFIG
    )
    store = Store(
        args.world,
        catalog,
        config,
        packages,
        settlement_key=local_key() if args.require_settlement else None,
    )
    old_history = len(store.world.history)

    def show_ending(package: PlayPackage, session: Session) -> None:
        rec.output(f"《{package.play.meta.title}》· 恢复终局")
        _show_latest(package.play, session, catalog, rec.output)
        rec.output(ending_label(package, session, settlement_key=store.key_for(package)))

    for pid, message in store.recover(now=utc_now(), show_ending=show_ending).items():
        rec.output(f"调查员 {pid} · 只读诊断 · {message}")
    hub = Hub(store, args.world, input_fn=rec.input, output_fn=rec.output, seed=seed)
    for row in store.world.history[old_history:]:
        hub.receipt(row)
    if args.profile:
        if not any(p.profile_id == args.profile for p in store.world.profiles):
            raise ValueError("找不到调查员")
        hub.current = args.profile
    if args.command == "hub":
        hub.run()
    else:
        if not store.world.profiles:
            hub.create()
        player = hub.profile()
        if any(h.profile_id == player.profile_id for h in store.world.history[old_history:]):
            rec.output("已恢复并结清上一局。")
        else:
            hub.play(player, packages[0])
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    rec = TranscriptRecorder(input, print)
    try:
        return _run(args, rec)
    except (EOFError, KeyboardInterrupt):
        rec.output("（已中断，保留最后一次自动存档。）")
        return 0
    except pydantic.ValidationError as exc:
        print(f"{E_SCHEMA}：{exc}", file=sys.stderr)
    except ScenarioFault as exc:
        print(exc, file=sys.stderr)
        return 2
    except (ScenarioLoadError, IllegalAction, ValueError, OSError) as exc:
        print(exc, file=sys.stderr)
    finally:
        if args.transcript:
            rec.write(args.transcript)
    return 1
