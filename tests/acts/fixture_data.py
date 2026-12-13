"""三幕对照夹具。每次读取都返回新对象，负例变异不共享可变字段。"""

import json
from pathlib import Path
from typing import Any

from aimud.contracts.config import MetricsConfig
from aimud.contracts.enums import ScaleTier
from aimud.contracts.meta import Catalog
from aimud.contracts.scenario import Scenario

ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "acts"
METRICS = MetricsConfig(tier=ScaleTier.acts_test, thresholds=(), technical=True)
D = dict[str, Any]


def data() -> D:
    return json.loads((ROOT / "positive_3acts.json").read_bytes())


def scenario() -> Scenario:
    return Scenario.model_validate(data())


def catalog() -> Catalog:
    return Catalog.model_validate_json((ROOT / "catalog.json").read_bytes())


def act(d: D, id_: str) -> D:
    return next(a for a in d["structure"]["acts"] if a["id"] == id_)


def scene(d: D, id_: str) -> D:
    return next(s for s in d["scenes"] if s["id"] == id_)


def action(d: D, id_: str) -> D:
    return next(a for s in d["scenes"] for a in s["actions"] if a["id"] == id_)


def event(d: D, id_: str) -> D:
    return next(e for e in d["events"] if e["id"] == id_)
