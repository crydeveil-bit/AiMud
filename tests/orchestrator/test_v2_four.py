"""四幕引擎使用真实编排、门禁、发行投影和 M1，模型调用全部离线。"""

from collections import Counter

from aimud.contracts.pipeline import GenSpec
from aimud.llm import FakeLLMClient
from aimud.orchestrator import compile_scenario
from compiler.sample import CATALOG
from planner.test_four_module import four_story

from .test_v2 import Offline, play_to_end


def test_v2_four_freezes_and_replays_three_transitions(tmp_path):
    spec = GenSpec(scale="medium", difficulty="D2", seed=1, catalog_version=CATALOG.version)
    offline = Offline(spec)
    offline.semantic = four_story(spec)
    client = FakeLLMClient(offline)
    result = compile_scenario(
        spec,
        llm_client=client,
        catalog=CATALOG,
        run_id="four",
        workdir=tmp_path,
        workers=4,
        engine="v2-four",
    )
    assert result.status == "frozen", (result.stage, result.message)
    assert result.cost_usd == 0 and len(result.package.play.structure.acts) == 4
    assert len(result.package.play.scenes) == 30
    calls = Counter(c.prompt_version for c in client.calls)
    assert calls["S1/intent.v1"] == calls["M9/critic.v1"] == 1
    assert calls["M12a/blind.v1"] == 54
    play_to_end(tmp_path / "four", result, client)
