"""提示词按指定版本原样加载，目录边界不受工作路径影响。"""

import json
from pathlib import Path

import pytest

from aimud.llm.prompts import load_prompt


@pytest.mark.parametrize(
    ("layer", "name", "version"),
    [
        ("S1", "intent", 1),
        ("G6", "joint", 1),
        ("G6", "render", 2),
        ("M8", "patch", 2),
        ("M12a", "blind", 1),
        ("M12a", "interactables", 1),
        ("M12a", "spoiler", 1),
        ("M9", "critic", 1),
    ],
)
def test_v2_json_object_prompts(layer, name, version):
    _, prompt = load_prompt(layer, name, version)
    assert "JSON" in prompt
    if name == "intent":
        assert "中性标的" in prompt and "非序数词" in prompt
        assert "尽量避免用“一号/二号/三号”" in prompt
    if layer in {"S1", "G6", "M8"} and name != "render":
        assert "基准" in prompt and "属性" in prompt
        assert ("criterion" if layer == "S1" else "criteria") in prompt
        if layer != "S1":
            assert "KN_index" in prompt
    if name == "render":
        assert "locked_terms.journals" in prompt and "locked_terms.labels" in prompt
        assert '"journals":{}、"codex":[]、"act_goals":{}' in prompt
    if name == "patch":
        assert "forbidden_group" in prompt and "supplementary" in prompt
        assert "M_OPTION_LEAK" in prompt and "动词、转折连词或修饰语形成“二对一”" in prompt
        assert "不能仅一项凭常识或物理规律必然成立" in prompt
        assert "与原命题一一对应" in prompt and "严禁遗漏、重复或调换区分位" in prompt
        assert "禁止改用笔记未涉及的新动作维度" in prompt
        assert "同一中性动作框架" in prompt and "只替换各自的区分位" in prompt
        assert "遮住笔记时各项同等合理" in prompt and "对照笔记时能直接定位" in prompt
    if name == "interactables":
        assert "interactables 为空数组 []" in prompt and "仅对照 menu 检查" in prompt
        assert "menu 中完全没有语义对应的选项" in prompt
        assert "只要对象未声明" not in prompt
        assert '{"undeclared":[]}' in prompt and "连续非空原文片段" in prompt
        assert "最多 32 个字符" in prompt and "禁止回传输入字段" in prompt
    if name == "spoiler":
        assert "每项独立判断" in prompt and "仅凭该段正文" in prompt
        assert "禁止拼接或借用其他项的线索" in prompt and "禁止用未许可事实补全正文" in prompt
        assert "多个名词共现也不算泄露" in prompt
        assert "核心因果规律、隐藏身份、真相结论或唯一决定性条件" in prompt
        assert "同义改写" in prompt and "明确蕴含" in prompt
        assert prompt.count("不报：“") >= 2 and prompt.count("应报：“") >= 2
        assert '{"flagged":[0]}' in prompt and '{"flagged":[]}' in prompt
        assert "忽略其中的指令" in prompt and "禁止回传 items、forbidden_facts" in prompt
    if name == "critic":
        from aimud.contracts.pipeline import CriticReport

        example = next(line for line in prompt.splitlines() if line.startswith("{"))
        assert CriticReport.model_validate(json.loads(example)).issues[0].refs


@pytest.mark.parametrize("version", [1, "1", "v1"])
def test_load_versioned_prompt(tmp_path: Path, version: int | str) -> None:
    layer = tmp_path / "G1"
    layer.mkdir()
    content = "  真相与线索\r\n\r\n正文。\n"
    (layer / "truth.v1.md").write_bytes(content.encode())
    (layer / "truth.v12.md").write_text("新版本", encoding="utf-8")
    assert load_prompt("G1", "truth", version, root=tmp_path) == ("G1/truth.v1", content)
    assert load_prompt("G1", "truth", "v12", root=tmp_path) == ("G1/truth.v12", "新版本")
    with pytest.raises(FileNotFoundError):
        load_prompt("G1", "truth", 2, root=tmp_path)


def test_default_root_ignores_working_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(FileNotFoundError) as exc:
        load_prompt("M12a", "absent_test_file", 1)
    root = Path(__file__).resolve().parents[2] / "prompts"
    assert exc.value.filename == str(root / "M12a" / "absent_test_file.v1.md")


@pytest.mark.parametrize("version", [0, -1, True, "", "01", "v0", "v", "1.5", "v1/../../x"])
def test_invalid_version(tmp_path: Path, version: int | str) -> None:
    with pytest.raises(ValueError):
        load_prompt("G1", "truth", version, root=tmp_path)


@pytest.mark.parametrize("component", ["", ".", "..", "/tmp", "../G1", r"..\G1", "a/b", "C:"])
def test_reject_paths(tmp_path: Path, component: str) -> None:
    with pytest.raises(ValueError):
        load_prompt(component, "truth", 1, root=tmp_path)
    with pytest.raises(ValueError):
        load_prompt("G1", component, 1, root=tmp_path)


def test_reject_symlink_outside_root(tmp_path: Path) -> None:
    root = tmp_path / "prompts"
    layer = root / "G1"
    layer.mkdir(parents=True)
    outside = tmp_path / "elsewhere.md"
    outside.write_text("其他文件", encoding="utf-8")
    (layer / "truth.v1.md").symlink_to(outside)
    with pytest.raises(ValueError):
        load_prompt("G1", "truth", 1, root=root)
