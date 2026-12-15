"""仅排版已绑定的公开文字。不读答案、排除理由或结局。"""

from collections.abc import Sequence
from typing import Any

from aimud.compiler.planner.evidence import EvidenceRow, compact_row
from aimud.contracts.pipeline import RenderedVariant, TextRenderBundle
from aimud.contracts.text import text_length

type Row = dict[str, Any]


def inscription(rows: Sequence[EvidenceRow], quotes: Sequence[str], limit: int) -> str | None:
    """对照与属性逐行绑定，不在多对一时猜配。末尾标点也计入容量。"""
    if not rows or len(rows) != len(quotes):
        return None
    text = "。".join(q + "：" + compact_row(r) for q, r in zip(quotes, rows, strict=True))
    if text_length(text) > limit:
        return None
    return text + ("。" if text_length(text) < limit else "")


def question_text(payload: Row) -> TextRenderBundle | None:
    """仅在每个按钮已锁定到具名命题、每份笔记都可完整排版时收回整组写权限。"""
    groups = payload["candidate_groups"]
    if not groups or not payload["fixed_slots"]:
        return None
    journals = {}
    for row in payload["fixed_slots"]:
        note = inscription(row.get("evidence_rows", ()), row.get("criteria", ()), row["limit"])
        if not note or "knowledge" not in row:
            return None
        journals[row["knowledge"]] = note
    locked = {
        slot: value
        for group in groups
        for slot, value in group["values"].items()
        if group.get("targets", {}).get(slot.removesuffix("/label")) == value
    }
    variants = []
    for row in payload["slots"]:
        slot = row["slot"]
        _, sep, label = row["seed"].rpartition(" ")
        if not sep or slot not in locked or label.count(locked[slot]) != 1:
            return None
        variants.append(RenderedVariant(slot=slot, variant_index=row["variant_index"], text=label))
    return TextRenderBundle(variants=variants, journals=journals, act_goals={})


def writing_view(payload: Row) -> list[RenderedVariant]:
    """只改传输副本。收回纯授证槽，按相同禁词表分组；本地验证仍用原始全量规则。"""
    fixed: list[RenderedVariant] = []
    writable = []
    for row in payload["slots"]:
        if text := row.get("inscription"):
            fixed.append(
                RenderedVariant(slot=row["slot"], variant_index=row["variant_index"], text=text)
            )
        else:
            if prefix := row.get("recorded_before"):
                # 表已编好，作者只写后半段，原授权表仍保留在 check_part 的输入中。
                row.pop("evidence_rows")
                row["limit"] -= text_length(prefix)
                row["budget"] = max(1, row["budget"] - text_length(prefix))
            writable.append(row)
    if fixed:
        payload["slots"] = writable
        payload["recorded_results"] = [v.model_dump(mode="json") for v in fixed]
    if payload.get("places"):
        groups: list[list[str]] = []
        for row in writable:
            terms = row.pop("forbidden_terms")
            if terms not in groups:
                groups.append(terms)
            row["forbidden_group"] = groups.index(terms)
            if row.get("narration_seed") == row["seed"]:
                del row["narration_seed"]
        payload["forbidden_groups"] = groups
    return fixed
