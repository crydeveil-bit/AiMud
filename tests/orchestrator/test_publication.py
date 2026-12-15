"""跨文件发布以单个 release.json 为准，旧路径只兼容完整的一代。"""

import json
from pathlib import Path

import pytest

from aimud.contracts.issues import E_HASH_MISMATCH
from aimud.orchestrator import checkpoints
from aimud.orchestrator.checkpoints import Checkpoints, publish, read_publication


def _outputs(seed: int) -> dict[str, bytes]:
    return {
        "result.json": json.dumps({"status": "frozen", "seed": seed}).encode(),
        "play.json": json.dumps({"play": seed}).encode(),
        "frozen.json": json.dumps({"scenario": seed}).encode(),
    }


def _publish(path: Path, data: dict[str, bytes]) -> None:
    publish(path, data["result.json"], data.get("frozen.json"), data.get("play.json"))


@pytest.mark.parametrize("phase", ["stage", "switch", "mirror", "complete"])
def test_crash_never_exposes_mixed_copies(tmp_path, monkeypatch, phase):
    old, new = _outputs(1), _outputs(2)
    _publish(tmp_path, old)
    atomic = checkpoints.atomic_write

    def interrupt(dest, data):
        if (
            (phase == "stage" and dest.name == "play.json" and dest.parent != tmp_path)
            or (phase == "switch" and dest == tmp_path / "release.json")
            or (phase == "mirror" and dest == tmp_path / "play.json")
            or (phase == "complete" and dest == tmp_path / "result.json")
        ):
            raise OSError("interrupted")
        atomic(dest, data)

    with monkeypatch.context() as m:
        m.setattr(checkpoints, "atomic_write", interrupt)
        with pytest.raises(OSError):
            _publish(tmp_path, new)
    expected = old if phase in ("stage", "switch") else new
    assert read_publication(tmp_path) == expected
    if (tmp_path / "result.json").exists():
        assert all((tmp_path / name).read_bytes() == data for name, data in expected.items())
    Checkpoints(tmp_path, "a" * 64)
    assert all((tmp_path / name).read_bytes() == data for name, data in expected.items())
    _publish(tmp_path, new)
    assert read_publication(tmp_path) == new


def test_failed_retry_removes_stale_copies_and_keeps_version(tmp_path):
    _publish(tmp_path, _outputs(1))
    old = json.loads((tmp_path / "release.json").read_bytes())
    failed = {"result.json": b'{"status":"budget_aborted"}'}
    _publish(tmp_path, failed)
    assert read_publication(tmp_path) == failed
    for name in ("play.json", "frozen.json"):
        assert not (tmp_path / name).exists()
        assert (tmp_path / "releases" / old["version"] / name).read_bytes() == _outputs(1)[name]
    Checkpoints(tmp_path, "a" * 64).archive_outputs()
    assert not (tmp_path / "release.json").exists()
    assert not (tmp_path / "result.json").exists()
    assert list((tmp_path / "history").glob("release-*.json"))


def test_invalid_release_or_changed_version_rejected(tmp_path):
    valid = _outputs(1)
    _publish(tmp_path, valid)
    for result, frozen, play in (
        (b'{"status":"failed"}', b"old", b"old"),
        (valid["result.json"], None, b"partial"),
        (valid["result.json"], b"partial", None),
    ):
        with pytest.raises(ValueError):
            publish(tmp_path, result, frozen, play)
    assert read_publication(tmp_path) == valid
    record = json.loads((tmp_path / "release.json").read_bytes())
    path = tmp_path / "releases" / record["version"] / "play.json"
    path.write_bytes(b"corrupted")
    with pytest.raises(ValueError, match=E_HASH_MISMATCH):
        read_publication(tmp_path)
    with pytest.raises(ValueError, match=E_HASH_MISMATCH):
        _publish(tmp_path, valid)
    assert path.read_bytes() == b"corrupted"
