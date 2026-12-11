# C0 契约规格（v1.0-rc）独立审核报告

> 审核范围：`CLAUDE.md`、`docs/design/L1-scenario-compiler.md`（v0.4）、`docs/design/C0-contracts-spec.md`（v1.0-rc）。未查阅任何含 `review` 的历史文件。

## 总体结论

C0 v1.0-rc 整体架构清晰，状态转移的确定性顺序、事件队列的去重与出队重判机制，以及“运气令牌”博弈 DP 的核心设计都较为扎实。但在**跨模块契约闭环**与**局部语义细节**上仍存在 **4 处阻断级缺陷**（`Analysis` 无法支撑调查插件图校验、`StepLog` 缺少中间态观测、第 4 步 `end_scenario` 破坏按 `step` 降序 DP 的拓扑序前提、`ready(cp)` 条件会导致原地盲猜）以及 **7 处重要问题**（包括 `Event.text` 防剧透漏并本事件新授知识、`RunRecord` 无法独立支撑模拟指标计算、还原 `step` 对合成态故障与超时致死态的误处理、超时征兆规则被意外弱化、不可重访起始场景必触发死变体、V1/V2 分层与错误码冲突，以及纯 Python 下百万状态的内存与哈希开销）。这些问题会直接导致实现卡壳、双实现分歧或健康剧本被校验器误杀。建议 L1 对文末 4 个决策点拍板并修订 C0 后，再启动 Phase 0 编码。

---

## 问题清单

### K1
- **编号**：K1
- **严重度**：阻断
- **位置**：C0 第 8.9 节、第 8.10 节、第 11.4 节
- **问题**：`ArchetypePlugin.graph_checks(sc, analysis)` 的输入 `Analysis` 缺少状态转移图与可达状态信息，按当前契约无法实现 `E_CP_MID_NO_EFFECT` 且难以实现 `E_CP_UNINFERABLE`；同时 `E_CP_MID_NO_EFFECT` 的量词与聚合口径存在歧义。
- **为什么是问题**：
  1. 第 11.4 节定义的 `Analysis` 仅包含 `state_count`、`dist_true`、`dist_safe`、`safe_win`、`doomed`、`text_usage`、`path_usage`，**不含任何转移边集**，也不提供 `LogicalKey -> State` 的状态视图或每个可达状态的可选行为表。
  2. 设计文档第 7 节规定 M6（调查插件）仅依赖 C0（不依赖 M1 解释器）。因此 `graph_checks` 既无法调用 `menu()` 来判定某个抉择点在可达状态中是否可选（`E_CP_UNINFERABLE`），更不可能在没有边集的情况下计算“选候选 `a` 与选候选 `b` 后可达场景/事件集合是否不同”（`E_CP_MID_NO_EFFECT`）。
  3. `E_CP_MID_NO_EFFECT` 的措辞存在两种合理实现分歧：
     - **实现 A**：存在**某个** `cp` 可选的可达状态 `s`，使得从 `a` 在 `s` 下的全部后继出发可达的场景（或事件）并集，与 `b` 在 `s` 下的对应并集不同；
     - **实现 B**：把全图中所有执行 `a` 的后继合并取可达场景/事件并集，再与 `b` 对应的全图并集比较。
     若某段前期路线恰好覆盖了另一侧场景，实现 A 判通过，实现 B 判失败。
- **修改建议**：
  1. 在 `analysis.py` 中为 `Analysis` 增加只读图摘要（`GraphSummary`），至少包含：
     - 每个可达状态的只读摘要（`scene`、`knowledge`、可选行为列表，或直接提供 `states: Mapping[LogicalKey, State]`）；
     - 去重后的转移边 `edges: Mapping[LogicalKey, list[tuple[ActionId, LogicalKey]]]`；
     - 以及由 M2 在 DAG 上一遍倒序 DP 算好的 `reachable_scenes: Mapping[LogicalKey, frozenset[SceneId]]` 与 `reachable_events: Mapping[LogicalKey, frozenset[EventId]]`。
  2. 明确 `E_CP_MID_NO_EFFECT` 条文：
     > “`stage == mid`：存在某个可达状态 `s`（`cp` 在 `s` 中可见且可选）以及 `cp` 的两个不同候选 `a, b`，使得从 `a` 在 `s` 下的全部后继状态出发可达的场景集合（或可触发的事件集合）的并集，与 `b` 在 `s` 下对应的并集不同。”

