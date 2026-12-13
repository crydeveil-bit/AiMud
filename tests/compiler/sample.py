"""离线模型替身。每层只接收公开调用的 JSON，生成一个正式小档环形邮局。"""

import json
from pathlib import Path

from aimud.contracts.meta import Catalog
from aimud.contracts.pipeline import GenSpec

CATALOG = Catalog.model_validate_json(
    (Path(__file__).parents[2] / "fixtures/catalog/v1.frozen.json").read_bytes()
)
SPEC = GenSpec.model_validate(dict(scale="small", seed=1, difficulty="D2", catalog_version="v1"))
EMPTY = dict(knowledge=[], flags=[], items=[], progress=[], tiered=[])
TRUTH = dict(
    entities=[dict(id="EN_stamp", name="邮戳", anchors=["铜柄"])],
    timeline=dict(points=[], before=[]),
    facts=[
        dict(
            id="FC_mark",
            entity="EN_stamp",
            attr="mark",
            value="东",
            statement="东柜回封的戳是正印。",
            spoiler_terms=["正印"],
        )
    ],
    laws=[],
    agenda="找回错投的姓名",
    twists=[],
)


def variants(text):
    return [{"seed": text}]


def end(key):
    return dict(type="end_scenario", ending=f"ED_{key}")


def macro():
    return dict(
        title="退信局",
        acts=[
            dict(
                id="AT_hall",
                order=0,
                time=dict(ticks=5, steps_per_tick=2),
                ticks=[dict(tick=i, events=[f"EV_t{i}"]) for i in range(1, 6)],
                entry_slots=[dict(slot_id="lobby", purpose="投递厅")],
                goal_seed="查验回执，取回姓名。",
                scene_budget=[11, 11],
                action_budget=[66, 66],
            )
        ],
        global_qualities={
            **EMPTY,
            "knowledge": [
                dict(id="KN_mark", act="AT_hall", fact_refs=["FC_mark"], note="东柜回执盖正印。")
            ],
            "progress": [dict(id="PG_lamp", act="AT_hall", max=1, initial=0, note="验印灯")],
            "flags": [
                dict(id=f"FL_{key}", act="AT_hall", reversible=False, note="已核对")
                for key in ("mid", "final")
            ],
        },
        global_events=[
            dict(
                id=f"EV_t{i}",
                kind="tick",
                act="AT_hall",
                is_doom_omen=i >= 4,
                effects=[end("fail")] if i == 5 else [],
                narration_seed="落闸",
                text_variants=variants("卷闸下沉一尺。"),
            )
            for i in range(1, 6)
        ],
        endings=[
            dict(
                id=f"ED_{key}",
                type=kind,
                meta=dict(outcome=outcome, reward_class=reward, reward_key=key),
                brief=text,
                text_variants=variants(text),
            )
            for key, kind, outcome, reward, text in (
                ("safe", "survive", "escaped", "minor", "你从退信口钻出。信封仍在里面。"),
                ("true", "true_end", "escaped", "standard", "署着你名字的信在门外等你。"),
                ("fail", "fail", "lost", "none", "门外只剩一只空信封。"),
            )
        ],
        conclusions=[
            dict(
                id="CN_stamp",
                statement="只有东柜收活人的信。",
                fact_refs=["FC_mark"],
                support_sets=[["KN_mark"]],
            )
        ],
        choice_points=[
            dict(
                id=f"CP_{key}",
                act="AT_hall",
                stage=key,
                infer_from=["CN_stamp"],
                consume_flag=f"FL_{key}",
                candidates=[
                    dict(value=value, is_correct=i == 0, consequence_note="分拣")
                    for i, value in enumerate(("east", "west", "north"))
                ],
            )
            for key in ("mid", "final")
        ],
        survival=dict(
            safe_endings=["ED_safe"], steps=[dict(act="AT_hall", description="退信口离开")]
        ),
        codex_plans=[
            dict(id="CX_stamp", fact_refs=["FC_mark"], unlock_on=["ED_true"], seed="旧局印鉴")
        ],
    )


