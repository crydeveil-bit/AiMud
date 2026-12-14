import json
from random import Random

import pytest

from aimud.contracts.archetypes.investigation import ChoicePoint
from aimud.contracts.hashing import stable_hash
from aimud.contracts.issues import M_BLIND_INFERENCE_FAIL, M_OPTION_LEAK
from aimud.llm import FakeLLMClient
from aimud.text_gates.blind_test import binomial_tail, run_paired_trials, wilson_lower
from aimud.text_gates.witness import Witness


def test_probabilities():
    assert binomial_tail(6, 9, 3) == pytest.approx((84 * 8 + 36 * 4 + 9 * 2 + 1) / 3**9)
    assert binomial_tail(5, 9, 3) > 0.05 > binomial_tail(6, 9, 3)
    assert binomial_tail(4, 9, 4) > 0.05 > binomial_tail(5, 9, 4)
    assert binomial_tail(9, 9, 4) == 4**-9
    assert wilson_lower(8, 9) == pytest.approx(0.5650002944)
    assert wilson_lower(0, 9) == pytest.approx(0)
    assert wilson_lower(9, 9) == pytest.approx(0.7008549516)


def _choice_point(cp_id, m, correct_idx):
    return ChoicePoint.model_validate(
        dict(
            id=cp_id,
            scene="SC_gate",
            stage="final",
            consume_flag="FL_used",
            infer_from=["CN_answer"],
            candidates=[
                dict(action=f"AC_gate__a{i}", value=f"private{i}", is_correct=i == correct_idx)
                for i in range(m)
            ],
        )
    )


@pytest.mark.parametrize("m", [3, 4, 5])
@pytest.mark.parametrize(
    ("seed", "cp_id", "correct_idx"),
    # 归档 CP_bag 的正确候选为索引 2，旧洗牌在 seed=1 时分布为 [6, 3, 0]。
    [(1, "CP_bag", 2), (1, "CP_crop", 2), (42, "CP_bag", 0), (0, "CP_final", 1)],
)
def test_balanced_positions_with_fixed_first_pick(m, seed, cp_id, correct_idx):
    cp = _choice_point(cp_id, m, correct_idx)
    labels = ("灰袋", "蓝袋", "白袋", "绿袋", "黄袋")[:m]
    witness = Witness(notes=(labels[correct_idx],), labels=labels)

    def choose(req):
        data = json.loads(req.user_prompt)
        return {"pick": data["options"].index(data["notes"][0]) if "notes" in data else 0}

    report = run_paired_trials(
        cp, witness, seed=seed, llm_client=FakeLLMClient(choose), run_id="balanced", workers=4
    )
    positions = [t.correct_position for t in report.trials]
    counts = [positions.count(i) for i in range(m)]
    assert len(positions) == 9 and max(counts) - min(counts) <= 1
    for trial in report.trials:
        assert sorted(trial.permutation) == list(range(m))
        assert trial.permutation[trial.correct_position] == correct_idx
        assert trial.options_only_pick == 0
    (summary,) = report.summaries
    assert summary.with_notes_hits == 9 and summary.options_only_hits == counts[0]
    assert summary.passed_inference and not summary.flagged_option_leak and not report.issues
    if m == 3:
        assert counts == [3, 3, 3] and summary.options_only_hits == 3


@pytest.mark.parametrize(
    ("hit", "control", "codes"),
    [
        (8, 2, []),
        (4, 2, [M_BLIND_INFERENCE_FAIL]),
        (9, 6, [M_OPTION_LEAK]),
        (9, 7, [M_OPTION_LEAK]),
        (9, 9, [M_BLIND_INFERENCE_FAIL, M_OPTION_LEAK]),
        (6, 5, [M_BLIND_INFERENCE_FAIL]),
        (7, 7, [M_BLIND_INFERENCE_FAIL, M_OPTION_LEAK]),
    ],
)
def test_paired(hit, control, codes):
    cp = _choice_point("CP_case", 3, 1)
    witness = Witness(notes=("水位刻痕在右边。",), labels=("开左门", "开右门", "开前门"))

    def callback(req):
        data = json.loads(req.user_prompt)
        i = (len(client.calls) - 1) // 2
        pos = data["options"].index("开右门")
        success = i < (hit if "notes" in data else control)
        return {"pick": pos if success else (pos + 1) % 3}

    client = FakeLLMClient(callback)
    report = run_paired_trials(cp, witness, seed=42, llm_client=client, run_id="r")
    summary = report.summaries[0]
    assert [i.code for i in report.issues] == codes
    assert (summary.with_notes_hits, summary.options_only_hits) == (hit, control)
    assert len(report.trials) == 9 and len(client.calls) == 18
    positions = [0, 1, 2] * 3
    Random(stable_hash(42, cp.id, "positions")).shuffle(positions)
    for i, trial in enumerate(report.trials):
        order = [0, 2]
        Random(stable_hash(42, cp.id, i)).shuffle(order)
        order.insert(positions[i], 1)
        assert trial.permutation == tuple(order)
        a, b = client.calls[2 * i : 2 * i + 2]
        options = [witness.labels[j] for j in order]
        assert json.loads(a.user_prompt) == {"notes": list(witness.notes), "options": options}
        assert json.loads(b.user_prompt) == {"options": options}
        for call in (a, b):
            assert call.tier == "mid" and call.layer == "G7"
            for token in ("CN_", "CP_", "AC_", "FL_", "SC_", "private", "is_correct", "conclusion"):
                assert token not in call.system_prompt + call.user_prompt


def test_pick_bound_is_enforced_by_l0():
    from aimud.llm import StructuredOutputError

    cp = _choice_point("CP_case", 4, 1)
    client = FakeLLMClient(lambda req: {"pick": 4})
    with pytest.raises(StructuredOutputError):
        run_paired_trials(
            cp, Witness((), ("东", "南", "西", "北")), seed=0, llm_client=client, run_id="r"
        )
    assert len(client.calls) == 4
