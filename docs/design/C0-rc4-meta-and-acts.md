# C0 修订 rc4：元层、分幕与 Phase 0 缺陷修复

> 状态：**草案，待 GPT 最终审查后冻结**（2026-12-12，L1）。
> 依据：[`L1-review-rulings.md`](L1-review-rulings.md)（下称"裁定稿"）。设计层的说明见 [`L1-meta-layer-and-product.md`](L1-meta-layer-and-product.md) v0.2（下称"元层"）。
> **效力**：本文是 [`C0-contracts-spec.md`](C0-contracts-spec.md)（下称"C0"）的规范性修订。与 C0 冲突时以本文为准；本文未提到的 C0 条款继续有效。C0 中被本文修改的章节已在标题处加注。
> 本文写法：凡是"写死"的规则，两个实现者照着写必须得到同样的结果；有意留给实现的部分会明确写"实现自定"。

---

## 0. 版本与迁移

| 项 | 规则 |
|---|---|
| `CONTRACTS_VERSION` | `"2.0.0"` |
| `Meta.schema_version` | `"2.0"`。加载规则：主版本必须为 `2`，次版本 ≤ 当前代码支持的次版本，否则 `E_SCHEMA_VERSION`（取代 C0 第 12.1 节"必须等于 1.0"） |
| 次版本变更 | 只允许增加带默认值的可选字段 |
| 主版本变更 | 必须提供迁移函数，放在 `contracts/migrations/` |
| 1.0 → 2.0 迁移 `migrate_v1_to_v2(raw) -> raw` | ① 全部场景的 `act` 改为单一幕 `AT_main`（order 0）；原 `acts` 列表替换为这一幕；`interface_vars` 清空。② `Scenario.time`、`Scenario.clock` 移入该幕。③ `Act.entry_scenes = [start_scene]`，`entry_offset = None`。④ 每个结局补 `meta`：`true_end → (escaped, standard)`，`survive → (escaped, minor)`，`fail → (dead, none)`，`hidden → 迁移失败，需人工指定`。⑤ 每个 knowledge 补 `journal`：取其 `note`，并标记 `provenance` 需人工复核。⑥ 全局变量（非局部 ID）的 `act` 字段填 `AT_main`。⑦ cost 变量补 `cost_class`，disposition 变量补 `disp_class` 与 `polarity`：无法自动推断，迁移失败，需人工指定。⑧ `schema_version` 改为 `"2.0"` |
| 迁移后的哈希 | 迁移生成**新的**冻结文件（新 sha256）。老冻结文件先按原版本校验哈希，校验通过后才迁移；老文件保留 |

**单幕剧本与旧语义等价**：迁移后的单幕剧本没有换幕，`step` 语义与 1.0 完全相同。《沉钟镇》迁移后为单幕小档（两幕合并为一幕），Phase 0 的全部测试应在迁移后的版本上保持原结果；唯一的例外是第 5.3 节的三分支检定概率（参考数值的变化见该节）。

---

## 1. Phase 0 缺陷修复（裁定稿第 1 节）

| 编号 | 契约修改 | 层 / 错误码 |
|---|---|---|
| C1 | `Conclusion.support_sets`：外层 ≥ 1 组，**内层每组 ≥ 1 项**。空组一律在解析阶段拒绝，含"空组与有效组混排"；不得静默删除。JSON Schema 同步加 `minItems: 1` | V1，新码 `E_SUPPORT_EMPTY` |
| C2 | C0 第 13.5 节 `seek` 第 2 步：若 `target.scene` 不在静态场景图的结点中（例如是打断场景），视为"不存在路径"，进入第 3、4 步。实现不得用目标场景直接索引导航表 | M3 实现规则 |
| C3 | `MetricsConfig.sim_runs ≥ 1`（V1）；命令行 `--runs` 同样要求 ≥ 1。`sim_metrics` 必须为每个启用的阈值给出数值：缺值报 `E_METRIC_MISSING`（error）；`MetricsConfig` 中出现未知指标名，加载时报 `E_METRIC_UNKNOWN` | V1 / V4 |
| C4 | `Meta.seed` 取值范围 `0 ≤ seed ≤ 2⁵³ − 1`。新增 C0 函数 `seed53(x: int) -> int = x & (2⁵³ − 1)`，生成器把 `stable_hash` 的结果折进这个范围后再写入 | V1，新码 `E_SEED_RANGE` |
| C5 | ① 新增配置 `ScaleConfig.max_step_branches`（单个"状态 + 行为"的分支数上限，默认 256）与 `edge_budget_per_act`（默认 4,000,000）。② `successors` 增加关键字参数 `branch_limit: int | None = None`：枚举过程中分支数一旦超过上限，立即抛 `BranchLimitExceeded(action, trace_prefix)`，不得先枚举完再检查。③ M2 用 `branch_limit = max_step_branches` 调用，捕获后报错并中止该剧本的搜索；超限必须拒绝，不得截断后继续宣告通过。④ V3 静态上限：单个结果块或事件的 `cost_tags + disposition_tags` 合计 ≤ 4 | V4 `E_BRANCH_BUDGET`、`E_EDGE_BUDGET`；V3 `E_QUERY_LIMIT` |
| C6 | 契约原则：C0 与 M1 不得以全局或模块级结构持有 `Scenario` 的强引用。缓存只能挂在 `ScenarioIndex` 上，或使用弱引用。验收：同一进程加载并释放 10 个剧本、调用过 `resolve_text` 后，强制回收，存活数为 0 | M1 实现规则，加入 C0 第 15 节验收 |

---

## 2. 常量、ID 与枚举（修改 C0 第 2–4 节）

### 2.1 新增常量

| 名称 | 值 | 含义 |
|---|---|---|
| `PROF_MAX` | `4` | 熟练度上限 |
| `PROF_STEP` | `0.08` | 每档熟练度对成功率的影响 |
| `EROSION_STEP` | `0.05` | 每段侵蚀对概率的影响 |
| `DISP_STEP` | `0.08` | 每级 `DispShift` 对态度概率的影响 |
| `E_MAX` | `10` | 侵蚀上限 |
| `CARRY_SLOTS` | `3` | 携带道具槽数 |
| `SEED_MAX` | `2⁵³ − 1` | 见第 1 节 C4 |

### 2.2 新增 ID 前缀

| 前缀 | 种类 | 可否为局部 |
|---|---|---|
| `HK` | 道具钩子 | 否 |
| `CX` | 档案条目 | 否 |
| `CI` | 全局目录道具（不出现在剧本里，只在目录与 `exportable` 中引用） | 否 |

### 2.3 新增枚举

| 枚举 | 取值 | 说明 |
|---|---|---|
| `EndingOutcome` | `escaped` / `escaped_wounded` / `dead` / `lost` | 角色下场 |
| `RewardClass` | `none` / `minor` / `standard` / `major` | 奖励档 |
| `Polarity` | `positive_up` / `negative_up` | 态度变量"升档"对玩家是有利（positive_up）还是不利（negative_up） |
| `Difficulty` | `D1` / `D2` / `D3` / `D4` | 难度 |
| `Rarity` | `common` / `rare` / `relic` | 目录道具稀有度 |
| `ItemKind` | `passive` / `consumable` | 目录道具类型 |
| `CostClass` | 初始集合：`CC_mind`（认知、侵蚀）、`CC_body`（伤害、疲惫）、`CC_exposure`（暴露、被注意） | 封闭集合，由 L1 增删 |
| `DispClass` | 初始集合：`DC_authority`（官方、秩序）、`DC_folk`（民间、乡里）、`DC_other`（异类、非人） | 同上 |
| `ItemTag` | 初始集合：`TG_light`、`TG_ward`、`TG_lockpick`、`TG_medicine`、`TG_record`、`TG_weapon`、`TG_key` | 同上 |

