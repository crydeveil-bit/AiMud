# T-M1 完成报告：解释器（M1）

- L2：T-M1 子会话（Opus）。编码由 3 个 Sonnet 子代理完成：A 写实现与冒烟测试；B 写逐条语义测试（中途因用量上限中断，恢复后完成）；C 写性质测试与基准脚本。L2 审核了全部实现代码，并抽查了关键测试。L2 只改了一行实现：check 的答案统一规范为 `Outcome` 成员（第 4.4 节）。
- 依据：`docs/design/C0-contracts-spec.md` v1.0-rc3 第 5–11 节；任务书 `docs/tasks/phase0/T-M1-interpreter.md`。

## 1. 交付清单

**实现** `src/aimud/interpreter/`
| 文件 | 内容 |
|---|---|
| `__init__.py` | 导出 C0 第 11 节的 10 个函数 |
| `_compiled.py` | `CompiledScenario`：把条件编译为闭包，把行为、事件、效果、tag、文本变体预编译为 NamedTuple 和整数下标；模块级缓存 |
| `_core.py` | `initial_state`、`menu`、`eval_condition`、`step`（逐步注释 C0 11.1 编号）、`successors`（穷举预言机，复用 `step`） |
| `_text.py` | `select_variant`、`active_overlays`、`render_opening`、`render_turn`、`resolve_text` |

**测试** `tests/interpreter/`：共 130 个用例。
| 文件 | 用例数 | 覆盖 |
|---|---|---|
| `interp_helpers.py` | — | 剧本 dict 构造器、`ScriptedOracle`（按键或队列作答，可返回非法值，记录收到的 Query） |
| `test_interp_effects.py` | 48 | 标准 1：C0 第 6 节全部效果原语与 10 个故障码 |
| `test_interp_step.py` | 37 | 标准 1：`initial_state`；C0 11.1 第 1–8 步 |
| `test_interp_log.py` | 12 | 标准 3：日志字段 |
| `test_interp_text.py` | 13 | 标准 2：文本 |
| `test_interp_menu.py` | 8 | 标准 6：菜单；另用 `inspect.signature` 核对 10 个函数与 `InterpreterModule` 一致 |
| `test_interp_properties.py` | 4 | 标准 4、5：引理、hypothesis 一致性与可复现 |
| `test_interp_smoke.py` | 8 | F1 README 第 3 节的 5 条路径 |
| `bench_interp_successors.py` | — | 标准 7：性能基准（不被 pytest 收集） |

测试只用公共 API，不导入 `aimud.oracle`。

## 2. 验收标准逐条结果

| # | 标准 | 结果 |
|---|---|---|
| 1 | 逐条语义测试 | 通过，见下方明细 |
| 2 | 文本 | 通过（`test_interp_text.py`） |
| 3 | 日志字段 | 通过（`test_interp_log.py`） |
| 4 | C0 9.2 引理 | 通过，见下方明细 |
| 5 | 一致性性质测试 | 通过，见下方明细 |
| 6 | 菜单 | 通过：once 用过后不出现；`enabled_when` 不成立为灰色项；已结束返回空列表；label 按显示时状态选变体 |
| 7 | 性能基准 | 见第 2.1 节 |
| 8 | pytest、ruff、mypy | 通过，命令输出见下方 |

**标准 1 明细**

- **效果原语与故障码**：第 6 节每个效果原语与每个故障码都有测试。故障同时断言 `code`，部分用例另断言 `trace`。
- **第 4 步 `end_scenario`**：
  - `step` 计入 `time_cost`；即使跨格，格事件也不执行；tags 不处理（oracle 未被询问）。
  - `ticks_crossed == []`；StepLog 完整。
- **第 5 步 tags**：
  - 饱和档位仍询问 oracle；后一个 tag 的 `actor.tiers` 是实时值。
  - cost 先于 disposition；截断部分不产生跨档。
  - check、cost、disposition 越界（含 `2`、`-1`、`True`）都报 `F_ORACLE_CONTRACT`。
