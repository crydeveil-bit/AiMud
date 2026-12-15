"""无网络故障注入。固定传输成本上界为 10 USD，返回账单通常只有 3 USD。"""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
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
    FakeLLMClient,
    OpenAICompatibleAdapter,
    StructuredOutputError,
)
from aimud.llm.budget import resolve_output_limit, upper_cost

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


def call(client, run="a", retries=0, *, prompt="G6/render.v1", output_limit=None):
    return client.generate_structured(
        TickPlan,
        run_id=run,
        layer="G7" if prompt.startswith(("M12a/", "M8/patch", "M9/")) else "G6",
        tier="mid",
        max_retries=retries,
        prompt_version=prompt,
        system_prompt="system " + SECRET,
        user_prompt="test " + SECRET,
        output_limit=output_limit,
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


@pytest.mark.parametrize(
    "prompt,ceiling,requested,expected",
    [
        ("M12a/blind.v1", 65536, None, 2048),
        ("M12a/blind.v2", None, 8192, 2048),
        ("M12a/blind.v1", 1024, None, 1024),
        ("M12a/interactables.v1", 65536, None, 4096),
        ("M12a/spoiler.v1", None, None, 4096),
        ("G6/joint.v1", 16384, 32768, 16384),
        ("G6/render.v2", 65536, None, 32768),
        ("G6/render.v2", None, 16384, 16384),
        ("G6/joint.v1", 8192, None, 8192),
        ("M9/critic.v1", 32768, None, 16384),
        ("M9/critic.v1", None, None, 16384),
        ("M9/critic.v1", 8192, None, 8192),
        ("M8/patch.v2", 32768, None, 4096),
        ("M8/patch.v1", 32768, None, 32768),
        ("M8/structural.v1", 32768, None, 32768),
        ("S1/intent.v1", None, None, 32768),
        ("S1/intent.v1", 8192, None, 8192),
        ("S1/intent.v1", 65536, None, 65536),
        ("M12a/blindness.v1", None, None, 8192),
    ],
)
def test_fake_reserves_actual_limit_across_l0(tmp_path, prompt, ceiling, requested, expected):
    cfg = config(tmp_path, max_tokens=ceiling, output_usd_per_mtok=2)
    client = FakeLLMClient([{}, VALID], config=cfg)
    assert call(client, retries=1, prompt=prompt, output_limit=requested).attempts == 2
    assert [req.output_limit for req in client.calls] == [expected, expected]
    events = client.last_call_events()
    assert [row["event"] for row in events] == ["reserved", "attempt"] * 2
    assert {row["output_limit"] for row in events} == {expected}
    assert {row["estimate_usd"] for row in events} == {expected * 2 / 1e6}
    assert cfg.tiers["mid"].max_tokens == ceiling


@pytest.mark.parametrize(
    "ceiling,requested,expected",
    [
        (32768, None, [4096, 8192, 16384, 16384]),
        (None, 12000, [4096, 8192, 12000, 12000]),
        (6000, 8192, [4096, 6000, 6000, 6000]),
        (32768, 2048, [2048] * 4),
    ],
)
def test_text_patch_truncation_raises_only_this_call_limit(tmp_path, ceiling, requested, expected):
    cfg = config(tmp_path, max_tokens=ceiling, input_usd_per_mtok=1, output_usd_per_mtok=2)
    transport = Mock(side_effect=[ok(finish="length")] * 3 + [ok(), ok()])
    client = DefaultLLMClient(cfg, transport=transport)
    response = call(client, retries=3, prompt="M8/patch.v2", output_limit=requested)
    assert response.attempts == 4
    assert all("output_truncated" in row.error_summary for row in response.logs[:-1])
    events = read_audit(tmp_path)
    assert [e["output_limit"] for e in events if e["event"] == "attempt"] == expected
    held = [e for e in events if e["event"] == "reserved"]
    for row, sent, limit in zip(held, transport.call_args_list, expected, strict=True):
        data = sent.args[0].data
        assert json.loads(data)["max_tokens"] == row["output_limit"] == limit
        assert row["estimate_usd"] == upper_cost(cfg.tiers["mid"], len(data), limit)
    call(client, prompt="M8/patch.v2")
    assert json.loads(transport.call_args.args[0].data)["max_tokens"] == 4096
    assert cfg.tiers["mid"].max_tokens == ceiling


@pytest.mark.parametrize(
    "prompt,thinking,first,second",
    [
        ("M8/patch.v2", None, 4096, 8192),
        ("M8/patch.v2", "enabled", 16384, 24576),
        ("M12a/blind.v1", "enabled", 8192, 12288),
    ],
)
def test_only_explicit_truncation_upgrades_limit(tmp_path, prompt, thinking, first, second):
    transport = Mock(side_effect=[ok("{"), ok(finish="max_tokens"), ok("{}"), ok()])
    cfg = config(tmp_path, max_tokens=32768, output_usd_per_mtok=2, thinking=thinking)
    client = DefaultLLMClient(cfg, transport=transport)
    call(client, retries=3, prompt=prompt)
    limits = [json.loads(t.args[0].data)["max_tokens"] for t in transport.call_args_list]
    assert limits == [first, first, second, second]


@pytest.mark.parametrize(
    "prompt,thinking,ceiling,requested,limits",
    [
        ("M12a/blind.v1", None, 32768, None, [2048, 4096, 8192]),
        ("M12a/blind.v1", "disabled", 3000, None, [2048, 3000, 3000]),
        ("M12a/blind.v1", "enabled", 32768, None, [8192, 12288, 12288]),
        ("M12a/blind.v1", "enabled", 9000, 8500, [8192, 8500, 8500]),
        ("M12a/blind.v1", "enabled", 6000, 8000, [6000] * 3),
        ("M8/patch.v2", "enabled", 32768, None, [16384, 24576, 32768]),
        ("M8/patch.v2", "enabled", 32768, 26000, [16384, 24576, 26000]),
        ("M8/patch.v2", "enabled", 12000, None, [12000] * 3),
        ("M8/patch.v2", "enabled", 32768, 7000, [7000] * 3),
        ("M9/critic.v1", None, 32768, 26000, [16384, 24576, 26000]),
        ("M9/critic.v1", None, 18000, None, [16384, 18000, 18000]),
    ],
)
def test_review_truncation_stays_in_budget_and_resets(
    tmp_path, prompt, thinking, ceiling, requested, limits
):
    cfg = config(tmp_path, max_tokens=ceiling, output_usd_per_mtok=2, thinking=thinking)
    transport = Mock(side_effect=[ok(finish="length"), ok(finish="max_tokens"), ok(), ok()])
    client = DefaultLLMClient(cfg, transport=transport)
    call(client, retries=2, prompt=prompt, output_limit=requested)
    call(client, prompt=prompt)
    held = [r for r in read_audit(tmp_path) if r["event"] == "reserved"]
    reset = resolve_output_limit(cfg.tiers["mid"], prompt)
    assert [r["output_limit"] for r in held] == [*limits, reset]
    for reservation, sent in zip(held, transport.call_args_list, strict=True):
        limit = json.loads(sent.args[0].data)["max_tokens"]
        assert limit == reservation["output_limit"]
        assert reservation["estimate_usd"] == limit * 2 / 1e6


def test_medium_blind_empty_truncations_remain_bounded_and_fail_closed(tmp_path):
    archive = Path(__file__).resolve().parents[2] / "docs/reports/live-compile-2026-12-14"
    events = (archive / "v2-live-medium-s1/events.jsonl").read_bytes().splitlines()
    rows = [json.loads(line) for line in events]
    (failed,) = [row["request"] for row in rows if row["event"] == "call_failed"]
    history = [row for row in rows if row.get("request") == failed]
    request = next(row for row in history if row["event"] == "request")
    assert (request["scope"], request["group"]) == ("CP_crop", "notes")
    attempts = [row for row in history if row.get("phase") == "attempt"]
    assert [row["output_limit"] for row in attempts] == [2048, 4096, 4096, 4096]
    assert all(row["output_length"] == 0 and row["finish_reason"] == "length" for row in attempts)
    # 重放空正文截断，即使新档也不足时仍以失败退出，不得计入一次有效作答。
    transport = Mock(side_effect=[ok("", finish=row["finish_reason"]) for row in attempts])
    cfg = config(tmp_path, max_tokens=32768, output_usd_per_mtok=2, thinking="enabled")
    client = DefaultLLMClient(cfg, transport=transport)
    with pytest.raises(StructuredOutputError, match="output_truncated"):
        call(client, retries=10, prompt=request["prompt"])
    limits = [json.loads(sent.args[0].data)["max_tokens"] for sent in transport.call_args_list]
    assert limits == [8192, 12288, 12288, 12288]
    assert client.batch.reserved["a"] == client.pending_usd("a") == 0


def test_s2_first_patch_replays_two_truncations_and_one_schema_failure(tmp_path):
    archive = Path(__file__).resolve().parents[2] / "docs/reports/live-compile-2026-12-14"
    events = (archive / "v4-live-medium-s2-probe/events.jsonl").read_bytes().splitlines()
    rows = [json.loads(line) for line in events]
    first = next(r for r in rows if r.get("prompt") == "M8/patch.v2")
    attempts = [
        r for r in rows if r.get("request") == first["request"] and r.get("phase") == "attempt"
    ]
    assert [r["finish_reason"] for r in attempts] == ["length", "stop", "length", "stop"]
    assert [r["status"] for r in attempts] == ["schema_retry"] * 3 + ["ok"]
    for r in attempts[::2]:
        assert r["reasoning_tokens"] == r["output_limit"] == 16384 and not r["output_length"]
    # 第二次只知道未过结构校验。用缺字段代替未归档的原文，不能因此升档。
    transport = Mock(
        side_effect=[
            ok(content, finish=r["finish_reason"])
            for content, r in zip(["", "{}", "", VALID], attempts, strict=True)
        ]
    )
    cfg = config(tmp_path, max_tokens=32768, output_usd_per_mtok=2, thinking="enabled")
    client = DefaultLLMClient(cfg, transport=transport)
    assert call(client, retries=3, prompt=first["prompt"]).attempts == 4
    held = [r for r in read_audit(tmp_path) if r["event"] == "reserved"]
    assert [r["output_limit"] for r in held] == [16384, 24576, 24576, 32768]
    assert client.batch.reserved["a"] == client.pending_usd("a") == 0


def test_medium_v2_thinking_initial_limits_cover_observed_successes(tmp_path):
    archive = Path(__file__).resolve().parents[2] / "docs/reports/live-compile-2026-12-14"
    events = (archive / "v2-live-medium-s1-v2/events.jsonl").read_bytes().splitlines()
    rows = [json.loads(line) for line in events]
    requests = {r["request"]: r for r in rows if r["event"] == "request"}
    endpoint = config(tmp_path, thinking="enabled", max_tokens=32768).tiers["mid"]
    for prompt, old_limit in [("M12a/blind.v1", 4096), ("M8/patch.v2", 8192)]:
        largest = max(
            r["output_tokens"]
            for r in rows
            if r["event"] == "attempt"
            and r["status"] == "ok"
            and requests[r["request"]]["prompt"] == prompt
        )
        assert old_limit < largest <= resolve_output_limit(endpoint, prompt)


@pytest.mark.parametrize(
    "prompt,thinking,budget",
    [
        ("M8/patch.v2", None, 0.01),
        ("M8/patch.v2", "enabled", 0.04),
        ("M12a/blind.v1", "enabled", 0.02),
    ],
)
def test_larger_retry_rechecks_budget_before_sending(tmp_path, prompt, thinking, budget):
    cfg = config(tmp_path, run=budget, max_tokens=32768, output_usd_per_mtok=2, thinking=thinking)
    transport = Mock(return_value=ok(finish="length"))
    client = DefaultLLMClient(cfg, transport=transport)
    with pytest.raises(BudgetLimitExceeded):
        call(client, retries=3, prompt=prompt)
    transport.assert_called_once()
    assert [r.status for r in client.last_call_logs()] == ["schema_retry", "budget_abort"]
    assert client.batch.reserved["a"] == client.pending_usd("a") == 0


@pytest.mark.parametrize("limit", [True, False, -1, 0, 0.5, "2048"])
def test_invalid_limit_rejected_before_reservation(tmp_path, limit):
    transport = Mock()
    client = DefaultLLMClient(config(tmp_path), transport=transport)
    with pytest.raises(ValueError, match="output_limit"):
        call(client, output_limit=limit)
    transport.assert_not_called()
    assert not client.last_call_events() and not client.batch.reserved


def test_g6_limit_applies_to_thinking_and_all_wire_modes(tmp_path):
    cfg = config(
        tmp_path,
        max_tokens=65536,
        input_usd_per_mtok=1,
        output_usd_per_mtok=2,
        thinking="enabled",
        reasoning_effort="high",
        stream=True,
    )
    transport = Mock(side_effect=[(400, b""), (400, b""), ok()])
    client = DefaultLLMClient(cfg, transport=transport)
    call(client, prompt="G6/joint.v1")
    wires = [r for r in client.last_call_events() if r["event"] == "reserved"]
    assert [r["mode"] for r in wires] == ["tools_raw", "tools_simplified", "json_object"]
    for row, sent in zip(wires, transport.call_args_list, strict=True):
        data = sent.args[0].data
        payload = json.loads(data)
        assert payload["thinking"] == {"type": "enabled"}
        assert payload["reasoning_effort"] == "high" and payload["stream"] is True
        assert payload["max_tokens"] == row["output_limit"] == 32768
        assert row["estimate_usd"] == upper_cost(cfg.tiers["mid"], len(data), 32768)
    assert cfg.tiers["mid"].max_tokens == 65536


def test_anthropic_uses_single_call_limit_for_wire_and_reservation(tmp_path):
    cfg = config(tmp_path, adapter="anthropic", max_tokens=32768, output_usd_per_mtok=2)
    response = {
        "content": [{"type": "tool_use", "input": json.loads(VALID)}],
        "usage": {"input_tokens": 3, "output_tokens": 2},
        "stop_reason": "tool_use",
    }
    transport = Mock(return_value=(200, json.dumps(response).encode()))
    client = DefaultLLMClient(cfg, transport=transport)
    call(client, prompt="M12a/spoiler.v1", output_limit=3072)
    data = transport.call_args.args[0].data
    wire = client.last_call_events()[0]
    assert json.loads(data)["max_tokens"] == wire["output_limit"] == 3072
    assert wire["estimate_usd"] == upper_cost(cfg.tiers["mid"], len(data), 3072)


@pytest.mark.parametrize("thinking,limit", [(None, 2048), ("enabled", 8192)])
def test_four_blind_calls_fit_shared_budget_and_fifth_cannot_send(tmp_path, thinking, limit):
    barrier = Barrier(5, timeout=5)
    release = Event()

    def transport(req, timeout):
        assert json.loads(req.data)["max_tokens"] == limit
        barrier.wait()
        assert release.wait(5)
        return ok()

    budget = 4 * limit * 2 / 1e6
    cfg = config(
        tmp_path,
        run=budget,
        batch=budget,
        max_tokens=65536,
        output_usd_per_mtok=2,
        thinking=thinking,
    )
    client = DefaultLLMClient(cfg, transport=transport)
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = [pool.submit(call, client, prompt="M12a/blind.v1") for _ in range(4)]
        try:
            barrier.wait()
            assert client.batch.reserved["a"] == budget
            assert client.batch.remaining(cfg, "a") == (0, 0)
            with pytest.raises(BudgetLimitExceeded):
                call(client, prompt="M12a/blind.v1")
        finally:
            release.set()
        assert all(t.result().attempts == 1 for t in tasks)
    assert cfg.tiers["mid"].max_tokens == 65536
    assert client.batch.reserved["a"] == client.pending_usd("a") == 0
    assert client.batch.total_usd == 4 * 3 * 2 / 1e6
    held = [e for e in read_audit(tmp_path) if e["event"] == "reserved"]
    assert [r["output_limit"] for r in held] == [limit] * 4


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
    assert json.loads(sent[0])["max_tokens"] == wire["output_limit"] == 32768
    assert wire["estimate_usd"] == upper_cost(cfg.tiers["mid"], len(sent[0]), 32768)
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
