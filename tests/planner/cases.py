"""以独立结构决定复原 RFC §8.1 的故障，手写正文、正式阈值与 M1 转移均不变。"""

import json
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from aimud.contracts import issues as c
from aimud.contracts.config import (
    ACTS_TEST_SCALE,
    SMALL_SCALE,
    MetricsConfig,
    ScaleConfig,
    release_metrics_config,
)
from aimud.contracts.enums import Difficulty, ScaleTier
from aimud.contracts.meta import RULES_VERSION, Catalog
from aimud.contracts.patch import PatchSet
from aimud.contracts.pipeline import StructuralScenario, strip_texts
from aimud.contracts.scenario import Scenario

ROOT = Path(__file__).resolve().parents[2] / "fixtures"
TECH = MetricsConfig(tier="acts_test", thresholds=(), technical=True)
CAT = Catalog.model_validate_json((ROOT / "acts/catalog.json").read_bytes())


@dataclass(frozen=True)
class Case:
    source: StructuralScenario
    code: str
    owner: str
    patch: PatchSet
    scale: ScaleConfig
    metrics: MetricsConfig | None


def _action(d, aid):
    return next(a for s in d["scenes"] for a in s["actions"] if a["id"] == aid)


def _event(d, eid):
    return next(e for e in d["events"] if e["id"] == eid)


def _effects(d, aid):
    return _action(d, aid)["outcomes"][0][1]["effects"]


def _set(key, field, value):
    return dict(op="set_field", target=key, field=field, value=value)


def _case(data, code, owner, *changes, scale=SMALL_SCALE, metrics=None):
    return Case(
        StructuralScenario.model_validate(data),
        code,
        owner,
        PatchSet.model_validate(dict(scope="global", mode="structural", ops=changes)),
        scale,
        metrics,
    )


def _grant(k):
    return {"type": "grant_knowledge", "k": k}


def _clock(cmp, value):
    return dict(op="clock_cmp", cmp=cmp, value=value)


def _flag(key, value):
    return dict(op="flag", var=key, value=value)


def _post():
    return json.loads((ROOT / "compiler_v2/postoffice.structural.json").read_bytes())


def _tidal():
    sc = Scenario.model_validate_json((ROOT / "acts/positive_3acts.json").read_bytes())
    return strip_texts(sc).model_dump(mode="json")


EFFECTS = "outcomes.success.effects"
STAMP = "AC_a0_n0__stamp"
MID = "AC_a0_n1__east"
LAMP = "AC_a0_n0__lamp4"
MARK = "KN_mark"
FINAL = "AC_c__mark"


