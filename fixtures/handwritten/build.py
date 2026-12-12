"""构建手写调查剧本《沉钟镇》的结构骨架，写出 scenario.json 并校验。

所有面向玩家的文本均为 “【占位】” 单句；narration_seed 为真实叙事点。
用法：uv run python fixtures/handwritten/build.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from aimud.contracts.freeze import freeze, load_frozen
from aimud.contracts.scenario import Provenance, Scenario

HERE = Path(__file__).resolve().parent
OUT = HERE / "scenario.json"
FROZEN = HERE / "scenario.frozen.json"
# 固定时间戳，保证重复构建字节一致。
CREATED_AT = "2026-12-12T00:00:00Z"

PH = "【占位】"

# ------------------------------------------------------------------ 条件 / 效果 helper


def cond_true() -> dict:
    return {"op": "true"}


def has(k: str) -> dict:
    return {"op": "has", "k": k}


def flag(v: str, b: bool = True) -> dict:
    return {"op": "flag", "var": v, "value": b}


def clock_ge(n: int) -> dict:
    return {"op": "clock_cmp", "cmp": "ge", "value": n}


def tier(var: str, cmp: str, n: int) -> dict:
    return {"op": "tier_cmp", "var": var, "cmp": cmp, "value": n}


def at(scene: str) -> dict:
    return {"op": "at_scene", "scene": scene}


def all_(*args: dict) -> dict:
    return {"op": "all", "args": list(args)}


def grant(k: str) -> dict:
    return {"type": "grant_knowledge", "k": k}


def move(sc: str) -> dict:
    return {"type": "move_to", "scene": sc}


def setflag(v: str, b: bool = True) -> dict:
    return {"type": "set_flag", "var": v, "value": b}


def setprog(v: str, n: int) -> dict:
    return {"type": "set_progress", "var": v, "value": n}


def end(ed: str) -> dict:
    return {"type": "end_scenario", "ending": ed}


def exit_int() -> dict:
    return {"type": "exit_interrupt"}


def enter_int(sc: str) -> dict:
    return {"type": "enter_interrupt", "scene": sc}


def vl(text: str) -> list[dict]:
    """只含一个 default 变体的 VariantList。"""
    return [{"when": None, "text": text}]


def cost_tag(intensity: str) -> dict:
    return {"var": "CS_lost", "intensity": intensity}


def disp_tag(direction: str, intensity: str) -> dict:
    return {"var": "DP_wary", "direction": direction, "intensity": intensity}


def block(
    seed: str,
    eff: list[dict] | None = None,
    cost: str | None = None,
    disp: tuple[str, str] | None = None,
    text: str | None = None,
) -> dict:
    """结果块。cost 为强度（light/mid/heavy）；disp 为 (方向, 强度)。"""
    return {
        "effects": list(eff or []),
        "cost_tags": [cost_tag(cost)] if cost else [],
        "disposition_tags": [disp_tag(*disp)] if disp else [],
        "is_doom_omen": False,
        "narration_seed": seed,
        "text": vl(text or f"{PH}{seed}"),
    }


def action(
    slug: str,
    name: str,
    label: str,
    seed: str,
    *,
    eff: list[dict] | None = None,
    cost: str | None = None,
    disp: tuple[str, str] | None = None,
    vis: dict | None = None,
    en: dict | None = None,
    once: bool = False,
    t: int = 1,
    chk: tuple[str, str, list[str]] | None = None,
    outs: dict[str, dict[str, Any]] | None = None,
    tags: list[str] | None = None,
    display: bool = False,
) -> dict:
    """行为。ID 自动为 AC_<slug>__<name>。

    单结果：用 eff/cost/disp。带检定：chk=(tag, risk, [outcomes]) 且
    outs={outcome: {"eff":..., "cost":..., "disp":...}}（缺省即无效果）。
    """
    if chk is not None:
        outcomes = []
        for o in chk[2]:
            spec = (outs or {}).get(o, {})
            s = seed if o == "success" else f"{seed}（{'失败' if o == 'failure' else '部分'}）"
            outcomes.append([o, block(s, spec.get("eff"), spec.get("cost"), spec.get("disp"))])
        check = {"tag": chk[0], "risk": chk[1], "outcomes_allowed": list(chk[2])}
    else:
        outcomes = [["success", block(seed, eff, cost, disp)]]
        check = None
    if display:
        t = 0
    if tags is None:
        tags = _auto_tags(outcomes, check, display)
    return {
        "id": f"AC_{slug}__{name}",
        "label": vl(f"{PH}{label}"),
        "visible_when": vis or cond_true(),
        "enabled_when": en,
        "repeat": "once" if once else "repeatable",
        "check": check,
        "time_cost": t,
        "outcomes": outcomes,
        "tags": tags,
    }


def _auto_tags(outcomes: list, check: dict | None, display: bool) -> list[str]:
    if display:
        return []
    tags: list[str] = []
    blocks = [b for _, b in outcomes]
    effs = [e for b in blocks for e in b["effects"]]
    if any(e["type"] == "move_to" for e in effs):
        tags.append("move")
    if any(b["disposition_tags"] for b in blocks) or (check and check["tag"] == "RQ_persuasion"):
        tags.append("social")
    if any(b["cost_tags"] for b in blocks):
        tags.append("risk")
    if any(e["type"] == "grant_knowledge" for e in effs):
        tags.append("investigate")
    return tags or ["wait"]


def scene(sid: str, kind: str, act: str, title: str, actions: list[dict]) -> dict:
    return {
        "id": sid,
        "kind": kind,
        "act": act,
        "text": {
            "first_visit": vl(f"{PH}{title}初到。"),
            "revisit": vl(f"{PH}{title}再访。"),
        },
        "actions": actions,
    }


def event(
    eid: str,
    kind: str,
    seed: str,
    *,
    when: dict | None = None,
    mode: str | None = None,
    eff: list[dict] | None = None,
    omen: bool = False,
) -> dict:
    return {
        "id": eid,
        "kind": kind,
        "when": when,
        "trigger_mode": mode,
        "effects": list(eff or []),
        "cost_tags": [],
        "disposition_tags": [],
        "is_doom_omen": omen,
        "narration_seed": seed,
        "text": vl(f"{PH}{seed}"),
    }


# ------------------------------------------------------------------ 真相

ENTITIES = [
    ("EN_you", "你（县民政科文书）", ["外来者；名字只在流寓簿上", "带着秋季副本和县印"]),
    ("EN_town", "沉钟镇", ["江南水乡；上镇街户在册", "告示写着“现有一千二百零七口”"]),
    ("EN_lower_quay", "下埠", ["镇东低洼的河埠；庚子年后无人居住", "常年被雾和水盖着"]),
    ("EN_drowned", "下埠三十九口", ["船户，不入户籍；庚子年八月廿三夜淹死", "无坟、无碑"]),
    (
        "EN_old_bell",
        "旧钟（沉钟）",
        ["庚子年敲过第十三响；次年沉入下埠河底", "内壁刻着三十九个名字"],
    ),
    ("EN_new_bell", "钟楼的钟", ["宣统元年重铸", "老魏只敲十二下"]),
    ("EN_register", "户籍正册", ["在户房", "被取走的名字不留刮痕，户号自动接上"]),
    ("EN_appendix", "附册·下埠", ["老周私立；每年腊月重抄，三十九口全写“现存”", "霜降夜被烧"]),
    ("EN_county_copy", "秋季副本", ["你带来的县存副本", "霜降前造报，名字比正册多"]),
    ("EN_county_order", "清查空户令", ["县里今秋下发", "要求各镇销去“有户无人”的空户"]),
    ("EN_zhou_shen", "老周（周慎之）", ["庚子年是户房学徒，第十三响是他敲的", "今秋去世"]),
    ("EN_zhou_yan", "周砚", ["现任户房书办；烧了附册", "他的名字是正册末三行的最后一行"]),
    ("EN_wei", "老魏", ["钟夫；在册，已经“随众”", "每夜在梁上刻一道，自己说不出为什么"]),
    ("EN_agen", "阿根", ["船户，不在册；奶奶是庚子年的幸存者", "记得每一个消失的人"]),
    ("EN_aqi", "阿七", ["药铺学徒，船上捡来的孩子，不在册"]),
    ("EN_keeper", "济生堂掌柜", ["在册；给老周送过终", "给老魏赊了三十六帖安神药"]),
    ("EN_sluice", "东闸", ["下埠上游的老水闸", "闸房墙上留着庚子年的记事"]),
    ("EN_wang_xiaoman", "王小满", ["王家满月的女儿；正册倒数第一行", "第一夜（第三十七响）被取走"]),
    ("EN_chen_bride", "陈家新妇", ["秋天嫁进来；正册倒数第二行", "第二夜（第三十八响）被取走"]),
]

TIME_POINTS = [
    ("TM_flood", "光绪二十六年八月廿三子夜"),
    ("TM_bell_sunk", "光绪二十七年春，旧钟沉入下埠"),
    ("TM_recast", "宣统元年，重铸新钟"),
    ("TM_yearly", "此后每年腊月，老周重抄附册"),
    ("TM_zhou_dies", "民国三十七年秋，老周去世"),
    ("TM_audit", "同年秋，清查空户令到镇"),
    ("TM_burn", "霜降夜，周砚烧附册"),
    ("TM_first_strike", "霜降次夜，第一次第十三响"),
    ("TM_arrival", "第三十七日午后，你到镇"),
]
TIME_BEFORE = [
    ("TM_flood", "TM_bell_sunk"),
    ("TM_bell_sunk", "TM_recast"),
    ("TM_recast", "TM_yearly"),
    ("TM_yearly", "TM_zhou_dies"),
    ("TM_zhou_dies", "TM_burn"),
    ("TM_audit", "TM_burn"),
    ("TM_burn", "TM_first_strike"),
    ("TM_first_strike", "TM_arrival"),
]

# (id, entity, attr, time, value, statement, spoiler_terms)
# value 契约要求必填，设计文档未列：取陈述的简短取值。
FACTS = [
    (
        "FC_sluice_signal",
        "sluice",
        "opened_on",
        "flood",
        "第十三响为号",
        "庚子那夜，士绅以第十三响为号开东闸，水进了下埠",
        ["开闸的号", "以钟为号"],
    ),
    (
        "FC_zhou_rang",
        "zhou_shen",
        "role_in_flood",
        "flood",
        "周慎之敲钟",
        "那一响是学徒周慎之敲的",
        ["是他敲的"],
    ),
    (
        "FC_drowned_count",
        "drowned",
        "count",
        "flood",
        "三十九口",
        "下埠淹死三十九口",
        ["三十九口", "三十九个名字"],
    ),
    (
        "FC_drowned_unregistered",
        "drowned",
        "registered",
        None,
        "不入户籍",
        "船户不入户籍正册，死了也没有一条记录",
        [],
    ),
    (
        "FC_bell_sunk",
        "old_bell",
        "location",
        "bell_sunk",
        "下埠河底",
        "旧钟沉在下埠河底",
        ["旧钟沉", "沉在下埠"],
    ),
    (
        "FC_bell_recast",
        "new_bell",
        "cast_year",
        "recast",
        "宣统元年",
        "钟楼的钟是宣统元年重铸的",
        [],
    ),
    (
        "FC_names_in_bell",
        "old_bell",
        "inscription",
        "bell_sunk",
        "三十九个名字",
        "旧钟内壁刻着三十九个名字",
        ["钟里刻着"],
    ),
    (
        "FC_appendix_living",
        "appendix",
        "status_listed",
        "yearly",
        "现存",
        "老周每年腊月把三十九口以“现存”抄进附册",
        ["附册", "抄作现存"],
    ),
    (
        "FC_appendix_burned",
        "appendix",
        "fate",
        "burn",
        "被烧",
        "霜降夜周砚把附册当空户烧了",
        ["烧了附册"],
    ),
    (
        "FC_audit_cause",
        "county_order",
        "consequence",
        "audit",
        "应付清查",
        "烧附册是为了应付县里的清查空户令",
        ["为了清查空户"],
    ),
    (
        "FC_strike_source",
        "old_bell",
        "strikes",
        "first_strike",
        "河底的钟",
        "第十三响不是钟楼敲的，是河底那口钟",
        ["从河底", "不是这口钟"],
    ),
    (
        "FC_strike_count",
        "town",
        "thirteenth_count",
        "arrival",
        "三十六夜",
        "到你来时第十三响已响三十六夜",
        ["三十六道", "三十六夜"],
    ),
    (
        "FC_vanished_count",
        "register",
        "missing",
        "arrival",
        "少三十六名",
        "正册比副本少三十六名，每夜少末行一名",
        ["少了三十六"],
    ),
    (
        "FC_only_registered",
        "register",
        "scope",
        None,
        "只限在册者",
        "被取走的只限正册上的人；不在册的人记得",
        ["不在册的记得"],
    ),
    (
        "FC_taken_to_quay",
        "lower_quay",
        "holds",
        None,
        "被取走者在下埠",
        "被取走的人到了下埠，补进死者的数",
        ["到了下埠"],
    ),
    (
        "FC_next_names",
        "register",
        "last_lines",
        "arrival",
        "王小满、陈家新妇、周砚",
        "正册末三行依次是王小满、陈家新妇、周砚",
        ["周砚是最后一行"],
    ),
    (
        "FC_settle_condition",
        "drowned",
        "settles_when",
        None,
        "以现存之名在册",
        "三十九口以现存之名在册，第十三响就无名可取",
        [],
    ),
]

LAWS = [
    (
        "LW_name_debt",
        "不在任何册上的死者，每个子夜借第十三响从正册末行取走一个活人，直到取够自己的数目；"
        "被取走的人从册上、从在册者的记忆里一起退去",
        "每夜一人",
        "让死者在册上“在”：以现存登记，第十三响就无名可取",
    ),
    (
        "LW_outside_remember",
        "不在册的人不随之遗忘；外来者在镇上待得越久、越多去数那第十三响，也会慢慢随众",
        "失数（代价变量）",
        "去问册外的人",
    ),
    (
        "LW_settlement",
        "取够的那一夜账就平了：在册者的记忆就此定稿，再没人知道少过谁，见证者也一样",
        "时钟耗尽即失败",
        "赶在第三夜之前",
    ),
]

TWISTS = [
    (
        "TW_signal",
        "第十三响原本是开闸的号令，现在只是那一响还在",
        ["FC_strike_source", "FC_sluice_signal"],
    ),
    (
        "TW_ghost_households",
        "附册里的“空户”不是吃空额的假户，是老周替死人留的位置",
        ["FC_appendix_living", "FC_appendix_burned"],
    ),
    (
        "TW_your_office",
        "这一切由你所在县署的清查空户令开始；你来复核的，正是自己衙门造成的缺口",
        ["FC_audit_cause"],
    ),
    ("TW_last_name", "第三十九个名字是周砚，烧附册的人自己排在最后", ["FC_next_names"]),
]


def build_truth() -> dict:
    return {
        "entities": [{"id": i, "name": n, "aliases": [], "anchors": a} for i, n, a in ENTITIES],
        "timeline": {
            "points": [{"id": i, "label": lb} for i, lb in TIME_POINTS],
            "before": [list(p) for p in TIME_BEFORE],
        },
        "facts": [
            {
                "id": fid,
                "entity": f"EN_{ent}",
                "attr": attr,
                "value": val,
                "time": f"TM_{tm}" if tm else None,
                "statement": stmt,
                "spoiler_terms": list(sp),
            }
            for fid, ent, attr, tm, val, stmt, sp in FACTS
        ],
        "laws": [{"id": i, "statement": s, "cost": c, "exploit_hint": h} for i, s, c, h in LAWS],
        "agenda": "下埠的死者要在册上有一个位置；他们不在乎是谁让出来的。",
        "twists": [{"id": i, "statement": s, "reinterprets": r} for i, s, r in TWISTS],
    }


# ------------------------------------------------------------------ 状态变量

KNOWLEDGE = [
    ("KN_tally", ["FC_strike_count", "FC_vanished_count"], "第十三响的次数与册上缺的数目"),
    (
        "KN_drowned",
        ["FC_drowned_count", "FC_drowned_unregistered"],
        "下埠淹死的三十九口与他们不在册",
    ),
    ("KN_bound", ["FC_only_registered"], "被取走的只限在册者"),
    ("KN_appendix", ["FC_appendix_living", "FC_appendix_burned"], "老周的附册：现存之名与被烧"),
    ("KN_strike_river", ["FC_strike_source"], "第十三响来自河上"),
    ("KN_bell_sunk", ["FC_bell_sunk", "FC_bell_recast"], "旧钟沉在下埠，钟楼的是重铸的"),
    ("KN_signal", ["FC_sluice_signal", "FC_zhou_rang"], "第十三响原是开闸的号令"),
    ("KN_where", ["FC_taken_to_quay"], "被取走的人去了下埠"),
]

FLAGS = [
    ("FL_cp_river", "中段抉择（往哪里撑船）已作出"),
    ("FL_cp_ledger", "终局抉择（副本末页写什么）已作出"),
    ("FL_boat", "阿根答应撑船"),
    ("FL_bell_open", "钟口淤泥已清开"),
]


def _tiers(names: list[str]) -> list[dict]:
    return [{"index": i, "name": n} for i, n in enumerate(names)]


def build_qualities() -> dict:
    return {
        "knowledge": [{"id": i, "fact_refs": f, "note": n} for i, f, n in KNOWLEDGE],
        "progress": [
            {
                "id": "PG_answer",
                "min": 0,
                "max": 4,
                "initial": 0,
                "note": "终局所选候选：现存1 已故2 补回3 自己4",
            }
        ],
        "items": [],
        "flags": [{"id": i, "reversible": False, "initial": False, "note": n} for i, n in FLAGS],
        "tiered": [
            {
                "id": "CS_lost",
                "kind": "cost",
                "tiers": _tiers(["清楚", "恍惚", "失数", "随众"]),
                "initial": 0,
                "cross_events": [
                    {"tier": 1, "direction": "up", "event": "EV_lost_1"},
                    {"tier": 2, "direction": "up", "event": "EV_lost_2"},
                    {"tier": 3, "direction": "up", "event": "EV_lost_3"},
                ],
                "note": "失数：对数目的把握逐渐随众",
            },
            {
                "id": "DP_wary",
                "kind": "disposition",
                "tiers": _tiers(["客气", "提防", "闭门"]),
                "initial": 0,
                "cross_events": [
                    {"tier": 1, "direction": "up", "event": "EV_wary_1"},
                    {"tier": 2, "direction": "up", "event": "EV_wary_2"},
                    {"tier": 0, "direction": "down", "event": "EV_wary_0d"},
                    {"tier": 1, "direction": "down", "event": "EV_wary_1d"},
                ],
                "note": "镇民对你的戒心",
            },
        ],
    }


# ------------------------------------------------------------------ 场景

TOWN, RIVER = "AT_town", "AT_river"


def sc_bridge() -> dict:
    s = "bridge"
    return scene(
        "SC_bridge",
        "normal",
        TOWN,
        "石桥",
        [
            action(
                s,
                "watch",
                "在桥头看人来往",
                "馄饨摊多摆了一副碗筷，摊主说不出为什么（只写文本，不授予知识）",
            ),
            action(
                s,
                "ask_vendor",
                "问摊主那副碗",
                "摊主只给了一套整齐的说辞",
                disp=("up", "light"),
            ),
            action(s, "to_registry", "去户房", "去户房", eff=[move("SC_registry")]),
            action(s, "to_belltower", "去钟楼", "去钟楼", eff=[move("SC_belltower")]),
            action(s, "to_dock", "去码头", "去码头", eff=[move("SC_dock")]),
            action(s, "to_shrine", "去祠堂", "去祠堂", eff=[move("SC_shrine")]),
            action(s, "to_pharmacy", "去济生堂", "去济生堂", eff=[move("SC_pharmacy")]),
            action(
                s,
                "sign",
                "在复核表上签字",
                "在复核表上签下“户口无误”，没有钟声",
                vis=tier("CS_lost", "ge", 3),
                eff=[end("ED_fail_reconciled")],
            ),
            action(s, "notice", "读桥头告示", "告示写着“现有一千二百零七口”", display=True),
        ],
    )


def sc_registry() -> dict:
    s = "registry"
    return scene(
        "SC_registry",
        "normal",
        TOWN,
        "户房",
        [
            action(
                s,
                "compare",
                "拿副本对正册",
                "副本上的名字在正册里没有刮痕、没有空行，户号自己接上了",
                eff=[grant("KN_tally")],
                cost="light",
            ),
            action(
                s, "guestbook", "翻流寓簿", "流寓簿一页没少；少的只是正册", eff=[grant("KN_bound")]
            ),
            action(
                s,
                "lastpage",
                "看正册最后一页",
                "正册末行依次是王小满、陈家新妇、周砚（按时钟变体，不授予知识）",
            ),
            action(
                s,
                "ashes",
                "扒火盆里的纸灰",
                "残页：附册·下埠……现存……，数目烧掉了",
                chk=("RQ_finesse", "low", ["success", "failure"]),
                outs={"success": {"eff": [grant("KN_appendix")]}},
            ),
            action(
                s,
                "press_zhou",
                "追问周砚",
                "周砚承认烧附册是为了应付清查空户令",
                en=tier("DP_wary", "lt", 2),
                chk=("RQ_persuasion", "mid", ["success", "failure", "partial"]),
                outs={
                    "success": {
                        "eff": [grant("KN_appendix")],
                        "disp": ("up", "light"),
                    },
                    "failure": {"disp": ("up", "mid")},
                    "partial": {"disp": ("up", "light")},
                },
            ),
            action(
                s,
                "copy_help",
                "帮周砚誊一页册子",
                "帮周砚誊册，他的戒备松了一点",
                disp=("down", "light"),
            ),
            action(s, "county_order", "翻自己带来的公文", "县里的清查空户令", display=True),
            action(s, "back", "回石桥", "回石桥", eff=[move("SC_bridge")]),
        ],
    )


def sc_belltower() -> dict:
    s = "belltower"
    return scene(
        "SC_belltower",
        "normal",
        TOWN,
        "钟楼",
        [
            action(
                s,
                "beam",
                "看梁上的刻痕",
                "梁上三十六道刻痕，每夜一道，打霜降起",
                eff=[grant("KN_tally")],
            ),
            action(
                s,
                "ask_ringer",
                "问老魏子夜敲几下",
                "老魏：十二下，那一下不是这口钟",
                en=tier("DP_wary", "lt", 2),
                eff=[grant("KN_strike_river")],
            ),
            action(
                s,
                "inscription",
                "擦开钟上的铭文",
                "宣统元年重铸；旧钟庚子后沉了",
                chk=("RQ_perception", "low", ["success", "failure"]),
                outs={"success": {"eff": [grant("KN_bell_sunk")]}},
            ),
            action(
                s,
                "ring",
                "自己拉一下钟绳",
                "音色和那第十三下不同",
                eff=[grant("KN_strike_river")],
                cost="mid",
                disp=("up", "mid"),
            ),
            action(s, "drink", "陪老魏喝两口", "陪老魏喝酒，他话多了一点", disp=("down", "mid")),
            action(s, "back", "回石桥", "回石桥", eff=[move("SC_bridge")]),
        ],
    )


def sc_shrine() -> dict:
    s = "shrine"
    return scene(
        "SC_shrine",
        "normal",
        TOWN,
        "祠堂",
        [
            action(s, "stele", "读庚子水碑", "碑文：赖东闸之力，上镇无一伤亡", display=True),
            action(
                s,
                "backroom",
                "推开后屋",
                "三十九块无字牌位，每块底下刻一条小船",
                chk=("RQ_stealth", "low", ["success", "failure", "partial"]),
                outs={
                    "success": {"eff": [grant("KN_drowned")]},
                    "failure": {"disp": ("up", "mid")},
                    "partial": {"eff": [grant("KN_drowned")], "disp": ("up", "light")},
                },
            ),
            action(
                s,
                "accounts",
                "翻祠堂公账",
                "庚子八月廿三钟夫加敲一响；次年春雇船沉旧钟于下埠",
                eff=[grant("KN_bell_sunk"), grant("KN_signal")],
            ),
            action(
                s,
                "elder",
                "问守祠的周四爷",
                "只得到一致的说辞：下埠从来没住过人",
                chk=("RQ_persuasion", "mid", ["success", "failure"]),
                outs={"success": {"disp": ("down", "light")}, "failure": {"disp": ("up", "light")}},
            ),
            action(s, "incense", "给牌位上香", "上香，守祠人神色缓和", disp=("down", "light")),
            action(s, "back", "回石桥", "回石桥", eff=[move("SC_bridge")]),
        ],
    )


def sc_pharmacy() -> dict:
    s = "pharmacy"
    return scene(
        "SC_pharmacy",
        "normal",
        TOWN,
        "济生堂",
        [
            action(
                s,
                "ledger",
                "翻赊账",
                "老魏三十六帖安神药，一夜一帖，从霜降起",
                eff=[grant("KN_tally")],
                disp=("up", "light"),
            ),
            action(
                s,
                "apprentice",
                "和阿七说话",
                "阿七：王家的满月酒怎么不摆了？全镇只有他问",
                eff=[grant("KN_bound")],
            ),
            action(
                s,
                "keeper",
                "问掌柜老周临终的事",
                "老周每年腊月来借灯油，说要把“现存”的抄一遍",
                en=tier("DP_wary", "lt", 2),
                chk=("RQ_persuasion", "low", ["success", "failure"]),
                outs={"success": {"eff": [grant("KN_appendix")]}},
            ),
            action(s, "grind", "帮着碾药", "帮着碾药，掌柜的戒备松了一点", disp=("down", "light")),
            action(s, "back", "回石桥", "回石桥", eff=[move("SC_bridge")]),
        ],
    )


def sc_dock() -> dict:
    s = "dock"
    cp_vis = all_(flag("FL_cp_river", False), flag("FL_boat", True), clock_ge(2))
    return scene(
        "SC_dock",
        "normal",
        TOWN,
        "码头",
        [
            action(
                s,
                "waterline",
                "看石阶上的水痕",
                "水痕每夜退一指，新痕都在子夜之后",
                eff=[grant("KN_strike_river")],
            ),
            action(
                s,
                "agen_flood",
                "问阿根庚子年的事",
                "阿根的奶奶数过，三十九口；老钟是他爷爷撑船沉下去的",
                chk=("RQ_persuasion", "low", ["success", "failure"]),
                outs={"success": {"eff": [grant("KN_drowned"), grant("KN_bell_sunk")]}},
            ),
            action(
                s,
                "agen_vanished",
                "问阿根认不认得不见的人",
                "他一个个叫得出名字：你们册上的人，我们记得",
                eff=[grant("KN_bound")],
            ),
            action(
                s,
                "hire",
                "央求阿根撑船",
                "阿根答应撑船",
                vis=flag("FL_boat", False),
                chk=("RQ_persuasion", "mid", ["success", "failure"]),
                outs={"success": {"eff": [setflag("FL_boat")]}},
            ),
            action(
                s,
                "say_number",
                "对阿根说出那个数",
                "说出那个数，阿根点头答应撑船",
                vis=flag("FL_boat", False),
                en=has("KN_drowned"),
                eff=[setflag("FL_boat")],
            ),
            action(
                s,
                "cp_bend",
                "钟楼底下的河湾",
                "先在河湾空等了一程，阿根才改道把你放在东闸",
                vis=cp_vis,
                eff=[setflag("FL_cp_river"), move("SC_sluice")],
                cost="mid",
            ),
            action(
                s,
                "cp_quay",
                "下埠的旧河道",
                "船进下埠的旧河道，停在旧街口",
                vis=cp_vis,
                eff=[setflag("FL_cp_river"), move("SC_oldquay")],
            ),
            action(
                s,
                "cp_sluice",
                "东闸",
                "船靠东闸",
                vis=cp_vis,
                eff=[setflag("FL_cp_river"), move("SC_sluice")],
                cost="light",
            ),
            action(
                s,
                "leave",
                "搭末班船回县城",
                "搭末班船离开，报告写“户口数有出入，原因待查”",
                vis=clock_ge(5),
                eff=[end("ED_survive_boat")],
            ),
            action(s, "back", "回石桥", "回石桥", eff=[move("SC_bridge")]),
        ],
    )


def sc_midnight() -> dict:
    s = "midnight"
    return scene(
        "SC_midnight",
        "interrupt",
        TOWN,
        "子夜",
        [
            action(
                s,
                "count",
                "数钟声",
                "第十三下从低处来，从河上",
                eff=[grant("KN_strike_river"), exit_int()],
                cost="mid",
            ),
            action(
                s,
                "window",
                "推窗看",
                "户房的灯亮着，周砚守着册子看末行一点点淡下去",
                chk=("RQ_perception", "mid", ["success", "failure"]),
                outs={
                    "success": {"eff": [exit_int()]},
                    "failure": {"eff": [exit_int()]},
                },
            ),
            action(s, "cover", "捂住耳朵等它过去", "捂住耳朵，等那一响过去", eff=[exit_int()]),
        ],
    )


def sc_sluice() -> dict:
    s = "sluice"
    return scene(
        "SC_sluice",
        "normal",
        RIVER,
        "东闸",
        [
            action(
                s,
                "gearhouse",
                "读闸房墙上的记事",
                "墙上记着：下埠船户三十九口，未报",
                eff=[grant("KN_drowned")],
            ),
            action(
                s,
                "agen_gate",
                "问阿根这道闸",
                "阿根：奶奶说钟敲到十三，闸就开了",
                eff=[grant("KN_signal")],
            ),
            action(
                s,
                "wheel",
                "扳那只绞盘",
                "绞盘沉得像压着整条河",
                chk=("RQ_physique", "mid", ["success", "failure"]),
                outs={
                    "success": {"eff": [grant("KN_signal")], "cost": "mid"},
                    "failure": {"cost": "mid"},
                },
            ),
            action(
                s,
                "downstream",
                "沿旧河床走到下埠",
                "沿旧河床往下走，到了下埠",
                t=2,
                eff=[move("SC_oldquay")],
            ),
            action(
                s,
                "shore",
                "拉着船绳回岸赶班船",
                "拉着船绳回岸，赶上末班船",
                vis=clock_ge(5),
                eff=[end("ED_survive_boat")],
            ),
        ],
    )


def sc_oldquay() -> dict:
    s = "oldquay"
    return scene(
        "SC_oldquay",
        "normal",
        RIVER,
        "下埠旧街",
        [
            action(
                s,
                "doors",
                "数街两边的门",
                "三十九扇门，门牌都在，没有一块写着户主",
                eff=[grant("KN_drowned")],
            ),
            action(
                s,
                "house",
                "进门牌最小的那间",
                "王小满的银锁挂在门后，绳子是新的",
                eff=[grant("KN_where")],
            ),
            action(
                s,
                "call",
                "喊一声王小满",
                "喊出名字，水声里有东西应了一下",
                once=True,
                chk=("RQ_will", "high", ["success", "failure"]),
                outs={
                    "success": {"eff": [grant("KN_where")], "cost": "heavy"},
                    "failure": {"cost": "heavy"},
                },
            ),
            action(
                s,
                "to_bellpit",
                "往水声低的地方走",
                "往水声低的地方走，找到沉钟",
                eff=[move("SC_bellpit")],
            ),
            action(
                s,
                "shore",
                "回岸赶班船",
                "回岸赶上末班船",
                vis=clock_ge(5),
                eff=[end("ED_survive_boat")],
            ),
        ],
    )


def sc_bellpit() -> dict:
    s = "bellpit"
    cp_vis = all_(flag("FL_cp_ledger", False), flag("FL_bell_open", True))

    def cp(name: str, label: str, seed: str, n: int, ed: str) -> dict:
        return action(s, name, label, seed, vis=cp_vis, eff=[setprog("PG_answer", n), end(ed)])

    return scene(
        "SC_bellpit",
        "normal",
        RIVER,
        "沉钟",
        [
            action(
                s,
                "clear",
                "清开钟口的淤泥",
                "清开淤泥，钟的内壁刻满了字",
                once=True,
                eff=[setflag("FL_bell_open")],
                cost="heavy",
            ),
            action(
                s,
                "read",
                "借灯读内壁",
                "名字底下一行小字：光绪二十七年起，岁岁腊月，现存。慎之",
                vis=flag("FL_bell_open", True),
                eff=[grant("KN_appendix")],
            ),
            cp(
                "cp_dead",
                "把钟里的名字逐户写上，注“已故”",
                "销籍等于再关一次门，剩下几响一口气敲完",
                2,
                "ED_fail_reconciled",
            ),
            cp(
                "cp_vanished",
                "把霜降后不见的名字一个个补回去",
                "补一个，墨迹退一个，最后退到你自己",
                3,
                "ED_fail_taken",
            ),
            cp(
                "cp_living",
                "把钟里的名字逐户写上，注“现存”",
                "按户写下名字，每行注现存，盖骑缝印",
                1,
                "ED_true_settled",
            ),
            cp("cp_self", "在末行写上你自己的名字", "钟收下了你，第十三响照旧", 4, "ED_fail_taken"),
            action(s, "wait", "守着钟", "守着钟，水声一圈圈荡开"),
            action(
                s,
                "shore",
                "回岸赶班船",
                "回岸赶上末班船",
                vis=clock_ge(5),
                eff=[end("ED_survive_boat")],
            ),
        ],
    )


# ------------------------------------------------------------------ 事件 / 结局 / 叠加


def build_events() -> list[dict]:
    return [
        event("EV_tick_dusk1", "tick", "第一日黄昏：各家关门前在门口数人，数完说“齐了”"),
        event(
            "EV_tick_night1",
            "tick",
            "第一夜子时：钟楼开始敲，第十三下从低处来",
            eff=[enter_int("SC_midnight")],
        ),
        event("EV_tick_day2", "tick", "第二日：王家门口晾的小衣裳收了，没人记得收给谁"),
        event(
            "EV_tick_night2",
            "tick",
            "第二夜子时：钟声再起，第十三下从低处来",
            eff=[enter_int("SC_midnight")],
        ),
        event("EV_tick_dusk3", "tick", "第三日黄昏：末班船靠岸，下埠的水退到屋脊", omen=True),
        event(
            "EV_tick_night3",
            "tick",
            "第三夜子时：第十三响之后，你数到十二",
            eff=[end("ED_fail_reconciled")],
            omen=True,
        ),
        event("EV_lost_1", "tier_cross", "你发现自己在笔记本上写的是镇上的数目"),
        event("EV_lost_2", "tier_cross", "回想昨夜的钟声，你记得的是十二下，翻了笔记才知道是十三"),
        event("EV_lost_3", "tier_cross", "复核表已经用你的笔迹填好，只差签名"),
        event("EV_wary_1", "tier_cross", "街上的人对你笑得很齐"),
        event("EV_wary_2", "tier_cross", "镇公所和药铺对你落了门闩"),
        event("EV_wary_0d", "tier_cross", "有人往你手里塞了一只烤山芋，没说话"),
        event("EV_wary_1d", "tier_cross", "药铺的侧门又开了"),
        event(
            "EV_countdown",
            "conditional",
            "你在副本背面写下两个数，一个在上，一个在下",
            when=all_(has("KN_tally"), has("KN_drowned")),
            mode="once",
        ),
        # EV_registry__last_line 已移除：它的 fired 位使状态数从 72.8 万升到 90.5 万；
        # 改由 lastpage 结果文本与 SC_registry 重访文本按 clock_cmp 变体表达。
    ]


def build_endings() -> list[dict]:
    def ed(i: str, t: str, label: str) -> dict:
        return {"id": i, "type": t, "text": vl(f"{PH}{label}")}

    return [
        ed("ED_true_settled", "true_end", "三十九口以现存之名在册，钟楼只敲十二下。"),
        ed("ED_survive_boat", "survive", "你搭末班船离开。"),
        ed("ED_fail_reconciled", "fail", "你在复核表上签了“户口无误”。"),
        ed("ED_fail_taken", "fail", "副本末页你的名字淡了下去。"),
    ]


def build_overlays() -> list[dict]:
    def ov(i: str, sc: str, when: dict, label: str) -> dict:
        return {"id": i, "scene": sc, "when": when, "order": 10, "text": f"{PH}{label}"}

    return [
        ov("OV_bridge__bowls", "SC_bridge", has("KN_where"), "馄饨摊那副多出来的碗。"),
        ov(
            "OV_belltower__gap",
            "SC_belltower",
            all_(has("KN_tally"), has("KN_drowned")),
            "梁上最后一道刻痕后面，还空着三道的位置。",
        ),
        ov("OV_registry__brazier", "SC_registry", has("KN_appendix"), "火盆里烧的是什么。"),
        ov("OV_dock__fog", "SC_dock", has("KN_bell_sunk"), "下埠方向的雾底下有东西。"),
    ]


# ------------------------------------------------------------------ 调查原型数据


def build_archetype() -> dict:
    return {
        "archetype": "investigation",
        "conclusions": [
            {
                "id": "CN_source",
                "statement": "第十三响来自下埠河底的旧钟",
                "fact_refs": ["FC_strike_source", "FC_bell_sunk"],
                "support_sets": [["KN_strike_river", "KN_bell_sunk"]],
            },
            {
                "id": "CN_count",
                "statement": "第十三响在给下埠的死者计数：已响三十六，死者三十九，还差三夜",
                "fact_refs": ["FC_strike_count", "FC_vanished_count", "FC_drowned_count"],
                "support_sets": [["KN_tally", "KN_drowned"]],
            },
            {
                "id": "CN_debt",
                "statement": "死者不在任何册上，所以每夜从正册取一个活人补位",
                "fact_refs": ["FC_drowned_unregistered", "FC_only_registered"],
                "support_sets": [["CN_count", "KN_bound"]],
            },
            {
                "id": "CN_settle",
                "statement": "把三十九口以“现存”登入县册，第十三响就无名可取",
                "fact_refs": ["FC_appendix_living", "FC_settle_condition"],
                "support_sets": [["CN_debt", "KN_appendix"]],
            },
        ],
        "choice_points": [
            {
                "id": "CP_river",
                "scene": "SC_dock",
                "stage": "mid",
                "infer_from": ["CN_source"],
                "consume_flag": "FL_cp_river",
                "candidates": [
                    {"action": "AC_dock__cp_bend", "value": "钟楼底下的河湾", "is_correct": False},
                    {"action": "AC_dock__cp_quay", "value": "下埠的旧河道", "is_correct": True},
                    {"action": "AC_dock__cp_sluice", "value": "东闸", "is_correct": False},
                ],
            },
            {
                "id": "CP_ledger",
                "scene": "SC_bellpit",
                "stage": "final",
                "infer_from": ["CN_settle"],
                "consume_flag": "FL_cp_ledger",
                "candidates": [
                    {
                        "action": "AC_bellpit__cp_dead",
                        "value": "把钟里的名字逐户写上，注“已故”",
                        "is_correct": False,
                    },
                    {
                        "action": "AC_bellpit__cp_vanished",
                        "value": "把霜降后不见的名字一个个补回去",
                        "is_correct": False,
                    },
                    {
                        "action": "AC_bellpit__cp_living",
                        "value": "把钟里的名字逐户写上，注“现存”",
                        "is_correct": True,
                    },
                    {
                        "action": "AC_bellpit__cp_self",
                        "value": "在末行写上你自己的名字",
                        "is_correct": False,
                    },
                ],
            },
        ],
    }


# ------------------------------------------------------------------ 组装


def build() -> dict:
    return {
        "meta": {
            "id": "handwritten_chenzhong",
            "title": "沉钟镇",
            "schema_version": "1.0",
            "seed": 1948,
            "archetype": "investigation",
            "genre_shell": "民国末年江南水乡·户籍怪谈",
            "scale": "small",
            "style_profile": "冷峻白描，诡秘，克制",
        },
        "truth": build_truth(),
        "qualities": build_qualities(),
        "time": {"ticks": 6, "steps_per_tick": 4},
        "clock": {
            "ticks": [
                {"tick": 1, "events": ["EV_tick_dusk1"]},
                {"tick": 2, "events": ["EV_tick_night1"]},
                {"tick": 3, "events": ["EV_tick_day2"]},
                {"tick": 4, "events": ["EV_tick_night2"]},
                {"tick": 5, "events": ["EV_tick_dusk3"]},
                {"tick": 6, "events": ["EV_tick_night3"]},
            ]
        },
        "structure": {
            "start_scene": "SC_bridge",
            "acts": [
                {
                    "id": TOWN,
                    "order": 0,
                    "interface_vars": ["FL_boat", "FL_cp_river", "CS_lost", "DP_wary"]
                    + [k[0] for k in KNOWLEDGE],
                },
                {"id": RIVER, "order": 1, "interface_vars": []},
            ],
            "progress_spines": [],
            "archetype_data": build_archetype(),
        },
        "scenes": [
            sc_bridge(),
            sc_registry(),
            sc_belltower(),
            sc_shrine(),
            sc_pharmacy(),
            sc_dock(),
            sc_midnight(),
            sc_sluice(),
            sc_oldquay(),
            sc_bellpit(),
        ],
        "events": build_events(),
        "endings": build_endings(),
        "overlays": build_overlays(),
    }


# ------------------------------------------------------------------ 自检


def _collect_refs(obj: Any, found: set[str]) -> None:
    """收集 dict 中所有形如 PREFIX_xxx 的 ID 引用（用于存在性检查）。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in (
                "k",
                "var",
                "scene",
                "event",
                "ending",
                "action",
                "consume_flag",
            ) and isinstance(v, str):
                found.add(v)
            _collect_refs(v, found)
    elif isinstance(obj, list):
        for v in obj:
            _collect_refs(v, found)


