"""解释器（M1）：C0 第 11 节的 10 个函数。"""

from ._core import eval_condition, initial_state, menu, step, successors
from ._text import (
    active_overlays,
    render_opening,
    render_turn,
    resolve_text,
    select_variant,
)

__all__ = [
    "active_overlays",
    "eval_condition",
    "initial_state",
    "menu",
    "render_opening",
    "render_turn",
    "resolve_text",
    "select_variant",
    "step",
    "successors",
]
