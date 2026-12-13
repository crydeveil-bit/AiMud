"""M8 补丁、确定性修复和回退建议。"""

from aimud.repair.deterministic import deterministic_fix
from aimud.repair.patcher import (
    PatchScopeError,
    apply_patch_set,
    translate_to_rfc6902,
    validate_patch_scope,
)
from aimud.repair.router import decide_repair

__all__ = [
    "PatchScopeError",
    "apply_patch_set",
    "decide_repair",
    "deterministic_fix",
    "translate_to_rfc6902",
    "validate_patch_scope",
]