def scene(contract):
    sid = contract["scene"]
    actions = []
    candidates = []

    def add(key, label, effects, visible=None):
        aid = f"AC_{sid[3:]}__{key}"
        block = dict(effects=effects, narration_seed="纸响", text=variants("纸页沙沙响。"))
        actions.append(
            dict(
                id=aid,
                label=variants(label),
                visible_when=visible or {"op": "true"},
                repeat="repeatable",
                time_cost=1,
                outcomes=[["success", block]],
            )
        )
        return aid

    def light(value):
        return dict(type="set_progress", var="PG_lamp", value=value)

    if contract["must_provide"] or sid == "SC_a0_n0":
        add("stamp", "查看邮戳", [dict(type="grant_knowledge", k="KN_mark")])
    if sid == "SC_a0_n0":
        add("escape", "从退信口离开", [end("safe")])
    for n, ex in enumerate(contract["exits"]):
        dest = ex["target_scene"]
        kind = "enter_interrupt" if dest.endswith("_i") else "move_to"
        add(
            f"walk{n}",
            ("沿环廊向前", "沿环廊向后", "掀开门帘")[n],
            [light(n % 2), dict(type=kind, scene=dest)],
        )
    for cid in contract["choice_points"]:
        stage = cid[3:]
        flag = f"FL_{stage}"
        for i, (value, direction) in enumerate(
            zip(("east", "west", "north"), "东西北", strict=True)
        ):
            effects = [dict(type="set_flag", var=flag, value=True)]
            if stage == "final":
                effects.append(end("true" if i == 0 else "fail"))
            elif i != 0:
                effects.append(end("safe"))
            aid = add(
                value,
                ("投进" if stage == "mid" else "签收") + direction + "柜",
                effects,
                dict(op="all", args=[dict(op="flag", var=flag, value=False)]),
            )
            candidates.append(dict(action=aid, value=value, is_correct=i == 0))
    while len(actions) < 6:
        index = len(actions)
        effects = [light(index % 2)]
        if contract["kind"] == "interrupt":
            effects.append(dict(type="exit_interrupt"))
        add(
            f"lamp{index}",
            ["合灯离开", "举灯离开", "收拢遮光板", "打开遮光板", "关灯验纸", "开灯照纸"][index],
            effects,
        )
    return dict(
        scene=sid,
        first_visit_variants=variants("檐下排着一列绿漆邮柜。"),
        revisit_variants=variants("柜门轻响。"),
        actions=actions,
        local_qualities=EMPTY,
        choice_candidates=candidates,
    )


def render(data):
    seeds = {}

    def record(obj):
        if "seed" in obj:
            seeds[obj["slot"], obj["variant_index"]] = obj["seed"]

    for row in data["slots"]:
        record(row)
    global_part = data["scope"] == "global"
    return dict(
        variants=[dict(slot=slot, variant_index=i, text=seed) for (slot, i), seed in seeds.items()],
        journals={k["id"]: k["note"] for k in data["knowledge"]} if global_part else {},
        act_goals={a["id"]: a["goal_seed"] for a in data["acts"]},
        codex=[dict(id=c["id"], title="印鉴", text=c["seed"]) for c in data["codex"]],
    )


def respond(req):
    data = json.loads(req.user_prompt)
    if req.layer == "G1":
        return TRUTH
    if req.layer == "G2":
        return macro()
    if req.layer == "G3":
        return dict(
            scenes=[
                dict(
                    scene=c["scene"],
                    summary="邮柜",
                    tone_beat="setup",
                    related_facts=["FC_mark"],
                    must_not_reveal=[],
                    interactables=[],
                )
                for c in data["contracts"]
            ]
        )
    if req.layer == "G4":
        return scene(data["contract"])
    if req.layer == "G5":
        return dict(
            label_variants=[
                dict(
                    action="AC_a0_n0__stamp",
                    variants=[
                        dict(
                            when=dict(op="progress_cmp", var="PG_lamp", cmp="eq", value=1),
                            seed="灯下查看邮戳",
                        )
                    ],
                )
            ],
            scene_overlays=[
                dict(
                    id="OV_glow",
                    scene="SC_a0_n0",
                    order=0,
                    when=dict(op="progress_cmp", var="PG_lamp", cmp="eq", value=1),
                    narration_seed="灯光穿过薄纸。",
                )
            ],
        )
    if req.layer == "G6":
        return render(data)
    if req.prompt_version == "M12a/blind.v1":
        pos = next(i for i, x in enumerate(data["options"]) if "东柜" in x)
        return {"pick": pos if "notes" in data else (pos + 1) % 3}
    return {
        "M12a/interactables.v1": {"undeclared": []},
        "M12a/spoiler.v1": {"spoiler": False},
        "M9/critic.v1": {"issues": [], "summary": "通过"},
    }[req.prompt_version]
