# 任务书：T2-M3 模拟玩家 2.0、角色矩阵与发行验收汇总器

- **目标**：升级 `src/aimud/sim/` 实现契约 2.0 第 12 节的角色矩阵、同形快照开局推导、配对随机流、分幕策略与撤离型策略、`turn_chars_p95`、有理数精确阈值比较与发行验收汇总器。
- **范围（只允许改动）**：
  - `src/aimud/sim/**`
  - `tests/sim/**`
- **输入 / 输出契约**：
  - `docs/design/C0-v2-meta-and-acts.md` 第 7.3、8.3、12 节
  - `docs/design/C0-v2-acceptance-backlog.md` 条目 **A3(C2/C3)、F1、F2**
- **依赖**：T2-C0、T2-M1、T2-M13、T2-M2。
- **禁区**：
  - 不得修改 `src/aimud/contracts/**` 或 `src/aimud/validator/**`。
  - 模拟不得另传独立 `profile` 或手工指定 `entry_context`（必须与运行时共用从快照推导 `ActorProfile` 与 `EntryContext` 的规则）。

## 1. 核心规格清单

1. **角色矩阵与同形开局推导**（C0-v2 §12.2、§8.3）：
   - 三个空装基线开局角色：
     - `baseline`：熟练度全 1，band 0，空装；
     - `weak`：熟练度全 0，band 2，空装；
     - `strong`：熟练度全 3，band 0，空装；
   - 若剧本有钩子，另加 `strong_hook`：熟练度全 3，band 0，槽 0 放 `witness(h)` 的满次数实例，由同一推导规则算出 `entry_context` 与 `reserved`。
   - 三个空装角色跑全部策略（`random`、`greedy`、`informed`、`speedrunner`、`evacuate`）；`strong_hook` 只跑 `greedy` 与 `informed`。
2. **配对随机流与种子派生**（C0-v2 §12.2）：
   - 各角色同局号同策略共用种子（不含角色名或开局）；
   - `informed` 与 `greedy` 共用同一对种子（均以 `"informed"` 代入 `policy.name`）；两者在抉择点作答时**都先抽一次均匀盲选**，`informed` 在 `plugin.informed_choice` 返回非 `None` 时覆盖为正确候选。
3. **分幕策略修订与撤离型策略 `evacuate`**（C0-v2 §12.2）：
   - `due(cp)`：只看 `cp.scene` 属于当前幕的抉择点；时间紧迫条件改用 `total_steps(cur) - s.step <= dist_act_true(s) + steps_per_tick(cur)`，`dist_act_true(s)` 为 `None` 时取 `completed_ticks(s) >= ticks(cur) - 1`。
   - 静态场景图只含本幕 normal 场景与本幕 `move_to` 边；`seek` 不跨幕；就地停留排除任一结果含 `move_to`、`enter_interrupt`、`exit_interrupt`、`advance_act`、`end_scenario` 的行为。
   - 每局步数上限：`Σ_k total_steps(k) + 幕数`；`new_knowledge` 判定改用 `bool(log.knowledge_granted)`（验收 C3）。
   - **撤离型 `evacuate`**：在 `Analysis` 上逆序算 `w(s)`（`survive` 安全终点为 0，其余终止/故障为 `None`/∞，`w(s) = min_a (time_cost(a) + max_b w(s'))`）；`s ∈ EV` 选最小值行为（平局按声明顺序），`s ∉ EV` 按速通型并累计 `fallback_count`。
   - `RunRecord` 补齐：`profile`、`entry_context`、计分集合 `Q`（`survive` 与安全 `hidden` 扣去终局回合 `knowledge_granted`）、`final_seen_knowledge`、`final_export_bank`、`turn_chars`、`guaranteed_at_entry`、`fallback_count`。
4. **指标计算、有理数精确比较与发行验收汇总器**（C0-v2 §7.3、§12.1–12.2；验收 F1、F2）：
   - 新增指标：`weak_informed_true_rate`（hard ≥ 0.30）、`strong_knowledge_gap`（hard ≥ 0.25）、`hook_knowledge_gap`（soft，无钩子记缺值原因“不适用（无钩子）”）、`turn_chars_p95`（hard ≤ 350，按 `(95 * n + 99) // 100 - 1` 取秩，仅 G6 后/全文模式计算）、`survive_floor_ratio`（soft，仅 `c0 ∈ EV` 且分母 > 0 时发布，共用 `contracts.meta.score`）。
   - 全部 hard 比例指标保留整数分子/分母，阈值十进制解析为 `Fraction`，用整数交叉相乘判定；两组局数不同报“矩阵不完整”并拒绝；`Report.stats` 禁止 `NaN`/无穷，soft 缺值写入 `Report.stats_missing`（不得写 0）。
   - 报告键含 `(角色, 策略, 开局)`，不覆盖；另报经济观察明细（重复积分总和与耗时回合总数，按角色/开局/策略/结局类型，不进注册表，验收 F2）。
   - **发行验收汇总器**（`sim check` 代行 M10 汇总）：合并 M2 静态与图指标、M3 模拟指标、M2 菜单保底判决（`E_NO_MENU_PLAN`）与 TEXT 门结果；核对发行注册表中全部 hard 指标齐全（缺报 `E_METRIC_MISSING`、未知名报 `E_METRIC_UNKNOWN`）；正式档不可覆盖阈值，调试覆盖单独标记不出发行报告。

## 2. 验收标准
1. **精确比较金样**（§15-10）：每个 hard 比例指标测试“恰等阈值、上下各差 1 胜”三种输入，全部精确无浮点误差。
2. **配对与撤离测试**：验证 `informed` 与 `greedy` 在首次抉择分歧前轨迹逐字节一致；验证 `evacuate` 在初态不在 `EV` 时记 `guaranteed_at_entry=False` 与缺值原因“无保证撤离”；验证 `turn_chars_p95` 秩下标与换幕回合渲染计字口径。
3. **验收 F1 / F2**：非法范围、未知名、缺失 hard 指标、缺少菜单保底判决、矩阵局数不完整均拒绝；经济观察明细含安全 `hidden` 与零知识重复真结局收益。
4. `uv run pytest tests/contracts tests/interpreter tests/oracle tests/validator tests/sim`、`ruff check`、`ruff format --check`、`mypy --strict src/aimud/sim` 全部通过。

## 3. 交付物
代码 + 单元测试 + 简短说明。
