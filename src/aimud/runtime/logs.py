"""每局一个本地 JSONL 文件。只在新动作落盘后追加，重放与常驻命令不写回合。"""

from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path
from typing import Literal, Self

from pydantic import model_validator

from aimud.contracts.constants import ContractModel, NonNegInt, PositiveInt
from aimud.contracts.entry import EntryContext
from aimud.contracts.enums import Outcome
from aimud.contracts.ids import ActionId, EndingId, KnowledgeId, SceneId
from aimud.contracts.interpreter_api import MenuItem, StepLog
from aimud.contracts.meta import Digest, RunSave, Timestamp
from aimud.contracts.oracle import ChoiceTrace
from aimud.contracts.play import PlayPackage
from aimud.contracts.scenario import StableKey


class LogHeader(ContractModel):
    type: Literal["header"] = "header"
    timestamp: Timestamp
    run_id: StableKey
    scenario_id: str
    source_sha256: Digest
    package_sha256: Digest
    catalog_version: StableKey
    rules_version: StableKey
    contracts_version: StableKey
    executor_version: StableKey
    entry_context: EntryContext


class Turn(ContractModel):
    type: Literal["turn"] = "turn"
    timestamp: Timestamp
    turn: PositiveInt  # 从 1 开始的局档动作序号，含纯展示
    action: ActionId
    time_cost: NonNegInt
    menu: list[MenuItem]
    trace: ChoiceTrace
    outcome: Outcome
    scene_before: SceneId
    scene_after: SceneId
    knowledge_granted: list[KnowledgeId]
    ended: EndingId | None
    active_ms: NonNegInt

    @model_validator(mode="after")
    def _chosen(self) -> Self:
        if not any(m.action == self.action and m.enabled for m in self.menu):
            raise ValueError("记录的动作不在可选菜单中")
        return self


def _append(path: Path, row: LogHeader | Turn) -> None:
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(row.model_dump_json() + "\n")


def start_log(path: Path, package: PlayPackage, save: RunSave) -> None:
    """重入仅核对局头。不要把同一条存档线的读档记成新的一局。"""
    if path.exists() and path.stat().st_size:
        with path.open("rb") as stream:
            header = LogHeader.model_validate_json(stream.readline())
        if header.run_id != save.run_id or header.package_sha256 != package.sha256:
            raise ValueError("对局日志属于另一局或另一发行包")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    _append(path, header_for(package, save))


def header_for(package: PlayPackage, save: RunSave) -> LogHeader:
    return LogHeader(
        timestamp=save.saved_at,
        run_id=save.run_id,
        scenario_id=package.play.meta.id,
        source_sha256=package.source_sha256,
        package_sha256=package.sha256,
        catalog_version=save.catalog_version,
        rules_version=save.rules_version,
        contracts_version=save.contracts_version,
        executor_version=version("aimud"),
        entry_context=save.entry_context,
    )


def log_turn(
    path: Path,
    save: RunSave,
    menu: Sequence[MenuItem],
    log: StepLog,
    time_cost: int,
    active_ms: int,
) -> None:
    _append(path, turn_for(save, menu, log, time_cost, active_ms))


def turn_for(
    save: RunSave, menu: Sequence[MenuItem], log: StepLog, time_cost: int, active_ms: int
) -> Turn:
    return Turn(
        timestamp=save.saved_at,
        turn=len(save.actions),
        action=log.action,
        time_cost=time_cost,
        menu=list(menu),
        trace=log.trace,
        outcome=log.outcome,
        scene_before=log.scene_before,
        scene_after=log.scene_after,
        knowledge_granted=log.knowledge_granted,
        ended=log.ended,
        active_ms=active_ms,
    )


def read_log(path: Path) -> tuple[LogHeader, list[Turn]]:
    with path.open("rb") as stream:
        header = LogHeader.model_validate_json(stream.readline())
        turns: list[Turn] = []
        for line in stream:
            turn = Turn.model_validate_json(line)
            if turn.turn != len(turns) + 1 or (turns and turns[-1].ended is not None):
                raise ValueError(f"{path} 回合序号不连续或已终局")
            turns.append(turn)
    return header, turns
