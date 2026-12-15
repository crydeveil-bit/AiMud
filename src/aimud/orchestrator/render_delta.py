"""重画依赖已变化的分片时，只锁定经授权且已经通过检查的补丁槽。"""

from aimud.contracts.constants import ContractModel
from aimud.contracts.pipeline import TextRenderBundle


class RenderDelta(ContractModel):
    edits: list[tuple[str, int, str]]


def _texts(bundle: TextRenderBundle) -> dict[tuple[str, int], str]:
    rows = {(v.slot, v.variant_index): v.text for v in bundle.variants}
    rows.update({(key + "/journal", 0): text for key, text in bundle.journals.items()})
    rows.update({(key + "/goal_text", 0): text for key, text in bundle.act_goals.items()})
    for entry in bundle.codex:
        rows[entry.id + "/title", 0] = entry.title
        rows[entry.id + "/text", 0] = entry.text
    return rows


def changed_slots(previous: TextRenderBundle, now: TextRenderBundle) -> RenderDelta:
    original = _texts(previous)
    return RenderDelta(
        edits=[(s, i, v) for (s, i), v in _texts(now).items() if v != original[s, i]]
    )


def restore_edits(redrawn: TextRenderBundle, delta: RenderDelta) -> TextRenderBundle:
    rows = _texts(redrawn)
    for s, i, text in delta.edits:
        if (s, i) not in rows:
            raise ValueError("重绘范围与补丁不一致")
        rows[s, i] = text
    return TextRenderBundle(
        variants=[
            v.model_copy(update={"text": rows[v.slot, v.variant_index]}) for v in redrawn.variants
        ],
        journals={k: rows[k + "/journal", 0] for k in redrawn.journals},
        act_goals={k: rows[k + "/goal_text", 0] for k in redrawn.act_goals},
        codex=[
            c.model_copy(
                update={"title": rows[c.id + "/title", 0], "text": rows[c.id + "/text", 0]}
            )
            for c in redrawn.codex
        ],
    )
