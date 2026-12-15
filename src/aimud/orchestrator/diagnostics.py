"""可导出事件只放枚举、数字、ID 和摘要。完整门禁输入及判决仅落在本机私有目录。"""

import json
import threading
from collections.abc import Sequence
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from typing import Any

from pydantic_core import to_jsonable_python

from aimud.contracts.enums import Severity
from aimud.contracts.issues import Issue
from aimud.contracts.llm import LLMClient, ModelTier
from aimud.contracts.pipeline import content_digest
from aimud.llm import DefaultLLMClient
from aimud.orchestrator.checkpoints import Checkpoints, atomic_write, run_directory

SRC = Path(__file__).resolve().parents[1]
ROOT = SRC.parents[1]

# v2 尚未合并 G6 时，可在渲染提示更新后按输入摘要和当前门禁复核已完成分片。
# 不包含 S1、规划器、联合共写提示、合同或风格变更。
_RENDER_UPDATE = {
    "prompts/G6/render.v2.md",
    "prompts/M8/patch.v2.md",
    "prompts/M9/critic.v1.md",
    "prompts/M12a/interactables.v1.md",
    "prompts/M12a/spoiler.v1.md",
    "src/aimud/compiler/g6_render.py",
    "src/aimud/orchestrator/diagnostics.py",
    "src/aimud/orchestrator/pipeline.py",
}
_REVIEW_PROMPTS = ("prompts/M12a/", "prompts/M9/", "prompts/M8/", "src/aimud/critic/")
# 只计入实际参与 S1 / G6 写作的版本。M8、M12a、M9 的变化不能重开六轮总额。
_G6_WRITERS = (
    "prompts/G6/render.v2.md",
    "prompts/G6/joint.v1.md",
    "src/aimud/compiler/g6_guidance.py",
    "src/aimud/compiler/g6_context.py",
    "src/aimud/compiler/g6_budget.py",
    "src/aimud/compiler/g6_render.py",
)
_S1_WRITERS = ("prompts/S1/intent.v1.md", "src/aimud/compiler/planner/semantic.py")
_OUTSIDE_COMPILER = ("src/aimud/runtime/", "src/aimud/meta/", "src/aimud/tools/")


def route(client: LLMClient, tier: ModelTier) -> str:
    identity = [type(client).__module__, type(client).__qualname__, tier]
    if isinstance(client, DefaultLLMClient):
        endpoint = client.config.tiers.get(tier)
        if endpoint is not None:
            return content_digest(
                [
                    identity,
                    client.injected_transport,
                    endpoint.model_dump(
                        exclude={
                            "api_key_env",
                            "input_usd_per_mtok",
                            "output_usd_per_mtok",
                            "cache_read_usd_per_mtok",
                            "timeout_sec",
                            "stream_deadline_sec",
                        }
                    ),
                ]
            )
    return content_digest(identity)


def versions() -> dict[str, str]:
    """只读代码、契约、策略、实际提示和风格。不把可追加的额度或日志位置当作生成输入。"""
    paths = [
        *SRC.rglob("*.py"),
        *(ROOT / "prompts").glob("*/*.md"),
        ROOT / "docs/design/style-guide.md",
    ]
    return {
        p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in sorted(paths)
    }


