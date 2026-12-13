"""发行与调试的界线，逐局配对、缺值和生产者校验。"""

from dataclasses import replace
from fractions import Fraction

import pytest
import sim_helpers as h
from test_runner_acts import CATALOG, _scenario

from aimud.contracts import issues as codes
from aimud.contracts.config import MetricsConfig, release_metrics_config
from aimud.contracts.enums import Difficulty, ScaleTier
from aimud.contracts.issues import Report
from aimud.contracts.meta import RULES_VERSION, Catalog
from aimud.contracts.state import build_index
from aimud.sim import check, combine_reports, run_matrix, verify_matrix
from aimud.validator import InvestigationPlugin
from aimud.validator.metrics import metric_issues
from aimud.validator.properties import compute_properties
from aimud.validator.search import Graph, search

OFFICIAL = release_metrics_config(ScaleTier.small, Difficulty.D2, RULES_VERSION)


def _report(producer):
    return Report(
        scenario_id="m",
        issues=[],
        stats=[(t.name, float(t.min or 0)) for t in OFFICIAL.thresholds if t.producer == producer],
    )


@pytest.mark.parametrize(
    "case",
    [
        "duplicate",
        "conflicting",
        "missing",
        "unknown",
        "no_menu",
        "no_text",
        "overridden",
        "wrong_id",
        "structure",
        "complete",
    ],
)
def test_release_gate(case):
    m2, m3 = _report("M2"), _report("M3")
    menu = []
    text = []
    registry = OFFICIAL
    expected = codes.E_SCHEMA
    if case == "duplicate":
        m3.stats.append(m3.stats[0])
    elif case == "conflicting":
        m3.stats_missing.append((m3.stats[0][0], "无"))
    elif case == "missing":
        m3.stats[:] = [(n, v) for n, v in m3.stats if n != "weak_informed_true_rate"]
        expected = codes.E_METRIC_MISSING
    elif case == "unknown":
        m3.stats.append(("made_up", 0.5))
        expected = codes.E_METRIC_UNKNOWN
    elif case == "no_menu":
        menu = None
        expected = codes.E_NO_MENU_PLAN
    elif case == "no_text":
        text = None
        expected = codes.E_METRIC_MISSING
    elif case == "overridden":
        registry = OFFICIAL.model_copy(update={"thresholds": ()})
    elif case == "wrong_id":
        m2 = m2.model_copy(update={"scenario_id": "another"})
    elif case == "structure":
        m3.stats[:] = [(n, v) for n, v in m3.stats if n != "turn_chars_p95"]
        menu = text = None
    report = combine_reports(m2, m3, registry, menu=menu, text=text, full_text=case != "structure")
    assert dict(report.stats)["release_eligible"] == int(case == "complete")
    if case == "structure":
        assert report.passed and dict(report.stats_missing)["turn_chars_p95"] == "未到阶段"
    elif case == "complete":
        assert report.passed
    else:
        assert expected in [i.code for i in report.issues]


@pytest.mark.parametrize(
    "field,override",
    [
        ("sim_runs", 0),
        ("sim_runs", True),
        ("sim_seed", -1),
        ("sim_seed", False),
        ("thresholds", []),
        ("sim_runs", 1),
        ("sim_seed", 0),
    ],
)
def test_registry_rejects_override(field, override):
    with pytest.raises(ValueError):
        MetricsConfig.model_validate({**OFFICIAL.model_dump(), field: override})


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", -1, True])
def test_invalid_range(value):
    with pytest.raises(ValueError):
        MetricsConfig.model_validate(
            dict(
                tier="small",
                technical=True,
                thresholds=[dict(name="knowledge_gap", kind="hard", min=value)],
            )
        )


def test_rejects_custom_scale_and_difficulty():
    sc = h.build()
    assert not check(sc, scale=h.F1_SCALE).passed
    assert not check(sc, metrics=OFFICIAL).passed


def test_hard_graph_ratios_at_boundary_and_one_either_side():
    boundaries = 0
    for t in OFFICIAL.thresholds:
        if t.producer != "M2" or t.kind != "hard" or t.unit != "ratio":
            continue
        for edge, direction in ((t.min, 1), (t.max, -1)):
            if edge is None:
                continue
            boundaries += 1
            for delta in (-1, 0, 1):
                v = Fraction(edge) + Fraction(delta * direction, 500)
                failures = metric_issues({t.name: v}, OFFICIAL)
                assert bool(failures) == (delta < 0)
    assert boundaries == 4


@pytest.fixture
def hooked_matrix():
    sc = _scenario("survive", "escaped")
    item = CATALOG.items[0]
    inactive = item.model_copy(update={"id": "CI_inactive", "price": None})
    catalog = Catalog(version="test", items=[inactive, item])
    idx = build_index(sc)
    graph = Graph(sc, idx, h.F1_SCALE)
    search(graph, catalog)
    compute_properties(graph)
    batch = run_matrix(
        sc, idx, graph.view, InvestigationPlugin(h.F1_SCALE), catalog=catalog, n=3, seed=101
    )
    return sc, catalog, batch


def test_matrix_uses_first_purchasable_witness(hooked_matrix):
    sc, catalog, batch = hooked_matrix
    verify_matrix(sc, batch, catalog=catalog, n=3, seed=101)
    assert len(batch) == 17
    assert [p for role, _, p in batch if role == "strong_hook"] == ["greedy", "informed"]
    for (role, ctx, policy), runs in batch.items():
        profile = runs[0].profile
        expected = {"baseline": 1, "weak": 0, "strong": 3, "strong_hook": 3}[role]
        assert profile.proficiency == (expected,) * 8
        assert profile.erosion_band == (2 if role == "weak" else 0)
        if role == "strong_hook":
            assert ctx.hooks == {"HK_pass"} and profile.reserved == (1,)
            assert profile.carried[0].item == "CI_pass" and profile.carried[0].uses_left == 2
        else:
            assert not profile.carried and not ctx.hooks
        if policy in ("informed", "greedy"):
            assert [r.seed for r in runs] == [
                r.seed
                for r in batch[
                    "strong",
                    ctx.model_copy(update={"hooks": frozenset(), "erosion_band": 0}),
                    "informed",
                ]
            ]


@pytest.mark.parametrize(
    "case", ["missing_role", "truncated", "bad_seed", "wrong_profile", "bad_index", "missing_chars"]
)
def test_matrix_incomplete_rejected(hooked_matrix, case):
    sc, catalog, batch = hooked_matrix
    key = next(iter(batch))
    rs = batch[key]
    if case == "missing_role":
        batch = {k: v for k, v in batch.items() if k[0] != "weak"}
    elif case == "truncated":
        rs.pop()
    elif case == "bad_seed":
        rs[0] = replace(rs[0], seed=0)
    elif case == "wrong_profile":
        rs[0] = replace(rs[0], profile=list(batch.values())[-1][0].profile)
    elif case == "bad_index":
        rs[0] = rs[1]
    else:
        rs[0] = replace(rs[0], turn_chars=[])
    with pytest.raises(ValueError, match="矩阵不完整"):
        verify_matrix(sc, batch, catalog=catalog, n=3, seed=101)
