"""目录、角色、世界、局存档和评分金样。"""

import json
import os
import subprocess
import sys

import pytest
import rfc8785
from pydantic import ValidationError

from aimud.contracts.constants import SEED_MAX
from aimud.contracts.entry import entry_contexts, witness
from aimud.contracts.enums import Difficulty, EndingType
from aimud.contracts.freeze import freeze
from aimud.contracts.meta import (
    DEFAULT_META_CONFIG,
    Background,
    Catalog,
    CatalogItem,
    HeirSpec,
    ItemInstance,
    Loadout,
    MetaConfig,
    Profile,
    RunSave,
    World,
    rating,
    score,
)
from aimud.contracts.oracle import ActorProfile
from aimud.contracts.play import project_for_play
from aimud.contracts.scenario import EndingMeta, Scenario

NOW = "2026-12-13T01:02:03Z"
HASH = "a" * 64
PASSIVE = dict(instance_id="z", item="CI_lamp", uses_left=None)
ACTIVE = dict(instance_id="a", item="CI_oil", uses_left=2)
SHIFT = dict(tag="RQ_lore", levels=1)
DAMP = dict(cost_class="CC_mind")
DISP = dict(disp_class="DC_folk", levels=1)


def item(**kwargs):
    return (
        dict(
            id="CI_lamp",
            name="灯",
            description="旧灯",
            tags=["TG_light"],
            kind="passive",
            numeric=[SHIFT],
            uses=None,
            price=10,
            rarity="common",
        )
        | kwargs
    )


def catalog():
    return Catalog.model_validate(
        dict(version="1", items=[item(price=None), item(id="CI_oil", kind="consumable", uses=2)])
    )


def profile(**kwargs):
    return (
        dict(
            profile_id="p",
            name="人",
            created_at=NOW,
            proficiency=[1] * 8,
            proficiency_xp=[0] * 8,
            erosion=4,
            points=0,
            inventory=[ACTIVE, PASSIVE],
            carry=["z", "a"],
            status="active",
            hardcore=False,
        )
        | kwargs
    )


def summary(**kwargs):
    return (
        dict(
            run_id="r",
            profile_id="p",
            scenario_id="s",
            package_sha256=HASH,
            ending="ABANDON",
            outcome="lost",
            points_earned=0,
            points_delta=0,
            erosion_delta=-1,
            settled_at=NOW,
        )
        | kwargs
    )


def world(**kwargs):
    return (
        dict(
            profiles=[profile()],
            rules_version="2.0",
            catalog_version="1",
            library_sha256=HASH,
            history=[summary(run_id="z"), summary(run_id="a")],
            rest_claimed=["\U00010000", "\ue000"],
        )
        | kwargs
    )


def save(**kwargs):
    return (
        dict(
            run_id="r",
            profile_id="p",
            package_sha256=HASH,
            contracts_version="2.0.0",
            catalog_version="1",
            rules_version="2.0",
            profile_at_entry=profile(),
            entry_context={"hooks": ["HK_lamp"]},
            carried=[PASSIVE, ACTIVE],
            reserved=[0, 1],
            hook_instance={"HK_lamp": "a"},
            oracle_seed=SEED_MAX,
            actions=["AC_z__look", "AC_a__read"],
            oracle_answers=[[["cost:CS_y", 1], ["cost:CS_x", 0]], []],
            numeric_state=[None, 0],
            saved_at=NOW,
        )
        | kwargs
    )


@pytest.mark.parametrize(
    "bad",
    [
        dict(uses=1),
        dict(kind="consumable"),
        dict(kind="consumable", uses=0),
        dict(kind="consumable", uses=4),
        dict(kind="consumable", uses=True),
        dict(kind="consumable", uses=1, rarity="relic"),
        dict(price=0),
        dict(price=10001),
        dict(tags=[]),
        dict(tags=["TG_light"] * 2),
        dict(tags=["TG_light", "TG_key", "TG_ward", "TG_record"]),
        dict(numeric=[SHIFT, DAMP]),
        dict(numeric=[SHIFT | {"levels": 2}]),
        dict(numeric=[SHIFT | {"levels": True}]),
        dict(numeric=[DISP | {"levels": 2}]),
        dict(rarity="rare", numeric=[SHIFT, SHIFT | {"tag": "RQ_will"}]),
        dict(rarity="relic", numeric=[DAMP, DISP, SHIFT]),
        dict(rarity="rare", numeric=[DAMP, DAMP]),
    ],
)
def test_bad_catalog_item(bad):
    with pytest.raises(ValidationError):
        CatalogItem.model_validate(item(**bad))


