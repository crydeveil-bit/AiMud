"""无网络故障注入。固定传输成本上界为 10 USD，返回账单通常只有 3 USD。"""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import Mock
from uuid import uuid4

import pytest

from aimud.contracts.llm import BudgetLimitExceeded, LLMCallLog, LLMConfig, ProviderEndpoint
from aimud.contracts.pipeline import TickPlan
from aimud.llm import (
    AdapterError,
    BatchBudget,
    DefaultLLMClient,
    OpenAICompatibleAdapter,
    StructuredOutputError,
)
from aimud.llm.budget import upper_cost

KEY_ENV = "AIMUD_TEST_BUDGET_KEY"
SECRET = uuid4().hex
VALID = json.dumps({"tick": 1, "events": ["EV_bell"]})


@pytest.fixture(autouse=True)
def credential(monkeypatch):
    monkeypatch.setenv(KEY_ENV, SECRET)


def config(path, *, run=100, batch=100, **overrides):
    endpoint = ProviderEndpoint(
        adapter="openai_compatible",
        base_url="https://offline.invalid/v1",
        api_key_env=KEY_ENV,
        model_id="local",
        input_usd_per_mtok=0,
        output_usd_per_mtok=1_000_000,
        max_tokens=10,
    ).model_copy(update=overrides)
    return LLMConfig(
        tiers={"mid": endpoint}, run_budget_usd=run, batch_budget_usd=batch, log_dir=str(path)
    )


def call(client, run="a", retries=0):
    return client.generate_structured(
        TickPlan,
        run_id=run,
        layer="G6",
        tier="mid",
        max_retries=retries,
        prompt_version="G6/render.v1",
        system_prompt="system " + SECRET,
        user_prompt="test " + SECRET,
    )


