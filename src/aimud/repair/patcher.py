"""按 ID 逐条规划补丁；只执行本模块生成的受限 RFC 6902 操作。"""

from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, cast

from aimud.contracts.ids import local_scene_slug
from aimud.contracts.issues import E_PATCH_SCOPE
from aimud.contracts.patch import (
    AddAction,
    AddEvent,
    AddQuality,
    PatchOp,
    PatchSet,
    RemoveAction,
    RemoveEvent,
    ReplaceCondition,
    SetField,
    SetJournal,
    SetTextSlot,
)
from aimud.contracts.pipeline import (
    StructuralScenario,
    assemble_scenario,
    extract_text_bundle,
    strip_texts,
)
from aimud.contracts.scenario import Scenario

type _Doc = dict[str, Any]
type _Path = tuple[str, ...]


class PatchScopeError(ValueError):
    code = E_PATCH_SCOPE

    def __init__(self, detail: str = E_PATCH_SCOPE) -> None:
        super().__init__(self.code if detail == self.code else f"{self.code} {detail}")


def _escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def _decode(token: str) -> str:
    return token.replace("~1", "/").replace("~0", "~")


def _operation(kind: str, path: _Path, value: object = None) -> _Doc:
    operation: _Doc = {"op": kind, "path": "/" + "/".join(map(_escape, path))}
    if kind != "remove":
        operation["value"] = deepcopy(value)
    return operation


def _apply(doc: _Doc, operation: _Doc) -> None:
    """路径在规划时已确定，外部无法传入任意 JSON Pointer。"""
    *parts, leaf = [_decode(token) for token in operation["path"].split("/")[1:]]
    parent: Any = doc
    for part in parts:
        parent = parent[int(part)] if isinstance(parent, list) else parent[part]
    if operation["op"] == "remove":
        del parent[int(leaf)]
    elif operation["op"] == "add":
        parent.insert(len(parent) if leaf == "-" else int(leaf), deepcopy(operation["value"]))
    else:
        parent[leaf] = deepcopy(operation["value"])


def _local_owner(identifier: str) -> str | None:
    if "__" in identifier and "_" not in identifier.partition("__")[0]:
        raise PatchScopeError(f"非法局部 ID {identifier}")
    slug = local_scene_slug(identifier)
    return f"SC_{slug}" if slug else None


@dataclass(frozen=True)
class _Node:
    path: _Path
    data: _Doc
    owner: str | None


def _index(doc: _Doc) -> dict[str, _Node]:
    """只索引剧本定义。场景和行为以实际容器定位，禁止以 ID 前缀冒充他场所有权。"""
    result: dict[str, _Node] = {}

    def register(path: _Path, data: _Doc, owner: str | None = None) -> None:
        identifier = data["id"]
        if identifier in result:
            raise PatchScopeError(f"定义不唯一 {identifier}")
        result[identifier] = _Node(path, data, owner)

    def rows(*path: str) -> Iterator[tuple[_Path, _Doc]]:
        group: Any = doc
        for key in path:
            group = group.get(key, {})
        for i, row in enumerate(group):
            yield (*path, str(i)), row

    for path, scene in rows("scenes"):
        register(path, scene, scene["id"])
        for i, action in enumerate(scene["actions"]):
            register((*path, "actions", str(i)), action, scene["id"])
    for path, overlay in rows("overlays"):
        register(path, overlay, overlay["scene"])
    for path, event in rows("events"):
        register(path, event, _local_owner(event["id"]))
    for kind in doc.get("qualities", {}):
        for path, quality in rows("qualities", kind):
            register(path, quality, _local_owner(quality["id"]))
    for key in ("endings", "codex_entries"):
        for path, row in rows(key):
            register(path, row)
    for key in ("acts", "entry_hooks"):
        for path, row in rows("structure", key):
            register(path, row)
    for key in ("choice_points", "conclusions"):
        for path, row in rows("structure", "archetype_data", key):
            register(path, row)
    for key in ("entities", "facts", "laws", "twists"):
        for path, row in rows("truth", key):
            register(path, row)
    for path, row in rows("truth", "timeline", "points"):
        register(path, row)
    if "meta" in doc:
        register(("meta",), doc["meta"])
    return result


