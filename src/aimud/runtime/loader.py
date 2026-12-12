"""加载剧本文件：冻结剧本（校验哈希）或裸剧本（开发用）。"""

import json
from dataclasses import dataclass
from pathlib import Path

from aimud.contracts.freeze import load_frozen
from aimud.contracts.scenario import Scenario


@dataclass(frozen=True)
class LoadedScenario:
    scenario: Scenario
    frozen: bool
    sha256: str | None


def load_scenario(path: str | Path) -> LoadedScenario:
    """读取 UTF-8 文本。冻结包装抛 ``ScenarioLoadError``，模型校验失败抛 ``ValidationError``。"""
    text = Path(path).read_text(encoding="utf-8")
    data = json.loads(text)
    if isinstance(data, dict) and "scenario" in data and "sha256" in data:
        fs = load_frozen(text)
        return LoadedScenario(fs.scenario, True, fs.sha256)
    return LoadedScenario(Scenario.model_validate_json(text), False, None)
