"""文本使用累计的 C0 11.4 新口径：结果 / 事件文本取执行后知识交集，纯展示行为按菜单统计。"""

from __future__ import annotations

import copy

import vcore_helpers as h

from aimud.validator.search import Graph


def _script() -> h.D:
    d_act = h.display("AC_a__d")
    d_act["outcomes"][0][1]["text"] = [
        {"when": h.c_has("KN_a"), "text": "你已知晓。"},
        {"when": None, "text": "你一无所知。"},
    ]
    ev = {
        "id": "EV_g",
        "kind": "tick",
        "when": None,
        "trigger_mode": None,
        "effects": [h.e_grant("KN_b")],
        "cost_tags": [],
        "disposition_tags": [],
        "is_doom_omen": False,
        "narration_seed": "种子",
        "text": h.variants("钟声。"),
    }
    return h.mk(
        {
            "SC_a": [
                h.action("AC_a__g", effects=[h.e_grant("KN_a")]),
                h.action("AC_a__h", effects=[h.e_grant("KN_b")]),
                d_act,
            ]
        },
        ticks=4,
        events=[ev],
        tick_events={2: ["EV_g"]},
    )


def _usage(g: Graph) -> dict[tuple[str, int], tuple[int, frozenset[str]]]:
    return {(u.slot, u.variant_index): (u.state_count, u.min_knowledge) for u in g.text_usage}


def _kmask(g: Graph, k: str) -> int:
    from aimud.contracts.state import knowledge_mask

    return knowledge_mask(g.idx, (k,))


def test_repeatable_grant_outcome_text_uses_post_effect_knowledge() -> None:
    g = h.run_search(copy.deepcopy(_script()))
    # 独立确认：存在步前已有 KN_a 与步前没有 KN_a 的 AC_a__g 执行
    ka = _kmask(g, "KN_a")
    pre = {
        bool(s.knowledge & ka)
        for k in g.nodes
        if (s := g.view.state(k)).ended is None and g.view.menu(k)
    }
    assert pre == {True, False}
    cnt, mk = _usage(g)[("AC_a__g/outcome/success/text", 0)]
    # 旧口径 = 步前交集（第一次执行前无 KN_a → ∅）∪ 新增交集（重复执行时无新增 → ∅）= ∅；
    # 新口径取执行后知识的交集，授予后必含 KN_a。
    assert "KN_a" in mk
    assert cnt > 1


def test_display_outcome_text_variants_counted_by_menu() -> None:
    g = h.run_search(copy.deepcopy(_script()))
    ka = _kmask(g, "KN_a")
    live = [g.view.state(k) for k in g.nodes if g.view.state(k).ended is None]
    with_a = [s for s in live if s.knowledge & ka]
    without_a = [s for s in live if not s.knowledge & ka]
    assert with_a and without_a
    u = _usage(g)
    slot = "AC_a__d/outcome/success/text"
    assert u[(slot, 0)][0] == len(with_a)
    assert u[(slot, 1)][0] == len(without_a)
    assert "KN_a" in u[(slot, 0)][1]
    assert "KN_a" not in u[(slot, 1)][1]
    # 变体 0 的条件 has KN_a 决定了 min_knowledge 恰好含 KN_a（其余知识不是必然持有）
    assert u[(slot, 0)][1] == frozenset({"KN_a"})
    entry = next(x for x in g.text_usage if x.slot == slot and x.variant_index == 0)
    assert entry.first_visit_overapprox is False


def test_event_text_uses_post_event_knowledge() -> None:
    g = h.run_search(copy.deepcopy(_script()))
    # 事件执行前，有的路径已持有 KN_b（先做了 AC_a__h），有的没有。
    # 旧口径：执行前交集 ∅ ∪ 新增交集 ∅（已持有路径无新增）= ∅；新口径：执行后必含 KN_b。
    cnt, mk = _usage(g)[("EV_g/text", 0)]
    assert mk == frozenset({"KN_b"})
    assert cnt > 1
