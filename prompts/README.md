# 版本化提示词

每份提示词使用 UTF-8 编码，路径为 `prompts/<layer>/<name>.v<N>.md`。版本号从 1 开始。修改正文时新增下一版文件并保留旧版，调用方同步更新指定的版本号。提示词文件不得包含密钥。

例如，以下调用读取 `prompts/G1/truth.v1.md`，返回的版本标识为 `G1/truth.v1`。

```python
from aimud.llm.prompts import load_prompt

prompt_version, system_prompt = load_prompt("G1", "truth", 1)
```

将 `prompt_version` 传给 `LLMClient.generate_structured`，保留在层产物和调用日志中，冻结时汇入 `Provenance.prompt_versions`。纯代码层无需提示词。

`1`、`"1"` 和 `"v1"` 指向同一版本。加载器按原文返回内容，保留空白与换行。指定文件缺失会抛出 `FileNotFoundError`，不会自动选择最新版本。

默认从仓库的 `prompts/` 目录读取，与当前工作目录无关。测试可使用 `root=tmp_path` 指定临时提示词目录。层名与文件名均为单个路径分量，越界的符号链接会被拒绝。
