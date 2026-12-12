"""确定性放大 F1：复制场景 / 行为 / flag / 知识，并可放大 ticks 或只加 flag。

用法：``uv run python bench/scale_up.py [--out bench/generated]``

每个变体写出 ``<name>.json`` 与 ``<name>.scale.json``。变体定义见 ``VARIANTS``。
放大方式（块 = 2 个场景）：第 i 个副本块包含
  * ``SC_ax{i}a``：由 ``SC_archive`` 克隆（去掉抉择点语义：候选行为改为非抉择点用途的局部行为，
    全局知识 / flag 改名为局部），含叠加段落与局部事件；
  * ``SC_ax{i}b``：由 ``SC_platform`` 的探索类行为克隆（读牌、清点、点灯、局部事件），
    知识 / flag 均为局部；
  * ``SC_platform`` 增加进入 ``SC_ax{i}a`` 的导航行为；``a`` 与 ``b`` 互通，``a`` 可返回站台。
抉择点、终局场景、打断场景不复制。``ticks`` 默认不变。
"""

from __future__ import annotations

import argparse
import copy
import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
MICRO = ROOT / "fixtures" / "micro"

Json = dict[str, Any]


def _txt(s: str) -> list[Json]:
    return [{"when": None, "text": s}]


def _action(
    aid: str,
    label: str,
    effects: list[Json],
    *,
    visible: Json | None = None,
    repeat: str = "repeatable",
    tags: list[str] | None = None,
    disp: list[Json] | None = None,
    time_cost: int = 1,
) -> Json:
    return {
        "id": aid,
        "label": _txt(label),
        "visible_when": visible or {"op": "true"},
        "enabled_when": None,
        "repeat": repeat,
        "check": None,
        "time_cost": time_cost,
        "outcomes": [
            [
                "success",
                {
                    "effects": effects,
                    "cost_tags": [],
                    "disposition_tags": disp or [],
                    "is_doom_omen": False,
                    "narration_seed": label,
                    "text": _txt(label + "。"),
                },
            ]
        ],
        "tags": tags or ["investigate"],
    }


def _sub(text: str, mapping: dict[str, str]) -> str:
    """按带引号的完整 ID 替换，避免子串误伤。"""
    for old, new in mapping.items():
        text = re.sub(rf'"{re.escape(old)}"', f'"{new}"', text)
    return text


def _prefix_sub(text: str, old: str, new: str) -> str:
    return re.sub(rf'"{old}', f'"{new}', text)


def _flag(fid: str, reversible: bool, note: str) -> Json:
    return {"id": fid, "reversible": reversible, "initial": False, "note": note}


