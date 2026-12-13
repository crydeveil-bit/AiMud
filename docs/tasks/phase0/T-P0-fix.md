# 任务书：T-P0-fix Phase 0 收尾缺陷修复（C1–C4、C6、F13）

- **目标**：在契约 1.0 基线上修复已复现的 Phase 0 缺陷 C1–C4、C6 与 F13，补齐完整回归测试与 JSON Schema 快照。
- **范围（只允许改动）**：
  - `src/aimud/contracts/constants.py`、`hashing.py`、`issues.py`、`archetypes/investigation.py`、`scenario.py`、`config.py`
  - `src/aimud/interpreter/_text.py`
  - `src/aimud/validator/static.py`、`properties.py`、`metrics.py`、`core.py`
  - `src/aimud/sim/policies.py`、`runner.py`、`metrics.py`、`__main__.py`
  - `tests/contracts/**`（含 `tests/contracts/snapshots/*.schema.json`）、`tests/interpreter/**`、`tests/validator/**`、`tests/sim/**`
- **输入 / 输出契约**：`docs/design/C0-contracts-spec.md`（1.0-rc3）与 `docs/design/C0-v2-meta-and-acts.md` 第 1 节（C1–C4、C6、F13）、`docs/design/C0-v2-acceptance-backlog.md` A3。
- **依赖**：Phase 0 基线（1162 passed）。
- **禁区**：
  - 不改动 `fixtures/micro/**`、`fixtures/handwritten/**` 与 `docs/design/**`。
  - 不提前引入契约 2.0 的分幕 / 元层模型改造（保持 `CONTRACTS_VERSION = "1.0.0"`、`SCHEMA_VERSION = "1.0"`）；C5（`max_step_branches`、`edge_budget_per_act` 等）随契约 2.0 的 `ScaleConfig` 升级一并实现，不在本次范围内。

## 逐项要求

### 1. C1：空证据组在 V1 拒绝（`E_SUPPORT_EMPTY`）
- `contracts/issues.py`：在 V1 新增常量 `E_SUPPORT_EMPTY = "E_SUPPORT_EMPTY"` 并加入 `V1_CODES`。
- `contracts/archetypes/investigation.py`：`Conclusion.support_sets` 外层与内层列表均须非空（`min_length=1`），确保导出的 JSON Schema 同步带有内层 `minItems: 1`；外层为空、任一内层为空（含空组与有效组混排）时，均在 V1 解析阶段抛 `PydanticCustomError(E_SUPPORT_EMPTY, ...)`，不得静默删除。

### 2. C2：打断场景中抉择点导航不崩
- `sim/policies.py`：`GreedyExplorerPolicy.seek` 第 2 步中，若 `cp.scene` 不在 `st.dist_to`（例如打断场景不在静态 normal 场景图中），视为无路径返回 `None` 进入探索步骤；若当前已身处该打断场景且候选可选，第 1 步照常作答。

### 3. C3：正局数校验与硬指标缺失 / 未知指标拒绝
- `contracts/issues.py`：新增 `E_METRIC_MISSING = "E_METRIC_MISSING"`、`E_METRIC_UNKNOWN = "E_METRIC_UNKNOWN"` 并加入 `ALL_CODES`（放入 `V4_CODES` / `LOAD_CODES` 对应集合）。
- `contracts/config.py`：`MetricsConfig.sim_runs` 约束为 `>= 1`（V1 拒绝 `<= 0`）。
- `sim/runner.py`：`simulate(..., n, ...)` 当 `n < 1` 时抛 `ValueError`。
- `sim/__main__.py`：CLI `--runs` 若 `<= 0`，在 stderr 输出明确错误并返回非零退出码（不静默跳过模拟）。
- `sim/metrics.py` 与 `sim/__main__.py`：合并校验与模拟报告时核对 `metrics.thresholds`：
  - 若 `thresholds` 中出现未知指标名（既不在 `M2_METRICS` 也不在 `SIM_METRICS`），报 `E_METRIC_UNKNOWN`（error）；
  - 若 `thresholds` 中存在 `kind == "hard"` 的指标在合并后的 `stats` 中无值（且未已有对应 `E_METRIC_<NAME>` 错误，例如 `luck_dependency` 为无穷时已报错），报 `E_METRIC_MISSING`（error）。
  - 空 `thresholds`（微型夹具）和 `soft` 指标缺失（如 `mid_divergence`）不受影响。

