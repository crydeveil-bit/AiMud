"""RFC §2.2 的内存实验与创作意图输入。无文件写入或模型请求。"""

from copy import deepcopy
from pathlib import Path

from aimud.compiler.planner.intent import Intent
from aimud.contracts.pipeline import StructuralScenario
from aimud.contracts.scenario import Scenario

_INPUTS = Path(__file__).resolve().parents[4] / "fixtures/compiler_v2"


def load_intent(acts: int) -> Intent:
    name = {1: "post", 3: "photo", 4: "photo"}[acts]
    return Intent.model_validate_json((_INPUTS / f"{name}.json").read_bytes())


def four_acts(sc: Scenario) -> Scenario:
    """保持输入、场景、行为和题序。只在礼堂分出排字房并传递工种表。"""
    data = sc.model_dump(mode="json", by_alias=True)
    acts = data["structure"]["acts"]
    if len(acts) != 3 or acts[-1]["id"] != "AT_hall":
        raise ValueError("需要三幕《合影背面》")
    final = deepcopy(acts[-1])
    final.update(id="AT_print", order=3, entry_scenes=["SC_coats", "SC_register"])
    acts[-1]["interface_vars"] = ["KN_duties"]
    acts.append(final)
    events = {e["id"]: e for e in data["events"]}
    for tick in final["clock"]["ticks"]:
        (old,) = tick["events"]
        key = f"EV_print{tick['tick']}"
        data["events"].append({**deepcopy(events[old]), "id": key})
        tick["events"] = [key]
    rooms = {"SC_coats", "SC_register", "SC_receipt", "SC_projector", "SC_type"}
    for scene in data["scenes"]:
        if scene["id"] in rooms:
            scene["act"] = final["id"]
        elif scene["act"] == "AT_hall":
            for action in scene["actions"]:
                for _, block in action["outcomes"]:
                    for i, effect in enumerate(block["effects"]):
                        if effect["type"] == "move_to" and effect["scene"] in rooms:
                            block["effects"][i] = dict(
                                type="advance_act", act=final["id"], entry=effect["scene"]
                            )
    for group in data["qualities"].values():
        for item in group:
            if item["id"] in {"KN_hand", "KN_rule", "FL_role", "IT_copy"}:
                item["act"] = final["id"]
    return Scenario.model_validate(data)


def alternate_post(sc: StructuralScenario) -> tuple[StructuralScenario, Intent]:
    """反事实对照只更换真相、观察方式、候选语义和创作后果。接线留给规划器。"""
    intent = Intent.model_validate_json((_INPUTS / "witness.json").read_bytes())
    data = sc.model_dump(mode="json", by_alias=True)
    truth = data["truth"]
    truth["agenda"] = "查明谁亲眼见到旧局最后一次封袋"
    truth["entities"][0].update(name="交接簿", anchors=["骑缝签字"])
    truth["facts"][0].update(
        attr="attendance",
        value="20",
        statement="二十时封袋。东岗十九至二十一时在场，西岗十九时离开，北岗二十一时签到。",
        spoiler_terms=["二十时封袋"],
    )
    data["qualities"]["knowledge"][0]["note"] = (
        "封袋在二十时。东岗十九时到二十一时，西岗十九时离岗，北岗二十一时才到。"
    )
    data["qualities"]["progress"][0]["note"] = "核对签字的台灯"
    data["structure"]["acts"][0]["goal_seed"] = "把亲见封袋的证人带到签收台。"
    data["structure"]["archetype_data"]["conclusions"][0]["statement"] = "只有东岗当时在场。"
    data["codex_entries"][0]["seed"] = "末班交接簿"
    for scene in data["scenes"]:
        for action in scene["actions"]:
            for label in action["label"]:
                label["seed"] = (
                    label["seed"]
                    .replace("查看邮戳", "核对交接簿")
                    .replace("投进", "询问")
                    .replace("签收", "采信")
                    .replace("柜", "岗")
                )
    for ending in data["endings"]:
        ending["text"][0]["seed"] = {
            "ED_true": "东岗递来那封错投的信，封缄上还有值班员的指印。",
            "ED_safe": "你从退件口侧身出去，交接簿留在灯下。",
            "ED_fail": "卷宗锁进铁柜。证词和你的名字都没能留下。",
        }[ending["id"]]
    return StructuralScenario.model_validate(data), intent
