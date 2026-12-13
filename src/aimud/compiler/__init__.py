"""G1 至 G6 剧本分层生成和确定性合并。"""

from aimud.compiler.common import GateError
from aimud.compiler.g1_truth import generate_truth
from aimud.compiler.g2_macro import generate_macro
from aimud.compiler.g3_skeleton import build_topology_skeleton, generate_g3
from aimud.compiler.g4_scene import generate_scene, validate_expansion
from aimud.compiler.g5_overlay import generate_overlay
from aimud.compiler.g6_render import render_bundle, render_jobs, render_part, render_scenario
from aimud.compiler.g55_merge import merge_structural

__all__ = [
    "GateError",
    "build_topology_skeleton",
    "generate_g3",
    "generate_macro",
    "generate_overlay",
    "generate_scene",
    "generate_truth",
    "merge_structural",
    "render_bundle",
    "render_jobs",
    "render_part",
    "render_scenario",
    "validate_expansion",
]
