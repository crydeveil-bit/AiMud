# 任务书：T2-M1 解释器 2.0（分幕、离幕投影与参照开关）

- **目标**：升级 `src/aimud/interpreter/` 支持契约 2.0 的 `RunnableScenario`、多开局 `initial_state`、单步首个终止效果、第 7.5 步换幕投影、入口偏移、显示字段、单步分支上限 `branch_limit` 以及分幕对照测试用的参照语义开关 `_projection`。
- **范围（只允许改动）**：
  - `src/aimud/interpreter/**`
  - `tests/interpreter/**`
- **输入 / 输出契约**：
  - `docs/design/C0-v2-meta-and-acts.md` 第 3.3、3.5、4.1–4.4、5.2、6.1、10 节
  - `docs/design/C0-v2-acceptance-backlog.md` 条目 **A3(C5 单步分支 / C6)、C3**
- **依赖**：T2-C0。
- **禁区**：
  - 不得修改 `src/aimud/contracts/**`；不得读取 `truth`、`archetype_data`、`narration_seed`、`spoiler_terms`（必须仅依赖 `RunnableScenario`）。
  - 不在模块级结构中持有 `Scenario` / `PlayScenario` 的强引用（C6）。

## 1. 核心规格清单

1. **统一 `RunnableScenario` 签名**（C0-v2 §4.4）：
   - `initial_state(sc, idx, ctx=None)`、`menu`、`step`、`successors(..., branch_limit=None)`、`eval_condition`、`select_variant`、`active_overlays`、`render_opening`、`render_turn`、`resolve_text` 全部接受 `RunnableScenario`（同时兼容 `Scenario` 与 `PlayScenario`）。
2. **多开局与 `edge_prev` 初始化**（C0-v2 §4.2–4.3）：
   - `initial_state(sc, idx, ctx)`：`ctx.hooks` 中每个钩子的 `grants_item` 设为 1；有 `entry_binding` 时设档位；`edge_prev` 全部为 `False`（不做预扫）；`seen_knowledge = 0`、`export_bank` 全 0、`hook_spent = 0`。
3. **显示字段与 `Oracle` 询问填充**（C0-v2 §4.1、§5.2）：
   - `grant_knowledge(k)` 同时置位 `knowledge` 与 `seen_knowledge`。
   - `take_item` 使钩子物品数量减至 0 时置位 `hook_spent`。
   - 构造 `CostQuery` / `DispositionQuery` 时由解释器填入 `cost_class`、`disp_class`、`beneficial`、`saturated`。
   - 每步结束（含故障步）恰调用一次 `oracle.applied()` 并写入 `StepLog.modifiers_applied`，确保修正记录不泄漏到下一步。
4. **`step` 首个终止效果与第 7.5 步换幕投影**（C0-v2 §4.2、§3.5；验收 C3）：
   - 空间故障检查（先完整检查再改状态）：`move_to` / `enter_interrupt` 目标不属于 `cur_act(s)` → `F_ACT_SCOPE`（向更早幕回退仍报 `F_ACT_BACKWARD`）；`advance_act` 目标幕 `order != cur_act(s).order + 1` 或 `entry not in target.entry_scenes` → `F_ACT_ADVANCE`。
   - 第 4 步遇到 `advance_act`：记 `pending_advance`、`step += time_cost`、跳过第 5–7 步、`ticks_crossed = []`，进入第 7.5 步。
   - 第 6 步读当前幕幕钟；第 7 步 `scan` 仅扫描 `owner_act(e) == cur_act(s)` 的条件事件；任一事件执行到 `end_scenario` 或 `advance_act` 立即丢弃队列剩余事件。
   - **第 7.5 步换幕提交**：
     - 计算 `rem = max(0, total_steps(旧幕) - s.step)` 与入口 `offset`（按 §3.3 规则）。
     - 当 `_projection=True`（默认）时：只保留 `in(新幕)` 的知识位（`seen_knowledge` 不变）；不在 `in(新幕)` 中且数量 > 0 的可带出物转存 `export_bank` 后置 0；其余不在 `in(新幕)` 的非档位变量重置为 `initial`；`tiers` 保留；`used`、`fired`、`edge_prev` 清零。
     - 当 `_projection=False`（仅测试用参照语义，§10）时：仅切换 `scene = entry`、`return_scene = None`、`step = offset`、`visited += {entry}` 并清零 `edge_prev`；不重置其他变量，不转存 `export_bank`。
   - **`StepLog` 新字段**（验收 C3）：`act_advanced`、`terminated_by`、`knowledge_after_action` 与各事件快照一律取投影前掩码、`knowledge_granted`（本步首次授予且此前不在 `seen_knowledge` 的去重有序列表）、`action_granted`、`action_changed`（在投影前比较五类变量，排除事件改动与纯投影损失）。
5. **换幕渲染与纯展示引理**（C0-v2 §4.2、§7.3）：
   - 换幕回合 `entered_new_scene = True`，按“进入新场景”渲染入口场景文本与叠加段落。
   - 满足入口无待触发事件时，纯展示行为在多开局与换幕入口上保持 `logical_key` 不变。
6. **单步分支上限 `branch_limit`**（C0-v2 §6.1；验收 A3-C5）：
   - `successors(..., branch_limit=...)` 枚举询问树叶子（含故障叶、相同后继叶、无询问时的唯一叶）；枚举到第 `branch_limit + 1` 个叶子时立即抛 `BranchLimitExceeded`（含超限时的 trace 前缀）；恰好等于上限时正常返回。

## 2. 验收标准
1. 验收清单 **C3** 全部测试：主动终止 `ticks_crossed == []`、事件终止记已收集格与实际执行前缀；入口偏移金样（阈值 `[5, 2]`、偏移 `[0, 1, 2]`、每格 3 步，剩 6/5/4/2/1/0 → 偏移 0/0/1/1/2/2）；`action_changed` 排除纯投影损失与事件改动；`knowledge_granted` 与 `action_granted` 精确区分。
2. 换幕投影测试：接口变量保留、非接口变量重置、可带出物转存 `export_bank`、`used`/`fired`/`edge_prev` 清零、`_projection=False` 参照语义行为正确；`F_ACT_ADVANCE`、`F_ACT_SCOPE`、`F_ACT_BACKWARD` 全覆盖。
3. 纯展示引理测试覆盖多开局（含钩子）与换幕入口。
4. `branch_limit` 精确测试：恰等上限通过、多 1 立即抛 `BranchLimitExceeded` 且附 trace 前缀。
5. C6 内存回收测试同时覆盖 `Scenario` 与 `PlayScenario`：释放索引与剧本并 `gc.collect()` 后存活数为 0。
6. `uv run pytest tests/contracts tests/interpreter`、`ruff check`、`ruff format --check`、`mypy --strict src/aimud/interpreter` 全部通过。

## 3. 交付物
代码 + 单元测试 + 简短说明。
