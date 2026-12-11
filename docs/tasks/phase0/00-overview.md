# Phase 0 总览（L1）

> 依据：`docs/design/C0-contracts-spec.md` v1.0-rc3（下称 **C0**）、`docs/design/L1-scenario-compiler.md` v0.4（下称 **设计文档**）、`CLAUDE.md`。
> 本阶段不依赖 LLM。目标：把"剧本 → 解释 → 校验 → 模拟 → 试玩"这条链路用手写剧本跑通，并实测状态空间规模。

## 1. 模块与任务书

| 编号 | 任务书 | 内容 | 依赖 |
|---|---|---|---|
| T-C0 | `T-C0-contracts.md` | 实现 `contracts/` 包；初始化工程；微型夹具 F1 | — |
| T-M1 | `T-M1-interpreter.md` | 解释器：`step`、`successors`、菜单、渲染 | T-C0 |
| T-M13 | `T-M13-oracle.md` | 参考数值层与契约测试 | T-C0 |
| T-F2 | `T-F2-handwritten.md` | 手写小档剧本（供你试玩） | T-C0；定稿需 T-M2 |
| T-M2 | `T-M2-validator.md` | 校验器、调查原型插件、变异测试、性能实测 | T-M1 |
| T-M11 | `T-M11-cli.md` | 命令行运行时 | T-M1、T-M13 |
| T-M3 | `T-M3-simulation.md` | 模拟玩家与模拟指标 | T-M2、T-M13 |

**开工顺序**：

```
T-C0 ──┬─> T-M1 ──┬─> T-M2 ──┬─> T-M3
       │          └─> T-M11  │
       ├─> T-M13 ─────────────┘
       └─> T-F2（起草）··· 等 T-M2 完成后用校验器定稿 ··· 等 T-M3 完成后跑模拟指标
```

- 同一行里的任务可以并行；每个任务一个子会话。
- T-F2 是内容创作，可以与 T-M1 同时开工；定稿前必须通过 T-M2 的校验和 T-M3 的指标。

## 2. 工程约定（全部任务适用）

### 2.1 目录

```
AiMud/
├── pyproject.toml            # 只由 T-C0 创建；其余任务需要新依赖时报告 L1
├── src/aimud/
│   ├── contracts/            # T-C0（C0 第 1.2 节的结构）
│   ├── interpreter/          # T-M1
│   ├── oracle/               # T-M13
│   ├── validator/            # T-M2
│   │   └── plugins/investigation.py   # T-M2（Phase 1 迁给 M6）
│   ├── sim/                  # T-M3
│   └── runtime/              # T-M11
├── tests/<模块名>/            # 各任务只写自己的测试目录
├── fixtures/
│   ├── micro/                # T-C0 创建（F1）
│   └── handwritten/          # T-F2
├── bench/                    # T-M2 的性能实测脚本与结果
└── docs/reports/             # 各 L2 的完成报告
```

- 包名 `aimud`；导入路径 `aimud.contracts`、`aimud.interpreter` 等。
- C0 中写的 `contracts/` 即 `src/aimud/contracts/`。

### 2.2 依赖（T-C0 一次性写入 `pyproject.toml`）

- 运行：`pydantic>=2.7`、`rfc8785`（JCS 规范化）
- 开发：`pytest`、`hypothesis`、`ruff`、`mypy`
- 不引入其他依赖。需要时由 L2 报告 L1。

### 2.3 代码规范

- Python 3.12；全部公共函数带类型注解；`mypy --strict` 对 `src/aimud/contracts` 与 `src/aimud/interpreter` 必须通过，其余模块尽量通过。
- `ruff check` 与 `ruff format --check` 通过。
- 错误码只用 `aimud.contracts.issues` 中的常量。
- 确定性：任何用到随机数的地方都显式传入种子；禁止使用全局 `random`、禁止依赖 `set` / `dict` 的迭代顺序做语义决定（`dict` 插入顺序可以依赖）。
- 测试命令：`uv run pytest`；每个任务另给出只跑本模块的命令。

### 2.4 契约问题的处理

- 发现 C0 有歧义、矛盾或缺口：**停下相关部分**，把问题写进完成报告的"契约问题"一节，并立即向 L1 报告（会话消息）。
- 不得自行变通，不得修改 `src/aimud/contracts/`（T-C0 除外）。
- L1 修订 C0 后会通知相关任务。

### 2.5 L2 的工作方式（重申 CLAUDE.md）

- L2（Opus）解读任务书、拆分子任务，用 Agent 工具派给 Sonnet 子代理（`model: "sonnet"`）编码。
- L2 审核：跑测试、对照 C0 逐条核对、检查范围；不合格打回。
- 完成后写 `docs/reports/<任务编号>-report.md`，结构：
  1. 交付清单（文件）
  2. 验收标准逐条结果（附命令与输出摘要）
  3. 契约问题（没有写"无"）
  4. 已知局限与建议

## 3. Phase 0 的退出标准（L1 集成验收）

1. 全部任务的验收标准通过；`uv run pytest` 全绿。
2. 微型夹具与手写剧本都通过 V1–V4 的全部 error 级检查。
3. 手写剧本通过全部硬指标（第 13.2 节）；软指标的实测值记录在案。
4. 得到实测数据：状态数、耗时、内存 → L1 据此校准 `ScaleConfig.small`。
5. 你用 M11 试玩手写剧本至少两遍，给出"菜单式是否有趣"的反馈。
