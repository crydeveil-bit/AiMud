# 任务书：T-M2 校验器 + 调查原型插件 + 变异测试 + 性能实测

- **目标**：实现 C0 的 `validate`：V3 全剧本静态检查、V4 状态空间搜索与性质判定、M2 负责的指标、`Analysis` 产物；按 `ArchetypePlugin` 实现调查插件；用确定性变异证明每条规则都能抓到错误；实测状态空间规模。
- **范围**：`src/aimud/validator/**`（含 `plugins/investigation.py`）、`tests/validator/**`、`bench/**`、`fixtures/micro/**`（仅在 F1 不合规时修正，需在报告列明）。
- **输入 / 输出契约**：C0 第 1.1 节（分层）、第 8 节全部约束表、第 8.9–8.10 节、第 11.3–11.4 节、第 12 节（错误码与判定算法）、第 13.1–13.2 节、第 17.2–17.3 节。
- **依赖**：T-C0、T-M1 已完成。
- **禁区**：
  - 不修改 `aimud.contracts`、`aimud.interpreter`；
  - **只能通过 `successors` / `menu` / `select_variant` / `active_overlays` 推进与观察状态**，不得自写任何单步语义（CLAUDE.md 原则 7）；
  - 插件内不得自写"可推出"判定，只能调用 C0 的 `derivable`。

## 1. 交付

### 1.1 入口

- `validate(sc, scale, metrics, plugin) -> tuple[Report, Analysis | None]`（C0 第 11.3 节）。
  - 顺序：V3（含 `plugin.static_checks`）→ 若有 V3 error，返回 `(report, None)`，不做搜索 → V4 搜索 → 性质 → 插件 `graph_checks` → M2 指标。
  - 搜索中可达状态数超过 `scale.state_budget` → 报 `E_STATE_BUDGET` 并立即返回 `(report, None)`。
- `issues_from_validation_error(e: pydantic.ValidationError) -> list[Issue]`：把 V1 / V2 错误转成 `Issue`（`code` 取 `type`，`layer` 按 C0 第 12.1 节）。
- `load_and_validate(path, scale, metrics) -> tuple[Report, Analysis | None]`：读 JSON → Pydantic（错误转 Issue）→ `validate`。
- 命令行：`uv run python -m aimud.validator <scenario.json> [--scale <scale.json>] [--metrics <metrics.json>] [--json]`（默认取 `SMALL_SCALE`、`SMALL_METRICS`），打印报告摘要（按严重度、层、错误码分组，含路径 trace）与统计值；有 error 时退出码 1。

### 1.2 V4 搜索

- 从 `initial_state` 出发做全量可达搜索，以 `logical_key` 去重；每个非终止状态对菜单中每个可选非展示行为调用 `successors`。
- 记录 C0 第 11.4 节 `Analysis` 的全部字段；`Branch.fault` → `E_FAULT_REACHABLE`（附故障码与从 s0 出发的 trace，同一故障码 + 同一行为只报一次）。
- 性质与指标严格按 C0 第 12.2 节算法：`safe_win`、真结局可达、`doomed`、注定转移分类（含合成状态的隔离规则）、`maxturns`、`luck_dependency`、`safe_min_turns`、`timeout_silent_turns`；DP 一律按 `step` 从大到小。
- M2 负责的指标：`meaningful_ratio`、`display_ratio`、`clock_pressure`、`luck_dependency`、`cost_dilemmas`、`safe_min_turns`、`timeout_silent_turns`。按 `MetricsConfig` 的阈值出 `E_METRIC_<NAME>` / `W_METRIC_<NAME>`，指标值写入 `Report.stats`。
- `text_usage`、`path_usage`：按 C0 第 11.4 节与第 8.9 节的口径，在搜索过程中累计。
- 死代码：`E_DEAD_SCENE`、`E_DEAD_ACTION`、`E_GREY_FOREVER`、`E_DEAD_EVENT`、`E_DEAD_ENDING`、`W_DEAD_DISPLAY`。

