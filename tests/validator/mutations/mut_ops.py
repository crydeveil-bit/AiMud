"""F1 变异算子：每个算子是纯函数 ``dict -> (dict, 预期错误码)``。

算子对入参深拷贝后修改，不改入参；同一输入必得同一输出（无随机性）。
附加元数据（用 ``@operator`` 登记）：

* ``also``：除预期码外，还应一并报出的错误码（如不可达场景必然伴随不可达行为）；
* ``scale`` / ``metrics``：校验时覆盖 ``ScaleConfig`` / ``MetricsConfig``（原配置 → 新配置）；
* ``xfail``：校验器疑似有 bug 时的说明（测试标 ``xfail(strict=True)``）。

被校验的 F1 为 ``fixtures/micro/scenario.json``，变异只改一处语义；变异后的 dict 必须仍能通过
V1 / V2（Pydantic）。ID 约定见 ``fixtures/micro/README.md``。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from aimud.contracts import issues as I
from aimud.contracts.config import SMALL_METRICS, MetricsConfig, MetricThreshold, ScaleConfig
from aimud.contracts.issues import metric_code

D = dict[str, Any]
Op = Callable[[D], tuple[D, str]]
ScaleFn = Callable[[ScaleConfig], ScaleConfig]
MetricsFn = Callable[[MetricsConfig], MetricsConfig]


@dataclass(frozen=True)
class Operator:
    name: str
    fn: Op
    also: tuple[str, ...] = ()
    scale: ScaleFn | None = None
    metrics: MetricsFn | None = None
    xfail: str | None = None


OPERATORS: list[Operator] = []


def operator(
    *,
    also: tuple[str, ...] = (),
    scale: ScaleFn | None = None,
    metrics: MetricsFn | None = None,
    xfail: str | None = None,
) -> Callable[[Op], Op]:
    def deco(fn: Op) -> Op:
        OPERATORS.append(Operator(fn.__name__, fn, also, scale, metrics, xfail))
        return fn

    return deco


# ------------------------------------------------------------------ 查找小工具


def _scene(d: D, sid: str) -> D:
    return next(s for s in d["scenes"] if s["id"] == sid)


def _action(d: D, aid: str) -> D:
    for s in d["scenes"]:
        for a in s["actions"]:
            if a["id"] == aid:
                found: D = a
                return found
    raise KeyError(aid)


def _event(d: D, eid: str) -> D:
    return next(e for e in d["events"] if e["id"] == eid)


def _ending(d: D, eid: str) -> D:
    return next(e for e in d["endings"] if e["id"] == eid)


def _conclusion(d: D, cid: str) -> D:
    return next(c for c in d["structure"]["archetype_data"]["conclusions"] if c["id"] == cid)


def _cp(d: D, cpid: str) -> D:
    return next(c for c in d["structure"]["archetype_data"]["choice_points"] if c["id"] == cpid)


def _block(a: D, outcome: str = "success") -> D:
    """行为的某个结果块（outcomes 是 [名, 块] 对的列表）。"""
    return next(b for name, b in a["outcomes"] if name == outcome)


def _copy(d: D) -> D:
    return copy.deepcopy(d)


# ================================================================== V3 核心


@operator()
def id_dup_flag(d: D) -> tuple[D, str]:
    """复制一个 flag 定义（ID 重复）。"""
    d = _copy(d)
    d["qualities"]["flags"].append(copy.deepcopy(d["qualities"]["flags"][0]))
    return d, I.E_ID_DUP


@operator(also=(I.E_LOCAL_SCOPE,))
def id_dup_action_across_scenes(d: D) -> tuple[D, str]:
    """把 SC_archive 的恒可用返回行为复制成另一场景里的同 ID 行为（行为 ID 全局唯一）。"""
    d = _copy(d)
    _scene(d, "SC_well")["actions"].append(copy.deepcopy(_action(d, "AC_archive__back")))
    return d, I.E_ID_DUP


@operator()
def ref_missing_effect_flag(d: D) -> tuple[D, str]:
    """效果写入不存在的 flag。"""
    d = _copy(d)
    _block(_action(d, "AC_platform__read_board"))["effects"].append(
        {"type": "set_flag", "var": "FL_ghost", "value": True}
    )
    return d, I.E_REF_MISSING


@operator()
def ref_missing_move_scene(d: D) -> tuple[D, str]:
    """move_to 指向不存在的场景。"""
    d = _copy(d)
    _block(_action(d, "AC_platform__to_archive"))["effects"] = [
        {"type": "move_to", "scene": "SC_nowhere"}
    ]
    return d, I.E_REF_MISSING


@operator()
def ref_missing_fact_ref(d: D) -> tuple[D, str]:
    """知识的 fact_refs 指向不存在的事实。"""
    d = _copy(d)
    d["qualities"]["knowledge"][0]["fact_refs"] = ["FC_ghost"]
    return d, I.E_REF_MISSING


@operator()
def ref_missing_candidate_action(d: D) -> tuple[D, str]:
    """抉择点候选指向不存在的行为（调查原型数据内的引用，插件报）。"""
    d = _copy(d)
    _cp(d, "CP_well")["candidates"][2]["action"] = "AC_well__call_ghost"
    return d, I.E_REF_MISSING


@operator()
def local_scope_knowledge(d: D) -> tuple[D, str]:
    """别的场景的行为授予 SC_platform 的局部知识。"""
    d = _copy(d)
    _block(_action(d, "AC_archive__find_receipt"))["effects"].append(
        {"type": "grant_knowledge", "k": "KN_platform__wet_soles"}
    )
    return d, I.E_LOCAL_SCOPE


@operator()
def local_scope_global_event_condition(d: D) -> tuple[D, str]:
    """全局事件的条件引用局部知识。"""
    d = _copy(d)
    _event(d, "EV_bell")["when"] = {
        "op": "all",
        "args": [
            {"op": "flag", "var": "FL_bell_rung", "value": True},
            {"op": "has", "k": "KN_platform__wet_soles"},
        ],
    }
    return d, I.E_LOCAL_SCOPE


@operator()
def local_event_scope(d: D) -> tuple[D, str]:
    """局部事件的 when 去掉 at_scene(本场景)。"""
    d = _copy(d)
    _event(d, "EV_platform__footprints")["when"] = {"op": "has", "k": "KN_platform__wet_soles"}
    return d, I.E_LOCAL_EVENT_SCOPE


@operator()
def timeline_cycle(d: D) -> tuple[D, str]:
    """时间点先后关系成环。"""
    d = _copy(d)
    d["truth"]["timeline"]["before"].append(["TM_now", "TM_before_closure"])
    return d, I.E_TIMELINE_CYCLE


@operator()
def fact_conflict(d: D) -> tuple[D, str]:
    """同一 (entity, attr, time) 有两个不同的 value。"""
    d = _copy(d)
    fact = copy.deepcopy(next(f for f in d["truth"]["facts"] if f["id"] == "FC_well_rope"))
    fact["id"] = "FC_well_rope_alt"
    fact["value"] = "朝下"
    d["truth"]["facts"].append(fact)
    return d, I.E_FACT_CONFLICT


@operator()
def conclusion_cycle(d: D) -> tuple[D, str]:
    """两条结论互为支撑。"""
    d = _copy(d)
    _conclusion(d, "CN_station_debt")["support_sets"].append(["CN_well_name"])
    return d, I.E_CONCLUSION_CYCLE


@operator()
def tier_event_unreferenced(d: D) -> tuple[D, str]:
    """跨档事件没有被任何 TierCrossDef 引用。"""
    d = _copy(d)
    next(t for t in d["qualities"]["tiered"] if t["id"] == "CS_dread")["cross_events"] = []
    return d, I.E_TIER_EVENT_REF


@operator()
def time_cost_over_capacity(d: D) -> tuple[D, str]:
    d = _copy(d)
    _action(d, "AC_platform__read_board")["time_cost"] = 1 << 30
    return d, I.E_TIME_COST


@operator()
def clock_keys_event_twice(d: D) -> tuple[D, str]:
    """同一个 tick 事件出现在两格。"""
    d = _copy(d)
    d["clock"]["ticks"][0]["events"].append("EV_tick_wind")
    return d, I.E_CLOCK_KEYS


@operator()
def clock_end_unbound(d: D) -> tuple[D, str]:
    """最后一格事件所指结局不是 fail。"""
    d = _copy(d)
    _ending(d, "ED_fail_last_train")["type"] = "survive"
    return d, I.E_CLOCK_END_UNBOUND


@operator()
def timeout_omen_missing_penultimate(d: D) -> tuple[D, str]:
    """去掉倒数第二格的征兆。"""
    d = _copy(d)
    _event(d, "EV_tick_fog")["is_doom_omen"] = False
    return d, I.E_TIMEOUT_OMEN_MISSING


@operator()
def timeout_omen_missing_last(d: D) -> tuple[D, str]:
    """去掉最后一格的征兆。"""
    d = _copy(d)
    _event(d, "EV_tick_last_train")["is_doom_omen"] = False
    return d, I.E_TIMEOUT_OMEN_MISSING


@operator()
def no_always_action(d: D) -> tuple[D, str]:
    """SC_well 删掉唯一的恒可用行为。"""
    d = _copy(d)
    well = _scene(d, "SC_well")
    well["actions"] = [a for a in well["actions"] if a["id"] != "AC_well__wait"]
    return d, I.E_NO_ALWAYS_ACTION


@operator()
def interrupt_no_exit(d: D) -> tuple[D, str]:
    """打断场景里恒可用行为不以 exit_interrupt 结尾（改为 move_to，仍满足出口规则）。"""
    d = _copy(d)
    _block(_action(d, "AC_whisper__cover_ears"))["effects"] = [
        {"type": "move_to", "scene": "SC_platform"}
    ]
    return d, I.E_INTERRUPT_NO_EXIT


@operator()
def interrupt_exit_missing(d: D) -> tuple[D, str]:
    """打断场景里某行为的效果末项不是退出。"""
    d = _copy(d)
    _block(_action(d, "AC_whisper__listen"))["effects"] = [
        {"type": "grant_knowledge", "k": "KN_missing_count"}
    ]
    return d, I.E_INTERRUPT_EXIT


@operator()
def nested_interrupt(d: D) -> tuple[D, str]:
    """打断场景里的行为再次进入打断。"""
    d = _copy(d)
    effects = _block(_action(d, "AC_whisper__listen"))["effects"]
    effects.insert(1, {"type": "enter_interrupt", "scene": "SC_whisper"})
    return d, I.E_NESTED_INTERRUPT


@operator()
def polarity_negative_in_visible(d: D) -> tuple[D, str]:
    """非展示行为的 visible_when 使用负极性 has。"""
    d = _copy(d)
    _action(d, "AC_archive__find_receipt")["visible_when"] = {
        "op": "not",
        "arg": {"op": "has", "k": "KN_ledger_names"},
    }
    return d, I.E_POLARITY


@operator()
def polarity_negative_in_enabled(d: D) -> tuple[D, str]:
    """enabled_when 使用负极性 has。"""
    d = _copy(d)
    _action(d, "AC_platform__light_lamp")["enabled_when"] = {
        "op": "not",
        "arg": {"op": "has", "k": "KN_missing_count"},
    }
    return d, I.E_POLARITY


@operator()
def event_at_init(d: D) -> tuple[D, str]:
    """条件事件的 when 在初始状态下就成立。"""
    d = _copy(d)
    _event(d, "EV_lamp_flicker")["when"] = {"op": "flag", "var": "FL_lamp_lit", "value": False}
    return d, I.E_EVENT_AT_INIT


@operator()
def structure_no_survive(d: D) -> tuple[D, str]:
    """没有 survive 结局。"""
    d = _copy(d)
    _ending(d, "ED_survive_dawn")["type"] = "fail"
    return d, I.E_STRUCTURE


@operator()
def structure_start_in_second_act(d: D) -> tuple[D, str]:
    """起始场景不在 order 最小的幕。"""
    d = _copy(d)
    d["structure"]["start_scene"] = "SC_well"
    return d, I.E_STRUCTURE


@operator()
def structure_start_is_interrupt(d: D) -> tuple[D, str]:
    """起始场景是打断场景。"""
    d = _copy(d)
    d["structure"]["start_scene"] = "SC_whisper"
    return d, I.E_STRUCTURE


# ---- E_DIM_LIMIT：改规模档（剧本不动）


def _identity(d: D) -> D:
    return _copy(d)


@operator(scale=lambda s: s.model_copy(update={"scenes": (5, 6)}))
def dim_scenes_too_few(d: D) -> tuple[D, str]:
    return _identity(d), I.E_DIM_LIMIT


@operator(scale=lambda s: s.model_copy(update={"actions": (15, 20)}))
def dim_actions_too_many(d: D) -> tuple[D, str]:
    return _identity(d), I.E_DIM_LIMIT


@operator(scale=lambda s: s.model_copy(update={"ticks": (5, 6)}))
def dim_ticks_out_of_range(d: D) -> tuple[D, str]:
    return _identity(d), I.E_DIM_LIMIT


@operator(scale=lambda s: s.model_copy(update={"max_total_steps": 7}))
def dim_total_steps(d: D) -> tuple[D, str]:
    return _identity(d), I.E_DIM_LIMIT


@operator(scale=lambda s: s.model_copy(update={"max_tiered_vars": 1}))
def dim_tiered_vars(d: D) -> tuple[D, str]:
    return _identity(d), I.E_DIM_LIMIT


@operator(scale=lambda s: s.model_copy(update={"max_irreversible_flags": 2}))
def dim_irreversible_flags(d: D) -> tuple[D, str]:
    return _identity(d), I.E_DIM_LIMIT


@operator(scale=lambda s: s.model_copy(update={"max_reversible_flags": 1}))
def dim_reversible_flags(d: D) -> tuple[D, str]:
    return _identity(d), I.E_DIM_LIMIT


@operator(scale=lambda s: s.model_copy(update={"max_effectful_once": 3}))
def dim_effectful_once(d: D) -> tuple[D, str]:
    return _identity(d), I.E_DIM_LIMIT


@operator(scale=lambda s: s.model_copy(update={"max_knowledge": 3}))
def dim_knowledge(d: D) -> tuple[D, str]:
    return _identity(d), I.E_DIM_LIMIT


# ================================================================== V3 插件（调查）


@operator()
def cp_candidates_two_correct(d: D) -> tuple[D, str]:
    """一个抉择点有两个正确候选。"""
    d = _copy(d)
    _cp(d, "CP_ledger")["candidates"][0]["is_correct"] = True
    return d, I.E_CP_CANDIDATES


@operator()
def cp_candidates_too_few(d: D) -> tuple[D, str]:
    """候选少于 3 个。"""
    d = _copy(d)
    del _cp(d, "CP_well")["candidates"][2]
    return d, I.E_CP_CANDIDATES


@operator()
def cp_uniform_time_cost(d: D) -> tuple[D, str]:
    """一个候选的耗时与其他候选不同。"""
    d = _copy(d)
    _action(d, "AC_archive__burn_ledger")["time_cost"] = 2
    return d, I.E_CP_UNIFORM


@operator()
def cp_uniform_visible_without_flag(d: D) -> tuple[D, str]:
    """全部候选的 visible_when 不再含 flag(consume_flag) == false（结构相同，仍违规）。"""
    d = _copy(d)
    for c in _cp(d, "CP_ledger")["candidates"]:
        _action(d, c["action"])["visible_when"] = {"op": "true"}
    return d, I.E_CP_UNIFORM


@operator()
def cp_consume_missing_set_flag(d: D) -> tuple[D, str]:
    """一个候选的结果没有 set_flag(consume_flag)，也不结束剧本。"""
    d = _copy(d)
    block = _block(_action(d, "AC_archive__keep_ledger"))
    block["effects"] = [e for e in block["effects"] if e["type"] != "set_flag"]
    return d, I.E_CP_CONSUME


@operator()
def cp_consume_reversible_flag(d: D) -> tuple[D, str]:
    """consume_flag 是可逆 flag。"""
    d = _copy(d)
    next(f for f in d["qualities"]["flags"] if f["id"] == "FL_ledger_settled")["reversible"] = True
    return d, I.E_CP_CONSUME


@operator(also=(I.E_CP_UNIFORM,))
def cp_consume_flag_shared(d: D) -> tuple[D, str]:
    """两个抉择点共用同一个 consume_flag。"""
    d = _copy(d)
    _cp(d, "CP_well")["consume_flag"] = "FL_ledger_settled"
    return d, I.E_CP_CONSUME


@operator(also=(I.E_CP_CONSUME, I.E_CP_UNIFORM))
def cp_shared_candidate(d: D) -> tuple[D, str]:
    """新增第三个抉择点，复用 CP_ledger 的候选行为。"""
    d = _copy(d)
    extra = copy.deepcopy(_cp(d, "CP_ledger"))
    extra["id"] = "CP_extra"
    extra["consume_flag"] = "FL_keeper_blessing"
    d["structure"]["archetype_data"]["choice_points"].append(extra)
    return d, I.E_CP_SHARED


@operator()
def cp_gated_by_inferred_knowledge(d: D) -> tuple[D, str]:
    """终局候选的 visible_when 引用了推理依据知识（所有候选同步改，结构仍相同）。"""
    d = _copy(d)
    for c in _cp(d, "CP_well")["candidates"]:
        _action(d, c["action"])["visible_when"]["args"].append({"op": "has", "k": "KN_well_rope"})
    return d, I.E_CP_GATED


@operator()
def cp_gated_by_flag_written_with_knowledge(d: D) -> tuple[D, str]:
    """候选条件引用的 flag 被"同时授予推理依据知识"的行为写入（变相门控）。"""
    d = _copy(d)
    # FL_lamp_lit 被 light_lamp 写入；让 light_lamp 顺带授予 KN_well_rope（Kcp 成员）
    _block(_action(d, "AC_platform__light_lamp"))["effects"].append(
        {"type": "grant_knowledge", "k": "KN_well_rope"}
    )
    for c in _cp(d, "CP_well")["candidates"]:
        _action(d, c["action"])["visible_when"]["args"].append(
            {"op": "flag", "var": "FL_lamp_lit", "value": True}
        )
    return d, I.E_CP_GATED


@operator()
def cp_count_removed_mid(d: D) -> tuple[D, str]:
    """删掉中段抉择点：数量不足且没有 mid。"""
    d = _copy(d)
    d["structure"]["archetype_data"]["choice_points"] = [_cp(d, "CP_well")]
    return d, I.E_CP_COUNT


# ================================================================== V4 搜索 / 性质

_STATE_BUDGET = 500


@operator(scale=lambda s: s.model_copy(update={"state_budget": _STATE_BUDGET}))
def state_budget_exceeded(d: D) -> tuple[D, str]:
    return _identity(d), I.E_STATE_BUDGET


def _platform_action(d: D, aid: str) -> D:
    """给 SC_platform 加一个行为（以 light_lamp 为模板：恒可见、可重复），返回它。"""
    a = copy.deepcopy(_action(d, "AC_platform__light_lamp"))
    a["id"] = aid
    a["visible_when"] = {"op": "true"}
    _block(a)["effects"] = []
    _scene(d, "SC_platform")["actions"].append(a)
    return a


_NEVER: D = {
    "op": "all",
    "args": [
        {"op": "at_scene", "scene": "SC_archive"},
        {"op": "at_scene", "scene": "SC_well"},
    ],
}  # 同时位于两个场景：永假


@operator(also=(I.E_DEAD_ACTION,))
def dead_scene(d: D) -> tuple[D, str]:
    """新增一个无入口的场景（场景里的行为随之不可达）。"""
    d = _copy(d)
    attic = copy.deepcopy(_scene(d, "SC_archive"))
    attic["id"] = "SC_attic"
    back = copy.deepcopy(_action(d, "AC_archive__back"))
    back["id"] = "AC_attic__back"
    attic["actions"] = [back]
    d["scenes"].append(attic)
    return d, I.E_DEAD_SCENE


@operator()
def dead_action(d: D) -> tuple[D, str]:
    """非展示行为的 visible_when 永假，从不进入菜单。"""
    d = _copy(d)
    _platform_action(d, "AC_platform__hidden")["visible_when"] = copy.deepcopy(_NEVER)
    return d, I.E_DEAD_ACTION


@operator()
def grey_forever(d: D) -> tuple[D, str]:
    """行为在菜单里，但 enabled_when 永假。"""
    d = _copy(d)
    _platform_action(d, "AC_platform__knock")["enabled_when"] = {
        "op": "at_scene",
        "scene": "SC_well",
    }
    return d, I.E_GREY_FOREVER


@operator()
def dead_event(d: D) -> tuple[D, str]:
    """条件事件的 when 永假（但在初始状态下也为假，不触发 E_EVENT_AT_INIT）。"""
    d = _copy(d)
    ev = copy.deepcopy(_event(d, "EV_bell"))
    ev["id"] = "EV_never"
    ev["when"] = copy.deepcopy(_NEVER)
    ev["effects"] = []
    d["events"].append(ev)
    return d, I.E_DEAD_EVENT


@operator()
def dead_ending(d: D) -> tuple[D, str]:
    """新增一个没有任何行为指向的结局。"""
    d = _copy(d)
    extra = copy.deepcopy(_ending(d, "ED_survive_dawn"))
    extra["id"] = "ED_unused"
    d["endings"].append(extra)
    return d, I.E_DEAD_ENDING


@operator()
def dead_display(d: D) -> tuple[D, str]:
    """纯展示行为的 visible_when 永假。"""
    d = _copy(d)
    ghost = copy.deepcopy(_action(d, "AC_archive__look_portrait"))
    ghost["id"] = "AC_platform__stare"
    ghost["visible_when"] = copy.deepcopy(_NEVER)
    _scene(d, "SC_platform")["actions"].append(ghost)
    return d, I.W_DEAD_DISPLAY


@operator()
def fault_progress_overflow(d: D) -> tuple[D, str]:
    """新增行为：add_progress 的增量越过上限（可达故障，F_PROGRESS_RANGE）。"""
    d = _copy(d)
    a = _platform_action(d, "AC_platform__shove")
    a["repeat"] = "once"
    _block(a)["effects"] = [{"type": "add_progress", "var": "PG_descent", "delta": 5}]
    return d, I.E_FAULT_REACHABLE


def _stairs_may_fail(d: D, *, omen: bool) -> D:
    """examine_stairs 改为带检定：失败则永远下不了井（唯一通往结局的必经步骤）。"""
    d = _copy(d)
    a = _action(d, "AC_platform__examine_stairs")
    a["check"] = {"tag": "RQ_perception", "risk": "mid", "outcomes_allowed": ["success", "failure"]}
    failure = copy.deepcopy(_block(a))
    failure["effects"] = []
    failure["is_doom_omen"] = omen
    failure["narration_seed"] = "石阶太滑，什么也没看清。"
    failure["text"] = [{"when": None, "text": "石阶湿滑，你什么也没看清。"}]
    a["outcomes"].append(["failure", failure])
    return d


@operator(also=(I.E_DOOM_UNCONTROLLED,))
def no_safe_ending(d: D) -> tuple[D, str]:
    """必经步骤可能失败（无征兆）：对抗 oracle 下保底不成立，且失败后注定且无征兆。"""
    return _stairs_may_fail(d, omen=False), I.E_NO_SAFE_ENDING


@operator(also=(I.E_NO_SAFE_ENDING,))
def doom_uncontrolled(d: D) -> tuple[D, str]:
    return _stairs_may_fail(d, omen=False), I.E_DOOM_UNCONTROLLED


@operator(also=(I.E_DEAD_ENDING,))
def true_end_unreachable(d: D) -> tuple[D, str]:
    """正确的终局候选改为落到失败结局：真结局不可达。"""
    d = _copy(d)
    _block(_action(d, "AC_well__call_stationmaster"))["effects"] = [
        {"type": "end_scenario", "ending": "ED_fail_drowned"}
    ]
    return d, I.E_TRUE_END_UNREACHABLE


# ---- 插件图检查


@operator(also=(I.E_REDUNDANCY_FINAL,))
def cp_uninferable(d: D) -> tuple[D, str]:
    """终局结论要求一条永远拿不到的知识。"""
    d = _copy(d)
    d["qualities"]["knowledge"].append(
        {"id": "KN_unobtained", "fact_refs": ["FC_well_rope"], "note": "无人授予"}
    )
    _conclusion(d, "CN_well_name")["support_sets"] = [["CN_station_debt", "KN_unobtained"]]
    return d, I.E_CP_UNINFERABLE


@operator(also=(I.E_DEAD_EVENT,))
def cp_mid_no_effect(d: D) -> tuple[D, str]:
    """三个中段候选抹平差异：不烧账簿、不升态度，后续场景与事件集合完全一致。"""
    d = _copy(d)
    burn = _block(_action(d, "AC_archive__burn_ledger"))
    burn["effects"] = [e for e in burn["effects"] if e.get("var") != "FL_burned"]
    _block(_action(d, "AC_archive__shrine_ledger"))["disposition_tags"] = []
    return d, I.E_CP_MID_NO_EFFECT


@operator()
def redundancy_final(d: D) -> tuple[D, str]:
    """终局关键知识 KN_well_rope 只剩一条有效途径。"""
    d = _copy(d)
    _block(_action(d, "AC_archive__find_receipt"))["effects"] = []
    return d, I.E_REDUNDANCY_FINAL


@operator()
def redundancy_key(d: D) -> tuple[D, str]:
    """仅中段依赖的关键知识 KN_ledger_names 只剩一条有效途径。"""
    d = _copy(d)
    # 终局结论不再经由 CN_station_debt，KN_ledger_names 只属于中段抉择点
    _conclusion(d, "CN_well_name")["support_sets"] = [["KN_well_rope"]]
    _block(_action(d, "AC_archive__read_ledger"))["effects"] = []
    return d, I.E_REDUNDANCY


# ---- 指标：用调紧阈值的 MetricsConfig；"慢路径"剧本使 timeout_silent_turns > 0


def _require_pending_metric(base: MetricsConfig) -> MetricsConfig:
    threshold = MetricThreshold(name="mid_divergence", kind="hard")
    return base.model_copy(update={"thresholds": [threshold]})


@operator(metrics=_require_pending_metric)
def metric_missing(d: D) -> tuple[D, str]:
    """把尚无统计值的预留指标改为硬指标。"""
    return _copy(d), I.E_METRIC_MISSING


def _metrics_with(only: tuple[str, ...]) -> MetricsFn:
    """只保留 ``only`` 中的指标，阈值调到必然违反（kind 沿用 ``SMALL_METRICS``）。"""
    tight: dict[str, tuple[float | None, float | None]] = {
        "meaningful_ratio": (1.01, None),
        "display_ratio": (None, 0.0),
        "clock_pressure": (1.01, None),
        "luck_dependency": (None, -1.0),
        "cost_dilemmas": (100.0, None),
        "safe_min_turns": (100.0, None),
        "timeout_silent_turns": (None, 0.0),
    }

    def fn(base: MetricsConfig) -> MetricsConfig:
        ths = [
            MetricThreshold(name=t.name, kind=t.kind, min=tight[t.name][0], max=tight[t.name][1])
            for t in SMALL_METRICS.thresholds
            if t.name in only
        ]
        return base.model_copy(update={"thresholds": ths})

    return fn


_KIND = {t.name: t.kind for t in SMALL_METRICS.thresholds}
_F1_METRICS = (
    "meaningful_ratio",
    "display_ratio",
    "clock_pressure",
    "luck_dependency",
    "cost_dilemmas",
    "safe_min_turns",
)


def _f1_metric(name: str) -> Op:
    def op(d: D) -> tuple[D, str]:
        return _copy(d), metric_code(name, _KIND[name] == "hard")

    op.__name__ = f"metric_{name}"
    return op


for _name in _F1_METRICS:
    _fn = _f1_metric(_name)
    OPERATORS.append(Operator(_fn.__name__, _fn, metrics=_metrics_with(_F1_METRICS)))


def _slow_path(d: D) -> D:
    """examine_stairs、descend 各耗时 2。

    保底路径的前置步骤共耗时 4（末步须在 step 7 前开始），于是站台上 step 2 → 3 走去档案室
    （还原步数后仍可赶上，故属超时型注定）得到 step 3 的注定状态；此后连走 step 3 → 4 → 5
    两个无征兆回合，step 5 → 6 才跨入第 3 格的征兆事件，``timeout_silent_turns`` = 2。
    """
    d = _copy(d)
    _action(d, "AC_platform__examine_stairs")["time_cost"] = 2
    _action(d, "AC_platform__descend")["time_cost"] = 2
    return d


@operator(
    # 慢路径下，从站台 step 3 走去档案室（再折返就赶不上）是结构型注定，且无征兆
    also=(I.E_DOOM_UNCONTROLLED,),
    metrics=_metrics_with(("timeout_silent_turns",)),
)
def metric_timeout_silent_turns(d: D) -> tuple[D, str]:
    return _slow_path(d), metric_code(
        "timeout_silent_turns", _KIND["timeout_silent_turns"] == "hard"
    )
