"""性质判定的手算对照（任务书验收第 3 条）。

每个小剧本都是 ``vcore_helpers.mk`` 构造的、可达状态 ≤ 30 的图；测试直接调用 ``search`` 与
``properties`` 的内部函数，把结果与注释里的手算值逐一比对。除特别说明外：``steps_per_tick = 1``，
时钟最后一格（第 ``ticks`` 格）的 tick 事件 ``EV_last`` 让游戏以 ``ED_fail`` 结束，
行为的 ``end_scenario`` 在第 4 步（效果）就结束游戏，不处理格事件（C0 11.1）。

场景命名：SC_x 内的状态以 (场景, step[, flag]) 记。终止状态也按 (场景, step, 结局) 记；
逻辑状态身份不含 visited，所以同场景同 step 同结局的终止状态是同一个状态。
"""

from __future__ import annotations

import pytest
import vcore_helpers as h

from aimud.contracts.analysis import ProofDetails
from aimud.contracts.constants import DOOM_TURN_LIMIT
from aimud.contracts.issues import E_DOOM_UNCONTROLLED, E_TIME_COST, F_NOT_IN_INTERRUPT
from aimud.validator import properties as P
from aimud.validator import validate
from aimud.validator.search import BudgetExceeded, Graph
from aimud.validator.static import static_checks


def dists(g: Graph):
    P.solve(g)
    return tuple(
        {k: v for k in g.nodes if (v := dist(k)) is not None}
        for dist in (g.view.dist_true, g.view.dist_safe)
    )


def safe_win(g: Graph):
    P.solve(g)
    turns = {k: v for k in g.nodes if (v := g.view.safe_turns(k)) is not None}
    return P.export_proof_details(g.view).safe_win, turns


def proof(g: Graph) -> ProofDetails:
    if not g.true:
        P.solve(g)
    return P.export_proof_details(g.view)


def doom_summary(g: Graph, res: ProofDetails):
    return [
        (a, e.outcome.value, kind)
        for (k, a, tr, _), kind in res.doom_transitions.items()
        for e in g.view.edges(k)
        if e.action == a and e.trace == tr and e.outcome
    ]


def doom_of(g: Graph) -> ProofDetails:
    P.compute_properties(g)
    return proof(g)


def uncontrolled(g: Graph):
    return [issue for issue in g.issues if issue.code == E_DOOM_UNCONTROLLED]


# ---------------------------------------------------------------- S1：赌一把 / 稳妥走


def s1() -> h.D:
    """ticks=4。
    SC_a：gamble（检定 S/F；S→end ED_true，F→end ED_fail，各耗 1）、walk（move_to SC_b，耗 1）。
    SC_b：finish（耗 2，end ED_safe）、wait（耗 1，无效果）。

    状态（step）：s0=(a,0)；T_true=(a,1,true)；T_fail1=(a,1,fail)；b1=(b,1)，b2，b3；
    b1 finish→安全终止（step 3），b2 finish→(step 4 early)，b3 finish→(step 5 early)；
    b3 wait→step 4 触发第 4 格 EV_last→失败终止（超时型 1）。
    """
    return h.mk(
        {
            "SC_a": [
                h.action(
                    "AC_a__gamble",
                    check=["success", "failure"],
                    outcomes={"success": [h.e_end("ED_true")], "failure": [h.e_end("ED_fail")]},
                ),
                h.action("AC_a__walk", effects=[h.e_move("SC_b")]),
            ],
            "SC_b": [
                h.action("AC_b__finish", time=2, effects=[h.e_end("ED_safe")]),
                h.action("AC_b__wait"),
            ],
        },
        ticks=4,
    )


def test_s1_graph_shape() -> None:
    g = h.run_search(s1())
    # s0, T_true, T_fail1, b1, b2, b3, 安全终止(b,3)(b,4)(b,5), 失败终止(b,4) = 10
    assert len(g.nodes) == 10
    s0 = g.s0
    assert [e.action for e in g.view.edges(s0)] == [
        "AC_a__gamble",
        "AC_a__gamble",
        "AC_a__walk",
    ]


