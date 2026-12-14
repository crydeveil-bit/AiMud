# 轨道 2 微图故障复验

2026-12-14 · [L1 裁定](L1-RULING-COMPILER-V2.md) §3、[RFC](RFC-COMPILER-ARCHITECTURE.md) §3、§4.4、§8.1

**22 个独立结构变异全部触发目标故障，修复后 22 个均通过对应复验。** 其中 13 个按正式小档运行修复后的 M3 结构检查，9 个使用三幕技术档。另有 1 项检查分类优先级。全程未调用付费 API。

## 复跑

从仓库根目录执行。加 `-s` 可逐项看到错误码、决定类型、锚点 ID、修复前后真实状态数与边数、修后合成边数以及 M3 的 `debug` 标记。

```sh
uv run pytest tests/planner/test_counterexamples.py -q -s --tb=short
uv run ruff check src/aimud/compiler/planner/counterexamples.py tests/planner/cases.py tests/planner/test_counterexamples.py
uv run mypy --strict src/aimud/compiler/planner/counterexamples.py
```

本机实测 `23 passed in 25.33s`，Ruff 与严格类型检查通过。测试时长包含多轮搜索、角色矩阵和 Python 测试开销。

## 如何判断修复有效

[变异集](../../../tests/planner/cases.py)对独立副本修改机械决定。输入取自[邮局结构](../../../fixtures/compiler_v2/postoffice.structural.json)和[三幕技术样本](../../../fixtures/acts/positive_3acts.json)。[测试](../../../tests/planner/test_counterexamples.py)对坏件实际运行预检、M2 和图上变体取样。菜单密度由 M3 在 M2 通过后实测。若预检先拒绝，测试仍独立运行 M2，以观察后续机制故障。下表列出关注的判决，同一变异可能另有连带错误。

[诊断器](../../../src/aimud/compiler/planner/counterexamples.py)从问题引用、真实轨迹、各入口来源、有效授证与成对独立性定位决定。失效来源的见证从空装基线按回合广度优先查找。某一路径上的动作完成步与该动作在其他路径上的最早完成步可能不同。诊断绑定完整结构摘要，只排除已失败的具体组合。

测试向修订器同时提供夹带越权写入的提案、预先定义的相关修复及其重复项。仅相关修复可被枚举一次，换用过期基线会被拒绝。补丁经 M8 按 ID 在独立结构副本上应用，保留原有真相、结论、候选及答案。随后用 `check_sources`、真实 M2、文本变体取样和 `sim.check(full_text=False)` 复验。下表末列是修复后的真实状态数、真实边数，合成边另计。

## 正式小档结构复验

13 项修复均通过正式小档 D2 结构矩阵，`debug=0`。仅 `edge` 为了用小图触发同一预算计数器，先在技术模式把单幕边上限收紧至 3,000，保留 D2 指标注册表。修复后先过同一个紧上限，再走正式小档矩阵。

