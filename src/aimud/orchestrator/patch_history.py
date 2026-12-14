"""结构决定按原始输入与局部读集重放。旧补丁不可静默覆盖新决定。"""

import json
from collections.abc import Callable

from aimud.compiler.common import GateError, envelope
from aimud.contracts import issues
from aimud.contracts.patch import PatchSet
from aimud.contracts.pipeline import LayerEnvelope, StructuralScenario, content_digest
from aimud.orchestrator.diagnostics import Audit
from aimud.repair import apply_patch_set


def guard(sc: StructuralScenario, scope: str) -> str:
    # 全局写不做猜测性重基。局部补丁允许无关场景内容变化，仍校验所有跨场引用及原合同。
    if scope == "global":
        return content_digest(sc)
    return content_digest(sc.model_copy(update={"scenes": [s for s in sc.scenes if s.id == scope]}))


def reapply(
    draft: LayerEnvelope[StructuralScenario],
    audit: Audit,
    validate: Callable[[StructuralScenario, str], None],
) -> LayerEnvelope[StructuralScenario]:
    if not audit.store.state.repairs:
        return draft
    result = draft.content
    for key in audit.store.state.repairs:
        row = json.loads((audit.root / "private" / f"{key}.json").read_bytes())
        if content_digest(row) != key:
            raise GateError(issues.E_HASH_MISMATCH, "结构修复历史摘要不一致")
        patch = PatchSet.model_validate(row["patch"])
        before = content_digest(result)
        if patch.mode != "structural" or guard(result, patch.scope) != row["guard"]:
            audit.record("patch_conflict", artifact=key, before=before)
            raise GateError(issues.E_PATCH_SCOPE, "结构修复的前置读集已改变", patch.scope)
        result, changes = apply_patch_set(result, patch)
        after = content_digest(result)
        if guard(result, patch.scope) != row["post_guard"] or (
            before == row["before"] and (after != row["after"] or changes != row["changes"])
        ):
            raise GateError(issues.E_HASH_MISMATCH, "结构补丁重放不一致")
        if patch.scope != "global":
            validate(result, patch.scope)
        audit.record("patch_replayed", artifact=key, before=before, after=after)
    return envelope("G5.5", result, draft.parents)
