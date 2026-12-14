"""正式预览测量的通过、拒绝、未运行与实际策略样例。"""

import json

from aimud.compiler.planner.fixtures import load_intent
from aimud.compiler.planner.gates import verify_preview
from aimud.contracts import issues
from aimud.contracts.meta import Catalog
from aimud.contracts.pipeline import materialize_structural_preview
from aimud.sim import check

from .cases import ROOT, post_cases
from .test_lowering import draft

CATALOG = Catalog.model_validate_json((ROOT / "catalog/v1.frozen.json").read_bytes())


def test_preview_matches_official_structure_report():
    sc = draft(1)
    measured = verify_preview(sc, CATALOG, load_intent(1))
    expected = check(materialize_structural_preview(sc), catalog=CATALOG, full_text=False)
    assert measured.passed and measured.semantic and measured.m2_passed and measured.m3_passed
    assert not measured.errors and measured.stats == dict(expected.stats)
    assert measured.stats["release_eligible"] == 0 and "turn_chars_p95" not in measured.stats
    assert measured.m2_seconds > 0 and measured.m3_seconds > 0 and measured.peak_rss > 0
    (act,) = measured.acts
    assert act["seconds"] > 0
    for metric in ("states", "edges", "synthetic", "synthetic_edges"):
        assert act[metric] == measured.stats[act["id"] + "." + metric]
    assert measured.diagnostics["proofs"] == 2
    json.dumps(measured.diagnostics)


def test_static_rejection_and_m2_counterexamples():
    cases = dict(post_cases())
    for name in ("reset", "bypass", "preempt"):
        fault = cases[name]
        measured = verify_preview(fault.source, CATALOG, load_intent(1))
        assert not measured.passed and not measured.m2_passed and not measured.m3_passed
        assert measured.m3_seconds == 0 and measured.diagnostics["m3_skipped"] == "M2"
        assert fault.code in {e.code for e in measured.errors}
        if name == "reset":
            assert measured.acts[0]["states"] == 0 and measured.acts[0]["samples"] == 0
        elif name == "bypass":
            assert measured.diagnostics["shortest_trace"]["steps"][-1]["action"] == fault.owner
        else:
            assert "EV_t1" in measured.diagnostics["cause"]["owners"]
        json.dumps(measured.diagnostics)


def test_replay_for_m3_rejection_is_separate_from_full_matrix():
    case = dict(post_cases())["density"]
    measured = verify_preview(case.source, CATALOG, load_intent(1))
    assert not measured.passed and measured.m2_passed and not measured.m3_passed
    assert measured.stats["option_density"] == 8
    assert case.code in {e.code for e in measured.errors}
    runs = measured.diagnostics["policy_replay_n1"]
    assert len(runs) == 15 and all(r["run"] == 0 and r["steps"] and r["ending"] for r in runs)
    assert any(r["policy"] == "informed" and r["role"] == "baseline" for r in runs)
    json.dumps(measured.diagnostics)


def test_intent_conflict_does_not_change_actual_metrics():
    measured = verify_preview(draft(1), CATALOG, load_intent(3))
    assert measured.m2_passed and measured.m3_passed
    assert not measured.passed and not measured.semantic
    assert [e.code for e in measured.errors] == [issues.E_CP_COUNT]