class Audit:
    def __init__(self, store: Checkpoints, run_id: str):
        self.root = store.root
        self.run = content_digest(run_id)
        self.store = store
        self.lock = threading.Lock()
        self.start = perf_counter()

    def record(self, event: str, **fields: object) -> None:
        with self.lock:
            state = self.store.state
            row = dict(
                run=self.run,
                inputs=state.inputs,
                candidate=state.candidate,
                event=event,
                time=datetime.now(UTC).isoformat(),
                elapsed_ms=round((perf_counter() - self.start) * 1000),
                **fields,
            )
            with (self.root / "events.jsonl").open("a", encoding="utf8") as file:
                file.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")

    def local(self, value: object) -> str:
        """按内容寻址存放只读副本，事件流不记录原始文本或模型私有推理。"""
        public = to_jsonable_python(value, by_alias=True)
        digest = content_digest(public)
        folder = run_directory(self.root, "private")
        path = folder / f"{digest}.json"
        with self.lock:
            if not path.exists():
                atomic_write(path, json.dumps(public, ensure_ascii=False, allow_nan=False).encode())
        return digest

    def gate(self, name: str, issues: Sequence[Issue], **data: object) -> None:
        errors = [i.code for i in issues if i.severity == Severity.error]
        self.record(
            "gate",
            gate=name,
            verdict="fail" if errors else "pass",
            codes=errors,
            artifact=self.local(dict(issues=issues, **data)),
        )

    def skip(self, reason: str, *names: str) -> None:
        for name in names:
            self.record("gate", gate=name, verdict="skip", reason=reason)

    def dependencies(self) -> None:
        current = versions()
        state = self.store.state
        changed = sorted(
            p
            for p in state.versions.keys() | current.keys()
            if current.get(p) != state.versions.get(p)
        )
        if changed:
            # 留下完整版本记录，但运行时或离线工具调整不影响编译读集。
            relevant = [p for p in changed if not p.startswith(_OUTSIDE_COMPILER)]
            invalidate: tuple[str, ...]
            reset: list[str] = []
            pending = [
                key
                for key in state.retries
                if key.startswith(("G6/SC_", "G6/global")) and key not in state.entries
            ]
            # 没有已知读集的旧检查点按冷启动处理。只改文字模板不重生成结构。
            if not relevant:
                invalidate = ()
            elif (
                pending
                and "prompts/G6/render.v2.md" in relevant
                and set(relevant) <= _RENDER_UPDATE
                and state.versions.keys() == current.keys()
                and {"G1/S1", "G5.5"} <= state.entries.keys()
                and "G6" not in state.entries
            ):
                invalidate = ("G7",)
                # 新提示下仅给未完成的普通分片重开额度，历史次数仍计入总账。
                reset = pending
            elif all(p.startswith(_REVIEW_PROMPTS) for p in relevant):
                invalidate = ("G7",)
            elif all(
                p in _G6_WRITERS or p.startswith(("prompts/G6/", "docs/design/", *_REVIEW_PROMPTS))
                for p in relevant
            ):
                invalidate = ("G6", "G7")
            else:
                invalidate = ("G",)
                state.rejected.clear()
                state.retire_repairs()
            if invalidate != ("G7",):
                reset = [
                    k
                    for k in state.retries
                    if k.startswith(("G6/", "G1/S1")) and k.startswith(invalidate)
                ]
            for key in reset:
                state.exhausted.pop(key, None)
                state.prior_retries += state.retries.pop(key)
                state.scene_feedback.pop(key, None)
                if state.feedback_target == key:
                    state.feedback_target = state.feedback = ""
            # 切换后即使在新草稿写入前中断，也能辨认回切旧版的 S1 / G6 读集。
            state.uses_s1 |= "G1/S1" in state.entries
            writers = _G6_WRITERS + (_S1_WRITERS if state.uses_s1 else ())
            has_draft = (
                state.writer is not None
                or state.uses_s1
                or any(k.startswith("G6") for k in state.entries)
            )
            if state.versions and has_draft and any(p in writers for p in relevant):
                state.change_writer(
                    content_digest([state.versions.get(p) for p in writers]),
                    content_digest([current.get(p) for p in writers]),
                )
                state.candidate += 1
            elif state.versions and any(
                p.startswith(("prompts/G6/", "prompts/M8/patch.", "prompts/M12a/"))
                for p in relevant
            ):
                # 诊断依据变化只重置局部分桶，不跨越该写作版本的总上限。
                state.reset_text_retries()
            removed = [k for k in state.entries if k.startswith(invalidate)]
            self.record(
                "dependencies", changed=changed, invalidated=removed, artifact=self.local(current)
            )
            state.versions = current
            self.store.invalidate(removed)


def replay(root: Path) -> list[dict[str, Any]]:
    """无网络重读本机事件及受保护判决，拒绝被改写的定位材料。"""
    rows = []
    for line in (root / "events.jsonl").read_bytes().splitlines():
        row = json.loads(line)
        if "artifact" in row:
            key = row["artifact"]
            if (
                not isinstance(key, str)
                or len(key) != 64
                or any(c not in "0123456789abcdef" for c in key)
            ):
                raise ValueError("无效的摘要")
            record = json.loads((root / "private" / f"{key}.json").read_bytes())
            if content_digest(record) != key:
                raise ValueError("诊断记录摘要不一致")
            if row["event"] == "gate":
                errors = [i["code"] for i in record["issues"] if i["severity"] == "error"]
                if errors != row["codes"] or row["verdict"] != ("fail" if errors else "pass"):
                    raise ValueError("门禁记录与判决不一致")
        rows.append(row)
    return rows
