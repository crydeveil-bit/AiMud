"""三幕压力骨架。扩大各幕时间窗，加入可自由组合的幕内标志，换幕后丢弃。"""

from aimud.contracts.scenario import Scenario


def amplify(sc: Scenario) -> Scenario:
    data = sc.model_dump(mode="json")
    for act in data["structure"]["acts"]:
        # 保留两次钟响，增加中间的探索机会。
        act["time"]["steps_per_tick"] = 6
    for letter, count, depth in (("a", 5, 6), ("b", 6, 4), ("c", 5, 2)):
        scene = next(s for s in data["scenes"] if s["id"] == f"SC_{letter}")
        pid = f"PG_{letter}_depth"
        data["qualities"]["progress"].append(
            dict(id=pid, act=f"AT_{letter}", initial=0, max=depth, note="已探明水深")
        )
        scene["actions"].append(
            dict(
                id=f"AC_{letter}__measure",
                visible_when=dict(op="progress_cmp", var=pid, cmp="lt", value=depth),
                label=[dict(text="放长测绳")],
                time_cost=1,
                repeat="repeatable",
                outcomes=[
                    [
                        "success",
                        dict(
                            effects=[dict(type="add_progress", var=pid, delta=1)],
                            narration_seed="试探水深。",
                            text=[dict(text="测绳又沉下去一截。")],
                        ),
                    ]
                ],
            )
        )
        for i in range(count):
            fid = f"FL_{letter}_post{i}"
            data["qualities"]["flags"].append(
                dict(id=fid, act=f"AT_{letter}", reversible=False, note="已记录浮标")
            )
            scene["actions"].append(
                dict(
                    id=f"AC_{letter}__post{i}",
                    visible_when=dict(op="flag", var=fid, value=False),
                    label=[dict(text=f"记录第{i + 1}枚浮标")],
                    time_cost=1,
                    repeat="repeatable",
                    outcomes=[
                        [
                            "success",
                            dict(
                                effects=[dict(type="set_flag", var=fid, value=True)],
                                narration_seed="记下浮标。",
                                text=[dict(text="这枚浮标下的水还算平静。")],
                            ),
                        ]
                    ],
                )
            )
    return Scenario.model_validate(data)
