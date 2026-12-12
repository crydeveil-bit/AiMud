# T-M13 完成报告：参考数值层与契约测试

- L2：T-M13 子会话（Opus）；编码：1 个 Sonnet 子代理，一次交付；L2 审核后做了两处小修（去掉 `contract_tests.py` 与测试里的 `type: ignore`，改用类型化的检定标签常量；把一处 lambda 列表改成直写，使测试也过 `mypy --strict`）。
- 依据：C0 v1.0-rc3 第 2、10、13.4 节；任务书 `docs/tasks/phase0/T-M13-oracle.md`。

## 1. 交付清单

- `src/aimud/oracle/__init__.py`：导出 `ReferenceOracle`、`make_reference_oracle`、`CHECK_SUCCESS_P`、`ADVANCE_P`。
- `src/aimud/oracle/reference.py`：
  - `ReferenceOracle(seed: int)`：私有 `random.Random(seed)`，不用全局随机数；结构上满足 `ExactOracle`（模块末尾 `_protocol_check: type[ExactOracle] = ReferenceOracle` 由 mypy 检查）。
  - `distribution` 是纯函数，不碰随机源；`check` / `cost` / `disposition` 都从 `distribution` 取概率，抽样与分布不可能不一致。
  - 检定：`|allowed| = 1` 直接返回、不消耗随机数；否则按 13.4 查表得 `p_s`，按 allowed 形态分配 `p_f` / `p_p`，逐项截断到 [ε, 1−ε] 后归一化；恰好一次 `rng.random()`，按 success → failure → partial 的半开累积区间取值（浮点兜底返回最后一项）。
  - 代价 / 态度：`p = clip(ADVANCE_P[intensity])`，分布 `[(0, 1−p), (1, p)]`；恰好一次 `rng.random()`，`u < p` 返回 1；不看档位，饱和时同样消耗。`direction` 不影响概率（方向由解释器施加，C0 第 10 节"Δ 的应用"）。
  - `actor` 在 MVP 中忽略（预留）。
  - 导入时断言 `MAX_TIER_STEP == 1`（13.4 只定义一步推进；若 C0 改此常量，本实现必须同步）。
  - `make_reference_oracle(seed)`：M3 / M11 的 `oracle_factory`。
- `src/aimud/oracle/contract_tests.py`：`check_oracle_contract(factory, *, seed=0, samples=10_000, tol=0.01) -> list[str]`，任何 `ExactOracle` 实现可复用；被测实现抛异常时记为违规而不是抛出。覆盖：
  1. `distribution`：4 种 risk × 4 种合法 allowed 形态、3 种 intensity 的 cost、3 × 2 的 disposition，在 4 个不同 `ActorState` 下检查：支撑集合 = 声明集合、无重复、有限值、每项 ≥ ε（单一结果为 1）、总和为 1（1e-9）；
  2. `distribution` 不消耗随机数；
  3. 抽样冒烟：每种组合 10⁴ 次，答案合法（check ∈ allowed；cost / disp 是 int 且 ∈ {0, …, MAX_TIER_STEP}），经验频率与分布相差 ≤ 0.01；
  4. 同种子两实例对同一混合询问序列答案相同。
- `tests/oracle/test_reference.py`、`tests/oracle/test_contract_tests.py`（共 47 项）。

## 2. 验收标准逐条结果

| # | 标准 | 结果 |
|---|---|---|
| 1 | `check_oracle_contract(make_reference_oracle) == []` | 通过（`test_reference_passes`）。另有 6 个故意写坏的假 oracle（返回 allowed 外结果、概率 < ε、distribution 消耗随机数、cost 返回 2、抽样偏离分布、抛异常），检查器全部报出 |
| 2 | 精确值（1e-12） | 通过。测试里按 13.4 手写字面表与公式独立计算（截断 [0.05, 0.95] 后归一化），覆盖 4 risk × 3 种多结果形态 + 单一结果 + 3 intensity 的 cost 与两方向 disposition |
| 3 | 随机数消耗 | 通过。同种子两实例，一个在每第 3 个询问前插入 `|allowed| = 1` 的询问，200 个后续答案逐项相同；计数桩断言：distribution 0 次、单一结果检定 0 次、多结果检定 / cost / disposition 各恰好 1 次 |
| 4 | 区间取值顺序 | 通过。脚本化随机数桩：`u = 0`、`nextafter(p_s, 0)` → success；`u = p_s`、`nextafter(p_s+p_f, 0)` → failure；`u = p_s+p_f`、0.999999 → partial；两结果形态与 cost 边界（`u = p` → 0）同理；`nextafter(1, 0)` 兜底 |
| 5 | 同种子可复现 | 通过（1000 个混合询问逐项相同；不同种子不同） |
| 6 | pytest / ruff / mypy | 通过，见下 |

命令输出摘要（L2 亲自复跑）：

```
uv run pytest tests/oracle -q                          → 47 passed in 1.79s
uv run pytest -q                                       → 539 passed in 3.31s（全仓）
uv run ruff check src/aimud/oracle tests/oracle        → All checks passed!
uv run ruff format --check src/aimud/oracle tests/oracle → 5 files already formatted
uv run mypy --strict src/aimud/oracle tests/oracle     → Success: no issues found in 5 source files
```

## 3. 契约问题（请 L1 裁定，均不阻塞交付）

1. **（已裁定，C0 f3cb677：容差 0.02、固定种子 0，已改）抽样冒烟的容差偏紧，结果依赖种子**（第 10 节"样本量 10⁴，容差 0.01"）。p ≈ 0.5 时标准差 ≈ 0.005，0.01 只有约 2σ；25 种组合一起测，正确的实现也会在部分种子下误报。实测参考实现：种子 0–3 通过，种子 4 报 `check[mid;s,f,p]` 的 failure 频率 0.2223 vs 0.2333。验收用默认种子 0，结果确定、可复现，所以不阻塞。
   - **建议**：C0 写明契约测试用固定种子；或把容差改为按标准差给（如 `4·sqrt(p(1−p)/n)`，10⁴ 时约 0.02），使结果基本不依赖种子。
2. **非法 `allowed` 的行为未定义**（第 13.4 节）。`CheckQuery` 本身不校验 allowed；V1 规则（`E_CHECK_DEF`）保证剧本里的 allowed 非空、含 success、无重复、按规范顺序，所以合法形态只有 4 种。**当前实现**：其他形态从 `distribution` / `check` 抛 `ValueError`。**建议**：C0 写一句"数值层可假定 allowed 满足 V1 规则"。
3. **cost / disposition 的 `distribution` 列表顺序未规定**。当前按答案升序 `[(0, …), (1, …)]`；检定按规范顺序。抽样不依赖列表顺序（cost 用 `u < p → 1`），只影响阅读。

## 4. 范围

只改了 `src/aimud/oracle/**`、`tests/oracle/**` 与本报告；未改契约、`pyproject.toml`；不依赖 `aimud.interpreter`。
