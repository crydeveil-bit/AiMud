"""《回廊换脸夜》归档的摘要反例。保留真实 M2 与 M3，搜索预算另用受控时钟测试。"""

import json
from pathlib import Path

import pytest

from aimud.compiler.common import GateError
from aimud.compiler.planner import engine
from aimud.compiler.planner.semantic import Semantic, bind_semantic, load_module, planning_intent
from aimud.contracts import issues
from aimud.contracts.pipeline import GenSpec, LayerEnvelope, SeedCard

from .test_engine import CAT, inputs

PROBE = (
    Path(__file__).resolve().parents[2]
    / "docs/reports/live-compile-2026-12-14/v4-live-medium-s1-v2-planner"
)


def test_archived_summary_failure_preserves_direction_and_density():
    card = LayerEnvelope[SeedCard].model_validate_json(
        (PROBE / "G0-2f7f4e8813f7.json").read_bytes()
    )
    story = LayerEnvelope[Semantic].model_validate_json(
        (PROBE / "G1-9cd3cfb99399.json").read_bytes()
    )
    archived = json.loads((PROBE / "planner-summary.json").read_bytes())
    spec = GenSpec(scale="medium", difficulty="D2", seed=1, catalog_version=CAT.version)
    module = load_module(spec)
    bound = bind_semantic(module, story.content, spec, card.content)
    req = engine.Request(spec, planning_intent(module, story.content.intent), True)
    result = engine.plan(bound, req, CAT, seed_card=card.content, attempts=engine.MULTIACT_ATTEMPTS)

    assert archived["stop"] == "search_exhausted"
    assert result.static_count == archived["static_count"] == 24
    assert result.passed and result.semantic and result.stop == "preview_pass"
    first, solved = result.attempts
    assert first.digest == archived["attempts"][0]["digest"]
    assert first.codes == [issues.E_SUMMARY_UNDELIVERED] and first.m3 == "skipped"
    assert solved.layout.family == "hub_spoke"
    assert solved.layout.slack == 0 and first.layout.slack == 1
    assert solved.layout.density == first.layout.density == 4
    assert solved.layout.offset == first.layout.offset == 1
    assert solved.digest not in {row["digest"] for row in archived["attempts"]}
    assert solved.m2 == solved.m3 == "pass" and not solved.codes
    assert solved.measurements["stats"]["release_eligible"] == 0
    assert result.product.content.truth == bound.truth


@pytest.mark.parametrize("attempts", [None, 1, 3, 6])
def test_extra_local_attempts_are_explicit_and_finite(monkeypatch, attempts):
    sc, req = inputs(3)

    def fail(*args):
        raise GateError(issues.E_NO_MENU_PLAN, "测试耗尽")

    monkeypatch.setattr(engine, "verify_preview", fail)
    kwargs = {} if attempts is None else dict(attempts=attempts)
    result = engine.plan(sc, req, CAT, **kwargs)
    assert not result.passed and result.stop == "search_exhausted"
    assert len(result.attempts) == len({a.digest for a in result.attempts}) == (attempts or 3)
    assert all(row.codes == [issues.E_NO_MENU_PLAN] for row in result.attempts)


@pytest.mark.parametrize("route,attempts", [("A", 4), ("B", 7), ("B", 0), ("B", 2.5)])
def test_extra_attempts_do_not_change_the_bank_budget(route, attempts):
    sc, req = inputs(3)
    with pytest.raises(ValueError):
        engine.plan(sc, req, CAT, route=route, attempts=attempts)


def test_failing_previews_share_one_wall_clock(monkeypatch):
    sc, req = inputs(3)
    now = 0

    def fail(*args):
        nonlocal now
        now += 30
        raise GateError(issues.E_SUMMARY_UNDELIVERED, "测试超时")

    monkeypatch.setattr(engine, "perf_counter", lambda: now)
    monkeypatch.setattr(engine, "verify_preview", fail)
    result = engine.plan(sc, req, CAT, attempts=6)
    assert not result.passed and result.stop == "timeout"
    assert result.elapsed == 90 and len(result.attempts) == 3


def test_no_new_preview_after_a_slow_lowering(monkeypatch):
    sc, req = inputs(1)
    now = 0
    original = engine.lower

    def delayed(*args):
        nonlocal now
        now = 90
        return original(*args)

    monkeypatch.setattr(engine, "perf_counter", lambda: now)
    monkeypatch.setattr(engine, "lower", delayed)
    monkeypatch.setattr(engine, "verify_preview", lambda *args: pytest.fail("超时后启动预览"))
    result = engine.plan(sc, req, CAT)
    assert result.stop == "timeout" and not result.passed
    assert result.attempts[0].m2 == result.attempts[0].m3 == "skipped"