def test_s1_dist() -> None:
    g = h.run_search(s1())
    dt, ds = dists(g)
    b1 = h.find(g, scene="SC_b", step=1)
    b3 = h.find(g, scene="SC_b", step=3)
    # 手算：s0 gamble 成功 → T_true，耗 1，所以 dist_true = dist_safe = 1。
    assert dt == {g.s0: 1, h.find(g, scene="SC_a", step=1, ended="ED_true"): 0}
    # b 区各状态到安全终止只能靠 finish（耗 2）；s0 经 walk 要 1+2=3 > 1。
    assert ds[g.s0] == 1
    assert ds[b1] == 2
    assert ds[b3] == 2
    # 失败终止不入表
    assert h.find(g, scene="SC_a", step=1, ended="ED_fail") not in ds


def test_s1_safe_win_and_safe_min_turns() -> None:
    g = h.run_search(s1())
    sw, tt = safe_win(g)
    b1 = h.find(g, scene="SC_b", step=1)
    # gamble 有失败分支（落到失败终止），不满足"全部分支都在 safe_win"；
    # walk → b1，b1 finish → 安全终止，所以 b1 ∈ safe_win，s0 经 walk 进入。
    assert g.s0 in sw
    assert b1 in sw
    assert tt[b1] == 1
    # 手算：safe_min_turns = walk(1) + finish(1) = 2；若误把 gamble 的成功分支当成保底会得到 1。
    assert tt[g.s0] == 2


def test_s1_doomed_and_classification() -> None:
    g = h.run_search(s1())
    _, ds = dists(g)
    doomed = set(g.nodes) - set(ds)
    # 注定的只有两个失败终止
    assert doomed == {
        h.find(g, scene="SC_a", step=1, ended="ED_fail"),
        h.find(g, scene="SC_b", step=4, ended="ED_fail"),
    }
    res = doom_of(g)
    # s0 -gamble/failure-> 失败终止：结局由行为效果（第 4 步）产生，ticks_crossed 为空 → 结构型
    # b3 -wait-> 跨第 4 格，EV_last 在第 7 步结束 → 超时型 1
    assert doom_summary(g, res) == [
        ("AC_a__gamble", "failure", "structural"),
        ("AC_b__wait", "success", "timeout"),
    ]
    assert sum(g.view.act_synthetic_counts) == 0  # 两条都不需要合成状态


def test_s1_maxturns() -> None:
    g = h.run_search(s1())
    mt = proof(g).maxturns
    # 终止 0；b3：finish/wait 都直达终止 → 1；b2 = 1 + mt(b3) = 2；b1 = 3；
    # s0：gamble 两分支 0，walk → 1 + mt(b1) = 4
    assert mt[h.find(g, scene="SC_b", step=3)] == 1
    assert mt[h.find(g, scene="SC_b", step=2)] == 2
    assert mt[h.find(g, scene="SC_b", step=1)] == 3
    assert mt[g.s0] == 4


def test_s1_luck() -> None:
    g = h.run_search(s1())
    lv = proof(g).luck
    # b 区没有 true_end：L = ∞。s0：gamble 的询问树有两个子结点，值 0（成功→T_true）与 ∞（失败）：
    # min(max=∞, 1+min=1) = 1；walk → L(b1) = ∞。所以 L(s0) = 1
    assert lv[h.find(g, scene="SC_b", step=1)] is None
    assert lv[g.s0] == 1


def test_s1_timeout_silent_zero() -> None:
    g = h.run_search(s1())
    doom_of(g)
    # 唯一的超时型转移进入终止状态：贡献 0
    assert g.timeout_silent == 0


# ---------------------------------------------------------------- S2：没有保底


def s2() -> h.D:
    """ticks=3。SC_a：gamble（S→end ED_safe，F→end ED_fail，耗 1）、wait（耗 1）。

    状态：a0,a1,a2（step 0..2）；安全终止 (a,1..3)；失败终止 (a,1..3)。
    a2 wait → step 3 触发 EV_last 的失败终止，与 a2 gamble 失败的终止状态是同一个逻辑状态。
    """
    return h.mk(
        {
            "SC_a": [
                h.action(
                    "AC_a__gamble",
                    check=["success", "failure"],
                    outcomes={"success": [h.e_end("ED_safe")], "failure": [h.e_end("ED_fail")]},
                ),
                h.action("AC_a__wait"),
            ]
        },
        ticks=3,
    )


