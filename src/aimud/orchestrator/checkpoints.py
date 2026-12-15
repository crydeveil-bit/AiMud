"""内容寻址的阶段产物与活动检查点索引。先发布产物，再原子切换索引。"""

import json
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
    temp: Path | None = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as f:
            temp = Path(f.name)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


class _Release(BaseModel):
    version: Digest
    files: dict[str, Digest]


def _version(files: dict[str, str]) -> str:
    return sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _sync_dir(path: Path) -> None:
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def read_publication(root: Path) -> dict[str, bytes]:
    """读取一次当前指针，随后只读不可变的同代文件。"""
    release = _Release.model_validate_json((root / "release.json").read_bytes())
    if set(release.files) not in ({"result.json"}, {"result.json", "frozen.json", "play.json"}):
        raise ValueError(E_HASH_MISMATCH)
    directory = root / "releases" / release.version
    if (
        _version(release.files) != release.version
        or directory.is_symlink()
        or directory.parent.is_symlink()
    ):
        raise ValueError(E_HASH_MISMATCH)
    outputs: dict[str, bytes] = {}
    for name, digest in release.files.items():
        path = directory / name
        if not path.is_file() or path.is_symlink():
            raise ValueError(E_HASH_MISMATCH)
        data = path.read_bytes()
        if sha256(data).hexdigest() != digest:
            raise ValueError(E_HASH_MISMATCH)
        outputs[name] = data
    return outputs


def _mirror(root: Path, outputs: dict[str, bytes]) -> None:
    # 兼容旧工具的根目录副本。result 最后出现，跨进程读完整三件套用 read_publication。
    for name in ("frozen.json", "play.json", "result.json"):
        if name in outputs:
            atomic_write(root / name, outputs[name])
        else:
            (root / name).unlink(missing_ok=True)
    _sync_dir(root)


def publish(root: Path, result: bytes, frozen: bytes | None, play: bytes | None) -> None:
    """按内容寻址写完整版本，release.json 是唯一提交点。失败结果不得携带旧包。"""
    success = json.loads(result)["status"] == "frozen"
    if success != (frozen is not None) or success != (play is not None):
        raise ValueError("发行状态与冻结产物不一致")
    outputs = {"result.json": result}
    if frozen is not None and play is not None:
        outputs.update({"frozen.json": frozen, "play.json": play})
    files = {name: sha256(data).hexdigest() for name, data in outputs.items()}
    release = _Release(version=_version(files), files=files)
    directory = run_directory(run_directory(root, "releases"), release.version)
    for name, data in outputs.items():
        dest = directory / name
        if dest.is_symlink() or (dest.exists() and dest.read_bytes() != data):
            raise ValueError(E_HASH_MISMATCH)
        if not dest.exists():
            atomic_write(dest, data)
    _sync_dir(directory)
    _sync_dir(directory.parent)
    # 先撤下旧版平铺视图，避免一次异常留下新旧文件拼在一起。
    for name in ("result.json", "play.json", "frozen.json"):
        (root / name).unlink(missing_ok=True)
    _sync_dir(root)
    atomic_write(root / "release.json", release.model_dump_json().encode())
    _sync_dir(root)
    _mirror(root, outputs)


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
    # prior_retries 保留全部历史；每一代写作输入分别核算六轮上限。
    writer: Digest | None = None
    uses_s1: bool = False
    retired_text: dict[Digest, int] = Field(default_factory=dict)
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
    repair_base: Digest | None = None
    retired_repairs: list[list[Digest]] = Field(default_factory=list)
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

    def change_writer(self, previous: str, current: str) -> None:
        """写作输入主动换代才切换额度。切回曾用版本不重置该版消耗。"""
        self.reset_text_retries()
        self.retired_text[self.writer or previous] = self.prior_text_retries
        self.prior_text_retries = self.retired_text.pop(current, 0)
        self.writer = current

    def retire_repairs(self) -> None:
        """归档历史哈希，只清空当前结构的可执行补丁链。"""
        if self.repairs:
            self.retired_repairs.append(self.repairs)
            self.repairs = []
        self.repair_base = None


class Checkpoints:
    def __init__(self, root: Path, inputs: str):
        self.root = root
        self._defer = False
        self.index = root / "checkpoints.json"
        self.state = Manifest(inputs=inputs)
        # 断电可发生在指针切换与旧工具副本落盘之间，重开时按已提交的版本补齐。
        if (root / "release.json").is_file() and not (root / "result.json").exists():
            _mirror(root, read_publication(root))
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
        if not self.index.exists() and not (self.root / "release.json").is_file():
            return
        for name in ("result", "play", "frozen", "release"):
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
            self.state.repair_base = before.repair_base
            self.state.retired_repairs = before.retired_repairs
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
        if key == "G5.5" and self.state.repairs:
            self.state.repair_base = content_digest(ref.parents)
        self.flush()
        return value

    def load[T: BaseModel](
        self, key: str, schema: type[T], parents: list[str], *, context: str | None = None
    ) -> LayerEnvelope[T] | None:
        ref = self.state.entries.get(key)
        if key == "G5.5" and self.state.repairs:
            # 旧版索引没有单列父摘要时，可从尚未失效的合并指针读出。
            baseline = self.state.repair_base or (content_digest(ref.parents) if ref else None)
            if baseline is not None and baseline != content_digest(parents):
                self.state.retire_repairs()
                self.flush()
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
        # 仅丢失 G5.5 时必须原样重放补丁。生成结构的父层作废才结束该代。
        if any(k.partition("/")[0] in {"G0", "G1", "G2", "G3", "G4", "G5"} for k in keys):
            self.state.retire_repairs()
        elif self.state.repairs and "G5.5" in keys and (ref := self.state.entries.get("G5.5")):
            self.state.repair_base = content_digest(ref.parents)
        for key in keys:
            self.state.entries.pop(key, None)
        self.flush()