### 4. C4：种子范围（`E_SEED_RANGE`）与 `seed53`
- `contracts/constants.py`：新增 `SEED_MAX = (1 << 53) - 1`。
- `contracts/hashing.py`：新增 `seed53(x: int) -> int`，返回 `x & SEED_MAX`。
- `contracts/issues.py`：在 V1 新增 `E_SEED_RANGE = "E_SEED_RANGE"` 并加入 `V1_CODES`。
- `contracts/scenario.py`：`Meta.seed` 限制在 `[0, SEED_MAX]`（同步 JSON Schema `maximum`），超限时在 V1 抛 `PydanticCustomError(E_SEED_RANGE, ...)`。

### 5. C6：消除文本缓存对 `Scenario` 的强引用泄漏
- `interpreter/_text.py`：`_SLOTS` 缓存不得持有 `Scenario` 的强引用（改用 `weakref.ref(sc)` 校验身份并配合 `weakref.finalize` 清理，确保 `Scenario` 释放后可被 GC 回收）。

### 6. F13：消除距离/性质有限哨兵 + V3 `E_TIME_COST`
- `contracts/issues.py`：在 V3 新增 `E_TIME_COST = "E_TIME_COST"` 并加入 `V3_CODES`。
- `validator/static.py`：新增 V3 检查，所有非展示行为的 `time_cost` 必须满足 `1 <= action.time_cost <= sc.time.ticks * sc.time.steps_per_tick`，超出报 `E_TIME_COST`（refs 含 `[action.id]`）。
- `validator/properties.py` 与 `validator/metrics.py`：移除有限哨兵 `INF = 1 << 30`，改用 `None` 表示不可达 / 无穷（`compute_dists`、`compute_safe_win`、`compute_luck`、`_tree_value` 及 `Properties.luck: int | None`），所有比较显式处理 `None`。直接构造大权重（例如 `1 << 30`）小图调用 `compute_dists` 时，必须返回正确的有限整数距离，不得误判不可达。

## 验收标准
1. 以上 6 项全部实现，且同步更新 `tests/contracts/snapshots/*.schema.json`。
2. 为 C1、C2、C3、C4、C6、F13 各补充针对性回归测试：
   - C1：空内组 `[[]]`、混排 `[[], ["KN_x"]]` 报 V1 `E_SUPPORT_EMPTY`；Schema 内层 `minItems == 1`。
   - C2：抉择点在打断场景时，在 normal 场景下贪心/知情不抛 `KeyError`；已身处该打断场景且候选可选时仍正常作答。
   - C3：`MetricsConfig(sim_runs=0/-1)` 报错、`simulate(..., n=0/-1)` 抛 `ValueError`、`sim check --runs 0/-1` 非零退出；未知指标名报 `E_METRIC_UNKNOWN`；缺失硬指标报 `E_METRIC_MISSING`。
   - C4：`Meta.seed = SEED_MAX` 通过、`SEED_MAX + 1` 与 `-1` 报 V1 `E_SEED_RANGE`；`seed53(stable_hash(...))` 落在 `[0, SEED_MAX]` 且可冻结。
   - C6：连续加载并调用 `resolve_text` 10 次后释放 `Scenario` 并 `gc.collect()`，弱引用存活数为 0。
   - F13：超大 `time_cost` 先报 V3 `E_TIME_COST`；`time_cost == total_steps` 压线终止合法；直接构造大权重（`>= 1 << 30`）小图调用 `compute_dists` 得到正确有限距离；不可达状态 `dist_true` 缺席、`luck` 为 `None`。
3. 全部既有与新增测试通过，且代码质量检查干净：
   - `& "$env:APPDATA\Python\Python311\Scripts\uv.exe" run pytest`
   - `& "$env:APPDATA\Python\Python311\Scripts\uv.exe" run ruff check`
   - `& "$env:APPDATA\Python\Python311\Scripts\uv.exe" run ruff format --check`
   - `& "$env:APPDATA\Python\Python311\Scripts\uv.exe" run mypy --strict src/aimud`