def test_s2_no_safe_win() -> None:
    g = h.run_search(s2())
    assert len(g.nodes) == 3 + 3 + 3  # a0..a2 + 3 安全终止 + 3 失败终止
    sw, tt = safe_win(g)
    # 每个 a_i 的 gamble 有失败分支，wait 通向 a_{i+1} 或失败终止：只有 3 个安全终止在 safe_win
    assert len(sw) == 3
    assert g.s0 not in sw
    assert tt.get(g.s0) is None


def test_s2_no_true_end_and_luck_inf() -> None:
    g = h.run_search(s2())
    dt, ds = dists(g)
    assert g.s0 not in dt  # 没有 true_end
    assert ds[g.s0] == 1  # gamble 成功
    assert proof(g).luck[g.s0] is None


def test_s2_classification() -> None:
    g = h.run_search(s2())
    res = doom_of(g)
    # a_i 都非注定（gamble 成功 → 安全终止）。失败终止都是注定的。
    # a0/a1/a2 的 gamble 失败：行为效果结束 → 结构型；a2 的 wait 跨第 3 格 → 超时型
    assert doom_summary(g, res) == [
        ("AC_a__gamble", "failure", "structural"),
        ("AC_a__gamble", "failure", "structural"),
        ("AC_a__gamble", "failure", "structural"),
        ("AC_a__wait", "success", "timeout"),
    ]
    # maxturns(失败终止) = 0 ≤ 限度，所以没有失控
    assert uncontrolled(g) == []


# ---------------------------------------------------------------- S3：陷阱后的注定


def s3(ticks: int, omen: bool = False) -> h.D:
    """SC_a：trap（耗 1，move_to SC_b，可带征兆）、finish（耗 1，end ED_safe）。SC_b：wait（耗 1）。

    trap 之后 b1(step1) → b2 → … → b_{ticks-1} → wait 进入第 ticks 格 → 失败终止。
    主图上 b1..b_{ticks-1} 与失败终止都是注定的；trap 边 s0→b1 是唯一的注定转移。
    r = b1 但 step 改为 0 = (SC_b, 0)：只能 wait 到 (SC_b, 1) = b1（主图已有，注定）→ r 注定，
    所以该转移是结构型，合成状态只有 r 一个。
    maxturns(b1) = 剩余的 wait 次数 = ticks - 1。
    """
    return h.mk(
        {
            "SC_a": [
                h.action("AC_a__trap", effects=[h.e_move("SC_b")], omen=omen),
                h.action("AC_a__finish", effects=[h.e_end("ED_safe")]),
            ],
            "SC_b": [h.action("AC_b__wait")],
        },
        ticks=ticks,
    )


def test_s3_doomed_nonterminal_and_synthetic() -> None:
    g = h.run_search(s3(5))
    _, ds = dists(g)
    doomed = set(g.nodes) - set(ds)
    # b1..b4（step 1..4）+ 失败终止
    assert len(doomed) == 5
    res = doom_of(g)
    assert doom_summary(g, res) == [("AC_a__trap", "success", "structural")]
    assert sum(g.view.act_synthetic_counts) == 1
    mt = proof(g).maxturns
    assert mt[h.find(g, scene="SC_b", step=1)] == 4


def test_s3_uncontrolled_when_longer_than_limit() -> None:
    g = h.run_search(s3(5))
    doom_of(g)
    # maxturns(b1)=4 > DOOM_TURN_LIMIT(3)，trap 无征兆 → 失控
    assert DOOM_TURN_LIMIT == 3
    unc = uncontrolled(g)
    assert [u.refs[0] for u in unc] == ["AC_a__trap"]
    assert len(unc[0].trace) == 1


def test_s3_not_uncontrolled_when_short_or_omen() -> None:
    g4 = h.run_search(s3(4))  # maxturns(b1) = 3 ≤ 3
    doom_of(g4)
    assert uncontrolled(g4) == []
    assert proof(g4).maxturns[h.find(g4, scene="SC_b", step=1)] == 3
    g5 = h.run_search(s3(5, omen=True))  # 有征兆
    doom_of(g5)
    assert uncontrolled(g5) == []


# ---------------------------------------------------------------- S4：纯时间造成的注定（超时型 2）


