# AiMud

AI 无限流文字冒险（菜单式 MUD）。剧本在编译期生成、校验并冻结为只读 JSON，运行时零 LLM 调用。

- **接手必读：`HANDOVER.md`**（项目现状、决策层职责交接、文档地图、下一步）
- 规范：`CLAUDE.md`
- Phase 0 总结：`docs/reports/phase0-summary.md`
- 设计：`docs/design/L1-scenario-compiler.md`、`docs/design/C0-contracts-spec.md`

```
uv sync
uv run pytest
```