---

### K2
- **编号**：K2
- **严重度**：阻断
- **位置**：C0 第 7 节、第 11 节、第 11.4 节、第 13.2 节
- **问题**：`StepResult` / `StepLog` 未暴露“第 5 步结束时的资源变更标记”与“各事件执行前的 `knowledge`”，M2 无法在不违背“唯一语义（绝不各写一套）”原则的前提下计算 `meaningful_ratio` 与事件文本的 `TextUsage.min_knowledge`。
- **为什么是问题**：
  1. `CLAUDE.md` 原则 7 明确规定校验器只能通过 `step` / `successors` 推进状态，不得重写单步执行逻辑。
  2. `meaningful_ratio`（第 13.2 节）要求比较**第 5 步结束时**与执行前的 `knowledge / items / progress / flags / tiers` 是否有差异，不计第 6–7 步。反例：某行为本身无效果，但第 7 步时钟格事件授予知识 `K1`；或某行为将 `FL_a` 设为 `true`，而第 7 步事件又将其改回 `false`。仅凭 `step` 前后的 `State` 和现有 `StepLog`，M2 无法判断第 5 步结束时是否发生过资源变更。
  3. 同一回合内，动作本身授予 `K1`，随后事件 `EV_1`（执行前知识 `{K1}`）授予 `K2`，随后事件 `EV_2`（执行前知识 `{K1, K2}`）授予 `K3`。`StepResult` 只返回步前 `{}` 与步末 `{K1, K2, K3}`，M2 无法拿到 `EV_1`、`EV_2` 各自的执行前知识集，也就无法按第 7 节与第 11.4 节口径计算事件文本的 `min_knowledge`。
- **修改建议**：在 `StepLog` 中新增两个只读观测字段：
  ```text
  action_changed_resources: bool
      # 第 5 步结束时（若第 4 步因 end_scenario 提前结束则为结束前）与步前相比，
      # knowledge / items / progress / flags / tiers 任一项是否发生变化
  event_knowledge_before: list[frozenset[KnowledgeId]]   # 若采纳 K11 则为 list[int]
      # 与 events_fired 等长，记录每个实际执行事件进入第 7.4.2 步时的 knowledge 快照
  ```

---

### K3
- **编号**：K3
- **严重度**：阻断
- **位置**：C0 第 11.1 节、第 12.2 节
- **问题**：第 11.1 节第 4 步遇 `end_scenario` 立即返回，跳过第 6 步 `step += time_cost` 与第 8 步，导致 `s'.step == s.step`；这虽然不破坏状态图 `G` 的无环性（终止态出度为 0），但直接破坏了第 12.2 节“按 `step` 从大到小做动态规划”的拓扑序前提，并导致第 4 步与第 7 步触发结局时的 `clock_cmp` 语义割裂。
- **为什么是问题**：
  1. 反例：玩家在 `s`（`s.step = 10`）执行非展示行为 `AC_ritual`（`time_cost = 2`，`effects = [end_scenario(ED_true)]`），到达终止态 `s'` 时 `s'.step = 10 == s.step`。
  2. DP 实现分歧：第 12.2 节两次写明“非展示行为严格推进 `step`，所以 G 是 DAG，可以按 `step` 从大到小做动态规划”。若实现者按 `step` 分桶从大到小遍历，在 `step = 10` 的桶内若先遍历到非终止态 `s` 再遍历到终止态 `s'`，会读到尚未计算的 `L(s')`（同样影响 `safe_win`、`NonDoomed`、`dist_true`、`maxturns`）。
  3. 文本分歧：`Ending.text` 的 `when` 条件若使用 `clock_cmp`，经第 4 步 `end_scenario` 结束时未计入本步 `time_cost`，经第 7 步事件 `end_scenario` 结束时已计入本步 `time_cost`，两者口径不一致。
  4. 此外，第 4 步与第 7.4.3 步的“立即返回”在字面上跳过了第 8 步，但组装 `StepLog` 仍必须执行。