def test_catalog_identity_and_versions():
    old = catalog()
    with pytest.raises(ValidationError):
        Catalog(version="2", items=old.items * 2)
    for update in [
        dict(version="1", items=[item()]),
        dict(version="2", items=[item(), item(id="CI_oil")]),
    ]:
        with pytest.raises(ValidationError):
            Catalog.model_validate(update, context={"previous_catalog": old})
    updated = old.model_dump()
    updated["version"] = "2"
    updated["items"][0]["price"] = 10000
    updated["items"].append(item(id="CI_new", rarity="rare", numeric=[SHIFT | {"levels": 2}, DISP]))
    assert (
        Catalog.model_validate(updated, context={"previous_catalog": old})
        .lookup("CI_new")
        .numeric[0]
        .levels
        == 2
    )


@pytest.mark.parametrize(
    "bad",
    [
        PASSIVE | {"uses_left": 1},
        ACTIVE | {"uses_left": None},
        ACTIVE | {"uses_left": 3},
        ACTIVE | {"uses_left": 0},
        ACTIVE | {"item": "CI_ghost"},
    ],
)
def test_instance_requires_catalog_consistency(bad):
    with pytest.raises(ValidationError):
        ItemInstance.model_validate(bad, context={"catalog": catalog()})


def test_context_witness_and_reservation(scenario_dict):
    raw = scenario_dict()
    raw["structure"]["entry_hooks"] = [
        dict(id="HK_lamp", requires_tag="TG_light", grants_item="IT_key", consume_on_use=False)
    ]
    sc = Scenario.model_validate(raw)
    cat = catalog()
    assert witness(sc.structure.entry_hooks[0], cat).id == "CI_oil"
    assert len(entry_contexts(sc, None)) == 1
    actor, ctx, hooks = Loadout.from_profile(Profile.model_validate(profile())).derive(sc, cat)
    assert actor.reserved == (0, 1) and actor.erosion_band == 1 and ctx.erosion_band is None
    assert ctx == entry_contexts(sc, cat)[1] and hooks == {"HK_lamp": "a"}
    raw["qualities"]["tiered"][0]["entry_binding"] = "erosion"
    sc = Scenario.model_validate(raw)
    contexts = entry_contexts(sc, cat)
    assert [(c.erosion_band, len(c.hooks)) for c in contexts] == [
        (i, j) for i in range(3) for j in range(2)
    ]
    passive = Profile.model_validate(profile(carry=["z"]))
    actor, ctx, hooks = Loadout.from_profile(passive).derive(sc, cat)
    assert ctx == contexts[3] and actor.reserved == (0,) and hooks == {"HK_lamp": "z"}
    with pytest.raises(ValidationError):
        ActorProfile((1,) * 8, actor.carried, (), 0)


@pytest.mark.parametrize(
    "bad",
    [
        dict(XP_PER_LEVEL=[1] * 7),
        dict(XP_PER_LEVEL=[0] * 4),
        dict(TRAIN_COST=[1] * 3),
        dict(TRAIN_COST=[1, 1, -1, 1]),
        dict(HEAL_STEP=-1),
        dict(REPEAT_RATIO_PCT=-1),
        dict(REPEAT_RATIO_PCT=101),
        dict(HEAL_CAP=SEED_MAX + 1),
        dict(BASE_R={"none": 0}),
        dict(DIFF_MULT_PCT={"D1": 80}),
        dict(XP_CAP_PER_RUN=False),
        dict(HARDCORE_KEEP_POINTS_PCT=0.3),
        dict(HEAL_BASE=float("nan")),
    ],
)
def test_config_domains(bad):
    with pytest.raises(ValidationError):
        MetaConfig.model_validate(bad)


