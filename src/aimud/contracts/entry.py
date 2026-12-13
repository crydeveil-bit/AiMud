"""开局上下文和目录见证（C0-v2 §4.3、§6.2）。"""

from __future__ import annotations

from itertools import combinations
from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from aimud.contracts.constants import ContractModel, NonNegInt, UnorderedFrozen
from aimud.contracts.ids import HookId

if TYPE_CHECKING:
    from aimud.contracts.meta import Catalog, CatalogItem
    from aimud.contracts.scenario import EntryHook, RunnableScenario


class EntryContext(ContractModel):
    hooks: UnorderedFrozen[HookId] = frozenset()
    erosion_band: Annotated[NonNegInt, Field(le=2)] | None = None


def eligible(h: EntryHook, item: CatalogItem) -> bool:
    return h.requires_tag in item.tags and item.price is not None


def witness(h: EntryHook, catalog: Catalog | None) -> CatalogItem | None:
    if catalog is None:
        return None
    return next((item for item in catalog.items if eligible(h, item)), None)


def entry_contexts(sc: RunnableScenario, catalog: Catalog | None) -> list[EntryContext]:
    ids = sorted(h.id for h in sc.structure.entry_hooks if witness(h, catalog) is not None)
    bands: tuple[int | None, ...] = (
        (0, 1, 2) if any(t.entry_binding for t in sc.qualities.tiered) else (None,)
    )
    return [
        EntryContext(hooks=frozenset(group), erosion_band=band)
        for band in bands
        for size in range(len(ids) + 1)
        for group in combinations(ids, size)
    ]
