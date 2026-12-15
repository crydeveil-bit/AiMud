"""S1 可见属性表。只传标的和短语，不把排除理由、关系或正确位交给写手。"""

import re
from collections import Counter
from collections.abc import Sequence

from aimud.compiler.planner.intent import IntentError, Observation
from aimud.contracts import issues

type EvidenceRow = dict[str, str]

_SEP = re.compile(r"[，。；：,;:\n]")
_JOIN = frozenset("、与和")
_RETRACTION = re.compile(
    r"^(?:但|然而|可|而|其实|实际(?:上)?|以上|上述|前述|这些|均|皆|都|全|却|恰恰|并|为|是|的记录|记录|说法)*"
    r"(?:并非如此|非如此|不属实|不可信|不成立|作废|伪造|假的|相反|有误|错误|无效|并非$|不是$|不对$)"
)
_AFFIRMATIVE = (
    "同为",
    "均为",
    "皆为",
    "都是",
    "同是",
    "各为",
    "各是",
    "为",
    "是",
    "均",
    "都",
    "各",
)


def _subjects(clause: str, names: Sequence[str]) -> tuple[list[str], str]:
    """只解析显式同属性并列，如“灰袋、白袋底缝双线”。不按出现次序猜省略的名字。"""
    found: list[str] = []
    while True:
        name = next((n for n in names if clause.startswith(n)), None)
        if not name:
            return found, clause
        found.append(name)
        clause = clause[len(name) :]
        if clause[:1] not in _JOIN or not any(clause[1:].startswith(n) for n in names):
            return found, clause
        clause = clause[1:]


def _legacy_table(row: Observation, text: str) -> EvidenceRow:
    """旧稿仅接受完整显式的属性表。散文、联立和时段题不能靠分词臆造证据。"""
    if not row.criterion or not text.startswith(row.criterion):
        return {}
    names = sorted(row.cells)
    table: EvidenceRow = {}
    # 无关背景句不能使完整的属性表消失。保留句内所有分句，避免将散文误作表格。
    clauses = (
        sentence
        for sentence in text.removeprefix(row.criterion).split("。")
        if any(n in sentence for n in names)
    )
    for clause in _SEP.split("。".join(clauses)):
        if not clause:
            continue
        subjects, detail = _subjects(clause, names)
        if not subjects or not detail:
            return {}
        for name in subjects:
            if name in table:
                return {}
            table[name] = detail
    return table if table.keys() == row.cells.keys() else {}


def observation_evidence(row: Observation, facts: Sequence[str], declared: bool) -> EvidenceRow:
    """新稿逐格核对；旧稿则从逐项列举的现场表恢复，不用模型猜同义词。"""
    details = {n: c.detail for n, c in sorted(row.cells.items()) if c.detail}
    if declared:
        if (
            details.keys() != row.cells.keys()
            or any(
                len(d) < 2
                or not d.isalnum()
                or not row.cells[n].reason.startswith(n + d)
                or any(key in d for key in row.cells)
                for n, d in details.items()
            )
            or not covers_evidence(row.claim, [details])
            or not covers_evidence("。".join(facts), [details])
        ):
            raise IntentError(
                issues.E_CP_UNINFERABLE,
                "每格都须填至少两字的可见 detail，reason 以 value+detail 起首，"
                "claim 与绑定事实逐项写同一短句，同属性标的可用顿号合写",
                row.knowledge,
                *row.facts,
            )
    else:
        details = _legacy_table(row, row.claim)
        # 旧稿可能将“朝向入口/背向入口”在 claim 中改述；优先绑定事实中的原样对照。
        for fact in facts:
            table = _legacy_table(row, fact)
            if table and (not details or row.criterion in table.values()):
                details = table
                break
    # 同一可见属性无法既证明排除、又证明相容。unknown 不推断为任一极性。
    polarity: dict[str, str] = {}
    for name, detail in details.items():
        relation = row.cells[name].relation
        if relation != "unknown" and polarity.setdefault(detail, relation) != relation:
            raise IntentError(
                issues.E_FACT_CONFLICT, "同一观察属性不能同时相容和排除", row.knowledge
            )
    return details


def _abbreviations(row: EvidenceRow, criteria: Sequence[str]) -> dict[str, str]:
    """摘要可省去已在对照中出现的公共名词，不能省掉区分位或否定词。"""
    sample = next(iter(row.values()))
    for k in range(len(sample) - 2, 0, -1):
        stem = sample[:k]
        if (
            not re.search(r"不|无|非|未|否|没", stem)
            and all(v.startswith(stem) and len(v) - k >= 2 for v in row.values())
            and any(q.startswith(stem) for q in criteria)
        ):
            return {v[k:]: v for v in row.values()}
    return {}


def covers_evidence(text: str, rows: Sequence[EvidenceRow], criteria: Sequence[str] = ()) -> bool:
    """原件、摘要和直接授证各自独立验收。每个标的与属性必须同句配对，逐行计数。"""
    clauses = [clause.strip() for clause in _SEP.split(text)]
    if not set(criteria).issubset(clauses):
        return False  # 对照须独立可见，不能借某个候选属性中的同一串字充数。
    expected = Counter((name, detail) for row in rows for name, detail in row.items())
    names = sorted({name for name, _ in expected}, key=len, reverse=True)
    aliases = [_abbreviations(row, criteria) for row in rows] if criteria else []
    samples = any(c.startswith("留样") for c in criteria)
    for clause in clauses:
        if not clause or clause in criteria:
            continue
        if (
            samples
            and clause.startswith("留样")
            and clause.removeprefix("留样") in {d for _, d in expected}
        ):
            return False  # 保留了正确对照也不能另附一个相反样本。
        subjects, detail = _subjects(clause, names)
        if not subjects and (any(n in clause for n in names) or _RETRACTION.match(clause)):
            return False
        for n in subjects:
            if not expected[n, detail]:
                # 只允许能唯一还原到该候选某一条原属性的省写。
                options = {a[detail] for a in aliases if detail in a and expected[n, a[detail]]}
                if not options and not any(word in detail for word in "不非未无没否"):
                    prefix = next((word for word in _AFFIRMATIVE if detail.startswith(word)), "")
                    if prefix:
                        stripped = detail[len(prefix) :]
                        options = (
                            {stripped}
                            if expected[n, stripped]
                            else {
                                a[stripped]
                                for a in aliases
                                if stripped in a and expected[n, a[stripped]]
                            }
                        )
                if len(options) != 1:
                    return False
                expected[n, options.pop()] -= 1
            else:
                expected[n, detail] -= 1
    return not any(expected.values())


def compact_row(row: EvidenceRow) -> str:
    """生成可行的短写上界，供 S1 在 G6 分片之前检查摘要容量。"""
    groups: dict[str, list[str]] = {}
    for name, detail in row.items():
        groups.setdefault(detail, []).append(name)
    return "，".join("、".join(names) + detail for detail, names in groups.items())