- **安全结局**（取代 C0 第 4 节"非失败结局"的全部用途）：`SAFE_OUTCOMES = {escaped, escaped_wounded}`。一个终止状态是**安全终点**，当且仅当其结局的 `meta.outcome ∈ SAFE_OUTCOMES`。
- `NON_FAILURE_ENDING_TYPES` 删除。原先用到它的地方（`safe_win`、`dist_safe`、`NonDoomed`、模拟策略、`ending_diversity` 以外的全部判定）一律改用安全终点。

---

## 3. 剧本模型（修改 C0 第 8 节）

### 3.1 变量的归属幕（新增，C0 第 8.2 节）

- 每个**非档位**变量（knowledge、progress、item、flag）都属于一个幕，记为 `owner_act(v)`：
  - 局部变量：所属场景的 `act`；
  - 全局变量：新增必填字段 `act: ActId`。
- 档位变量（cost / disposition）属于整个剧本，没有归属幕，跨幕始终保留。
- 每个**条件事件**也属于一个幕：局部事件取所属场景的幕；全局条件事件新增必填字段 `act: ActId`。tick 事件属于它所在时钟的幕（第 3.4 节）。tier_cross 事件属于整个剧本。

### 3.2 状态变量字段（C0 第 8.2 节）

```
KnowledgeDef  { id, act?, fact_refs (≥1), note, journal: str }
              # journal：笔记本条目，玩家可见；非空（V1，E_TEXT_EMPTY）；≤ 60 字（TEXT，E_TEXT_LENGTH）
ItemDef       { id, act?, name, max, initial, note, exportable: CatalogItemId | None = None }
TieredDef     { id, kind, tiers, initial, cross_events, note,
                cost_class: CostClass | None = None,       # kind == cost 时必填
                disp_class: DispClass | None = None,       # kind == disposition 时必填
                polarity: Polarity | None = None,          # kind == disposition 时必填
                meta_binding: "erosion" | None = None,     # 仅 cost 可填
                entry_binding: "erosion" | None = None }   # 仅 cost 可填；受 ScaleConfig.max_entry_bindings 限制
```

| 规则 | 层 | 错误码 |
|---|---|---|
| `cost_class` / `disp_class` / `polarity` 按 kind 必填，另一类必须为空 | V2 | `E_TIER_DEF`（扩展） |
| `meta_binding`、`entry_binding` 只能出现在 cost 变量上 | V2 | `E_TIER_DEF` |
| `entry_binding` 的变量必须至少有 3 档 | V2 | `E_TIER_DEF` |
| 声明 `entry_binding` 的变量数 ≤ `max_entry_bindings` | V3 | `E_DIM_LIMIT` |

### 3.3 时间与时钟（取代 C0 第 8.3 节）

`TimeModel`、`ClockDef`、`TickEntry` 的结构不变，但**从 `Scenario` 移入 `Act`**，每幕一个时钟（"幕钟"）。`total_steps(act) = act.time.ticks × act.time.steps_per_tick`。

```
OffsetTable { thresholds: list[int], offsets: list[int] }
  # thresholds：0–2 个，严格递减，每个 ≥ 1
  # offsets：长度 = len(thresholds) + 1，严格递增，offsets[0] == 0，每个都 < 目标幕的 steps_per_tick
Act { id, order, interface_vars: list[str], time: TimeModel, clock: ClockDef,
      entry_scenes: list[SceneId] (≥1), entry_offset: OffsetTable | None = None }
```

| 规则 | 层 | 错误码 |
|---|---|---|
| 每幕 `ClockDef` 满足 C0 原 `E_CLOCK_KEYS` 的全部要求（按本幕的 ticks） | V3 | `E_CLOCK_KEYS` |
| **终幕**（order 最大）：最后一格至少一个事件的 effects 含 `end_scenario`，且所指结局 type 为 `fail` | V3 | `E_CLOCK_END_UNBOUND` |
| **非终幕**：最后一格至少一个事件的 effects 含 `end_scenario`（type 为 `fail`）**或** `advance_act` | V3 | `E_CLOCK_END_UNBOUND` |
| 终幕：征兆要求同 C0 原规则。非终幕：只有当最后一格绑定的是 `end_scenario` 时才要求征兆；绑定 `advance_act` 时不要求 | V3 | `E_TIMEOUT_OMEN_MISSING` |
| 第 0 幕的 `entry_scenes == [start_scene]`，`entry_offset is None` | V3 | `E_STRUCTURE` |
| `entry_scenes` 都是 normal 场景，且属于本幕 | V3 | `E_STRUCTURE` |
| `OffsetTable` 满足上面注释中的全部约束 | V2 | `E_OFFSET_DEF` |

**入口偏移的取值**（写死）：设离开的幕剩余步数 `rem = total_steps(旧幕) − s.step`（`s` 为本步结清时间后的状态，`rem` 截断到 ≥ 0）。表为 `(thresholds, offsets)`：
- `rem ≥ thresholds[0]`（或 thresholds 为空）→ `offsets[0]`（即 0）；
- 否则，取满足 `rem ≥ thresholds[i]` 的最小 `i`，偏移为 `offsets[i]`；
- 都不满足 → `offsets[-1]`。
- 表为 `None` 时偏移恒为 0。

因为偏移 < `steps_per_tick`，进入新幕时 `completed_ticks = 0`，不会跳过或触发第 1 格的事件。

### 3.4 幕、结构与结局（取代 C0 第 8.7 节）

```
EntryHook  { id: HookId, requires_tag: ItemTag, grants_item: ItemId, consume_on_use: bool }
EndingMeta { outcome: EndingOutcome, reward_class: RewardClass }
Ending     { id, type, text, meta: EndingMeta }
CodexEntry { id: CodexId, title: str, text: str, fact_refs: list[FactId] (≥1),
             world_anchors: list[str], unlock_on: list[EndingId] (≥1) }
Structure  { start_scene, acts, progress_spines, archetype_data, entry_hooks: list[EntryHook] = [] }
```

| 规则 | 层 | 错误码 |
|---|---|---|
| C0 原 `E_STRUCTURE` 的全部规则 | V3 | `E_STRUCTURE` |
| 结局 type 与 meta 的组合：`true_end` → outcome ∈ SAFE_OUTCOMES，reward ∈ {standard, major}；`survive` → outcome ∈ SAFE_OUTCOMES，reward ∈ {none, minor}；`fail` → outcome ∈ {dead, lost}，reward = none；`hidden` → 任意组合 | V3 | `E_ENDING_META` |
| `entry_hooks` 数量 ≤ `max_hooks`；`grants_item` 是第 0 幕的物品，`max == 1`，`initial == 0`，`exportable is None`；不同钩子的 `grants_item` 互不相同；任何效果都不得 `give_item` 钩子物品 | V3 | `E_HOOK_DEF` |
| `CodexEntry.unlock_on` 中的结局存在；`fact_refs` 存在 | V3 | `E_REF_MISSING` |

### 3.5 效果原语 `advance_act`（修改 C0 第 6 节）