- **第 6 步时间**：一次跨越多个格。
- **第 7 步事件队列**：
  - 去重先于深度检查，pending 与 executed 两种情形各有用例。
  - 出队时条件不成立则跳过，不记 `fired`、不进 `events_fired`，之后条件再成立仍可触发。
  - on_edge 只在条件由假变真时触发，`edge_prev` 随之更新。
  - 级联超深报 `F_CASCADE_DEPTH`。
  - 跨档事件按产生顺序入队。`MAX_TIER_STEP = 1`，单个 tag 不能一次跨两档，所以升降顺序用同一步内的多个 tag 验证。
  - 事件中触发 `end_scenario` 后，队列中剩余事件不再执行。
- **打断**：
  - `F_NESTED_INTERRUPT` 覆盖四种情形：已在打断中再进入、行为进入后格事件再进入、行为进入后条件事件再进入、同一步先进入、退出、再进入。都断言了修复指引原文。
  - `move_to` 从打断场景离开时清空 `return_scene`。
  - `F_ACT_BACKWARD` 按 `cur_act` 判定，正反两个用例证明取的是返回点所在的幕，而不是打断场景自身的 `act`。

**标准 4 明细**：在 F1 上 BFS 穷举全部 41158 个可达状态。在每个非终止状态上，每个可选的纯展示行为都只有一个分支，trace 为空，且后继的 `logical_key` 与原状态相同。

**标准 5 明细**：hypothesis 设 `max_examples=500, derandomize=True`，每条游走走到终止。逐步断言以下四点：
- `step` 的结果与 `successors` 中 trace 相同的分支完全相等（State 含 `visited` 全字段，以及 StepLog）。
- 每条非展示转移 `s′.step > s.step`。
- 分支 trace 两两不同，并按规范秩呈字典序（Outcome 取 `OUTCOME_ORDER` 下标，整数取数值）；同一前缀下的询问键一致。
- 从重新读入的 Scenario 与新建的索引重放，每步的 `logical_key_bytes` 与 StepLog 的 JSON 逐字节相同。

**标准 8**：L2 复跑的命令输出摘要。

```
uv run pytest tests/interpreter -q                          → 130 passed in 9.24s
uv run pytest -q                                            → 669 passed in 11.40s（全仓）
uv run ruff check src/aimud/interpreter tests/interpreter   → All checks passed!
uv run ruff format --check src/aimud/interpreter tests/interpreter → 13 files already formatted
uv run mypy --strict src/aimud/interpreter                  → Success: no issues found in 4 source files
```

### 2.1 性能基准（F1，Windows 本机，CPython 3.12）

```
uv run python tests/interpreter/bench_interp_successors.py
冷启动（读入 + 建索引 + 首次 compile + 首次 successors）   4.5 ms
可达状态数                                                 41158
边数（状态, 行为）                                          64095
分支数                                                     87466
非展示（状态, 行为）对                                      60192
successors   ≈ 34,000 次/s   ≈ 47,000 分支/s   平均 29 µs/次
step         ≈ 57,000 次/s   平均 17 µs/次（固定 oracle）
```

- 按每个状态约 1.5 次 `successors` 估算，单进程每秒约可展开 2 万个状态。
- F1 的状态数为 4.1 万，远大于其 22 个行为的直觉规模。主要来源是 `step`、`used` 与 `edge_prev` 的组合。供 L1 校准 `state_budget` 时参考。

## 3. 契约问题（请 L1 裁定）

都没有阻塞交付。下面每项先按"当前实现"落地，改动局部，可以撤回。

1. **第 4 步因 `end_scenario` 提前结束时，`StepLog.ticks_crossed` 取什么值（C0 11、11.1）？**
   - C0 规定第 4 步"`step += time_cost`，不收集格事件"，但没说 `ticks_crossed` 该填什么。此时 `step` 已经越过格边界，而第 6 步没有执行。
   - **当前实现**：`[]`，与"不收集格事件、`events_fired` 不含格事件"保持一致。测试 `test_end_scenario_in_action_counts_time_and_skips_rest` 固定了这一行为。
   - **影响**：M2 对注定与征兆的分类会读 `ticks_crossed`。若改为记录 `old+1..new` 的格号（但不执行格事件），只需改 `_core.py` 中一处。
