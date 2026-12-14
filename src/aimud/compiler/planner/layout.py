"""在题意不变的条件下提议供证位置、支路和可选钩子。无状态转移模拟。"""

from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass
from random import Random

from aimud.compiler.common import GateError
from aimud.compiler.planner.intent import Intent
from aimud.compiler.planner.program import Doc, Program, _blocks
from aimud.contracts import issues
from aimud.contracts.hashing import stable_hash
from aimud.contracts.pipeline import content_digest


@dataclass(frozen=True)
class Layout:
    family: str
    hook: bool
    seed: int
    density: int
    offset: int = 0
    slack: int = 0


def _aux(action: Doc) -> bool:
    if (
        action["time_cost"] == 0
        or action["check"] is not None
        or action["visible_when"]["op"] != "true"
        or action["enabled_when"]
        or len(action["outcomes"]) != 1
    ):
        return False
    block = action["outcomes"][0][1]
    return (
        "effects" in block
        and all(e["type"] == "set_progress" for e in block["effects"])
        and not (block["cost_tags"] or block["disposition_tags"])
    )


def _walk(action: Doc, target: str) -> None:
    block = action["outcomes"][0][1]
    action["label"] = [{"seed": "沿支路前往" + target}]
    action["tags"] = ["move"]
    block["effects"].append(dict(type="move_to", scene=target))
    block["narration_seed"] = "绕行抵达" + target
    block["text"] = [{"seed": block["narration_seed"]}]


def _hook(body: Doc, enable: bool) -> None:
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
        spare = next((a for a in reversed(s["actions"]) if _aux(a)), None)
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
            b["effects"] = [
                dict(type="take_item", var="IT_access", count=1),
                dict(type="grant_knowledge"),
            ]
            return
    raise GateError(issues.E_HOOK_DEF, "首幕缺可用的调查位置")


def _relocate(body: Doc, rng: Random, degree: int) -> None:
    """将独立调查重新分给同幕其他可用行动。含移动或消耗的组合来源留在原机械槽。"""
    places = {s["id"]: s["text"]["first_visit"][-1]["seed"] for s in body["scenes"]}
    for act in body["structure"]["acts"]:
        sources = []
        empty = []
        for scene in body["scenes"]:
            if scene["act"] != act["id"] or scene["kind"] != "normal":
                continue
            for _, a, b in _blocks(scene):
                if _aux(a):
                    empty.append((scene["id"], a))
                elif (
                    len(b.get("effects", [])) == 1
                    and b["effects"][0] == {"type": "grant_knowledge"}
                    and len(a["label"]) == 1
                    and a["check"] is None
                ):
                    sources.append((scene["id"], a))
        rng.shuffle(sources)
        rng.shuffle(empty)
        for (src, old), (dst, new) in zip(sources[:degree], empty, strict=False):
            if src != dst:
                # 不携带原槽 ID 到另一个局部命名空间。
                for field in ("outcomes", "tags", "label", "visible_when"):
                    old[field], new[field] = new[field], old[field]
                # narrate 只会重写授证一侧。换回的辅助行动也须以现址为准。
                detail = "另查本场细节，" + places[src]
                block = old["outcomes"][0][1]
                block["narration_seed"] = detail
                for variant in [*old["label"], *block["text"]]:
                    variant["seed"] = detail


def _detours(scenes: Sequence[Doc], layout: Layout, rng: Random) -> None:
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
    # 禁止新增入边连到原本只从前幕抉择进入的独占起点。
    exclusive = {s["id"] for s in normals}.difference(*(linked.values()))
    options = [(i, a) for i, s in enumerate(normals) for a in s["actions"] if _aux(a)]
    rng.shuffle(options)
    hub = rng.randrange(len(normals))
    for i, a in options[: layout.density]:
        s = normals[i]
        valid = [
            j
            for j, t in enumerate(normals)
            if j != i and t["id"] not in linked[s["id"]] and t["id"] not in exclusive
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
    _hook(body, layout.hook)
    _relocate(body, rng, min(layout.density, 2))
    for act in body["structure"]["acts"]:
        _detours([s for s in body["scenes"] if s["act"] == act["id"]], layout, rng)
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