def s4(*, omen_last: bool = False, omen_wait: bool = False) -> h.D:
    """ticks=4。SC_a：walk（耗 1，→SC_b）。
    SC_b：cross（耗 2，→SC_c）、wait（耗 1，set_flag FL_rev=true，可带征兆）。
    SC_c：exit（耗 1，end ED_safe）。

    状态（flag f）：s0=(a,0,F)；b1=(b,1,F)；c3=(c,3,F)；安全终止 (c,4,F)；
    b2=(b,2,T)；b3=(b,3,T)；失败终止若干。
    - b1 cross → c3 → exit 安全；所以 b1、c3 非注定。
    - b2：cross 耗 2 进入第 4 格被 EV_last 结束，wait → b3；b3 的两个动作都落入失败 → b2、b3 注定。
    - 注定转移只有 b1 -wait-> b2。r = b2 的 step 改为 1 = (b,1,T)：不在主图。
      r 前推：cross → (c,3,T)（合成），exit → (c,4,T,安全终止)（合成）→ r 不注定 → 超时型。
      合成状态 3 个：r、(c,3,T)、安全终止。
    """
    return h.mk(
        {
            "SC_a": [h.action("AC_a__walk", effects=[h.e_move("SC_b")])],
            "SC_b": [
                h.action("AC_b__cross", time=2, effects=[h.e_move("SC_c")]),
                h.action("AC_b__wait", effects=[h.e_flag("FL_rev", True)], omen=omen_wait),
            ],
            "SC_c": [h.action("AC_c__exit", effects=[h.e_end("ED_safe")])],
        },
        ticks=4,
        omen_last=omen_last,
    )


def test_s4_synthetic_timeout() -> None:
    g = h.run_search(s4())
    res = doom_of(g)
    assert doom_summary(g, res) == [("AC_b__wait", "success", "timeout")]
    assert sum(g.view.act_synthetic_counts) == 3
    b1 = h.find(g, scene="SC_b", step=1, rev=False)
    assert next(iter(res.doom_transitions))[0] == b1


def test_s4_synthetic_budget() -> None:
    g = h.run_search(s4())
    n = len(g.nodes)
    with pytest.raises(BudgetExceeded):
        P.compute_properties(h.run_search(s4(), n + 2))
    P.compute_properties(h.run_search(s4(), n + 3))


def test_s4_synthetic_does_not_leak_into_graph() -> None:
    g = h.run_search(s4())
    before = (len(g.nodes), tuple(g.view.keys()))
    doom_of(g)
    assert (len(g.nodes), tuple(g.view.keys())) == before


def test_s4_timeout_silent_turns() -> None:
    # 手算 W：W(终止)=0，W(x)=max over 边 (有征兆 ? 0 : 1+W(t))。
    # 默认：b3 的两条边都直达终止且无征兆 → W(b3)=1；b2：cross 直达终止 1，wait→b3 1+1=2 → W(b2)=2。
    # 超时型转移 b1-wait->b2 本身无征兆、b2 未终止 → 贡献 W(b2)=2。
    g = h.run_search(s4())
    doom_of(g)
    assert g.timeout_silent == 2
    # EV_last 有征兆：b3 的两条边（触发 EV_last）都有征兆 → W(b3)=0；
    # b2：cross（EV_last）0，wait → 1+0=1 → W(b2)=1
    g2 = h.run_search(s4(omen_last=True))
    doom_of(g2)
    assert g2.timeout_silent == 1
    # 超时型转移自身有征兆（wait 的结果带征兆）→ 贡献 0
    g3 = h.run_search(s4(omen_wait=True))
    doom_of(g3)
    assert g3.timeout_silent == 0


# ---------------------------------------------------------------- S5 / S6：运气依赖度


def s5() -> h.D:
    """两连赌：SC_a g1（S→move_to SC_b，F→end ED_fail）；SC_b g2（S→end ED_true，F→end ED_fail）。

    L(T_true)=0，其余终止 ∞。L(b1)=min(max(0,∞), 1+0)=1；L(s0)=min(max(1,∞), 1+1)=2。
    """
    return h.mk(
        {
            "SC_a": [
                h.action(
                    "AC_a__g1",
                    check=["success", "failure"],
                    outcomes={"success": [h.e_move("SC_b")], "failure": [h.e_end("ED_fail")]},
                )
            ],
            "SC_b": [
                h.action(
                    "AC_b__g2",
                    check=["success", "failure"],
                    outcomes={"success": [h.e_end("ED_true")], "failure": [h.e_end("ED_fail")]},
                )
            ],
        }
    )


