"""文本模型与 text_slot_id。"""

from typing import Any

import pytest
from pydantic import ValidationError

from aimud.contracts.enums import Outcome
from aimud.contracts.text import SceneOverlay, SceneText, TextRef, TextVariant, text_slot_id


def test_slot_ids_seven_kinds() -> None:
    assert text_slot_id("label", "AC_a__x") == "AC_a__x/label"
    assert text_slot_id("outcome", "AC_a__x", Outcome.success) == "AC_a__x/outcome/success/text"
    assert text_slot_id("outcome", "AC_a__x", Outcome.failure) == "AC_a__x/outcome/failure/text"
    assert text_slot_id("outcome", "AC_a__x", Outcome.partial) == "AC_a__x/outcome/partial/text"
    assert text_slot_id("event", "EV_boom") == "EV_boom/text"
    assert text_slot_id("event", "EV_a__x") == "EV_a__x/text"
    assert text_slot_id("first_visit", "SC_a") == "SC_a/first_visit"
    assert text_slot_id("revisit", "SC_a") == "SC_a/revisit"
    assert text_slot_id("overlay", "OV_a__x") == "OV_a__x"
    assert text_slot_id("ending", "ED_true") == "ED_true/text"


@pytest.mark.parametrize(
    ("kind", "owner", "outcome"),
    [
        ("outcome", "AC_a__x", None),  # 缺 outcome
        ("label", "AC_a__x", Outcome.success),  # 多余 outcome
        ("event", "EV_a", Outcome.success),
        ("ending", "ED_a", Outcome.failure),
        ("label", "EV_a", None),  # 前缀不匹配
        ("outcome", "SC_a", Outcome.success),
        ("event", "AC_a__x", None),
        ("first_visit", "AC_a__x", None),
        ("revisit", "ED_a", None),
        ("overlay", "SC_a", None),
        ("ending", "OV_a", None),
        ("bogus", "SC_a", None),
    ],
)
def test_slot_id_errors(kind: Any, owner: str, outcome: Any) -> None:
    with pytest.raises(ValueError):
        text_slot_id(kind, owner, outcome)


def test_text_models_frozen_and_forbid_extra() -> None:
    tv = TextVariant.model_validate({"when": None, "text": "x"})
    with pytest.raises(ValidationError):
        tv.text = "y"
    with pytest.raises(ValidationError) as ei:
        TextVariant.model_validate({"when": None, "text": "x", "extra": 1})
    assert ei.value.errors()[0]["type"] == "extra_forbidden"
    with pytest.raises(ValidationError):
        TextRef.model_validate({"slot": "s", "variant_index": -1})
    TextRef.model_validate({"slot": "s", "variant_index": 0})


def test_scene_text_and_overlay() -> None:
    st = SceneText.model_validate(
        {"first_visit": [{"when": None, "text": "a"}], "revisit": [{"when": None, "text": "b"}]}
    )
    assert st.first_visit[0].text == "a"
    ov = SceneOverlay.model_validate(
        {"id": "OV_s__a", "scene": "SC_s", "when": {"op": "true"}, "order": 1, "text": "t"}
    )
    assert ov.order == 1
    with pytest.raises(ValidationError):
        SceneOverlay.model_validate(
            {"id": "OV_s__a", "scene": "SC_s", "when": {"op": "true"}, "order": -1, "text": "t"}
        )