- **修改建议**（二选一，推荐方案 A）：
  - **方案 A（推荐）**：修改第 11.1 节第 4 步为：“按顺序执行 `effects`。遇到 `end_scenario` → 记录结局，执行 `step += time_cost`（不结算 tags、不触发格事件、不运行事件队列），跳至第 8 步组装 `StepLog` 返回。”同时将第 7.4.3 步的“立即返回”改为“跳至第 8 步组装 `StepLog` 返回”。此后全部非展示转移严格满足 `s'.step > s.step`，按 `step` 降序天然为严格拓扑序。
  - **方案 B**：若保持第 4 步不增 `step`，则必须在第 12.2 节明确写死：“所有倒序 DP 必须先初始化全部终止状态，再按 `step` 从大到小遍历非终止状态”，并在第 11.1 节明确 `end_scenario` 跳至第 8 步组装 `StepLog`。

---

### K4
- **编号**：K4
- **严重度**：阻断
- **位置**：C0 第 13.5 节
- **问题**：模拟策略 `ready(cp)` 的条件 (a) 仅检查当前场景菜单 `A` 中是否存在 `¬CP ∧ NEW` 行为，导致知情型与贪心型在尚未探索其他场景收集线索前就原地触发抉择点并盲猜。
- **为什么是问题**：
  - **反例 1（枢纽辐射结构）**：起始枢纽场景 `SC_hub` 包含通往 `SC_lib`、`SC_morgue` 的移动行为（均无 `grant_knowledge`，故 `NEW == False`）以及终局抉择点 `CP_final`（因 `E_CP_GATED` 禁止用 `infer_from` 知识门控，所以第 1 回合即可选）。第 1 回合菜单 `A` 中没有任何 `¬CP ∧ NEW` 行为 → 条件 (a) 立即成立 → `ready(CP_final)` 为真 → 知情型与贪心型在第 1 回合就原地盲猜，胜率 ≤ 1/3，且两者表现完全相同 → `informed_true_rate ≤ 0.33 < 0.50`、`knowledge_gap ≈ 0 < 0.40`，完全健康的剧本也会被 M3 硬门禁拒收。
  - **反例 2（独立终局场景）**：终局抉择点放在独立场景 `SC_altar`，玩家在集齐其他场景线索前提前路过 `SC_altar`。拿完该场景仅有的 1 条线索后菜单里只剩离开选项与 `CP_final` → 条件 (a) 立刻成立 → 知情型直接原地盲猜，绝不会离开去收集剩余线索。
- **修改建议**：删除 `ready(cp)` 中仅看当前场景的条件 (a)，改为：
  > - `ready(cp)` ⇔ `cp` 的候选在 `A` 中，并且满足以下任一条件：
  >   - (a) `cp` 的 `infer_from ⊆ derivable(s.knowledge)`；
  >   - (b) `completed_ticks(s) ≥ ticks − 1`。
  >
  > 贪心型与知情型继续共用同一个 `ready(cp)`，确保两者触碰抉择点的时机完全一致，“知识价值差”依然纯粹衡量推理能力差异。

---

### K5
- **编号**：K5
- **严重度**：重要
- **位置**：C0 第 12.2 节
- **问题**：注定转移分类中“令 `r = s'` 并把 `r.step` 设为 `s.step`”的定义存在两处缺陷：(1) 未规定合成态 `r` 重跑格事件触发 `ScenarioFault` 时的处理方式以及与主图 `G` 的隔离；(2) 对超时致死转移（`s'.ended == ED_fail`），仅还原 `r.step` 却保留 `r.ended == ED_fail` 会将所有超时死亡转移误判为“结构型注定”。
- **为什么是问题**：
  1. **合成态故障误杀与主图污染**：假设格 2 事件 `EV_t2` 含 `give_item(IT_token, 1)`（`max = 1`）或 `add_progress(PG_x, 1)`（已满）。正常游玩中格 2 只会越过一次，完全合法；但在注定转移跨过格 2 时，还原态 `r` 带着已满的物品/进度再次越过格 2，必抛 `F_ITEM_RANGE` / `F_PROGRESS_RANGE`。如果实现者复用主搜索的故障捕获逻辑，会误报 `E_FAULT_REACHABLE`；如果将 `r` 及其合成后继并入主图 `G`，还会污染 `state_count`、死代码检查和 `TextUsage`。
  2. **超时致死转移误分类**：玩家在 `s`（未注定）执行耗时动作越过最后一格，触发最后一格事件的 `end_scenario(ED_fail)`，到达 `s'`（`s'.ended == ED_fail`）。按现行条文“令 `r = s'`，但把 `r.step` 设为 `s.step`”，`r.ended` 仍为 `ED_fail`，所以 `r` 仍是失败终止态（注定），导致**所有超时致死转移全部被归类为“结构型”**。尽管因为终止态 `maxturns(s') = 0 ≤ DOOM_TURN_LIMIT` 恰好没有触发 `E_DOOM_UNCONTROLLED`，但分类定义本身自相矛盾。
