# P1-pre 协作者接入指引（契约 2.0 剩余模块）

> 更新日期：2026-12-13。当前 `main` 基线已完成 Phase 0 收尾（C1–C4、C6、F13）以及 P1-pre 前 3 个底座模块（`T2-C0`、`T2-M1`、`T2-M13`）。本文件供接手剩余 4 个模块的协作者快速启动。

---

## 1. 当前基线（已完成并验收）

| 模块 | 状态 | 提交 | 说明 |
|---|---|---|---|
| Phase 0 收尾 | ✅ 已验收 | `fe0dd68` | 修复 C1–C4、C6、F13，全量 1187 passed |
| P1-pre 任务书 | ✅ 已提交 | `eb12802` | `docs/tasks/phase1-pre/00-overview.md` 及 7 份任务书 |
| `T2-C0` 契约 2.0 | ✅ 已验收 | `3c7cdd6` | `src/aimud/contracts/` 全模型、`meta.py`、`play.py`、`migrations/`、13 份 Schema 快照（700 passed） |
| `T2-M1` 解释器 2.0 | ✅ 已验收 | `d8300e1` | `RunnableScenario`、首个终止效果、第 7.5 步换幕投影、入口偏移、`branch_limit`、`_projection` 参照开关（868 passed） |
| `T2-M13` 数值层 2.0 | ✅ 已验收 | `276017e` | 整数百分点权重、修正裁剪与边际扣次、钩子预留、全组合整数契约测试（760 passed） |

> **过渡期说明**：`contracts/` 已升至 `2.0.0`，尚未升级的下游模块（`validator`、`sim`、`runtime`）现有测试暂不可作为全量回归门禁；完成每个模块时，以该模块任务书指定的 `pytest` / `ruff` / `mypy --strict` 范围全绿为准，待全部模块完成后在 `T2-ACTS` 恢复全仓库 `uv run pytest` 全绿。

---

## 2. 必读文档顺序

开工前请按顺序阅读：

1. `CLAUDE.md`（强制规范、方向红线、三层分工与契约保护规则）
2. `docs/tasks/phase1-pre/00-overview.md`（依赖关系、目录约定、退出标准）
3. `docs/design/C0-v2-meta-and-acts.md`（**契约 2.0 权威规范**，与 `C0-contracts-spec.md` 冲突时以它为准；第 13 节流水线为草案，不在本阶段范围内）
4. `docs/design/C0-v2-acceptance-backlog.md`（A–G 组实现细节验收清单）
5. 你认领模块的对应任务书（见第 3 节）

---

## 3. 剩余 4 个模块与依赖关系

```
已完成：T2-C0 ─┬─> T2-M1 ─┬─> [4] T2-M2 ──> [5] T2-M3 ──┐
               │          │                              ├─> [7] T2-ACTS
               └─> T2-M13 ┴──────────────> [6] T2-META ─┘
```

| 模块 | 任务书 | 允许改动范围 | 前置依赖 | 验收测试命令 |
|---|---|---|---|---|
| **T2-M2**（校验器 2.0） | `docs/tasks/phase1-pre/T2-M2-validator.md` | `src/aimud/validator/**`、`tests/validator/**` | 已就绪 | `uv run pytest tests/contracts tests/interpreter tests/validator -q` + `ruff` + `mypy --strict src/aimud/validator` |
| **T2-META**（元层与运行时 2.0） | `docs/tasks/phase1-pre/T2-META-runtime.md` | `src/aimud/meta/**`、`src/aimud/runtime/**`、`src/aimud/tools/**`、`tests/meta/**`、`tests/runtime/**` | 已就绪 | `uv run pytest tests/contracts tests/interpreter tests/oracle tests/meta tests/runtime -q` + `ruff` + `mypy --strict src/aimud/meta src/aimud/runtime src/aimud/tools` |
| **T2-M3**（模拟与汇总 2.0） | `docs/tasks/phase1-pre/T2-M3-simulation.md` | `src/aimud/sim/**`、`tests/sim/**` | 需等 `T2-M2` 合并 | `uv run pytest tests/contracts tests/interpreter tests/oracle tests/validator tests/sim -q` + `ruff` + `mypy --strict src/aimud/sim` |
| **T2-ACTS**（分幕对照与五层回归） | `docs/tasks/phase1-pre/T2-ACTS-parity-and-migration.md` | `fixtures/acts/**`、`tests/acts/**`、`tests/migrations/**`、`bench/**` | 需等以上全部合并 | 全仓库 `uv run pytest` + `ruff check` + `ruff format --check` + `mypy --strict src/aimud` |

> **并行提示**：`T2-M2` 与 `T2-META` 前置均已就绪且允许改动目录**完全不重叠**，可单人顺序开发，也可分两个独立分支并行推进。

---

## 4. 环境搭建

```bash
# 安装依赖并创建 Python 3.12 虚拟环境
uv sync

# 验证底座测试全绿（contracts + interpreter + oracle）
uv run pytest tests/contracts tests/interpreter tests/oracle -q
```

---

## 5. 强制纪律（L1 验收拒收红线）

1. **禁止修改契约与设计文档**：不得改动 `src/aimud/contracts/**` 与 `docs/design/**`；也不得修改 `fixtures/micro/scenario.json`、`fixtures/handwritten/scenario.json` 原始 1.0 文件。
2. **发现契约问题立即停下上报**：若实现中发现契约 2.0 存在缺口、矛盾或类型签名问题，不要私自变通或改契约，请记录复现路径与问题说明反馈给 L1 统一裁定。
3. **严格遵守文件边界**：每个模块仅改动任务书“允许改动范围”列出的路径；每项任务在独立分支（建议命名 `feat/t2-m2`、`feat/t2-meta`、`feat/t2-m3`、`feat/t2-acts`）上开发并提 PR / 推送分支，不直接强推 `main`。
4. **代码与测试门槛**：
   - 错误码一律引用 `aimud.contracts.issues` 中的常量，禁止硬编码字符串；
   - 确定性模块严禁使用全局 `random` 或依赖 `set` 迭代顺序；
   - 交付前必须通过对应模块的 `pytest`、`ruff check`、`ruff format --check` 与 `mypy --strict`；
   - 交付说明中简述：改动文件清单、对应验收清单条目覆盖情况、自测命令输出摘要、发现的任何边界说明。