def s6(*, three: bool) -> h.D:
    """SC_a：g 有检定。两结果时 S、F 都 end ED_true；三结果时 partial 为 end ED_fail。

    两结果：子结点值 (0, 0)：min(max=0, 1+0)=0。
    三结果：(0, 0, ∞)：min(max=∞, 1+0)=1。
    """
    if three:
        return h.mk(
            {
                "SC_a": [
                    h.action(
                        "AC_a__g",
                        check=["success", "failure", "partial"],
                        outcomes={
                            "success": [h.e_end("ED_true")],
                            "failure": [h.e_end("ED_true")],
                            "partial": [h.e_end("ED_fail")],
                        },
                    )
                ]
            }
        )
    return h.mk(
        {
            "SC_a": [
                h.action(
                    "AC_a__g",
                    check=["success", "failure"],
                    outcomes={"success": [h.e_end("ED_true")], "failure": [h.e_end("ED_true")]},
                )
            ]
        }
    )


def test_luck_two_gambles() -> None:
    g = h.run_search(s5())
    lv = proof(g).luck
    assert lv[h.find(g, scene="SC_b", step=1)] == 1
    assert lv[g.s0] == 2


def test_luck_zero_when_every_answer_wins() -> None:
    g = h.run_search(s6(three=False))
    assert proof(g).luck[g.s0] == 0


def test_luck_three_outcomes() -> None:
    g = h.run_search(s6(three=True))
    assert proof(g).luck[g.s0] == 1


def test_luck_fault_leaf_counts_as_infinite() -> None:
    # S 分支 end ED_true，F 分支故障（叶子取 ∞）：L = min(max(0, ∞), 1 + 0) = 1
    d = h.mk(
        {
            "SC_a": [
                h.action(
                    "AC_a__g",
                    check=["success", "failure"],
                    outcomes={
                        "success": [h.e_end("ED_true")],
                        # exit_interrupt 在非打断场景 → F_NOT_IN_INTERRUPT
                        "failure": [{"type": "exit_interrupt"}],
                    },
                )
            ]
        }
    )
    g = h.run_search(d)
    assert [e.fault for e in g.view.edges(g.s0) if e.fault] == [F_NOT_IN_INTERRUPT]
    assert g.counts[0].faults == 1
    assert proof(g).luck[g.s0] == 1


# ---------------------------------------------------------------- S7：minimax 的 safe_min_turns


def s7() -> h.D:
    """ticks=6，所有行为耗 1。

    SC_a：probe（检定 S/F：S→SC_b，F→SC_c）、long（→SC_e）。
    SC_b fin 直接安全结束；SC_c crawl→SC_d，SC_d fin2 安全结束；
    SC_e more1→SC_f，SC_f more2→SC_g，SC_g fin3 安全结束。

    T(SC_b)=1，T(SC_d)=1，T(SC_c)=2；probe：1+max(1,2)=3（oracle 对抗取最坏）；
    T(SC_g)=1，T(SC_f)=2，T(SC_e)=3；long：1+3=4。玩家取最优：safe_min_turns = min(3,4) = 3。
    dist_safe[s0]（合作 oracle）= 1+1 = 2，用来区分 minimax 与最短路。
    """
    return h.mk(
        {
            "SC_a": [
                h.action(
                    "AC_a__probe",
                    check=["success", "failure"],
                    outcomes={"success": [h.e_move("SC_b")], "failure": [h.e_move("SC_c")]},
                ),
                h.action("AC_a__long", effects=[h.e_move("SC_e")]),
            ],
            "SC_b": [h.action("AC_b__fin", effects=[h.e_end("ED_safe")])],
            "SC_c": [h.action("AC_c__crawl", effects=[h.e_move("SC_d")])],
            "SC_d": [h.action("AC_d__fin2", effects=[h.e_end("ED_safe")])],
            "SC_e": [h.action("AC_e__more1", effects=[h.e_move("SC_f")])],
            "SC_f": [h.action("AC_f__more2", effects=[h.e_move("SC_g")])],
            "SC_g": [h.action("AC_g__fin3", effects=[h.e_end("ED_safe")])],
        },
        ticks=6,
    )