def post_cases():
    # v1 在固定的更紧边预算内复原 once 位导致可达图膨胀，重排不得追加额度。
    d = _post()
    _action(d, LAMP)["repeat"] = "once"
    yield (
        "edge",
        _case(
            d,
            c.E_EDGE_BUDGET,
            LAMP,
            _set(LAMP, "repeat", "repeatable"),
            scale=SMALL_SCALE.model_copy(update={"edge_budget_per_act": 3000}),
            metrics=release_metrics_config(
                ScaleTier.small, Difficulty.D2, RULES_VERSION
            ).model_copy(update={"technical": True}),
        ),
    )
    d = _post()
    for key in ("west", "north"):
        _effects(d, f"AC_a0_n1__{key}").pop()
    yield (
        "mid",
        _case(
            d,
            c.E_CP_MID_NO_EFFECT,
            MID,
            *[
                _set(a, EFFECTS, [*_effects(d, a), dict(type="end_scenario", ending="ED_safe")])
                for a in ("AC_a0_n1__west", "AC_a0_n1__north")
            ],
        ),
    )
    d = _post()
    d["structure"]["acts"][0]["time"]["steps_per_tick"] = 3
    yield (
        "pressure",
        _case(
            d,
            c.metric_code("clock_pressure", True),
            "AT_hall",
            _set("AT_hall", "time.steps_per_tick", 2),
        ),
    )

    # v2 在普通场直接送真结局，真实图的绕过路径不能通过。
    d = _post()
    _effects(d, LAMP).append(dict(type="end_scenario", ending="ED_true"))
    yield "bypass", _case(d, c.E_CP_FINAL_BYPASS, LAMP, _set(LAMP, EFFECTS, _effects(d, LAMP)[:-1]))

    # v3 普通调查重置消费标志。
    d = _post()
    _effects(d, STAMP).append(dict(type="set_flag", var="FL_mid", value=False))
    yield "reset", _case(d, c.E_CP_GATED, STAMP, _set(STAMP, EFFECTS, [_grant(MARK)]))

    # 在只能撤退的独占支路，上游未答中题却已无法回去，出口误绑消费标志。
    d = _post()
    for key in ("walk0", "walk1"):
        _effects(d, "AC_a0_n9__" + key).pop()
    escape = "AC_a0_n9__lamp2"
    _effects(d, escape).append(dict(type="end_scenario", ending="ED_safe"))
    _action(d, escape)["enabled_when"] = _flag("FL_mid", True)
    yield "doom", _case(d, c.E_DOOM_UNCONTROLLED, escape, _set(escape, "enabled_when", None))

    # v4 让所有常规菜单膨胀至 8 项。分时开放，保留所有定义和总数。
    d = _post()
    windows = []
    for s in d["scenes"]:
        if s["kind"] != "normal":
            continue
        for i in range(2):
            extra = deepcopy(s["actions"][-1])
            extra["id"] = f"AC_{s['id'][3:]}__read{i}"
            s["actions"].append(extra)
            windows.append(_set(extra["id"], "visible_when", _clock("ge", 4)))
    yield "density", _case(d, c.metric_code("option_density", True), "SC_a0_n0", *windows)

    # v5 终题读取中题标记，后者绑定了终题证据。只拆分赠证，不删标记。
    d = _post()
    for a in d["scenes"][4]["actions"]:
        if a["id"].endswith(("east", "west", "north")):
            a["visible_when"]["args"].append(_flag("FL_mid", True))
    _effects(d, MID).append(_grant(MARK))
    yield "hidden", _case(d, c.E_CP_GATED, MID, _set(MID, EFFECTS, _effects(d, MID)[:-1]))

    # 第 2 步钟响使后两处调查均失效。延后一格，保留时钟来源。
    d = _post()
    _event(d, "EV_t1")["effects"].append(_grant(MARK))
    yield (
        "preempt",
        _case(
            d,
            c.E_REDUNDANCY_FINAL,
            "EV_t1",
            _set("EV_t1", "effects", []),
            _set("EV_t2", "effects", [_grant(MARK)]),
        ),
    )

    # 在第 4 步抵达只剩两路供证，在第 4 步执行调查则由行动先授予。
    d = _post()
    _event(d, "EV_t2")["effects"].append(_grant(MARK))
    _effects(d, "AC_a0_n2__stamp").clear()
    _action(d, "AC_a0_n2__walk1")["time_cost"] = 2
    yield (
        "queue",
        _case(d, c.E_REDUNDANCY_FINAL, "AC_a0_n3__stamp", _set("AC_a0_n2__walk1", "time_cost", 1)),
    )

    # 同场三条均能新授予，但两条共享门槛变量，三个顶点未成团。
    d = _post()
    for key in ("AC_a0_n2__stamp", "AC_a0_n3__stamp"):
        _effects(d, key).clear()
    for i in range(2):
        a = f"AC_a0_n0__lamp{4 + i}"
        _action(d, a)["enabled_when"] = dict(op="progress_cmp", var="PG_lamp", cmp="eq", value=i)
        _effects(d, a).append(_grant(MARK))
    yield "clique", _case(d, c.E_REDUNDANCY_FINAL, LAMP, _set(LAMP, "enabled_when", None))

    # 不改抉择，新增出口条件也会把旧风味线索提升为普通关键知识。
    d = _post()
    d["qualities"]["knowledge"].append(d["qualities"]["knowledge"][0] | {"id": "KN_glass"})
    _effects(d, LAMP).append(_grant("KN_glass"))
    gate = "AC_a0_n0__walk1"
    _action(d, gate)["enabled_when"] = dict(op="has", k="KN_glass")
    other = "AC_a0_n0__lamp5"
    yield (
        "spine",
        _case(
            d, c.E_REDUNDANCY, gate, _set(other, EFFECTS, [*_effects(d, other), _grant("KN_glass")])
        ),
    )

    d = _post()
    variants = _action(d, STAMP)["label"]
    before = deepcopy(variants)
    variants[0]["when"] = dict(op="all", args=[_flag("FL_mid", True), _flag("FL_mid", False)])
    yield "variant", _case(d, c.E_TEXT_DEAD_VARIANT, STAMP, _set(STAMP, "label", before))