def self_check(sc: Scenario) -> None:
    warns: list[str] = []
    actions = [(s, a) for s in sc.scenes for a in s.actions]
    n_act = len(actions)
    n_once = sum(
        1
        for _, a in actions
        if a.repeat.value == "once"
        and any(b.effects or b.cost_tags or b.disposition_tags for _, b in a.outcomes)
    )
    n_irrev = sum(1 for f in sc.qualities.flags if not f.reversible)
    n_kn = len(sc.qualities.knowledge)
    n_display = sum(1 for _, a in actions if a.time_cost == 0)
    ratio = n_display / n_act if n_act else 0.0
    print(f"actions={n_act} (expect 65)")
    print(f"effectful_once={n_once} (expect 2)")
    print(f"irreversible_flags={n_irrev} (expect 4)")
    print(f"knowledge={n_kn} (expect 8)")
    print(f"display={n_display} ratio={ratio:.3f}")
    if n_act != 65:
        warns.append(f"行为数 {n_act} != 65")
    if n_once != 2:
        warns.append(f"有效果 once 数 {n_once} != 2")
    if n_irrev != 4:
        warns.append(f"不可逆 flag 数 {n_irrev} != 4")
    if n_kn != 8:
        warns.append(f"知识数 {n_kn} != 8")
    if ratio > 0.10:
        warns.append(f"纯展示占比 {ratio:.3f} > 0.10")

    for s in sc.scenes:
        if s.kind.value == "normal":
            ok = any(
                a.visible_when.op == "true"
                and a.enabled_when is None
                and a.repeat.value == "repeatable"
                and a.time_cost >= 1
                and not any(e.type == "enter_interrupt" for _, b in a.outcomes for e in b.effects)
                for a in s.actions
            )
            if not ok:
                warns.append(f"{s.id} 没有恒可用行为")
        else:
            for a in s.actions:
                for o, b in a.outcomes:
                    if not b.effects or b.effects[-1].type != "exit_interrupt":
                        warns.append(f"{a.id}/{o.value} 未以 exit_interrupt 结尾")

    # ID 唯一
    ids: list[str] = [a.id for _, a in actions]
    ids += [s.id for s in sc.scenes] + [e.id for e in sc.events] + [e.id for e in sc.endings]
    ids += [o.id for o in sc.overlays] + [k.id for k in sc.qualities.knowledge]
    ids += [f.id for f in sc.qualities.flags] + [t.id for t in sc.qualities.tiered]
    ids += [p.id for p in sc.qualities.progress] + [f.id for f in sc.truth.facts]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        warns.append(f"ID 重复：{sorted(dup)}")

    # 引用存在性
    defined = (
        set(ids) | {e.id for e in sc.truth.entities} | {p.id for p in sc.truth.timeline.points}
    )
    defined |= {a.id for a in sc.structure.acts}
    refs: set[str] = set()
    _collect_refs(json.loads(sc.model_dump_json(by_alias=True)), refs)
    missing = sorted(
        r
        for r in refs
        if r not in defined
        and r[:3] in {"KN_", "FL_", "SC_", "ED_", "EV_", "AC_", "PG_", "CS_", "DP_"}
    )
    if missing:
        warns.append(f"引用了不存在的 ID：{missing}")
    for w in warns:
        print(f"WARNING: {w}", file=sys.stderr)
    print("self_check: " + ("OK" if not warns else f"{len(warns)} warning(s)"))


