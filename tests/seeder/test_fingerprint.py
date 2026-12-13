"""G7 成品结构指纹，使用多幕对照夹具检验各特征。"""

import json
from hashlib import sha256
from pathlib import Path

import pytest
import rfc8785

from aimud.contracts import issues
from aimud.contracts.pipeline import materialize_structural_preview, strip_texts
from aimud.contracts.scenario import Scenario
from aimud.seeder.fingerprint import structural_fingerprint


@pytest.fixture
def raw():
    path = Path(__file__).resolve().parents[2] / "fixtures" / "acts" / "positive_3acts.json"
    return json.loads(path.read_bytes())


def test_structural_preview_and_full_text_share_jcs_digest(raw):
    sc = Scenario.model_validate(raw)
    draft = strip_texts(sc)
    expected = {
        "archetype": "investigation",
        "genre_shell": "水乡异闻",
        # SC_a 的两种到达 SC_b 的方式共享一条边，另有码头、浅滩和打断入口。
        "degrees": [(0, 4), (1, 0), (1, 1), (1, 1), (1, 1), (4, 1)],
        "act_count": 3,
        "choice_point_count": 2,
        "conclusion_depth": 1,
    }
    digest = sha256(rfc8785.dumps(expected)).hexdigest()
    assert structural_fingerprint(sc) == digest
    assert structural_fingerprint(draft) == digest
    assert structural_fingerprint(materialize_structural_preview(draft)) == digest


def test_order_names_and_prose_do_not_change_fingerprint(raw):
    original = structural_fingerprint(Scenario.model_validate(raw))
    raw["meta"].update(title="新标题", id="renamed", seed=99)
    raw["scenes"][0]["text"]["first_visit"][0]["text"] = "门外站着两人。"
    raw["scenes"].reverse()
    for scene in raw["scenes"]:
        scene["actions"].reverse()
    data = raw["structure"]["archetype_data"]
    data["conclusions"].reverse()
    data["choice_points"].reverse()
    altered = json.dumps(raw).replace("SC_trap", "SC_ford").replace("AC_trap__", "AC_ford__")
    assert structural_fingerprint(Scenario.model_validate_json(altered)) == original


@pytest.mark.parametrize("feature", ["genre", "acts", "choices", "topology", "depth"])
def test_changes_to_structural_features_change_digest(raw, feature):
    original = structural_fingerprint(Scenario.model_validate(raw))
    data = raw["structure"]["archetype_data"]
    if feature == "genre":
        raw["meta"]["genre_shell"] = "深海孤岛"
    elif feature == "acts":
        raw["structure"]["acts"].pop()
    elif feature == "choices":
        data["choice_points"].pop()
    elif feature == "topology":
        # 出度不变，将一条边移向同幕不同场景，仅改变入度分布。
        scene = next(s for s in raw["scenes"] if s["id"] == "SC_trap")
        scene["actions"][0]["outcomes"][0][1]["effects"][0]["scene"] = "SC_quay"
    elif feature == "depth":
        data["conclusions"][1]["support_sets"].append(["CN_mid"])
        data["conclusions"].reverse()
    assert structural_fingerprint(Scenario.model_validate(raw)) != original


@pytest.mark.parametrize(
    ("dependency", "code"),
    [("CN_unknown", issues.E_REF_MISSING), ("CN_final", issues.E_CONCLUSION_CYCLE)],
)
def test_malformed_conclusions_cannot_be_indexed(raw, dependency, code):
    mid, final = raw["structure"]["archetype_data"]["conclusions"]
    mid["support_sets"] = [[dependency]]
    final["support_sets"] = [["CN_mid"]]
    with pytest.raises(ValueError, match=code):
        structural_fingerprint(Scenario.model_validate(raw))


def test_dangling_exit_is_not_counted_as_another_scene(raw):
    scene = next(s for s in raw["scenes"] if s["id"] == "SC_trap")
    scene["actions"][0]["outcomes"][0][1]["effects"][0]["scene"] = "SC_missing"
    with pytest.raises(ValueError, match=issues.E_REF_MISSING):
        structural_fingerprint(Scenario.model_validate(raw))
