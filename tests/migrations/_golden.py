"""两代 M1/M2 共用的逐状态对照格式。只序列化有序逻辑数据，不序列化 Python 对象。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

from aimud.contracts.scenario import is_display
from aimud.contracts.state import build_index, logical_key
from aimud.interpreter import active_overlays, select_variant, successors
from aimud.validator import search

ROOT = Path(__file__).resolve().parents[2]


class RenderTrace:
    """Analysis 不保存 StepLog。仅在正向建图时旁录每个叶子的结果与事件变体。"""

    def __init__(self) -> None:
        self.digest = hashlib.sha256()
        self.count = 0

    def capture(self, *args: Any, **kwargs: Any) -> Any:
        def record(sc: Any, idx: Any, s: Any, action: str, **opts: Any) -> Any:
            leaves = successors(sc, idx, s, action, **opts)
            refs: list[tuple[Any, str | list[tuple[str, int]]]] = []
            for branch in leaves:
                if branch.result is None:
                    assert branch.fault is not None
                    refs.append((branch.trace, branch.fault.code))
                else:
                    selected = [(ref.slot, ref.variant_index) for ref in branch.result.log.rendered]
                    refs.append((branch.trace, selected))
            self.digest.update(json.dumps((logical_key(s), action, refs)).encode())
            self.count += len(leaves)
            return leaves

        with patch.object(search, "successors", record):
            return search.search(*args, **kwargs)


def digest_graph(sc: Any, graph: Any, proof: Any, capture: RenderTrace) -> dict[str, Any]:
    """逐步数分组，组内用单入口 FIFO 的发现顺序。每行绑定源状态及完整有序叶列表。"""
    idx = build_index(sc)
    scenes = {s.id: s for s in sc.scenes}
    endings = {e.id: e.text for e in sc.endings}
    actions = {a.id: a for s in sc.scenes for a in s.actions}
    labels = {a.id: a.label for a in actions.values()}
    display = {a.id: a.outcomes[0][1].text for a in actions.values() if is_display(a)}
    rows = []
    edges = faults = 0
    layer = -1
    hashes: dict[str, Any] = {}

    def finish() -> None:
        rows.append(dict(step=layer, states=count, **{k: v.hexdigest() for k, v in hashes.items()}))

    count = 0
    keys = graph.keys()
    for k in keys:
        s = graph.state(k)
        if s.step != layer:
            if hashes:
                finish()
            layer = s.step
            hashes = {
                name: hashlib.sha256() for name in ("keys", "menus", "variants", "edges", "proof")
            }
            count = 0
        count += 1
        menu = graph.menu(k)
        leaves = graph.edges(k)

        def pick(variants: Any, state: Any = s) -> int:
            return 0 if len(variants) == 1 else select_variant(sc, idx, state, variants)

        variants: tuple[Any, ...]
        if s.ended:
            variants = (pick(endings[s.ended]),)
        else:
            text = scenes[s.scene].text
            variants = (
                pick(text.first_visit),
                pick(text.revisit),
                active_overlays(sc, idx, s),
                [pick(labels[it.action]) for it in menu],
                [pick(display[it.action]) for it in menu if it.enabled and it.action in display],
            )
        transitions = []
        for edge in leaves:
            fault = getattr(edge, "fault", None)
            faults += int(fault is not None)
            edges += 1
            transitions.append(
                (
                    edge.action,
                    edge.trace,
                    edge.outcome,
                    edge.target,
                    edge.events_fired,
                    edge.ended,
                    fault,
                    proof.classify(k, edge.action, edge.trace),
                )
            )
        hashes["keys"].update(json.dumps(k).encode())
        hashes["menus"].update(json.dumps([(m.action, m.enabled, m.label) for m in menu]).encode())
        hashes["variants"].update(json.dumps(variants).encode())
        hashes["edges"].update(json.dumps(transitions).encode())
        hashes["proof"].update(
            json.dumps(
                (
                    graph.dist_true(k),
                    graph.dist_safe(k),
                    k in proof.safe_win,
                    proof.luck[k],
                    proof.maximum[k],
                    sorted(graph.reach_scenes(k)),
                    sorted(graph.reach_events(k)),
                )
            ).encode()
        )
    finish()
    assert capture.count == edges
    return dict(
        states=graph.state_count,
        edges=edges,
        faults=faults,
        layers=rows,
        rendered=capture.digest.hexdigest(),
        paths=[[p.knowledge, p.src, p.effective] for p in graph.path_usage],
    )