def apply_texts(data: dict) -> None:
    """用 texts.py 的成品文本替换占位文本。只改文本字段，不碰条件与效果。"""
    import texts as T

    used: set[str] = set()

    def put(key: str, current: list[dict]) -> list[dict]:
        if key in T.TEXTS:
            used.add(key)
            return T.variants(T.TEXTS[key])
        return current

    for s in data["scenes"]:
        for k in ("first_visit", "revisit"):
            s["text"][k] = put(f"{s['id']}/{k}", s["text"][k])
        for a in s["actions"]:
            a["label"] = put(f"{a['id']}/label", a["label"])
            for o, b in a["outcomes"]:
                b["text"] = put(f"{a['id']}/{o}", b["text"])
    for e in data["events"]:
        e["text"] = put(e["id"], e["text"])
    for e in data["endings"]:
        e["text"] = put(e["id"], e["text"])
    for ov in data["overlays"]:
        if ov["id"] in T.OVERLAY_TEXT:
            used.add(ov["id"])
            ov["text"] = T.OVERLAY_TEXT[ov["id"]]
    data["overlays"].extend(T.EXTRA_OVERLAYS)
    unused = sorted(set(T.TEXTS) | set(T.OVERLAY_TEXT) - used)
    unused = [k for k in unused if k not in used]
    if unused:
        print(f"WARNING: texts.py 中未使用的键: {unused}", file=sys.stderr)
    left = json.dumps(data, ensure_ascii=False).count(PH)
    print(f"texts applied: {len(used)} slots; placeholders left: {left}")


