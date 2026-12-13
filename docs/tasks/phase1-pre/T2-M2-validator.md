# 任务书：T2-M2 校验器 2.0、调查插件 2.0 与 `Analysis` 内存重构

- **目标**：升级 `src/aimud/validator/`（含调查插件 `plugins/investigation.py`），实现契约 2.0 的目录见证、分幕 V3/V4 规则、多开局并集搜索与预算、安全终点与跨幕注定分类、菜单保底、终局/跨幕抉择后果、`Analysis` 压缩只读布局重构及文本取样/词表校验工具。
- **范围（只允许改动）**：
  - `src/aimud/validator/**`
  - `tests/validator/**`
- **输入 / 输出契约**：
  - `docs/design/C0-v2-meta-and-acts.md` 第 3、6、7、11 节
  - `docs/design/C0-v2-acceptance-backlog.md` 条目 **A3(C5/F13)、B1(V3 目录见证)、C1(Analysis 只读与故障叶)、C2、C4、D1、G**
- **依赖**：T2-C0、T2-M1。
- **禁区**：
  - 不得修改 `src/aimud/contracts/**` 或 `src/aimud/interpreter/**`。
  - 不得对超出状态/边数/单步分支预算的剧本静默截断后继续。

## 1. 核心规格清单

### 1.1 目录校验与 V3 静态新规（C0-v2 §3、§6.1–6.2；验收 B1、C2）
- `validate(sc, scale, metrics, plugin, catalog=None)`（含钩子或 `exportable` 时必须提供冻结目录，否则 V3 `E_CATALOG_REQUIRED`）。
- 唯一见证谓词 `eligible(h, item) = (h.requires_tag in item.tags) and (item.price is not None)`，`witness(h)` 取目录声明顺序首个 eligible 道具；无见证报 V3 `E_HOOK_NO_WITNESS`；`exportable` 引用目录中不存在的 CI 报 V3 `E_REF_MISSING` / `E_CATALOG_DEF`。
- 完整实现新增 V3 检查：
  - `E_ACT_SCOPE`（§3.6 全部 6 条：引用、接口、打断场景归属幕、多幕 `tier_cross` 限制、抉择点 `infer_closure ⊆ vis(k)`、结论约束）；
  - `E_ACT_ADVANCE`（§3.5）；
  - `E_ENDING_META`、`E_HOOK_DEF`、`E_CODEX_DEF`、`E_STRUCTURE`（含第 0 幕 `entry_scenes`/`entry_offset`、`key_knowledge` 非空）；
  - `E_CLOCK_KEYS`（全剧 tick 事件在所有幕钟并表中恰好出现一次）、`E_CLOCK_END_UNBOUND`（末格去向事件恰好 1 个且排在末位）、`E_TIMEOUT_OMEN_MISSING`（`end_scenario` 需前序征兆，`advance_act` 不要求）；
  - `E_SUMMARY_DEF`（§3.7 摘要知识全部静态约束）；
  - `E_QUERY_LIMIT`（单个 `OutcomeBlock` 或 `Event` 的 `cost_tags + disposition_tags <= 4`，C5）；
  - `E_TIME_COST`（非展示行为 `1 <= time_cost <= total_steps(所属幕)`，F13）；
  - `E_EVENT_AT_INIT`（对**每个合法开局** `s0(c)` 检查第 0 幕条件事件均不成立）；
  - `E_DIM_LIMIT`（按验收 C2 的每幕计数口径：flag 按归属幕、知识按 `vis(k)` 去重、接口去重、有效果 once 不计事件、`entry_binding <= max_entry_bindings`）。

### 1.2 多开局并集搜索、来源传播与三重预算（C0-v2 §6.1–6.2；验收 C4）
- 从 `entry_contexts(sc, catalog)` 全部开局按确定顺序启动搜索，构造并集图 `R∪`；沿边传播开局位集 `src(s)` 至不动点，`R0 = R(c0)`。
- 全序拓扑键 `(order(cur_act(s)), s.step)`，同层按确定发现序（验收 C4）。
- **三重预算**（检测顺序：单步分支 `max_step_branches` → 源幕边数 `edge_budget_per_act` → 目标幕状态数 `state_budget_per_act`）：
  - 每个 `(logical_key, action)` 首次展开时按答案叶计边（含故障叶、相同后继）；
  - 真实图先完整建成；合成状态与边计入所在幕同一预算并单独计数；**合成搜索不短路**（§6.1）；
  - 任一超限立即返回 `(Report, None)`，Issue 附幕、开局、源状态、行为与超限 trace 前缀。
- 每幕真实状态数超过 `act_state_target`（且非 None）时报 `W_ACT_STATES`（恰等不警告）。
- `E_EVENT_AT_ENTRY`（换幕后状态上新幕条件事件不得立即成立）；`W_HOOK_EXCLUSIVE`（三栏集合差：菜单可见、可选、实际执行 + 事件，验收 C4）。

