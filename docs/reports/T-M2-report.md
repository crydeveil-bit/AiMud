# T-M2 完成报告：校验器 + 调查插件 + 变异测试 + 性能实测

- L2：T-M2 子会话（Opus）。编码共派出 6 个 Sonnet 子代理：A 核心 V3；B 调查插件；C V4 搜索、性质、指标与入口；D 变异测试；E 性能实测（中途因用量上限中断，恢复后完成）；F 落实 C0 ec28caa 的文本口径修订。L2 写了内部设计（模块边界与口径，见共享笔记 `T-M2-design.md`），审核了全部 src，并复跑了验收。L2 没有改实现代码。
- 依据：`docs/design/C0-contracts-spec.md` v1.0-rc3（含 ec28caa 对第 11.4 节的修订）；任务书 `docs/tasks/phase0/T-M2-validator.md`。
- 提交：`03b7cfb`（校验器、插件、全部测试）、`400df27`（ec28caa 文本口径）、本报告与 `bench/` 所在提交。

## 1. 交付清单

**实现** `src/aimud/validator/`

| 文件 | 内容 |
|---|---|
| `__init__.py` | 惰性导出 `validate`、`issues_from_validation_error`、`load_and_validate`、`InvestigationPlugin` |
| `static.py` | 核心 V3：`static_checks(sc, scale)`，18 个码（插件码除外） |
| `search.py` | V4 BFS（只用 `menu` / `successors` / `select_variant` / `active_overlays`）；在线累计文本使用、途径有效性、故障、死代码所需信息；边的耗时、征兆、超时标志存在与 `edges` 平行的 `edge_info` 中 |
| `properties.py` | `dist_true` / `dist_safe`、`reach_scenes` / `reach_events`、`safe_win`、`doomed`、注定转移分类（含合成状态）、`maxturns`、`luck_dependency`、`safe_min_turns`、`timeout_silent_turns`。DP 一律按 `step` 降序 |
| `metrics.py` | 7 个 M2 指标与阈值判定 |
| `core.py` | `validate`、`issues_from_validation_error`、`load_and_validate`（也接受 `FrozenScenario`，哈希不符报 LOAD 层 `E_HASH_MISMATCH`） |
| `__main__.py` | CLI：`python -m aimud.validator <scenario.json> [--scale] [--metrics] [--json]`；有 error 时退出码为 1 |
| `plugins/investigation.py` | `InvestigationPlugin(scale)`：`static_checks`、`graph_checks`、`informed_choice`。只依赖 `aimud.contracts` |

**测试** `tests/validator/`：共 390 个用例。

| 文件 | 用例数 | 覆盖 |
|---|---|---|
| `test_static.py` | 152 | 核心 V3 每个码的正反例，多子条件逐条；坏输入不抛异常；F1 零误报 |
| `test_plugin_investigation.py` | 89 | 插件 static（逐子条件）、graph（手构 Analysis，含 indep 的全部情形）、informed_choice |
| `test_properties.py` | 26 | 验收 3：8 个手构小剧本上的手算比对 |
| `test_analysis.py` | 16 | 验收 4：在 F1 上与独立重放比对；文本使用、途径 |
| `test_text_usage.py` | 3 | ec28caa：可重复授予知识的行为、带变体的纯展示行为、事件文本 |
| `test_core.py` | 31 | 验收 5：确定性；预算；加载；CLI |
| `mutations/test_mutations.py` | 73 | 验收 2：68 个变异算子与覆盖表（`mutations/coverage.md`，自动生成，`UPDATE_COVERAGE=1` 重写） |

**性能实测** `bench/`：`run_validate.py`（计时；tracemalloc 与 RSS 两种内存口径）、`scale_up.py`（确定性放大生成器）、批量脚本、`results/*.json`（原始数据）、`generated/`（放大剧本）、`results.md`。

`fixtures/micro` 没有改动：F1 原样合规。

## 2. 验收标准逐条结果

