"""用真实三幕图检查两种轻模型门禁的输入边界与问题定位。"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from aimud.archetypes import InvestigationPlugin
from aimud.contracts import issues
from aimud.contracts.analysis import TextUsage
from aimud.contracts.config import ACTS_TEST_SCALE, MetricsConfig
from aimud.contracts.enums import ScaleTier, Severity
from aimud.contracts.meta import Catalog
from aimud.contracts.pipeline import SceneContract
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.llm import FakeLLMClient, load_prompt
from aimud.text_gates.interactions import grounded_mentions
from aimud.text_gates.model_gates import run_model_gates
from aimud.text_gates.reading import Reading
from aimud.validator import validate


@pytest.fixture(scope="module")
def acts():
    root = Path(__file__).resolve().parents[2] / "fixtures" / "acts"
    data = json.loads((root / "positive_3acts.json").read_bytes())
    data["truth"]["entities"][0]["aliases"] = ["无名船"]
    sc = Scenario.model_validate(data)
    catalog = Catalog.model_validate_json((root / "catalog.json").read_bytes())
    metrics = MetricsConfig(tier=ScaleTier.acts_test, thresholds=(), technical=True)
    report, graph = validate(
        sc, ACTS_TEST_SCALE, metrics, InvestigationPlugin(ACTS_TEST_SCALE), catalog
    )
    assert report.passed and graph is not None
    return sc, build_index(sc), graph


def _deck_contract() -> SceneContract:
    return SceneContract.model_validate(
        dict(
            scene="SC_b",
            act="AT_b",
            kind="normal",
            summary="甲板",
            exits=[],
            related_facts=["FC_x"],
            must_provide=[],
            budgets=dict(
                min_actions=1,
                max_actions=10,
                max_effectful_once=5,
                max_local_knowledge=1,
                max_local_flags=1,
                max_time_cost=1,
                allowed_tiered=[],
            ),
            interactables=["EN_boat"],
            expected_entry="登船",
            tone_beat="unease",
        )
    )


@pytest.mark.parametrize("reject", [False, True])
def test_light_reviews_and_issue_locations(acts, reject):
    sc, idx, graph = acts
    scenes = []
    forbidden = {}
    interactions, system_a = load_prompt("M12a", "interactables", 1)
    spoiler, system_b = load_prompt("M12a", "spoiler", 1)

    def respond(request):
        assert (request.layer, request.tier, request.run_id) == ("G7", "light", "review")
        payload = json.loads(request.user_prompt)
        if request.prompt_version == interactions:
            assert request.system_prompt == system_a
            scenes.append(payload)
            if reject and "钟座里刻着一排潮汐线。" in payload["outcomes"]:
                return {"undeclared": ["钟座", "钟座"]}
            return {"undeclared": []}
        assert request.prompt_version == spoiler and request.system_prompt == system_b
        assert (
            next(iter(payload)) == "forbidden_facts" and list(payload)[-1] == "items"
        )  # 批次共享的许可边界置于动态正文之前
        items = payload["items"]
        assert 1 <= len(items) <= 12
        assert [i["id"] for i in items] == list(range(len(items)))
        flagged = []
        for item in items:
            forbidden[item["text"]] = payload["forbidden_facts"]
            if reject and item["text"] == "值班室有三面舷窗，每面窗外都有人挥手。":
                flagged.extend([item["id"]] * 2)
        return {"flagged": flagged}

    client = FakeLLMClient(respond)
    found = run_model_gates(
        sc, idx, graph, contracts=[_deck_contract()], llm_client=client, run_id="review"
    )
    if reject:
        assert [(i.code, i.refs) for i in found] == [
            (issues.M_UNDECLARED_INTERACTABLE, ["SC_b"]),
            (issues.M_SEMANTIC_SPOILER, ["SC_c/first_visit", "1"]),
        ]
        assert all(i.severity == Severity.error and i.layer == "MODEL" for i in found)
        assert "钟座" in found[0].message
    else:
        assert found == []

    assert len(client.calls) - len(scenes) < len(forbidden)
    assert len(scenes) == len(sc.scenes)
    deck = scenes[idx.scene_ids.index("SC_b")]
    assert deck["interactables"] == [{"name": "渡船", "aliases": ["无名船"]}]
    assert deck["first_visit"] == ["甲板的铜钟没有钟舌。"]
    assert deck["revisit"] == ["甲板上的水迹绕过铜钟。"]
    assert deck["overlays"] == ["空钟仍在微微颤动。"]
    assert "拉动钟绳" in deck["menu"] and "抓住湿手" not in deck["menu"]
    assert "钟座里刻着一排潮汐线。" in deck["outcomes"]
    assert scenes[0]["overlays"] == [] and scenes[0]["interactables"] == []
    assert "查看缆柱" in scenes[0]["menu"]

    # 结果在授予 KN_a 之后取样，选项文字则取行动前知识。
    all_facts = [f.statement for f in sc.truth.facts]
    assert forbidden["查看缆柱"] == all_facts
    assert forbidden["石槽里压着船印，还有两串珠子和一枚螺壳。"] == all_facts[1:]
    # 同一文本位的两个变体分别持有与不持有 KN_sum。
    assert forbidden["航标在图上对齐了。值班室里有三面舷窗。"] == [all_facts[0], all_facts[3]]
    assert forbidden["值班室有三面舷窗，每面窗外都有人挥手。"] == all_facts
    assert forbidden["空钟仍在微微颤动。"] == all_facts
    assert all(v.text not in forbidden for ending in sc.endings for v in ending.text)
    assert all(k.journal in forbidden for k in sc.qualities.knowledge)
    assert forbidden["缆柱上有未干的盐渍。"] == all_facts


def test_empty_interactables_still_checks_menu_and_blocks_unmet_promises(acts):
    original, idx, graph = acts
    sc = original.model_copy(deep=True)
    first = sc.scenes[idx.scene_ids.index("SC_b")].text.first_visit
    first[0] = first[0].model_copy(update={"text": "请打开桌上带密码锁的铁盒。"})
    contract = _deck_contract().model_copy(update={"interactables": []})

    def respond(request):
        if request.prompt_version == "M12a/spoiler.v1":
            return {"flagged": []}
        data = json.loads(request.user_prompt)
        if "请打开桌上带密码锁的铁盒。" in data["first_visit"]:
            assert data["interactables"] == [] and "拉动钟绳" in data["menu"]
            assert "仅对照 menu 检查" in request.system_prompt
            return {"undeclared": ["铁盒"]}
        return {"undeclared": []}

    found = run_model_gates(
        sc,
        build_index(sc),
        graph,
        contracts=[contract],
        llm_client=FakeLLMClient(respond),
        run_id="empty",
    )
    (issue,) = found
    assert issue.code == issues.M_UNDECLARED_INTERACTABLE
    assert issue.severity == Severity.error and issue.refs == ["SC_b"]


def test_spoiler_requires_both_minimum_and_visibility(acts):
    sc, idx, _ = acts
    # 即使取样给出全部知识，第一幕材料在 C 幕不可见，跨档事件只取各幕交集。
    samples = SimpleNamespace(
        text_usage=[
            TextUsage(slot, 0, 1, frozenset(idx.knowledge_ids), False)
            for slot in ("SC_c/first_visit", "EV_tide/text")
        ]
    )
    sent = []

    def respond(request):
        if request.prompt_version == "M12a/interactables.v1":
            return {"undeclared": []}
        sent.append(json.loads(request.user_prompt))
        return {"flagged": []}

    found = run_model_gates(
        sc,
        idx,
        samples,
        reading=Reading(),
        contracts=[],
        llm_client=FakeLLMClient(respond),
        run_id="scope",
    )
    assert found == []
    assert [
        {"items": [{"id": 0, "text": item["text"]}], "forbidden_facts": batch["forbidden_facts"]}
        for batch in sent
        for item in batch["items"]
        if item["slot"] in {"SC_c/first_visit", "EV_tide/text"}
    ] == [
        {
            "items": [{"id": 0, "text": "航标在图上对齐了。值班室里有三面舷窗。"}],
            "forbidden_facts": ["石缆是真正的登船索。"],
        },
        {
            "items": [{"id": 0, "text": "水痕爬上了你的手背。"}],
            "forbidden_facts": [f.statement for f in sc.truth.facts],
        },
    ]


def test_spoiler_batch_bounds_retry_and_order(acts, monkeypatch):
    sc, idx, _ = acts
    slot = SimpleNamespace(
        name="SC_c/first_visit",
        act="AT_c",
        limit=220,
        fixed_facts=None,
        texts=[str(i) for i in range(13)],
    )
    monkeypatch.setattr("aimud.text_gates.model_gates._slots", lambda *_: [slot])
    monkeypatch.setattr("aimud.text_gates.guidance._slots", lambda *_: [slot])
    samples = SimpleNamespace(
        text_usage=[TextUsage(slot.name, i, 1, frozenset(), False) for i in range(13)]
    )
    sizes = []

    def respond(req):
        if req.prompt_version == "M12a/interactables.v1":
            return {"undeclared": []}
        items = json.loads(req.user_prompt.splitlines()[0])["items"]
        sizes.append(len(items))
        if len(items) == 12:
            return {"flagged": [11, 0, 0]}
        return {"flagged": [1] if req.attempt == 1 else [0]}

    found = run_model_gates(
        sc,
        idx,
        samples,
        reading=Reading(),
        contracts=[],
        llm_client=FakeLLMClient(respond),
        run_id="batch",
    )
    assert sizes == [12, 1, 1]
    assert [i.refs for i in found] == [[slot.name, str(i)] for i in (0, 11, 12)]


def test_interaction_findings_preserve_all_grounded_mentions(acts):
    sc, idx, graph = acts

    def answer(request):
        if request.prompt_version == "M12a/spoiler.v1":
            return {"flagged": []}
        if "甲板的铜钟没有钟舌。" in json.loads(request.user_prompt.splitlines()[0])["first_visit"]:
            if request.attempt == 1:
                return {"undeclared": ["未出现的词"]}
            assert "核对 source" in request.user_prompt and "未出现的词" not in request.user_prompt
            return {"undeclared": ["铜钟", "钟座", "铜钟", "forged-secret"]}
        return {"undeclared": []}

    findings = run_model_gates(
        sc, idx, graph, contracts=[_deck_contract()], llm_client=FakeLLMClient(answer), run_id="r"
    )
    assert len(findings) == 1 and findings[0].refs == ["SC_b"]
    assert "铜钟、钟座" in findings[0].message and "secret" not in findings[0].message


def test_interaction_refs_distinguish_overlays_and_repeated_quotes(acts):
    sc, idx, graph = acts

    def answer(request):
        if request.prompt_version == "M12a/spoiler.v1":
            return {"flagged": []}
        payload = json.loads(request.user_prompt)
        if "空钟仍在微微颤动。" not in payload["overlays"]:
            return {"undeclared": []}
        return {
            "undeclared": [
                {"source": source, "index": 0, "quote": quote}
                for source, quote in [
                    ("first_visit", "铜钟"),
                    ("revisit", "铜钟"),
                    ("overlays", "空钟"),
                ]
            ]
        }

    (issue,) = run_model_gates(
        sc, idx, graph, contracts=[], llm_client=FakeLLMClient(answer), run_id="multi", workers=2
    )
    assert grounded_mentions(sc, issue) == [
        ("SC_b/first_visit", 0, "铜钟"),
        ("SC_b/revisit", 0, "铜钟"),
        ("OV_bell", 0, "空钟"),
    ]
    assert grounded_mentions(sc, issue.model_copy(update={"refs": issue.refs[:-1]})) == []


def test_scene_embargo_survives_grant_in_writer_repair_and_light_review(acts):
    from aimud.text_gates.guidance import repair_target, slot_rules

    sc, idx, graph = acts
    first = sc.truth.facts[0]
    contract = _deck_contract().model_copy(
        update={"scene": "SC_a", "act": "AT_a", "must_not_reveal": [first.id]}
    )
    key = ("AC_a__inspect/outcome/success/text", 0)
    assert first.id in slot_rules(sc, graph)[key]["allowed_facts"]
    assert first.id not in slot_rules(sc, graph, [contract])[key]["allowed_facts"]
    target = repair_target(sc, graph, [contract], {key})
    assert first.id not in target["facts"]

    def reply(request):
        if request.prompt_version == "M12a/interactables.v1":
            return {"undeclared": []}
        batch = json.loads(request.user_prompt)
        return {
            "flagged": [
                r["id"]
                for r in batch["items"]
                if r["slot"] == key[0] and first.statement in batch["forbidden_facts"]
            ]
        }

    (issue,) = run_model_gates(
        sc, idx, graph, contracts=[contract], llm_client=FakeLLMClient(reply), run_id="embargo"
    )
    assert issue.refs == [key[0], "0"] and issue.code == issues.M_SEMANTIC_SPOILER
