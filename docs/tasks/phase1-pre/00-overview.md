# P1-pre 总览：契约 2.0 实现与分幕原型（L1）

> 依据：`docs/design/C0-v2-meta-and-acts.md`（契约 2.0，已冻结，标签 `contracts-2.0`，下称 **C0-v2**）、`docs/design/C0-contracts-spec.md`（基础版，冲突时以 C0-v2 为准）、`docs/design/C0-v2-acceptance-backlog.md`（验收清单 A–G 组）、`docs/design/L1-review-rulings.md` 第 8.2–8.3 节与第 9 节、`CLAUDE.md`。
> 本阶段不依赖 LLM。目标：完整落地契约 2.0（不含第 13 节生成流水线草案），跑通三幕分幕对照测试（硬门禁）、两份 Phase 0 样板五层回归、`Analysis` 内存重构，以及单人单机的元层与主神空间闭环。

## 1. 模块与任务书

| 编号 | 任务书 | 内容 | 依赖 | 覆盖的验收清单 |
|---|---|---|---|---|
| T2-C0 | `T2-C0-contracts.md` | 契约 2.0 模型、纯函数、错误码总表、`meta.py`、`PlayPackage`、1.0→2.0 迁移 | — | A1、A2、A3(C1/C4)、B1(模型)、B2(模型)、C1(错误码)、E2 |
| T2-M1 | `T2-M1-interpreter.md` | 解释器 2.0：`RunnableScenario`、分幕与离幕投影、入口偏移、显示字段、`branch_limit`、`_projection` 参照开关 | T2-C0 | A3(C5/C6)、C3 |
| T2-M13 | `T2-M13-oracle.md` | 正式数值层 2.0：整数权重公式、修正生效/裁剪/扣次、钩子预留、全组合整数契约测试 | T2-C0 | C0-v2 §5.6、§15(3, 11) |
| T2-M2 | `T2-M2-validator.md` | 校验器 2.0 + 调查插件 2.0：目录见证、V3/V4 分幕与多开局规则、预算、菜单保底、抉择后果、`Analysis` 内存重构、文本取样与词表工具 | T2-M1 | A3(C5/F13)、B1(V3)、C1(Analysis)、C2、C4、D1、G |
| T2-M3 | `T2-M3-simulation.md` | 模拟玩家与指标 2.0：角色矩阵、配对种子、分幕导航、撤离型策略、`turn_chars_p95`、发行注册表与有理数比较、验收汇总器 | T2-M2、T2-M13 | A3(C2/C3)、F1、F2 |
| T2-META | `T2-META-runtime.md` | 元层与命令行运行时 2.0：单文件 `world.json` 原子存储与崩溃恢复、`settle`、创角/训练/治疗/兑换、升级禁令、单存档线重放、`PlayPackage` 加载、常驻命令与 JSONL 日志、主神空间与元剧情状态机 | T2-M1、T2-M13 | B2、E1、E3、§15(6–9) |
| T2-ACTS | `T2-ACTS-parity-and-migration.md` | 三幕分幕对照测试（硬门禁）、《望乡站》与《沉钟镇》五层迁移回归、同机单进程性能基准 | T2-M2、T2-M3、T2-META | A1(黄金回归)、C5、G、§15(2, 5) |

### 依赖与派发顺序

```
T2-C0 ──┬─> T2-M1 ──┬─> T2-M2 ──┬─> T2-M3 ──┐
        │           │           └───────────┼─> T2-ACTS
        ├─> T2-M13 ─┴───────────┬─> T2-META ┘
        └───────────────────────┘
```

- **串行工作区纪律**：在单一工作区派发 Codex 执行时，同一时刻只运行一个写任务；按 `T2-C0 → T2-M1 → T2-M13 → T2-M2 → T2-M3 → T2-META → T2-ACTS` 顺序逐个派发、逐个 L1 审计与复测。
- **过渡期兼容性说明**：`T2-C0` 落地后，`CONTRACTS_VERSION` 升至 `"2.0.0"`、`SCHEMA_VERSION` 升至 `"2.0"`，下游尚未升级的模块（M1/M2/M3/M11）测试会暂时红灯；因此 `T2-C0` 到 `T2-META` 期间各任务以**本模块及全部已升级上游模块的测试全绿 + `ruff` + `mypy --strict`** 为单步验收门槛，到 `T2-ACTS` 完成时要求**全仓库 `uv run pytest` 全绿**。

## 2. 工程约定（全部任务适用）

- **包布局**（在 Phase 0 基础上新增）：
  - `src/aimud/contracts/meta.py`、`play.py`、`migrations/`（T2-C0）
  - `src/aimud/meta/`（世界存档存储、结算引擎、主神空间、有限节点元剧情状态机，T2-META）
  - `src/aimud/tools/playstats.py`（本地对局日志汇总，T2-META）
  - `fixtures/acts/`、`tests/acts/`、`tests/migrations/`（T2-ACTS）
- **环境命令**：本机 `uv` 位于 `C:\Users\Administrator\AppData\Roaming\Python\Python311\Scripts\uv.exe`。
- **代码质量门槛**：
  - `uv run ruff check` 零错误
  - `uv run ruff format --check` 零差异
  - `uv run mypy --strict src/aimud`（或当前已升级模块）零错误
  - 禁止引入新第三方依赖（除非 L1 批准）；禁止硬编码错误码字面量（一律引用 `aimud.contracts.issues`）。
- **契约与范围红线**：
  - 除 `T2-C0` 外，任何后续任务不得修改 `src/aimud/contracts/**`；如发现契约缺口或冲突，立即停下向 L1 报告，由 L1 裁定并修契约。
  - 不修改 `docs/design/**`；不提前实现 C0-v2 第 13 节（生成流水线，留待 Phase 1A 前单独冻结）。

## 3. P1-pre 退出标准（L1 集成验收）

1. 全部 7 份任务书验收通过，全仓库 `uv run pytest`、`ruff check`、`ruff format --check`、`mypy --strict src/aimud` 全绿。
2. `T2-ACTS` 三幕对照测试正例 9 项全一致、全部负例命中预期错误码且见证可重放（硬门禁）。
3. 《望乡站》与《沉钟镇》按两份已审核补录完成 1.0 → 2.0 迁移并通过五层回归。
4. `Analysis` 内存重构完成并输出同机单进程性能基准（`bench/`），记录每幕真实/合成耗时、全图峰值 RSS 与每状态字节数。
5. 元层完成至少两个不同副本的带入带出、结算、治疗、训练、高压退场与传承、逐写入点崩溃恢复及读档重放一致验证。
