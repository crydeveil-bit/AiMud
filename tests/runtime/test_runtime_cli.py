from __future__ import annotations

import ast
import io
import json
import sys
from pathlib import Path

import pytest
from runtime_helpers import ScriptedOracle, load_sc, plan

import aimud.runtime
from aimud.contracts.freeze import freeze
from aimud.contracts.issues import E_HASH_MISMATCH, E_SCHEMA
from aimud.contracts.scenario import Provenance
from aimud.runtime.cli import main

STDIN_PATH = [
    "AC_platform__read_board",
    "AC_platform__examine_stairs",
    "AC_platform__descend",
    "AC_well__measure_rope",
    "AC_well__call_stationmaster",
]


def _run(monkeypatch: pytest.MonkeyPatch, argv: list[str], stdin: str) -> int:
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    return main(argv)


def _raw_file(root: Path) -> Path:
    path = root / "raw.json"
    path.write_text(load_sc().model_dump_json(), encoding="utf-8")
    return path


def _frozen_file(tmp_path: Path) -> Path:
    prov = Provenance(
        layer_hashes=[],
        prompt_versions=[],
        model_ids=[],
        created_at="t",
        contracts_version="2.0.0",
        validator_version="test",
    )
    fs = freeze(load_sc(), prov)
    p = tmp_path / "frozen.json"
    p.write_text(fs.model_dump_json(by_alias=True), encoding="utf-8")
    return p


def test_transcript_deterministic_and_chinese(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stdin = "1\n2\nabc\nq\nn\nq\ny\n"
    files = []
    for i in range(2):
        t = tmp_path / f"t{i}.txt"
        code = _run(
            monkeypatch,
            ["dev-play", str(_raw_file(tmp_path)), "--seed", "7", "--transcript", str(t)],
            stdin,
        )
        assert code == 0
        files.append(t.read_bytes())
    capsys.readouterr()
    assert files[0] == files[1]
    text = files[0].decode("utf-8")
    assert "\r" not in text
    assert load_sc().meta.title in text
    assert "种子：7" in text
    assert "（未冻结剧本" in text
    assert "> 1" in text


def test_ordinary_scenario_full_path_via_cli(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    inputs, _, _ = plan(load_sc(), STDIN_PATH, ScriptedOracle())
    # ReferenceOracle 的检定结果可能不同，故只要求不崩溃且退出码为 0
    stdin = "\n".join(inputs) + "\n"
    t = tmp_path / "t.txt"
    code = _run(
        monkeypatch,
        ["dev-play", str(_raw_file(tmp_path)), "--seed", "1", "--transcript", str(t)],
        stdin,
    )
    assert code == 0
    assert t.read_text(encoding="utf-8").startswith("种子：1\n")


def test_frozen_ok_no_notice(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    p = _frozen_file(tmp_path)
    t = tmp_path / "t.txt"
    code = _run(monkeypatch, ["dev-play", str(p), "--seed", "1", "--transcript", str(t)], "q\ny\n")
    assert code == 0
    assert "未冻结" not in t.read_text(encoding="utf-8")


def test_tampered_frozen(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    p = _frozen_file(tmp_path)
    data = json.loads(p.read_text(encoding="utf-8"))
    title = data["scenario"]["meta"]["title"]
    data["scenario"]["meta"]["title"] = title[:-1] + "X"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    code = _run(monkeypatch, ["dev-play", str(p)], "")
    cap = capsys.readouterr()
    assert code != 0
    assert E_HASH_MISMATCH in cap.err + cap.out


def test_missing_and_invalid_schema(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(monkeypatch, ["play", str(tmp_path / "nope.json")], "") == 1
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert _run(monkeypatch, ["play", str(bad)], "") == 1
    assert E_SCHEMA in capsys.readouterr().err


# ---- 静态检查：运行时不得导入网络 / LLM 库

FORBIDDEN = {
    "socket", "ssl", "http", "urllib", "urllib3", "requests", "httpx", "aiohttp",
    "websocket", "websockets", "ftplib", "smtplib", "xmlrpc", "anthropic", "openai",
    "langchain", "litellm", "google", "grpc",
}  # fmt: skip
ALLOWED = {
    "__future__", "argparse", "collections", "contextlib", "dataclasses", "json", "pathlib", "sys",
    "time", "aimud", "pydantic", "secrets", "typing", "importlib",
    "hashlib", "base64", "datetime", "rfc8785",
}  # fmt: skip


def _import_roots(path: Path) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            roots |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def test_no_network_or_llm_imports() -> None:
    pkg = Path(aimud.runtime.__file__).parent
    files = list(pkg.rglob("*.py"))
    assert files
    for f in files:
        roots = _import_roots(f)
        assert not roots & FORBIDDEN, f
        assert roots <= ALLOWED, (f, roots - ALLOWED)
        src = f.read_text(encoding="utf-8")
        assert "aimud.validator" not in src
        assert "aimud.sim" not in src
