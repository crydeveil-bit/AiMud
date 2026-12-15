"""在题意不变的条件下提议供证位置、支路和可选钩子。无状态转移模拟。"""

from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass
from random import Random

from aimud.compiler.common import GateError
from aimud.compiler.planner.intent import Intent
from aimud.compiler.planner.program import Doc, Program, _blocks, _reach
from aimud.contracts import issues
from aimud.contracts.hashing import stable_hash
from aimud.contracts.ids import is_local_id
from aimud.contracts.pipeline import content_digest


@dataclass(frozen=True)
class Layout:
    family: str
    hook: bool
    seed: int
    density: int
    offset: int = 0
    slack: int = 0


def _simple(action: Doc) -> bool:
    if (
        action["time_cost"] == 0
        or action["check"] is not None
        or action["visible_when"]["op"] != "true"
        or action["enabled_when"]
        or action.get("xp_key")
        or action["repeat"] != "repeatable"
        or len(action["outcomes"]) != 1
        or len(action["label"]) != 1
    ):
        return False
    block = action["outcomes"][0][1]
    return (
        "effects" in block
        and len(block["text"]) == 1
        and _portable(action)
        and not (block["cost_tags"] or block["disposition_tags"] or block.get("is_doom_omen"))
    )


def _aux(action: Doc) -> bool:
    return _simple(action) and not action["outcomes"][0][1]["effects"]


def _shared_switches(body: Doc) -> frozenset[str]:
    """识别同幕多地都能开关的二值设施。主脊、场景局部和单点开关均不得移动。"""
    values: dict[tuple[str, int], set[str]] = {}
    for scene in body["scenes"]:
        if scene["kind"] != "normal":
            continue
        for action in scene["actions"]:
            if not _simple(action):
                continue
            effects = action["outcomes"][0][1]["effects"]
            if len(effects) == 1 and effects[0]["type"] == "set_progress":
                effect = effects[0]
                values.setdefault((effect["var"], effect["value"]), set()).add(scene["id"])
    return frozenset(
        p["id"]
        for p in body["qualities"]["progress"]
        if p["id"] not in body["structure"]["progress_spines"]
        and not is_local_id(p["id"])
        and (p["min"], p["max"]) == (0, 1)
        and all(len(values.get((p["id"], v), ())) > 1 for v in (0, 1))
    )


def _movable(action: Doc, switches: frozenset[str]) -> bool:
    """独立开关可整项交换、追加移动，但不可像空位一样删掉原效果。"""
    if _aux(action):
        return True
    if not switches or not _simple(action):
        return False
    effects = action["outcomes"][0][1]["effects"]
    return (
        len(effects) == 1 and effects[0]["type"] == "set_progress" and effects[0]["var"] in switches
    )


def _portable(node: object) -> bool:
    """时窗在解绑定阶段可能缺 value，递归检查所有条件、文本变体和效果的局部引用。"""
    if isinstance(node, list | tuple):
        return all(_portable(v) for v in node)
    if isinstance(node, dict):
        if node.get("op") == "at_scene":
            return False
        for key, value in node.items():
            if key in ("var", "k") and isinstance(value, str) and is_local_id(value):
                return False
            if not _portable(value):
                return False
    return True


def _walk(action: Doc, target: str) -> None:
    block = action["outcomes"][0][1]
    action["label"] = [{"seed": "沿支路前往" + target}]
    action["tags"] = ["move"]
    block["effects"].append(dict(type="move_to", scene=target))
    block["narration_seed"] = "绕行抵达" + target
    block["text"] = [{"seed": block["narration_seed"]}]


def _hook_slot(actions: list[Doc], switches: frozenset[str]) -> Doc | None:
    """为门槛所占的开关须在原场仍有同成本等价操作。"""
    for action in reversed(actions):
        if _aux(action):
            return action
        if _movable(action, switches) and any(
            other is not action
            and _simple(other)
            and other["time_cost"] == action["time_cost"]
            and other["outcomes"][0][1]["effects"] == action["outcomes"][0][1]["effects"]
            for other in actions
        ):
            return action
    return None


def _hook(body: Doc, enable: bool, switches: frozenset[str]) -> None:
    hooks = body["structure"]["entry_hooks"]
    if bool(hooks) == enable:
        return
    items = body["qualities"]["items"]
    if hooks:
        # 取消携带道具的专属入口，仅替换该项，保留无道具调查路径。
        ids = {h["grants_item"] for h in hooks}
        for s in body["scenes"]:
            for _, a, b in _blocks(s):
                if any(e["type"] == "take_item" and e["var"] in ids for e in b.get("effects", [])):
                    dest = next((e["scene"] for e in b["effects"] if e["type"] == "move_to"), None)
                    if not dest:
                        raise GateError(issues.E_HOOK_DEF, "钩子没有可替代的路口", a["id"])
                    a["visible_when"] = {"op": "true"}
                    b["effects"] = []
                    _walk(a, dest)
        items[:] = [v for v in items if v["id"] not in ids]
        hooks.clear()
        return
    act = body["structure"]["acts"][0]["id"]
    for s in body["scenes"]:
        if s["act"] != act or s["kind"] != "normal":
            continue
        keys = [
            e
            for _, _, b in _blocks(s)
            for e in b.get("effects", [])
            if e["type"] == "grant_knowledge" and "k" not in e
        ]
        spare = _hook_slot(s["actions"], switches)
        if keys and spare:
            hooks.append(
                dict(
                    id="HK_access",
                    requires_tag="TG_key",
                    grants_item="IT_access",
                    consume_on_use=True,
                )
            )
            items.append(
                dict(
                    id="IT_access",
                    act=act,
                    name="备用钥匙",
                    initial=0,
                    max=1,
                    note="可提前核验的材料",
                )
            )
            spare.update(
                label=[dict(seed="用钥匙打开封存柜")],
                tags=["investigate"],
                visible_when=dict(op="item_cmp", var="IT_access", cmp="ge", value=1),
            )
            b = spare["outcomes"][0][1]
            b["effects"].extend(
                [
                    dict(type="take_item", var="IT_access", count=1),
                    dict(type="grant_knowledge"),
                ]
            )
            return
    raise GateError(issues.E_HOOK_DEF, "首幕缺可用的调查位置")


