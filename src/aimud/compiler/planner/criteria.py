"""S1 判别依据的来源核对。只查单条证明中的观察与事实，不推测自然语言的正确答案。"""

import re
from collections.abc import Sequence

from aimud.compiler.choice_targets import resolve_targets
from aimud.compiler.planner.evidence import EvidenceRow, compact_row, observation_evidence
from aimud.compiler.planner.intent import Intent, IntentError, Observation, Proof
from aimud.contracts import issues
from aimud.contracts.pipeline import StructuralScenario
from aimud.contracts.text import text_length
from aimud.text_gates.code_gates import FORBIDDEN_TERMS

_REFERENCE = re.compile(r"(?<![A-Za-z0-9_])(?:FC|KN)_[a-z0-9_]+(?![A-Za-z0-9_])")
_NEEDS = re.compile(r"(?:符合|满足|违背|不合)[^，。；]{0,12}(?:所需|要求|标准|所定)")
_LOCAL = re.compile(
    r"留样|样板|样片|样本|样品|样张|对照|参照|标本|模板|基准|标准|规定|要求|须|只能|应当|所需"
)


def has_details(text: str, quotes: Sequence[str]) -> bool:
    """去掉所有对照后还应有实质正文。不能据此断言属性表一定完备。"""
    for quote in sorted(quotes, key=len, reverse=True):
        text = text.replace(quote, "")
    return len({ch for ch in text if ch.isalnum()}) >= 2


def _grounded(row: Observation, quote: str, statements: dict[str, str]) -> bool:
    # 不能把属性表中某一候选的局部特征截出来充作对照。允许现场短句独立成分句，
    # 也允许“样板……”等自带参照对象的短语嵌在句内。
    def contains(text: str) -> bool:
        return quote in text and (
            bool(_LOCAL.search(quote))
            or quote.strip("。") in (s.strip() for s in re.split(r"[，。；：,;:\n]", text))
        )

    facts = [statements[f] for f in row.facts]
    return (
        any(ch.isalnum() for ch in quote)
        and quote not in row.cells
        and not _REFERENCE.search(quote)
        and contains(row.claim)
        and any(contains(f) for f in facts)
        and has_details(row.claim, [quote])
        and has_details(" ".join(facts), [quote])
    )


def _external_rule(rows: list[Observation], statements: dict[str, str]) -> bool:
    """旧稿没有引文。只认多列同时借用题外合取规则的强信号，单凭没写“样板”不报。"""
    if len(rows) < 2:
        return False
    local = {f for row in rows for f in row.facts}
    for row in rows:
        if row.criterion or row.shifts or _LOCAL.search(row.claim):
            return False
        if any(_LOCAL.search(statements[f]) for f in row.facts):
            return False
        if {c.relation for c in row.cells.values()} != {"compatible", "contradiction"}:
            return False
        if sum(bool(_NEEDS.search(c.reason)) for c in row.cells.values()) < 2:
            return False
    # 同一条题外规定必须与每列的观察和绑定事实都有共同的可见特征。
    for key, statement in statements.items():
        if key in local or not re.search(r"须|只能|应当|要求|所需", statement):
            continue
        if not re.search(r"且|同时|并|以及", statement):
            continue
        terms = re.findall(r"(?=([一-鿿]{2}))", statement)
        if all(
            any(t in row.claim and any(t in statements[f] for f in row.facts) for t in terms)
            for row in rows
        ):
            return True
    return False


