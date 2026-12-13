# Phase 1A 总览：小档端到端生成流水线与手写中档样本（L1）

> 依据：`docs/design/C0-v2-pipeline.md`（契约 2.0 第 13 节，已冻结）、`docs/design/style-guide.md`（画风规范 v1.0，已冻结）、`docs/design/C0-v2-meta-and-acts.md`、`docs/design/L1-review-rulings.md` 第 8.2–8.3 节、`CLAUDE.md`。
> 基线：P1-pre 全量验收通过（提交 `8f277d2`，1861 passed，`mypy --strict` 71 文件零错误）。
> 目标：建成完整的 G0–G7 编译流水线、M4 双适配器 LLM 封装、M12a 文本/模型门禁、M8 修复器、M9 Critic、M10 编排器与测试冻结目录；用 Mock 跑通全链路与全部单元测试，随后在真实 API 上完成小档固定 100 种子批次评测（自动修复后通过率 ≥ 90%，记录费用与失败归因），并交付一份通过分幕硬门禁的手写中档 3 幕压力样本。

## 1. 模块与任务书（8 份）

| 顺序 | 编号 | 任务书 | 核心职责 | 允许改动范围 | 依赖 |
|---|---|---|---|---|---|
| 1 | **T1A-C0** | `T1A-C0-pipeline-contracts.md` | 流水线契约定稿：`pipeline.py`、`patch.py`、`llm.py`、结构态/全文态转换、3 个新错误码与快照 | `src/aimud/contracts/**`、`tests/contracts/**` | — |
| 2 | **T1A-M4** | `T1A-M4-llm-client.md` | M4 LLM 薄封装：OpenAI-compatible + Anthropic 双适配器、L0 重试、预算熔断、JSONL 日志、提示词加载、`FakeLLMClient` | `src/aimud/llm/**`、`tests/llm/**`、`prompts/README.md` | T1A-C0 |
| 3 | **T1A-M5** | `T1A-M5-seeder.md` | M5 种子词库、确定性 8 轴采样、结构指纹与近期去重 + 初始冻结测试目录 `fixtures/catalog/v1.frozen.json` | `src/aimud/seeder/**`、`tests/seeder/**`、`fixtures/catalog/**` | T1A-C0 |
| 4 | **T1A-M6** | `T1A-M6-investigation-plugin.md` | 调查原型插件从 `validator/plugins` 正式迁出为 `src/aimud/archetypes/`（保留原路径只读转发），补齐供 G2/G3 复用的 DAG/途径工具 | `src/aimud/archetypes/**`、`src/aimud/validator/plugins/investigation.py`、`tests/archetypes/**` | T1A-C0 |
| 5 | **T1A-M12A** | `T1A-M12A-text-gates.md` | M12a 代码门禁（含 `style-guide.md` 硬 lint）+ 编译期模型门禁（未声明可交互项、语义防剧透、9 次配对盲测推理） | `src/aimud/text_gates/**`、`prompts/M12a/**`、`tests/text_gates/**` | T1A-C0、T1A-M4 |
| 6 | **T1A-M7** | `T1A-M7-generators.md` | M7a（G1–G2）、M7b（G3 代码骨架 + 中模型语义与合同）、M7c（G4 场景展开、G5 叠加层、G5.5 确定性合并、G6 全量渲染） | `src/aimud/compiler/**`、`prompts/G1..G6/**`、`tests/compiler/**` | T1A-C0、T1A-M4、T1A-M5、T1A-M6 |
| 7 | **T1A-M8M9** | `T1A-M8M9-repair-and-critic.md` | M8 修复器（确定性修复、ID 补丁作用域校验与纯 Python RFC 6902 翻译/应用、回退建议）+ M9 Critic（6 维度审校与无效 refs 过滤） | `src/aimud/repair/**`、`src/aimud/critic/**`、`prompts/M8/**`、`prompts/M9/**`、`tests/repair/**`、`tests/critic/**` | T1A-C0、T1A-M4 |
| 8 | **T1A-M10** | `T1A-M10-orchestrator.md` | M10 编排器（G0–G7 串联、内容哈希检查点、L1–L4/T 回退循环、冻结与发行投影、100 种子批量运行与统计 CLI）+ 手写中档 3 幕压力样本 | `src/aimud/orchestrator/**`、`tests/orchestrator/**`、`fixtures/handwritten_medium/**` | 全部上游 |

### 依赖拓扑

```
T1A-C0 ─┬─> T1A-M4 ──┬─> T1A-M12A ────────────────┐
        │            ├─> T1A-M8M9 ────────────────┤
        ├─> T1A-M5 ──┼─> T1A-M7 ──────────────────┼─> T1A-M10
        └─> T1A-M6 ──┘                            │
```

- `T1A-M4`、`T1A-M5`、`T1A-M6` 互不重叠且并行安全；
- `T1A-M12A`、`T1A-M7`、`T1A-M8M9` 在上游就绪后互不重叠且并行安全；
- 最终 `T1A-M10` 集成全链路并验证全仓库 `uv run pytest`、`ruff`、`mypy --strict src/aimud`。

## 2. 工程纪律（全部任务强制适用）

1. **零新增第三方依赖**：M4 HTTP 适配使用 Python 3.12 标准库 `urllib.request`；M8 RFC 6902 翻译/应用使用纯 Python 实现；如确需外部库须先报 L1 批准。
2. **零真实 API 测试红线**：`uv run pytest` 全部测试必须使用 `FakeLLMClient` 或本地 HTTP stub，**严禁在单元测试中访问公网或消耗真实 API 额度**。
3. **契约与红线保护**：
   - 除 `T1A-C0` 外，禁止修改 `src/aimud/contracts/**`；
   - 严禁修改已验收的 `src/aimud/interpreter/**`、`oracle/**`、`meta/**`、`runtime/**`、`sim/**`、`docs/design/**`、`fixtures/micro/**`、`fixtures/handwritten/**`、`fixtures/acts/**`（`T1A-M6` 仅允许在 `src/aimud/validator/plugins/investigation.py` 保留只读转发）；
   - 全部提示词放 `prompts/<layer>/<name>.v<N>.md`，不在源码中硬编码长提示词，不硬编码任何密钥。
4. **每模块门禁**：`uv run pytest`、`uv run ruff check`、`uv run ruff format --check`、`uv run mypy --strict src/aimud` 必须全部零错误。

## 3. Phase 1A 退出标准（L1 集成验收）

1. 全部 8 份任务书验收通过，全仓库 `uv run pytest`、`ruff`、`mypy --strict src/aimud` 全绿。
2. 使用确定性 `FakeLLMClient` 跑通 G0 → G7 → `freeze` → `project_for_play` → `runtime` 完整冒烟（含检查点断点续跑、L1 补丁、T 级文本重写、G7 结构回退 G5.5、预算熔断）。
3. 手写中档 3 幕压力样本（`fixtures/handwritten_medium/`）通过完整分幕校验（含 `E_CP_CROSS_ACT`、菜单保底、发行汇总）并记录同机单进程性能。
4. （接入真实 API 后独立执行）小档固定 100 种子批次自动修复后通过率 **≥ 90%**（所有失败/熔断/重复淘汰计入分母），输出每合格副本均摊费用、墙钟时间与失败归因报告。