| # | 标准 | 结果 |
|---|---|---|
| 1 | F1 + micro scale / metrics 无 error | 通过：0 error、0 warning |
| 2 | 覆盖表无遗漏，变异全部被杀死；F1 无误报 | 通过：目标码 47 个（V3 25、V4 15、M2 指标 7），全部被杀死；F1 原样 0 issue |
| 3 | 手构小图上的判定算法比对 | 通过：每项 ≥2 个用例，S8 为"结局在第 4 步提前触发"的对照用例 |
| 4 | Analysis 与独立重放一致 | 通过：`states`、`edges`、`menus` 全量比对；`reach_*` 每 600 个状态抽 1 个，用暴力 BFS 核对 |
| 5 | 确定性 | 通过：F1 两次 validate 的 Report JSON 逐字节相同；小剧本在 `PYTHONHASHSEED` 取 1、2、12345 时也逐字节相同 |
| 6 | F1 ≤ 10 s；results.md 有 F1 与放大数据 | 通过：F1 为 5.6 s |
| 7 | pytest / ruff / mypy | 通过，输出见下 |

**标准 1**：

```
uv run python -m aimud.validator fixtures/micro/scenario.json --scale fixtures/micro/scale.json --metrics fixtures/micro/metrics.json
问题：0 个 error，0 个 warning
state_count = 41158   transition_count = 83563   fault_branch_count = 0   synthetic_state_count = 17188
meaningful_ratio = 0.571  display_ratio = 0.045  clock_pressure = 0.375  luck_dependency = 0
cost_dilemmas = 2  safe_min_turns = 3  timeout_silent_turns = 0
结果：通过
```

`transition_count` 只计非展示分支，所以是 83,563。M1 报告中的 87,466 含纯展示自环。

**标准 7**：L2 复跑的命令输出摘要。

```
uv run pytest tests/validator -q                       → 390 passed（其中 mutations 73 个约 97 s）
uv run ruff check src/aimud/validator tests/validator bench → All checks passed!
uv run ruff format --check（同上）                      → already formatted
uv run mypy --strict src/aimud/validator               → Success: no issues found in 9 source files
```

**变异覆盖要点**（详见 `tests/validator/mutations/coverage.md`）：

- 每个算子都断言三点：变异后仍能通过 Pydantic；报出预期码；除事先声明的连带码外，不多报任何 V3 / V4 码。
- `timeout_silent_turns` 用真实变异把值推到 2（把 `examine_stairs` 与 `descend` 的耗时都改为 2），不是靠负阈值硬触发。
- `E_STATE_BUDGET`、`E_DIM_LIMIT` 通过调小 scale 触发；另外 6 个指标码在 F1 原样上用收紧的阈值触发。

## 3. 性能与内存（详见 `bench/results.md`）

环境：Windows 10 本机（Ryzen 7 4800H，16 GB），CPython 3.12，单进程。

| 剧本 | 状态 | 转移 | 合成状态 | 总耗时 | 峰值内存 | Analysis 内存 |
|---|---|---|---|---|---|---|
| F1 | 41,158 | 83,563 | 17,188 | 5.6 s | tracemalloc 84 MB / RSS 123 MB | tracemalloc 65 MB / RSS 82 MB |
| 《沉钟镇》（`f40ab2a85041`，SMALL） | 728,004 | 2,749,438 | 0 | 109.8 s（搜索 90.5、性质 19.1） | RSS 2,227 MB | RSS 约 1,968 MB（约 2.8 KB/状态） |

- 《沉钟镇》用 SMALL_SCALE + SMALL_METRICS：0 error、0 warning。M2 指标：meaningful_ratio 0.645、display_ratio 0.046、clock_pressure 0.542、luck_dependency 1、cost_dilemmas 4、safe_min_turns 21、timeout_silent_turns 2。
- 《沉钟镇》太大，tracemalloc 跑不完 10 分钟上限，只有 RSS 口径。在 F1 上交叉验证，RSS 口径比 tracemalloc 高约 25%。

**放大实验**（相对 F1 的状态倍数）：

| 维度 | 状态（倍数） | 耗时 |
|---|---|---|
| 场景 ×2（6 场景、35 行为） | 234,086（5.7×） | 38 s |
| 场景 ×4（10 场景、61 行为） | 947,329（23×，预算提到 5M） | 184 s |
| 可逆 flag +2 / +4 / +8 对 | 2.3× / 5.1× / 21× | 19 / 60 / 450 s |
| ticks ×2（8 格） | 533,236（13×） | 44 s |
| ticks ×3（12 格） | 1,115,156（27×，预算提到 5M） | 90 s |
| 场景 ×2 且 ticks ×2 | 超过 5,000,000 | 410 s 时中止，RSS 峰值 9.6 GB |

