"""批量统计用离线编译结果固定每个分支的费用与归因。"""

import json
from pathlib import Path

import pytest

from aimud.contracts import issues as codes
from aimud.contracts.constants import SEED_MAX
from aimud.contracts.meta import Catalog
from aimud.contracts.pipeline import GenSpec, RecentSeedTuple, content_digest
from aimud.llm import Completion, FakeLLMClient
from aimud.orchestrator import __main__ as cli
from aimud.orchestrator import batch
from aimud.orchestrator.meter import restore_cost
from aimud.orchestrator.result import CompileResult
from aimud.seeder import sample_seed_card
from compiler.sample import respond

CATALOG_PATH = Path(__file__).parents[2] / "fixtures/catalog/v1.frozen.json"
CATALOG = Catalog.model_validate_json(CATALOG_PATH.read_bytes())
SPEC = GenSpec.model_validate(dict(seed=1, scale="small", difficulty="D2", catalog_version="v1"))


def compile_stub(spec, *, run_id, **kwargs):
    assert isinstance(kwargs["llm_client"], FakeLLMClient)
    return CompileResult(
        run_id=run_id,
        seed=spec.seed,
        status="frozen",
        seed_card=sample_seed_card(spec).content,
        structural_fingerprint=content_digest(spec.seed),
        retries=1,
        cost_usd=0.01,
    )


def run(tmp_path, **kwargs):
    return batch.run_batch(
        SPEC,
        catalog=CATALOG,
        llm_client=kwargs.pop("llm_client", FakeLLMClient([])),
        workdir=tmp_path,
        run_id="audit",
        **kwargs,
    )


def test_pre_registered_hundred_and_rolling_history(tmp_path, monkeypatch):
    cards = []
    folder = tmp_path / "audit"

    def compile_one(spec, **kwargs):
        plan = json.loads((folder / "plan.json").read_text())
        assert plan["seeds"] == list(range(1, 101))
        assert spec.banned_fingerprints == [card.fingerprint for card in cards]
        assert spec.recent_tuples == [
            RecentSeedTuple(
                genre_shell=c.genre_shell,
                anomaly_nature=c.anomaly_nature,
                emotional_motif=c.emotional_motif,
            )
            for c in cards[-5:]
        ]
        assert kwargs["banned_structural"] == {content_digest(n) for n in range(1, spec.seed)}
        result = compile_stub(spec, **kwargs)
        cards.append(result.seed_card)
        return result

    monkeypatch.setattr(batch, "compile_scenario", compile_one)
    report = run(tmp_path)
    assert report.planned_seeds == report.unique_frozen_seeds == len(cards) == 100
    assert report.pass_rate == 1
    assert report.total_cost_usd == 1 and report.cost_per_passed_usd == 0.01
    assert report.wall_seconds > 0 and not report.failures
    assert batch.BatchReport.model_validate_json((folder / "report.json").read_bytes()) == report
    assert "100.00%" in (folder / "report.md").read_text()
    assert not SPEC.banned_fingerprints and not SPEC.recent_tuples


def test_expenses_and_attribution(tmp_path, monkeypatch):
    plan = [8, 5, 2, 6, 3, 7, 9]

    def compile_one(spec, **kwargs):
        result = compile_stub(spec, **kwargs)
        if spec.seed == 2:
            raise TimeoutError("离线超时")
        status, stage, code = {
            8: ("frozen", "G7", ""),
            5: ("failed", "G2", codes.E_CLOCK_KEYS),
            6: ("duplicate_rejected", "G7", ""),
            3: ("frozen", "G7", ""),
            7: ("failed", "G2", codes.E_CLOCK_KEYS),
            9: ("budget_aborted", "G6", "BudgetLimitExceeded"),
        }[spec.seed]
        assert kwargs["banned_structural"] == (
            set()
            if spec.seed == 8
            else {content_digest(8), content_digest(3)}
            if spec.seed in (7, 9)
            else {content_digest(8)}
        )
        return result.model_copy(
            update=dict(status=status, stage=stage, error_code=code, cost_usd=0.1, retries=3)
        )

    monkeypatch.setattr(batch, "compile_scenario", compile_one)
    report = run(tmp_path, seeds=plan)
    assert [r.seed for r in report.runs] == plan
    assert report.pass_rate == 2 / 7 and report.unique_frozen_seeds == 2
    assert report.total_cost_usd == 0.6 and report.cost_per_passed_usd == 0.3
    assert {(g.stage, g.error_code): g.count for g in report.failures} == {
        ("G2", codes.E_CLOCK_KEYS): 2,
        ("G6", "BudgetLimitExceeded"): 1,
        ("G7", "duplicate_rejected"): 1,
        ("—", "TimeoutError"): 1,
    }
    assert codes.E_CLOCK_KEYS in (tmp_path / "audit/report.md").read_text()
    waived = run(tmp_path, seeds=plan, manual_waivers=[3])
    assert waived.pass_rate == 1 / 7 and waived.manual_waivers == [3]
    assert waived.cost_per_passed_usd == 0.6


