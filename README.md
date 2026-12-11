# AiMud

AI 无限流文字冒险（菜单式 MUD）。剧本在编译期生成、校验并冻结为只读 JSON，运行时零 LLM 调用。

- 规范：`CLAUDE.md`
- 设计：`docs/design/L1-scenario-compiler.md`、`docs/design/C0-contracts-spec.md`

```
uv sync
uv run pytest
```