def _clone_block(d: Json, i: int) -> None:
    """向 ``d`` 追加第 i 个副本块（原地修改）。"""
    a, b = f"ax{i}a", f"ax{i}b"
    sc_a, sc_b = f"SC_{a}", f"SC_{b}"
    scenes = {s["id"]: s for s in d["scenes"]}
    q = d["qualities"]

    # ---- a：克隆 SC_archive
    ka = {
        "KN_ledger_names": f"KN_{a}__ledger_names",
        "KN_well_rope": f"KN_{a}__well_rope",
        "FL_burned": f"FL_{a}__burned",
        "FL_ledger_settled": f"FL_{a}__settled",
    }
    text = json.dumps(scenes["SC_archive"], ensure_ascii=False)
    text = _sub(text, ka)
    text = _sub(text, {"SC_archive": sc_a})
    text = _prefix_sub(text, "AC_archive__", f"AC_{a}__")
    sa: Json = json.loads(text)
    sa["id"] = sc_a
    # 全局物品不复制：副本里的「带走账簿」不再给物品，避免超过物品上限
    for act in sa["actions"]:
        for _, oc in act["outcomes"]:
            oc["effects"] = [e for e in oc["effects"] if e["type"] != "give_item"]
    # 返回站台保持；增加通往 b 的导航
    sa["actions"].append(
        _action(
            f"AC_{a}__to_b",
            "走进偏屋",
            [{"type": "move_to", "scene": sc_b}],
            tags=["move"],
        )
    )
    q["knowledge"] += [
        {"id": ka["KN_ledger_names"], "fact_refs": ["FC_ledger_names"], "note": "副本知识"},
        {"id": ka["KN_well_rope"], "fact_refs": ["FC_well_rope"], "note": "副本知识"},
    ]
    q["flags"] += [
        _flag(ka["FL_burned"], True, "副本：账簿已烧"),
        _flag(ka["FL_ledger_settled"], False, "副本：账簿已处置"),
    ]
    ev_a = {
        "id": f"EV_{a}__smolder",
        "kind": "conditional",
        "when": {
            "op": "all",
            "args": [
                {"op": "at_scene", "scene": sc_a},
                {"op": "flag", "var": ka["FL_burned"], "value": True},
            ],
        },
        "trigger_mode": "once",
        "effects": [],
        "cost_tags": [],
        "disposition_tags": [],
        "is_doom_omen": False,
        "narration_seed": "余烬。",
        "text": _txt("余烬暗了下去。"),
    }
    d["events"].append(ev_a)
    for ov in [o for o in d["overlays"] if o["scene"] == "SC_archive"]:
        nov = json.loads(_sub(json.dumps(ov, ensure_ascii=False), {**ka, "SC_archive": sc_a}))
        nov["id"] = f"OV_{a}__smoke"
        d["overlays"].append(nov)

    # ---- b：克隆 SC_platform 的探索类行为
    kb = {
        "KN_ledger_names": f"KN_{b}__ledger_names",
        "KN_missing_count": f"KN_{b}__missing_count",
        "KN_platform__wet_soles": f"KN_{b}__wet_soles",
        "FL_lamp_lit": f"FL_{b}__lamp_lit",
    }
    plat = scenes["SC_platform"]
    keep = {"read_board", "count_shoes", "light_lamp"}
    acts_b: list[Json] = []
    for act in plat["actions"]:
        if act["id"].split("__", 1)[1] in keep:
            t = _sub(json.dumps(act, ensure_ascii=False), kb)
            t = _prefix_sub(t, "AC_platform__", f"AC_{b}__")
            acts_b.append(json.loads(t))
    acts_b.append(
        _action(f"AC_{b}__back", "回到档案室", [{"type": "move_to", "scene": sc_a}], tags=["move"])
    )
    d["scenes"] += [sa]
    d["scenes"].append(
        {
            "id": sc_b,
            "kind": "normal",
            "act": "AT_arrival",
            "text": {
                "first_visit": _txt("偏屋里堆着旧鞋与纸箱。"),
                "revisit": _txt("偏屋没有变化。"),
            },
            "actions": acts_b,
        }
    )
    q["knowledge"] += [
        {"id": kb["KN_ledger_names"], "fact_refs": ["FC_ledger_names"], "note": "副本知识"},
        {"id": kb["KN_missing_count"], "fact_refs": ["FC_missing_count"], "note": "副本知识"},
        {"id": kb["KN_platform__wet_soles"], "fact_refs": ["FC_missing_count"], "note": "副本知识"},
    ]
    q["flags"].append(_flag(kb["FL_lamp_lit"], True, "副本：灯"))
    # 局部事件（原 EV_platform__footprints 的克隆）
    ev_b = json.loads(
        _sub(
            json.dumps(
                next(e for e in d["events"] if e["id"] == "EV_platform__footprints"),
                ensure_ascii=False,
            ),
            {**kb, "SC_platform": sc_b},
        )
    )
    ev_b["id"] = f"EV_{b}__footprints"
    d["events"].append(ev_b)
    # on_edge 灯事件的克隆：局部
    lamp = json.loads(
        _sub(
            json.dumps(
                next(e for e in d["events"] if e["id"] == "EV_lamp_flicker"), ensure_ascii=False
            ),
            kb,
        )
    )
    lamp["id"] = f"EV_{b}__lamp_flicker"
    lamp["when"] = {"op": "all", "args": [{"op": "at_scene", "scene": sc_b}, lamp["when"]]}
    d["events"].append(lamp)
    # 站台入口
    plat["actions"].append(
        _action(
            f"AC_platform__to_{a}",
            f"进入第{i}间档案室",
            [{"type": "move_to", "scene": sc_a}],
            tags=["move"],
        )
    )