### 1.3 性质算法、摘要交付与菜单保底（C0-v2 §3.7、§6.2–6.3、§6.5）
- **安全终点**（§2.3）：统一使用 `SAFE_OUTCOMES` 判定 `safe_win`、`dist_safe`、`NonDoomed`；唯一确定出口是 `hidden + dead` 的剧本必须报 `E_NO_SAFE_ENDING`。
- **真结局可达**：对每个合法开局 `c` 检查 `c` 可达某个 `true_end`（只在开局检查）。
- **距离**：`dist_true`、`dist_safe`、`dist_act_true`（按 §6.3 四步优先序递推）不可达一律为 `None`。
- **注定转移分类**（§6.3）：未换幕按 `terminated_by` 判末格去向事件；换幕只在实际换幕边目标上建立 `(ctx, 新幕, 入口场景, drop_step(key))` 索引并**逐开局 `ctx` 分别判定**（不同开局不得互借早到证据）。
- **`clock_pressure`**（§6.3）：按倒序 DP 计算最优真结局路线上最忙一幕的占用率（有理数分子/分母，阈值比较用整数交叉相乘）。
- **摘要交付后置条件**（§3.7）：对每条非故障转移检查投影前终态 `t`，若持有某本幕摘要全部 `summary_of` 但未持有该摘要，报 V4 `E_SUMMARY_UNDELIVERED`。
- **菜单保底**（§6.3 + L1-a 审签补充，函数 `check_menu_plan(sc, idx, analysis) -> list[Issue]`）：
  - 首轮按开场显示内容（开场渲染文本与菜单文字/可选性）分组；
  - 每轮选组内共同可选的非展示菜单位置（所有答案叶无故障且后继均在 `safe_win`），取最坏 `safe_min_turns` 最小者（平局最前）；
  - 沿选定位置推进，移去安全终点，按本回合渲染文本与新菜单在组内细分（不跨组合并）；任一组无共同位置即报 `E_NO_MENU_PLAN`（layer `RELEASE`）。
- **调查插件 2.0**（§3.8、§6.5）：
  - `E_CP_GATED` 双向展开 `proof_closure`；
  - 终局题 `E_CP_FINAL_NO_EFFECT`（存在 `R0` 可推理状态使正确候选 `dist_true` 有值、全部错误候选所有非故障后继 `dist_true` 为 `None`）；
  - 真结局路径 `E_CP_FINAL_BYPASS`（跳过全部 final 正确候选边，从全部合法开局搜索不得到达 `true_end`）；
  - 中档跨幕题 `E_CP_CROSS_ACT`（`requires_cross_act_cp == True` 时，至少一个 mid 在同一 `R0` 可推理状态下，正确候选与某错误候选能到达的后幕非终止且非 doomed 场景集合均非空且不同）；
  - 冗余度仅统计 `R0` 转移，且摘要知识改为检查其 `summary_of` 各材料。

### 1.4 `Analysis` 内存布局重构与测试导出（C0-v2 §6.4；验收 C1、G）
- 先实现满足 `Analysis` 只读 Protocol 的版本并通过参照校验，再压缩内部布局（整型状态 ID、压缩边/菜单/可达位集、避免每状态分配多个 Python 集合，目标每状态 < 0.5 KB）；终止状态菜单与边为空序列，外部不可原地修改，故障叶对外可见。
- 提供仅测试用的 `export_proof_details(analysis) -> ProofDetails`，供 `T2-ACTS` 对照测试比对 `safe_win`、`doomed`、注定转移分类、`luck`、`maxturns`。

### 1.5 文本取样时刻与词表/字数校验（C0-v2 §7；验收 D1）
- 在 `validator/text_checks.py`（供后续 M12a 复用）实现：
  - 按 §7.2 去空白码点口径检查全部文本位字数上限（`E_TEXT_LENGTH`）；
  - 按 §7.1 许可表与验收 D1 取样时刻（结果/事件变体选于效果前、剧透词查于投影前效果后）检查 `E_SPOILER_TERM`（原码点连续子串、禁空词、多事实全获准）与死变体 `E_TEXT_DEAD_VARIANT`、候选长度 `10 * max <= 13 * min`（`E_CP_ASYMMETRIC`）。

## 2. 验收标准
1. 全部新增 V3/V4/RELEASE/TEXT 错误码均有正反例测试（含变异算子更新）：`hidden + dead` 唯一出口报 `E_NO_SAFE_ENDING`；跨幕注定两开局不互借早到证据；菜单保底覆盖纯文本区分通过与不可区分报 `E_NO_MENU_PLAN`；终局绕过报 `E_CP_FINAL_BYPASS`；摘要同一步换幕未交付报 `E_SUMMARY_UNDELIVERED`；单步 257 叶超预算在 V4 立即拒绝。
2. 验收清单 **B1、C1、C2、C4、D1** 中所有边界用例通过（含目录首个同标签道具停发时见证取第二件）。
3. `uv run pytest tests/contracts tests/interpreter tests/validator`、`ruff check`、`ruff format --check`、`mypy --strict src/aimud/validator` 全部通过。

## 3. 交付物
代码 + 单元测试 + 变异测试更新 + 简短说明。
