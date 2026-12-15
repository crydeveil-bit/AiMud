"""按实际 HTTP 尝试预占。未知费用单列，占用额度但不并入已确认账单。"""

import json
import math
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from threading import RLock

from aimud.contracts.llm import BudgetLimitExceeded, LLMCallLog, LLMConfig, ProviderEndpoint

DEFAULT_MAX_TOKENS = 8192

# 盲测与 G6 共用 mid 端点。按提示词用途区分，给 G6 的思考和正文共留足空间。
_OUTPUT_LIMITS = {
    "M12a/confirm": (2048, 4096, 8192),
    "M12a/blind": (2048, 4096, 8192),
    "M12a/interactables": (4096,),
    "M12a/spoiler": (4096,),
    "M9/critic": (16384, 24576, 32768),
    "G6/joint": (32768,),
    "G6/render": (32768,),
}


def resolve_output_limit(
    endpoint: ProviderEndpoint,
    prompt_version: str,
    output_limit: int | None = None,
    *,
    truncations: int = 0,
) -> int:
    """取用途、端点、单次请求中最小的上限。未指定任何上限才用通用缺省值。"""
    if output_limit is not None and (type(output_limit) is not int or output_limit <= 0):
        raise ValueError("output_limit 必须是正整数")
    purpose = re.sub(r"\.v[1-9][0-9]*\Z", "", prompt_version)
    # 仅明确的 length/max_tokens 计数，普通格式纠错沿用原档。
    steps = _OUTPUT_LIMITS.get(purpose)
    # 思考与正文共用输出额度。盲测两组必须同档，不检查笔记有无、题目或答案。
    if purpose in {"M12a/blind", "M12a/confirm"} and endpoint.thinking == "enabled":
        steps = (8192, 12288)
    elif purpose == "M9/critic" and endpoint.thinking == "enabled":
        steps = (24576, 32768)
    elif purpose == "S1/intent" and endpoint.max_tokens is None:
        steps = (32768,)
    elif prompt_version == "M8/patch.v2":
        # 保留普通补丁的首发预占。大补丁若思考耗尽整档，只在该请求内升档。
        steps = (16384, 24576, 32768) if endpoint.thinking == "enabled" else (4096, 8192, 16384)
    purpose_limit = steps[min(truncations, len(steps) - 1)] if steps else None
    limits = (purpose_limit, endpoint.max_tokens, output_limit)
    return min((value for value in limits if value is not None), default=DEFAULT_MAX_TOKENS)


def _usd(*amounts: float) -> float:
    return float(sum(Decimal(str(value)) for value in amounts))


def upper_cost(endpoint: ProviderEndpoint, wire_bytes: int, output_limit: int) -> float:
    """计入序列化后的工具、完整 schema 及模板余量，不假定缓存优惠。

    本地按每个 UTF-8 字节一个输入 token 外加 256 个协议 token 估算。
    供应商另加系统消息或超出所声明的输出上限时，记录超预占，按实扣费。
    """
    rate = max(endpoint.input_usd_per_mtok, endpoint.cache_read_usd_per_mtok)
    return float(
        (
            (wire_bytes + 256) * Decimal(str(rate))
            + output_limit * Decimal(str(endpoint.output_usd_per_mtok))
        )
        / 1_000_000
    )