def _field(node: _Node, field: str) -> _Path:
    """字典按字段名走，列表按 ID 走；结果键 success 等定位二元组的结果块。"""
    if field in node.data:
        parts = [field]
    elif "/" in field:
        parts = [_decode(s) for s in field.removeprefix("/").split("/")]
    else:
        parts = field.split(".")
    path = list(node.path)
    value: Any = node.data
    for depth, part in enumerate(parts):
        if isinstance(value, list):
            for i, entry in enumerate(value):
                if isinstance(entry, dict) and entry.get("id") == part:
                    path.append(str(i))
                    value = entry
                    break
                if (
                    path[-1] == "outcomes"
                    and isinstance(entry, list)
                    and len(entry) == 2
                    and entry[0] == part
                ):
                    path.extend((str(i), "1"))
                    value = entry[1]
                    break
            else:
                raise PatchScopeError(f"找不到指定列表元素 {part}")
        elif isinstance(value, dict) and part in value:
            if part == "id" or (
                "id" in value and part in ("act", "scene", "actions") and depth == len(parts) - 1
            ):
                raise PatchScopeError(f"不能覆盖定义或更改归属 {field}")
            value = value[part]
            path.append(part)
        else:
            raise PatchScopeError(f"无此字段 {field}")
    if not parts[-1] or path[-1].isdecimal():
        raise PatchScopeError("不能整体替换列表元素")
    return tuple(path)


def _text_slot(node: _Node, op: SetTextSlot) -> _Path:
    data, path = node.data, node.path
    owner, *parts = op.slot.split("/")
    i = op.variant_index
    match owner[:3], parts:
        case "SC_", [kind] if kind in ("first_visit", "revisit"):
            path += ("text", kind)
            variants = data["text"][kind]
        case "AC_", ["label"]:
            path += ("label",)
            variants = data["label"]
        case "AC_", ["outcome", result, "text"]:
            for index, (outcome, block) in enumerate(data["outcomes"]):
                if outcome == result:
                    path += ("outcomes", str(index), "1", "text")
                    variants = block["text"]
                    break
            else:
                raise PatchScopeError(f"结果不存在 {result}")
        case (("EV_" | "ED_"), ["text"]):
            path += ("text",)
            variants = data["text"]
        case "OV_", []:
            if i != 0 or "text" not in data:
                raise PatchScopeError(f"叠加文本位不存在 {op.slot}")
            return (*path, "text")
        case ("AT_", ["goal_text"]) | ("CX_", ["title" | "text"]):
            if i != 0 or parts[0] not in data:
                raise PatchScopeError(f"幕目标或档案文本位不存在 {op.slot}")
            return (*path, parts[0])
        case _:
            raise PatchScopeError(f"非法文本位 {op.slot}")
    if not 0 <= i < len(variants) or "text" not in variants[i]:
        raise PatchScopeError(f"文本变体不存在 {op.slot}#{i}")
    return (*path, str(i), "text")


def _resolve(nodes: dict[str, _Node], op: PatchOp, scope: str) -> _Doc:
    def owned(identifier: str) -> _Node:
        node = nodes.get(identifier)
        if node is None:
            raise PatchScopeError(f"目标不存在 {identifier}")
        if scope != "global" and scope != node.owner:
            raise PatchScopeError(f"目标不属于作用域 {identifier}")
        if _local_owner(identifier) not in (None, node.owner):
            raise PatchScopeError(f"局部 ID 与归属不一致 {identifier}")
        return node

    def fresh(identifier: str, owner: str | None) -> None:
        if not identifier or identifier in nodes or _local_owner(identifier) != owner:
            raise PatchScopeError(f"新增 ID 冲突或位置错误 {identifier}")
        if owner is not None:
            if owned(owner).path[0] != "scenes":
                raise PatchScopeError(f"所属场景不存在 {owner}")
        elif scope != "global":
            raise PatchScopeError("局部补丁不能新增全局定义")

    if isinstance(op, SetField | ReplaceCondition):
        node = owned(op.target)
        if node.path[0] in ("truth", "meta"):
            raise PatchScopeError("不能覆盖定义或更改归属")
        value = op.value if isinstance(op, SetField) else op.condition.model_dump(mode="json")
        return _operation("replace", _field(node, op.field), value)
    if isinstance(op, SetTextSlot):
        return _operation("replace", _text_slot(owned(op.slot.partition("/")[0]), op), op.text)
    if isinstance(op, SetJournal):
        node = owned(op.knowledge)
        if "journal" not in node.data:
            raise PatchScopeError("缺少可重写的笔记")
        return _operation("replace", (*node.path, "journal"), op.journal)
    if isinstance(op, AddAction):
        fresh(op.action.id, op.scene)
        path = (*owned(op.scene).path, "actions")
        pos = "-"
        if op.after is not None:
            anchor = owned(op.after)
            if anchor.path[:-1] != path:
                raise PatchScopeError("插入锚点不在目标场景")
            pos = str(int(anchor.path[-1]) + 1)
        return _operation("add", (*path, pos), op.action.model_dump(mode="json"))
    if isinstance(op, AddEvent):
        fresh(op.event.id, _local_owner(op.event.id))
        return _operation("add", ("events", "-"), op.event.model_dump(mode="json"))
    if isinstance(op, AddQuality):
        key = op.definition.get("id")
        if not isinstance(key, str):
            raise PatchScopeError("新增局部变量缺少 ID")
        fresh(key, op.scene)
        return _operation("add", ("qualities", op.kind, "-"), op.definition)
    if isinstance(op, RemoveAction):
        node = owned(op.action)
        if node.path[-2:-1] != ("actions",):
            raise PatchScopeError("删除目标不是行为")
    elif isinstance(op, RemoveEvent):
        node = owned(op.id)
        if node.path[0] != "events":
            raise PatchScopeError("删除目标不是事件")
    else:
        node = owned(op.id)
        if node.path[0] != "qualities" or node.owner is None:
            raise PatchScopeError("只能删除局部变量")
    return _operation("remove", node.path)