def test_safe_min_turns_minimax() -> None:
    g = h.run_search(s7())
    sw, tt = safe_win(g)
    assert g.s0 in sw
    assert tt[g.s0] == 3
    _, ds = dists(g)
    assert ds[g.s0] == 2


def test_safe_min_turns_none_when_not_safe_win() -> None:
    g = h.run_search(s2())
    _, tt = safe_win(g)
    assert g.s0 not in tt


# ---------------------------------------------------------------- S8：第 4 步提前结束 vs 超时


def s8() -> h.D:
    """ticks=4。SC_a：finish（耗 1，end ED_safe）、wait（耗 1）、
    snap（耗 1，end ED_fail，仅在已过 3 格后可见）。

    a0..a3 = (a, step 0..3)。a3 有三个行为：
    - finish → 安全终止；
    - snap：结局由行为效果在第 4 步产生（step 3+1=4，不处理格事件，ticks_crossed 为空）；
    - wait：step 到 4，处理第 4 格，EV_last 在第 7 步产生失败结局。
    snap 与 wait 的目标是同一个逻辑状态 (a, 4, fail)，但前者结构型、后者超时型 1：按边分类。
    """
    return h.mk(
        {
            "SC_a": [
                h.action("AC_a__finish", effects=[h.e_end("ED_safe")]),
                h.action("AC_a__wait"),
                h.action("AC_a__snap", effects=[h.e_end("ED_fail")], visible=h.c_clock("ge", 3)),
            ]
        },
        ticks=4,
    )


def test_early_end_at_step_four_is_structural() -> None:
    g = h.run_search(s8())
    res = doom_of(g)
    assert doom_summary(g, res) == [
        ("AC_a__wait", "success", "timeout"),
        ("AC_a__snap", "success", "structural"),
    ]
    a3 = h.find(g, scene="SC_a", step=3)
    assert all(k == a3 for k, _, _, _ in res.doom_transitions)
    # 两条边指向同一个终止状态
    targets = {
        e.target
        for k, a, tr, _ in res.doom_transitions
        for e in g.view.edges(k)
        if e.action == a and e.trace == tr
    }
    assert len(targets) == 1
    assert sum(g.view.act_synthetic_counts) == 0


def test_early_end_maxturns_and_safe() -> None:
    g = h.run_search(s8())
    mt = proof(g).maxturns
    assert mt[h.find(g, scene="SC_a", step=3)] == 1
    assert mt[g.s0] == 4
    sw, tt = safe_win(g)
    assert tt[g.s0] == 1  # 每个 a_i 都能 finish
    assert g.s0 in sw
    # 无 true_end
    assert proof(g).luck[g.s0] is None


# ---------------------------------------------------------------- 汇总入口


def test_compute_properties_s4() -> None:
    g = h.run_search(s4())
    P.compute_properties(g)
    assert g.timeout_silent == 2
    assert g.view.safe_turns(g.s0) == 3
    assert g.view.dist_true(g.s0) is None
    assert proof(g).luck[g.s0] is None
    assert sum(g.view.act_synthetic_counts) == 3
    assert uncontrolled(g) == []


def test_time_cost_capacity_and_large_distance() -> None:
    aid = "AC_a__finish"
    d = h.mk({"SC_a": [h.action(aid, time=6, effects=[h.e_end("ED_true")])]}, ticks=3, sps=2)
    sc, _ = h.build(d)
    assert not any(i.code == E_TIME_COST for i in static_checks(sc, h.PERMISSIVE_SCALE))
    g = h.run_search(d)
    assert dists(g)[0][g.s0] == 6
    for cost in (1 << 30, (1 << 30) + 1):
        d["scenes"][0]["actions"][0]["time_cost"] = cost
        g = h.run_search(d)
        dt, ds = dists(g)
        assert dt[g.s0] == ds[g.s0] == cost

    d["scenes"][0]["actions"][0]["time_cost"] = 1 << 30
    sc, _ = h.build(d)
    report, analysis = validate(sc, h.PERMISSIVE_SCALE, h.NO_METRICS, h.NullPlugin())
    assert analysis is None
    assert [(i.layer, i.refs) for i in report.issues if i.code == E_TIME_COST] == [("V3", [aid])]
