# 任务书：T1A-M10 编排器（G0–G7 闭环与 100 种子批量评估）+ 手写中档 3 幕压力样本

- **目标**：在 `src/aimud/orchestrator/` 实现 M10 端到端编排器（串联 G0–G7、内容哈希检查点与断点续跑、L1–L4/T 修复回退闭环、成品多样性去重、冻结与发行投影、固定 100 种子批量运行与裁定稿 §8.2 口径报告 CLI），并交付一份**手写中档 3 幕压力样本**（`fixtures/handwritten_medium/`）通过完整分幕校验与发行汇总。
- **范围（只允许改动）**：
  - `src/aimud/orchestrator/**`（新建）
  - `tests/orchestrator/**`（新建）
  - `fixtures/handwritten_medium/**`（新建）
- **输入 / 输出契约**：
  - `docs/design/C0-v2-pipeline.md` 第 1、3、4.7–4.9、5–6 节
  - `docs/design/L1-review-rulings.md` 第 8.2–8.3 节
  - `docs/design/C0-v2-meta-and-acts.md` 第 11–12 节
- **依赖**：T1A-C0、T1A-M4、T1A-M5、T1A-M6、T1A-M12A、T1A-M7、T1A-M8M9 全部完成。
- **禁区**：
  - 不得修改 `src/aimud/contracts/**`、其他核心模块或既有 Phase 0 / P1-pre 夹具（若集成暴露上游 bug，停下报告 L1）。
  - 单元测试严禁访问真实 LLM API（全部用 `FakeLLMClient` 测通闭环与异常分支）。

## 1. 核心规格清单

### 1.1 检查点与单剧本编译闭环（`src/aimud/orchestrator/pipeline.py`、`checkpoints.py`）
- **内容哈希检查点**：按 `workdir/<run_id>/<layer>-<content_hash[:12]>.json` 原子写入每层 `LayerEnvelope`；重新运行同一 `run_id` 时若上游 `parents` 哈希未变则直接复用已冻结检查点，支持预算熔断或异常中断后断点续跑。
- **完整编译状态机**：
  1. **G0 → G1 → G2 → G3 → G4 → G5 → G5.5**：合并为 `StructuralScenario` → `materialize_structural_preview` → M2 `validate` + M3 `check(..., full_text=False)`；
  2. **结构修复循环**：未通过时调 M8 `decide_repair`：
     - `deterministic_patch` / `llm_patch`（L1，≤3 轮）：应用 `PatchSet` → 重跑 M2 + M3；
     - `rollback`：L2 回 G3（仅重做 `affected_scenes`）、L3 回 G2、L4 回 G1（各层回退次数设上限，避免死循环）；
     - 通过后冻结 `StructuralScenario` 检查点；
  3. **G6 全量渲染与代码门禁**：渲染 → `assemble_scenario` → M12a `run_text_code_gates` → M2 `check_menu_plan` → M3 `check(..., full_text=True)`（含 `turn_chars_p95 <= 350`）；
  4. **G7 模型门禁与 Critic**：运行 M12a 模型门禁（未声明可交互项、语义防剧透、9 次配对盲测推理）+ M9 Critic + M5 成品结构指纹去重；
     - 纯文本/画风/字数/剧透词/泄题问题 → 走 **T 级补丁**（`mode="text_only"`，≤3 轮），每次改文后**强制重跑** V1/V2 + TEXT 门 + `check_menu_plan` + `turn_chars_p95` + 受影响模型门禁；
     - 盲测失败或保底冲突源于结构/线索/分支 → **强制回退 G5.5**，重跑 M2/M3 并重渲染受影响文本位；
  5. **冻结与发行**：汇总 `Provenance`（`layer_hashes`、`prompt_versions`、`model_ids`、`contracts_version`、`validator_version`、`catalog_version`、`cost_usd`、`wall_seconds`、`retries`）→ `freeze(sc, provenance)` → `project_for_play(frozen)` → 输出 `CompileResult`（含 `status: "frozen" | "failed" | "budget_aborted" | "duplicate_rejected"` 与失败归因）。

### 1.2 批量 100 种子评估器与 CLI（`src/aimud/orchestrator/batch.py`、`__main__.py`）
- 严格落实裁定稿 §8.2 计量口径：
  - 预先登记固定计划种子清单（默认 100 个，可由 `--seeds` 指定测试规模）；
  - 逐种子编译，滚动维护 `banned_fingerprints` 与近期三元组；
  - 输出结构化 JSON + Markdown 摘要报告：
    - `planned_seeds`（分母）、`unique_frozen_seeds`（分子，自动通过与人工豁免分列）、`pass_rate`；
    - 全部失败、预算中止（`BudgetLimitExceeded`）、重复淘汰、未完成均计入分母，重试不增加分子；
    - `total_cost_usd`、`cost_per_passed_usd`（全批费用 ÷ 合格数）、`wall_seconds` 与按阶段/错误码分组的失败归因表。
- CLI：`python -m aimud.orchestrator compile ...` 与 `python -m aimud.orchestrator batch ...`（支持 `--llm-config` 与 `--catalog`）。

### 1.3 手写中档 3 幕压力样本（`fixtures/handwritten_medium/`）
- 按 `MEDIUM_SCALE`（`C0-v2` §11）手写一份完整的 3 幕调查型诡秘剧本 `fixtures/handwritten_medium/scenario.json`（及简明设计说明 `README.md`）：
  - 满足 `MEDIUM_SCALE` 全部维度：3 幕、20–30 场景、200–300 行为、每幕 4–6 格 / ≤18 步、每幕接口 ≤5、全局档位 ≤3、关键知识全剧 ≤60 / 每幕 ≤12、冗余度 ≥3；
  - 含 ≥3 个抉择点（含至少 1 个满足 `E_CP_CROSS_ACT` 的中段跨幕抉择点 + 1 个终局题）、摘要知识、1 个匹配 `fixtures/catalog/v1.frozen.json` 的道具钩子、可带出物、档案条目；
  - **独立验收门**：通过 `MEDIUM_SCALE` 完整 M2 校验 + M12a 文本代码门禁（含画风硬 lint）+ M2 菜单保底 + M3 正式 D2/D3 发行汇总（`release_eligible == 1`），并可经 `freeze` → `project_for_play` 加载运行；记录同机单进程逐幕状态数、耗时与峰值 RSS。

## 2. 验收标准
1. **端到端 Mock 集成测试**（`tests/orchestrator/`）：
   - 正常链路：G0 → G7 → `FrozenScenario` + `PlayPackage` 落盘并可被 `aimud.runtime` 加载执行一步；
   - 断点续跑：中断后重启直接复用上游检查点，不重复调用已完成层的 LLM；
   - L1 补丁成功、L2/L3 回退、T 级改文重验、G7 结构问题回退 G5.5 各至少 1 例；
   - `BudgetLimitExceeded` 保留检查点并在批量报告中记入分母；
   - 批量报告数学校验（通过率分母、重复淘汰、均摊费用精确核对）。
2. **手写中档 3 幕压力样本验收**：`release_eligible == 1`、零 error、通过 `E_CP_CROSS_ACT`、菜单保底与画风硬 lint，每幕状态数与耗时/RSS 实测记录在案。
3. **全仓库最终门禁**：
   - `uv run pytest` 全仓库全绿
   - `uv run ruff check`
   - `uv run ruff format --check`
   - `uv run mypy --strict src/aimud`

## 3. 交付物
代码 + 单元测试 + `fixtures/handwritten_medium/`（含中档性能实测摘要）+ 简短说明。
