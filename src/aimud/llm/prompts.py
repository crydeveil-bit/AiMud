"""按显式版本读取仓库中的 UTF-8 提示词（C0-v2 流水线 §1）。"""

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3] / "prompts"
_COMPONENT = re.compile(r"[\w-]+(?:\.[\w-]+)*")


def load_prompt(
    layer: str, name: str, version: int | str, *, root: Path = _ROOT
) -> tuple[str, str]:
    """返回规范版本 ID 和原文。文件缺失时抛出 FileNotFoundError，不回退到其他版本。"""
    if not _COMPONENT.fullmatch(layer) or not _COMPONENT.fullmatch(name):
        raise ValueError("提示词层与名称必须是单个路径分量")
    match = re.fullmatch(r"v?([1-9][0-9]*)", str(version))
    if match is None:
        raise ValueError("提示词版本应为正整数或 v 加正整数")
    prompt_id = f"{layer}/{name}.v{match[1]}"
    directory = root.resolve()
    path = (directory / f"{prompt_id}.md").resolve()
    if not path.is_relative_to(directory):
        raise ValueError("提示词文件超出提示词根目录")
    return prompt_id, path.read_bytes().decode("utf-8")