def check_criteria(
    intent: Intent, target: StructuralScenario, proofs: Sequence[Proof], banned: Sequence[str]
) -> None:
    """常规证明与消融已通过。按最小证明分别检查，禁止拼接互斥路径的前提。"""
    statements = {f.id: f.statement for f in target.truth.facts}
    questions = {q.id: q for q in intent.questions}
    missing: list[str] = []
    for proof in proofs:
        q = questions[proof.cp]
        rows = [o for o in q.observations if o.knowledge in proof.materials]
        local = {*proof.keys, *proof.materials, *(f for row in rows for f in row.facts)}
        reasons = [c.reason for row in rows for c in row.cells.values()]
        reasons.extend(r.reason for r in q.joint if set(r.observations) <= set(proof.materials))
        if any(ref not in local for text in reasons for ref in _REFERENCE.findall(text)):
            raise IntentError(
                issues.E_CP_UNINFERABLE,
                "排除理由引用题外编号，须在同一证明的 observations 与绑定事实内给出依据",
                q.id,
                *proof.materials,
            )
        declared = any(row.criterion for row in rows)
        if not declared and not q.joint and _external_rule(rows, statements):
            missing.extend((q.id, *proof.materials))
        for row in rows:
            quote = row.criterion
            if quote is None:
                # 一套证明开始标注后，每个独立判负的维度都要有依据。
                # 联立所用的未知行和值班时段本身不另造筛选标准。
                if (
                    declared
                    and row.shifts is None
                    and any(c.relation == "contradiction" for c in row.cells.values())
                ):
                    missing.extend((q.id, row.knowledge))
                continue
            if not _grounded(row, quote, statements) or any(
                quote == candidate.proposition for candidate in q.candidates
            ):
                missing.extend((q.id, row.knowledge, *row.facts))
    if missing:
        raise IntentError(
            issues.E_CP_UNINFERABLE,
            "题内缺少可核对的判别基准。逐项把独立对照短句写入 criterion、claim 和绑定的"
            " fact.statement，并列出候选差异，不借题外规则",
            *dict.fromkeys(missing),
        )
    # 不能强制 G6 保留本槽禁止的词，也不能把过长引文推给摘要或下游补丁。
    resolve_targets(target, intent, banned)
    criteria = journal_criteria(intent, target)
    evidence = journal_evidence(intent, target)
    for q in intent.questions:
        # 一条结构化属性已可恢复时，其他维度不能通过改写 reason 或省略 detail
        # 退回到仅检查字数。时序及联立命题按各自的证明验证。
        if not q.joint and any(o.knowledge in evidence for o in q.observations):
            for obs in q.observations:
                if obs.shifts is None and obs.knowledge not in evidence:
                    raise IntentError(
                        issues.E_CP_UNINFERABLE, "同题各观察须完整填写 detail", q.id, obs.knowledge
                    )
    for k in target.qualities.knowledge:
        quotes = criteria.get(k.id, [])
        attributes = evidence.get(k.id, [])
        if not quotes and not attributes:
            continue
        forbidden = [
            *FORBIDDEN_TERMS,
            *banned,
            "[DRAFT:",
            *(t for f in target.truth.facts if f.id not in k.fact_refs for t in f.spoiler_terms),
        ]
        material = "。".join([*quotes, *map(compact_row, attributes)])
        if text_length(material) > (60 if attributes else 58) or any(
            t in material for t in forbidden if t.strip()
        ):
            raise IntentError(
                issues.E_CP_UNINFERABLE,
                "criterion 与逐项 detail 合写超出笔记字限或含未许可词，"
                "缩短可见短语，避免跨事实重复声明剧透词",
                k.id,
                *k.fact_refs,
            )


def journal_criteria(intent: Intent, target: StructuralScenario) -> dict[str, list[str]]:
    """只下发已定位的短引文。摘要继承各原件的对照，跨题共享时去重。"""
    quotes: dict[str, list[str]] = {}
    for q in intent.questions:
        for obs in q.observations:
            if obs.criterion:
                quotes.setdefault(obs.knowledge, []).append(obs.criterion)
    result = {}
    for k in target.qualities.knowledge:
        values = [v for src in k.summary_of or [k.id] for v in quotes.get(src, [])]
        if values:
            result[k.id] = list(dict.fromkeys(values))
    return result


def journal_evidence(intent: Intent, target: StructuralScenario) -> dict[str, list[EvidenceRow]]:
    """按证明来源展开每个原件及其摘要。所有依赖同一原件的表现使用同一份属性表。"""
    facts = {f.id: f.statement for f in target.truth.facts}
    originals: dict[str, list[EvidenceRow]] = {}
    declared = any(
        cell.detail for q in intent.questions for o in q.observations for cell in o.cells.values()
    )
    for q in intent.questions:
        for o in q.observations:
            row = observation_evidence(o, [facts[f] for f in o.facts], declared)
            if row and row not in originals.setdefault(o.knowledge, []):
                originals[o.knowledge].append(row)
    return {
        k.id: rows
        for k in target.qualities.knowledge
        if (rows := [r for src in k.summary_of or [k.id] for r in originals.get(src, [])])
    }
