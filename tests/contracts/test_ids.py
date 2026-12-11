"""ID 辅助函数（D3）与 ID 类型的 JSON Schema。"""

import pytest
from pydantic import TypeAdapter

from aimud.contracts.ids import (
    KnowledgeId,
    id_prefix,
    is_local_id,
    local_scene_slug,
    scene_slug,
)


@pytest.mark.parametrize(
    ("id_", "prefix"),
    [("KN_a", "KN"), ("KN_ward3__x", "KN"), ("AC_start__look", "AC"), ("RQ_perception", "RQ")],
)
def test_id_prefix(id_: str, prefix: str) -> None:
    assert id_prefix(id_) == prefix


@pytest.mark.parametrize(
    ("id_", "local"),
    [("KN_a", False), ("KN_ward3__x", True), ("AC_start__look", True), ("SC_a_b", False)],
)
def test_is_local_id(id_: str, local: bool) -> None:
    assert is_local_id(id_) is local


@pytest.mark.parametrize(
    ("id_", "slug"),
    [
        ("KN_ward3__bloodstain", "ward3"),
        ("AC_ward_3__look_around", "ward_3"),
        ("EV_a__b", "a"),
        ("KN_a", None),
        ("SC_ward3", None),
    ],
)
def test_local_scene_slug(id_: str, slug: str | None) -> None:
    assert local_scene_slug(id_) == slug


@pytest.mark.parametrize(
    ("sid", "slug"), [("SC_ward3", "ward3"), ("SC_old_well", "old_well"), ("SC_a", "a")]
)
def test_scene_slug(sid: str, slug: str) -> None:
    assert scene_slug(sid) == slug


def test_local_scene_slug_matches_scene_slug() -> None:
    assert local_scene_slug("AC_old_well__peek") == scene_slug("SC_old_well")


def test_id_json_schema_has_pattern() -> None:
    schema = TypeAdapter(KnowledgeId).json_schema()
    assert schema["type"] == "string"
    assert schema["pattern"].startswith("^")