def _relocate(body: Doc, rng: Random, degree: int, switches: frozenset[str] = frozenset()) -> None:
    """将独立调查重新分给同幕其他可用行动。含移动或消耗的组合来源留在原机械槽。"""
    places = {s["id"]: s["text"]["first_visit"][-1]["seed"] for s in body["scenes"]}
    for act in body["structure"]["acts"]:
        sources = []
        empty: list[tuple[str, Doc]] = []
        for scene in body["scenes"]:
            if scene["act"] != act["id"] or scene["kind"] != "normal":
                continue
            empty.extend((scene["id"], a) for a in scene["actions"] if _movable(a, switches))
            for _, a, b in _blocks(scene):
                if (
                    len(b.get("effects", [])) == 1
                    and b["effects"][0] == {"type": "grant_knowledge"}
                    and len(a["label"]) == 1
                    and a["check"] is None
                    and len(a["outcomes"]) == 1
                    and _portable(a)
                ):
                    sources.append((scene["id"], a))
        rng.shuffle(sources)
        rng.shuffle(empty)
        for (src, old), (dst, new) in zip(sources[:degree], empty, strict=False):
            if src != dst:
                # 只保留场景局部行动 ID。奖励、时窗、成本、所有叙事和条件一同迁移。
                old_body, new_body = old.copy(), new.copy()
                old.clear()
                old.update(new_body, id=old_body["id"])
                new.clear()
                new.update(old_body, id=new_body["id"])
                # 供证侧由 narrate 按新绑定写种子；替换侧只重定位旧场景生成的提示。
                block = old["outcomes"][0][1]
                if places[dst] in block["narration_seed"]:
                    detail = "另查本场细节，" + places[src]
                    block["narration_seed"] = detail
                    for variant in [*old["label"], *block["text"]]:
                        variant["seed"] = detail


def _detours(
    scenes: Sequence[Doc], layout: Layout, rng: Random, switches: frozenset[str] = frozenset()
) -> None:
    normals = [s for s in scenes if s["kind"] == "normal"]
    linked = {
        s["id"]: {
            e["scene"]
            for _, _, b in _blocks(s)
            for e in b.get("effects", [])
            if e["type"] == "move_to"
        }
        for s in normals
    }
    # 求解前入口尚未绑定。限制捷径只能指向源点本已可达的场景，
    # 使每一个可能入口的可达集合保持不变（含有回边或自环的独占区域）。
    graph = {scene: sorted(targets) for scene, targets in linked.items()}
    reach = {scene: _reach(graph, scene) for scene in graph}
    options = [(i, a) for i, s in enumerate(normals) for a in s["actions"] if _movable(a, switches)]
    if not normals:
        return
    rng.shuffle(options)
    hub = rng.randrange(len(normals))
    for i, a in options[: layout.density]:
        s = normals[i]
        valid = [
            j
            for j, t in enumerate(normals)
            if j != i and t["id"] not in linked[s["id"]] and t["id"] in reach[s["id"]]
        ]
        if not valid:
            continue
        match layout.family:
            case "linear":
                j = min((abs(i - k), k) for k in valid)[1]
            case "hub_spoke":
                j = min(valid, key=lambda j: abs(hub - j))
            case "ring":
                j = min(((k - i) % len(normals), k) for k in valid)[1]
            case "layered":
                j = min((abs((i // 2 + 1) * 2 - k), k) for k in valid)[1]
            case _:
                j = rng.choice(valid)
        linked[s["id"]].add(normals[j]["id"])
        _walk(a, normals[j]["id"])


def arrange(program: Program, intent: Intent, layout: Layout) -> Program:
    """重排只在副本上进行。人名、修辞改动不参与抽样，观察与语义后果参与。"""
    body = deepcopy(program.body)
    form = content_digest(
        [
            (
                [o.knowledge for o in q.observations],
                [(c.outcome, c.target, c.branch) for c in q.candidates],
            )
            for q in intent.questions
        ]
    )
    rng = Random(stable_hash(layout.seed, form, layout.family))
    switches = _shared_switches(body)
    _hook(body, layout.hook, switches)
    _relocate(body, rng, min(layout.density, 2), switches)
    for act in body["structure"]["acts"]:
        _detours([s for s in body["scenes"] if s["act"] == act["id"]], layout, rng, switches)
    return Program(body, program.evidence, program.entries)


def narrate(program: Program, grants: dict[str, str], intent: Intent) -> None:
    """重绑证据时同步改写内容种子，禁止从已经移走的原证据复制结果。"""
    claims = {o.knowledge: o.claim for q in intent.questions for o in q.observations}
    for scene in program.body["scenes"]:
        for name, action, block in _blocks(scene):
            for i, e in enumerate(block.get("effects", [])):
                if e != {"type": "grant_knowledge"}:
                    continue
                material = grants[f"{name}/{i}"]
                if material not in claims:
                    raise GateError(issues.E_CP_UNINFERABLE, "供证缺少创作声明", material)
                label = (
                    "用道具核对"
                    if any(x["type"] == "take_item" for x in block["effects"])
                    else "调查"
                )
                for v in action["label"]:
                    v["seed"] = label + material + "，不得直接写出结论"
                block["narration_seed"] = claims[material]
                for v in block["text"]:
                    v["seed"] = claims[material]
