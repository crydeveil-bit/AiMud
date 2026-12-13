"""运行时测试的共享辅助：脚本化 oracle、按行为 ID 算菜单编号、驱动 run_game。"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import aimud.interpreter as interp
from aimud.contracts.enums import Outcome
from aimud.contracts.freeze import freeze
from aimud.contracts.meta import Catalog, MetaConfig, Profile
from aimud.contracts.migrations import MigrationResult, migrate_v1_to_v2
from aimud.contracts.oracle import (
    AppliedModifier,
    CheckQuery,
    CostQuery,
    DispositionQuery,
    ItemInstance,
    Oracle,
)
from aimud.contracts.play import project_for_play
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.runtime.game import play_session, run_game
from aimud.runtime.replay import advance, new_run, replay

FIX = Path(__file__).resolve().parents[2] / "fixtures" / "micro" / "scenario.json"


class ScriptedOracle:
    def __init__(self, checks: dict[str, Outcome] | None = None, cost_value: int = 0) -> None:
        self.checks = checks or {}
        self.cost_value = cost_value

    def check(self, q: CheckQuery) -> Outcome:
        return self.checks.get(q.source, Outcome.success)

    def cost(self, q: CostQuery) -> int:
        return self.cost_value

    def disposition(self, q: DispositionQuery) -> int:
        return 0

    def applied(self) -> tuple[AppliedModifier, ...]:
        return ()

    def numeric_state(self) -> tuple[int | None, ...]:
        return ()


def micro() -> MigrationResult:
    supplement = (FIX.parent / "migration_v2.json").read_bytes()
    return migrate_v1_to_v2(
        FIX.read_bytes(),
        supplement,
        supplement,
        old_scale=(FIX.parent / "scale.json").read_bytes(),
        old_metrics=(FIX.parent / "metrics.json").read_bytes(),
        validator_version="test",
        migrated_at="2026-12-13T00:00:00Z",
    )


def load_sc() -> Scenario:
    return micro().scenario


def plan(
    sc: Scenario, actions: Sequence[str], oracle: Oracle
) -> tuple[list[str], list[list[str]], list[list[str]]]:
    """用解释器镜像推进：返回 (输入序列, 每步菜单标签, 每步叙事文本)。"""
    idx = build_index(sc)
    s = interp.initial_state(sc, idx)
    inputs: list[str] = []
    menus: list[list[str]] = []
    texts: list[list[str]] = [
        [interp.resolve_text(sc, r) for r in interp.render_opening(sc, idx, s)]
    ]
    for a in actions:
        items = interp.menu(sc, idx, s)
        menus.append([i.label for i in items])
        enabled = [i for i in items if i.enabled]
        n = [i.action for i in enabled].index(a) + 1
        inputs.append(str(n))
        r = interp.step(sc, idx, s, a, oracle)
        texts.append([interp.resolve_text(sc, x) for x in interp.render_turn(sc, idx, s, r)])
        s = r.state
    return inputs, menus, texts


def play(
    sc: Scenario,
    oracle: Oracle,
    inputs: Sequence[str],
    *,
    debug: bool = False,
    header_lines: Sequence[str] = (),
) -> tuple[int, list[str]]:
    it = iter(inputs)
    out: list[str] = []

    def input_fn(prompt: str) -> str:
        out.append(prompt)  # 与终端一致：提示符属于可见内容
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    code = run_game(
        sc, oracle, input_fn=input_fn, output_fn=out.append, debug=debug, header_lines=header_lines
    )
    return code, out


def assert_in_order(lines: Sequence[str], expected: Sequence[str]) -> None:
    pos = 0
    for e in expected:
        try:
            pos = lines.index(e, pos) + 1
        except ValueError:
            raise AssertionError(f"未按顺序找到：{e!r}") from None


NOW = "2026-12-13T01:02:03Z"


class Game:
    """内存中的唯一局档；使用正式发行投影、M13、重放和追加路径。"""

    def __init__(self, directory: Path, *, equipped: bool = False, run_id: str = "test") -> None:
        result = micro()
        scenario = result.scenario.model_dump(mode="json")
        scenario["structure"]["acts"][0]["goal_text"] = "查明失踪者的姓名。"
        self.frozen = freeze(Scenario.model_validate(scenario), result.provenance)
        self.package = project_for_play(self.frozen)
        self.config = MetaConfig()
        self.catalog = Catalog.model_validate(
            dict(
                version="test",
                items=[
                    dict(
                        id="CI_charm",
                        name="护符",
                        description="用于观察",
                        tags=["TG_light"],
                        kind="consumable",
                        uses=1,
                        price=1,
                        rarity="common",
                        numeric=[dict(tag="RQ_perception", levels=1)],
                    ),
                ],
            )
        )
        inventory = (
            [ItemInstance(instance_id="charm", item="CI_charm", uses_left=1)] if equipped else []
        )
        profile = Profile(
            profile_id="tester",
            name="测试",
            created_at=NOW,
            proficiency=(1, 2, 2, 2, 2, 1, 1, 1),
            proficiency_xp=(0,) * 8,
            erosion=0,
            points=0,
            inventory=inventory,
            carry=[i.instance_id for i in inventory],
            status="active",
            hardcore=False,
        )
        self.save = new_run(
            profile,
            self.package,
            self.catalog,
            self.config,
            run_id=run_id,
            oracle_seed=1,
            saved_at=NOW,
        )
        self.path = directory / f"{run_id}.jsonl"
        self.elapsed = 0.0
        self.out: list[str] = []

    def load(self):
        return self.save

    def act(self, action: str):
        self.save = advance(
            self.save, self.package, self.catalog, self.config, action, saved_at=NOW
        )
        return self.save

    def session(self):
        return replay(self.save, self.package, self.catalog, self.config)

    def run(self, *commands: str | tuple[str, float]) -> str:
        """命令、按名称选择的行为或（输入，等待秒数）；用尽等同 EOF。"""
        it = iter(commands)
        self.out.clear()

        def read(prompt: str) -> str:
            self.out.append(prompt)
            item = next(it, None)
            if item is None:
                raise EOFError
            command, wait = item if isinstance(item, tuple) else (item, 1.0)
            self.elapsed += wait
            if command.startswith("AC_"):
                session = self.session()
                actions = [
                    m.action
                    for m in interp.menu(self.package.play, session.idx, session.state)
                    if m.enabled
                ]
                return str(actions.index(command) + 1)
            return command

        return play_session(
            self.package,
            self.catalog,
            self.config,
            load=self.load,
            act=self.act,
            log_path=self.path,
            input_fn=read,
            output_fn=self.out.append,
            clock=lambda: self.elapsed,
        )
