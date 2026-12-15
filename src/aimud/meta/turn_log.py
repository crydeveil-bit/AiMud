"""回合日志的写前记录。只在世界锁内读写，局档的检查点摘要决定提交或撤销。"""

import os
from hashlib import sha256
from pathlib import Path

from aimud.contracts.constants import ContractModel, NonNegInt
from aimud.contracts.freeze import ScenarioLoadError
from aimud.contracts.issues import E_REPLAY_DIVERGED
from aimud.contracts.meta import Digest, RunSave
from aimud.contracts.play import PlayPackage
from aimud.interpreter import menu
from aimud.meta.library import atomic_write
from aimud.runtime.logs import Turn, header_for, start_log, turn_for
from aimud.runtime.replay import Session


class _Pending(ContractModel):
    before: Digest
    after: Digest
    offset: NonNegInt
    row: Turn


def _path(root: Path, save: RunSave) -> Path:
    return root / "logs" / (sha256(save.run_id.encode()).hexdigest() + ".jsonl")


def stage_turn(
    root: Path, package: PlayPackage, before: Session, after: Session, active_ms: int
) -> None:
    path = _path(root, before.save)
    if path.exists():
        start_log(path, package, before.save)  # 已有文件只核验头部
    else:
        header = header_for(package, before.save)
        atomic_write(path, (header.model_dump_json() + "\n").encode())
    log = after.steps[-1].log
    items = menu(package.play, before.idx, before.state)
    cost = next(
        action.time_cost
        for scene in package.play.scenes
        if scene.id == before.state.scene
        for action in scene.actions
        if action.id == log.action
    )
    record = _Pending(
        before=before.save.checkpoint_sha256,
        after=after.save.checkpoint_sha256,
        offset=path.stat().st_size,
        row=turn_for(after.save, items, log, cost, active_ms),
    )
    data = record.model_dump_json().encode()
    atomic_write(path.with_suffix(".pending"), sha256(data).digest() + data)


def recover_turn(root: Path, save: RunSave) -> None:
    """若附加中断，仅补写原记录的缺失后缀。包含结局的最后一回合同样先补齐再结算。"""
    path = _path(root, save)
    pending = path.with_suffix(".pending")
    if not pending.exists():
        return
    raw = pending.read_bytes()
    if sha256(raw[32:]).digest() != raw[:32]:
        raise ScenarioLoadError(E_REPLAY_DIVERGED, "回合日志待提交记录损坏")
    record = _Pending.model_validate_json(raw[32:])
    if record.before == save.checkpoint_sha256:
        pending.unlink()
        return
    if (
        record.after != save.checkpoint_sha256
        or record.row.turn != len(save.actions)
        or record.row.action != save.actions[-1]
        or record.row.trace != save.oracle_answers[-1]
        or not path.exists()
    ):
        raise ScenarioLoadError(E_REPLAY_DIVERGED, "回合日志与局档不匹配")
    row = (record.row.model_dump_json() + "\n").encode()
    with path.open("r+b") as stream:
        if stream.seek(0, 2) < record.offset:
            raise ScenarioLoadError(E_REPLAY_DIVERGED, "回合日志缺失已提交的记录")
        stream.seek(record.offset)
        suffix = stream.read()
        if not row.startswith(suffix):
            raise ScenarioLoadError(E_REPLAY_DIVERGED, "回合日志末尾与待提交记录冲突")
        stream.write(row[len(suffix) :])
        stream.flush()
        os.fsync(stream.fileno())
    pending.unlink()
