"""M3 实际路径上的开局推导、换幕投影、终局计分和撤离回退。"""

from copy import deepcopy

import pytest
from sim_helpers import F1_SCALE, LOADOUT, f1_dict

from aimud.contracts.entry import EntryContext
from aimud.contracts.meta import Catalog
from aimud.contracts.oracle import ItemInstance
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index, get_item, get_tier, knowledge_set
from aimud.oracle import oracle_factory
from aimud.sim.policies import EvacuatePolicy, derive_seed
from aimud.sim.runner import simulate
from aimud.validator.plugins.investigation import InvestigationPlugin
from aimud.validator.properties import compute_properties
from aimud.validator.search import Graph, search

CATALOG = Catalog.model_validate(
    {
        "version": "test",
        "items": [
            dict(
                id="CI_pass",
                name="车票",
                description="单程",
                tags=["TG_key"],
                kind="consumable",
                uses=2,
                numeric=[],
                price=5,
                rarity="common",
            )
        ],
    }
)


def _scenario(kind: str, outcome: str) -> Scenario:
    """沿用 F1 的声明，缩减为一条两回合路线，刻意令首次授予与换幕同一步发生。"""
    data = f1_dict()
    first = data["scenes"][0]
    first["actions"] = first["actions"][:1]
    second = deepcopy(first)
    data["scenes"] = [first, second]
    second.update(id="SC_exit", act="AT_exit")
    second["text"]["first_visit"] = [{"text": "月 \n 台"}]
    data["overlays"] = [
        dict(id="OV_exit", scene="SC_exit", order=0, when={"op": "true"}, text="亮　灯")
    ]
    one = first["actions"][0]["outcomes"][0][1]
    one["text"] = [{"text": "过\n桥"}]
    one["effects"].extend(
        [
            dict(type="give_item", var="IT_old_ticket", count=1),
            dict(type="advance_act", act="AT_exit", entry="SC_exit"),
        ]
    )
    second["actions"][0]["id"] = "AC_exit__go"
    two = second["actions"][0]["outcomes"][0][1]
    two.update(text=[{"text": "下车"}], effects=[dict(type="grant_knowledge", k="KN_last")])

    q = data["qualities"]
    q["items"][0]["exportable"] = "CI_pass"
    q["items"].append(dict(q["items"][0], id="IT_pass", exportable=None))
    q["tiered"] = [dict(q["tiered"][0], entry_binding="erosion", cross_events=[])]
    q["knowledge"] = [
        q["knowledge"][0],
        dict(q["knowledge"][0], id="KN_last", act="AT_exit"),
        dict(q["knowledge"][0], id="KN_event", act="AT_exit"),
    ]
    structure = data["structure"]
    structure["entry_hooks"] = [
        dict(id="HK_pass", requires_tag="TG_key", grants_item="IT_pass", consume_on_use=True)
    ]
    structure["archetype_data"].update(choice_points=[], conclusions=[])
    act = structure["acts"][0]
    act.update(
        time=dict(ticks=1, steps_per_tick=1), clock=dict(ticks=[dict(tick=1, events=["EV_first"])])
    )
    structure["acts"].append(
        dict(
            act,
            id="AT_exit",
            order=1,
            entry_scenes=["SC_exit"],
            clock=dict(ticks=[dict(tick=1, events=["EV_last"])]),
        )
    )
    ending = data["endings"][0]
    ending.update(type=kind, text=[{"text": "终"}])
    ending["meta"].update(
        outcome=outcome, reward_class="standard" if kind == "true_end" else "none"
    )
    data["events"] = [
        dict(
            id="EV_first",
            kind="tick",
            effects=[one["effects"][-1]],
            narration_seed="换幕",
            text=[{"text": "未触发"}],
        ),
        dict(
            id="EV_last",
            kind="tick",
            effects=[
                dict(type="grant_knowledge", k="KN_event"),
                dict(type="end_scenario", ending=ending["id"]),
            ],
            narration_seed="钟",
            text=[{"text": "钟 声"}],
        ),
    ]
    return Scenario.model_validate(data)


@pytest.mark.parametrize(
    ("kind", "outcome", "exclude_last"),
    [
        ("survive", "escaped", True),
        ("hidden", "escaped_wounded", True),
        ("hidden", "dead", False),
        ("true_end", "escaped", False),
    ],
)
def test_scoring_uses_seen_and_omits_final_grants_only_on_safe_extraction(
    kind: str,
    outcome: str,
    exclude_last: bool,
) -> None:
    sc = _scenario(kind, outcome)
    idx = build_index(sc)
    graph = Graph(sc, idx, F1_SCALE)
    search(graph, CATALOG)
    compute_properties(graph)
    policy = EvacuatePolicy()
    loadout = LOADOUT.model_copy(
        update=dict(
            erosion_band=2, carried=(ItemInstance(instance_id="pass", item="CI_pass", uses_left=2),)
        )
    )
    observations = []
    seeds = []

    def factory(seed, profile, catalog):
        seeds.append(seed)
        assert profile.reserved == (1,) and catalog is CATALOG
        return oracle_factory(seed, profile, catalog)

    records = simulate(
        sc,
        idx,
        policy,
        factory,
        3,
        1729,
        graph.view,
        InvestigationPlugin(F1_SCALE),
        loadout=loadout,
        catalog=CATALOG,
        _on_turn=lambda i, s, result: observations.append((i, s, result)),
    )
    assert seeds == [derive_seed(1729, "evacuate", i, "o") for i in range(3)]
    assert len(observations) == 6
    for i, record in enumerate(records):
        assert record.profile.erosion_band == 2
        assert record.entry_context == EntryContext(hooks=frozenset({"HK_pass"}), erosion_band=2)
        index, opening, advanced = observations[2 * i]
        assert index == i and get_item(idx, opening, "IT_pass") == 1
        assert get_tier(idx, opening, "CS_dread") == 2
        assert knowledge_set(idx, advanced.state) == frozenset()
        assert record.new_knowledge == [True, True]
        assert record.final_seen_knowledge == {"KN_ledger_names", "KN_last", "KN_event"}
        assert record.scoring_knowledge == (
            {"KN_ledger_names"} if exclude_last else record.final_seen_knowledge
        )
        assert record.final_export_bank == (1,)
        # 换幕步计入结果、新幕首访与叠加，终局步计入结果、事件与结局。
        assert record.turn_chars == [6, 5]
        assert record.guaranteed_at_entry == (kind == "survive")
        assert record.fallback_count == (0 if kind == "survive" else 2)