- **修改建议**：将第 12.2 节“注定转移的分类”修订为：
  > - **超时型**：
  >   - 若 `s'` 为失败终止态且其 `ended` 由第 6–7 步的**最后一格事件**（`tick == ticks`）触发，直接归为超时型；
  >   - 否则，令 `r = s'` 并将 `r.step` 设为 `s.step`。从 `r` 出发做前向搜索，**仅用于判定 `r` 是否注定**：合成状态不加入主图 `G`、不参与死代码/`TextUsage`/指标统计，仅共享 `NonDoomed` 记忆表并计入 `state_budget`；在 `r` 及其合成后继上抛出的 `ScenarioFault` **不报 `E_FAULT_REACHABLE`**，该分支按无法到达非失败结局处理。若 `r` 不注定，则为超时型。

---

### K6
- **编号**：K6
- **严重度**：重要
- **位置**：C0 第 8.3 节、第 12.2 节、第 16 节
- **问题**：`E_TIMEOUT_OMEN_MISSING` 相比设计文档被静默弱化为“最后两格至少一个有征兆”，允许剧本只在最后一格（死亡格）标征兆；同时 `timeout_silent_turns` 未排除转移自身已带征兆的情况，也未定义无超时型注定转移时的返回值。
- **为什么是问题**：
  1. 设计文档第 5.1 节明确要求“最后两格的格事件必须标记 `is_doom_omen: true`”。C0 第 8.3 节写为“最后两格的格事件中至少有一个 `is_doom_omen == True`”（且未列入第 16 节变更清单）。反例：剧本只在格 5（立即 `end_scenario(ED_fail)`）标 `is_doom_omen = True`，格 1–4 全为 `False`，玩家在暴毙前毫无征兆预警却通过全部校验。
  2. `timeout_silent_turns`（第 12.2 节）对每个超时型注定转移 `s → s'` 计算 `s'` 到“首个带征兆的转移或终止”的最长耗时回合数：若 `s → s'` 自身在倒数第二格已经触发了征兆事件，玩家已经收到了预警，却仍会被计入一整格的“静默回合”；另外当全图不存在超时型注定转移时，最大值未定义（易导致 `max([])` 抛异常）。
- **修改建议**：
  1. 修订 `E_TIMEOUT_OMEN_MISSING`：“当 `ticks ≥ 2` 时，倒数第二格（`tick == ticks - 1`）与最后一格（`tick == ticks`）各自至少有一个事件的 `is_doom_omen == True`；当 `ticks == 1` 时，该格至少一个事件的 `is_doom_omen == True`。”
  2. 补充 `timeout_silent_turns` 口径：“若 `s → s'` 自身已有征兆或 `s'` 已终止，则该转移贡献 0；若不存在任何超时型注定转移，则指标值为 0。”

---

### K7
- **编号**：K7
- **严重度**：重要
- **位置**：C0 第 7 节、第 11.2 节、第 11.4 节
- **问题**：`TextUsage` 对 7 类文本位的适用状态收集口径不完整：遗漏 `start_scene/first_visit`、不可重访的 `start_scene/revisit` 必触发死变体错误，且灰色菜单项、叠加段落与结局文本的适用状态未明确写死。
- **为什么是问题**：
  1. 第 11.4 节仅按“经由 `entered_new_scene` 的转移到达的状态”收集 `first_visit` 与 `revisit`。反例：分幕剧本中第 0 幕的 `start_scene` 一旦离开进入第 1 幕，因 `F_ACT_BACKWARD` 禁止回退而永不可重访，全图没有任何 `entered_new_scene` 转移落入 `start_scene`。按字面实现，`start_scene/first_visit` 的 `state_count = 0`（误报死变体）；即便补上 `s0`，`start_scene/revisit` 的 `state_count` 依然为 0，但 V1 `SceneText` 强制要求 `revisit` 至少 1 个默认变体 → **任何不可重访的起始场景都不可能同时通过 V1 和 `E_TEXT_DEAD_VARIANT`**。
  2. `Action.label` 未说明是否计入 `enabled == False` 的灰色菜单项（玩家肉眼可见，防剧透必须检查）；`SceneOverlay` 未说明是否排除终止态；`Ending.text` 未写收集口径。
