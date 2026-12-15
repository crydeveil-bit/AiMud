"""审校和局部修补共用的揭示边界。不按中文分句猜测反转的前提或结论。"""

from collections.abc import Collection

from aimud.contracts.scenario import Scenario


def disclosure(sc: Scenario, allowed: Collection[str]) -> dict[str, object]:
    """只把已许可的事实从绝对禁区分开。反转新增的含义即使前提齐备也要查。"""
    sealed = [law.statement for law in sc.truth.laws]
    restricted = []
    for twist in sc.truth.twists:
        known = [
            f.statement for f in sc.truth.facts if f.id in allowed and f.id in twist.reinterprets
        ]
        if known:
            restricted.append(dict(statement=twist.statement, allowed_premises=known))
        else:
            sealed.append(twist.statement)
    result: dict[str, object] = {"sealed": sealed}
    if restricted:
        result["restricted_twists"] = restricted
    return result