| 用例 | 实际判决 | 具体决定与修复 | 修后状态 / 边 |
|---|---|---|---:|
| `edge` | `E_EDGE_BUDGET` | `AC_a0_n0__lamp4` 的一次性记忆增加图维度，第 3,001 条边中止。恢复可重复查灯，真实边 2,700 加合成边 30 共 2,730 | 704 / 2,700 |
| `mid` | `E_CP_MID_NO_EFFECT` | `CP_mid` 的三个结果均只消费标志。恢复西、北两项的幸存出口，东项继续调查 | 704 / 2,700 |
| `pressure` | `E_METRIC_CLOCK_PRESSURE` | `AT_hall` 每格 3 步改为 2 步。压力从 5/15 回到 5/10 | 704 / 2,700 |
| `bypass` | `E_CP_FINAL_BYPASS` | 从绕过轨迹定位普通查灯行为，移除其直接进入真结局的效果 | 704 / 2,700 |
| `reset` | `E_CP_GATED` | `AC_a0_n0__stamp` 授证时还重置 `FL_mid`。去掉越权写入，保留调查 | 704 / 2,700 |
| `doom` | `E_DOOM_UNCONTROLLED` | 进入 `SC_a0_n9` 后无法回去答中题，撤退仍要求 `FL_mid`。解除撤退门槛 | 656 / 2,250 |
| `density` | `E_METRIC_OPTION_DENSITY` | 10 个普通场各增加两个常驻项。将新增项排到第 4 格完成后开放，行为总数不变，基线策略中位数 8 降到 6 | 704 / 3,020 |
| `hidden` | `E_CP_GATED` | `CP_final` 读 `FL_mid`，中题东项同时写标记并授 `KN_mark`。拆掉附赠证据，保留标记及独立调查源 | 668 / 2,646 |
| `preempt` | `E_REDUNDANCY_FINAL` | 第 2 步 `EV_t1` 抢发，后两场第 3、4 步调查均已持有证据。延到 `EV_t2`，有效来源从 2 增至 4 | 402 / 1,554 |
| `queue` | `E_REDUNDANCY_FINAL` | 第 4 步刚到场，第 5 步调查已晚。前段移动从 2 步改为 1 步。M1 重放证实第 4 步行动先授证，随后同一步触发 `EV_t2` | 402 / 1,554 |
| `clique` | `E_REDUNDANCY_FINAL` | 三个来源均能新授予，但同场两盏灯共读 `PG_lamp`，未成三源独立团。解除其中一项的共享门槛 | 691 / 2,630 |
| `spine` | `E_REDUNDANCY` | 出口 `AC_a0_n0__walk1` 新读 `KN_glass`，使风味知识升级为关键知识。保留出口门，给另一盏灯补第二个来源 | 1,109 / 3,962 |
| `variant` | `E_TEXT_DEAD_VARIANT` | `AC_a0_n0__stamp/label#0` 要求同一标志同时为真和假。改回可达的灯光条件，图规模不变 | 704 / 2,700 |

## 三幕技术档

9 项均使用 `ACTS_TEST_SCALE` 和[技术目录](../../../fixtures/acts/catalog.json)，`debug=1`。此处检查分幕投影、时钟、可达性、调查插件与模拟矩阵的执行，不计算正式通过率。

| 用例 | 实际判决 | 具体决定与修复 | 修后状态 / 边 |
|---|---|---|---:|
| `summary` | `E_SUMMARY_UNDELIVERED` | `AC_b__collect` 取齐材料立即换幕，摘要事件被截断。交付完成后再由独立行动换幕 | 645 / 875 |
| `end` | `E_SUMMARY_UNDELIVERED` | 同一行动立即结束，预检还报 `E_DEAD_EVENT`。取消提前结束，保留原撤退行动 | 645 / 875 |
| `timeout` | `E_SUMMARY_UNDELIVERED` | 末格终止先于摘要出队。收紧取证窗口到第一格完成前 | 645 / 875 |
| `offset` | `E_DEAD_ACTION` | 携盐珠进入 `AT_b` 时偏移 2，响铃后取证窗口已关。调整余步阈值，使及时路线以偏移 1 进入 | 503 / 689 |
| `hook` | `E_DOOM_UNCONTROLLED` | `HK_key` 可提前以偏移 0 入场，空装走 `AC_a__late` 时偏移 2、游出需 4 步。缩短游出为 3 步，保留两种开局 | 643 / 875 |
| `exclusive` | `E_CP_UNINFERABLE` | 同一次检定的两个结果分发不同证据，终题前只有空集或单件。允许重复调查后出现同一状态内的联合见证 | 965 / 1,671 |
| `pending` | `E_EVENT_AT_ENTRY` | `EV_edge` 入幕时即满足。改为由幕内响铃触发 | 645 / 875 |
| `units` | `E_DEAD_EVENT` | 在仅两格的幕里按步数写出第 8 格条件。按完成格数改成第 1 格 | 645 / 875 |
| `cost` | `E_DEAD_EVENT` | 只升的 `CS_tide` 绑定向下穿越。改为向上越过第 1 档，保留 `EV_tide` | 645 / 875 |

## 结论边界

- 这些样本复现 v1–v5 的机制。原始日志未保留完整失败产物，不能据此反推当时的具体图或真实响应。
- 22 个修复是为测试预先写定的可选机械决定。实验验证归因、候选过滤和修后判决，无法估计未知故障的自动求解率。正式种子 A/B 另行统计。
- 全部检查使用结构预览，`release_eligible=0`。此处不评价正文语义、盲测命中率、人工趣味性或真实 API 的成本和可靠性。
