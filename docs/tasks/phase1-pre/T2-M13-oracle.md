# 任务书：T2-M13 正式数值层 2.0（整数权重、修正扣次与契约测试）

- **目标**：升级 `src/aimud/oracle/` 实现契约 2.0 第 5 节的正式数值层 `oracle_factory(seed, profile, catalog)`，采用整数百分点权重、修正裁剪与边际扣次、钩子预留，以及全组合整数契约测试。
- **范围（只允许改动）**：
  - `src/aimud/oracle/**`
  - `tests/oracle/**`
- **输入 / 输出契约**：
  - `docs/design/C0-v2-meta-and-acts.md` 第 5 节（§5.1–5.6）、第 15 节（第 3、11 条）
- **依赖**：T2-C0。
- **禁区**：
  - 不得修改 `src/aimud/contracts/**`；不得将角色参数、道具次数写入剧本 `State`。
  - 禁止在概率计算或下限断言中使用浮点近似截断（一律按整数百分点计算）。

## 1. 核心规格清单

1. **构造工厂与接口**（C0-v2 §5.1、§5.4）：
   - `oracle_factory(seed: int, profile: ActorProfile, catalog: Catalog) -> ExactOracle`（并保留默认基线构造辅助）。
   - 内部从 `profile.carried`、`profile.reserved` 与 `catalog` 展开修正 `(slot_index, modifier_index)` 及每个实例的可用次数 `uses_left - reserved`（被动为 `None`）。
   - 实现 `Oracle.applied() -> tuple[AppliedModifier, ...]`（返回自上次调用以来生效的修正并清空）与 `Oracle.numeric_state() -> tuple[int | None, ...]`（各携带实例剩余可用次数，不含预留）。
   - `AppliedModifier` 准确记录 `instance_id`、`modifier_index`、`query_key`、`query_ordinal`（本步从 0 起的询问序号，随 `applied()` 清空重置）、`delta`（裁剪后增量）、`uses_left_after`（扣次后可用次数，被动为 `None`）。
2. **整数权重概率公式**（C0-v2 §5.3，写死）：
   - `E = 5`，`BASE = {low: 85, mid: 65, high: 45, extreme: 25}`，`ADV = {light: 30, mid: 55, heavy: 80}`。
   - **检定**：
     - `n == 1`：返回唯一结果，**不消耗随机数**，修正不生效、不扣次。
     - `n >= 2`：`lvl = proficiency[tag] - 1 + min(MAX_CHECK_SHIFT_TOTAL, Σ 生效的 CheckShift[tag].levels)`；`P = clamp(BASE[risk] + 8*lvl - 5*erosion_band, E, 100 - (n-1)*E)`。
     - 分母 300 整数权重：`n == 2` 为 `(3P, 300 - 3P)`；`n == 3` 为 `(3P, 15 + 2*(90 - P), 15 + (90 - P))`（按规范顺序 success / failure / partial）。
     - 抽样消耗一次 `rng.random()`：`u = math.floor(rng.random() * 300)`，按累积整数权重取第一个 `u < cum`。
   - **代价**：有生效 `CostDamp` 则强度降一级；`P = clamp(ADV[I] + 5*erosion_band, E, 100 - E)`；`u = math.floor(rng.random() * 100)`，`< P` 返回 1 否则 0。**饱和时照常消耗一次随机数**，但修正不生效。
   - **态度**：`S = min(2, Σ 生效的 DispShift.levels)`；`beneficial` 为真 `P = ADV[I] + 8*S - 5*band`，为假 `P = ADV[I] - 8*S + 5*band`，截到 `[E, 100 - E]`，抽样同代价（饱和同样消耗随机数）。
   - **`distribution(q)` 预览**：在当前数值状态的只读副本上计算，**不改变次数、随机流和待取 `applied` 记录**；返回精确权重对应的分布，与实际抽样共用同一组整数权重。
3. **修正生效顺序、部分生效与扣次**（C0-v2 §5.4，写死）：
   - 前置：检定 `n == 1` 或代价/态度 `saturated` 时，任何修正不生效不扣次；`CostDamp` 另要求 `intensity > light`。
   - 遍历顺序：先全部被动修正，再全部消耗型修正；组内按 `(slot_index, modifier_index)` 升序；可用次数为 0 的实例视为不存在。
   - 逐条计算裁剪后增量：若裁剪后增量为 0，或加入后最终整数 `P` 与不加时相同，则**不生效、不扣次、不记录**；否则生效，消耗型实例可用次数 `-1`。

## 2. 验收标准
1. **§5.3 验算用例**：low/lvl 0/band 0/n 3 → `(255, 25, 20)/300`；low/lvl 1 → `(270, 15, 15)/300`；extreme/lvl -1/band 2 → `(21, 181, 98)/300`。
2. **§5.6 全组合整数契约测试**：遍历全部 `risk × n∈{1,2,3}（含 {success,failure} 与 {success,partial}）× lvl∈[-1, 7] × band∈{0,1,2}` 及代价/态度全组合，用整数断言支撑集等于声明集、每项权重 ≥ 下限、和等于分母；抽样冒烟测试每轮还原同一数值状态。
3. **§5.4 / §15(11) 修正逐步金样测试**：
   - 被动 `+1` 后遇 rare 消耗型 `+2` → 裁剪为 `+1` 生效并扣 1 次；
   - 两件被动 `CostDamp` 同时匹配 → 仅顺序在前者生效；
   - 一件剩 1 次、带两个修正、同时满足钩子（`reserved = 1`）的道具 → 可用次数为 0，数值层不扣次、次数不变负；
   - 已饱和 / `n == 1` / 无边际收益时不扣次但饱和仍推进随机流、`n == 1` 不推进随机流；
   - `distribution()` 多次调用不消耗次数、不推进随机流、不污染 `applied()`。
4. `uv run pytest tests/contracts tests/oracle`、`ruff check`、`ruff format --check`、`mypy --strict src/aimud/oracle` 全部通过。

## 3. 交付物
代码 + 契约与金样单元测试 + 简短说明。
