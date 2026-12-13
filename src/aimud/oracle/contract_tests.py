"""可复用的数值层契约检查：任何 ExactOracle 实现都可调用。"""

import itertools
import math
from collections import Counter
from collections.abc import Callable, Iterator

from aimud.contracts.constants import ADVANCE_DENOM, CHECK_DENOM, MAX_TIER_STEP, PROB_EPSILON_PCT
from aimud.contracts.enums import CostClass, Direction, DispClass, Intensity, Outcome, RiskLevel
from aimud.contracts.ids import RequirementTagId
from aimud.contracts.oracle import (
    ActorState,
    CheckQuery,
    CostQuery,
    DispositionQuery,
    ExactOracle,
    OracleAnswer,
)

Query = CheckQuery | CostQuery | DispositionQuery

_S, _F, _P = Outcome.success, Outcome.failure, Outcome.partial
_ALLOWED_SHAPES: tuple[tuple[Outcome, ...], ...] = (
    (_S,),
    (_S, _F),
    (_S, _P),
    (_S, _F, _P),
)
_ACTORS = (
    ActorState(tiers=()),
    ActorState(tiers=(0, 0)),
    ActorState(tiers=(4, 4)),
    ActorState(tiers=(0, 4, 2)),
)
_ACTION = "AC_probe__probe"
_TAG: RequirementTagId = "RQ_perception"


def _queries(actor: ActorState) -> Iterator[Query]:
    for risk, allowed in itertools.product(RiskLevel, _ALLOWED_SHAPES):
        yield CheckQuery(_TAG, risk, allowed, actor, _ACTION)
    for inten in Intensity:
        yield CostQuery("CS_probe", inten, actor, _ACTION, CostClass.CC_mind, False)
    for inten, d in itertools.product(Intensity, Direction):
        yield DispositionQuery(
            "DP_probe", d, inten, actor, _ACTION, DispClass.DC_folk, d == Direction.up, False
        )


def _declared(q: Query) -> set[OracleAnswer]:
    if isinstance(q, CheckQuery):
        return set(q.allowed)
    return set(range(MAX_TIER_STEP + 1))


def _label(q: Query) -> str:
    if isinstance(q, CheckQuery):
        shape = ",".join(o.value for o in q.allowed)
        return f"check[{q.risk.value};{shape}]"
    if isinstance(q, CostQuery):
        return f"cost[{q.intensity.value}]"
    return f"disp[{q.direction.value};{q.intensity.value}]"


def _sample(oracle: ExactOracle, q: Query) -> OracleAnswer:
    if isinstance(q, CheckQuery):
        return oracle.check(q)
    if isinstance(q, CostQuery):
        return oracle.cost(q)
    return oracle.disposition(q)


def _check_distribution(oracle: ExactOracle, q: Query, actor: ActorState) -> list[str]:
    tag = f"{_label(q)} actor={actor.tiers}"
    dist = oracle.distribution(q)
    out: list[str] = []
    answers = [a for a, _ in dist]
    if len(set(answers)) != len(answers):
        out.append(f"{tag}: distribution 含重复答案 {answers}")
    if set(answers) != _declared(q):
        out.append(f"{tag}: 支撑集合 {set(answers)} 不等于声明集合 {_declared(q)}")
    probs = [p for _, p in dist]
    if not all(math.isfinite(p) for p in probs):
        return [*out, f"{tag}: 概率含非有限值 {probs}"]
    denom = CHECK_DENOM if isinstance(q, CheckQuery) else ADVANCE_DENOM
    # ExactOracle 仅公开 float。精确匹配合法权重的投影，不对概率取整。
    grid = {w / denom: w for w in range(denom + 1)}
    total = 0
    for a, p in dist:
        if p not in grid:
            out.append(f"{tag}: 概率 {p} 不对应整数权重")
            continue
        weight = grid[p]
        if weight * 100 < PROB_EPSILON_PCT * denom:
            out.append(f"{tag}: 答案 {a!r} 概率 {p} < ε")
        total += weight
    if total != denom:
        out.append(f"{tag}: 权重总和 {total} 不等于 {denom}")
    return out


def _mixed_queries() -> list[Query]:
    actor = ActorState(tiers=(1, 2))
    return list(_queries(actor)) * 3


def check_oracle_contract(
    factory: Callable[[int], ExactOracle],
    *,
    seed: int = 0,
    samples: int = 10_000,
    tol: float = 0.02,
) -> list[str]:
    """返回违规描述列表；空列表表示通过。不会因被测实现抛异常而抛出。"""
    v: list[str] = []

    # 1. 分布合法性（所有 actor）
    for actor in _ACTORS:
        for q in _queries(actor):
            try:
                v.extend(_check_distribution(factory(seed), q, actor))
            except Exception as e:
                v.append(f"{_label(q)} actor={actor.tiers}: distribution 抛出 {e!r}")

    # 2. distribution 不得消耗随机数
    try:
        a, b = factory(seed), factory(seed)
        qs = _mixed_queries()
        for q in qs:
            before = a.numeric_state()
            a.distribution(q)
            if before != a.numeric_state() or a.applied():
                v.append("distribution 改变了次数或产生了修正记录")
        if [_sample(a, q) for q in qs] != [_sample(b, q) for q in qs]:
            v.append("distribution 消耗了随机数（调用前后抽样序列不同）")
    except Exception as e:
        v.append(f"检查 distribution 是否消耗随机数时抛出 {e!r}")

    # 3. 抽样冒烟
    base = ActorState(tiers=())
    for idx, q in enumerate(_queries(base)):
        try:
            oracle = factory(seed + idx)
            dist = oracle.distribution(q)
            declared = _declared(q)
            counts: Counter[OracleAnswer] = Counter()
            bad = False
            for trial in range(samples):
                oracle = factory(seed + idx + trial)
                ans = _sample(oracle, q)
                if ans not in declared or (
                    not isinstance(q, CheckQuery) and (type(ans) is not int)
                ):
                    v.append(f"{_label(q)}: 非法答案 {ans!r}")
                    bad = True
                    break
                counts[ans] += 1
            if bad:
                continue
            for ans, p in dist:
                freq = counts[ans] / samples
                if abs(freq - p) > tol:
                    v.append(
                        f"{_label(q)}: 答案 {ans!r} 经验频率 {freq:.4f}"
                        f" 与分布 {p:.4f} 相差超过 {tol}"
                    )
        except Exception as e:
            v.append(f"{_label(q)}: 抽样时抛出 {e!r}")

    # 4. 同种子可复现
    try:
        qs = _mixed_queries()
        r1 = [_sample(o, q) for o in [factory(seed)] for q in qs]
        r2 = [_sample(o, q) for o in [factory(seed)] for q in qs]
        if r1 != r2:
            v.append("同种子的两个实例对同一询问序列给出了不同答案")
    except Exception as e:
        v.append(f"检查可复现性时抛出 {e!r}")

    return v