def ok(content=VALID, finish="stop", billed=3):
    return 200, json.dumps(
        {
            "choices": [{"message": {"content": content}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 333, "completion_tokens": billed},
        }
    ).encode()


def read_audit(directory):
    return [
        json.loads(line)
        for path in directory.glob("*.audit")
        for line in path.read_text().splitlines()
    ]


def test_transport_does_not_hold_batch_lock_and_exceptions_belong_to_caller(tmp_path):
    # 两个请求必须能同时进 transport。第三个在前两者返回前因两个预占立即被拒。
    barrier = Barrier(3, timeout=5)
    release = Event()

    def transport(req, timeout):
        barrier.wait()
        assert release.wait(5)
        return ok()

    client = DefaultLLMClient(config(tmp_path, run=20), transport=transport)

    def worker():
        response = call(client)
        assert response.logs == client.last_call_logs()
        return response.logs[0].call_id, client.last_call_events()

    with ThreadPoolExecutor(max_workers=3) as pool:
        active = [pool.submit(worker) for _ in range(2)]
        try:
            barrier.wait()
            assert client.batch.reserved["a"] == 20
            assert client.batch.total_usd == 0
            with pytest.raises(BudgetLimitExceeded):
                call(client)
            (abort,) = client.last_call_logs()
            assert abort.status == "budget_abort"
        finally:
            release.set()
        results = [future.result() for future in active]
    assert len({key for key, _ in results} | {abort.call_id}) == 3
    for key, events in results:
        assert [row["event"] for row in events] == ["reserved", "attempt"]
        assert {row["call_id"] for row in events} == {key}
    assert client.batch.reserved["a"] == client.pending_usd("a") == 0
    assert client.batch.total_usd == client.batch.runs["a"] == 6
    assert client.batch.remaining(client.config, "a") == (14, 94)
    file = next(tmp_path.glob("*.jsonl"))
    assert [
        LLMCallLog.model_validate_json(line) for line in file.read_bytes().splitlines()
    ] == client.logs


@pytest.mark.parametrize("run,second", [(10, "a"), (100, "b")])
def test_shared_atomic_reservation_stops_other_client_then_releases(tmp_path, run, second):
    entered = Event()
    release = Event()

    def transport(req, timeout):
        entered.set()
        assert release.wait(5)
        return ok()

    shared = BatchBudget()
    cfg = config(tmp_path, run=run, batch=100 if run == 10 else 10)
    first = DefaultLLMClient(cfg, transport=transport, batch=shared)
    other = Mock(return_value=ok())
    client = DefaultLLMClient(cfg, transport=other, batch=shared)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(call, first)
        try:
            assert entered.wait(5)
            with pytest.raises(BudgetLimitExceeded):
                call(client, second)
            assert other.call_count == 0
        finally:
            release.set()
        assert task.result().total_cost_usd == 3
    # 有 7 元余额，仍不能发上界为 10 元的请求。
    with pytest.raises(BudgetLimitExceeded):
        call(client, second)
    assert other.call_count == 0
    assert shared.total_usd == 3


def test_usage_and_l0_retries_reserve_independently(tmp_path):
    transport = Mock(return_value=ok("{}", finish="length"))
    client = DefaultLLMClient(config(tmp_path, run=12), transport=transport)
    with pytest.raises(BudgetLimitExceeded):
        call(client, retries=3)
    assert transport.call_count == 1
    assert [r.status for r in client.last_call_logs()] == ["schema_retry", "budget_abort"]
    assert [e.get("finish_reason") for e in read_audit(tmp_path)] == [None, "length", None]
    assert client.batch.total_usd == 3 and client.pending_usd("a") == 0


def test_http_retry_keeps_lost_usage_pending_and_resume_is_idempotent(tmp_path):
    transport = Mock(side_effect=[TimeoutError(SECRET), ok()])
    cfg = config(tmp_path, batch=19)
    client = DefaultLLMClient(cfg, transport=transport)
    client._adapters["openai_compatible"] = OpenAICompatibleAdapter(transport, sleep=lambda _: None)
    with pytest.raises(BudgetLimitExceeded):
        call(client)
    assert transport.call_count == 1
    assert client.batch.total_usd == 0 and client.pending_usd("a") == 10
    assert [e["event"] for e in client.last_call_events()] == [
        "reserved",
        "transport_failure",
        "attempt",
    ]
    assert client.last_call_events()[1]["failure"] == "timeout"
    for path in (tmp_path, tmp_path / "moved"):
        new = DefaultLLMClient(config(path, batch=19), transport=transport)
        for _ in range(2):
            new.restore_run("a")
            if path != tmp_path:
                new.restore_pending("a", client.pending_usd("a"))
        assert new.pending_usd("a") == 10
        with pytest.raises(BudgetLimitExceeded):
            call(new, "b")
        assert new.batch.total_usd == 0
    assert transport.call_count == 1


def test_transport_modes_and_downgrades_are_auditable_without_inputs(tmp_path):
    transport = Mock(side_effect=[(400, b""), (429, b""), ok(f'{{"data":"{SECRET}"oops}}', SECRET)])
    client = DefaultLLMClient(config(tmp_path, run=10), transport=transport)
    client._adapters["openai_compatible"] = OpenAICompatibleAdapter(transport, sleep=lambda _: None)
    with pytest.raises(StructuredOutputError):
        call(client)
    history = read_audit(tmp_path)
    assert [e["mode"] for e in history if e["event"] == "reserved"] == [
        "tools_raw",
        "tools_simplified",
        "tools_simplified",
    ]
    assert [e["http_status"] for e in history if e["event"] == "transport_failure"] == [400, 429]
    last = history[-1]
    assert last["wire"] == 3 and last["http_retry"] == 1 and last["attempt"] == 1
    assert last["response_format"] == "json" and last["finish_reason"] == "other"
    assert last["parse_error"] == "JSONDecodeError" and last["parse_position"] > 0
    assert last["pending_usd"] == 0 and last["spent_usd"] == 3
    assert all(SECRET not in p.read_text() for p in tmp_path.iterdir())


@pytest.mark.parametrize(
    ("body", "kind"),
    [
        (b"", "empty_sse"),
        (b"data: [DONE]\n\n", "invalid_sse"),
        (b'data: {"oops":\n\n', "JSONDecodeError"),
        (b'{"choices": []}', "missing_usage"),
    ],
)
def test_no_usage_after_send_is_never_a_free_retry(tmp_path, body, kind):
    client = DefaultLLMClient(
        config(tmp_path, run=10, stream=True), transport=Mock(return_value=(200, body))
    )
    with pytest.raises(AdapterError):
        call(client)
    assert read_audit(tmp_path)[-1]["parse_error"] == kind
    assert client.pending_usd("a") == 10 and client.last_call_logs()[0].cost_usd == 0
    with pytest.raises(BudgetLimitExceeded):
        call(client)
    restored = DefaultLLMClient(client.config, transport=Mock())
    restored.restore_run("a")
    assert restored.pending_usd("a") == 10


def test_billable_bad_envelope_records_actual_usage(tmp_path):
    body = json.dumps(
        {"usage": {"prompt_tokens": 40, "completion_tokens": 3}, "choices": []}
    ).encode()
    client = DefaultLLMClient(config(tmp_path, run=10), transport=Mock(return_value=(200, body)))
    with pytest.raises(AdapterError):
        call(client)
    assert client.batch.total_usd == 3 and client.pending_usd("a") == 0
    assert client.last_call_logs()[0].input_tokens == 40


def test_crash_after_sending_keeps_reservation_and_actual_wire_bound(tmp_path):
    sent = []

    def send(req, timeout):
        sent.append(req.data)
        assert read_audit(tmp_path)[-1]["event"] == "reserved"
        return ok()

    cfg = config(tmp_path, input_usd_per_mtok=5, max_tokens=None, output_usd_per_mtok=2)
    client = DefaultLLMClient(cfg, transport=send)
    call(client)
    wire = read_audit(tmp_path)[0]
    assert json.loads(sent[0])["max_tokens"] == wire["output_limit"] == 8192
    assert wire["estimate_usd"] == upper_cost(cfg.tiers["mid"], len(sent[0]), 8192)
    assert wire["estimate_usd"] > len(sent[0]) * 5 / 1e6
    # 仅保留发送前落盘的预占，模拟进程丢失。
    next(tmp_path.glob("*.audit")).write_text(json.dumps(wire) + "\n")
    next(tmp_path.glob("*.jsonl")).unlink()
    resumed = DefaultLLMClient(cfg, transport=send)
    resumed.restore_run("a")
    assert resumed.pending_usd("a") == wire["estimate_usd"]
    assert resumed.batch.total_usd == 0


def test_success_after_lost_usage_keeps_unknown_exposure_separate(tmp_path):
    transport = Mock(side_effect=[TimeoutError(SECRET), ok()])
    client = DefaultLLMClient(config(tmp_path, run=20), transport=transport)
    client._adapters["openai_compatible"] = OpenAICompatibleAdapter(transport, sleep=lambda _: None)
    assert call(client).total_cost_usd == client.batch.total_usd == 3
    assert client.pending_usd("a") == 10
    assert client.batch.remaining(client.config, "a") == (7, 87)
    last = client.last_call_events()[-1]
    assert last["wire"] == 2 and last["status"] == "ok" and last["uncertain"] is True
    assert last["spent_usd"] == 3 and last["pending_usd"] == 10


def test_provider_exceeding_declared_limit_is_charged_and_flagged(tmp_path):
    transport = Mock(return_value=ok(billed=11))
    client = DefaultLLMClient(config(tmp_path, run=10), transport=transport)
    assert call(client).total_cost_usd == 11
    assert client.last_call_events()[-1]["above_estimate"] is True
    assert client.batch.remaining(client.config, "a") == (-1, 89)
    with pytest.raises(BudgetLimitExceeded):
        call(client)
    assert transport.call_count == 1


def test_zero_price_inflight_request_is_still_active(tmp_path):
    def transport(req, timeout):
        with pytest.raises(RuntimeError, match="运行中"):
            client.restore_run("a")
        return ok()

    client = DefaultLLMClient(config(tmp_path, output_usd_per_mtok=0), transport=transport)
    assert call(client).total_cost_usd == 0
    client.restore_run("a")
    assert len(client.logs) == 1