| `type` | 字段 | 语义 | 运行时故障 |
|---|---|---|---|
| `advance_act` | `act: ActId`, `entry: SceneId` | 记录换幕请求，见第 4.2 节 | 目标幕的 order ≠ `cur_act(s).order + 1` → `F_ACT_ADVANCE` |

| 规则 | 层 | 错误码 |
|---|---|---|
| `advance_act` 必须是所在 effects 的最后一项；同一 effects 中不得同时出现 `end_scenario` 与 `advance_act`（扩展原规则） | V2 | `E_EFFECT_AFTER_END` |
| 含 `advance_act` 的结果块或事件，`cost_tags` 与 `disposition_tags` 必须为空 | V2 | `E_ADVANCE_TAGS` |
| `advance_act` 只能出现在属于第 k 幕的行为或事件中，目标为第 k+1 幕；`entry ∈ 目标幕.entry_scenes`；终幕中不得出现 | V3 | `E_ACT_ADVANCE` |
| C0 原 `E_INTERRUPT_EXIT` 放宽：打断场景中行为结果的最后一项可以是 `advance_act` | V3 | `E_INTERRUPT_EXIT` |
| C0 原 `move_to` 的 `F_ACT_BACKWARD` 保留；另外 `move_to` 的目标必须与当前场景同幕（禁止用普通移动换幕） | V3 | `E_ACT_SCOPE` |

### 3.6 幕作用域 `E_ACT_SCOPE`（新增，V3）

记：`own(k)` = 归属第 k 幕的变量；`in(k)` = 第 k−1 幕的 `interface_vars`（k = 0 时为空）；`tiered` = 全部档位变量；`vis(k) = own(k) ∪ in(k) ∪ tiered`。

1. **条件与效果**：属于第 k 幕的场景中的行为、局部事件、场景文本、叠加段落，以及归属第 k 幕的全局条件事件、第 k 幕的 tick 事件，它们的条件（含文本变体的 `when`）与效果引用的变量都必须在 `vis(k)` 中。
2. **接口**：`Act[k].interface_vars ⊆ own(k) ∪ in(k)`，且不含档位变量（档位变量本来就跨幕保留）。数量 ≤ `max_interface_vars`。终幕的 `interface_vars` 必须为空。
3. **打断场景**：打断场景的 `act` 必须等于所有进入它的场景（即含有 `enter_interrupt` 指向它的行为或事件所在的幕）的幕；进入它的来源跨幕时报错。打断场景只能在本幕内返回（`exit_interrupt`）、`move_to` 本幕场景、`end_scenario` 或 `advance_act`。
4. **抉择点**：第 k 幕的抉择点（`cp.scene` 属于第 k 幕），其 `infer_from` 递归展开后的全部知识必须在 `vis(k)` 中。
5. **结论**：`Conclusion.support_sets` 不受局部作用域限制（C0 原例外），但受第 4 条约束。
6. **tier_cross 事件**：属于整个剧本，可能在任何一幕触发。它的条件与效果引用的变量必须在 `⋂_k vis(k)`（对全部幕取交集）中，且不得含 `advance_act`。单幕剧本中这等于不受限制。

### 3.7 剧本顶层（修改 C0 第 8.8 节）

```
Meta     { id, title, schema_version, seed (0..SEED_MAX), archetype, genre_shell, scale, style_profile,
           difficulty: Difficulty, world_anchors: list[str] (≤ 2) = [] }
Scenario { meta, truth, qualities, structure, scenes, events, endings, overlays,
           codex_entries: list[CodexEntry] = [] }        # 不再有顶层 time / clock
Provenance { layer_hashes, prompt_versions, model_ids, created_at,
             contracts_version: str, validator_version: str, catalog_version: str | None,
             cost_usd: float | None, wall_seconds: float | None, retries: int | None }
```

- `Meta.id` 是**稳定副本 ID**：同一副本重新校验、迁移产生的新冻结版本，`id` 不变。首通账本按它去重（第 8 节）。

---

## 4. 状态与解释器（修改 C0 第 9、11 节）

### 4.1 状态结构（C0 第 9.1 节）

逻辑字段不变。新增两个**显示字段**（与 `visited` 同类：不进 `logical_key`，任何条件、文本变体都不得读取，M2 不追踪，`Analysis.states` 中的值无意义）：

```
seen_knowledge: int            # 位掩码：本局曾经持有过的全部知识（按 index.knowledge_ids）
export_bank: tuple[int, ...]   # 按 index.exportable_item_ids：换幕投影时存下的可带出物数量
hook_spent: int                # 位掩码，按 structure.entry_hooks：该钩子物品是否曾被 take_item 减到 0
```

- `grant_knowledge(k)` 同时置位 `knowledge` 与 `seen_knowledge`。因此恒有 `seen_knowledge ⊇ knowledge`。
- `take_item` 使某钩子物品的数量变为 0 时，置位 `hook_spent` 中对应的位。
- `ScenarioIndex` 新增：`act_ids`（按 order）、`owner_act`（变量与条件事件 → 幕）、每幕的 `TimeModel`、`exportable_item_ids`。
- `completed_ticks(idx, s)` 改用 `cur_act(s)` 的时钟：`min(s.step // steps_per_tick(cur), ticks(cur))`。

### 4.2 `step` 执行顺序（修改 C0 第 11.1 节）

在 C0 原步骤上做以下修改，其余不变：

- **第 4 步（结果效果）**：遇到 `advance_act(act, entry)` → 记录 `pending_advance = (act, entry)`，执行 `step += time_cost`，**跳过第 5–7 步**，进入第 7.5 步。（与 `end_scenario` 的提前结束对称；第 3.5 节已要求此类结果块没有 tags。）
- **第 6 步（时间）**：`tick_buf` 取**当前幕时钟**的格事件。
- **第 7 步（事件队列）**：
  - `scan` 只扫描**归属当前幕**的条件事件（`owner_act(e) == cur_act(s)`）；
  - 事件执行到 `advance_act` → 记录 `pending_advance`，**立即结束事件队列**（剩余待执行事件全部丢弃），进入第 7.5 步；
  - 事件执行到 `end_scenario` → 照 C0 原规则跳到第 8 步，此时若有 `pending_advance` 则作废。
- **优先级**（写死）：`end_scenario` 总是优先于换幕。一步之内至多提交一次换幕；由于第 4 步的换幕跳过事件队列、事件队列中的换幕会立即结束队列，同一步不可能出现两个换幕请求。
- **第 7.5 步（换幕提交，新增）**：若 `pending_advance = (act, entry)` 且 `ended is None`：
  1. `rem = max(0, total_steps(旧幕) − s.step)`；`offset` 按第 3.3 节取值；
  2. **投影**：
     - `knowledge`：只保留 `in(新幕)` 中的知识位，其余清零；`seen_knowledge` 不变；
     - progress / items / flags：`in(新幕)` 中的变量保留原值；其余**所有**非档位变量重置为各自的 `initial`；
     - 可带出物：凡是 `exportable` 不为空、本次投影会被重置（不在 `in(新幕)` 中）、且当前数量 > 0 的物品，先把数量加进 `export_bank`，再重置；
     - `tiers` 保留；
     - `used`、`fired`、`edge_prev`：清零（由第 3.6 节，旧幕的行为和事件此后不可再执行；新幕的事件由下一条保证入口处为假）；
  3. `scene = entry`，`return_scene = None`，`step = offset`；`visited += {entry}`；
  4. 不运行事件处理。