def test_rules_and_allocation():
    config = DEFAULT_META_CONFIG
    assert config.TRAIN_COST == (60, 120, 200, 300) and config.XP_PER_LEVEL == (3, 5, 8, 12)
    with pytest.raises(ValidationError):
        MetaConfig.model_validate(dict(HEAL_STEP=2), context={"previous_config": config})
    bg = dict(id="BG_b", name="b", description="d", proficiency_delta=[2, 2] + [0] * 6)
    for delta in [[1] * 7, [-1, 2, 2, 1, 0, 0, 0, 0], [3, 1, 0, 0, 0, 0, 0, 0], [0] * 8]:
        with pytest.raises(ValidationError):
            Background.model_validate(bg | dict(proficiency_delta=delta))
    with pytest.raises(ValidationError):
        MetaConfig.model_validate(dict(backgrounds=[bg, bg]))
    heir = dict(
        profile_id="h", name="n", created_at=NOW, proficiency=[3, 3] + [1] * 6, background="BG_b"
    )
    config = MetaConfig.model_validate(dict(backgrounds=[bg]))
    assert sum(HeirSpec.model_validate(heir, context={"config": config}).proficiency) == 12
    for prof in [[1] * 8, [4, 2] + [1] * 6, [0, 3, 3, 2, 1, 1, 1, 1]]:
        with pytest.raises(ValidationError):
            HeirSpec.model_validate(heir | dict(proficiency=prof), context={"config": config})


@pytest.mark.parametrize(
    "bad",
    [
        dict(proficiency=[1] * 7),
        dict(proficiency=[5] * 8),
        dict(proficiency_xp=[0] * 7),
        dict(proficiency_xp=[5] * 8),
        dict(proficiency_xp=[-1] * 8),
        dict(proficiency=[4] * 8, proficiency_xp=[1] * 8),
        dict(carry=["z", "z"]),
        dict(carry=["x"]),
        dict(inventory=[ACTIVE, ACTIVE]),
        dict(status="retired", active_run="r"),
        dict(created_at="2026-12-13"),
        dict(created_at="2026-02-31T00:00:00Z"),
        dict(erosion=True),
        dict(erosion=11),
        dict(points=10**9 + 1),
    ],
)
def test_profile_domains(bad):
    with pytest.raises(ValidationError):
        Profile.model_validate(profile(**bad))


@pytest.mark.parametrize(
    "bad",
    [
        dict(profiles=[profile(), profile(inventory=[], carry=[])]),
        dict(profiles=[profile(), profile(profile_id="q")]),
        dict(
            profiles=[
                profile(active_run="r"),
                profile(profile_id="q", inventory=[], carry=[], active_run="r"),
            ]
        ),
        dict(profiles=[profile(active_run="z")]),
        dict(history=[summary(), summary()]),
        dict(history=[summary(profile_id="other")]),
        dict(main_arc=1),
        dict(rest_claimed=["s", "s"]),
        dict(first_clears=[dict(scenario_id="s", reward_key="k")] * 2),
        dict(catalog_version="2"),
    ],
)
def test_world_domains(bad):
    with pytest.raises(ValidationError):
        World.model_validate(world(**bad), context={"catalog": catalog()})


@pytest.mark.parametrize(
    "bad",
    [
        dict(oracle_seed=SEED_MAX + 1),
        dict(oracle_seed=True),
        dict(reserved=[1]),
        dict(reserved=[1, 0]),
        dict(carried=[ACTIVE, PASSIVE]),
        dict(hook_instance={}),
        dict(numeric_state=[None, 2]),
        dict(numeric_state=[0, 0]),
        dict(oracle_answers=[]),
        dict(oracle_answers=[[["cost:x", True]], []]),
        dict(entry_context={"hooks": ["HK_lamp", "HK_lamp"]}),
    ],
)
def test_save_domains(bad):
    with pytest.raises(ValidationError):
        RunSave.model_validate(save(**bad))


@pytest.mark.parametrize(
    ("ending", "outcome", "reward", "seen", "first", "expected"),
    [
        ("fail", "dead", "none", 2, True, 0),
        ("hidden", "lost", "none", 2, True, 0),
        ("survive", "escaped", "minor", 0, True, 0),
        ("hidden", "escaped", "major", 0, True, 0),
        ("survive", "escaped_wounded", "minor", 1, True, 13),
        ("hidden", "escaped", "major", 1, True, 104),
        ("true_end", "escaped", "standard", 0, True, 30),
        ("true_end", "escaped", "standard", 1, False, 7),
        ("true_end", "escaped_wounded", "standard", 2, True, 100),
    ],
)
def test_score(ending, outcome, reward, seen, first, expected):
    meta = EndingMeta.model_validate(dict(outcome=outcome, reward_class=reward, reward_key="r"))
    assert (
        score(EndingType(ending), meta, seen, 2, Difficulty.D2, first, DEFAULT_META_CONFIG)
        == expected
    )


