"""§0.1 旧概率表的非零分支全枚举。概率权重不参与 successors，仅在模拟时另验。"""

import json
from pathlib import Path
from types import SimpleNamespace

from aimud.validator import export_proof_details

from ._golden import RenderTrace, digest_graph
from ._migration_cases import Sample


def test_every_state_matches_1_0(captured_graph: tuple[Sample, RenderTrace]) -> None:
    (name, migration, report, analysis), trace = captured_graph
    assert report.passed, report.issues
    assert analysis.state_count == {"micro": 41158, "handwritten": 728004}[name]
    expected = json.loads(Path(__file__).with_name(f"{name}.v1.json").read_bytes())
    ((ctx, _),) = analysis.entry_keys
    proof = export_proof_details(analysis)
    detail = SimpleNamespace(
        safe_win=proof.safe_win,
        luck=proof.luck,
        maximum=proof.maxturns,
        classify=lambda k, a, t: proof.doom_transitions.get((k, a, t, ctx)),
    )
    actual = digest_graph(migration.scenario, analysis, detail, trace)
    for row, golden in zip(actual.pop("layers"), expected.pop("layers"), strict=True):
        assert row == golden, (name, row["step"])
    assert actual == expected
