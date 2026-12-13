"""1.0 → 2.0 纯迁移。只读取调用方传入的值，不冻结、不写盘。"""

import hashlib
import json
from copy import deepcopy
from typing import Any, Literal, Self

import rfc8785
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    TypeAdapter,
    ValidationError,
    model_validator,
)
from pydantic_core import InitErrorDetails, PydanticCustomError

from aimud.contracts.config import SMALL_SCALE, MetricsConfig, ScaleConfig, release_metrics_config
from aimud.contracts.constants import (
    CONTRACTS_VERSION,
    SCHEMA_VERSION,
    SEED_MAX,
    ContractModel,
    NonNegInt,
)
from aimud.contracts.enums import (
    CostClass,
    Difficulty,
    DispClass,
    EndingOutcome,
    Outcome,
    Polarity,
    RewardClass,
)
from aimud.contracts.ids import ActId, EndingId, KnowledgeId, TieredId, is_local_id
from aimud.contracts.issues import E_SCHEMA
from aimud.contracts.meta import RULES_VERSION, Digest
from aimud.contracts.scenario import Provenance, Scenario, StableKey
from aimud.contracts.text import Journal, Text, text_slot_id

type Location = tuple[str | int, ...]
type Problems = list[tuple[Location, str]]
type Object = dict[str, Any]


def _error(problems: Problems) -> ValidationError:
    errors: list[InitErrorDetails] = [
        {"type": PydanticCustomError(E_SCHEMA, msg), "loc": loc, "input": None}
        for loc, msg in problems
    ]
    return ValidationError.from_exception_data("Migration", errors)


class _Pairs(list[tuple[str, Any]]):
    """延迟转为 dict，以保留嵌套重复键的完整路径。"""


def _parse(raw: str | bytes | bytearray) -> Object:
    problems: Problems = []

    def convert(v: Any, path: Location) -> Any:
        if isinstance(v, _Pairs):
            out: Object = {}
            for k, val in v:
                if k in out:
                    problems.append(((*path, k), "重复 JSON 键"))
                out[k] = convert(val, (*path, k))
            return out
        if isinstance(v, list):
            return [convert(x, (*path, i)) for i, x in enumerate(v)]
        return v

    try:
        obj = convert(
            json.loads(
                raw if isinstance(raw, str) else raw.decode("utf-8"), object_pairs_hook=_Pairs
            ),
            (),
        )
    except ValueError as exc:
        raise _error([((), str(exc))]) from exc
    if not isinstance(obj, dict):
        problems.append(((), "要求 JSON 对象"))
    if problems:
        raise _error(problems)
    return dict(obj)


class TierSupplement(ContractModel):
    cost_class: CostClass | None = None
    disp_class: DispClass | None = None
    polarity: Polarity | None = None
    meta_binding: Literal["erosion"] | None = None


class HiddenEnding(ContractModel):
    outcome: EndingOutcome
    reward_class: RewardClass


class TextOverride(ContractModel):
    slot: StableKey
    variant_index: NonNegInt
    text: Text
    reason: StableKey


