# 任务书：T-M3 模拟玩家与模拟指标

- **目标**：实现 C0 第 13.5 节的四种模拟策略、`simulate` 与 `sim_metrics`，并提供把校验与模拟合在一起的一键检查命令。
- **范围**：`src/aimud/sim/**`、`tests/sim/**`。
- **输入 / 输出契约**：C0 第 11.3 节（`simulate`、`sim_metrics` 签名）、第 13.2 节（指标口径）、第 13.5 节（策略、随机流、`RunRecord`）、第 17.4 节。
- **依赖**：T-C0、T-M1、T-M13、T-M2 已完成。
- **禁区**：不修改契约、解释器、校验器；推进状态只能用 `step`；"可推出"判定只能用 `derivable`；知情型抉择只能用 `plugin.informed_choice`。

## 1. 交付

- 策略：`RandomPolicy`、`GreedyExplorerPolicy`、`InformedPolicy`、`SpeedrunnerPolicy`，`name` 分别为 `random`、`greedy`、`informed`、`speedrunner`。贪心与知情共用同一个 `seek` 实现（C0 第 13.5 节），差异只能体现在候选选择这一处。
- 种子派生函数 `derive_seed(sim_seed, policy_name, i, stream) -> int`，严格按 C0 第 13.5 节的 `H`。
- `simulate`：按 C0 签名；每局步数上限 `max_total_steps + 1`，超出抛 `RuntimeError`（实现错误）。
- `sim_metrics`：计算 `option_density`、`info_drought_p90`、`knowledge_gap`、`informed_true_rate`、`ending_diversity`、`route_diversity`；按阈值出 `E_METRIC_*` / `W_METRIC_*`；阈值为"待定"的软指标只出统计值，不出问题。
- 一键检查：`uv run python -m aimud.sim check <scenario.json> [--scale ...] [--metrics ...] [--runs N] [--json]`（默认同校验器）
  - 依次：加载与 V1 / V2 → `validate` → 若通过则四种策略各 `simulate` N 局（默认 `metrics.sim_runs`）→ `sim_metrics` → 合并打印全部问题与统计值；有 error 时退出码 1。

## 2. 验收标准

1. **策略逐条测试**：在手构的小剧本上分别断言：
   - 贪心型 `seek` 的三种分支：就地作答、沿最短路径导航（含多条最短路径时按场景声明顺序取）、无路可走时回落到探索；
   - `due(cp)` 的两个条件、`consume_flag` 已置位后不再作答；
   - 探索步骤 2–4 的优先级与"按菜单顺序"规则；
   - 知情型在可推出时必选正确候选，不可推出时与贪心型在同一随机流下作出相同选择；
   - 速通型从 `Analysis.edges` 选择，平局按声明顺序，`dist_true` 全不可达时改用 `dist_safe`。
2. **对照实验**：构造一个枢纽结构剧本（终局抉择点在起始场景、线索分散在其他场景），断言贪心型与知情型都不会在第 1 回合作答，且知情型真结局率显著高于贪心型（`knowledge_gap ≥ 0.4`）。这是 Gemini 审核 K4 的回归测试。
3. **口径测试**：每个指标至少一个手算用例（p90 最近秩、中位数、编辑距离、局末未结束的干旱段）。
4. **确定性**：同一剧本、同一 `sim_seed` 两次 `simulate` 的 `RunRecord` JSON 逐字节相同；不同策略、不同局的随机流互不影响（改变一局的局数不影响其他局）。
5. 在 F1 上（用 `fixtures/micro/` 的 scale 与 metrics）跑一键检查，报告全部指标值。
6. `uv run pytest tests/sim`、`ruff`、`mypy` 通过。

## 3. 交付物

代码 + 测试 + `docs/reports/T-M3-report.md`（含 F1 的全部指标值与 500 局 × 4 策略的耗时）。
