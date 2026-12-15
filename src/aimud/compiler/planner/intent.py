"""编译器私有的观察、假说、排除理由与证据消融。禁止随游玩包下发。"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from aimud.compiler.common import GateError
from aimud.contracts import issues
from aimud.contracts.analysis import Analysis
from aimud.contracts.archetypes.investigation import ChoicePoint, InvestigationData
from aimud.contracts.constants import ContractModel, NonNegInt
from aimud.contracts.enums import EndingType
from aimud.contracts.ids import ChoicePointId, EndingId, FactId, KnowledgeId
from aimud.contracts.pipeline import StructuralScenario, materialize_structural_preview
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import LogicalKey, build_index, knowledge_set
from aimud.contracts.text import Text as ContractText
from aimud.contracts.truth import Truth

type Target = Scenario | StructuralScenario
type Text = Annotated[ContractText, StringConstraints(strip_whitespace=True, min_length=1)]


class IntentError(GateError):
    def __init__(self, code: str, reason: str, *refs: str):
        self.reason = reason
        self.refs = refs
        super().__init__(code, reason, *refs)


class Candidate(ContractModel):
    value: Text
    proposition: Text
    plausible_because: Text
    consequence: Text
    outcome: Literal["continue", "advance", "end"]
    branch: Literal["investigate", "retreat"] | None = None
    target: EndingId | None = None

    @model_validator(mode="after")
    def _binding(self) -> Self:
        if (self.outcome == "advance") != (self.branch is not None):
            raise ValueError("换幕按路线角色描述，不得预填场景")
        if (self.outcome == "end") != (self.target is not None):
            raise ValueError("仅终止才指定结局")
        return self


class Cell(ContractModel):
    relation: Literal["compatible", "contradiction", "unknown"]
    reason: Text
    # 独立于排除理由的可见属性。历史 S1 信封未填时须保持原始内容摘要。
    detail: Text | None = Field(default=None, exclude_if=lambda value: value is None)


class Observation(ContractModel):
    knowledge: KnowledgeId
    claim: Text
    attribute: Text
    facts: tuple[FactId, ...] = Field(min_length=1)
    cells: dict[Text, Cell]
    # 新稿指定须保留的可见短引文。旧意图省略该字段时保持原检查点摘要。
    criterion: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    # 在场题可将值班时段显式建模为左闭右开区间，事件发生时刻只从 Truth 读取。
    shifts: dict[Text, tuple[NonNegInt | None, NonNegInt | None]] | None = None


class JointExclusion(ContractModel):
    observations: tuple[KnowledgeId, ...] = Field(min_length=2)
    candidate: Text
    reason: Text
    # 只有真相时间轴的传递闭包能支持明确的先后关系。同一时点不满足严格先于。
    before: tuple[tuple[FactId, FactId], ...] = ()


class Question(ContractModel):
    id: ChoicePointId
    stage: Literal["mid", "final"]
    ask: Text
    answer: Text
    candidates: tuple[Candidate, ...] = Field(min_length=3)
    observations: tuple[Observation, ...] = Field(min_length=1)
    joint: tuple[JointExclusion, ...] = ()


class Intent(ContractModel):
    questions: tuple[Question, ...] = Field(min_length=1)
    retreat: Text


@dataclass(frozen=True, slots=True)
class Proof:
    cp: str
    answer: str
    keys: tuple[str, ...]  # 在作答时必须持有的知识，包括摘要
    materials: tuple[str, ...]  # 展开的普通观察
    exclusions: tuple[tuple[str, str], ...]
    ablations: tuple[tuple[str, tuple[str, ...]], ...]  # 移除观察后重新成立的错解


def exclusions(q: Question, materials: Iterable[str]) -> dict[str, str]:
    """未知与相容都保留。联立规则必须同时得到全部观察才能触发。"""
    available = set(materials)
    ruled_out: dict[str, str] = {}
    for obs in q.observations:
        if obs.knowledge in available:
            for value, cell in obs.cells.items():
                if cell.relation == "contradiction":
                    ruled_out.setdefault(value, cell.reason)
    for rule in q.joint:
        if available.issuperset(rule.observations):
            ruled_out.setdefault(rule.candidate, rule.reason)
    return ruled_out


def _earlier(truth: Truth, left: str, right: str) -> bool:
    times = {fact.id: fact.time for fact in truth.facts}
    start, end = times.get(left), times.get(right)
    if start is None or end is None or start == end:
        return False
    seen = {start}
    while True:
        more = {after for before, after in truth.timeline.before if before in seen} - seen
        if not more:
            return False
        if end in more:
            return True
        seen.update(more)


def _attendance(q: Question, obs: Observation, truth: Truth) -> None:
    if obs.shifts is None:
        return
    values = [f.value for f in truth.facts if f.id in obs.facts]
    if len(values) != 1 or not values[0].isdecimal() or obs.shifts.keys() != obs.cells.keys():
        raise IntentError(issues.E_FACT_CONFLICT, "时点或值班表不完整", q.id, obs.knowledge)
    instant = int(values[0])
    for value, (start, end) in obs.shifts.items():
        if start is not None and end is not None and end <= start:
            raise IntentError(issues.E_FACT_CONFLICT, "值班时段为空", q.id, obs.knowledge)
        excluded = (start is not None and instant < start) or (end is not None and instant >= end)
        if excluded != (obs.cells[value].relation == "contradiction"):
            raise IntentError(issues.E_FACT_CONFLICT, "在场判断与值班时段不符", q.id, obs.knowledge)


def _table(q: Question, target: Target, cp: ChoicePoint) -> None:
    values = {c.value for c in q.candidates}
    assigned = {c.value for c in cp.candidates}
    correct = [c.value for c in cp.candidates if c.is_correct]
    if (
        len(values) != len(q.candidates)
        or len(assigned) != len(cp.candidates)
        or q.stage != cp.stage
        or values != assigned
        or correct != [q.answer]
        or len({c.proposition for c in q.candidates}) != len(values)
    ):
        raise IntentError(issues.E_CP_CANDIDATES, "候选命题、阶段或正确位发生漂移", q.id)
    endings = {e.id for e in target.endings}
    last = max((a.order, a.id) for a in target.structure.acts)[1]
    owner = next((s.act for s in target.scenes if s.id == cp.scene), None)
    if owner is None:
        raise IntentError(issues.E_REF_MISSING, "创作抉择场景未分配", q.id)
    for c in q.candidates:
        if c.outcome == "advance" and owner == last:
            raise IntentError(issues.E_ACT_ADVANCE, "末幕不能承诺进入下一幕", q.id)
        if c.target and c.target not in endings:
            raise IntentError(issues.E_REF_MISSING, "后果引用的结局不存在", q.id, c.target)
    facts = {f.id: f.attr for f in target.truth.facts if f.statement.strip()}
    allowed = {k.id: set(k.fact_refs) for k in target.qualities.knowledge if not k.summary_of}
    rows = {obs.knowledge: obs for obs in q.observations}
    if len(rows) != len(q.observations):
        raise IntentError(issues.E_ID_DUP, "同一题的独立观察不可重复", q.id)
    for obs in q.observations:
        if obs.cells.keys() != values:
            raise IntentError(
                issues.E_CP_CANDIDATES, "每条观察须逐项说明全部候选", q.id, obs.knowledge
            )
        if not set(obs.facts).issubset(allowed.get(obs.knowledge, set())) or any(
            facts.get(ref) != obs.attribute for ref in obs.facts
        ):
            raise IntentError(
                issues.E_REF_MISSING, "观察未引用真实且许可的事实", q.id, obs.knowledge
            )
        _attendance(q, obs, target.truth)
    for rule in q.joint:
        if (
            rule.candidate not in values
            or len(set(rule.observations)) != len(rule.observations)
            or not set(rule.observations) <= rows.keys()
        ):
            raise IntentError(issues.E_REF_MISSING, "联立排除须引用不同的已知观察与候选", q.id)
        observed = {f for k in rule.observations for f in rows[k].facts}
        for left, right in rule.before:
            if not {left, right} <= observed or not _earlier(target.truth, left, right):
                raise IntentError(
                    issues.E_FACT_CONFLICT, "先后关系不受真相时间轴支持", q.id, left, right
                )
    if q.answer in exclusions(q, rows):
        raise IntentError(issues.E_FACT_CONFLICT, "真解被观察排除", q.id)


type _Family = tuple[frozenset[str], ...]


def _minimal(options: Iterable[frozenset[str]]) -> _Family:
    # 先比较短证明，避免将另一条独立证明算入本条消融。
    kept: list[frozenset[str]] = []
    for item in sorted(set(options), key=lambda keys: (len(keys), sorted(keys))):
        if not any(prior <= item for prior in kept):
            kept.append(item)
    return tuple(kept)


def support_sets(data: InvestigationData, cp: ChoicePoint) -> _Family:
    """组内和 infer_from 取与，各组之间取或。逐次合取后即去掉真超集。"""
    definitions = {c.id: c.support_sets for c in data.conclusions}
    memo: dict[str, _Family] = {}
    visiting: set[str] = set()

    def conjunct(items: Sequence[str]) -> _Family:
        paths: _Family = (frozenset(),)
        for item in items:
            if item.startswith("KN_"):
                choices: _Family = (frozenset([item]),)
            else:
                if item in visiting:
                    raise IntentError(issues.E_CONCLUSION_CYCLE, "结论依赖成环", cp.id, item)
                if item not in definitions:
                    raise IntentError(issues.E_REF_MISSING, "结论不存在", cp.id, item)
                if item not in memo:
                    visiting.add(item)
                    memo[item] = _minimal(
                        path for group in definitions[item] for path in conjunct(group)
                    )
                    visiting.remove(item)
                choices = memo[item]
            paths = _minimal(a | b for a in paths for b in choices)
        return paths

    return conjunct(cp.infer_from)


def _proof(q: Question, target: Target, keys: frozenset[str]) -> Proof:
    observations = {obs.knowledge: obs for obs in q.observations}
    knowledge = {k.id: k for k in target.qualities.knowledge}
    materials: set[str] = set()
    for key in sorted(keys):
        if key not in knowledge:
            raise IntentError(issues.E_REF_MISSING, "证明引用未知知识", q.id, key)
        k = knowledge[key]
        for material in k.summary_of or [key]:
            if material not in observations:
                raise IntentError(
                    issues.E_CP_UNINFERABLE, "未说明普通材料的可观察内容", q.id, material
                )
            if not set(observations[material].facts).issubset(k.fact_refs):
                raise IntentError(
                    issues.E_SUMMARY_DEF, "摘要丢失区分候选所需的事实", q.id, key, material
                )
            materials.add(material)
    excluded = exclusions(q, materials)
    wrong = [c.value for c in q.candidates if c.value != q.answer]
    if set(wrong) != excluded.keys():
        raise IntentError(issues.E_CP_UNINFERABLE, "证明无法唯一识别真解", q.id, *sorted(keys))
    ablations = []
    for drop in sorted(materials):
        remaining = exclusions(q, materials - {drop})
        possible = tuple(value for value in wrong if value not in remaining)
        if not possible:
            raise IntentError(
                issues.E_CP_UNINFERABLE, "声称必要的观察消融后仍可唯一作答", q.id, drop
            )
        ablations.append((drop, possible))
    return Proof(
        q.id,
        q.answer,
        tuple(sorted(keys)),
        tuple(sorted(materials)),
        tuple((v, excluded[v]) for v in wrong),
        tuple(ablations),
    )


def _retreat(
    entry: LogicalKey, shared: frozenset[str], exits: set[str], analysis: Analysis
) -> bool:
    """只在真实后继图内找先于汇合的普通撤离，包括先取凭条再撤离等附条件途径。"""
    stack = [entry]
    visited = set()
    while stack:
        key = stack.pop()
        if key in visited or analysis.state(key).scene in shared:
            continue
        visited.add(key)
        for edge in analysis.edges(key):
            if edge.fault or edge.advanced or edge.target is None:
                continue
            if edge.ended in exits:
                return True
            if edge.ended is None:
                stack.append(edge.target)
    return False


def _consequences(
    q: Question, cp: ChoicePoint, key: LogicalKey, exits: set[str], analysis: Analysis
) -> bool:
    """在同一可推状态下核对声明的后果见证。额外结果仍交给 M2 全图检查。"""
    actual = {c.value: c.action for c in cp.candidates}
    investigation: list[LogicalKey] = []
    retreats: list[list[LogicalKey]] = []
    edges = analysis.edges(key)
    for candidate in q.candidates:
        paths = [e for e in edges if e.action == actual[candidate.value] and e.fault is None]
        if candidate.outcome == "end":
            if not any(e.ended == candidate.target for e in paths):
                return False
        elif candidate.outcome == "continue":
            if not any(e.ended is None and not e.advanced and e.target is not None for e in paths):
                return False
        else:
            targets = [
                e.target for e in paths if e.advanced and e.ended is None and e.target is not None
            ]
            if candidate.branch == "investigate":
                possible = [k for k in targets if analysis.dist_true(k) is not None]
                if not possible:
                    return False
                investigation.extend(possible)
            else:
                retreats.append(targets)
    # 错选可以补救而重新进入主调查线，但其独占的撤离机会不能被抹去。
    if not retreats:
        return True
    for entry in investigation:
        shared = analysis.reach_scenes(entry) | {analysis.state(entry).scene}
        if all(any(_retreat(k, shared, exits, analysis) for k in group) for group in retreats):
            return True
    return False


def _collectible(
    intent: Intent, target: Target, proofs: Sequence[Proof], analysis: Analysis
) -> None:
    sc = target if isinstance(target, Scenario) else materialize_structural_preview(target)
    idx = build_index(sc)
    cps = {cp.id: cp for cp in sc.structure.archetype_data.choice_points}
    questions = {q.id: q for q in intent.questions}
    exits = {e.id for e in sc.endings if e.type == EndingType.survive}
    collected: set[Proof] = set()
    pending = list(proofs)
    for key in analysis.keys():  # noqa: SIM118
        state = analysis.state(key)
        local = [p for p in pending if cps[p.cp].scene == state.scene]
        if not local or not analysis.in_baseline(key):
            continue
        held = knowledge_set(idx, state)
        enabled = {item.action for item in analysis.menu(key) if item.enabled}
        for proof in local:
            if held.issuperset(proof.keys) and all(
                c.action in enabled for c in cps[proof.cp].candidates
            ):
                collected.add(proof)
                if _consequences(questions[proof.cp], cps[proof.cp], key, exits, analysis):
                    pending.remove(proof)
        if not pending:
            return
    first = pending[0]
    if first in collected:
        code = (
            issues.E_CP_FINAL_NO_EFFECT
            if questions[first.cp].stage == "final"
            else issues.E_CP_MID_NO_EFFECT
        )
        raise IntentError(code, "实际可作答路径上缺少声明的候选后果", first.cp)
    raise IntentError(
        issues.E_CP_UNINFERABLE, "该证明在基线路径上不能集齐并同时作答", first.cp, *first.keys
    )


def validate_intent(
    intent: Intent, target: Target, analysis: Analysis | None = None
) -> tuple[Proof, ...]:
    """先验证创作语义与每条最小证明，有 M2 图时再逐条核验实际持有及可作答性。"""
    data = target.structure.archetype_data
    cps = {cp.id: cp for cp in data.choice_points}
    ids = {q.id for q in intent.questions}
    if (
        len(ids) != len(intent.questions)
        or len(cps) != len(data.choice_points)
        or cps.keys() != ids
    ):
        raise IntentError(issues.E_CP_COUNT, "意图与成品的抉择清单不一致")
    facts = {f.id for f in target.truth.facts}
    for conclusion in data.conclusions:
        if not facts.issuperset(conclusion.fact_refs):
            raise IntentError(issues.E_REF_MISSING, "结论未引用真相事实", conclusion.id)
    proofs: list[Proof] = []
    for q in intent.questions:
        cp = cps[q.id]
        _table(q, target, cp)
        proofs.extend(_proof(q, target, keys) for keys in support_sets(data, cp))
    if analysis is not None:
        _collectible(intent, target, proofs, analysis)
    return tuple(proofs)