def test_llm_budget_and_resume(tmp_path, monkeypatch):
    def request(client, run_id):
        return client.generate_structured(
            GenSpec,
            run_id=run_id,
            layer="G1",
            tier="strong",
            system_prompt="",
            user_prompt="",
            prompt_version="offline",
        )

    def compile_one(spec, **kwargs):
        request(kwargs["llm_client"], kwargs["run_id"])
        request(kwargs["llm_client"], kwargs["run_id"])
        pytest.fail("应在第二笔前熔断")

    monkeypatch.setattr(batch, "compile_scenario", compile_one)
    cfg = FakeLLMClient([], log_dir=tmp_path / "logs").config.model_copy(
        update={"batch_budget_usd": 0.1}
    )
    first = FakeLLMClient([Completion(data=SPEC, cost_usd=0.1)], config=cfg)
    report = run(tmp_path, llm_client=first, seeds=3)
    assert len(first.calls) == 1
    assert report.planned_seeds == 3 and report.pass_rate == 0
    assert report.total_cost_usd == 0.1 and report.cost_per_passed_usd is None
    assert all(r.status == "budget_aborted" for r in report.runs)
    assert report.failures[0].count == 3 and report.failures[0].stage == "G1"
    resumed = FakeLLMClient([], config=cfg)
    again = run(tmp_path, llm_client=resumed, seeds=3)
    assert not resumed.calls and again.total_cost_usd == report.total_cost_usd


def test_interruption_preserves_denominator(tmp_path, monkeypatch):
    def compile_one(spec, **kwargs):
        if spec.seed == 2:
            raise KeyboardInterrupt
        return compile_stub(spec, **kwargs)

    monkeypatch.setattr(batch, "compile_scenario", compile_one)
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path, seeds=4)
    report = batch.BatchReport.model_validate_json((tmp_path / "audit/report.json").read_bytes())
    assert report.pass_rate == 0.25 and report.total_cost_usd == 0.01
    assert [r.status for r in report.runs] == ["frozen", "unfinished", "unfinished", "unfinished"]
    assert len(report.failures) == 2
    monkeypatch.setattr(batch, "compile_scenario", compile_stub)
    assert run(tmp_path, seeds=4).pass_rate == 1
    with pytest.raises(ValueError, match="登记"):
        run(tmp_path, seeds=1)


@pytest.mark.parametrize("missing", [None, "audit/report.json", "audit-2/checkpoints.json"])
def test_resume_without_old_log_dir_restores_later_seed_before_first(tmp_path, missing):
    def complete(req):
        if req.run_id == "audit-1":
            raise TimeoutError("首个种子暂时不可用")
        return Completion(data=respond(req), cost_usd=0.1)

    initial = FakeLLMClient([], log_dir=tmp_path / "logs").config
    cfg = initial.model_copy(update={"batch_budget_usd": 0.1})
    before = run(tmp_path, seeds=2, llm_client=FakeLLMClient(complete, config=cfg))
    assert [r.cost_usd for r in before.runs] == [0.0, 0.1]
    if missing:
        (tmp_path / missing).unlink()
    fresh = FakeLLMClient([], config=cfg, log_dir=tmp_path / "new_logs")
    resumed = run(tmp_path, seeds=2, llm_client=fresh)
    assert not fresh.calls and all(r.status == "budget_aborted" for r in resumed.runs)
    assert fresh.batch.total_usd == resumed.total_cost_usd == 0.1