- 每个维度都是超线性增长。
- 每状态耗时约 75–250 µs（计入合成状态）；每状态的 Analysis 内存约 1.5–2.8 KB。
- 在含合成状态的变体里，`properties.doom`（注定分类的合成状态搜索）占总耗时的 54–80%。《沉钟镇》和 ticks 变体没有合成状态，主要耗时在搜索。

## 4. 对 `ScaleConfig.small` 的意见

1. **`state_budget = 1,000,000` 偏松，建议降到约 300,000，或保留 1M 作硬上限但把设计目标定在 ≤ 300k。**
   - 实测 1M 状态约需 150 s 和 2.5–3 GB 内存（单进程）。
   - Phase 1 的修复循环每改一次都要重跑全量校验，2–3 分钟一轮不可接受。
   - 《沉钟镇》（72.8 万）已接近上限：110 s、2.2 GB。
   - 合成状态也计入预算（C0 第 12.2 节），flag 多的剧本会更早触顶。
2. **状态数的主要驱动是时间预算与可逆 flag，不是场景数或行为数。**
   - ticks ×2 带来 13×；每多一对可翻转的可逆 flag 约带来 2×。
   - 建议：
     - 新增 `max_reversible_flags`（或把可逆 flag 计入现有 flag 上限）；
     - `max_total_steps` 由 30 收紧到约 24。
   - `scenes (8, 12)` 与 `actions (60, 100)` 本身不是瓶颈。《沉钟镇》10 场景、65 行为、6 格，状态数 72.8 万，主要来自 6 格 × 每格步数与 once 行为的组合。
3. **`max_effectful_once = 12` 可以保留。** 但它与可达性组合后约是 2^k 级的放大，建议 L1 结合 T-F2 的设计实测再定。
4. **`max_knowledge = 25`、`max_tiered_vars = 2` 实测没有压力。**
5. **`redundancy_final = 3`**：F1 只有 2 条途径（micro scale 放宽到 2）。《沉钟镇》在 SMALL（3）下通过，说明手写剧本能做到 3。
6. **工程侧可以把同一预算下的耗时再降不少**（见第 6 节），但不改变数量级。

## 5. 契约问题（请 L1 裁定）

都没有阻塞交付。每项都先按"暂行方案"落地，改动局部。

1. **插件拿不到 `ScaleConfig`（C0 第 8.10 节）。**
   - `E_CP_COUNT`（`min_choice_points`）与 `E_REDUNDANCY*`（`redundancy_key/final`）的阈值都来自 ScaleConfig，但 `static_checks(sc)` 与 `graph_checks(sc, idx, analysis)` 的签名里没有它。
   - **暂行方案**：构造参数 `InvestigationPlugin(scale)`。`load_and_validate` 与 CLI 按 `meta.archetype` 用同一个 scale 构造插件。
   - 风险：调用方可能传入与 `validate(scale=...)` 不一致的插件。
   - **建议**：二选一——给两个方法加 `scale` 参数，或在 C0 写明"插件以构造参数接收 scale"。
2. **未被选中的文本变体在 `text_usage` 中没有条目**（第 11.4 节没规定）。M12a 应据"缺席"判死变体。确认后建议写进 C0。
3. **含故障分支的行为**（第 12.2 节没定义）：
   - `safe_win` / `safe_min_turns`：不算"全部分支后继都在集合中"；
   - `luck_dependency`：故障叶子取 ∞；
   - `maxturns` / `dist`：忽略故障分支。
   - 这些情形都伴随 `E_FAULT_REACHABLE` error，不影响合格剧本。
4. **`timeout_silent_turns` 是否计入征兆转移本身**：实现为不计，即只数征兆之前的无征兆转移（含进入终止的那条无征兆转移）。阈值待 Phase 2 定，影响小。
5. **抉择点的决策状态不可达时**：`E_CP_UNINFERABLE` 与（mid 的）`E_CP_MID_NO_EFFECT` 按字面"不存在"会同时报出。
6. **`E_CP_GATED` 变相门控的"写入者"包含候选行为自身**，因为候选写 `consume_flag`，按字面执行。现有剧本都不受影响。
7. **核心 V3 的若干字面解读**（不影响 F1、《沉钟镇》）：
   - `E_INTERRUPT_NO_EXIT`：理解为"存在一个"每个结果都以 `exit_interrupt` 结尾的恒可用行为。
   - `E_FACT_CONFLICT`：同键同值的重复事实不算冲突。
   - `E_DIM_LIMIT`：`actions` 含纯展示行为、`scenes` 含打断场景；`max_effectful_once` 只数行为。
   - 时钟为空时，`E_CLOCK_END_UNBOUND` 与 `E_CLOCK_KEYS` 同时报。
   - 某场景的叠加段落（含全局 ID 的）可以引用该场景的局部变量。
   - 原型数据内部的引用缺失由插件报 `E_REF_MISSING`。