2. **对不可选的行为调用 `successors` 时怎么办（C0 11）？** C0 只说 `step` 抛 `IllegalAction`。
   - **当前实现**：`successors` 直接透传 `IllegalAction`，不产生任何分支。M2 应只对菜单中可选的行为调用它。
3. **`F_ORACLE_CONTRACT` 故障的 `trace` 是否含越界答案？** C0 没有明说。
   - **当前实现**：含，越界答案作为最后一项，便于诊断。故障的 trace 一律是截至故障点的询问序列。

## 4. 解释性选择（供 L1 确认）

1. **缓存方式**（任务书第 1 节二选一）：选**模块级弱引用表**。
   - 表为 `_CACHE: dict[int, CompiledScenario]`，键为 `id(idx)`；用 `weakref.finalize(idx, ...)` 在 idx 被回收时清理。
   - 不用 `WeakKeyDictionary`，因为 `ScenarioIndex` 含 dict 字段，不可哈希。
   - `CompiledScenario` 强引用 `sc`、弱引用 `idx`。命中时校验 `entry.sc is sc and entry.idx_ref() is idx`，否则重建。
   - 条件闭包缓存键为 `id(cond)`，命中时校验对象身份。剧本内的全部条件在构建时预编译；剧本外的条件对象由 `eval_condition` 现编后缓存。
   - `resolve_text` 不带 idx，另用一张按 `id(sc)` 的表，同样做身份校验与 finalize 清理。
   - 闭包只读 `scene / step / knowledge / progress / items / flags / tiers`，所以同时适用于冻结的 `State` 和单步内的可变工作副本 `_Work`。
2. **`enter_interrupt` 计数**：同一步内第二次执行就报 `F_NESTED_INTERRUPT`，不论第一次之后是否已经 `exit_interrupt`。这一口径同时覆盖"已在打断中"的检查。
3. **故障检查的先后**：
   - `move_to` 先查 `F_MOVE_TO_INTERRUPT`，再查 `F_ACT_BACKWARD`。
   - `enter_interrupt` 先查 `F_NOT_INTERRUPT`，再查 `F_NESTED_INTERRUPT`。
4. **oracle 返回值的判定**：
   - check 用 `ans in allowed` 判定，判定后规范为 `Outcome` 成员。因为 `Outcome` 是 StrEnum，返回字符串 `"success"` 也会被接受。
   - cost、disposition 要求 `type(ans) is int`（`bool` 不算），且落在 `0..MAX_TIER_STEP`。
5. **`IllegalAction` 的范围**：行为 ID 不存在、或不属于 `s.scene`，都报 `IllegalAction`。
6. **`resolve_text` 的异常**：slot 不存在抛 `KeyError`，`variant_index` 越界抛 `IndexError`。
7. **`successors` 的穷举顺序**：值域为 check 的 `allowed`（规范顺序）与 cost、disposition 的 `0..MAX_TIER_STEP`。按深度优先回溯，分支自然呈字典序。若同一位置的值域与前缀记录不一致，抛 `RuntimeError`（内部错误，理论上不会发生）。

## 5. 已知局限与建议

- **mypy 的模块级 Protocol 核对不生效**：把模块对象赋给 `InterpreterModule` 的 mypy 结构检查在此不可用。改为在测试中用 `inspect.signature` 核对参数名。
- **性能**：
  - 每次 `step` 都会新建 `ActorState` 与 Query 对象，`_action_changed` 会把 tuple 转成 list 再比较。若 M2 实测成为瓶颈，可以再优化这两处，例如复用 actor tuple、直接比较 tuple。
  - `successors` 对 k 个分支会完整执行 k 次 `step`，共同前缀没有复用。这是"唯一语义"的代价，目前每个分支约 21 µs。
- **测试缺口**：F1 上不存在可达故障，所以性质测试里"`step` 故障与分支故障一致"的那条断言没有被实际触发。故障的一致性由 `test_interp_effects.py` 中的定向用例覆盖。
