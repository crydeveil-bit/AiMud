"""完全离线的录制响应回放。匹配实际请求、槽位和试次，绝不回退到供应商。"""

import json
from collections import defaultdict, deque
from pathlib import Path
from threading import Lock

from pydantic import BaseModel

from aimud.contracts.pipeline import content_digest
from aimud.llm import FakeLLMClient, Request
from aimud.orchestrator.diagnostics import replay
from aimud.text_gates.dispatch import CallSite, site


def playback_key(
    layer: str,
    tier: str,
    version: str,
    system: str,
    user: str,
    schema: type[BaseModel],
    temperature: float | None,
) -> str:
    return content_digest(
        [
            site.get(CallSite(layer)),
            layer,
            tier,
            version,
            system,
            user,
            schema.model_json_schema(),
            temperature,
        ]
    )


class Playback(FakeLLMClient):
    def __init__(self, root: Path):
        # 只接受同一输入版本的事件。完整性检查先于取用，防止混入其他运行的答卷。
        rows = replay(root)
        identity = {(r["run"], r["inputs"]) for r in rows}
        if len(identity) != 1:
            raise ValueError("需要唯一运行与输入版本")
        self.records: dict[str, deque[str]] = defaultdict(deque)
        self._record_lock = Lock()
        self.root = root
        keys = {r["request"]: r["playback_key"] for r in rows if r["event"] == "request"}
        for row in rows:
            if row["event"] == "response":
                self.records[keys[row["request"]]].append(row["artifact"])
        super().__init__(self._answer)

    def _answer(self, req: Request) -> object:
        key = playback_key(
            req.layer,
            req.tier,
            req.prompt_version,
            req.system_prompt,
            req.user_prompt,
            req.schema,
            req.temperature,
        )
        with self._record_lock:
            if not self.records.get(key):
                raise LookupError("缺少与当前读集和试次一致的录制答卷")
            artifact = self.records[key].popleft()
        item = json.loads((self.root / "private" / f"{artifact}.json").read_bytes())
        if content_digest(item) != artifact:
            raise ValueError("录制答卷摘要不一致")
        return item