- **第 8 步**：`StepLog` 新增字段：
  - `act_advanced: tuple[ActId, ActId, SceneId, int] | None`：（旧幕，新幕，入口场景，偏移）；
  - `modifiers_applied: list[AppliedModifier]`：本步数值层实际生效的修正，取自 `oracle.applied()`（第 5.4 节）。

**入口事件规则**（取代 C0 原 `E_EVENT_AT_INIT`）：对每个开局状态 `s0(c)`（第 6.1 节），以及搜索中出现的每个换幕后状态，归属其当前幕的任何条件事件的 `when` 都不成立。前者为 V3 `E_EVENT_AT_INIT`（开局状态无需搜索即可得到，对全部开局逐个检查），后者为 V4 `E_EVENT_AT_ENTRY`。`edge_prev` 在这些状态上因此恒为 false。

**纯展示引理**（C0 第 9.2 节）：在满足上述两条规则的剧本中，纯展示行为的后继状态与原状态的 `logical_key` 相同。M1 的单元测试必须覆盖：多个开局、换幕后的入口状态。

**状态的全序**：非展示转移满足 `(order(cur_act(s′)), s′.step) > (order(cur_act(s)), s.step)`（字典序）。所有倒序动态规划按这个键从大到小处理（取代 C0 第 12.2 节"按 step 从大到小"）。

### 4.3 初始状态（取代 C0 第 9.2 节）

```
EntryContext { hooks: frozenset[HookId], erosion_band: int | None }
entry_contexts(sc) -> list[EntryContext]
initial_state(sc, idx, ctx: EntryContext) -> State
```

- `entry_contexts(sc)`：
  - `hooks` 取 `entry_hooks` 的全部子集。**当前 `max_hooks ≤ 1`**，即 `{∅}` 或 `{∅, {h}}`。`max_hooks` 放宽到 > 1 之前，L1 必须先补"多钩子的合法组合规则"（同标签共享、实例分配）。
  - `erosion_band`：剧本没有 `entry_binding` 时为 `None`；有时取 0、1、2。（当前 `max_entry_bindings = 0`。）
  - 列表顺序写死：先按 `erosion_band` 升序（None 视为最小），再按 hooks 大小升序，再按 hook ID 字典序。**第一个元素是基线开局 `c0`**（无钩子、侵蚀为 None 或 0）。
- `initial_state(ctx)`：在 C0 原规则基础上，`ctx.hooks` 中每个钩子的 `grants_item` 数量设为 1；有 `entry_binding` 时该变量的档位设为 `ctx.erosion_band`；`seen_knowledge = 0`；`export_bank` 全 0；`hook_spent = 0`。
- 原 `initial_state(sc, idx)` 保留为 `initial_state(sc, idx, entry_contexts(sc)[0])` 的简写。

### 4.4 可运行的剧本（新增）

- `RunnableScenario`（Protocol）：M1 与 `build_index` 只读取 `Scenario` 中运行所需的字段（`meta`、`qualities` 中除 `fact_refs`/`note` 外的部分、`structure` 中除 `archetype_data` 外的部分、`scenes`、`events`、`endings`、`overlays`、`codex_entries`）。`Scenario` 与 `PlayScenario`（第 9 节）都满足它。
- M1 的所有函数签名中的 `sc` 改为 `RunnableScenario`。M1 不得读取 `truth`、`archetype_data`、`narration_seed`、`spoiler_terms`。

---

## 5. 数值层（修改 C0 第 10、13.4 节）

### 5.1 角色参数与构造

```
NumericModifier =
  | CheckShift { tag: RequirementTagId, levels: 1 | 2 }
  | CostDamp   { cost_class: CostClass }                 # 把一次代价的强度降一级
  | DispShift  { disp_class: DispClass, levels: 1 }
ModifierInstance { source: CatalogItemId, slot: int, modifier: NumericModifier, uses: int | None }
                 # uses 为 None 表示被动；slot 是携带槽位序号 0..CARRY_SLOTS−1
ActorProfile { proficiency: tuple[int, ...],             # 按 C0 第 13.3 节标签表顺序，8 项，各 0..PROF_MAX
               modifiers: tuple[ModifierInstance, ...],  # 按 (slot, 在该道具 numeric 列表中的下标) 排序
               erosion_band: 0 | 1 | 2 }
BASELINE_PROFILE = ActorProfile((1,)*8, (), 0)
oracle_factory(seed: int, profile: ActorProfile) -> Oracle      # 取代 C0 第 11.3 节的 Callable[[int], Oracle]
```

- `ActorState` 不变（只有 `tiers`），M1 的 `step` 签名不变。
- 穷举预言机（`successors` 内部）与角色参数无关。

### 5.2 询问字段（C0 第 10 节）

```
CheckQuery        { tag, risk, allowed, actor, source }                       # 不变
CostQuery         { var, intensity, actor, source, cost_class: CostClass, saturated: bool }
DispositionQuery  { var, direction, intensity, actor, source, disp_class: DispClass,
                    beneficial: bool, saturated: bool }
```

- 由 M1 从剧本填入：`saturated` = 代价已在最高档；态度在 up 方向已在最高档、或在 down 方向已在最低档。`beneficial` = `(direction == up) == (polarity == positive_up)`。

### 5.3 概率公式（取代 C0 第 13.4 节，写死）

记 `n = |allowed|`，`ε = EPSILON`，`clamp(x, a, b) = min(max(x, a), b)`。

**检定**：
1. `n == 1`：返回唯一结果，**不消耗随机数**，修正不生效、不扣次。
2. `lvl = proficiency[tag] − 1 + Σ(生效的 CheckShift[tag].levels)`（熟练度 1 为基准，基线角色的成功率等于原表）。
3. `p_s = clamp(BASE[risk] + PROF_STEP × lvl − EROSION_STEP × erosion_band, ε, 1 − (n−1)ε)`，`BASE`：low 0.85、mid 0.65、high 0.45、extreme 0.25。
4. `rest = 1 − p_s`（此时 `rest ≥ (n−1)ε`）：
   - `n == 2`：另一个结果取 `rest`；
   - `n == 3`：`p_f = ε + (rest − 2ε) × 2/3`，`p_p = ε + (rest − 2ε) × 1/3`。
5. 不再做截断后归一化。每项 ≥ ε、总和为 1 由构造保证。
6. 每次询问恰好消耗一次 `rng.random()`，按规范顺序累积区间取值（不变）。

边界验算（契约测试必须包含）：
- low、`lvl = 0`、band 0、n = 3：`p_s = 0.85`，`p_f = 0.05 + 0.05×2/3 ≈ 0.08333`，`p_p ≈ 0.06667`。
- low、`lvl = 1`：`raw = 0.93`，上限 0.90 → `p_s = 0.90`，`p_f = p_p = 0.05`。
- extreme、`lvl = −1`、band 2：`raw = 0.25 − 0.08 − 0.10 = 0.07` → `p_s = 0.07`；n = 3 时 `rest = 0.93`，`p_f = 0.05 + 0.83×2/3 ≈ 0.60333`，`p_p ≈ 0.32667`。
- **与 Phase 0 的差异**：基线角色、n = 2 时概率与原表完全相同；n = 3 时 failure / partial 的分配改变（原 low：0.10 / 0.05）。迁移后的《沉钟镇》需要重跑模拟指标并记录变化。