@dataclass
class BatchBudget:
    """只在锁内改变预占、敞口、实付和审计记录，等待网络时不持锁。"""

    total_usd: float = 0.0
    runs: dict[str, float] = field(default_factory=dict)
    lock: RLock = field(default_factory=RLock, repr=False)
    reserved: dict[str, float] = field(default_factory=dict)
    pending: dict[str, float] = field(default_factory=dict)
    _holds: dict[str, dict[str, float]] = field(default_factory=dict, repr=False)

    def in_flight(self, run: str) -> bool:
        with self.lock:
            return bool(self._holds.get(run))

    def update_hold(self, run: str, call: str, amount: float | None) -> None:
        # 按 call_id 删除预占，避免先累加再减去不同量级的浮点数留下假余额。
        holds = self._holds.setdefault(run, {})
        if amount is None:
            del holds[call]
        else:
            holds[call] = amount
        self.reserved[run] = _usd(*holds.values())

    def remaining(self, config: LLMConfig, run: str) -> tuple[float, float]:
        with self.lock:
            return (
                _usd(
                    config.run_budget_usd,
                    -self.runs.get(run, 0),
                    -self.reserved.get(run, 0),
                    -self.pending.get(run, 0),
                ),
                _usd(
                    config.batch_budget_usd,
                    -self.total_usd,
                    *(-x for x in self.reserved.values()),
                    *(-x for x in self.pending.values()),
                ),
            )

    def require(self, config: LLMConfig, run: str, amount: float) -> None:
        available = min(self.remaining(config, run))
        if not math.isfinite(amount) or available <= 0 or available < amount:
            raise BudgetLimitExceeded("单次或批量编译剩余额度不足以预占请求上界")


@dataclass
class Attempt:
    """一个 L0 尝试。可能包含多次物理传输，失败重发必须重新预占。"""

    batch: BatchBudget
    config: LLMConfig
    base: LLMCallLog
    path: Path
    events: list[dict[str, object]]
    wire: int = 0
    hold: float | None = None
    has_unconfirmed_wire: bool = False
    details: dict[str, object] = field(default_factory=dict)
    usage: tuple[int, int, int, float] | None = None

    @property
    def run(self) -> str:
        return self.base.run_id

    def _event(self, kind: str, **details: object) -> None:
        # 调用方持有 batch.lock。快照同时覆盖改换日志目录后从检查点补入的余额。
        run_left, batch_left = self.batch.remaining(self.config, self.run)
        entry: dict[str, object] = {
            "event": kind,
            "run_id": self.run,
            "layer": self.base.layer,
            "tier": self.base.tier,
            "call_id": self.base.call_id,
            "attempt": self.base.attempt,
            "wire": self.wire,
            "spent_usd": self.batch.runs.get(self.run, 0),
            "pending_usd": self.batch.pending.get(self.run, 0),
            "reserved_usd": self.batch.reserved.get(self.run, 0),
            "run_remaining_usd": run_left,
            "batch_remaining_usd": batch_left,
            **details,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(entry, allow_nan=False, separators=(",", ":")) + "\n")
            if kind == "reserved" and details.get("mode") != "offline":
                out.flush()
                os.fsync(out.fileno())
        self.events.append(entry)

    def begin(self, mode: str, size: int, limit: int, retry: int = 0) -> None:
        self.wire += 1
        endpoint = self.config.tiers[self.base.tier]
        amount = upper_cost(endpoint, size, limit)
        self.details = dict(
            mode=mode,
            request_bytes=size,
            output_limit=limit,
            http_retry=retry,
            estimate_usd=amount if math.isfinite(amount) else None,
        )
        with self.batch.lock:
            self.batch.require(self.config, self.run, amount)
            self.hold = amount
            self.batch.update_hold(self.run, self.base.call_id, amount)
            try:
                self._event("reserved", **self.details)
            except BaseException:
                self._release(uncertain=False)
                raise

    def _release(self, *, uncertain: bool) -> None:
        if self.hold is None:
            return
        self.batch.update_hold(self.run, self.base.call_id, None)
        if uncertain:
            self.has_unconfirmed_wire = True
            self.batch.pending[self.run] = _usd(self.batch.pending.get(self.run, 0), self.hold)
        self.hold = None

    def rejected(self, status: int | None, cause: str) -> None:
        # 限流、参数和鉴权拒绝没有生成。中断、超时和上游 5xx 则可能已计费。
        uncertain = status is None or status == 408 or status >= 500 or cause == "sse_eof"
        with self.batch.lock:
            self._release(uncertain=uncertain)
            self.details.update(http_status=status, failure=cause)
            self._event("transport_failure", uncertain=uncertain, **self.details)

    def response(self, body: bytes, *, stream: bool, status: int) -> None:
        form = "sse" if stream and not body.lstrip().startswith(b"{") else "json"
        self.details.update(http_status=status, response_bytes=len(body), response_format=form)

    def parse_error(self, exc: Exception) -> None:
        self.details["parse_error"] = type(exc).__name__
        if isinstance(exc, json.JSONDecodeError):
            self.details["parse_position"] = exc.pos

    def settle(self, log: LLMCallLog, *, uncertain: bool = False) -> None:
        with self.batch.lock:
            if self.hold is not None:
                self.details["above_estimate"] = log.cost_usd > self.hold
            self._release(uncertain=uncertain)
            if log.cost_usd:
                self.batch.runs[self.run] = _usd(self.batch.runs.get(self.run, 0), log.cost_usd)
                self.batch.total_usd = _usd(self.batch.total_usd, log.cost_usd)
            self._event(
                "attempt",
                input_tokens=log.input_tokens,
                output_tokens=log.output_tokens,
                cache_read_tokens=log.cache_read_tokens,
                timestamp=log.timestamp,
                status=log.status,
                latency_ms=log.latency_ms,
                cost_usd=log.cost_usd,
                uncertain=self.has_unconfirmed_wire,
                **self.details,
            )


