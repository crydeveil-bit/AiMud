"""仅持有发行包者看不到承诺原文，重算公开摘要也不能重新签发。"""

import hashlib
import hmac
import json
import secrets
from pathlib import Path

import pytest
import rfc8785

from aimud.contracts import issues
from aimud.contracts.freeze import ScenarioLoadError, canonical_bytes, freeze, load_frozen
from aimud.contracts.play import load_play_package, project_for_play, verify_settlement

REPORTS = Path(__file__).resolve().parents[2] / "docs/reports/live-compile-2026-12-14"
V4 = REPORTS / "v2-live-medium-s1-v4-frozen"


@pytest.fixture(scope="module")
def release():
    source = load_frozen((V4 / "frozen.json").read_text("utf-8"))
    key = secrets.token_bytes(32)
    return source, key, project_for_play(source, settlement_key=key)


@pytest.mark.parametrize("folder", [V4, REPORTS / "v2-live-small-s1-frozen"])
def test_old_package_keeps_wire_bytes_and_world_library_digest(folder):
    raw = (folder / "play.json").read_bytes()
    old = load_play_package(raw.decode("utf-8"))
    source = load_frozen((folder / "frozen.json").read_text("utf-8"))
    assert old.settlement is None and project_for_play(source) == old
    assert old.model_dump_json().encode() == raw
    assert canonical_bytes(old) == rfc8785.dumps(json.loads(raw))
    if folder != V4:
        assert project_for_play(source, settlement_key=secrets.token_bytes(32)) == old


def test_seal_reproducible_but_independent_of_other_issuers(release):
    source, key, package = release
    assert project_for_play(source, settlement_key=key) == package
    assert load_play_package(package.model_dump_json(), settlement_key=key) == package
    old = project_for_play(source)
    assert package.model_dump(exclude={"settlement", "sha256"}) == old.model_dump(
        exclude={"sha256"}
    )
    other_key = secrets.token_bytes(32)
    other = project_for_play(source, settlement_key=other_key)
    assert len({old.sha256, package.sha256, other.sha256}) == 3
    assert package.settlement.questions != other.settlement.questions
    with pytest.raises(ScenarioLoadError, match=issues.E_HASH_MISMATCH):
        load_play_package(package.model_dump_json(), settlement_key=other_key)
    with pytest.raises(ScenarioLoadError, match=issues.E_VERSION_LOCK):
        verify_settlement(package, None)
    with pytest.raises(ScenarioLoadError, match=issues.E_VERSION_LOCK):
        project_for_play(source, settlement_key=key[:-1])


def test_no_cleartext_or_public_answer_lookup(release):
    source, key, package = release
    base = project_for_play(source).sha256
    seal = package.settlement
    text = seal.model_dump_json()
    for forbidden in ("is_correct", "proof_sets", "support_sets", "AC_", "KN_", "CP_", "CN_"):
        assert forbidden not in text
    # 独立核对 v1 的域分离。密钥、包级派生值均不随发行包下发。
    derived = hmac.digest(key, b"aimud/settlement/v1\0" + bytes.fromhex(base), "sha256")
    assert key.hex() not in package.model_dump_json()
    assert derived.hex() not in package.model_dump_json()
    choices = source.scenario.structure.archetype_data.choice_points
    for i, (cp, question) in enumerate(zip(choices, seal.questions, strict=True)):
        assert question.answer not in question.members
        assert len(question.members) == len(cp.candidates)
        for c in cp.candidates:
            assert c.value not in text
            msg = rfc8785.dumps([i, "answer", c.action])
            expected = hmac.digest(derived, msg, "sha256").hex()
            assert (question.answer == expected) == c.is_correct
            # 即使知道域、题序、全部候选和公开摘要，也不能用摘要充当密钥。
            for public in (base, package.source_sha256, package.sha256):
                guess = hmac.digest(bytes.fromhex(public), msg, "sha256").hex()
                assert question.answer != guess


@pytest.mark.parametrize(
    "edit", ["answer", "proof", "drop", "body", "source", "transplant", "strip"]
)
def test_rehashing_public_bytes_does_not_authenticate_an_edited_package(release, edit):
    source, key, package = release
    data = package.model_dump(mode="json", exclude={"sha256"})
    questions = data["settlement"]["questions"]
    if edit == "answer":
        questions[0]["answer"] = questions[0]["members"][0]
    elif edit == "proof":
        questions[0]["groups"][0].pop()
    elif edit == "drop":
        questions.pop(0)
    elif edit == "body":
        data["play"]["meta"]["title"] = "改写的环廊"
    elif edit == "source":
        data["source_sha256"] = "0" * 64
    elif edit == "transplant":
        other = source.scenario.model_copy(
            update={"meta": source.scenario.meta.model_copy(update={"title": "另一座环廊"})}
        )
        issued = project_for_play(freeze(other, source.provenance), settlement_key=key)
        data["settlement"] = issued.settlement.model_dump(mode="json")
    else:
        del data["settlement"]
    data["sha256"] = hashlib.sha256(rfc8785.dumps(data)).hexdigest()
    assert data["sha256"] != package.sha256
    with pytest.raises(ScenarioLoadError, match=issues.E_HASH_MISMATCH):
        load_play_package(json.dumps(data), settlement_key=key)


@pytest.mark.parametrize("edit", ["none", "multiple", "two", "duplicate", "other_scene"])
def test_ambiguous_answer_or_candidate_ownership_blocks_issue(release, edit):
    source, key, _ = release
    sc = source.scenario.model_copy(deep=True)
    first, second, _ = sc.structure.archetype_data.choice_points
    options = first.candidates
    if edit in ("none", "multiple"):
        options[:] = [c.model_copy(update={"is_correct": edit == "multiple"}) for c in options]
    elif edit == "two":
        options.remove(next(c for c in options if not c.is_correct))
    else:
        action = options[0].action if edit == "duplicate" else second.candidates[0].action
        options[1] = options[1].model_copy(update={"action": action})
    with pytest.raises(ScenarioLoadError, match=issues.E_CP_CANDIDATES):
        project_for_play(freeze(sc, source.provenance), settlement_key=key)