**代价**：
1. `intensity' = intensity`；若存在生效的 `CostDamp[cost_class]`（见 5.4），`intensity' = 降一级(intensity)`。
2. `p = clamp(ADV[intensity'] + EROSION_STEP × erosion_band, ε, 1 − ε)`；`ADV`：light 0.30、mid 0.55、heavy 0.80。
3. 返回 1 的概率为 `p`（不变：恰好一次 `rng.random()`，值 < p 返回 1）。

**态度**：
1. `shift = Σ(生效的 DispShift[disp_class].levels)`。
2. `beneficial` 为真：`p = ADV[intensity] + DISP_STEP × shift − EROSION_STEP × erosion_band`；为假：`p = ADV[intensity] − DISP_STEP × shift + EROSION_STEP × erosion_band`。
3. `p = clamp(p, ε, 1 − ε)`，随机数规则同代价。

### 5.4 修正何时生效、何时扣次（写死）

- **匹配**：`CheckShift` 匹配同标签的检定询问；`CostDamp` 匹配同类别的代价询问；`DispShift` 匹配同类别的态度询问。
- **前置**：检定 `n == 1`、代价或态度 `saturated == True` 时，任何修正都不生效、不扣次。`CostDamp` 还要求 `intensity > light`。
- **顺序**：按 `ActorProfile.modifiers` 的顺序逐个考察匹配的修正。被动修正（`uses is None`）一律生效。消耗型修正（`uses > 0`）：只有当"加上它"会改变截断后的概率时才生效，生效即 `uses −= 1`；`uses == 0` 的视为不存在。
- 同一次代价询问最多只有一个 `CostDamp` 生效（强度只降一级）。
- 修正状态（各实例剩余次数）是数值层的内部状态，不进剧本状态；它不改变任何询问的支撑集合，因此不影响校验器的证明。
- 新增 Protocol 方法：`Oracle.applied() -> tuple[AppliedModifier, ...]`，返回自上次调用以来生效的修正并清空；`AppliedModifier { source: CatalogItemId, slot: int, query_key: QueryKey, uses_left: int | None }`。穷举预言机恒返回空。`Oracle.numeric_state() -> tuple[int | None, ...]` 返回各实例剩余次数，供存档断言。

### 5.5 契约测试（扩展 C0 第 10 节）

对全部 `risk × n × lvl ∈ [−1, 8] × band ∈ {0,1,2}`，以及代价、态度的全部 `intensity × shift ∈ [0, 3] × band × beneficial`：支撑集合等于声明集合；每项 ≥ ε；总和为 1（误差 1e-9）。另测第 5.4 节的扣次规则。

---

## 6. 校验（修改 C0 第 12.2 节，M2）

### 6.1 状态图

- 搜索从全部开局状态 `{initial_state(c) : c ∈ entry_contexts(sc)}` 出发，状态图 G 取并集。换幕已在 `step` 内完成投影，所以换幕转移的后继就是下一幕的入口状态，G 仍是一张普通的图。
- **按幕分解**的含义是：投影让不同历史在幕边界合并，每幕的状态数各自计数。不需要分幕的特殊搜索；倒序动态规划按第 4.2 节的全序处理即可。
- **预算**：`state_budget_per_act` 按"当前幕为 k 的状态数"分别计数（合成状态计入其所在幕）；`edge_budget_per_act` 按"出发状态的当前幕为 k 的边数"计数。任一超限 → 中止，报 `E_STATE_BUDGET` / `E_EDGE_BUDGET`，附幕 ID。
- **正确性前提**：投影之所以精确，依赖第 3.6 节的作用域规则与第 4.2 节"只扫描当前幕的事件"。第 10 节的分幕对照测试负责验证这一点。

### 6.2 各项检查在哪张图上做（写死）

记 `R(c)` = 从 `initial_state(c)` 出发的可达集；`R0 = R(c0)`；`R∪` = 全部可达集。

| 检查 | 范围 |
|---|---|
| `E_NO_SAFE_ENDING` | **每个** c：`initial_state(c) ∈ safe_win` |
| `E_TRUE_END_UNREACHABLE` | **每个** c：从 `initial_state(c)` 可达某个 type 为 `true_end` 的终止状态（用户已确认：只检查开局时） |
| `E_EVENT_AT_INIT` | 每个 c 的开局状态 |
| `E_EVENT_AT_ENTRY`、`E_FAULT_REACHABLE`、`E_DOOM_UNCONTROLLED` | `R∪` |
| 死代码（`E_DEAD_SCENE`、`E_DEAD_ACTION`、`E_GREY_FOREVER`、`E_DEAD_EVENT`、`E_DEAD_ENDING`、`W_DEAD_DISPLAY`） | `R∪`。另报 `W_HOOK_EXCLUSIVE`：只在 `R∪ \ R0` 中出现过的行为与事件（钩子独占内容，供人工确认） |
| `E_CP_UNINFERABLE`、`E_CP_MID_NO_EFFECT` | `R0` |
| 冗余度（`E_REDUNDANCY`、`E_REDUNDANCY_FINAL`）：途径有效性只统计出发状态在 `R0` 中的转移 | `R0` |
| `clock_pressure`、`luck_dependency`、`safe_min_turns` | 基线开局 `c0` |
| 文本门禁（`text_usage` 与 `E_SPOILER_TERM`、死变体） | `R∪` |

### 6.3 性质算法的修改

- **安全终点**：`ended` 的结局 `meta.outcome ∈ SAFE_OUTCOMES`。`safe_win` 的初始集合、`NonDoomed` 的起点、`dist_safe` 的目标都改用安全终点。验收用例：唯一确定出口是 `hidden` 且 outcome 为 `dead` 的剧本，必须报 `E_NO_SAFE_ENDING`。
- **注定转移分类**（C0 第 12.2 节）增加跨幕规则。对边 `s → s′`（s ∉ doomed，s′ ∈ doomed）：
  - 若该边**没有换幕**：沿用 C0 原规则（还原 `r.step = s.step`）。
  - 若该边**换幕**（`act_advanced` 非空）：令 r = s′ 但 `r.step = 0`（新幕最优入口偏移）。r 不注定 → 超时型；否则 → 结构型（要求有征兆或 `maxturns(s′) ≤ DOOM_TURN_LIMIT`）。r 的处理同 C0 原"合成状态"规则，计入新幕的预算。
  - 征兆判定不变；换幕事件本身不算征兆。
- **`dist_act_true`**（新增，存入 `Analysis`）：合作 oracle 下，从 s 出发、**只经过当前幕的状态**，到达以下任一目标的最少耗时：① type 为 `true_end` 的终止状态；② 一条换幕转移，且其后继 `∈ dom(dist_true)`。到不了的状态不入表。
- **`clock_pressure`**（取代 C0 第 13.2 节口径）：对每一幕 k，令 `E_k` = `R0` 中当前幕为 k、且是开局状态或换幕后继、且 `∈ dom(dist_true)` 的状态。`cp_k = min_{e ∈ E_k} (e.step + dist_act_true[e]) / total_steps(k)`。`clock_pressure = max_k cp_k`（`E_k` 为空的幕跳过）。单幕剧本与 C0 原口径相同。
- `dist_true`、`dist_safe`、`luck_dependency`、`maxturns`、`reach_scenes`、`reach_events` 定义不变，自然跨幕。

### 6.4 `Analysis`（修改 C0 第 11.4 节）