8. **C0 ec28caa 已落实**（第 11.4 节）：
   - 非展示行为的结果文本、事件文本：`min_knowledge` 取选中该变体的转移 / 执行的"效果后知识"交集；
   - 纯展示行为的结果文本：按每个"该行为在菜单中且可选"的非终止状态单独统计。
   - 两条各有测试（`test_text_usage.py`），`test_analysis.py` 的独立重放也已按新口径更新。

## 6. 已知局限与建议

- **合成状态搜索是放大剧本的主要瓶颈**（占 54–80%）。
  - 现实现是带早停的 DFS：判定为"非注定"的那次搜索只记住了根结点，路径上的中间结点没有记，因此不同的还原状态 r 会重复探索。
  - 改成后序记忆化（每个合成结点都记结论）可以去掉重复探索，预计这部分快数倍。
  - 不影响 F1 验收，留作后续优化。
- **搜索本身**（约 120 µs/状态）主要花在 `successors` 与菜单文本统计上。可以考虑：
  - 按幕或按 step 层并行；
  - 只把文本使用统计留给需要它的 M12a 阶段。
- **内存**：
  - Analysis 约 1.5–2.8 KB/状态，《沉钟镇》约 2 GB；
  - `states`（完整 State）与 `menus` 占大头；`menus` 已共享相同内容的列表；
  - 若 L1 按第 11.4 节决定精简字段，首选去掉 `states` 中可由 key 还原的部分，或改为按需重放。
- **`validate` 多了一个关键字参数**：可选的 `timings` 字典，只供基准脚本收集阶段耗时，不进入报告，不影响确定性。
- **全仓测试**：本报告只复跑了 `tests/validator`。目录中有其他会话进行中的 `src/aimud/sim/`、`tests/sim/`，未纳入。

## 7. 第二轮：落实 C0 5832e4d 的裁定（契约包 fb2d86a）

| # | 裁定 | 落实 |
|---|---|---|
| 1 | `ScaleConfig` 新增必填字段 `max_reversible_flags` | 测试辅助 `vstatic_helpers.SCALE`、`vcore_helpers.PERMISSIVE_SCALE` 补上该字段；`bench/scale_up.py` 与 `bench/generated/*.scale.json` 补宽松值，没有重跑基准；`bench/results/_small_scale.json` 用新的 `SMALL_SCALE` 重新生成 |
| 2 | `E_DIM_LIMIT` 增加可逆 flag 上限 | `static.py` 新增维度 `reversible_flags`：只数 `reversible == True` 的 flag（含局部），只查上限。补正反例；新增变异算子 `dim_reversible_flags`；`coverage.md` 已重新生成 |
| 3 | 插件以构造参数接收 scale，暴露只读属性 `scale` | `InvestigationPlugin.scale` 为只读 property。`validate` 开头检查 `plugin.scale == scale`，不一致或缺少该属性时抛 `ValueError`。补了一致、不一致、缺属性、只读四个测试 |
| 4 | `E_CP_GATED` 变相门控排除本抉择点的候选行为 | 只排除本 cp 的候选。补了三个测试：本 cp 候选写变量并授予知识，不报；其他 cp 的候选这样做，仍报；非候选写入者，仍报 |
| 5 | 其余裁定（缺席即死变体、故障分支口径、`timeout_silent_turns`、两码同报、V3 字面解读） | 维持现有实现，未改动 |

**验收**（L2 复跑）：

```
uv run pytest -q                                → 1162 passed in 158s（全仓库，含变异测试）
uv run ruff check src tests bench               → All checks passed!
uv run ruff format --check src tests bench      → already formatted
uv run mypy --strict src/aimud/validator        → Success: no issues found in 9 source files
F1（micro scale / metrics）                      → 0 error，0 warning
《沉钟镇》（SMALL_SCALE：max_total_steps 24、max_reversible_flags 4） → 0 error，0 warning；728,004 状态，约 109 s
```

按 L1 安排，性能优化（合成状态后序记忆化等）留到 Phase 1 准备阶段。