def _stretch_ticks(d: Json, mult: int) -> None:
    n0 = d["time"]["ticks"]
    n = n0 * mult
    cells = {c["tick"]: c["events"] for c in d["clock"]["ticks"]}
    wind, fog, last = cells[2], cells[n0 - 1], cells[n0]
    new: list[Json] = []
    for t in range(1, n + 1):
        ev: list[str] = []
        if t == 2:
            ev = list(wind)
        elif t == n - 1:
            ev = list(fog)
        elif t == n:
            ev = list(last)
        new.append({"tick": t, "events": ev})
    d["time"]["ticks"] = n
    d["clock"]["ticks"] = new


def _add_flags(d: Json, n: int) -> None:
    plat = next(s for s in d["scenes"] if s["id"] == "SC_platform")
    for j in range(1, n + 1):
        fid = f"FL_extra{j}"
        d["qualities"]["flags"].append(_flag(fid, True, "额外可逆 flag"))
        plat["actions"].append(
            _action(
                f"AC_platform__set_extra{j}",
                f"拨动机关{j}",
                [{"type": "set_flag", "var": fid, "value": True}],
                visible={"op": "flag", "var": fid, "value": False},
            )
        )
        plat["actions"].append(
            _action(
                f"AC_platform__reset_extra{j}",
                f"复位机关{j}",
                [{"type": "set_flag", "var": fid, "value": False}],
                visible={"op": "flag", "var": fid, "value": True},
            )
        )


def build(name: str, k: int = 1, ticks_mult: int = 1, extra_flags: int = 0) -> tuple[Json, Json]:
    d: Json = json.loads((MICRO / "scenario.json").read_text(encoding="utf-8"))
    d = copy.deepcopy(d)
    d["meta"]["id"] = name
    for i in range(1, k):
        _clone_block(d, i)
    if extra_flags:
        _add_flags(d, extra_flags)
    if ticks_mult > 1:
        _stretch_ticks(d, ticks_mult)
    scale: Json = json.loads((MICRO / "scale.json").read_text(encoding="utf-8"))
    ticks = d["time"]["ticks"]
    n_act = sum(len(s["actions"]) for s in d["scenes"])
    scale.update(
        scenes=[1, max(6, len(d["scenes"]))],
        actions=[1, max(25, n_act)],
        ticks=[1, max(4, ticks)],
        max_total_steps=ticks * d["time"]["steps_per_tick"],
        max_irreversible_flags=200,
        max_reversible_flags=200,
        max_effectful_once=500,
        max_knowledge=500,
    )
    return d, scale


# 名称 -> (副本倍数 k, ticks 倍数, 额外 flag 数)
VARIANTS: dict[str, tuple[int, int, int]] = {
    "f1_x2": (2, 1, 0),
    "f1_x4": (4, 1, 0),
    "f1_x2_t2": (2, 2, 0),
    "f1_t2": (1, 2, 0),
    "f1_t3": (1, 3, 0),
    "f1_flags2": (1, 1, 2),
    "f1_flags4": (1, 1, 4),
    "f1_flags8": (1, 1, 8),
}


def write(out: Path, name: str, d: Json, scale: Json) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / f"{name}.scale.json").write_text(json.dumps(scale, indent=1), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "bench" / "generated")
    ap.add_argument("--only", nargs="*", default=None)
    a = ap.parse_args(argv)
    for name, (k, tm, fl) in VARIANTS.items():
        if a.only and name not in a.only:
            continue
        d, scale = build(name, k, tm, fl)
        write(a.out, name, d, scale)
        acts = sum(len(s["actions"]) for s in d["scenes"])
        print(
            f"{name}: scenes={len(d['scenes'])} actions={acts} "
            f"flags={len(d['qualities']['flags'])} ticks={d['time']['ticks']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