- `Analysis` 改为**只读 Protocol**，以访问方法代替公开的 Mapping，内存布局由 M2 自定（裁定稿第 2.5 节要求压缩）：

```
class Analysis(Protocol):
    state_count: int                                   # R∪ 的大小
    act_state_counts: tuple[int, ...]                  # 按幕
    entry_keys: tuple[tuple[EntryContext, LogicalKey], ...]   # 各开局，顺序同 entry_contexts
    baseline_reach: Callable[[LogicalKey], bool]       # 是否 ∈ R0
    def keys(self) -> Iterable[LogicalKey]: ...
    def state(self, k: LogicalKey) -> State: ...       # 显示字段无意义，不得读取
    def edges(self, k: LogicalKey) -> Sequence[Edge]: ...
    def menu(self, k: LogicalKey) -> Sequence[MenuItem]: ...
    def dist_true(self, k) -> int | None: ...
    def dist_safe(self, k) -> int | None: ...
    def dist_act_true(self, k) -> int | None: ...
    def reach_scenes(self, k) -> frozenset[SceneId]: ...
    def reach_events(self, k) -> frozenset[EventId]: ...
    text_usage: Sequence[TextUsage]
    path_usage: Sequence[PathUsage]                    # 只含 R0 中的统计（6.2）
```

- `Edge` 新增 `advanced: bool`。
- 插件、M3、M12a 必须改为调用这些方法。原 `s0` 字段由 `entry_keys[0][1]` 取代。

### 6.5 新增与修改的错误码（汇总）

| 码 | 层 | 含义 |
|---|---|---|
| `E_SUPPORT_EMPTY` | V1 | 结论的证据组为空 |
| `E_SEED_RANGE` | V1 | 种子超出 0..2⁵³−1 |
| `E_TEXT_EMPTY` | V1 | journal 等必填文本为空 |
| `E_OFFSET_DEF` | V2 | 入口偏移表不合法 |
| `E_ADVANCE_TAGS` | V2 | 含 `advance_act` 的结果块或事件带 tags |
| `E_ACT_SCOPE` | V3 | 第 3.6 节 |
| `E_ACT_ADVANCE` | V3 | 第 3.5 节 |
| `E_ENDING_META` | V3 | 第 3.4 节 |
| `E_HOOK_DEF` | V3 | 第 3.4 节 |
| `E_QUERY_LIMIT` | V3 | 第 1 节 C5 |
| `E_EVENT_AT_INIT` | V3 | 改为对每个开局检查 |
| `E_EVENT_AT_ENTRY` | V4 | 第 4.2 节 |
| `E_BRANCH_BUDGET` / `E_EDGE_BUDGET` | V4 | 第 1 节 C5、第 6.1 节 |
| `E_METRIC_MISSING` | V4 | 启用的指标没有数值 |
| `E_METRIC_UNKNOWN` | LOAD | 指标配置含未知名称 |
| `W_HOOK_EXCLUSIVE` | V4 | 钩子独占内容 |
| `E_TEXT_LENGTH` | TEXT | 第 7 节 |
| `E_REPLAY_DIVERGED` | LOAD | 存档重放与记录不一致（第 8.3 节） |
| `F_ACT_ADVANCE` | 运行时故障 | 第 3.5 节 |

`E_SCHEMA_VERSION` 改为第 0 节的规则。`E_CLOCK_END_UNBOUND`、`E_TIMEOUT_OMEN_MISSING`、`E_INTERRUPT_EXIT`、`E_EFFECT_AFTER_END`、`E_TIER_DEF`、`E_STRUCTURE`、`E_DIM_LIMIT` 的含义按本文扩展。

---

## 7. 文本（修改 C0 第 7 节与编译器设计 TEXT 门禁）

- 新增文本位 `<knowledge_id>/journal`（`variant_index` 恒为 0）。它不在 `text_usage` 中统计适用状态。防剧透：只允许出现该知识自身 `fact_refs` 所对应事实的 `spoiler_terms`；其余事实的 `spoiler_terms` 一律禁止（`E_SPOILER_TERM`）。
- **跨幕防剧透**（M12a，`E_SPOILER_TERM` 扩展）：第 k 幕的任何文本中，若出现某事实 F 的 `spoiler_terms`，则 F 必须被 `vis(k)` 中某个知识的 `fact_refs` 引用（在原有 `min_knowledge` 规则之上另加的静态约束）。
- **字数上限**（M12a 静态检查，`E_TEXT_LENGTH`；按字符计，不含空白）：

| 文本位 | 上限 |
|---|---|
| 选项文字 | 24 |
| 行为结果文本、事件文本（每个变体） | 120 / 100 |
| 场景首访 / 重访（每个变体） | 220 / 80 |
| 叠加段落 | 80 |
| 笔记本条目 | 60 |
| 结局文本 | 600 |

- **单回合字数**：M3 的指标 `turn_chars_p95`（hard，max 350）：贪心探索型全部回合 `render_turn` 输出的字符数 p95（最近秩法）。原"所有可达组合下最大 ≤ 600"删除。

---

## 8. 元层契约（新增 `contracts/meta.py`）

本节定义数据结构与确定性规则；具体数值放在 `MetaConfig`（默认值见元层第 5 节），属于契约的一部分，改动需升次版本。

### 8.1 目录

```
CatalogItem { id: CatalogItemId, name, description, tags: list[ItemTag], kind: ItemKind,
              numeric: list[NumericModifier], uses: int | None, price: int | None, rarity: Rarity }
              # kind == consumable ⇔ uses 为正整数
Catalog     { version: str, items: list[CatalogItem] }     # 冻结为 catalog/<version>.frozen.json（JCS + SHA-256）
```

- 目录只增不删；停止投放用 `price = None`。新遗物只在剧本冻结时、以事务方式写入新版本目录（写临时文件后 `os.replace`）。

### 8.2 角色档案与携带

```
ItemInstance { instance_id: str, item: CatalogItemId, uses_left: int | None }
Profile { schema_version, profile_id, created_at, name,
          proficiency: tuple[int, ...],          # 8 项
          proficiency_xp: tuple[int, ...],       # 8 项
          erosion: int (0..E_MAX), points: int,
          inventory: list[ItemInstance], carry: list[str],   # carry：instance_id，≤ CARRY_SLOTS，顺序即槽位
          codex: list[CodexId], status: "active" | "retired",
          settings: { hardcore: bool = False } }
WorldLedger { schema_version,
              main_arc: int,
              first_clears: set[tuple[str, EndingId]],        # (Meta.id, 结局)
              first_true: set[str],                           # Meta.id
              xp_claimed: set[tuple[str, ActionId]],          # (Meta.id, 行为)
              settled_runs: set[str] }                        # run_id
```

- 写入一律"临时文件 + `os.replace`"。`WorldLedger` 跨角色共享（世界级）。

### 8.3 存档与重放

```
RunSave { schema_version, run_id, package_sha256, catalog_version, meta_config_sha256,
          profile_at_entry: Profile, entry_context: EntryContext,
          carry_instances: list[ItemInstance], hook_instance: dict[HookId, str],
          oracle_seed: int, actions: list[ActionId], oracle_answers: list[ChoiceTrace], saved_at }
```