- **修改建议**：在第 11.4 节列出全部 7 类文本位的精确适用状态表：
  - `start_scene/first_visit`：必定包含 `s0`，并加上所有 `entered_new_scene` 且 `scene_after == start_scene` 的非终止态；
  - 若 `start_scene` 在全图中没有任何 `entered_new_scene` 转移落入（不可重访），`start_scene/revisit` 豁免 `E_TEXT_DEAD_VARIANT`；
  - `Action.label`：所有非终止可达态 `s`（含 `s0`），只要该行为出现在 `menu(s)` 中（**包含 `enabled == False` 的灰色项**）；
  - `SceneOverlay`：所有非终止可达态 `s`（含 `s0`），满足 `s.scene == overlay.scene` 且 `overlay.when` 成立；
  - `OutcomeBlock.text`：所有可达转移的步前状态 `s`（`min_knowledge` 并上该结果新授知识）；
  - `Event.text`：所有实际执行该事件的中间态（由 K2 提供，`min_knowledge` 按 K8 并上该事件新授知识）；
  - `Ending.text`：所有 `s.ended == ending.id` 的可达终止态。

---

### K8
- **编号**：K8
- **严重度**：重要
- **位置**：C0 第 11.4 节
- **问题**：`TextUsage.min_knowledge` 仅对**行为结果文本**并上了“新授予的知识”，遗漏了**事件文本（`Event.text`）**，导致任何通过事件 `grant_knowledge(K)` 揭示线索并在事件正文中叙述该线索的剧本，都会被 `E_SPOILER_TERM` 系统性误杀。
- **为什么是问题**：
  - 第 7 节规定 `Event.text` 的 `when` 在“该事件执行之前的状态”求值；第 11.4 节写明：“`min_knowledge` 的口径：该变体被选中时所有适用状态的 knowledge 的交集。对行为结果文本，再并上该结果新授予的知识。”
  - 反例：时钟格事件或条件事件 `EV_diary` 的 `effects` 包含 `grant_knowledge(KN_cult_name)`，其 `text` 正文向玩家展示日记内容并点出该教团名（命中 `KN_cult_name` 对应事实的 `spoiler_terms`）。按现行条文，`EV_diary/text` 的 `min_knowledge` 不包含 `KN_cult_name`，M12a 必然误报 `E_SPOILER_TERM`。
- **修改建议**：将第 11.4 节 `min_knowledge` 口径修改为：
  > “**`min_knowledge` 的口径**：该变体被选中时所有适用状态的 `knowledge` 的交集。对行为结果文本，再并上该结果 `effects` 新授予的知识；**对事件文本，再并上该事件 `effects` 新授予的知识**。”

---

### K9
- **编号**：K9
- **严重度**：重要
- **位置**：C0 第 11.3 节、第 13.2 节、第 13.5 节
- **问题**：`simulate(...) -> list[RunRecord]` 返回的 `RunRecord` 仅保存 `logs: list[StepLog]`，缺少每回合可选非展示行为数与新获知识标记，导致无法仅凭 `RunRecord` 计算 `option_density` 与 `info_drought_p90`。
- **为什么是问题**：
  1. `option_density`（第 13.2 节）需要每个非终止回合菜单中可选的非展示行为数，但 `RunRecord` 和 `StepLog` 均未记录菜单规模。
  2. `info_drought_p90`（第 13.2 节）需要知道每回合是否获得了**此前未持有**的新知识；`StepLog` 既不存 `state` 也不存本回合新获知识列表，仅靠 `StepLog` 无法判断某个 `grant_knowledge(K)` 是首次获得还是重复获得（除非把整局从 `s0` 再重放一遍）。
  3. 这会迫使实现者要么私改 `RunRecord` 违反契约冻结原则，要么把指标统计耦合进 `simulate` 内部破坏模块边界。