def test_restore_cost_is_idempotent_and_decimal():
    client = FakeLLMClient([])
    for i in range(10):
        assert restore_cost(client, str(i), 0.1) == 0.1
        assert restore_cost(client, str(i), 0.0) == 0.1
    assert client.batch.total_usd == 1.0
    assert restore_cost(client, "0", 0.25) == 0.25
    assert client.batch.total_usd == 1.15


@pytest.mark.parametrize("seeds", [0, -1, [], [1, 1], [True], [-1], [SEED_MAX + 1]])
def test_plan_refused_before_compile(tmp_path, seeds):
    with pytest.raises(ValueError):
        run(tmp_path, seeds=seeds)
    assert not (tmp_path / "audit/plan.json").exists()


def cli_options(tmp_path, monkeypatch):
    path = tmp_path / "offline.json"
    config = FakeLLMClient([], log_dir=tmp_path / "logs").config
    path.write_text(config.model_dump_json())
    monkeypatch.setattr(cli, "DefaultLLMClient", lambda cfg: FakeLLMClient([], config=cfg))
    monkeypatch.setattr(cli, "compile_scenario", compile_stub)
    monkeypatch.setattr(batch, "compile_scenario", compile_stub)
    return [
        "--workdir",
        str(tmp_path),
        "--run-id",
        "demo",
        "--catalog",
        str(CATALOG_PATH),
        "--llm-config",
        str(path),
    ]


@pytest.mark.parametrize(("arg", "expected"), [("3", [1, 2, 3]), ("3,7,11", [3, 7, 11])])
def test_batch_cli(tmp_path, monkeypatch, capsys, arg, expected):
    options = cli_options(tmp_path, monkeypatch)
    assert cli.main(["batch", *options, "--seeds", arg]) == 0
    report = json.loads(capsys.readouterr().out)
    assert [r["seed"] for r in report["runs"]] == expected
    assert (tmp_path / "demo/report.md").is_file()


def test_compile_cli(tmp_path, monkeypatch, capsys):
    options = cli_options(tmp_path, monkeypatch)
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(SPEC.model_dump_json())
    assert cli.main(["compile", *options, "--spec", str(spec_path), "--seed", "9"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["seed"] == 9 and result["run_id"] == "demo"
    assert cli.main(["compile", *options, "--seed", "-1"]) == 2
    assert "seed" in capsys.readouterr().err


def test_real_pipeline_cli_shared_budget(tmp_path, monkeypatch, capsys):
    """第一份完成 G7 时正好花完预算，第二份保留 G0 检查点。"""
    path = tmp_path / "offline.json"
    config = FakeLLMClient([], log_dir=tmp_path / "logs").config.model_copy(
        update={"batch_budget_usd": 0.1}
    )
    path.write_text(config.model_dump_json())

    def complete(req):
        price = 0.1 if req.prompt_version == "M9/critic.v1" else 0.0
        return Completion(data=respond(req), cost_usd=price)

    monkeypatch.setattr(cli, "DefaultLLMClient", lambda cfg: FakeLLMClient(complete, config=cfg))
    args = [
        "batch",
        "--seeds",
        "2",
        "--workdir",
        str(tmp_path),
        "--run-id",
        "integration",
        "--catalog",
        str(CATALOG_PATH),
        "--llm-config",
        str(path),
    ]
    assert cli.main(args) == 1
    report = batch.BatchReport.model_validate_json(capsys.readouterr().out)
    assert [r.status for r in report.runs] == ["frozen", "budget_aborted"]
    assert report.total_cost_usd == report.cost_per_passed_usd == 0.1
    assert report.pass_rate == 0.5
    assert (tmp_path / "integration-1/play.json").exists()
    assert list((tmp_path / "integration-2").glob("G0-*.json"))
    assert not (tmp_path / "integration-2/frozen.json").exists()
    resumed = FakeLLMClient([], config=config)
    monkeypatch.setattr(cli, "DefaultLLMClient", lambda cfg: resumed)
    assert cli.main(args) == 1
    again = batch.BatchReport.model_validate_json(capsys.readouterr().out)
    assert not resumed.calls and again.runs == report.runs
    assert again.wall_seconds >= report.wall_seconds