- 开局时：`ActorProfile` 由 `profile_at_entry` 与携带实例展开；`hook_instance` 把每个满足的钩子分配给一个携带实例：在 `requires_tag` 匹配的实例中，优先 `kind == consumable` 且 `uses_left > 0` 的，同类按槽位顺序取第一个；没有消耗型时取被动型。
- **读档**：用 `oracle_factory(oracle_seed, ActorProfile)` 构造数值层，从 `initial_state(entry_context)` 依次执行 `actions`；每步把实际 trace 与 `oracle_answers` 对比，不一致 → `E_REPLAY_DIVERGED`（提示规则或版本已变化）。重放后数值层的随机流位置与修正次数自然恢复。`allow_reroll_on_load` 删除。
- 同一 `run_id` 的多个存档位共享一次结算（8.4）。
- `oracle_seed` 在开局时生成，取法实现自定；之后只从存档读取。

### 8.4 结算 `settle(run, logs, final_state, ending | ABANDON, package, profile, ledger, config) -> SettlementResult`

`logs` 是本局全部 `StepLog`（由存档重放得到）。

确定性纯函数。`run_id ∈ ledger.settled_runs` 时返回"已结算"且不做任何修改（幂等）。规则写死如下，数值取自 `MetaConfig`：

1. **结局元数据**：正常结局取 `ending.meta`；放弃副本按 `outcome = lost, reward = none` 处理，不记首通。
2. **关键知识比例** `k = |seen_knowledge ∩ key_knowledge_ids| / |key_knowledge_ids|`（`key_knowledge_ids` 为空的调查剧本在冻结前被拒绝，`E_STRUCTURE`）。
3. **积分**：`raw = BASE_R[reward] × DIFF_MULT[difficulty] × (0.3 + 0.7k)`；若 `(Meta.id, ending) ∉ first_clears`，得 `raw` 并登记；否则得 `REPEAT_RATIO × raw`。type 为 `survive` 且 `k == 0` 时积分为 0。四舍五入取整。
4. **侵蚀**：`Δ = Σ_{meta_binding 变量} max(0, 结局档位 − 开局档位) + OUTCOME_EROSION[outcome]`（`escaped` 0、`escaped_wounded` 1、`dead` 3、`lost` 3）。`erosion = min(E_MAX, erosion + Δ)`。
4b. **休整**：outcome ∈ SAFE_OUTCOMES 且 `difficulty` 的序号（D1 = 1 … D4 = 4）≥ `rating(profile_at_entry)` → `erosion = max(0, erosion − REST_RELIEF)`，在第 4 步之后执行。`rating(p) = clamp(1 + (Σ proficiency − 8) // 4, 1, 4)`。
5. **退场**：`settings.hardcore` 为真且 `erosion ≥ E_MAX` → `status = retired`，按元层第 2.2 节的高压模式传承。为假时侵蚀封顶，不退场。
6. **道具**：
   - 消耗：数值层报告的各实例剩余次数写回；对 `consume_on_use == True` 且 `hook_spent` 对应位为 1 的钩子，`hook_instance` 指向的携带实例若为消耗型则 `uses_left −= 1`（被动型不受影响）。`uses_left == 0` 的实例删除。
   - 遗失：outcome ∈ {dead, lost} → 在携带实例中、稀有度不是 `relic` 的里面，用 `Random(stable_hash(run_id, "loss"))` 均匀抽取 1 件删除；没有则不删。
   - 带出：outcome ∈ SAFE_OUTCOMES → 对每个 `exportable` 物品，数量 = `export_bank` 中的值 + 结局状态的数量，每 1 个生成一个目录实例。目录稀有度为 `rare` 或 `relic` 的，只有结局 type 为 `true_end` 或 `hidden` 时才带出。
7. **熟练度经验**：对本局每一步，若该步有检定、结果为 success、`knowledge_after_action ≠ knowledge_before_action`（有新知识），且 `(Meta.id, action) ∉ xp_claimed`：该检定标签 `xp += 1` 并登记。每个标签每局最多 `XP_CAP_PER_RUN`。`xp` 达到 `XP_PER_LEVEL[当前档]` 时升一档（不超过 `PROF_MAX`），余量清零。
8. **主线与档案**：type 为 `true_end` 且 `Meta.id ∉ first_true` → `main_arc += 1` 并登记。`codex_entries` 中 `unlock_on` 含本结局的，加入 `codex`。
9. 写入 `settled_runs`。全部修改在一次原子写入中完成。

`SettlementResult` 列出每一项的变化，供结算界面显示。

### 8.5 MetaConfig

```
MetaConfig { BASE_R: dict[RewardClass, int], DIFF_MULT: dict[Difficulty, float], REPEAT_RATIO: float,
             XP_CAP_PER_RUN: int, XP_PER_LEVEL: tuple[int, ...],
             HEAL_BASE: int, HEAL_STEP: int, HEAL_CAP: int, REST_RELIEF: int,
             TRAIN_COST: tuple[int, ...], NEW_CHARACTER_POINTS: int, NEW_CHARACTER_SINGLE_MAX: int,
             HARDCORE_KEEP_POINTS_RATIO: float, backgrounds: list[Background] }
Background { id, name, description, proficiency_delta: tuple[int, ...], extra: NumericModifier | CatalogItemId | None }
```

- 侵蚀分段（写死）：`erosion_band = 0（0–3）| 1（4–6）| 2（7–10）`。

---

## 9. 发行投影（新增）

```
PlayScenario   # Scenario 去掉：truth、archetype_data、全部 narration_seed、全部 spoiler_terms、
               # KnowledgeDef.fact_refs 与 note、各变量的 note
PlayPackage { play: PlayScenario, key_knowledge_ids: tuple[KnowledgeId, ...],
              source_sha256: str, sha256: str }
project_for_play(frozen: FrozenScenario) -> PlayPackage
```

- `key_knowledge_ids` = `key_knowledge(sc)`，按 `index.knowledge_ids` 顺序。
- `codex_entries` 保留在 `PlayScenario` 中；运行时只在解锁后展示。
- 哈希规则同冻结剧本。M11 只加载 `PlayPackage`。

---

## 10. 分幕对照测试（硬门禁）

- M1 提供**仅供测试**的内部开关 `_projection: bool = True`。为 False 时，第 7.5 步只做"scene / return_scene / step / visited"的切换，**不清零、不重置任何其他字段**。
- 验收夹具 `fixtures/acts/`：至少一份两幕小样，覆盖：两个入口场景（其中一个必死）、隐藏死亡结局、跨幕无征兆必败、钩子开局、可带出物、入口偏移的三个档位。
- 对夹具分别以 `_projection=True` 与 `False` 运行 M2 与 M3，逐项比对：每个开局的 `safe_win`、真结局可达性、`dist_true`、`dist_safe`、`luck_dependency`、注定转移分类、`path_usage`、`text_usage` 的 `min_knowledge`、故障轨迹，以及固定种子下的模拟记录。**全部一致**才算通过。（关闭投影时状态数会更大，这是预期。）

---

## 11. 规模档配置（取代 C0 第 13.1 节）

```
ScaleConfig {
  tier; acts: (int, int); scenes: (int, int); actions: (int, int)          # scenes / actions 为全剧本
  ticks_per_act: (int, int); max_steps_per_act: int
  max_tiered_vars                                                           # 全剧本
  max_irreversible_flags; max_reversible_flags; max_effectful_once          # 每幕（按 owner_act 计）
  max_knowledge; max_knowledge_per_act                                      # 全剧本 / 每幕的 vis(k) 中的知识数
  max_interface_vars; max_hooks; max_entry_bindings
  state_budget_per_act; edge_budget_per_act; max_step_branches
  redundancy_key; redundancy_final; min_choice_points
}
```

