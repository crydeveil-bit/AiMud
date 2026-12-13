"""A3-C5：一次展开按实际答案叶计数，含故障和相同后继。"""

from unittest.mock import patch

import interp_helpers as h
import pytest

import aimud.interpreter as interp
from aimud.contracts.enums import Outcome
from aimud.contracts.interpreter_api import BranchLimitExceeded
from aimud.contracts.issues import F_ITEM_RANGE
from aimud.contracts.state import logical_key

A = "AC_a__try"


def test_limit_counts_query_free_leaf() -> None:
    d = h.base()
    h.add_actions(d, "SC_a", h.display(A))
    sc, idx = h.build(d)
    s = interp.initial_state(sc, idx)
    (leaf,) = interp.successors(sc, idx, s, A, branch_limit=1)
    assert leaf.trace == ()
    with pytest.raises(BranchLimitExceeded) as exc:
        interp.successors(sc, idx, s, A, branch_limit=0)
    assert exc.value.args == ((),)


def test_256_equal_successors_and_257th_fault_across_events() -> None:
    d = h.base()
    # success 使两个事件依次询问各四次，代价已饱和。failure 只产生一个故障叶。
    h.add_actions(
        d,
        "SC_a",
        h.action(
            A,
            check=["success", "failure"],
            effects=[h.e_grant("KN_a")],
            outcomes={"failure": h.block(effects=[h.e_take("IT_key")])},
        ),
        h.action("AC_a__pass", effects=[h.e_grant("KN_a")]),
    )
    for eid in ("EV_one", "EV_two"):
        h.add_events(d, h.event(eid, when=h.c_has("KN_a"), cost=["CS_s"] * 4))
    sc, idx = h.build(d)
    s = interp.initial_state(sc, idx)
    leaves = interp.successors(sc, idx, s, "AC_a__pass", branch_limit=256)
    assert len(leaves) == len({b.trace for b in leaves}) == 256
    assert all(b.result and not b.result.log.modifiers_applied for b in leaves)
    assert len({logical_key(b.result.state) for b in leaves if b.result}) == 1
    branches = interp.successors(sc, idx, s, A, branch_limit=257)
    assert len(branches) == 257
    last = branches[-1]
    assert last.fault and last.fault.code == F_ITEM_RANGE
    assert last.trace == ((f"check:{A}", Outcome.failure),)
    with pytest.raises(BranchLimitExceeded) as exc:
        interp.successors(sc, idx, s, A, branch_limit=256)
    assert exc.value.args == (last.trace,)

    # 更小的上限用调用次数证明越界即停，不能收集完整棵树后才判断。
    with patch("aimud.interpreter._core.step", wraps=interp.step) as counted:
        with pytest.raises(BranchLimitExceeded) as exc:
            interp.successors(sc, idx, s, A, branch_limit=3)
        assert counted.call_count == 4
    assert exc.value.args == (branches[3].trace,)