- **修改建议**：在 `RunRecord` 中补充与 `logs` 等长的只读观测字段：
  ```text
  RunRecord {
      policy: str, run_index: int, seed: int,
      logs: list[StepLog],
      menu_option_counts: list[int],     # 每回合非终止菜单中可选非展示行为数
      gained_new_knowledge: list[bool],  # 每回合是否获得了此前未持有的知识
      ending: EndingId | None
  }
  ```

---

### K10
- **编号**：K10
- **严重度**：重要
- **位置**：C0 第 1.1 节、第 3 节、第 6 节、第 8.2–8.9 节、第 12.1 节
- **问题**：V1/V2 校验分层三处自相矛盾、规则重叠导致错误码歧义，且存在多处静态漏检与局部事件 `kind` 的隐含矛盾。
- **为什么是问题**：
  1. **V1/V2 分层三处矛盾**：第 1.1 节把 `TieredDef.tiers` 连续与变量 `initial` 范围归 **V1**；第 8.2 节全部标 **V2**；第 12.1 节把 `E_TIER_DEF` 归 **V1**、`E_RANGE_DEF` 归 **V2**。在 Pydantic v2 中跨字段校验属于 `model_validator`（V2），而第 15 节要求逐条断言错误码与 `layer`，两份实现必然在 `layer` 上打架。
  2. **`E_DISPLAY_DEF` 与 `E_REPEAT_TIME` 重叠**（第 8.4 节）：当 `repeat == repeatable`、非纯展示且 `time_cost == 0` 时，同时违反两条规则，不同检查顺序抛出不同错误码。
  3. **局部事件 `kind` 隐含矛盾**：第 3 节允许 `EV` 为局部；第 8.6 节 `E_EVENT_DEF` 规定 `tick`/`tier_cross` 事件的 `when` 必须为 `None`；但紧接着 `E_LOCAL_EVENT_SCOPE` 要求局部事件的 `when` 必须是 `all` 且含 `at_scene(本场景)`（第 8.9 节亦作此假设）。两者合起来实际禁止了局部 `tick`/`tier_cross` 事件，却未明文声明。
  4. **多处静态漏检与归属错位**：
     - `ChoicePoint.candidates` 未禁止同一抉择点内重复引用同一个 `action`（`E_CP_SHARED` 仅防跨抉择点）；
     - `TieredDef` 未检查 `kind == "cost" ⇔ CS_`、`kind == "disposition" ⇔ DP_`，且未禁止 `cross_events` 重复 `(tier, direction)` 或永不触发的 `(0, up)` / `(n-1, down)`；
     - `E_LOCAL_SCOPE`（第 6 节）漏列了同场景的 `SceneText` 与 `SceneOverlay`，且未明确 `Conclusion.support_sets` 是否允许引用局部 `KN`；
     - `E_SCHEMA_VERSION` 归 V3（第 12.1 节）会在解析阶段先被 V1 `extra="forbid"` 拦截；`E_HASH_MISMATCH` 归 V3，但 `Scenario` 本身无哈希字段（属于 `FrozenScenario` 加载校验）；
     - `RequirementTagId` 校验全局表（13.3）、`Event.narration_seed` 非空、`FlagDef` 不可逆初值、`Fact.attr` 正则、`E_DIM_LIMIT` 是否校验区间下限均未标清错误码或归属层。
- **修改建议**：
  - 将 `E_TIER_DEF`、`E_RANGE_DEF`（含 `FlagDef` 不可逆初值）统一归 **V2**；将 `E_SCHEMA_VERSION` 移入 **V1**；将 `E_HASH_MISMATCH` 独立标为加载层。
  - 删除冗余的 `E_REPEAT_TIME`（或在 `Action` 的 `model_validator` 中明确先查 `E_REPEAT_TIME` 再查 `E_DISPLAY_DEF`）。
  - 在第 8.6 节 `E_LOCAL_EVENT_SCOPE` 明确写死：“局部事件的 `kind` 必须为 `conditional`，且 `when` 必须是 `all` 并在直接子项中含 `at_scene(本场景)`。”
  - 补齐 `ChoicePoint.candidates` action 去重（`E_CP_CANDIDATES`）、`TieredDef` 前缀与 `kind` 一致性及 `cross_events` 合法性（`E_TIER_DEF`）、`RequirementTagId` 查全局表（V1 `E_ID_FORMAT` 或 V3 `E_REF_MISSING`）、`Event.narration_seed` 非空（V1 `E_SEED_EMPTY`）。
  - 在第 6 节明确 `E_LOCAL_SCOPE` 允许同场景 `SceneText` 与 `SceneOverlay` 引用本场景局部变量，明确 `Conclusion.support_sets` 对局部 `KN` 的允许/禁止口径，并明确 `E_DIM_LIMIT` 是否校验区间下限。

