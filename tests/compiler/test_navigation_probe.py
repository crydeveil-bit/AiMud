"""V4 三幕探针的真实导航与位移反例。"""

import json
from pathlib import Path

import pytest

from aimud.compiler.common import GateError
from aimud.contracts import issues
from aimud.contracts.pipeline import RenderedVariant, TextRenderBundle
from aimud.text_gates.narrative import check_narrative, identity

LIVE = (
    Path(__file__).resolve().parents[2]
    / "docs/reports/live-compile-2026-12-14/v4-live-medium-s1-probe"
)


def test_real_movement_labels_and_results_match_the_planned_graph():
    scenes = json.loads((LIVE / "G5.5-f4a02861e040.json").read_bytes())["content"]["scenes"]
    names = {s["id"]: identity(s["text"]["first_visit"][0]["seed"])[0] for s in scenes}
    moves = {}
    for scene in scenes:
        for action in scene["actions"]:
            for outcome, block in action["outcomes"]:
                for effect in block["effects"]:
                    if effect["type"] == "move_to":
                        dest = names[effect["scene"]]
                        moves[action["id"] + "/label"] = dest
                        moves[f"{action['id']}/outcome/{outcome}/text"] = dest
    checked = 0
    for sample in json.loads((LIVE / "passed-g6-samples.json").read_bytes()):
        part = TextRenderBundle.model_validate(sample["content"])
        rows = [
            dict(slot=v.slot, variant_index=v.variant_index, destination=moves[v.slot])
            for v in part.variants
            if v.slot in moves
        ]
        check_narrative(dict(places=names, slots=rows), part)
        checked += len(rows)
    assert checked == 58 * 2


@pytest.mark.parametrize("suffix", ["label", "outcome/success/text"])
@pytest.mark.parametrize(
    ("text", "accepted"),
    [
        ("沿遮光帘道走到 底片抽屉，帘布把灯影压成一道细线。", True),
        ("没有绕路，你走到　底片抽屉前。", True),
        ("不去药水储柜，改为前往底片抽屉。", True),
        ("你走到抽屉前，抽屉缝里透出一线暗光。", False),
        ("不 去 底片抽屉", False),
        ("你并未进入 底片抽屉。", False),
        ("你没能走到底片抽屉。", False),
        ("你并非前往底片抽屉。", False),
        ("前往底片抽屉失败，仍留在原处。", False),
        ("你看到了药水储柜，却没有前往底片抽屉。", False),
        ("看到底片抽屉", False),
        ("你走到了底片抽屉。", True),
        ("你走到 底片抽屉，回到了药水储柜。", False),
        ("不准前往底片抽屉", False),
        ("试图进入底片抽屉", False),
        ("前往底片抽屉未成功", False),
        ("想到底片抽屉", False),
        ("走到药水储柜，望向底片抽屉", False),
        ("前往底片抽屉的路被封死了。", False),
        ("走到底片抽屉间", False),
        ("先走到底片抽屉，随后进入药水储柜。", False),
    ],
)
def test_explicit_positive_movement_to_exact_destination(suffix, text, accepted):
    slot = f"AC_ruler__proof/{suffix}"
    places = dict(SC_proof="底片抽屉", SC_retouch="药水储柜", SC_extra="底片抽屉间")
    row = dict(slot=slot, variant_index=0, destination=places["SC_proof"])
    part = TextRenderBundle(
        variants=[RenderedVariant(slot=slot, variant_index=0, text=text)], journals={}, act_goals={}
    )
    if accepted:
        check_narrative(dict(places=places, slots=[row]), part)
    else:
        with pytest.raises(GateError) as exc:
            check_narrative(dict(places=places, slots=[row]), part)
        assert exc.value.code == issues.E_RENDER_INCOMPLETE
        assert slot in exc.value.issues[0].refs
