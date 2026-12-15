"""S1 单独覆盖 strong 的思考档位。仅检查本地 HTTP 桩、请求读集与 CLI。"""

import json
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest

from aimud.contracts.llm import LLMConfig, ProviderEndpoint
from aimud.contracts.meta import Catalog
from aimud.contracts.pipeline import GenSpec, TickPlan
from aimud.llm import DefaultLLMClient
from aimud.orchestrator import __main__ as cli
from aimud.orchestrator.checkpoints import Checkpoints
from aimud.orchestrator.diagnostics import replay, route
from aimud.orchestrator.meter import Meter
from aimud.orchestrator.pipeline import _input_hash

CATALOG = Path(__file__).parents[2] / "fixtures/catalog/v1.frozen.json"
S1 = "S1/intent.v1"


def _config(path, **changes):
    endpoint = ProviderEndpoint(
        adapter="openai_compatible",
        base_url="https://offline.invalid/v1",
        api_key_env="AIMUD_OFFLINE_EFFORT",
        model_id="offline",
        input_usd_per_mtok=0,
        output_usd_per_mtok=1,
        max_tokens=49152,
        thinking="enabled",
        reasoning_effort="high",
        stream=True,
    ).model_copy(update=changes)
    return LLMConfig(
        tiers={"strong": endpoint, "mid": endpoint},
        log_dir=str(path / "logs"),
        run_budget_usd=1,
        batch_budget_usd=1,
    )


def _response(reasoning):
    usage = {"prompt_tokens": 100, "completion_tokens": 20}
    if reasoning is not None:
        usage["completion_tokens_details"] = {"reasoning_tokens": reasoning}
    chunk = {
        "choices": [{"delta": {"content": '{"tick":1,"events":["EV_bell"]}'}}],
        "usage": usage,
    }
    return 200, b"data: " + json.dumps(chunk).encode() + b"\n\ndata: [DONE]\n\n"


def test_only_s1_request_and_generation_inputs_change(tmp_path, monkeypatch):
    monkeypatch.setenv("AIMUD_OFFLINE_EFFORT", uuid4().hex)
    catalog = Catalog.model_validate_json(CATALOG.read_bytes())
    spec = GenSpec(seed=1, scale="medium", difficulty="D2", catalog_version=catalog.version)
    s1_inputs = {}
    unaffected = {}
    for effort in (None, "high", "medium", "low"):
        directory = tmp_path / str(effort)
        directory.mkdir()
        # 可选思考量必须是输出总量内的整数，缺失或异常时不能猜测。
        transport = Mock(side_effect=[_response(n) for n in (12, None, 21, True, "secret")])
        config = _config(directory)
        client = DefaultLLMClient(config, transport=transport, s1_effort=effort)
        inputs = _input_hash(spec, catalog, client, "v2")
        meter = Meter(client, "test", Checkpoints(directory, inputs), engine="v2")
        for layer, tier, prompt in [
            ("G1", "strong", S1),
            ("G7", "strong", "M9/critic.v1"),
            ("G7", "strong", "M12a/confirm.v1"),
            ("G1", "strong", "G1/truth.v1"),
            ("G6", "mid", "G6/render.v2"),
        ]:
            meter.generate_structured(
                TickPlan,
                run_id="test",
                layer=layer,
                tier=tier,
                system_prompt="system",
                user_prompt="user",
                prompt_version=prompt,
            )
        payloads = [json.loads(call.args[0].data) for call in transport.call_args_list]
        assert payloads[0]["reasoning_effort"] == (effort or "high")
        assert all(p["reasoning_effort"] == "high" for p in payloads[1:])
        assert payloads[0]["max_tokens"] == 49152
        assert config.tiers["strong"].reasoning_effort == "high"
        assert client.batch.total_usd == 5 * 20 / 1e6
        rows = replay(directory)
        assert [e["reasoning_tokens"] for e in rows if "reasoning_tokens" in e] == [12]
        assert "secret" not in (directory / "events.jsonl").read_text(encoding="utf-8")
        requests = [(e["route_prompt_hash"], e["request"]) for e in rows if e["event"] == "request"]
        s1_inputs[effort] = (
            inputs,
            _input_hash(spec, catalog, client, "v2-four"),
            route(client, "strong", S1),
            *requests[0],
        )
        unaffected[effort] = (
            _input_hash(spec, catalog, client, "legacy"),
            meter.review_context([]),
            requests[1:],
        )
    assert s1_inputs[None] == s1_inputs["high"]
    for column in zip(*s1_inputs.values(), strict=True):
        assert len(set(column)) == 3
    assert all(r == unaffected[None] for r in unaffected.values())


@pytest.mark.parametrize(
    "command,engine,changes,ok",
    [
        ("compile", "v2", {}, True),
        ("batch", "v2-four", {}, True),
        ("compile", "legacy", {}, False),
        ("compile", "v2", {"thinking": "disabled"}, False),
        ("compile", "v2", {"adapter": "anthropic", "stream": False}, False),
    ],
)
def test_cli_effort_before_sending(tmp_path, monkeypatch, capsys, command, engine, changes, ok):
    path = tmp_path / "offline.json"
    path.write_text(_config(tmp_path, **changes).model_dump_json(), encoding="utf-8")
    execute = Mock()
    execute.return_value.status = "frozen"
    execute.return_value.pass_rate = 1.0
    monkeypatch.setattr(cli, "compile_scenario" if command == "compile" else "run_batch", execute)
    args = [
        command,
        "--engine",
        engine,
        "--llm-config",
        str(path),
        "--catalog",
        str(CATALOG),
        "--run-id",
        "offline",
        "--s1-effort",
        "medium",
    ]
    if ok:
        assert cli.main(args) == 0
        client = execute.call_args.kwargs["llm_client"]
        assert client.endpoint_for("strong", S1).reasoning_effort == "medium"
        assert client.endpoint_for("strong", "M9/critic.v1").reasoning_effort == "high"
    else:
        assert cli.main(args) == 2
        assert "--s1-effort" in capsys.readouterr().err
        execute.assert_not_called()
