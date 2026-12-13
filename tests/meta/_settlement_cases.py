"""结算用例：从迁移过的 F1 构造发行包，用真实 M1 与 M13 逐步取得局档。"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from aimud.contracts.freeze import freeze
from aimud.contracts.meta import (
    DEFAULT_META_CONFIG,
    Catalog,
    HeirSpec,
    ItemInstance,
    Profile,
    RunSave,
    SettlementSummary,
    World,
)
from aimud.contracts.migrations import migrate_v1_to_v2
from aimud.contracts.play import PlayPackage, project_for_play
from aimud.contracts.scenario import Scenario
from aimud.meta.settlement import settle
from aimud.runtime.replay import advance, new_run

type D = dict[str, Any]

NOW = "2026-12-13T00:00:00Z"
CONFIG = DEFAULT_META_CONFIG
SPEC = HeirSpec(
    profile_id="heir", created_at=NOW, name="继承人", proficiency=(3, 3, 1, 1, 1, 1, 1, 1)
)
_FIX = Path(__file__).resolve().parents[2] / "fixtures" / "micro"
_SUPPLEMENT = (_FIX / "migration_v2.json").read_bytes()
_BASE = migrate_v1_to_v2(
    (_FIX / "scenario.json").read_bytes(),
    _SUPPLEMENT,
    _SUPPLEMENT,
    old_scale=(_FIX / "scale.json").read_bytes(),
    old_metrics=(_FIX / "metrics.json").read_bytes(),
    validator_version="test",
    migrated_at=NOW,
)

CAT = Catalog.model_validate(
    {
        "version": "inventory",
        "items": [
            dict(
                id="CI_pass",
                name="车票",
                description="测试票",
                kind="passive",
                tags=["TG_light"],
                numeric=[],
                rarity="common",
                price=10,
            ),
            dict(
                id="CI_oil",
                name="灯油",
                description="减轻不安",
                kind="consumable",
                uses=3,
                tags=["TG_light"],
                numeric=[{"cost_class": "CC_mind"}],
                rarity="rare",
                price=50,
            ),
            dict(
                id="CI_relic",
                name="灯芯",
                description="珍藏",
                kind="passive",
                tags=["TG_ward"],
                numeric=[],
                rarity="relic",
            ),
        ],
    }
)


def item(key: str, ci: str = "CI_pass", uses: int | None = None) -> ItemInstance:
    return ItemInstance(instance_id=key, item=ci, uses_left=uses)


def profile(**updates: Any) -> Profile:
    return Profile.model_validate(
        dict(
            profile_id="main",
            name="玩家",
            created_at=NOW,
            proficiency=(1,) * 8,
            proficiency_xp=(0,) * 8,
            erosion=0,
            points=0,
            inventory=[],
            carry=[],
            status="active",
            hardcore=False,
        )
        | updates,
        context={"catalog": CAT, "config": CONFIG},
    )


def world(*profiles: Profile) -> World:
    return World(
        profiles=list(profiles),
        rules_version=CONFIG.version,
        catalog_version=CAT.version,
        library_sha256="0" * 64,
    )


def end(name: str) -> D:
    return {"type": "end_scenario", "ending": name}


def grant(key: str = "KN_ledger_names") -> D:
    return {"type": "grant_knowledge", "k": key}


def add(
    d: D,
    name: str,
    *effects: D,
    tag: str | None = None,
    xp_key: str | None = None,
    cost: bool = False,
    scene: str = "platform",
    allow_failure: bool = False,
) -> None:
    text = [{"when": None, "text": "测试"}]
    target = next(s for s in d["scenes"] if s["id"] == "SC_" + scene)
    outcomes = ["success", "failure"] if allow_failure else ["success"]
    block = dict(
        effects=list(effects),
        text=text,
        narration_seed="测试",
        cost_tags=[dict(var="CS_dread", intensity="heavy")] if cost else [],
    )
    target["actions"].append(
        dict(
            id=f"AC_{scene}__{name}",
            label=text,
            visible_when={"op": "true"},
            time_cost=1,
            repeat="repeatable",
            outcomes=[[o, block] for o in outcomes],
            xp_key=xp_key,
            check=dict(tag=tag, risk="mid", outcomes_allowed=outcomes) if tag else None,
        )
    )


def package(edit: Callable[[D], None] | None = None) -> PlayPackage:
    d = _BASE.scenario.model_dump(mode="json", by_alias=True)
    for name, outcome, reward in (
        ("secret", "escaped", "standard"),
        ("injured", "escaped_wounded", "minor"),
        ("dead", "dead", "none"),
        ("lost", "lost", "none"),
    ):
        d["endings"].append(
            {
                **d["endings"][0],
                "id": "ED_" + name,
                "type": "hidden",
                "meta": dict(outcome=outcome, reward_class=reward, reward_key=name),
            }
        )
        add(d, name, end("ED_" + name))
    add(d, "truth", end("ED_true_name"))
    add(d, "survive", end("ED_survive_dawn"))
    add(d, "fail", end("ED_fail_drowned"))
    add(d, "clue", grant(), tag="RQ_perception", xp_key="board")
    add(d, "cost", cost=True)
    d["codex_entries"] = [
        dict(
            id="CX_memory",
            title="归途",
            text="第一版",
            fact_refs=["FC_ledger_names"],
            world_anchors=[],
            unlock_on=["ED_true_name"],
        )
    ]
    if edit:
        edit(d)
    provenance = _BASE.provenance.model_copy(update={"catalog_version": CAT.version})
    return project_for_play(freeze(Scenario.model_validate(d), provenance, catalog=CAT))


PKG = package()


def play(
    w: World,
    *actions: str,
    pkg: PlayPackage = PKG,
    run_id: str = "r",
    seed: int = 0,
    pid: str = "main",
) -> tuple[World, RunSave]:
    p = next(p for p in w.profiles if p.profile_id == pid)
    save = new_run(p, pkg, CAT, CONFIG, run_id=run_id, oracle_seed=seed, saved_at=NOW)
    locked = p.model_copy(update={"active_run": run_id})
    current = w.model_copy(update={"profiles": [locked if x is p else x for x in w.profiles]})
    for name in actions:
        action = name if name.startswith("AC_") else "AC_platform__" + name
        save = advance(save, pkg, CAT, CONFIG, action, saved_at=NOW)
    return current, save


def finish(
    w: World,
    *actions: str,
    pkg: PlayPackage = PKG,
    run_id: str = "r",
    pid: str = "main",
    heir: HeirSpec | None = None,
    abandon: bool = False,
) -> tuple[World, SettlementSummary]:
    current, save = play(w, *actions, pkg=pkg, run_id=run_id, pid=pid)
    return settle(current, save, pkg, CAT, CONFIG, abandon=abandon, settled_at=NOW, heir=heir)
