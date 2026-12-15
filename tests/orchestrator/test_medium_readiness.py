"""真实 HTTP 编解码和预算路径，传输层仅返回本地 SSE。"""

import json
import subprocess
import sys
from pathlib import Path

from aimud.compiler.planner.semantic import load_module
from aimud.contracts.pipeline import GenSpec, StructuralScenario
from aimud.contracts.state import build_index
from aimud.interpreter import initial_state, step
from aimud.llm import FakeLLMClient
from aimud.orchestrator import compile_scenario, pipeline
from compiler.sample import CATALOG
from orchestrator.test_v2 import Offline
from runtime.runtime_helpers import ScriptedOracle

ROOT = Path(__file__).resolve().parents[2]


def test_medium_global_repair_and_critic_recover_from_truncation(tmp_path):
    output = tmp_path / "medium.json"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "bench/compiler_v2_medium.py"),
            "--stress",
            "--output",
            str(output),
        ],
        cwd=ROOT,
        check=True,
    )
    raw = output.read_bytes()
    assert raw.endswith(b"\n") and b"\r" not in raw
    report = json.loads(raw)
    assert report["release_eligible"] == 1 and report["billed_usd"] == 0
    assert report["scenes"] == {"normal": 30}
    assert report["codex"] == 1 and report["overlays"] == 3
    assert report["advance_act"] == 4
    questions = report["questions"]
    assert [q["act"] for q in questions] == report["acts"]
    assert [q["stage"] for q in questions] == ["mid", "mid", "final"]
    assert set.intersection(*(set(q["notes"]) for q in questions)) == {
        "KN_holes",
        "KN_seam",
        "KN_index",
    }
    assert all(set(q["evidence"]) <= set(q["notes"]) for q in questions)
    assert sorted(report["global_journal_sources"].values()) == [4, 5, 5, 5, 5, 5]
    assert all(sum(g["correct"]) == 9 for g in report["blind_positions"].values())
    m2 = report["m2"]
    for metric in ("states", "edges"):
        assert m2[metric] == sum(a[metric] for a in m2["acts"].values()) > 0

    by_prompt = report["by_prompt"]
    assert by_prompt["S1/intent.v1"]["limits"] == 32768
    assert by_prompt["G6/joint.v1"]["requests"] == 3
    assert by_prompt["G6/render.v2"]["requests"] == 35
    assert by_prompt["M12a/blind.v1"]["requests"] == 2 * 3 * 18
    assert by_prompt["M12a/blind.v1"]["limits"] == 8192
    assert by_prompt["M12a/confirm.v1"]["requests"] == 3 + 3 * 18
    assert by_prompt["M8/patch.v2"]["largest"] == "global"
    assert by_prompt["M8/patch.v2"]["limits"] == [16384, 24576, 32768]
    assert by_prompt["M9/critic.v1"]["limits"] == [24576, 32768, 32768]
    assert by_prompt["M9/critic.v1"]["max_user_bytes"] < report["scenario_bytes"]
    assert 0 < report["cached_usd"] < report["cold_usd"] < report["budget_with_inflight_usd"]
    assert report["cold_cny"] < report["render_p75_cold_cny"]


def test_optional_interrupt_after_two_act_transfers(tmp_path, monkeypatch):
    """固定模块均为普通场。另用内存副本验证第三幕可选打断，保留全部正式门禁。"""
    spec = GenSpec(scale="medium", difficulty="D2", seed=1, catalog_version=CATALOG.version)
    doc = load_module(spec).model_dump(mode="json")
    for scene in doc["scenes"]:
        if scene["id"] == "SC_props":
            scene["kind"] = "interrupt"
        for action in scene["actions"]:
            for _, block in action["outcomes"]:
                effects = block["effects"]
                for effect in effects:
                    if effect.get("scene") == "SC_props":
                        effect["type"] = "enter_interrupt"
                if scene["kind"] == "interrupt" and not any(
                    e["type"] == "move_to" for e in effects
                ):
                    action["time_cost"] = 1
                    effects.append({"type": "exit_interrupt"})
    module = StructuralScenario.model_validate(doc)
    monkeypatch.setattr(pipeline, "load_module", lambda _: module)
    client = FakeLLMClient(Offline(spec))
    result = compile_scenario(
        spec,
        catalog=CATALOG,
        engine="v2",
        llm_client=client,
        run_id="interrupt",
        workdir=tmp_path,
        workers=4,
    )
    assert result.status == "frozen", (result.stage, result.message)
    play = result.package.play
    idx = build_index(play)
    state = initial_state(play, idx)
    oracle = ScriptedOracle()
    actions = next(
        q["prefix"]["actions"]
        for req in client.calls
        if req.prompt_version == "G6/joint.v1"
        for q in json.loads(req.user_prompt)["candidate_groups"]
        if q["id"] == "CP_role"
    )
    for action in actions:
        if state.scene in ("SC_stage", "SC_collect"):
            break
        state = step(play, idx, state, action, oracle).state
    origin = state.scene
    assert origin in ("SC_stage", "SC_collect")
    state = step(play, idx, state, f"AC_{origin[3:]}__props", oracle).state
    assert (state.scene, state.return_scene) == ("SC_props", origin)
    state = step(play, idx, state, "AC_props__change", oracle).state
    assert (state.scene, state.return_scene) == (origin, None)