---

### K11
- **编号**：K11
- **严重度**：重要
- **位置**：C0 第 9.1 节、第 11.4 节、第 13.1 节
- **问题**：纯 Python 3.12 下 `state_budget = 1,000,000` 叠加 `State` 使用 4 个 `frozenset[str]` 及 `logical_key` 每次对集合排序的设计，内存与 CPU 开销过大；而 `ScenarioIndex` 已建好的 `knowledge_ids / once_action_ids / once_event_ids` 在 `State` 中完全闲置。
- **为什么是问题**：
  - 按纯 Python 3.12、10⁶ 状态、平均每状态 4 行为 × 1.5 分支 = 6×10⁶ 条边估算：单个 `State`（4 个 `frozenset[str]` + 5 个 `tuple`）约 1.5–2.5 KB，单条 `logical_key` 约 0.7 KB，叠加转移图与 `Analysis` 四个百万级字典/集合合计可达 **4–6 GB RAM**；单状态 `menu` + 6 次 `step` + 6 次 `logical_key`（含 3 次集合排序）约 150–250 μs，百万状态耗时 **2.5–4 分钟**，在 G5.5 多轮修复循环中难以承受。
  - `ScenarioIndex`（第 9.1 节）已经预建了 `knowledge_ids`、`once_action_ids`、`once_event_ids` 有序元组，却未给 `State` 使用。
- **修改建议**：
  - 将 `State.knowledge / used / fired`（及可选的 `visited`）改为 `int` 位掩码（下标取自 `ScenarioIndex`，第 `i` 位为 `1 << i`），并在 `state.py` 提供 `has_knowledge(s, idx, k)`、`knowledge_ids(s, idx) -> frozenset[KnowledgeId]` 等辅助函数；`logical_key_bytes(s, idx)` 仅在跨进程/序列化场景按需展开 ID。
  - 在 `Analysis` 中移除 M3/M12a/M6 均不消费的 `safe_win` 与 `doomed` 全集（M2 内部保留即可）。

---

### K12
- **编号**：K12
- **严重度**：建议
- **位置**：C0 第 8.3 节、第 10 节、第 11 节、第 11.1 节、第 13.2 节、第 13.5 节、第 16 节
- **问题**：多处细粒度执行与统计口径存在轻微歧义，且跨档事件入队顺序相比设计文档的变更未记入第 16 节。
- **为什么是问题**：
  1. `StepLog.tier_crossings`（第 11 节）未明确是否包含第 7.4.4 步事件标签产生的跨档，以及是否包含未绑定 `TierCrossDef` 的跨档。
  2. 同一步顺序处理多个 `cost_tags` / `disposition_tags` 时，后一个 tag 传入 `ActorState.tiers` 是取前一个 tag 更新后的实时档位，还是第 5 步开始前的快照（影响未来正式数值层）。
  3. 第 13.5 节抉择点均匀随机抽样时，未写明传给 `rng.choice` 的列表是按 `cp.candidates` 顺序还是按 `Scene.actions`（已打乱）顺序；相同 `sim_seed` 下两种实现抽样结果不同。
  4. 多项指标的数学细节未写死：`info_drought_p90` 的 p90 计算法（最近秩 vs 线性插值）、`option_density` 偶数样本中位数口径、`route_diversity` 的场景访问序列定义（切换去重序列 vs 逐回合序列）、`cost_dilemmas` 是按满足条件的**非展示行为数**还是**结果数**计数。
  5. 跨档事件入队顺序在设计文档第 1.6 节为“按变量声明顺序”，C0 第 11.1 节改为“按 tag 产生顺序”，未列入第 16 节变更清单。
