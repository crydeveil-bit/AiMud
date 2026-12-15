"""一条局档线。所有续玩和结算都从开局重放，不信任存档中的冗余派生字段。"""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass, replace
from typing import NoReturn

import rfc8785
from pydantic import TypeAdapter

from aimud.contracts.constants import CONTRACTS_VERSION, SCHEMA_VERSION
from aimud.contracts.freeze import ScenarioLoadError
from aimud.contracts.interpreter_api import IllegalAction, ScenarioFault, StepLog, StepResult
from aimud.contracts.issues import E_REPLAY_DIVERGED, E_VERSION_LOCK
from aimud.contracts.meta import Catalog, HeirSpec, Loadout, MetaConfig, Profile, RunSave
from aimud.contracts.oracle import AppliedModifier, ExactOracle
from aimud.contracts.play import PlayPackage, load_play_package
from aimud.contracts.state import ScenarioIndex, State, build_index, logical_key_bytes
from aimud.interpreter import initial_state, menu, step
from aimud.oracle import oracle_factory

_MODIFIERS = TypeAdapter(list[list[AppliedModifier]])


def make_run_id(package: PlayPackage) -> str:
    """将只读诊断需要的两个来源字段编码在局号内，不依赖可能丢失的局档。"""
    name = base64.urlsafe_b64encode(package.play.meta.id.encode()).decode()
    return f"r2.{secrets.token_hex(16)}.{package.sha256}.{name}"


def run_identity(run_id: str) -> tuple[str, str]:
    version, nonce, digest, name = run_id.split(".")
    if (
        version != "r2"
        or len(nonce) != 32
        or len(digest) != 64
        or any(c not in "0123456789abcdef" for c in nonce + digest)
    ):
        raise ValueError("局号没有可核验的来源")
    return base64.b64decode(name, altchars=b"-_", validate=True).decode(), digest


@dataclass(frozen=True, slots=True)
class Session:
    save: RunSave
    idx: ScenarioIndex
    initial: State
    steps: tuple[StepResult, ...]
    oracle: ExactOracle

    @property
    def state(self) -> State:
        return self.steps[-1].state if self.steps else self.initial

    @property
    def logs(self) -> tuple[StepLog, ...]:
        return tuple(t.log for t in self.steps)


def _digests(session: Session) -> tuple[str, str]:
    """M13 各消耗/态度询问和多结果检定各耗一次抽样，单结果检定不消耗。"""
    s, idx, save = session.state, session.idx, session.save
    logical = hashlib.sha256(logical_key_bytes(idx, s)).hexdigest()
    singleton = {
        a.id
        for scene in idx.scenario.scenes
        for a in scene.actions
        if a.check and len(a.check.outcomes_allowed) == 1
    }
    draws = sum(len(log.trace) - int(log.action in singleton) for log in session.logs)
    data = save.model_dump(
        mode="json",
        exclude={
            "saved_at",
            "checkpoint_sha256",
            "final_logical_key",
            "numeric_state",
        },
    )
    # 位图不限 53 位，以十进制字符串参与摘要。随机流由版本、种子与抽样位置唯一确定。
    data.update(
        logical=logical,
        visited=str(s.visited),
        seen=str(s.seen_knowledge),
        export_bank=s.export_bank,
        hook_spent=str(s.hook_spent),
        numeric=session.oracle.numeric_state(),
        draws=draws,
        modifiers=_MODIFIERS.dump_python(
            [log.modifiers_applied for log in session.logs], mode="json"
        ),
    )
    return logical, hashlib.sha256(rfc8785.dumps(data)).hexdigest()


def _checkpoint(session: Session, saved_at: str, catalog: Catalog, config: MetaConfig) -> RunSave:
    logical, digest = _digests(session)
    data = session.save.model_dump()
    data.update(
        saved_at=saved_at,
        final_logical_key=logical,
        checkpoint_sha256=digest,
        numeric_state=list(session.oracle.numeric_state()),
    )
    return RunSave.model_validate(data, context={"config": config, "catalog": catalog})


def pending_settlement(
    session: Session,
    catalog: Catalog,
    config: MetaConfig,
    *,
    settled_at: str,
    heir: HeirSpec | None,
) -> RunSave:
    """将确认的结算时间与继承人一并纳入检查点，避免误把损坏档当成确认放弃。"""
    save = session.save.model_copy(update={"settled_at": settled_at, "heir": heir})
    return _checkpoint(replace(session, save=save), save.saved_at, catalog, config)


def _package(package: PlayPackage) -> None:
    if not isinstance(package, PlayPackage):
        raise TypeError("运行时仅接受 PlayPackage")
    # 这里验证冻结包本身。世界当前目录的跨版本兼容性由上架事务逐包检查。
    try:
        load_play_package(package.model_dump_json())
    except (ScenarioLoadError, ValueError) as exc:
        raise ScenarioLoadError(E_VERSION_LOCK, "发行包摘要或内容不符") from exc


