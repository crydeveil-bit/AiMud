"""单表三幕穿过正式流水线。叙事与模型审校离线注入，读题只看可见文字。"""

import json
from collections import Counter

from aimud.llm import FakeLLMClient
from aimud.orchestrator import compile_scenario
from aimud.text_gates.dispatch import site
from aimud.text_gates.reading_probe import Reading, compare_notes
from planner.test_table_story import CAT, SPEC, _authored

from .test_v2 import Offline, _check_generated_settlement


def test_table_compilation_and_replay(tmp_path):
    offline = Offline(SPEC)
    offline.semantic = _authored()

    def answer(request):
        data = json.loads(request.user_prompt)
        if request.prompt_version in ("M12a/blind.v1", "M12a/confirm.v1"):
            if site.get().group == "calibration":
                return offline(request)
            if "notes" not in data:
                return {"pick": 0 if request.tier == "mid" else (site.get().trial // 3) % 3}
            view = Reading((), tuple(data["notes"]), tuple((x, True) for x in data["options"]))
            choice = compare_notes(view)
            assert choice is not None
            return {"pick": choice - 1}
        result = offline(request)
        if request.layer == "G6" and data["scope"] == "global":
            # FC_worker 的原文另含 FC_cuff 的剧透词，不能搬入这份职业记录。
            result["journals"]["KN_worker"] = "暗房的旧排班纸上，林杏的名字排在修片工一栏。"
        return result

    client = FakeLLMClient(answer)
    opts = dict(catalog=CAT, workdir=tmp_path, engine="v2", workers=4, run_id="table")
    result = compile_scenario(SPEC, llm_client=client, **opts)
    assert result.status == "frozen", (result.stage, result.message, result.error_code)
    calls = Counter(r.prompt_version for r in client.calls)
    assert calls["S1/intent.v1"] == calls["M9/critic.v1"] == 1
    assert calls["G6/joint.v1"] == calls["M8/patch.v2"] == 0
    assert calls["G6/render.v2"] == 31
    assert calls["M12a/blind.v1"] == 54
    assert result.cost_usd == 0
    _check_generated_settlement(result)
