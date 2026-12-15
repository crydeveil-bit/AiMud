"""尾行半写能恢复，但已结束的损坏记录不能被当成免费请求。"""

import json
from pathlib import Path

import pytest

from aimud.contracts.pipeline import ContentPrefs
from aimud.llm import Completion, FakeLLMClient
from aimud.llm.budget import recover_balances


def _entry(**changes: object) -> bytes:
    row = {"run_id": "r", "spent_usd": 1, "pending_usd": 0.2, "reserved_usd": 0.3}
    return json.dumps(row | changes).encode()


@pytest.mark.parametrize(
    "partial",
    [b'{"event":"att', b'{"reserved_usd":0.', b'{"id":"\\u8dd1', b'{"ok":tru', b'{"id":"\xe8'],
)
def test_torn_attempt_keeps_held_money_and_can_be_appended(tmp_path: Path, partial: bytes):
    path = tmp_path / "run.audit"
    before = _entry() + b"\r\n"
    path.write_bytes(before + partial)
    assert recover_balances(path, "r") == (1.0, 0.5)
    assert path.read_bytes() == before
    assert next(tmp_path.glob("*.partial")).read_bytes() == partial
    with path.open("ab") as f:
        f.write(_entry(spent_usd=2.2, reserved_usd=0))
    assert recover_balances(path, "r") == (2.2, 0.2)
    assert path.read_bytes().endswith(b"}\n")
    assert recover_balances(path, "r") == (2.2, 0.2)


@pytest.mark.parametrize(
    "bad",
    [b'{"run_id":\n', b'{"run_id":}', b'{"bad":1}\n', _entry(spent_usd=-1), _entry(run_id="s")],
)
def test_complete_malformed_or_wrong_run_fails_closed(tmp_path: Path, bad: bytes):
    path = tmp_path / "run.audit"
    raw = _entry() + b"\n" + bad
    path.write_bytes(raw)
    with pytest.raises(ValueError):
        recover_balances(path, "r")
    assert path.read_bytes() == raw
    assert not list(tmp_path.glob("*.partial"))


def test_restore_call_log_with_torn_tail_and_no_double_charge(tmp_path: Path):
    client = FakeLLMClient([Completion("{}", cost_usd=0.01)], log_dir=tmp_path)
    client.generate_structured(
        ContentPrefs,
        run_id="r",
        layer="G7",
        tier="light",
        system_prompt="",
        user_prompt="",
        prompt_version="review.v1",
    )
    path = next(tmp_path.glob("*.jsonl"))
    original = path.read_bytes()
    path.write_bytes(original + b'{"run_id":"r')
    resumed = FakeLLMClient([], config=client.config)
    resumed.restore_run("r")
    resumed.restore_run("r")
    assert resumed.batch.total_usd == 0.01
    assert path.read_bytes() == original and resumed.logs == client.logs