def _check_references(nodes: dict[str, _Node], changed: set[str]) -> None:
    """整包操作完成后核对引用，允许同包先增加行为、后补上其局部变量。"""

    def check(value: Any, owner: str | None, key: str = "") -> None:
        if isinstance(value, dict):
            for field, child in value.items():
                check(child, owner, field)
        elif isinstance(value, list):
            for child in value:
                check(child, owner, key)
        elif isinstance(value, str) and key in {
            "var",
            "k",
            "scene",
            "ending",
            "entry",
            "act",
            "event",
            "events",
            "summary_of",
            "fact_refs",
            "interface_vars",
            "entry_scenes",
            "action",
            "consume_flag",
            "infer_from",
            "support_sets",
            "unlock_on",
            "grants_item",
            "entity",
            "reinterprets",
        }:
            if value not in nodes:
                raise PatchScopeError(f"引用不存在 {value}")
            if key in {"var", "k"} and _local_owner(value) not in (None, owner):
                raise PatchScopeError(f"引用他场局部变量 {value}")

    for identifier, node in nodes.items():
        if identifier not in changed:
            continue
        check(node.data, node.owner)
        if node.path[0] == "events" and node.owner is not None:
            when = node.data.get("when")
            if not (
                isinstance(when, dict)
                and when.get("op") == "all"
                and isinstance(when.get("args"), list)
                and any(
                    isinstance(c, dict)
                    and c.get("op") == "at_scene"
                    and c.get("scene") == node.owner
                    for c in when.get("args", [])
                )
            ):
                raise PatchScopeError("局部事件缺少本场景限定")


def translate_to_rfc6902(doc: _Doc, patch_set: PatchSet) -> list[_Doc]:
    """私有副本上递进定位，前一条的增删会影响后一条的数组下标。"""
    work = deepcopy(doc)
    nodes = _index(work)
    original_ids = set(nodes)
    if patch_set.scope != "global" and not any(s["id"] == patch_set.scope for s in work["scenes"]):
        raise PatchScopeError("场景不存在")
    changes: list[_Doc] = []
    changed: set[str] = set()
    for op in patch_set.ops:
        if patch_set.mode == "text_only" and not isinstance(op, SetTextSlot | SetJournal):
            raise PatchScopeError("纯文本修复混入结构操作")
        operation = _resolve(nodes, op, patch_set.scope)
        _apply(work, operation)
        changes.append(operation)
        if operation["op"] != "replace":
            nodes = _index(work)
        if isinstance(op, SetField | ReplaceCondition):
            changed.add(op.target)
        elif isinstance(op, AddAction):
            changed.add(op.action.id)
        elif isinstance(op, AddEvent):
            changed.add(op.event.id)
        elif isinstance(op, AddQuality):
            changed.add(str(op.definition["id"]))
    # 删除操作还可能让原先未改动的对象留下悬空引用。
    _check_references(nodes, set(nodes) if original_ids - nodes.keys() else changed)
    return changes


def validate_patch_scope(target: StructuralScenario | Scenario, patch_set: PatchSet) -> None:
    """与翻译使用同一逐条范围检查，拒绝整组操作且不触碰原对象。"""
    translate_to_rfc6902(target.model_dump(mode="json", by_alias=True), patch_set)


def apply_patch_set[T: StructuralScenario | Scenario](
    target: T, patch_set: PatchSet
) -> tuple[T, list[_Doc]]:
    """范围检查全部通过后才在独立 JSON 树上应用，V1/V2 失败直接丢弃副本。"""
    doc = target.model_dump(mode="json", by_alias=True)
    changes = translate_to_rfc6902(doc, patch_set)
    for operation in changes:
        _apply(doc, operation)
    new = type(target).model_validate(doc)
    if patch_set.mode == "text_only" and isinstance(target, Scenario) and isinstance(new, Scenario):
        new = assemble_scenario(strip_texts(target), extract_text_bundle(new))
    return cast(T, new), changes
