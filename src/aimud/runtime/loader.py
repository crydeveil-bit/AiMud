"""正式入口只解析发行投影。含编译材料的输入只能显式走开发命令。"""

import json
from dataclasses import dataclass
from pathlib import Path

from aimud.contracts.freeze import load_frozen
from aimud.contracts.play import PlayPackage, load_play_package
from aimud.contracts.scenario import Scenario


@dataclass(frozen=True)
class LoadedScenario:
    scenario: Scenario
    frozen: bool
    sha256: str | None


def load_scenario(path: str | Path) -> PlayPackage:
    return load_play_package(Path(path).read_text(encoding="utf-8"))


def load_development_scenario(path: str | Path) -> LoadedScenario:
    """读取 UTF-8 文本。冻结包装抛 ``ScenarioLoadError``，模型校验失败抛 ``ValidationError``。"""
    text = Path(path).read_text(encoding="utf-8")
    data = json.loads(text)
    if isinstance(data, dict) and "scenario" in data and "sha256" in data:
        fs = load_frozen(text)
        return LoadedScenario(fs.scenario, True, fs.sha256)
    return LoadedScenario(Scenario.model_validate_json(text), False, None)