def main() -> None:
    data = build()
    apply_texts(data)
    sc = Scenario.model_validate(data)
    text = json.dumps(sc.model_dump(mode="json", by_alias=True), ensure_ascii=False, indent=1)
    OUT.write_text(text + "\n", encoding="utf-8")
    sc2 = Scenario.model_validate_json(OUT.read_text(encoding="utf-8"))
    print(f"wrote {OUT} ({len(text)} chars); validated")
    self_check(sc2)
    write_frozen(sc2)


def write_frozen(sc: Scenario) -> None:
    """冻结并写出 scenario.frozen.json，再用 load_frozen 回读核对哈希。"""
    prov = Provenance(
        layer_hashes=[("source", "handwritten")],
        prompt_versions=[],
        model_ids=[("source", "handwritten")],
        created_at=CREATED_AT,
    )
    fz = freeze(sc, prov)
    text = json.dumps(fz.model_dump(mode="json", by_alias=True), ensure_ascii=False, indent=1)
    FROZEN.write_text(text + "\n", encoding="utf-8")
    back = load_frozen(FROZEN.read_text(encoding="utf-8"))
    assert back.sha256 == fz.sha256 and back.scenario == sc
    print(f"wrote {FROZEN}; sha256={fz.sha256}; load_frozen ok")


if __name__ == "__main__":
    main()