def new_run(
    profile: Profile,
    package: PlayPackage,
    catalog: Catalog,
    config: MetaConfig,
    *,
    run_id: str,
    oracle_seed: int,
    saved_at: str,
) -> RunSave:
    _package(package)
    profile.check_rules(config)
    sc = package.play
    actor, ctx, hooks = Loadout.from_profile(profile).derive(sc, catalog)
    oracle = oracle_factory(oracle_seed, actor, catalog)
    idx = build_index(sc)
    save = RunSave.model_validate(
        dict(
            run_id=run_id,
            profile_id=profile.profile_id,
            package_sha256=package.sha256,
            contracts_version=CONTRACTS_VERSION,
            catalog_version=catalog.version,
            rules_version=config.version,
            profile_at_entry=profile.model_copy(deep=True),
            entry_context=ctx,
            carried=list(actor.carried),
            reserved=list(actor.reserved),
            hook_instance=hooks,
            oracle_seed=oracle_seed,
            actions=[],
            oracle_answers=[],
            numeric_state=list(oracle.numeric_state()),
            saved_at=saved_at,
        ),
        context={"config": config, "catalog": catalog},
    )
    return _checkpoint(
        Session(save, idx, initial_state(sc, idx, ctx), (), oracle), saved_at, catalog, config
    )


def _diverged(reason: str) -> NoReturn:
    raise ScenarioLoadError(E_REPLAY_DIVERGED, reason)


def replay(save: RunSave, package: PlayPackage, catalog: Catalog, config: MetaConfig) -> Session:
    if (
        save.schema_version != SCHEMA_VERSION
        or save.contracts_version != CONTRACTS_VERSION
        or save.package_sha256 != package.sha256
        or save.catalog_version != catalog.version
        or save.rules_version != config.version
    ):
        raise ScenarioLoadError(E_VERSION_LOCK, "存档版本与当前环境不一致，请恢复原版本")
    _package(package)
    sc = package.play
    try:
        save = RunSave.model_validate(
            save.model_dump(), context={"config": config, "catalog": catalog}
        )
        actor, ctx, hooks = Loadout.from_profile(save.profile_at_entry).derive(sc, catalog)
        if (
            ctx != save.entry_context
            or hooks != save.hook_instance
            or list(actor.reserved) != save.reserved
            or list(actor.carried) != save.carried
        ):
            _diverged("开局、携带或预留与角色快照不一致")
        idx = build_index(sc)
        start = state = initial_state(sc, idx, ctx)
        oracle = oracle_factory(save.oracle_seed, actor, catalog)
        steps = []
        for turn, (action, answers) in enumerate(
            zip(save.actions, save.oracle_answers, strict=True), 1
        ):
            if not any(item.enabled and item.action == action for item in menu(sc, idx, state)):
                _diverged(f"第 {turn} 步菜单中无此可选行为")
            result = step(sc, idx, state, action, oracle)
            if result.log.trace != answers:
                _diverged(f"第 {turn} 步答案不同")
            state = result.state
            steps.append(result)
        session = Session(save, idx, start, tuple(steps), oracle)
        logical, digest = _digests(session)
        if (
            save.final_logical_key != logical
            or save.numeric_state != list(oracle.numeric_state())
            or save.checkpoint_sha256 != digest
        ):
            _diverged("逻辑状态、显示历史、资产或随机流摘要不一致")
        return session
    except (ValueError, KeyError, IllegalAction, ScenarioFault) as exc:
        raise ScenarioLoadError(E_REPLAY_DIVERGED, str(exc)) from exc


def advance(
    save: RunSave,
    package: PlayPackage,
    catalog: Catalog,
    config: MetaConfig,
    action: str,
    *,
    saved_at: str,
) -> RunSave:
    """只可在已验证的最新检查点追加。文件层负责拒绝旧档分叉。"""
    session = replay(save, package, catalog, config)
    return advance_verified(session, package, catalog, config, action, saved_at=saved_at).save


def advance_verified(
    session: Session,
    package: PlayPackage,
    catalog: Catalog,
    config: MetaConfig,
    action: str,
    *,
    saved_at: str,
) -> Session:
    """消费存储层独占的已验证会话。成功和失败都会消耗原会话中的随机流。"""
    save = session.save
    if save.settled_at is not None or save.heir is not None:
        raise ValueError("已进入结算")
    result = step(package.play, session.idx, session.state, action, session.oracle)
    updated = save.model_copy(
        update={
            "actions": [*save.actions, action],
            "oracle_answers": [*save.oracle_answers, result.log.trace],
        }
    )
    current = replace(session, save=updated, steps=(*session.steps, result))
    return replace(current, save=_checkpoint(current, saved_at, catalog, config))
