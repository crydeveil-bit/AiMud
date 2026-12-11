# 任务书：T-C0 契约包实现 + 工程初始化 + 微型夹具 F1

- **目标**：把 C0 第 1–13 节实现为 `aimud.contracts` 包（模型、常量、枚举、ID 类型、Protocol、签名、C0 中注明要实现的纯函数），并初始化 uv 工程、编写微型夹具 F1。
- **范围**（只允许改动）：
  - `pyproject.toml`、`uv.lock`、`.python-version`、`.gitignore`、`README.md`（简短）
  - `src/aimud/__init__.py`、`src/aimud/contracts/**`
  - `tests/contracts/**`
  - `fixtures/micro/**`
- **输入 / 输出契约**：C0 全文。第 14 节只需实现为可导入的草案模型。
- **依赖**：无。
- **禁区**：不写解释器、校验器、模拟器的任何逻辑；不在 Pydantic 中实现 V3 / V4 规则（C0 第 1.1 节）。

## 1. 工程初始化

按 `00-overview.md` 第 2 节：`uv init` 为 src 布局、包名 `aimud`；写入全部 Phase 0 依赖；配置 ruff、mypy、pytest（`testpaths = ["tests"]`）。

## 2. 契约包

按 C0 第 1.2 节的文件划分，路径为 `src/aimud/contracts/`。要点：
- I/O 模型 `frozen=True, extra="forbid"`；`State` 为 `@dataclass(frozen=True, slots=True)`。
- V1 / V2 错误一律抛 `PydanticCustomError(code, message)`，`code` 取自 `issues.py` 常量。
- V2 同一模型违反多条时按 C0 第 12.1 节 V2 表的顺序只报第一条。
- `RequirementTagId` = 第 13.3 节 8 个值的 `Literal`。
- `ScaleConfig.small` 与 `MetricsConfig` 的小档默认值作为模块级常量提供（`SMALL_SCALE`、`SMALL_METRICS`）；medium / large 也按表提供占位常量。
- `schema_export.py`：可执行 `uv run python -m aimud.contracts.schema_export <输出目录>`，导出 `Scenario`、`FrozenScenario`、`Report`、`ScaleConfig`、`MetricsConfig` 的 JSON Schema。
- 规范化哈希、冻结与加载：按 C0 第 8.8 节在 `freeze.py` 实现（序列化选项见 C0 第 1 节，规范化用 `rfc8785`）。

## 3. 微型夹具 F1（`fixtures/micro/`）

用途：M1 / M2 / M3 的单元测试、变异测试与压测。文本极简（每段一句即可），重在覆盖语义。

**文件**：
- `fixtures/micro/scenario.json`：一个 `Scenario`
- `fixtures/micro/scale.json`：测试专用 `ScaleConfig`（tier 仍写 small，但区间放宽到容纳本夹具；`redundancy_key = 2`、`redundancy_final = 2`、`min_choice_points = 2`）
- `fixtures/micro/metrics.json`：测试专用 `MetricsConfig`，`thresholds` 为空列表（微型夹具不考核指标阈值，只计算指标值）
- `fixtures/micro/README.md`：用一张表说明每个场景、行为、事件、变量是为覆盖哪条语义而设的，并画出预期通关路径（真结局、保底、失败各至少一条）

**必须覆盖**（每项至少一处）：

| 语义 | 要求 |
|---|---|
| 规模 | 3–4 个 normal 场景 + 1 个 interrupt 场景；行为 15–25 个；2 幕 |
| 时间 | `ticks = 4`，`steps_per_tick = 2`；最后一格事件 `end_scenario(fail)`；倒数两格各有征兆事件 |
| 检定 | 至少一个 `outcomes_allowed = [success, failure, partial]`，一个 `[success, failure]` |
| 代价与态度 | 1 个 cost 变量（3 档）+ 1 个 disposition 变量（3 档）；至少一个跨档事件 |
| 事件 | once 条件事件、on_edge 条件事件、局部事件、一个事件触发另一个事件的级联（深度 2） |
| 打断 | 一个行为 `enter_interrupt`，打断场景有恒可用的 `exit_interrupt` 行为 |
| 变量 | progress（作为主线）、item、可逆与不可逆 flag、局部知识 |
| 纯展示 | 1 个纯展示行为，其 `visible_when` 含负极性 `has` |
| 文本 | 至少一处多变体 `TextVariant`、一个叠加段落、场景 first_visit / revisit 不同 |
| 调查原型 | 2 个结论；1 个 mid 抉择点、1 个 final 抉择点，各 3 个候选；final 依赖的知识各有 ≥2 条独立途径 |
| 结局 | true_end、survive、fail 各至少一个 |

- F1 必须通过 V1 / V2（由本任务的测试保证）。V3 / V4 的符合性由 T-M2 确认；若 T-M2 发现 F1 不合规，由 T-M2 修正并在其报告中列明（此后 `fixtures/micro/` 归 T-M2 维护）。

## 4. 验收标准

1. C0 第 15 节第 1–8 条全部满足。
2. 每个 V1 / V2 错误码至少一个正例、一个反例测试，反例断言 `PydanticCustomError.type`（可用 `pytest.mark.parametrize` 成表）。
3. 纯函数测试覆盖：`referenced_ids`、`knowledge_polarity`、`structurally_equal`、`text_slot_id`、`build_index`、全部位掩码辅助函数（往返测试：`knowledge_mask` ∘ `knowledge_set` = 恒等）、`logical_key`（`visited` 不同、其余相同的两个状态键相等）、`logical_key_bytes`（与 ID 声明顺序无关的规范化）、`completed_ticks`（含超过 `ticks` 时截断）、`cur_act`（打断场景中取返回点的幕）、`derivable`（多 support_set、多层结论、不动点）、`key_knowledge`（两部分来源）、`is_display`。
4. 哈希：同一剧本两次 `scenario_sha256` 相同；改任一文本字符哈希改变；`load_frozen` 对篡改的文件报 `E_HASH_MISMATCH`。
5. JSON Schema 快照测试（快照放 `tests/contracts/snapshots/`）。
6. F1 能被 `Scenario.model_validate_json` 读入；README 的覆盖表与上表逐项对应。
7. `uv run pytest tests/contracts`、`ruff check`、`mypy --strict src/aimud/contracts` 全部通过。

## 5. 交付物

代码 + 测试 + F1 + `docs/reports/T-C0-report.md`。报告须列出"C0 中写了但实现时需要做的解释性选择"（例如 Literal 还是 Enum），供 L1 确认。