- **修改建议**：在各对应章节各补一句写死口径：
  - `tier_crossings` 记录第 5 步与第 7.4.4 步全部实际跨档（含未绑定 `TierCrossDef` 者），按产生顺序；
  - 多 tag 结算依次使用实时更新后的 `ActorState.tiers`；
  - 抉择点均匀随机按 `menu`（即 `Scene.actions`）顺序；
  - `info_drought_p90` 用最近秩 `sorted_vals[ceil(0.9 * n) - 1]`，`option_density` 用 `statistics.median`，`route_diversity` 用切换去重序列 `[s0.scene] + [log.scene_after for log in logs if log.entered_new_scene]`，`cost_dilemmas` 按非展示行为数计数；
  - 第 16 节补记跨档事件入队顺序变更。

---

### K13
- **编号**：K13
- **严重度**：建议
- **位置**：C0 第 1.2 节、第 9.3 节、第 11 节、第 12.1 节
- **问题**：存在 1 处永不独立触发的冗余警告码（`W_DEAD_OUTCOME`）及 2 处函数签名/模块归属小疵。
- **为什么是问题**：
  1. `W_DEAD_OUTCOME`（第 12.1 节）：`successors` 对任何可选行为穷举 `check.outcomes_allowed` 的全部结果。只要行为在任一可达状态中可选，它的全部允许结果必全部被访问；若行为永不可选，则已报 `E_DEAD_ACTION` 或 `E_GREY_FOREVER`。因此 `W_DEAD_OUTCOME` 永远不可能独立触发。
  2. `build_index(sc) -> ScenarioIndex` 写在 `interpreter_api.py`（第 11 节）并标注“C0 实现”，与第 1.2 节、第 15.5 节“`interpreter_api.py` 不含实现”冲突。
  3. 第 9.3 节 `completed_ticks(s)`、`cur_act(s)` 缺少 `sc` / `idx` 参数。
- **修改建议**：删除 `W_DEAD_OUTCOME`；明确 `build_index(sc)`、`completed_ticks(idx, s)`、`cur_act(sc, s)` 均定义在 `state.py`（`interpreter_api.py` 仅重导出）并补全参数签名。

---

## 需要 L1 拍板的决策点

1. **决策点 1：`Analysis` 与 `ArchetypePlugin.graph_checks` 的数据通道设计（对应 K1）**
   - **推荐选项 A**：在 `Analysis` 中增加只读图摘要（可达状态摘要、去重转移边，以及 M2 算好的每状态 `reachable_scenes` / `reachable_events`），同时移除无消费者读取的 `safe_win` / `doomed` 全集。
   - **理由**：严格保持 M6 只依赖 C0 的清晰分层，避免插件重复执行状态空间搜索。

2. **决策点 2：第 4 步遇 `end_scenario` 时是否推进 `step += time_cost`（对应 K3）**
   - **推荐选项 A**：第 4 步遇 `end_scenario` 时仍执行 `step += time_cost`（不结算 tags、不触发格事件与事件队列），然后跳至第 8 步组装 `StepLog` 返回。
   - **理由**：保证所有非展示转移都严格推进 `step`，第 12.2 节按 `step` 降序 DP 无需任何特判，且与第 7 步结局在 `clock_cmp` 上口径统一。

3. **决策点 3：模拟策略 `ready(cp)` 的触发条件（对应 K4）**
   - **推荐选项 A**：删除仅看当前场景菜单的条件 (a)，改为 `ready(cp)` 当且仅当 `(a) infer_from ⊆ derivable(s.knowledge)` 或 `(b) completed_ticks(s) ≥ ticks - 1`，贪心型与知情型继续共用同一 `ready(cp)`。
   - **理由**：彻底消除枢纽放抉择点或路过终局场景时的原地盲猜，同时严格守住“知识价值差只衡量推理差异”的实验控制原则。

4. **决策点 4：`State` 的集合字段是否改用 `int` 位掩码（对应 K11）**
   - **推荐选项 A**：将 `State.knowledge / used / fired` 改用 `int` 位掩码（复用 `ScenarioIndex` 已有序元组），在 `state.py` 提供命名查询辅助函数。
   - **理由**：将纯 Python 百万状态搜索的内存和 `logical_key` 哈希开销降低一个数量级，避免 Phase 0 即撞上性能墙。

---

## 红线层面的风险（如有）

无。已确认的 5 条产品与技术方向之间不存在致命冲突；纯 Python 下百万状态搜索的性能风险属于数据结构选型问题（K11），且设计文档第 5.3 节已预留 Phase 0 实测校准与 Rust/PyO3 后备方案。