def incomplete_json_object(line: bytes) -> bool:
    """只承认被截断的 JSON 对象，不吞掉非法的完整记录。"""
    try:
        json.loads(line)
    except UnicodeDecodeError as exc:
        return (
            line.startswith(b"{")
            and exc.reason == "unexpected end of data"
            and exc.end == len(line)
        )
    except json.JSONDecodeError as exc:
        suffix = exc.doc[exc.pos :]
        if exc.doc.startswith("{") and (
            not suffix
            or exc.msg.startswith("Unterminated string")
            or (
                exc.msg == "Expecting value"
                and suffix in ("t", "tr", "tru", "f", "fa", "fal", "fals", "n", "nu", "nul", "-")
            )
            or (exc.msg.startswith("Invalid \\u") and re.fullmatch("u[0-9a-fA-F]{0,4}", suffix))
            or re.fullmatch(r"[eE][+-]?|\.", suffix)
        ):
            return True
        raise
    return False


def recover_lines(path: Path) -> Iterator[bytes]:
    """调用方在无在途请求时持账本锁。仅修复无 LF 的尾行，其余逐行严格验证。"""
    if not path.is_file():
        return
    with path.open("rb") as source:
        for line in source:
            if line.endswith(b"\n"):
                yield line
            else:
                break
        else:
            return
    partial = incomplete_json_object(line)
    if not partial:
        # 完整对象仅缺换行。先交上层做账本/类型验证，成功后再补 LF。
        yield line
    with path.open("r+b") as stream:
        stream.seek(-len(line), os.SEEK_END)
        if stream.read() != line:
            raise ValueError("恢复期间日志已改变")
        if partial:
            # 残行单独保留，最后一条完整预占继续全额计入待核。
            backup = path.with_suffix(f"{path.suffix}.{sha256(line).hexdigest()[:16]}.partial")
            with backup.open("wb") as out:
                out.write(line)
                out.flush()
                os.fsync(out.fileno())
            stream.truncate(stream.tell() - len(line))
        else:
            stream.write(b"\n")
        stream.flush()
        os.fsync(stream.fileno())


def _amount(value: object) -> float:
    if (
        not isinstance(value, int | float)
        or isinstance(value, bool)
        or not math.isfinite(value)
        or value < 0
    ):
        raise ValueError("预算日志金额无效")
    return float(value)


def recover_balances(path: Path, run_id: str) -> tuple[float, float]:
    """程序在请求在途时崩溃，最后一次预占仍按待核金额占用额度。"""
    spent = pending = reserved = 0.0
    for line in recover_lines(path):
        row = json.loads(line)
        if not isinstance(row, dict) or row.get("run_id") != run_id:
            raise ValueError("预算日志与运行编号不符")
        spent, pending, reserved = (
            _amount(row.get(k)) for k in ("spent_usd", "pending_usd", "reserved_usd")
        )
    return spent, _usd(pending, reserved)
