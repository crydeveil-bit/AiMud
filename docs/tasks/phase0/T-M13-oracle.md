# 任务书：T-M13 参考数值层与契约测试

- **目标**：实现 C0 第 10 节的 `Oracle` / `ExactOracle`，概率与随机数消耗严格按 C0 第 13.4 节；并提供一套任何数值层实现都能复用的契约测试。
- **范围**：`src/aimud/oracle/**`、`tests/oracle/**`。
- **输入 / 输出契约**：C0 第 2 节（`EPSILON`、`MAX_TIER_STEP`）、第 10 节、第 13.4 节。
- **依赖**：T-C0。
- **禁区**：不修改契约；不依赖 `aimud.interpreter`。

## 1. 交付

- `ReferenceOracle(seed: int)`：实现 `Oracle` 与 `ExactOracle`（`distribution` 不消耗随机数）。
  - 随机源：`random.Random(seed)`，每次询问恰好一次 `rng.random()`，`|allowed| = 1` 时不消耗。
  - MVP 中概率不依赖 `actor`（C0 第 13.4 节的表与档位无关）；保留 `actor` 参数供以后使用。
- `make_reference_oracle(seed: int) -> ReferenceOracle`：作为 M3 / M11 使用的 `oracle_factory`。
- `aimud.oracle.contract_tests`：可复用的契约检查函数 `check_oracle_contract(factory) -> list[str]`（返回违规描述），覆盖：
  - `distribution`：支撑集合等于声明集合、每项 ≥ ε、总和为 1（误差 1e-9），对全部 risk × allowed 组合、全部 intensity × direction 组合；
  - 抽样冒烟：每种组合 10⁴ 次，经验频率与 `distribution` 相差 ≤ 0.01；
  - 返回值合法性：`check` ∈ allowed；`cost` / `disposition` ∈ {0, …, MAX_TIER_STEP}。

## 2. 验收标准

1. `check_oracle_contract(make_reference_oracle)` 返回空列表。
2. 精确值测试：对每个 risk 和三种 allowed 形态，断言 `distribution` 与 C0 第 13.4 节公式（含截断到 [ε, 1−ε] 后归一化）一致，误差 1e-12。
3. 随机数消耗测试：构造两个同种子 oracle，一个连续询问 N 次，另一个在中间插入 `|allowed| = 1` 的询问，后续答案序列不变；饱和档位的询问照常消耗随机数（由于 oracle 不知道档位，此条以"每次 cost 询问恰好调用一次 `rng.random()`"的桩测试验证）。
4. 区间取值顺序：用固定的随机数桩验证 success → failure → partial 的累积区间边界。
5. 同种子可复现：两个同种子实例的答案序列逐项相同。
6. `uv run pytest tests/oracle`、`ruff`、`mypy` 通过。

## 3. 交付物

代码 + 测试 + `docs/reports/T-M13-report.md`。