### 1.3 调查插件（`validator/plugins/investigation.py`）

实现 `ArchetypePlugin`：
- `static_checks`：`E_CONCLUSION_CYCLE`、`E_CP_CANDIDATES`、`E_CP_UNIFORM`、`E_CP_CONSUME`、`E_CP_SHARED`、`E_CP_GATED`、`E_CP_COUNT`。
- `graph_checks`：`E_CP_UNINFERABLE`、`E_CP_MID_NO_EFFECT`、`E_REDUNDANCY`、`E_REDUNDANCY_FINAL`（只读 `Analysis`，见 C0 第 17.3 节）。
- `informed_choice`：可推出时返回正确候选，否则 `None`。
- 本文件在 Phase 1 整体迁给 M6，因此**不得**依赖 `aimud.validator` 的内部模块，只依赖 `aimud.contracts`。

### 1.4 变异测试（`tests/validator/mutations/`）

- 写一组**确定性**变异算子：输入一份合法剧本，输出一份只违反一条规则的剧本及其预期错误码。例如删除恒可用行为、把最后一格结局改成 survive、去掉征兆、让候选引用 infer_from 的知识、删掉一条线索途径、制造嵌套打断、制造不可达场景等。
- **覆盖要求**：C0 第 12.1 节 V3、V4 中每个错误码（含插件码与 `E_STATE_BUDGET`、`E_FAULT_REACHABLE`、`E_DOOM_UNCONTROLLED`）至少被一个变异"杀死"，即 `validate` 报出该码。
  - 指标码 `E_METRIC_*` / `W_METRIC_*`：用调紧阈值的 `MetricsConfig` 触发即可。
  - F1 无法通过单点变异表达的规则，可另写最小剧本，放在 `tests/validator/fixtures/`。
- 输出一张覆盖表（错误码 → 变异算子名），作为测试的一部分自动生成并断言无遗漏。

### 1.5 性能实测（`bench/`）

- `bench/run_validate.py`：对给定剧本跑 `validate`，记录可达状态数、转移数、总耗时、各阶段耗时、峰值内存（`tracemalloc`）。
- 对 F1 运行；T-F2 交付后再对手写剧本运行。
- 另做**放大实验**：用确定性生成脚本把 F1 的场景、行为、flag 数量按 2×、4× 复制扩展（保持合法），记录状态数与耗时的增长曲线，供 L1 校准 `ScaleConfig.small`。
- 结果写入 `bench/results.md`。

## 2. 验收标准

1. F1 用 `fixtures/micro/scale.json` 与 `fixtures/micro/metrics.json` 校验：无 error。
2. 第 1.4 节覆盖表无遗漏，全部变异被杀死；同时 F1 原样不报这些码（无误报）。
3. 判定算法的单元测试：在手构的小状态图上（直接构造剧本，状态 ≤ 30），对 `safe_win`、`doomed`、超时型 / 结构型分类、`maxturns`、`luck_dependency`、`safe_min_turns`、`timeout_silent_turns` 与手算结果逐一比对，每项至少 2 个用例，含一个"结局在第 4 步提前触发"的用例。
4. `Analysis` 字段完整性：在 F1 上断言 `states`、`edges`、`menus` 与独立重放（用 `successors` 从 s0 重搜）的结果一致；`reach_scenes` / `reach_events` 用暴力 BFS 交叉验证。
5. 确定性：同一剧本两次 `validate` 的 Report JSON 逐字节相同。
6. 性能：F1 全量 `validate` ≤ 10 秒（若超出，报告原因而非放宽）；`bench/results.md` 含 F1 与放大实验的数据。
7. `uv run pytest tests/validator`、`ruff`、`mypy` 通过。

## 3. 交付物

代码 + 测试 + `bench/results.md` + `docs/reports/T-M2-report.md`。报告必须给出：状态数与耗时数据；对 `ScaleConfig.small` 各上限是否合理的意见；`Analysis` 实测内存占用。
