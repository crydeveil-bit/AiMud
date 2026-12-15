"""模型审校失效与严重意见均须阻止发布，不应消耗文本修补额度。"""

import json
from collections import Counter

from aimud.contracts import issues
from aimud.contracts.pipeline import GenSpec
from aimud.llm import FakeLLMClient
from aimud.orchestrator import compile_scenario
from aimud.orchestrator.checkpoints import read_publication
from aimud.orchestrator.diagnostics import replay
from aimud.text_gates.dispatch import site
from compiler.sample import CATALOG, SPEC

from .test_v2 import Offline


def _assert_blocked(root, result, stage, code):
    assert (result.status, result.stage, result.error_code) == ("failed", stage, code)
    assert result.package is None and result.frozen is None and result.retries == 0
    assert set(read_publication(root)) == {"result.json"}
    assert not (root / "frozen.json").exists() and not (root / "play.json").exists()
    assert not list(root.rglob("patch-*.json"))


def test_valid_critic_error_blocks_first_run_and_resume_before_publication(tmp_path):
    story = Offline(SPEC)

    def reply(request):
        if request.prompt_version == "M9/critic.v1":
            scene = json.loads(request.user_prompt)["scenes"][0]["id"]
            return dict(
                summary="有一处时间矛盾需要复核。",
                issues=[
                    dict(
                        dimension="prose",
                        severity="error",
                        refs=[scene],
                        message="门已锁上，下一句却写门一直敞开。",
                        suggestion="核对进门时点。",
                    )
                ],
            )
        return story(request)

    opts = dict(catalog=CATALOG, workdir=tmp_path, run_id="critic", workers=4, engine="v2")
    root = tmp_path / "critic"
    first = FakeLLMClient(reply)
    result = compile_scenario(SPEC, llm_client=first, **opts)
    _assert_blocked(root, result, "M9", "critic_review_required")
    calls = Counter(r.prompt_version for r in first.calls)
    assert calls["M9/critic.v1"] == 1 and not calls["M8/patch.v2"]
    events = replay(root)
    assert any(e["event"] == "critic" and e["dropped"] == 0 for e in events)
    assert any(e["event"] == "publication_blocked" for e in events)
    resumed = FakeLLMClient([])
    result = compile_scenario(SPEC, llm_client=resumed, **opts)
    _assert_blocked(root, result, "M9", "critic_review_required")
    assert not resumed.calls


def test_locked_calibration_stops_before_remaining_controls_or_critic(tmp_path):
    spec = GenSpec(scale="medium", difficulty="D2", seed=1, catalog_version=CATALOG.version)
    story = Offline(spec)
    positions = []

    def reply(request):
        if request.prompt_version == "M12a/confirm.v1":
            assert request.tier == "strong" and site.get().group == "calibration"
            options = json.loads(request.user_prompt)["options"]
            positions.append(options.index("取出盖有圆章的凭证"))
            return {"pick": 0}
        return story(request)

    client = FakeLLMClient(reply)
    result = compile_scenario(
        spec,
        catalog=CATALOG,
        llm_client=client,
        workdir=tmp_path,
        run_id="locked",
        engine="v2",
        workers=4,
    )
    root = tmp_path / "locked"
    _assert_blocked(root, result, "G7", issues.M_BLIND_INFERENCE_FAIL)
    # 首次恰好命中；正确位置移至 1 后当即停止，不请求第三次校准或整轮复测。
    assert positions == [0, 1]
    calls = Counter(r.prompt_version for r in client.calls)
    assert calls["M12a/blind.v1"] == 54 and calls["M12a/confirm.v1"] == 2
    assert not (calls["M8/patch.v2"] or calls["M9/critic.v1"])
    assert any(e["event"] == "control_retest" and not e["calibrated"] for e in replay(root))
