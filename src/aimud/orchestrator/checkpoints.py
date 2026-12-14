"""内容寻址的阶段产物与活动检查点索引。先发布产物，再原子切换索引。"""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from pydantic import BaseModel, Field

from aimud.contracts.issues import E_HASH_MISMATCH
from aimud.contracts.meta import Digest
from aimud.contracts.pipeline import Layer, LayerEnvelope, content_digest


def run_directory(workdir: Path, run_id: str) -> Path:
    if (
        not run_id.strip()
        or run_id in {".", ".."}
        or "/" in run_id
        or "\\" in run_id
        or any(ord(ch) < 32 for ch in run_id)
    ):
        raise ValueError("运行编号必须是单个非空目录名")
    root = workdir.resolve()
    path = root / run_id
    if path.is_symlink() or path.resolve().parent != root:
        raise ValueError("运行目录越界")
    path.mkdir(parents=True, exist_ok=True)
    return path


def atomic_write(path: Path, data: bytes) -> None:
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class Ref(BaseModel):
    layer: Layer
    digest: Digest
    parents: list[Digest]
    context: Digest | None = None
    revision: Digest | None = None


class Manifest(BaseModel):
    inputs: Digest
    entries: dict[str, Ref] = Field(default_factory=dict)
    retries: dict[str, int] = Field(default_factory=dict)
    # retries["T"] 仍是本轮总数，分项不重复计入 provenance。旧索引只有总数。
    text_retries: dict[str, int] = Field(default_factory=dict)
    prior_text_retries: int = 0
    # 仅记录末次答卷已被本地门禁拒绝的读集。超时和未发出的第 4 次请求不在此列。
    exhausted: dict[str, tuple[Digest, str]] = Field(default_factory=dict)
    prior_retries: int = 0
    scene_feedback: dict[str, str] = Field(default_factory=dict)
    feedback: str = ""
    feedback_target: str = ""
    elapsed: float = 0.0
    spent: float = 0.0
    pending_usd: float = 0
    versions: dict[str, Digest] = Field(default_factory=dict)
    candidate: int = 1
    rejected: dict[Digest, str] = Field(default_factory=dict)
    repairs: list[Digest] = Field(default_factory=list)
    l0: int = 0
    prompts: list[tuple[str, str]] = Field(default_factory=list)
    models: list[tuple[str, str]] = Field(default_factory=list)

    @property
    def text_total(self) -> int:
        return self.prior_text_retries + self.retries.get("T", 0)

    def reset_text_retries(self) -> None:
        """新候选或新提示可重开局部额度，保留本次编译的总上限和历史账。"""
        retired = self.retries.pop("T", 0)
        self.prior_retries += retired
        self.prior_text_retries += retired
        self.text_retries.clear()


class Checkpoints:
    def __init__(self, root: Path, inputs: str):
        self.root = root
        self._defer = False
        self.index = root / "checkpoints.json"
        self.state = Manifest(inputs=inputs)
        if self.index.exists():
            old = Manifest.model_validate_json(self.index.read_bytes())
            if old.inputs == inputs:
                self.state = old
            else:
                # 同一 run_id 更换了路由或输入也不能清空已付和待核费用。
                self.state.spent = old.spent
                self.state.pending_usd = old.pending_usd

    def archive_outputs(self) -> None:
        """同名任务重跑时保存上一版，不让上次的发行包被误认成本次产物。"""
        if not self.index.exists():
            return
        for name in ("result", "frozen", "play"):
            path = self.root / f"{name}.json"
            if path.is_file() and not path.is_symlink():
                history = run_directory(self.root, "history")
                digest = sha256(path.read_bytes()).hexdigest()
                path.replace(history / f"{name}-{digest}.json")

    @contextmanager
    def publication(self) -> Iterator[None]:
        """分片、总包、重试次数和作废指针必须原子切换。失败不回滚已结算账单。"""
        if self._defer:
            raise RuntimeError("检查点不能嵌套发布")
        before = self.state.model_copy(deep=True)
        self._defer = True
        try:
            yield
            self._defer = False
            self.flush()
        except BaseException:
            self._defer = False
            self.state.entries = before.entries
            self.state.retries = before.retries
            self.state.text_retries = before.text_retries
            self.state.repairs = before.repairs
            raise

    def flush(self) -> None:
        if self._defer:
            return
        atomic_write(self.index, self.state.model_dump_json().encode())

    def _path(self, ref: Ref) -> Path:
        suffix = f"-{ref.revision}" if ref.revision else ""
        return self.root / f"{ref.layer}-{ref.digest[:12]}{suffix}.json"

    def save[T](
        self, key: str, value: LayerEnvelope[T], context: str | None = None
    ) -> LayerEnvelope[T]:
        if content_digest(value.content) != value.content_hash:
            raise ValueError(E_HASH_MISMATCH)
        ref = Ref(
            layer=value.layer, digest=value.content_hash, parents=value.parents, context=context
        )
        path = self._path(ref)
        data = value.model_dump_json(by_alias=True).encode()
        if path.exists():
            previous = path.read_bytes()
            old = LayerEnvelope[Any].model_validate_json(previous)
            if old.content_hash != value.content_hash:
                raise ValueError(E_HASH_MISMATCH)
            # 相同内容重新绑定到不同父节点时，旧索引仍须指向完整的旧信封。
            if previous != data:
                ref.revision = sha256(data).hexdigest()
                path = self._path(ref)
        atomic_write(path, data)
        self.state.entries[key] = ref
        self.flush()
        return value

    def load[T: BaseModel](
        self, key: str, schema: type[T], parents: list[str], *, context: str | None = None
    ) -> LayerEnvelope[T] | None:
        ref = self.state.entries.get(key)
        if ref is None or ref.context != context:
            return None
        if ref.parents != parents and context is None:
            return None
        path = self._path(ref)
        if not path.is_file():
            return None
        # JSON Schema 与 LayerEnvelope 的 JCS 摘要双重检查。
        data = path.read_bytes()
        if ref.revision and sha256(data).hexdigest() != ref.revision:
            raise ValueError(E_HASH_MISMATCH)
        document = LayerEnvelope[Any].model_validate_json(data)
        item = schema.model_validate(document.content)
        raw = LayerEnvelope[T].model_validate({**document.model_dump(), "content": item})
        if raw.content_hash != ref.digest or raw.layer != ref.layer or raw.parents != ref.parents:
            raise ValueError(E_HASH_MISMATCH)
        if parents != ref.parents:
            # 仅分片可在直接输入摘要未变时重新绑定到新一轮的父产物。
            return self.save(key, raw.model_copy(update={"parents": parents}), context)
        return raw

    def invalidate(self, keys: list[str]) -> None:
        for key in keys:
            self.state.entries.pop(key, None)
        self.flush()