def test_rating_and_difficulty():
    assert score(None, None, 0, 0, Difficulty.D2, True, DEFAULT_META_CONFIG) == 0
    assert [
        rating(Profile.model_validate(profile(proficiency=[level] * 8))) for level in range(5)
    ] == [1, 1, 3, 4, 4]
    meta = EndingMeta.model_validate(
        dict(outcome="escaped", reward_class="standard", reward_key="r")
    )
    assert [
        score(EndingType.true_end, meta, 1, 1, d, True, DEFAULT_META_CONFIG) for d in Difficulty
    ] == [80, 100, 130, 160]


def test_canonical_cross_process(migrated):
    r = migrated["micro"]
    w = World.model_validate(world(), context={"catalog": catalog()})
    run = RunSave.model_validate(save(), context={"catalog": catalog()})
    assert w.rest_claimed == ["\ue000", "\U00010000"]
    assert [h.run_id for h in w.history] == ["z", "a"]
    assert run.profile_at_entry.carry == ["z", "a"]
    assert (
        run.actions == ["AC_z__look", "AC_a__read"] and run.oracle_answers[0][0][0] == "cost:CS_y"
    )
    objects = [r.scenario, project_for_play(freeze(r.scenario, r.provenance)), w, run]
    payload = [o.model_dump(mode="json") for o in objects]
    golden = rfc8785.dumps(payload)
    assert b'"rest_claimed":["\xee\x80\x80","\xf0\x90\x80\x80"]' in golden
    payload[2]["rest_claimed"].reverse()
    script = """
import sys,json,rfc8785
from aimud.contracts.scenario import Scenario
from aimud.contracts.play import PlayPackage
from aimud.contracts.meta import World,RunSave
data=json.loads(sys.stdin.buffer.read())
types=Scenario,PlayPackage,World,RunSave
out=[cls.model_validate(o).model_dump(mode="json") for cls,o in zip(types,data)]
sys.stdout.buffer.write(rfc8785.dumps(out))
"""
    for seed in ("11", "72"):
        assert (
            subprocess.check_output(
                [sys.executable, "-c", script],
                input=json.dumps(payload).encode(),
                env=dict(os.environ, PYTHONHASHSEED=seed),
            )
            == golden
        )


def test_catalog_snapshot_hash_and_export_reference(migrated):
    from hashlib import sha256

    from aimud.contracts import issues
    from aimud.contracts.freeze import ScenarioLoadError, canonical_bytes, load_frozen
    from aimud.contracts.play import load_play_package

    cat = catalog()
    digest = sha256(canonical_bytes(cat)).hexdigest()
    r = migrated["micro"]
    data = r.scenario.model_dump()
    data["qualities"]["items"][0]["exportable"] = "CI_oil"
    sc = Scenario.model_validate(data)
    with pytest.raises(ScenarioLoadError) as exc:
        freeze(sc, r.provenance)
    assert exc.value.code == issues.E_CATALOG_REQUIRED
    provenance = r.provenance.model_copy(update={"catalog_version": "1"})
    frozen = freeze(sc, provenance, catalog=cat, catalog_sha256=digest)
    package = project_for_play(frozen)
    for reader, obj in ((load_frozen, frozen), (load_play_package, package)):
        assert reader(obj.model_dump_json(), catalog=cat, catalog_sha256=digest) == obj
        with pytest.raises(ScenarioLoadError) as exc:
            reader(obj.model_dump_json(), catalog=cat, catalog_sha256=HASH)
        assert exc.value.code == issues.E_HASH_MISMATCH
        with pytest.raises(ScenarioLoadError) as exc:
            reader(obj.model_dump_json(), catalog=Catalog(version="1", items=[]))
        assert exc.value.code == issues.E_CATALOG_DEF
