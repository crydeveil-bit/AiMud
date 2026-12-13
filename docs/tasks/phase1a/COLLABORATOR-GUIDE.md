# Phase 1A 协作者接入指引（G0–G7 生成流水线与手写中档样本）

> 更新日期：2026-12-13。基线已完成 P1-pre 全部 7 个模块（1861 passed，`mypy --strict` 71 文件零错误），并正式冻结 `docs/design/C0-v2-pipeline.md`（契约 2.0 第 13 节）与 `docs/design/style-guide.md`（画风规范 v1.0）。

## 1. 必读文档顺序
1. `CLAUDE.md`（项目强制规范、方向红线与契约保护规则）
2. `docs/design/C0-v2-pipeline.md`（**契约 2.0 第 13 节正式规范**）
3. `docs/design/style-guide.md`（**画风规范 v1.0 与 M12a 硬禁用清单**）
4. `docs/tasks/phase1a/00-overview.md`（Phase 1A 依赖拓扑、纪律与退出标准）
5. 8 份模块任务书（`docs/tasks/phase1a/T1A-*.md`）

## 2. 执行顺序与逐模块检查点

建议在独立分支（例如 `feat/phase1a`）按依赖顺序逐模块提交（每完成一模块跑通对应检查并单独 commit）：

1. **`T1A-C0`**（`T1A-C0-pipeline-contracts.md`）：流水线契约与结构态/全文态转换
2. **`T1A-M4`**（`T1A-M4-llm-client.md`）：M4 双适配器 LLM 封装、L0 重试、预算熔断、`FakeLLMClient`
3. **`T1A-M5`**（`T1A-M5-seeder.md`）：M5 种子采样与指纹 + 初始测试冻结目录 `fixtures/catalog/v1.frozen.json`
4. **`T1A-M6`**（`T1A-M6-investigation-plugin.md`）：调查原型插件正式迁出 `src/aimud/archetypes/`
5. **`T1A-M12A`**（`T1A-M12A-text-gates.md`）：文本代码门禁（含画风硬 lint）+ 轻模型审校 + 9 次配对盲测推理
6. **`T1A-M7`**（`T1A-M7-generators.md`）：G1–G6 分层生成器 + G5.5 确定性合并
7. **`T1A-M8M9`**（`T1A-M8M9-repair-and-critic.md`）：M8 修复器（确定性修复、RFC 6902 ID 补丁、回退路由）+ M9 Critic
8. **`T1A-M10`**（`T1A-M10-orchestrator.md`）：M10 编排器（检查点、修复闭环、100 种子批量评估 CLI）+ 手写中档 3 幕压力样本 `fixtures/handwritten_medium/`

> 注：步骤 2–4 之间互不重叠、步骤 5–7 之间互不重叠，可按需并行；但 `T1A-C0` 必须最先完成，`T1A-M10` 最后集成。

## 3. 强制红线（L1 验收拒收红线）
1. **零新增第三方依赖**：M4 用标准库 `urllib.request`，M8 RFC 6902 用纯 Python，禁止未经 L1 批准修改 `pyproject.toml`。
2. **零真实 API 单测**：全部 `pytest` 必须走 `FakeLLMClient` 或本地离线 stub，不得访问公网、不得硬编码密钥。
3. **契约与底座保护**：除 `T1A-C0` 外禁止修改 `src/aimud/contracts/**`；严禁修改 `docs/design/**`、`src/aimud/interpreter/**`、`oracle/**`、`meta/**`、`runtime/**`、`sim/**` 以及 Phase 0 / P1-pre 既有夹具（`T1A-M6` 仅在 `validator/plugins/investigation.py` 保留只读转发）。
4. **提示词规范**：全部提示词放 `prompts/<layer>/<name>.v1.md`，禁止在源码中硬编码长提示词。
5. **最终门禁**：全仓库 `uv run pytest`、`uv run ruff check`、`uv run ruff format --check`、`uv run mypy --strict src/aimud` 全部零错误。
