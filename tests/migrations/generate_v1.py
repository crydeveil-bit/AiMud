"""在仓库根目录运行，固定旧代码，只写 tests/migrations/ 的结构金样。

old=$(mktemp -d)
git archive fe0dd68 src/aimud | tar -x -C "$old"
PYTHONPATH="$old/src" .venv/bin/python tests/migrations/generate_v1.py
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from _golden import ROOT, RenderTrace, digest_graph

from aimud.contracts.config import SMALL_SCALE, ScaleConfig
from aimud.contracts.constants import CONTRACTS_VERSION
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index
from aimud.validator import properties, search


def generate(name: str) -> None:
    assert CONTRACTS_VERSION == "1.0.0", "需要从 fe0dd68 导出的 1.0 源码"
    folder = ROOT / "fixtures" / name
    sc = Scenario.model_validate_json((folder / "scenario.json").read_bytes())
    scale = (
        ScaleConfig.model_validate_json((folder / "scale.json").read_bytes())
        if name == "micro"
        else SMALL_SCALE
    )
    rendered = RenderTrace()
    g = rendered.capture(sc, build_index(sc), scale.state_budget)
    assert isinstance(g, search.Graph)
    print(name, len(g.states), g.transition_count, flush=True)
    assert g.fault_branch_count == 0
    props = properties.compute_properties(g, scale.state_budget)
    assert isinstance(props, properties.Properties)
    classified = {}
    for d in props.doom.doom_edges:
        edge = g.edges[d.state][d.index]
        classified[d.state, edge.action, edge.trace] = d.kind
    graph = SimpleNamespace(
        keys=lambda: sorted(g.states, key=lambda k: k[2]),
        state_count=len(g.states),
        state=g.states.__getitem__,
        edges=lambda k: g.edges.get(k, ()),
        menu=lambda k: g.menus.get(k, ()),
        dist_true=props.dist_true.get,
        dist_safe=props.dist_safe.get,
        reach_events=props.reach_events.__getitem__,
        reach_scenes=props.reach_scenes.__getitem__,
        path_usage=g.path_usage,
    )
    proof = SimpleNamespace(
        safe_win=props.safe_win,
        luck=properties.compute_luck(g, props.order),
        maximum=properties.compute_maxturns(g, props.order),
        classify=lambda k, a, t: classified.get((k, a, t)),
    )
    data = digest_graph(sc, graph, proof, rendered)
    path = Path(__file__).with_name(f"{name}.v1.json")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(path, flush=True)


if __name__ == "__main__":
    generate("micro")
    generate("handwritten")
