"""宿主只读 JSON 边界。检查真实发行配置与补丁授权，禁止调用模型或落盘提交。"""

import json
from pathlib import Path

import pytest

from aimud.contracts import issues
from aimud.contracts.freeze import freeze, scenario_sha256
from aimud.contracts.scenario import Provenance, Scenario
from aimud.orchestrator import tools
from aimud.orchestrator.checkpoints import Checkpoints
from aimud.orchestrator.diagnostics import Audit

FIXTURES = Path(__file__).parents[2] / "fixtures"
SCENARIO = FIXTURES / "handwritten_medium/scenario.json"
CATALOG = FIXTURES / "catalog/v1.frozen.json"
SLOT = "SC_gate/first_visit"
OP = {"op": "set_text_slot", "slot": SLOT, "text": "门口挂着一张旧照。"}
SECRET = "不应在工具响应中出现"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbid(*args, **kwargs):
        pytest.fail("只读工具不调用模型或网络")

    monkeypatch.setattr("aimud.llm.DefaultLLMClient.generate_structured", forbid)
    monkeypatch.setattr("urllib.request.urlopen", forbid)


@pytest.fixture(scope="module")
def sc():
    return Scenario.model_validate_json(SCENARIO.read_bytes())


def invoke(capsys, status, *args):
    assert tools.main([str(a) for a in args]) == status
    captured = capsys.readouterr()
    assert not captured.err
    output = json.loads(captured.out)
    assert output["ok"] == (status == 0)
    assert SECRET not in json.dumps(output, ensure_ascii=False)
    return output


def test_validate_and_sim_check_cannot_override_release_thresholds(sc, capsys, tmp_path):
    source = Provenance(
        layer_hashes=[],
        prompt_versions=[],
        model_ids=[],
        created_at="2026-12-14T00:00:00Z",
        contracts_version="2.0.0",
        validator_version="2.0.0",
        catalog_version="v1",
    )
    frozen = freeze(sc, source)
    file = tmp_path / "frozen.json"
    file.write_text(frozen.model_dump_json())
    report = invoke(capsys, 0, "validate", file, "--catalog", CATALOG)
    assert report["sha256"] == frozen.sha256
    assert report["stats"]["state_count"] == 24812
    result = invoke(capsys, 0, "sim-check", SCENARIO, "--catalog", CATALOG)
    assert result["stats"]["release_eligible"] == 1 and result["stats"]["debug"] == 0
    for flag in ("--runs", "--metrics", "--llm-config", "--output"):
        assert invoke(capsys, 2, "sim-check", SCENARIO, flag, SECRET)["code"] == issues.E_SCHEMA
    file.write_text(frozen.model_copy(update={"sha256": "0" * 64}).model_dump_json())
    assert invoke(capsys, 1, "validate", file)["code"] == issues.E_HASH_MISMATCH


def test_text_gates_enforce_code_checks_and_never_echo_raw_prose(sc, tmp_path, capsys):
    data = sc.model_dump(mode="json")
    data["scenes"][0]["text"]["first_visit"][0]["text"] = SECRET + "！"
    path = tmp_path / "scenario.json"
    path.write_text(json.dumps(data))
    report = invoke(capsys, 1, "text-gates", path, "--catalog", CATALOG)
    assert report["code_gates_run"]
    style = next(row for row in report["issues"] if row["code"] == issues.E_STYLE_FORBIDDEN)
    assert style["refs"] == [SLOT, "0"]


def proposal(tmp_path, sc, *, scope="SC_gate", allowed=SLOT + "#0"):
    scenario = tmp_path / "scenario.json"
    scenario.write_text(sc.model_dump_json())
    patch = tmp_path / "patch.json"
    patch.write_text(json.dumps(dict(scope=scope, mode="text_only", ops=[OP])))
    return [
        "patch",
        scenario,
        patch,
        "--scope",
        scope,
        "--allow",
        allowed,
        "--base-sha256",
        scenario_sha256(sc),
    ]


def test_patch_only_previews_authorized_changes_without_writing(sc, tmp_path, capsys):
    args = proposal(tmp_path, sc)
    snapshot = {p: p.read_bytes() for p in tmp_path.iterdir()}
    result = invoke(capsys, 0, *args)
    assert result["preview_only"] and result["candidate_sha256"] != result["sha256"]
    assert result["changes"] == [
        dict(target=SLOT + "#0", op="replace", path="/scenes/0/text/first_visit/0/text")
    ]
    assert {p: p.read_bytes() for p in tmp_path.iterdir()} == snapshot
    assert invoke(capsys, 1, *args[:-1], "0" * 64)["code"] == issues.E_HASH_MISMATCH

    args = proposal(tmp_path, sc, scope="global", allowed="KN_index/journal")
    op = dict(op="set_journal", knowledge="KN_index", journal=SECRET)
    args[2].write_text(json.dumps(dict(scope="global", mode="text_only", ops=[op])))
    assert invoke(capsys, 0, *args)["changes"][0]["target"] == "KN_index/journal"


@pytest.mark.parametrize(
    "override",
    [
        {"scope": "global"},
        {"mode": "structural"},
        {"ops": [OP, OP]},
        {"ops": [{**OP, "variant_index": 1}]},
        {"ops": [OP, {**OP, "slot": "SC_gate/revisit"}]},
        {"ops": [dict(op="set_field", target="SC_gate", field="kind", value="normal")]},
    ],
)
def test_patch_rejects_entire_unauthorized_proposal(sc, tmp_path, capsys, override):
    args = proposal(tmp_path, sc)
    args[2].write_text(json.dumps(dict(scope="SC_gate", mode="text_only", ops=[OP]) | override))
    result = invoke(capsys, 1, *args)
    assert result == {"ok": False, "code": issues.E_PATCH_SCOPE}


def test_host_allowlist_cannot_bypass_owner_checks_or_enable_raw_json_patch(sc, tmp_path, capsys):
    args = proposal(tmp_path, sc, scope="SC_punch")
    assert invoke(capsys, 1, *args)["code"] == issues.E_PATCH_SCOPE
    args[2].write_text(json.dumps([dict(op="replace", path="/truth", value=SECRET)]))
    assert invoke(capsys, 2, *args)["code"] == issues.E_SCHEMA
    link = tmp_path / "link.json"
    link.symlink_to(args[1])
    assert invoke(capsys, 2, "validate", link)["code"] == issues.E_SCHEMA
    assert (
        invoke(capsys, 2, "validate", "https://offline.invalid/test.json")["code"]
        == issues.E_SCHEMA
    )


def test_replay_validates_private_evidence_and_never_exports_it(tmp_path, capsys):
    (tmp_path / "events.jsonl").touch()
    assert invoke(capsys, 2, "replay", tmp_path)["code"] == issues.E_SCHEMA
    audit = Audit(Checkpoints(tmp_path, "0" * 64), "example")
    audit.gate("G7", [], notes=SECRET)
    audit.skip("no_input", "other")
    result = invoke(capsys, 0, "replay", tmp_path)
    assert result["events"] == 2 and result["gates"] == {"pass": 1, "skip": 1}
    path = next((tmp_path / "private").glob("*.json"))
    path.write_text("{}")
    assert invoke(capsys, 2, "replay", tmp_path)["code"] == issues.E_SCHEMA