def tidal_cases():
    def case(data, code, owner, *changes):
        return _case(data, code, owner, *changes, scale=ACTS_TEST_SCALE, metrics=TECH)

    # 集齐材料的动作同时换幕、终止或正好撞上末格终止事件，均无法交付摘要。
    a = "AC_b__collect"
    for name, effect in (
        ("summary", dict(type="advance_act", act="AT_c", entry="SC_c")),
        ("end", dict(type="end_scenario", ending="ED_safe")),
    ):
        d = _tidal()
        _effects(d, a).append(effect)
        yield name, case(d, c.E_SUMMARY_UNDELIVERED, a, _set(a, EFFECTS, _effects(d, a)[:-1]))
    d = _tidal()
    _action(d, a)["visible_when"] = dict(op="true")
    yield "timeout", case(d, c.E_SUMMARY_UNDELIVERED, a, _set(a, "visible_when", _clock("lt", 1)))

    # 入口提前一格后才来得及响铃，动作真正可选而非仅能到场。
    d = _tidal()
    _action(d, a)["visible_when"] = dict(
        op="all",
        args=[
            _clock("lt", 1),
            _flag("FL_bell", True),
            dict(op="item_cmp", var="IT_bead", cmp="ge", value=1),
        ],
    )
    d["structure"]["acts"][1]["entry_offset"]["thresholds"] = [6, 5]
    yield "offset", case(d, c.E_DEAD_ACTION, a, _set("AT_b", "entry_offset.thresholds", [5, 4]))

    # 带钥匙可在 offset=0 进入，空装 offset=2 才能抵达，撤退耗时 4 已晚。
    d = _tidal()
    late = "AC_a__late"
    _action(d, late)["outcomes"][0][1]["is_doom_omen"] = False
    yield "hook", case(d, c.E_DOOM_UNCONTROLLED, late, _set("AC_trap__swim", "time_cost", 3))

    # 两份证据分别在同一次不可重复检定的两条分支中，不能拼接。
    d = _tidal()
    d["qualities"]["knowledge"].append(d["qualities"]["knowledge"][-1] | {"id": "KN_reverse"})
    d["structure"]["archetype_data"]["conclusions"][-1]["support_sets"] = [["KN_c", "KN_reverse"]]
    _action(d, FINAL)["outcomes"][1][1]["effects"].append(_grant("KN_reverse"))
    yield "exclusive", case(d, c.E_CP_UNINFERABLE, FINAL, _set(FINAL, "repeat", "repeatable"))

    # 新幕入口不会先扫条件事件，因而不能直接绑定到入幕即真的条件。
    d = _tidal()
    _event(d, "EV_edge")["when"] = dict(op="at_scene", scene="SC_b")
    yield (
        "pending",
        case(d, c.E_EVENT_AT_ENTRY, "EV_edge", _set("EV_edge", "when", _flag("FL_bell", True))),
    )

    # v2 把步骤当作格数，或给只增代价配置向下跨档。
    d = _tidal()
    _event(d, "EV_edge")["when"] = _clock("ge", 8)
    yield "units", case(d, c.E_DEAD_EVENT, "EV_edge", _set("EV_edge", "when", _clock("ge", 1)))
    d = _tidal()
    crossing = d["qualities"]["tiered"][0]["cross_events"][0]
    crossing["direction"] = "down"
    yield (
        "cost",
        case(
            d,
            c.E_DEAD_EVENT,
            "CS_tide",
            _set("CS_tide", "cross_events", [crossing | {"direction": "up"}]),
        ),
    )