class MigrationSupplement(ContractModel):
    model_config = ConfigDict(serialize_by_alias=True)

    schema_id: Literal["aimud.migration_supplement/1"] = Field(alias="schema")
    from_version: Literal["1.0"]
    to_version: Literal["2.0"]
    scenario_id: StableKey
    source_sha256: Digest
    note: Text = ""
    merge_acts_into: ActId
    difficulty: Difficulty
    tiered: dict[TieredId, TierSupplement]
    hidden_endings: dict[EndingId, HiddenEnding]
    journal: dict[KnowledgeId, Journal]
    text_overrides: list[TextOverride]
    reviewed_by: StableKey
    reviewed_at: StableKey

    @model_validator(mode="wrap")
    @classmethod
    def _schema_errors(cls, value: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        try:
            return handler(value)
        except ValidationError as exc:
            raise _error([(e["loc"], e["msg"]) for e in exc.errors()]) from exc

    @classmethod
    def model_validate_json(cls, json_data: str | bytes | bytearray, **kwargs: Any) -> Self:
        return cls.model_validate(_parse(json_data), **kwargs)


class MigrationResult(ContractModel):
    scenario: Scenario
    provenance: Provenance
    scale: ScaleConfig
    metrics: MetricsConfig


def _object(value: object) -> Object:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json", by_alias=True)
    if isinstance(value, str | bytes | bytearray):
        return _parse(value)
    if isinstance(value, dict):
        return deepcopy(value)
    raise ValueError("预期对象或 JSON 文本")


def _slots(sc: Object) -> dict[str, list[Object]]:
    slots: dict[str, list[Object]] = {}

    def block_defaults(block: Object) -> None:
        block.setdefault("cost_tags", [])
        block.setdefault("disposition_tags", [])
        block.setdefault("is_doom_omen", False)
        if any(e["type"] == "advance_act" for e in block["effects"]):
            raise ValueError("1.0 不支持换幕效果")

    for scene in sc["scenes"]:
        for kind in ("first_visit", "revisit"):
            slots[text_slot_id(kind, scene["id"])] = scene["text"][kind]
        for a in scene["actions"]:
            a.setdefault("enabled_when", None)
            a.setdefault("check", None)
            a.setdefault("tags", [])
            slots[text_slot_id("label", a["id"])] = a["label"]
            for outcome, b in a["outcomes"]:
                block_defaults(b)
                slots[text_slot_id("outcome", a["id"], Outcome(outcome))] = b["text"]
    for e in sc["events"]:
        e.setdefault("when", None)
        e.setdefault("trigger_mode", None)
        block_defaults(e)
        slots[text_slot_id("event", e["id"])] = e["text"]
    for end in sc["endings"]:
        slots[text_slot_id("ending", end["id"])] = end["text"]
    for variants in slots.values():
        for variant in variants:
            variant.setdefault("when", None)
    for overlay in sc["overlays"]:
        slots[text_slot_id("overlay", overlay["id"])] = [overlay]
    return slots


class _OldAct(ContractModel):
    id: ActId
    order: NonNegInt
    interface_vars: list[Text]


def _check_old_fields(sc: Object) -> None:
    """未变字段由目标模型校验。检查即将被替换或被新模型接纳的字段。"""
    TypeAdapter(list[_OldAct]).validate_python(sc["structure"]["acts"])
    problems: Problems = []

    def disallow(obj: Object, path: Location, *names: str) -> None:
        for name in names:
            if name in obj:
                problems.append(((*path, name), "1.0 不允许此字段"))

    disallow(sc, (), "codex_entries")
    disallow(sc["meta"], ("meta",), "difficulty", "world_anchors")
    disallow(sc["structure"], ("structure",), "entry_hooks")
    for kind, values in sc["qualities"].items():
        for n, v in enumerate(values):
            disallow(
                v,
                ("qualities", kind, n),
                "act",
                "journal",
                "summary_of",
                "exportable",
                "entry_binding",
                "meta_binding",
                "polarity",
                "cost_class",
                "disp_class",
            )
    for n, event in enumerate(sc["events"]):
        disallow(event, ("events", n), "act")
    for n, end in enumerate(sc["endings"]):
        disallow(end, ("endings", n), "meta")
    for n, scene in enumerate(sc["scenes"]):
        for j, action in enumerate(scene["actions"]):
            disallow(action, ("scenes", n, "actions", j), "xp_key")
    if problems:
        raise _error(problems)


def _source(value: object, migrated_at: str) -> tuple[Object, Object, dict[str, list[Object]], str]:
    raw = _object(value)
    sc = raw.get("scenario", raw)
    meta = sc["meta"]
    if meta["schema_version"] != "1.0":
        raise _error([(("meta", "schema_version"), "仅支持 1.0 剧本")])
    if meta["scale"] not in ("small", "medium"):
        raise _error([(("meta", "scale"), "旧规模档不可迁移")])
    if type(meta["seed"]) is not int or not 0 <= meta["seed"] <= SEED_MAX:
        raise _error([(("meta", "seed"), "种子超出安全整数范围")])
    _check_old_fields(sc)
    # 1.0 只补旧版默认值，所有数组保持原始顺序，不能按新版集合重排。
    for entity in sc["truth"]["entities"]:
        entity.setdefault("aliases", [])
    for fact in sc["truth"]["facts"]:
        fact.setdefault("time", None)
    for prog in sc["qualities"]["progress"]:
        prog.setdefault("min", 0)
    for flag in sc["qualities"]["flags"]:
        flag.setdefault("initial", False)
    for tier in sc["qualities"]["tiered"]:
        tier.setdefault("cross_events", [])
    slots = _slots(sc)
    digest = hashlib.sha256(rfc8785.dumps(sc)).hexdigest()
    if "scenario" in raw:
        if set(raw) != {"scenario", "sha256", "provenance"} or raw["sha256"] != digest:
            raise _error([(("sha256",), "1.0 冻结摘要不匹配")])
        provenance = raw["provenance"]
        if set(provenance) != {"layer_hashes", "prompt_versions", "model_ids", "created_at"}:
            raise _error([(("provenance",), "1.0 来源字段错误")])
    else:
        provenance = dict(layer_hashes=[], prompt_versions=[], model_ids=[], created_at=migrated_at)
    return sc, provenance, slots, digest


def _check(sc: Object, slots: dict[str, list[Object]], digest: str, s: MigrationSupplement) -> None:
    problems: Problems = []
    if sc["meta"]["id"] != s.scenario_id:
        problems.append((("scenario_id",), "副本 ID 不一致"))
    if digest != s.source_sha256:
        problems.append((("source_sha256",), "来源摘要不一致"))
    q = sc["qualities"]
    for key, expected, actual in (
        ("journal", {k["id"] for k in q["knowledge"]}, set(s.journal)),
        ("tiered", {t["id"] for t in q["tiered"]}, set(s.tiered)),
        (
            "hidden_endings",
            {e["id"] for e in sc["endings"] if e["type"] == "hidden"},
            set(s.hidden_endings),
        ),
    ):
        for id_ in sorted(expected ^ actual):
            problems.append(((key, id_), "缺少补录" if id_ in expected else "多余补录"))
    for tier in q["tiered"]:
        tid = tier["id"]
        if tid not in s.tiered:
            continue
        data = s.tiered[tid].model_dump(exclude_none=True)
        cost = tier["kind"] == "cost"
        required = {"cost_class"} if cost else {"disp_class", "polarity"}
        allowed = required | {"meta_binding"} if cost else required
        for field in sorted((required - data.keys()) | (data.keys() - allowed)):
            problems.append((("tiered", tid, field), "档位补录项缺失或与类别不符"))
    seen: set[tuple[str, int]] = set()
    for i, change in enumerate(s.text_overrides):
        position = (change.slot, change.variant_index)
        if change.slot not in slots:
            problems.append((("text_overrides", i, "slot"), "文本位不存在"))
        elif change.variant_index >= len(slots[change.slot]) or position in seen:
            problems.append((("text_overrides", i, "variant_index"), "变体下标越界或重复"))
        seen.add(position)
    if problems:
        raise _error(problems)


def _convert(sc: Object, s: MigrationSupplement) -> Scenario:
    act = s.merge_acts_into
    st = sc["structure"]
    ids = {a["id"] for a in st["acts"]}
    if (
        not ids
        or len(ids) != len(st["acts"])
        or st["start_scene"] not in {x["id"] for x in sc["scenes"]}
    ):
        raise ValueError("无法合幕：幕或起点缺失、重复")
    for scene in sc["scenes"]:
        if scene["act"] not in ids:
            raise ValueError("无法合幕：原归属幕不存在")
        scene["act"] = act
    st["acts"] = [
        dict(
            id=act,
            order=0,
            interface_vars=[],
            time=sc.pop("time"),
            clock=sc.pop("clock"),
            entry_scenes=[st["start_scene"]],
        )
    ]
    q = sc["qualities"]
    for kind in ("knowledge", "items", "progress", "flags"):
        for v in q[kind]:
            if not is_local_id(v["id"]):
                v["act"] = act
            if kind == "knowledge":
                v["journal"] = s.journal[v["id"]]
    for tier in q["tiered"]:
        tier.update(s.tiered[tier["id"]].model_dump())
    for event in sc["events"]:
        if event["kind"] == "conditional" and not is_local_id(event["id"]):
            event["act"] = act
    endings = {
        "true_end": ("escaped", "standard"),
        "survive": ("escaped", "minor"),
        "fail": ("dead", "none"),
    }
    for end in sc["endings"]:
        if end["type"] == "hidden":
            hidden = s.hidden_endings[end["id"]]
            outcome, reward = hidden.outcome.value, hidden.reward_class.value
        else:
            outcome, reward = endings[end["type"]]
        end["meta"] = dict(outcome=outcome, reward_class=reward, reward_key=end["id"])
    sc["meta"].update(schema_version=SCHEMA_VERSION, difficulty=s.difficulty)
    return Scenario.model_validate(sc)


def _configs(
    sc: Scenario, old_scale: object, old_metrics: object
) -> tuple[ScaleConfig, MetricsConfig]:
    old = _object(old_scale) if old_scale is not None else {}
    metrics = _object(old_metrics) if old_metrics is not None else {}
    if (
        any(x.get("tier", sc.meta.scale) != sc.meta.scale for x in (old, metrics))
        or sc.meta.scale != "small"
    ):
        raise ValueError("旧档位不匹配或无法合成合法单幕")
    if sc.meta.id != "micro_f1":
        return SMALL_SCALE, release_metrics_config(sc.meta.scale, sc.meta.difficulty, RULES_VERSION)
    renamed = {
        "ticks": "ticks_per_act",
        "max_total_steps": "max_steps_per_act",
        "state_budget": "state_budget_per_act",
    }
    required = {
        "tier",
        "scenes",
        "actions",
        "max_tiered_vars",
        "max_irreversible_flags",
        "max_reversible_flags",
        "max_effectful_once",
        "max_knowledge",
        "redundancy_key",
        "redundancy_final",
        "min_choice_points",
        *renamed,
    }
    if (
        set(old) != required
        or metrics.get("thresholds") != []
        or metrics.keys() - {"tier", "thresholds", "sim_runs", "sim_seed"}
    ):
        raise ValueError("技术夹具需要完整 1.0 配置与空阈值表")
    updated = {renamed.get(k, k): v for k, v in old.items()}
    return ScaleConfig.model_validate(
        SMALL_SCALE.model_dump() | updated
    ), MetricsConfig.model_validate(metrics | {"technical": True})


def _check_limits(sc: Scenario, scale: ScaleConfig) -> None:
    act = sc.structure.acts[0]
    actions = [a for scene in sc.scenes for a in scene.actions]
    q = sc.qualities
    once = sum(
        a.repeat == "once"
        and any(b.effects or b.cost_tags or b.disposition_tags for _, b in a.outcomes)
        for a in actions
    )
    for name, count, limit in (
        ("scenes", len(sc.scenes), scale.scenes[1]),
        ("actions", len(actions), scale.actions[1]),
        ("ticks", act.time.ticks, scale.ticks_per_act[1]),
        ("steps", act.total_steps, scale.max_steps_per_act),
        ("tiered", len(q.tiered), scale.max_tiered_vars),
        ("knowledge", len(q.knowledge), min(scale.max_knowledge, scale.max_knowledge_per_act)),
        ("reversible", sum(f.reversible for f in q.flags), scale.max_reversible_flags),
        ("irreversible", sum(not f.reversible for f in q.flags), scale.max_irreversible_flags),
        ("once", once, scale.max_effectful_once),
    ):
        if count > limit:
            raise _error([(("scale", name), f"合幕后超过上限 {count} > {limit}")])


def migrate_v1_to_v2(
    frozen_or_raw_v1: object,
    supplement: object,
    supplement_bytes: bytes,
    *,
    old_scale: object,
    old_metrics: object,
    validator_version: str,
    migrated_at: str,
) -> MigrationResult:
    try:
        sc, provenance, slots, digest = _source(frozen_or_raw_v1, migrated_at)
        s = MigrationSupplement.model_validate(_object(supplement))
        _check(sc, slots, digest, s)
        if MigrationSupplement.model_validate_json(supplement_bytes) != s:
            raise _error([(("supplement_bytes",), "补录与原始字节内容不一致")])
        for change in s.text_overrides:
            slots[change.slot][change.variant_index]["text"] = change.text
        scenario = _convert(sc, s)
        scale, metrics = _configs(scenario, old_scale, old_metrics)
        _check_limits(scenario, scale)
        provenance.update(
            contracts_version=CONTRACTS_VERSION,
            validator_version=validator_version,
            migrations=[
                dict(
                    supplement_sha256=hashlib.sha256(supplement_bytes).hexdigest(),
                    reviewed_at=s.reviewed_at,
                    reviewed_by=s.reviewed_by,
                )
            ],
        )
        return MigrationResult(
            scenario=scenario,
            provenance=Provenance.model_validate(provenance),
            scale=scale,
            metrics=metrics,
        )
    except ValidationError as exc:
        raise _error([(e["loc"], e["msg"]) for e in exc.errors()]) from exc
    except (KeyError, TypeError, AttributeError, ValueError, IndexError) as exc:
        raise _error([((), str(exc))]) from exc