| 字段 | small | medium |
|---|---|---|
| acts | (1, 1) | (3, 4) |
| scenes / actions | (8, 12) / (60, 100) | (20, 30) / (200, 300) |
| ticks_per_act / max_steps_per_act | (4, 6) / 24 | (4, 6) / 18 |
| max_tiered_vars | 2 | 3 |
| 每幕 不可逆 / 可逆 flag / 有效果 once | 8 / 4 / 12 | 8 / 2 / 6 |
| max_knowledge / max_knowledge_per_act | 25 / 25 | 60 / 12 |
| max_interface_vars | 0 | 5 |
| max_hooks / max_entry_bindings | 1 / 0 | 1 / 0 |
| state_budget_per_act / edge_budget_per_act | 1,000,000 / 4,000,000 | 1,000,000 / 4,000,000 |
| max_step_branches | 256 | 256 |
| redundancy_key / redundancy_final | 2 / 3 | 3 / 3 |
| min_choice_points | 2 | 3（另要求：至少 1 个 mid 抉择点满足 `E_CP_MID_NO_EFFECT` 的条件时，两候选 `reach_scenes` 的差集中含有属于后续幕的场景；不满足报 `E_CP_COUNT`） |

- 设计目标：每幕 ≤ 150,000 状态（软指标 `act_states_max`，max 150,000）。硬上限仍是 `state_budget_per_act`。
- large 列删除，Phase 3 需要时再定。
- `E_DIM_LIMIT` 按上表的"全剧本 / 每幕"口径检查。
- 关键知识冗余度阈值 ≤ 3（C0 第 8.9 节的三元组枚举不变）。难度 D1 不再 "+1"（见元层第 13 节）。

---

## 12. 模拟与指标（修改 C0 第 13.2、13.5 节）

- **角色**：M3 对三个角色各跑 `sim_runs` 局：基线 `BASELINE_PROFILE`、弱角色（熟练度全 0、无修正、band 2）、强角色（熟练度全 3、携带满足全部钩子的道具：对应开局取含全部钩子的 c）。弱、强角色使用 `entry_contexts` 中对应的开局。
- **硬指标在基线角色、基线开局上计算**（C0 原表全部指标）。额外硬门槛：弱角色 `informed_true_rate ≥ 0.30`；强角色 `knowledge_gap ≥ 0.25`。
- **`due(cp)`**（取代 C0 第 13.5 节）：只考虑 `cp.scene` 属于当前幕的抉择点。条件 (b) 改为 `total_steps(cur) − s.step ≤ dist_act_true(s) + steps_per_tick(cur)`；`dist_act_true(s)` 为 None 时，(b) 取 `completed_ticks(s) ≥ ticks(cur) − 1`。
- **静态场景图**：只含 normal 场景与本幕内的 `move_to` 边；跨幕由 `advance_act` 完成，不进场景图。`seek` 的导航不跨幕。
- **每局步数上限**：`Σ_k total_steps(k) + 幕数` 个耗时回合。
- **撤离型策略**（新增，`evacuate`）：选使 `min over 分支 (time_cost(a) + dist_safe(s′))` 最小的行为，平局取声明顺序；都不可达安全终点时按声明顺序取第一个。只用于 `survive_floor_ratio`。
- **`survive_floor_ratio`**（soft，Phase 1 只报告，不设阈值）：撤离型在基线角色下按 `settle` 规则得到的期望积分（视为首通）÷ 知情型的期望积分（视为首通）。知情型零真结局样本时报告"无法计算"（数值为 NaN，不触发 `E_METRIC_MISSING`）。
- **新指标**：`turn_chars_p95`（hard，max 350，第 7 节）；`act_states_max`（soft，max 150,000，来自 `Analysis.act_state_counts`）。
- `RunRecord` 新增 `profile: str`、`entry_context: EntryContext`、`final_seen_knowledge: int`、`final_export_bank: tuple[int, ...]`。

---

## 13. 流水线草案（修改 C0 第 14 节，仍为草案）

- `GenSpec` 增加 `difficulty`、`world_anchors`（≤ 2）、`content_prefs`（禁用母题列表）。
- `MacroPlan.acts`：每幕包含 `time`、`clock` 规划、`entry_scenes`、`entry_offset`、`interface_plan`（接口变量及其用途：后续推理 / 事件条件 / 文本）、本幕拥有的全局变量。
- `MacroPlan.endings: list[EndingDecl]` 中每个结局带 `meta`。
- `MacroPlan` 增加 `entry_hooks`、`codex_plan`。
- 生成器约束：每幕知识数 ≤ `max_knowledge_per_act`；接口 ≤ `max_interface_vars`；在 G5.5 之前用每幕状态计数做早期检查。

---

## 14. 生产与消费对照表的增补（C0 第 17 节）

| 模块 | 需要的数据 | 提供方 |
|---|---|---|
| M1 | 归属幕、每幕时钟、可带出物下标 | `ScenarioIndex`（C0） |
| M1 | 生效的修正 | `Oracle.applied()`（M13） |
| M1 | 代价类别、态度类别与极性、是否饱和 | `TieredDef`（剧本）+ 实时档位 |
| M2 | 开局集合 | `entry_contexts`、`initial_state(ctx)`（C0 / M1） |
| M2 | 换幕转移 | `StepLog.act_advanced` |
| 插件 | 基线可达集 | `Analysis.baseline_reach` |
| M3 | 角色参数 | `ActorProfile`、`oracle_factory(seed, profile)`（M13） |
| M3 | 本幕距离 | `Analysis.dist_act_true` |
| M3 | 结算（`survive_floor_ratio`） | `settle`（meta.py） |
| M11 | 发行包 | `PlayPackage`、`project_for_play` |
| M11 | 笔记本 | `State.seen_knowledge` + `KnowledgeDef.journal` |
| M11 | 修正反馈角标 | `StepLog.modifiers_applied` |
| M11 | 存档、读档、结算 | `RunSave`、`settle`、`WorldLedger`（meta.py） |
| M11 | 恢复回顾 | 动作日志 + `StepLog`（重放得到） |
| 结算 | 关键知识集合 | `PlayPackage.key_knowledge_ids` |
| 结算 | 可带出物 | `State.export_bank` + 结局状态 `items` |
| 结算 | 修正剩余次数 | `Oracle.numeric_state()` |
| 主神空间 | 档案条目 | `PlayScenario.codex_entries` |

---

## 15. rc4 实现验收（增补 C0 第 15 节）

1. 第 1 节 C1–C6 各有回归测试，复现脚本见 `gpt-review.md` 附录；修复后行为符合第 1 节。
2. 第 0 节迁移：《沉钟镇》与 F1 迁移后通过 V1–V4，且除第 5.3 节说明的三分支概率外，校验结果与迁移前一致。
3. 第 5.5 节数值层契约测试。
4. 第 4.2 节纯展示引理测试覆盖多开局与换幕入口。
5. 第 10 节分幕对照测试通过。
6. `settle` 的单元测试覆盖：首通与重复、`survive` 且 `k == 0`、放弃、死亡遗失（不丢遗物）、带出的稀有度限制、经验上限与去重、主线去重、幂等（同一 `run_id` 结算两次）。
7. 存档测试：中途保存、读档，再执行下一次检定，与不中断连续运行的结果完全一致。
