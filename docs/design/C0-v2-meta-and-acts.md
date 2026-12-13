# C0 契约 2.0 修订：元层、分幕与 Phase 0 缺陷修复

> 状态：**契约 2.0 已冻结（2026-12-13，git 标签 `contracts-2.0`）**，正文为第 7 版草案（rc7）经 L1 审签后的定稿。原文件名为 `C0-v2-meta-and-acts.md`，冻结后改为现名。
> 依据：[`L1-review-rulings.md`](L1-review-rulings.md)（裁定稿）。本文历经 Gemini 一轮、GPT 四轮外部审查（问题编号 F1–F30、N01–N30、D01–D11），审查报告已在冻结后从仓库删除，可在标签 `contracts-2.0` 中查阅（`git show contracts-2.0:docs/design/<文件名>`）。各轮问题的去向见第 16–18 节。设计说明见 [`L1-meta-layer-and-product.md`](L1-meta-layer-and-product.md) v0.3（下称"元层"）。
> **契约与验收的分工（rc6 起）**：本文只写会改变判决、状态或结算结果的规则。纯实现细节（数据结构、日志字段、错误排序、类型白名单、恢复流程的具体步骤等）写进 [`C0-v2-acceptance-backlog.md`](C0-v2-acceptance-backlog.md)，由 L1 编入对应模块任务书作为验收测试；本文只保留一句原则并引用该清单的条目号（形如 〔验收 A3〕）。
> **效力**：本文是 [`C0-contracts-spec.md`](C0-contracts-spec.md)（下称"C0"）的规范性修订。与 C0 冲突时以本文为准；本文未提到的 C0 条款继续有效。C0 中被本文修改的章节已在标题处加注。
> **冻结范围**为第 0–12、14–18 节；元层数值（MetaConfig 默认值）按裁定稿第 8.1 节建议值冻结，试玩后按规则版本号升级调整。第 13 节（流水线）仍是草案，Phase 1A 开工前单独冻结。
> 写法：凡是"写死"的规则，两个实现者照着写必须得到同样的结果；有意留给实现的部分会明确写"实现自定"。

---

## 0. 版本与迁移

| 项 | 规则 |
|---|---|
| `CONTRACTS_VERSION` | `"2.0.0"` |
| `Meta.schema_version` | 格式 `"<主>.<次>"`：V1 对整个字符串做全匹配 `^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$`，仅 ASCII 数字，无前导零、无空白与换行；按整数比较。加载：主版本必须为 `2`，次版本 ≤ 当前代码支持的次版本（当前只支持 `2.0`），否则 `E_SCHEMA_VERSION` |
| 次版本变更 | 只允许增加带默认值的可选字段。**哈希按写入时的版本校验**：先用写入版本的模型规范化该载荷的哈希范围（剧本只含 `scenario`）并校验，校验通过后才补新默认值。"原字节"指该哈希范围的 JCS 字节，不是整个文件 |
| 主版本变更 | 必须提供迁移函数，放在 `contracts/migrations/` |
| 数值规则版本 | `MetaConfig`、目录各有独立版本号（第 8 节），与 schema 版本分开 |

### 0.1 1.0 → 2.0 迁移

```
MigrationSupplement { schema: "aimud.migration_supplement/1", from_version: "1.0", to_version: "2.0",
                      scenario_id: str,               # 必须等于 1.0 剧本的 Meta.id
                      source_sha256: str,             # 必须等于 1.0 剧本 scenario 的 JCS SHA-256
                      note: str = "",                 # 人读备注，不参与迁移
                      merge_acts_into: ActId, difficulty: Difficulty,
                      tiered: dict[TieredId, {cost_class?, disp_class?, polarity?, meta_binding?}],
                      hidden_endings: dict[EndingId, {outcome, reward_class}],
                      journal: dict[KnowledgeId, str],
                      text_overrides: list[{slot, variant_index, text, reason}],
                      reviewed_by: str, reviewed_at: str }
MigrationResult { scenario: Scenario(2.0), provenance: Provenance, scale: ScaleConfig, metrics: MetricsConfig }
migrate_v1_to_v2(frozen_or_raw_v1, supplement, supplement_bytes, *, old_scale, old_metrics,
                 validator_version: str, migrated_at: str) -> MigrationResult
```

规则（写死）：
0. **补录严格校验**（失败报 `E_SCHEMA`，按字段路径列出全部错误，不迁移）：未知字段、重复 JSON 键一律拒绝；`scenario_id`、`source_sha256` 必须与输入剧本一致；`tiered`、`hidden_endings`、`journal` 的键集合必须**恰好等于**剧本中全部档位变量、全部 hidden 结局、全部知识的 ID 集合，各值只含该类型允许的字段；`text_overrides` 的 `slot` 必须存在，`variant_index` 从 0 起、按 1.0 原始变体表定位且在范围内，`(slot, variant_index)` 不重复。补录摘要取补录文件的原始 UTF-8 字节（`supplement_bytes`，含备注与换行）。
1. **输入**：冻结封装先按 1.0 规则校验哈希，再取出 `scenario`；裸剧本直接使用。外部配置（scale、metrics）不在剧本中，单独迁移（第 5 条）。
2. **合幕**：全部场景的 `act` 改为 `merge_acts_into`；`acts` 替换为这一幕（order 0，`interface_vars = []`）。原顶层 `time`、`clock` 移入该幕；`entry_scenes = [start_scene]`；`entry_offset = None`；`goal_text = ""`。
3. **补字段**：
   - 全局（非局部 ID）的非档位变量与全局条件事件：`act = merge_acts_into`；局部变量、局部事件、tick 事件、tier_cross 事件、档位变量不填（第 3.1 节）；
   - 档位变量的 `cost_class` / `disp_class` / `polarity` / `meta_binding` 取 `supplement.tiered`；
   - 结局 `meta`：`true_end → (escaped, standard)`，`survive → (escaped, minor)`，`fail → (dead, none)`，`hidden → supplement.hidden_endings` 的 outcome 与 reward_class；**所有结局** `reward_key = 结局 ID`；
   - knowledge 的 `journal` 取 `supplement.journal`；
   - `Meta.difficulty` 取补录；`Provenance`：冻结封装输入保留其原 provenance 全部字段；裸剧本输入的 `layer_hashes`、`prompt_versions`、`model_ids` 为空、`created_at = migrated_at`（不得编造生成历史）；两者都补 `contracts_version = "2.0.0"`、`validator_version` 与迁移记录（补录文件 sha256、`reviewed_by`、`reviewed_at`）；
   - `text_overrides` 按 slot 与变体下标替换文本；
   - `schema_version = "2.0"`。
4. **缺项即停**：补录中缺少任何必填字段，迁移失败，逐字段列出缺项，不生成冻结文件。`Meta.seed` 超出 `SEED_MAX` 同样失败（历史种子不得静默折位，否则会改变抉择点候选的打乱顺序）。
5. **配置**：正式样本（沉钟镇）的 scale、metrics 使用新版 `small` 与第 12.1 节按难度生成的发行注册表。技术夹具（望乡站）由 `old_scale` 机械转换：原值照搬，新增字段取 `small` 的值，阈值表保持为空。旧配置不得直接套新 Schema 读入。
6. **产物**：`migrate_v1_to_v2` 是纯函数，只返回 `MigrationResult`；冻结（生成新 sha256 的冻结文件）是单独一步，只在 `validate` 全部通过后执行。稳定副本 ID（`Meta.id`）不变；老文件保留。
7. **不能迁移的输入**：旧 `large` 规模档、迁移后超过新规模上限或无法合成一幕的剧本，迁移失败并报原因，旧版保留，不做部分迁移。

**已审核的补录**：`fixtures/micro/migration_v2.json`（望乡站 F1，D1）、`fixtures/handwritten/migration_v2.json`（沉钟镇，D2，含两段超长文本的缩写）。

**回归分层**（取代 rc4"全部测试保持原结果"）：
1. **结构黄金样例**：两份样板迁移后，在旧概率表下逐状态比较菜单、逻辑后继、事件、故障、文本变体选择与第 6 节新旧共有性质，必须与迁移前一致（合幕只改变幕 ID）。比较时排除新增诊断、摘要、配置与被覆盖的正文字符串（GPT 复审已在内存中实测一致：望乡站 41,158、沉钟镇 728,004 个状态）。
2. **数值差异清单**：换用第 5.3 节新概率后重跑模拟，记录各指标的变化，作为新基线，不要求与旧值相同。
3. **新期望**：版本号、错误码、哈希、配置、接口签名，以及第 1 节故意修复的 C1–C6、F13，各自有新的测试期望。第 6 节新增的抉择与菜单保底规则在两份样板上另验，不改变 F1 的发行豁免。
4. **保留多幕负例**：原跨幕回退测试（`tests/interpreter/test_interp_effects.py` 193–214）合幕后失去反例，必须改用第 10 节的多幕夹具保留，分别覆盖 V3 静态拒绝与绕过静态层后的 M1 故障。
5. **技术夹具**：F1 使用 `fixtures/micro` 自带的 scale / metrics（单幕、4 格、8 步），不受正式小档约束；要通过 V1–V4，TEXT 门只检查字数上限。

---

## 1. Phase 0 缺陷修复

| 编号 | 契约修改 | 层 / 错误码 |
|---|---|---|
| C1 | `Conclusion.support_sets`：外层 ≥ 1 组，**内层每组 ≥ 1 项**。空组在解析阶段拒绝，不得静默删除。JSON Schema 同步 `minItems: 1` | V1 `E_SUPPORT_EMPTY` |
| C2 | C0 第 13.5 节 `seek` 第 2 步：`target.scene` 不在静态场景图结点中（例如打断场景）时，视为不存在路径，进入第 3、4 步；已身处该打断场景且候选可选时，第 1 步照常作答 | M3 实现规则 |
| C3 | `MetricsConfig.sim_runs ≥ 1`（V1），命令行 `--runs` 同样。指标的生产与缺值规则见第 12.1 节 | V1；第 12.1 节 |
| C4 | `Meta.seed ∈ [0, SEED_MAX]`。新增 `seed53(x) = x & SEED_MAX`，供生成器把 `stable_hash` 折进范围。其余持久化整数见第 1.1 节 | V1 `E_SEED_RANGE` |
| C5 | 单步分支与边数预算，见第 6.1 节 | V3 `E_QUERY_LIMIT`；V4 `E_BRANCH_BUDGET`、`E_EDGE_BUDGET` |
| C6 | C0 与 M1 不得以模块级结构持有 `Scenario` 的强引用；缓存只能挂在 `ScenarioIndex`（或编译缓存对象）上，随索引释放，或使用弱引用。允许"索引持有剧本" | M1 实现规则；验收见第 15 节 |
| F13 | **现行实现缺陷**（Phase 0 收尾一并修复）：距离与不可达一律用 `None` 表示，不得用有限哨兵值；`NonDoomed` 等判定不依赖哨兵。另加：非展示行为 `1 ≤ time_cost ≤ total_steps(所属幕)` | M2 实现规则；V3 `E_TIME_COST` |

### 1.1 整数域与规范序列化

- 所有经 JCS 序列化的载荷（剧本、发行包、目录、世界存档、局存档、补录、报告、配置、日志）中的整数一律在 `[−SEED_MAX, SEED_MAX]` 内，布尔值不得代替整数，浮点不得为 NaN 或无穷；字段的具体上下界见各字段定义，V1 检查。
- 无序集合序列化为数组，排序键是**每个元素的 JCS 字节（UTF-8）按字节升序**（不是码点序或 UTF-16 序）；输入中出现重复元素时报错，不靠序列化去重。哪些字段是无序集合由各模型逐项标明〔验收 A2〕；其余列表保持原顺序。
- 跨进程字节金样测试：同一对象在两个进程中序列化，字节完全相同。

---

## 2. 常量、ID 与枚举（修改 C0 第 2–4 节）

### 2.1 新增常量

| 名称 | 值 | 含义 |
|---|---|---|
| `PROF_MAX` | `4` | 熟练度上限 |
| `E_MAX` | `10` | 侵蚀上限 |
| `CARRY_SLOTS` | `3` | 携带槽数 |
| `SEED_MAX` | `2⁵³ − 1` | 见第 1 节 |
| `MAX_CHECK_SHIFT_TOTAL` | `2` | 一次检定中 `CheckShift` 合计的最大档数 |

概率相关整数常量见第 5.3 节。

### 2.2 新增 ID 前缀

| 前缀 | 种类 | 可否为局部 |
|---|---|---|
| `HK` | 道具钩子 | 否 |
| `CX` | 档案条目 | 否 |
| `CI` | 全局目录道具：在目录中定义；在 `ItemInstance.item` 与剧本 `exportable` 中引用 | 否 |
| `BG` | 背景预设：在 `MetaConfig` 中定义；在 `Profile.background` 中引用 | 否 |

- 新前缀沿用 C0 的 ID 长度、字符集与唯一性规则。HK、CX 在剧本内唯一；CI 在目录内唯一；BG 在 MetaConfig 内唯一。`reward_key`、`xp_key` 非空、区分大小写。

### 2.3 新增与修改的枚举

| 枚举 | 取值 |
|---|---|
| `EndingOutcome` | `escaped` / `escaped_wounded` / `dead` / `lost` |
| `RewardClass` | `none` / `minor` / `standard` / `major` |
| `Polarity` | `positive_up` / `negative_up`（态度变量升档对玩家有利 / 不利） |
| `Difficulty` | `D1` / `D2` / `D3` / `D4` |
| `Rarity` | `common` / `rare` / `relic` |
| `ItemKind` | `passive` / `consumable` |
| `CostClass` | 初始：`CC_mind`、`CC_body`、`CC_exposure`（封闭集合，L1 增删） |
| `DispClass` | 初始：`DC_authority`、`DC_folk`、`DC_other` |
| `ItemTag` | 初始：`TG_light`、`TG_ward`、`TG_lockpick`、`TG_medicine`、`TG_record`、`TG_weapon`、`TG_key` |
| `ScaleTier` | **修改**：`small` / `medium` / `acts_test`（仅测试夹具，2–3 幕）。`large` 删除；读入 `large` 报 `E_SCHEMA` |

- **安全终点**：`SAFE_OUTCOMES = {escaped, escaped_wounded}`。终止状态是安全终点，当且仅当其结局 `meta.outcome ∈ SAFE_OUTCOMES`。`NON_FAILURE_ENDING_TYPES` 删除；原先用到它的判定（`safe_win`、`dist_safe`、`NonDoomed`、模拟策略）一律改用安全终点。`ending_diversity` 仍按结局 ID 计数。
- **不安全终点**：`unsafe_terminal(s) = s 已终止 且 outcome ∉ SAFE_OUTCOMES`。C0 与本文中"失败终止状态"一律指不安全终点（含 hidden 且 outcome 为 dead / lost 的结局），旧实现中只识别 `type == fail` 的判定必须改写。按 type 判定的规则不受影响：末格去向绑定要求 `type == fail`，真结局按 `type == true_end`，撤离目标按 `type == survive`。

---

## 3. 剧本模型（修改 C0 第 8 节）

### 3.1 归属幕

- 每个**非档位**变量（knowledge、progress、item、flag）属于一个幕 `owner_act(v)`：局部变量取所属场景的幕；全局变量取必填字段 `act`。
- 每个**条件事件**属于一个幕：局部事件取所属场景的幕；全局条件事件取必填字段 `act`。
- **tick 事件**属于列出它的幕钟的幕。
- **tier_cross 事件**与**档位变量**属于整个剧本，没有归属幕。
- 字段合法性（V2 `E_ACT_FIELD`）：全局非档位变量与全局条件事件的 `act` 必须非空；局部变量、局部事件、tick 事件、tier_cross 事件、档位变量的 `act` 必须为 None（**省略与显式 `null` 同义**，序列化时省略）。`act` 引用不存在的幕报 V3 `E_REF_MISSING`。
- 非条件事件（tick、tier_cross）的 `when` 与 `trigger_mode` 必须**同时**为 None（与现行 `contracts/scenario.py` 的校验一致，报 V2 `E_EVENT_DEF`）。
- `owner_act(x)` 对档位变量与 tier_cross 事件返回 None。**单幕剧本**中，tier_cross 事件在空间目标校验（`move_to`、`enter_interrupt` 的目标幕）时视为属于唯一的幕。

### 3.2 状态变量字段

```
KnowledgeDef  { id, act?, fact_refs (≥1), note, journal: str (1–60 字),
                summary_of: list[KnowledgeId] = [] }        # 非空即"摘要知识"，见 3.7
ItemDef       { id, act?, name, max (1..99), initial, note, exportable: CatalogItemId | None = None }
              # exportable 非空时 initial 必须为 0（V2 E_RANGE_DEF）
TieredDef     { id, kind, tiers, initial, cross_events, note,
                cost_class: CostClass | None = None,     # kind == cost 时必填，否则必须为空
                disp_class: DispClass | None = None,     # kind == disposition 时必填，否则必须为空
                polarity: Polarity | None = None,        # kind == disposition 时必填，否则必须为空
                meta_binding: "erosion" | None = None,   # 仅 cost
                entry_binding: "erosion" | None = None } # 仅 cost；至少 3 档；数量 ≤ max_entry_bindings
```

- `ActionDef` 新增 `xp_key: str | None = None`（缺省等于行为 ID；剧本内唯一，V3 `E_ID_DUP`），作为经验领取的稳定键（第 8.4 节）。
- 类别、极性、绑定的合法性违反报 V2 `E_TIER_DEF`；`entry_binding` 数量超限报 V3 `E_DIM_LIMIT`；`journal` 为空报 V1 `E_TEXT_EMPTY`。

### 3.3 时间与时钟（取代 C0 第 8.3 节）

`TimeModel`、`ClockDef`、`TickEntry` 结构不变，但**从 `Scenario` 移入 `Act`**，每幕一个幕钟。`total_steps(act) = ticks × steps_per_tick`。

```
OffsetTable { thresholds: list[int], offsets: list[int] }
  # thresholds：0–2 个，严格递减，每个 ≥ 1；offsets：长度 = len(thresholds)+1，严格递增，
  # offsets[0] == 0，每个 < 本幕（入口所在幕）的 steps_per_tick。违反报 V2 E_OFFSET_DEF
Act { id, order, interface_vars: list[str], time: TimeModel, clock: ClockDef,
      entry_scenes: list[SceneId] (≥1), entry_offset: OffsetTable | None = None,
      goal_text: str = "" (0–60 字) }
```

| 规则 | 层 | 错误码 |
|---|---|---|
| 每幕 `ClockDef` 的 tick 值恰为 1..ticks 且升序；格中列出的都是 tick 事件；**全剧本的 tick 事件在所有幕钟的并表中恰好出现一次** | V3 | `E_CLOCK_KEYS` |
| **去向事件**：每幕最后一格中，effects 含 `end_scenario` 或 `advance_act` 的事件**恰好一个**，且**排在该格列表的最后一位**（其后的事件永远不会执行，因此不允许存在）。终幕：必须是 `end_scenario` 且结局 type 为 `fail`。非终幕：`end_scenario`（type 为 `fail`）或 `advance_act` | V3 | `E_CLOCK_END_UNBOUND` |
| 去向事件为 `end_scenario` 时：倒数第二格（若存在）至少一个 `is_doom_omen` 事件；最后一格中，去向事件本身是征兆，或列表中排在它**之前**有征兆事件。去向事件为 `advance_act` 时不要求征兆 | V3 | `E_TIMEOUT_OMEN_MISSING` |
| 第 0 幕：`entry_scenes == [start_scene]`，`entry_offset is None` | V3 | `E_STRUCTURE` |
| `entry_scenes` 都是本幕的 normal 场景 | V3 | `E_STRUCTURE` |

**入口偏移**（写死）：设 `rem = max(0, total_steps(旧幕) − s.step)`，`s` 为本步结清时间之后的状态。
- thresholds 为空，或 `rem ≥ thresholds[0]` → `offsets[0]`（= 0）；
- 否则取满足 `rem ≥ thresholds[i]` 的最小 `i ≥ 1`，偏移为 `offsets[i]`；都不满足 → `offsets[-1]`；
- 表为 `None` 时恒为 0；因偏移 < `steps_per_tick`，进入新幕时 `completed_ticks = 0`。

### 3.4 结构与结局（取代 C0 第 8.7 节）

```
EntryHook  { id: HookId, requires_tag: ItemTag, grants_item: ItemId, consume_on_use: bool }
EndingMeta { outcome: EndingOutcome, reward_class: RewardClass, reward_key: str }
           # reward_key：首通账本中代表"这个结局"的稳定键，默认等于结局 ID；副本升级时同一结局保持不变
Ending     { id, type, text, meta: EndingMeta }
CodexEntry { id: CodexId, title: str (≤20 字), text: str (≤200 字), fact_refs (≥1),
             world_anchors: list[str], unlock_on: list[EndingId] (≥1) }
Structure  { start_scene, acts, progress_spines, archetype_data, entry_hooks: list[EntryHook] = [] }
```

| 规则 | 层 | 错误码 |
|---|---|---|
| C0 原 `E_STRUCTURE` 全部规则 | V3 | `E_STRUCTURE` |
| type × meta：`true_end` → outcome ∈ SAFE_OUTCOMES、reward ∈ {standard, major}；`survive` → outcome ∈ SAFE_OUTCOMES、reward ∈ {none, minor}；`fail` → outcome ∈ {dead, lost}、reward = none；`hidden` → 任意 outcome，但 **outcome ∈ {dead, lost} 时 reward 必须为 none** | V3 | `E_ENDING_META` |
| `reward_key` 在剧本内唯一 | V3 | `E_ID_DUP` |
| `entry_hooks` 数量 ≤ `max_hooks`；`grants_item` 属于第 0 幕，`max == 1`、`initial == 0`、`exportable is None`；各钩子的 `grants_item` 互不相同；任何效果都不得 `give_item` 钩子物品 | V3 | `E_HOOK_DEF` |
| 每个钩子在冻结目录中有可携带见证（第 6.2 节） | V3 | `E_HOOK_NO_WITNESS` |
| `CodexEntry.unlock_on` 中的结局 type 都是 `true_end`；`world_anchors ⊆ Meta.world_anchors` | V3 | `E_CODEX_DEF` |
| 调查型剧本的 `key_knowledge(sc)` 非空 | V3 | `E_STRUCTURE` |

### 3.5 效果原语 `advance_act`（修改 C0 第 6 节）

| `type` | 字段 | 语义 | 运行时故障 |
|---|---|---|---|
| `advance_act` | `act: ActId`, `entry: SceneId` | 终止本步并换幕，见第 4.2 节 | 目标幕 order ≠ `cur_act(s).order + 1`，或 `entry ∉ 目标幕.entry_scenes` → `F_ACT_ADVANCE` |

**跨幕空间故障**（运行时，先完整检查目标再改状态）：`move_to` 的目标场景不属于 `cur_act(s)`，或 `enter_interrupt` 的目标场景不属于 `cur_act(s)` → `F_ACT_SCOPE`。这些情形已被 V3 `E_ACT_SCOPE` 静态拒绝；故障分支只防绕过静态层的输入。向前一幕回退仍报 C0 原 `F_ACT_BACKWARD`。

| 规则 | 层 | 错误码 |
|---|---|---|
| `end_scenario` 与 `advance_act` 统称**终止效果**。终止效果必须是所在 effects 的最后一项；同一 effects 至多一个 | V2 | `E_EFFECT_AFTER_END` |
| 含**任一终止效果**的结果块或事件，`cost_tags`、`disposition_tags` 必须为空（终止效果在 tags 结算前结束本步，写了也不会发生；两本现有样板均无此情形） | V2 | `E_TERMINAL_TAGS`（取代 rc5 的 `E_ADVANCE_TAGS`） |
| `advance_act` 只能出现在属于第 k 幕的行为、局部事件、全局条件事件或 tick 事件中，目标为第 k+1 幕，`entry ∈ 目标幕.entry_scenes`；终幕中、tier_cross 事件中不得出现 | V3 | `E_ACT_ADVANCE` |
| 打断场景中行为结果的最后一项可以是 `exit_interrupt`、`move_to`、`end_scenario` 或 `advance_act`（放宽 `E_INTERRUPT_EXIT`）。`E_INTERRUPT_NO_EXIT`（恒可用行为必须以 `exit_interrupt` 结尾）不变 | V3 | `E_INTERRUPT_EXIT` |
| `move_to` 的目标必须与所在行为 / 事件的归属幕相同 | V3 | `E_ACT_SCOPE` |

### 3.6 幕作用域 `E_ACT_SCOPE`（V3）

记 `own(k)` = 归属第 k 幕的变量；`in(k)` = 第 k−1 幕的 `interface_vars`（k = 0 时为空）；`tiered` = 全部档位变量；`vis(k) = own(k) ∪ in(k) ∪ tiered`。对可能在多个幕中生效的对象 x，记 `acts(x)` 为它可能生效的幕集合，`vis(x) = ⋂_{k ∈ acts(x)} vis(k)`。

| 对象 | `acts(x)` |
|---|---|
| 场景、其中的行为、局部事件、场景文本、叠加段落 | {场景所属幕} |
| 全局条件事件、tick 事件 | {归属幕} |
| tier_cross 事件 | 全部幕 |
| 结局 | 所有含 `end_scenario(该结局)` 的行为与事件的 `acts` 之并 |

规则：
1. **引用**：对象 x 的条件（含全部文本变体的 `when`）与效果引用的变量都必须在 `vis(x)` 中。
2. **接口**：`Act[k].interface_vars ⊆ own(k) ∪ in(k)`，不含档位变量；数量 ≤ `max_interface_vars`；终幕必须为空。由此，变量一旦不在某幕接口中，此后任何幕都不能再引用它。
3. **打断场景**：其 `act` 必须等于所有指向它的 `enter_interrupt` 所在对象的归属幕。
4. **tier_cross 事件**：多幕剧本中，effects 不得含 `move_to`、`enter_interrupt`、`exit_interrupt`、`advance_act`（可含 `end_scenario`）。单幕剧本不受此条限制。
5. **抉择点**：第 k 幕的抉择点，其 `infer_from` 递归展开后的全部知识 ⊆ `vis(k)`。
6. **结论**：`support_sets` 不受局部作用域限制（C0 原例外），但受第 5 条约束。

### 3.7 摘要知识（新增）

- `summary_of` 非空的知识 K 是摘要知识。要求（V3 `E_SUMMARY_DEF`）：
  - K 是全局知识；`summary_of` 至少 2 项、无重复，都是**全局**知识（全局事件读不到局部变量），都在 `vis(owner_act(K))` 中，且都不是摘要知识；
  - 不同摘要知识的 `summary_of` 集合互不相同；
  - `K.fact_refs ⊆ ⋃{x.fact_refs | x ∈ K.summary_of}`。摘要只能转述材料，新增事实需另行授予知识。
  - K **恰好**被一个效果授予：一个归属同幕的全局条件事件，`trigger_mode == once`，`when` 为 `all(has(x) for x in summary_of)`（按 `summary_of` 顺序，不含其他子项），effects 恰为 `[grant_knowledge(K)]`，无 tags。
- **交付是后置条件，不是承诺**（V4 `E_SUMMARY_UNDELIVERED`）：同一步内的终止效果可能在扫描前结束本步，因此不保证"集齐即得"。改为对图中每条非故障转移检查：设 `t` 为该步结束时、投影之前的状态（终止步亦同），对归属 `cur_act(s)` 的每个摘要知识 K，若 `t` 持有 `summary_of` 全部知识，则 `t` 必须持有 K。违反时报错并给出轨迹；作者应把最后一份材料提前一步给出，或让授予材料的行为不同时结束本步。
- 新幕入口不得已经集齐某个本幕摘要的全部材料（此时摘要事件的 `when` 在入口即真，已由 `E_EVENT_AT_ENTRY` 拒绝）。
- 摘要事件的授予仍受 C0 的事件级联深度限制，超过即为故障。
- **冗余度**：摘要知识本身不做途径冗余检查，但仍要求可得；改为要求 `summary_of` 中每个知识满足 K 所属类别的冗余阈值（第 3.8 节）。

### 3.8 关键知识（修改 C0 第 8.9 节）

C0 关键知识定义第 2 部分的结构性结果增加一种：effects 含 `advance_act`。即行为的 `visible_when` / `enabled_when` 中正极性 `has(K)` 的 K，若该行为某个结果修改主线进度、含 `move_to` **或含 `advance_act`**，K 为关键知识。若 K 是摘要知识，则 `summary_of` 中的知识也是关键知识，继承 K 的阈值类别；同一知识被多处要求时取最严的阈值。

**两个展开集合**（写死）：
- `infer_closure(x)`：把结论、抉择点的依赖展开到知识，**遇到摘要知识即停**。用于推理可见性（第 3.6 节第 5 条）与 `derivable`。
- `proof_closure(x)` 在 `infer_closure(x)` 的基础上，**保留摘要本身并加入它的全部材料**。冗余度仍按第 3.7 节检查材料。C0 `E_CP_GATED` 的 Kcp 取 `proof_closure(cp)`，候选条件读取的每项知识、间接检查中相关写入者授予的每项知识也分别取 `proof_closure`，与 Kcp 有交集即拒绝。原有的候选自身例外仅适用于间接检查。
- **`key_knowledge_ids` 不含摘要知识**（摘要的材料已经计入），结算的 `k` 因此按材料计，不会因多个摘要重复计数。

### 3.9 剧本顶层（修改 C0 第 8.8 节）

```
Meta     { id, title, schema_version, seed (0..SEED_MAX), archetype, genre_shell, scale, style_profile,
           difficulty: Difficulty, world_anchors: list[str] (≤ 2) = [] }
Scenario { meta, truth, qualities, structure, scenes, events, endings, overlays,
           codex_entries: list[CodexEntry] = [] }               # 不再有顶层 time / clock
Provenance { layer_hashes, prompt_versions, model_ids, created_at,
             contracts_version: str, validator_version: str,
             catalog_version: str | None,        # 有钩子或 exportable 时必填（V3 E_CATALOG_REQUIRED）
             cost_usd: float | None, wall_seconds: float | None, retries: int | None,
             migrations: list[{supplement_sha256, reviewed_by, reviewed_at}] = [] }
```

- `Meta.id` 是稳定副本 ID：重新校验、迁移产生的新冻结版本，`id` 不变。

---

## 4. 状态与解释器（修改 C0 第 9、11 节）

### 4.1 状态结构

逻辑字段不变。新增三个**显示字段**（与 `visited` 同类：不进 `logical_key`，任何条件与文本变体都不得读取，M2 不追踪，`Analysis` 中的值无意义）：

```
seen_knowledge: int              # 位掩码：本局曾经持有的全部知识
export_bank: tuple[int, ...]     # 按 index.exportable_item_ids：换幕时转存的可带出物数量
hook_spent: int                  # 位掩码，按 structure.entry_hooks：钩子物品是否曾被 take_item 减到 0
```

- `grant_knowledge(k)` 同时置位 `knowledge` 与 `seen_knowledge`，恒有 `seen_knowledge ⊇ knowledge`。
- `take_item` 使钩子物品数量变为 0 时置位 `hook_spent`。
- C0 新增访问函数：`seen_knowledge_set(idx, s)`、`get_export_bank(idx, s, item)`、`is_hook_spent(idx, s, hook)`。
- `ScenarioIndex` 新增：`act_ids`（按 order）、`owner_act`（变量与事件 → 幕）、每幕 `TimeModel`、`exportable_item_ids`（按 `qualities.items` 声明顺序）、`hook_ids`（按声明顺序）。
- `completed_ticks(idx, s)` 用 `cur_act(s)` 的幕钟；条件节点 `clock_cmp` 读的也是当前幕。

### 4.2 `step` 执行顺序（修改 C0 第 11.1 节）

**核心规则（写死）：本步中第一个实际执行到的终止效果生效，本步随即结束。** 结局与换幕之间没有其他优先级。

- **第 4 步（结果效果）**：
  - 遇到 `end_scenario`：同 C0 原规则（`step += time_cost`，跳到第 8 步）。
  - 遇到 `advance_act(act, entry)`：记 `pending_advance`，`step += time_cost`，跳过第 5–7 步，进入第 7.5 步；`ticks_crossed = []`。即玩家可以在最后一刻用行为离开本幕，本幕剩余格的事件不再执行（与"玩家效果先于事件"一致）。
- **第 6 步（时间）**：`tick_buf` 取当前幕幕钟的格事件。
- **第 7 步（事件队列）**：
  - `scan` 只扫描 `owner_act(e) == cur_act(s)` 的条件事件；
  - 任一事件执行到终止效果：`end_scenario` → 跳到第 8 步；`advance_act` → 记 `pending_advance`，进入第 7.5 步。两种情况都**立即丢弃队列中剩余的事件**。`ticks_crossed` 记录本步第 6 步实际收集的格。
- **第 7.5 步（换幕提交）**：
  1. `rem`、`offset` 按第 3.3 节；
  2. **投影**（写死）：
     - `knowledge`：只保留 `in(新幕)` 中的知识位；`seen_knowledge` 不变；
     - 可带出物：对每个 `exportable` 非空、不在 `in(新幕)` 中、当前数量 > 0 的物品，数量加进 `export_bank` 后置 0（其初值为 0，且由第 3.6 节第 2 条此后不再被引用）；
     - 其余不在 `in(新幕)` 中的非档位变量重置为各自的 `initial`；`in(新幕)` 中的保留原值；`tiers` 保留；
     - `used`、`fired`、`edge_prev` 全部清零；
  3. `scene = entry`，`return_scene = None`，`step = offset`，`visited += {entry}`；
  4. 不运行事件处理。
- **第 8 步**：`StepLog` 新增与修改字段：
  - `act_advanced: tuple[ActId, ActId, SceneId, int] | None`（旧幕、新幕、入口、偏移）；
  - `terminated_by: str | None`：执行终止效果的行为或事件 ID；
  - `knowledge_after_action` 与各事件快照一律取**投影之前**的掩码；
  - `knowledge_granted: list[KnowledgeId]`：本步按执行顺序首次授予、且此前不在 `seen_knowledge` 中的知识（去重）；
  - `action_granted: list[KnowledgeId]`：其中由第 4 步行为效果授予的部分；
  - `modifiers_applied: list[AppliedModifier]`：取自 `oracle.applied()`（第 5.4 节）。

**`edge_prev` 初始化**（写死）：开局状态与换幕后状态的 `edge_prev` 全部为 false，不对任何事件做预先求值。

**入口事件规则**：
- V3 `E_EVENT_AT_INIT`：对每个开局 `s0(c)`，归属第 0 幕的条件事件的 `when` 都不成立。
- V4 `E_EVENT_AT_ENTRY`：对搜索中出现的每个换幕后状态，归属新幕的条件事件的 `when` 都不成立。
- 由此，开局和换幕后的第一次 `scan` 不会因"条件本来就成立"而触发事件；on_edge 事件的首次触发只发生在条件真正由假变真的那一步。

**纯展示引理**：满足上述规则的剧本中，纯展示行为的后继与原状态 `logical_key` 相同。M1 单元测试覆盖多个开局与换幕入口状态。

**状态全序**：非展示转移满足 `(order(cur_act(s′)), s′.step) > (order(cur_act(s)), s.step)`（字典序）。这是拓扑分层键，同层可有多个状态。倒序动态规划按该键从大到小处理，同层内顺序不影响结果。

### 4.3 开局（取代 C0 第 9.2 节）

```
EntryContext { hooks: frozenset[HookId], erosion_band: int | None }
entry_contexts(sc, catalog) -> list[EntryContext]
initial_state(sc, idx, ctx: EntryContext | None = None) -> State     # None 即基线开局
```

- `entry_contexts`：
  - 只有在冻结目录中有可携带见证（第 6.2 节）的钩子参与枚举（无见证的钩子已被 V3 拒绝）；
  - `hooks` 取这些钩子的全部子集。**当前 `max_hooks ≤ 1`**，结果为 `{∅}` 或 `{∅, {h}}`。放宽前必须先补多钩子的合法组合规则；
  - `erosion_band`：无 `entry_binding` 时为 None；有时取 0、1、2（当前 `max_entry_bindings = 0`）；
  - 顺序写死：`erosion_band` 升序（None 最小）→ hooks 大小升序 → hook ID 字典序。第一个是基线开局 `c0`。
- `initial_state(ctx)`：C0 原规则，另加：`ctx.hooks` 中每个钩子的 `grants_item` 数量设为 1；有 `entry_binding` 时先设该档位；`edge_prev` 全 false；`seen_knowledge = 0`；`export_bank` 全 0；`hook_spent = 0`。
- **运行时**：开局上下文由玩家实际携带的道具实例推出（第 8.3 节），玩家不能直接指定。

### 4.4 可运行的剧本

- `RunnableScenario`（Protocol）：M1 与 `build_index` 只读取运行所需字段（`meta`；`qualities` 中除 `fact_refs`、`note` 外的部分；`structure` 中除 `archetype_data` 外的部分；`scenes`、`events`、`endings`、`overlays`、`codex_entries`）。`Scenario` 与 `PlayScenario`（第 9 节）都满足它。
- 签名统一：`build_index(sc: RunnableScenario)`、`initial_state(sc, idx, ctx=None)`、`successors(sc, idx, s, action, *, branch_limit: int | None = None)`。M1 不得读取 `truth`、`archetype_data`、`narration_seed`、`spoiler_terms`。

---

## 5. 数值层（修改 C0 第 10、13.4 节）

### 5.1 角色参数

```
NumericModifier =
  | CheckShift { tag: RequirementTagId, levels: 1 | 2 }
  | CostDamp   { cost_class: CostClass }
  | DispShift  { disp_class: DispClass, levels: 1 }
ItemInstance { instance_id: str, item: CatalogItemId, uses_left: int | None }    # 第 8.2 节
ActorProfile { proficiency: tuple[int, ...],          # 8 项，按 C0 第 13.3 节标签表顺序，各 0..PROF_MAX
               carried: tuple[ItemInstance, ...],     # 按携带槽位顺序
               reserved: tuple[int, ...],             # 与 carried 等长：为钩子预留的次数（0 或 1）
               erosion_band: 0 | 1 | 2 }
BASELINE_PROFILE = ActorProfile((1,)*8, (), (), 0)
oracle_factory(seed: int, profile: ActorProfile, catalog: Catalog) -> Oracle
```

- 数值层从 `carried` 与目录展开修正：槽位 i 的道具的 `numeric[j]` 记为修正 `(i, j)`。
- `ActorState` 不变（只有 `tiers`）；M1 的 `step` 签名不变；穷举预言机与角色参数无关。

### 5.2 询问字段

```
CheckQuery        { tag, risk, allowed, actor, source }
CostQuery         { var, intensity, actor, source, cost_class, saturated: bool }
DispositionQuery  { var, direction, intensity, actor, source, disp_class, beneficial: bool, saturated: bool }
```

- 由 M1 填入：`saturated` = 代价已在最高档；态度 up 已在最高档或 down 已在最低档。`beneficial = (direction == up) == (polarity == positive_up)`。

### 5.3 概率公式（取代 C0 第 13.4 节，整数计算，写死）

全部概率用**整数百分点**计算，最后才除以分母；任何下限判定都在整数上进行。记 `E = 5`（即 ε = 0.05），`n = |allowed|`。`BASE[risk] = round(100 × CHECK_SUCCESS_P[risk])`：low 85、mid 65、high 45、extreme 25。`ADV[I] = round(100 × ADVANCE_P[I])`：light 30、mid 55、heavy 80（沿用 Phase 0 参照表）。

**检定**：
1. `n == 1`：返回唯一结果，**不消耗随机数**；修正不生效、不扣次。
2. `lvl = proficiency[tag] − 1 + min(MAX_CHECK_SHIFT_TOTAL, Σ 生效的 CheckShift[tag].levels)`（熟练度 1 为基准）。
3. `P = clamp(BASE[risk] + 8 × lvl − 5 × erosion_band, E, 100 − (n−1)E)`。
4. 权重（分母 300，按规范顺序 success、failure、partial）：
   - `n == 2`：`(3P, 300 − 3P)`；
   - `n == 3`：`(3P, 15 + 2 × (90 − P), 15 + (90 − P))`。
   每项 ≥ 15（即 ≥ ε），和恰为 300。
5. 每个 `n ≥ 2` 的检定消耗一次 `rng.random()`（Python `random.Random`）：`u = floor(rng.random() × 300)`（双精度乘法后向下取整），按规范顺序的累积整数权重取第一个 `u < 累积值` 的结果。预览 `distribution` 与实际抽样使用同一组整数权重。

验算（契约测试必须包含）：
- low、lvl 0、band 0、n 3：`(255, 25, 20)/300`；
- low、lvl 1：P 截到 90：`(270, 15, 15)/300`；
- extreme、lvl −1、band 2：P = 25 − 8 − 10 = 7：`(21, 181, 98)/300`。
- **与 Phase 0 的差异**：基线角色、n = 2 时与原表相同；n = 3 时 failure / partial 分配改变（原 low：30/15，现 25/20，单位 /300）。

**代价**：`I` = 强度；若有生效的 `CostDamp`，`I` 降一级。`P = clamp(ADV[I] + 5 × erosion_band, E, 100 − E)`。`u = floor(rng.random() × 100)`，`u < P` 返回 1。代价与态度询问**即使饱和也照常抽一次**（保持随机流位置不变），饱和只使修正不生效、结果不再推进。

**态度**：`S = min(2, Σ 生效的 DispShift.levels)`。`beneficial` 为真：`P = ADV[I] + 8S − 5 × band`；为假：`P = ADV[I] − 8S + 5 × band`。截到 `[E, 100 − E]`，抽样同代价。

- `distribution(q)` 只返回预览，不改变任何次数；只有 `check` / `cost` / `disposition` 抽样时才提交扣次。

### 5.4 修正何时生效、何时扣次（写死）

- **次数归属实例**：一个道具实例的全部修正共享该实例的 `uses_left`（被动道具为 None，无限）。数值层的可用次数 = `uses_left − reserved`。
- **钩子预留**：开局时，若某钩子由一个消耗型实例满足（第 8.3 节），该实例 `reserved = 1`；结算时，若该钩子 `hook_spent` 且 `consume_on_use`，预留的 1 次被消耗，否则返还。数值层扣次不会动用钩子需要的那一次，钩子也不会重复扣次。
- **前置**：检定 `n == 1`，或代价 / 态度 `saturated`，任何修正都不生效、不扣次。`CostDamp` 还要求强度 > light。
- **顺序与部分生效**（写死）：每次询问从"已生效修正量 = 0"开始，按以下顺序逐条考察匹配的修正：
  1. 先考察全部被动修正，再考察全部消耗型修正；两组内部都按 `(槽位, 修正下标)` 升序；可用次数为 0 的实例的修正视为不存在。
  2. 对每条修正计算**裁剪后增量**：`CheckShift` 取 `min(levels, MAX_CHECK_SHIFT_TOTAL − 已生效档数)`；`DispShift` 取 `min(levels, 2 − 已生效档数)`；`CostDamp` 在本次询问尚无 `CostDamp` 生效时为"降一级"，否则为 0。
  3. 若裁剪后增量为 0，或把它加入后算出的最终整数 P 与不加时相同，则该修正**不生效**、不扣次、不记录。
  4. 否则生效：已生效量加上裁剪后增量；消耗型修正使该实例可用次数 −1（每条生效修正扣一次）；被动修正不扣次。
- 例：mid、三结果、基准角色、band 0，被动 `CheckShift +1` 后遇 rare 消耗型 `CheckShift +2`：后者裁剪为 +1，P 由 73 变为 81，生效并扣 1 次。两件被动 `CostDamp` 同时匹配时，只有顺序在前的一件生效。
- 修正与次数是数值层的内部状态，不进剧本状态，不改变询问的支撑集合；次数耗尽也不改变菜单。
- Protocol 新增：`Oracle.applied() -> tuple[AppliedModifier, ...]`（返回自上次调用以来生效的修正并清空；穷举预言机恒为空）；`Oracle.numeric_state() -> tuple[int | None, ...]`（各携带实例的剩余可用次数，不含预留）。`AppliedModifier { instance_id, modifier_index, query_key, query_ordinal: int, delta: int, uses_left_after: int | None }`：`query_ordinal` 为本步内询问的序号（从 0 起），用来区分同一来源对同一变量的多次询问；`delta` 为裁剪后增量；`uses_left_after` 为扣次后的可用次数（不含预留），被动为 None。`applied()` 每步恰调用一次，故障步也要清空，记录不得泄漏到下一步。
- **预览**（`distribution`）在当前数值状态的副本上计算，不改变次数、随机流和待取的 `applied` 记录。

### 5.5 目录对修正的约束（目录校验 `E_CATALOG_DEF`）

| 稀有度 | `numeric` 条数 | 允许的修正 | 类型 |
|---|---|---|---|
| common | ≤ 1 | `CheckShift` levels 1、`CostDamp`、`DispShift` | passive 或 consumable（uses 1–3） |
| rare | ≤ 2，同类修正 ≤ 1 | 另允许 `CheckShift` levels 2 | passive 或 consumable（uses 1–3） |
| relic | ≤ 2，同类修正 ≤ 1 | 同 rare | **只能是 passive**（遗物不会被消耗或销毁） |

### 5.6 契约测试

对全部 `risk × n∈{1,2,3}（二结果含 {success,failure} 与 {success,partial}） × lvl∈[−1, 7] × band∈{0,1,2}`，以及代价、态度的全部组合，用整数断言：支撑集合等于声明集合、每项权重 ≥ 下限、和等于分母。另测第 5.4 节：一件剩 1 次、带两个修正、同时满足钩子的道具，次数不会变为负数；抽样测试每轮还原同一数值状态。

---

## 6. 校验（修改 C0 第 12.2 节，M2）

### 6.1 状态图与预算

- 搜索从全部开局状态出发，状态图 G 取并集。换幕在 `step` 内完成投影，换幕转移的后继就是下一幕的入口状态。
- **开局来源**：每个状态带开局位集 `src(s)`，从各开局沿边传播（取并）至不动点。`R(c) = {s : c ∈ src(s)}`，`R0 = R(c0)`，`R∪` = 全部。
- **分支计数**：一次 `successors` 展开产生的询问树叶子数即该"状态 + 行为"的分支数。叶子包括故障叶、后继相同的不同答案叶，以及无询问时的唯一叶。枚举到第 `max_step_branches + 1` 个叶子时立即抛 `BranchLimitExceeded`；恰好等于上限通过。主图与合成图的展开都受此限制。
- **边数**（与存储方式无关）：每个 `(逻辑键, 行为)` **第一次被展开**时，它的每个答案叶计一条边（含故障叶、相同后继），按出发状态的当前幕计入 `edge_budget_per_act`；之后命中缓存不再计数。状态在首次发现时按其当前幕计入 `state_budget_per_act`。真实图先完整建成；合成状态与边计入所在幕的同一预算，但单独报告规模，命中真实或合成缓存不重复计。
- **合成搜索不短路**：每个被请求的合成状态都完整展开其全部可选行为与全部答案叶（受上述预算约束），不得在找到第一个可救分支后跳过其余行为。这样判决与预算消耗都不取决于展开次序或缓存布局。合成故障叶只用于"不可救"判定，不计入真实故障、入口、死代码与文本检查。
- 任一预算超限：按"单步分支 → 源幕边数 → 目标幕状态数"的顺序检测，`validate` 立即返回 `(Report, None)`，Issue 附幕、开局、源状态、行为与超限时的 trace 前缀。超限必须拒绝，不得截断后继续。诊断分别报告真实、合成、故障叶的数量。
- V3 `E_QUERY_LIMIT`：单个结果块或事件的 `cost_tags + disposition_tags` 合计 ≤ 4。

### 6.2 开局见证与检查范围（写死）

- **可携带见证**：`validate(sc, scale, metrics, plugin, catalog)` 接收冻结目录快照。定义唯一谓词 `eligible(h, item) = (h.requires_tag ∈ item.tags) ∧ (item.price is not None)`。钩子 h 有见证，当且仅当目录中存在 `eligible(h, item)` 的道具；**见证道具** `witness(h)` = 目录声明顺序中第一个 eligible 的道具。V3 与模拟的带钩样本选装（第 12.2 节）都使用这同一个谓词与同一件见证道具。"可购"只表示价目表可兑换，不证明某个角色有足够余额。生成、校验与冻结必须用同一目录版本，记入 `Provenance.catalog_version`；目录引用与版本的一致性校验见〔验收 B1〕。

| 检查 | 范围 |
|---|---|
| `E_NO_SAFE_ENDING` | 每个开局 c：`initial_state(c) ∈ safe_win` |
| `E_NO_MENU_PLAN` | 全部开局合验可照菜单执行的保底策略（第 6.3 节，全文生成后） |
| `E_TRUE_END_UNREACHABLE` | 每个开局 c：可达某个 type 为 `true_end` 的终止状态（用户已确认：只检查开局时，局内使用道具后可以失去真结局） |
| `E_EVENT_AT_INIT` | 每个开局（V3） |
| `E_EVENT_AT_ENTRY`、`E_FAULT_REACHABLE`、`E_DOOM_UNCONTROLLED`、死代码 | `R∪` |
| `W_HOOK_EXCLUSIVE` | 内容 ID 的集合差：在 `R∪` 中出现、在 `R0` 中从未出现的行为（分"菜单可见""可选""实际执行"三栏）与事件 |
| `E_CP_UNINFERABLE`、`E_CP_MID_NO_EFFECT`、`E_CP_CROSS_ACT`、`E_CP_FINAL_NO_EFFECT` | `R0` |
| `E_CP_FINAL_BYPASS` | 从全部合法开局检查真结局路径（第 6.5 节） |
| 冗余度（只统计出发状态 ∈ `R0` 的转移） | `R0` |
| `clock_pressure`、`luck_dependency`、`safe_min_turns` 的报告值 | `c0`（菜单保底另对全部开局求安全回合数） |
| `meaningful_ratio`：分子只统计 `R0` 中的转移，分母为全剧非展示行为数 | `R0` |
| `timeout_silent_turns` | `R∪`，取最坏值 |
| 文本门禁（`text_usage`、死变体、`E_SPOILER_TERM`） | `R∪`；场景首访文本对每个开局的起始场景都计入 |

- **确定性顺序**：开局按 `entry_contexts` 顺序，每层内按发现顺序；行为按菜单顺序；分支按 trace 字典序。Issue 的轨迹带开局（`TraceStep` 新增 `entry_context` 字段，只在首步给出）与确定性路径，可在 M1 中重放。

### 6.3 性质算法的修改

- **安全终点**：见第 2.3 节。验收：唯一确定出口是 hidden 且 outcome 为 dead 的剧本，报 `E_NO_SAFE_ENDING`。
- **菜单保底**（发行硬门）。M2 在 G6 后用最终菜单验证，菜单改动后重验。`safe_win` 允许按隐藏状态选动作。另构造一份只依赖**玩家读到的内容**（开场以来每回合实际渲染的文本与有序菜单的文字、可选性）的策略。它证明熟悉剧本、记得自己读过什么的玩家能照菜单保命，不保证初见就能识别生路，也不要求一定到达 `survive`。
  1. 第一轮把全部合法开局按开场显示内容（开场文本与菜单）分组，不看行动 ID、开局来源或隐藏变量。对每组内所有状态，找共同可选的菜单位置，要求每处都是非展示行为且所有答案叶均无故障、后继均在 `safe_win` 中。
  2. 在共同位置中选最坏剩余回合数最小者（组内各状态、各分支后继的 C0 `safe_min_turns` 递推值取最大，安全终点为 0），并列取最靠前的位置。只沿选定位置的全部分支推进，移去安全终点；每个后继按**本回合实际渲染的文本与新菜单**在**本组内**细分为子组（玩家记得读过的内容，不同组不合并）。组内按逻辑键去重；状态集合相同的组是同一子问题，只算一次。没有剩余组即通过。
  3. 任一组没有共同位置即报 `E_NO_MENU_PLAN`，给出回合、已读内容摘要、菜单与冲突路径。只复用真实图，轮数受第 12.2 节限制。这是充分条件：每组贪心选定位置、不做回溯搜索，可能拒绝需要换一种走法才能保底的剧本。
- **距离**：`dist_true`、`dist_safe`、`dist_act_true` 不可达时为 None（第 1 节 F13）。凡对 None 的运算一律不发生：取最小值时跳过无值的候选，全部无值则结果为 None；None 不写入报告的数值字段（转为缺值原因）。
- **`dist_act_true`**（写死）：true_end 终止状态为 0；其他终止状态无值。对非终止状态 s 的每条边 (a, 分支, s′)，按以下顺序判断边的类别：①终止于 true_end → `time_cost(a)`；②终止于其他结局 → 跳过；③换幕边：若 `dist_true(s′)` 有值取 `time_cost(a)`，否则跳过；④同幕边：若 `dist_act_true(s′)` 有值取 `time_cost(a) + dist_act_true(s′)`，否则跳过。取最小值；无候选则为 None。
- **注定转移分类**（修改 C0 第 12.2 节），对边 `s → s′`（s ∉ doomed，s′ ∈ doomed）：
  - **未换幕**：C0 原规则，但"超时型 1"改为：s′ 是不安全终止状态，且 `terminated_by` 是该幕最后一格的去向事件。合成图中重走的 tick 不算真实入口。
  - **换幕**（写死）：
    1. 只在**实际换幕边的目标状态**上建立入口索引，索引键为 `(ctx, 新幕, 入口场景, drop_step(logical_key(s′)))`，其中 `ctx` 取遍 `src(s)` 中的每个开局，`drop_step` 去掉 `step` 分量。图中经其他路径走回同一场景的低 step 状态不进入索引。
    2. 对 `src(s)` 中的**每个开局 ctx 分别判定**：若同一索引键下存在某个换幕目标 s″，`s″.step < s′.step` 且 s″ 不注定 → 对该 ctx 为超时型；否则 → 对该 ctx 为结构型（要求有征兆，或 `maxturns(s′) ≤ DOOM_TURN_LIMIT`）。不同开局之间不得互相借用早到证据（例如带钩子开局的早到不能替空装开局作证）。
    3. 任一 ctx 判为结构型且不满足条件即报 `E_DOOM_UNCONTROLLED`。分类结果按 ctx 保留，`timeout_silent_turns` 取最坏值。
    4. 不构造合成状态。
  - 参照语义（第 10 节）使用同一规则，`logical_key` 先经 π 归一化；投影侧 π 为恒等。
  - 征兆：所选结果或本步执行的事件中有 `is_doom_omen`；换幕本身不算征兆。
- **`clock_pressure`**（取代 C0 第 13.2 节口径）：在合作 oracle 下，对从 `initial_state(c0)` 到达 true_end 的每条路径，占用率 = 路径上每一幕离开时（换幕或结束）的 `step ÷ total_steps(该幕)` 的最大值；`clock_pressure` = 全部路径占用率的最小值（存在一条各幕都不过紧的路线的程度）。倒序动态规划：`f(s) = min over 边 (a, s′)`：结束于 true_end → `(s.step + tc)/total(cur)`；换幕 → `max((s.step + tc)/total(cur), f(s′))`；同幕 → `f(s′)`；其他 → 无穷。单幕剧本与 C0 原口径相同。值可能大于 1，如实报告。内部计算用有理数（分子、分母），与阈值比较用整数交叉相乘；c0 无真结局路径时为 None（此时 `E_TRUE_END_UNREACHABLE` 已先报错）。
- 其余（`dist_true`、`dist_safe`、`luck_dependency`、`maxturns`、`reach_scenes`、`reach_events`）定义不变，自然跨幕。

### 6.4 `Analysis`（修改 C0 第 11.4 节）

`Analysis` 改为只读 Protocol，内存布局由 M2 自定：

```
class Analysis(Protocol):
    state_count: int                         # |R∪|
    act_state_counts: tuple[int, ...]        # 按幕
    act_synthetic_counts: tuple[int, ...]    # 按幕，合成状态
    entry_keys: tuple[tuple[EntryContext, LogicalKey], ...]    # 顺序同 entry_contexts
    def keys(self) -> Iterable[LogicalKey]: ...                # 按全序键升序，同层按发现顺序
    def in_baseline(self, k) -> bool: ...                      # k ∈ R0
    def sources(self, k) -> frozenset[EntryContext]: ...
    def state(self, k) -> State: ...                           # 显示字段无意义
    def edges(self, k) -> Sequence[Edge]: ...                  # 菜单顺序，再按 trace
    def menu(self, k) -> Sequence[MenuItem]: ...
    def dist_true(self, k) -> int | None: ...
    def dist_safe(self, k) -> int | None: ...
    def dist_act_true(self, k) -> int | None: ...
    def reach_scenes(self, k) -> frozenset[SceneId]: ...
    def reach_events(self, k) -> frozenset[EventId]: ...
    text_usage: Sequence[TextUsage]
    path_usage: Sequence[PathUsage]          # 只含 R0 中的统计
```

- `Edge` 新增 `advanced: bool`、`terminated_by: str | None`。
- 插件、M3、M12a 改用这些方法；原 `s0` 由 `entry_keys[0][1]` 取代。
- **测试导出**（仅测试用）：`export_proof_details(analysis) -> ProofDetails`，按逻辑键给出 `safe_win`、`doomed`、注定转移分类、`luck`、`maxturns`，供第 10 节对照测试使用。

### 6.5 调查型抉择点的后果（V4，补充 C0 第 8.9 节）

称 s 为某题的**可推理状态**，当且仅当 s 在 `R0` 中，满足 C0 `E_CP_UNINFERABLE` 所需的同场、全部候选可见可选、全部 `infer_from` 可推出三项条件。

- **终局题**。对每个 final，要求从基线开局出发至少有一条通往真结局的路径，途经该题的可推理状态并在此答对，且在此答错无法通往真结局。即在同一见证状态下，正确候选至少一个非故障后继的 `dist_true` 有值，错误候选所有非故障后继的 `dist_true` 都无值，否则报 `E_CP_FINAL_NO_EFFECT`。允许答对后还要行动或检定，答错仍可生还。
- **真结局路径**。在真实图中临时跳过所有 final 正确候选的边，从全部合法开局做一次可达搜索。若仍能到达任一 `true_end`，报 `E_CP_FINAL_BYPASS` 并给出绕过路径。只约束获胜路径至少答对一道终局题，允许盲猜、记忆与不同终局路线。第 6.2 节的真结局可达性仍只在开局检查。
- **中档跨幕题**（`requires_cross_act_cp = True`）。至少有一个 mid 在同一可推理状态下，正确候选与某个错误候选分别能到达后续幕中**非终止且不在 doomed 中**的场景，两边这样的场景集合都非空且不同。对每个候选，从全部非故障后继出发沿真实边取并，可倒序按状态合并场景位集。只有事件差异、提前死亡或必死支线的专属场景不算。否则报 `E_CP_CROSS_ACT`。`E_CP_COUNT` 只管 V3 数量，以换幕结束的候选仍须满足 `E_CP_CONSUME`。

### 6.6 错误码汇总

| 码 | 层 | 含义 |
|---|---|---|
| `E_SUPPORT_EMPTY` / `E_SEED_RANGE` / `E_TEXT_EMPTY` | V1 | 第 1 节、第 3.2 节 |
| `E_ACT_FIELD` / `E_OFFSET_DEF` / `E_TERMINAL_TAGS` | V2 | 第 3.1、3.3、3.5 节 |
| `E_ACT_SCOPE` / `E_ACT_ADVANCE` | V3 | 第 3.5–3.6 节 |
| `E_ENDING_META` / `E_HOOK_DEF` / `E_HOOK_NO_WITNESS` / `E_CODEX_DEF` | V3 | 第 3.4 节 |
| `E_SUMMARY_DEF` / `E_CATALOG_REQUIRED` | V3 | 第 3.7、3.9 节 |
| `E_SUMMARY_UNDELIVERED` | V4 | 第 3.7 节 |
| `F_ACT_SCOPE` | 运行时故障 | 第 3.5 节 |
| `E_ACTIVE_RUN_UPGRADE` | LOAD | 第 8.6 节 |
| `E_QUERY_LIMIT` / `E_TIME_COST` | V3 | 第 6.1 节、第 1 节 |
| `E_CATALOG_DEF` | 目录校验 | 第 5.5 节 |
| `E_EVENT_AT_INIT` | V3 | 改为对每个开局 |
| `E_EVENT_AT_ENTRY` / `E_CP_CROSS_ACT` / `E_BRANCH_BUDGET` / `E_EDGE_BUDGET` | V4 | 第 4.2、6.5、6.1 节 |
| `E_CP_FINAL_NO_EFFECT` / `E_CP_FINAL_BYPASS` | V4 | 第 6.5 节 |
| `W_HOOK_EXCLUSIVE` / `W_ACT_STATES` | V4 | 第 6.2 节；每幕状态超过设计目标 |
| `E_NO_MENU_PLAN` | 发行汇总（RELEASE） | 第 6.3 节 |
| `E_METRIC_MISSING` | 汇总 | 第 12.1 节 |
| `E_METRIC_UNKNOWN` / `E_REPLAY_DIVERGED` / `E_VERSION_LOCK` | LOAD | 第 12.1、8.3 节 |
| `E_TEXT_LENGTH` | TEXT | 第 7 节 |
| `F_ACT_ADVANCE` | 运行时故障 | 第 3.5 节 |

- **V2 首错顺序**：在 C0 第 12.1 节 V2 表的顺序之后依次追加 `E_ACT_FIELD`、`E_OFFSET_DEF`、`E_TERMINAL_TAGS`。
- 目录校验（`E_CATALOG_DEF`）与发行汇总（`E_METRIC_MISSING`）在 `Issue.layer` 中分别新增 `CATALOG`、`RELEASE` 两个取值；其余各层错误码的完整列表与优先级见〔验收 C1〕。
- 含义按本文扩展的旧码：`E_SCHEMA_VERSION`、`E_CLOCK_KEYS`、`E_CLOCK_END_UNBOUND`、`E_TIMEOUT_OMEN_MISSING`、`E_INTERRUPT_EXIT`、`E_EFFECT_AFTER_END`、`E_TIER_DEF`、`E_RANGE_DEF`、`E_STRUCTURE`、`E_DIM_LIMIT`、`E_CP_COUNT`、`E_SPOILER_TERM`。

---

## 7. 文本（修改 C0 第 7 节、编译器设计 TEXT 门禁）

### 7.1 剧透词许可（写死）

记 `F(K)` = 知识 K 的 `fact_refs`；`F(vis)` = 可见域中全部知识的 `fact_refs` 之并。

| 文本 | 允许出现剧透词的事实 | 另外的约束 |
|---|---|---|
| 笔记本条目 `<K>/journal` | 只限 `F(K)` | — |
| 第 k 幕的场景、选项、行为结果、局部事件、全局条件事件、tick 事件文本 | `F(vis(k))` | 叠加 C0 原 `min_knowledge` 规则 |
| tier_cross 事件文本 | `F(vis(tier_cross))`（全部幕的交集） | 同上 |
| 抉择点候选的选项文字 | 同场景文本（候选用语无豁免） | 候选对称规则（`E_CP_ASYMMETRIC`）改为可机检的长度条件：同一状态下同时显示的候选文字，`10 × 最长 ≤ 13 × 最短`（按 7.2 口径计字）；句式对称移到人工检查 |
| 叠加段落 | 按所属场景 | 同场景文本 |
| 结局文本 | 全部事实（C0 原例外） | — |
| 档案条目 | 只限其 `fact_refs` | 只在真结局后展示 |
| 幕目标 `goal_text` | 不得含任何剧透词 | — |

- 普通文本允许的事实取 `F(vis(x)) ∩ F(min_knowledge)`：既要在可见域内，又要在该文本位实际取样时已持有。各文本位的取样时刻、词表匹配方式（原码点连续子串、禁空词）与首访 / 重访的区分见〔验收 D1〕。

### 7.2 字数上限（M12a 静态检查，`E_TEXT_LENGTH`）

按去掉全部空白（Python 3.12 `str.isspace()` 为真的字符）后的 Unicode 码点数计；第 3.2 节等处的字数下限用同一口径：选项 24；行为结果 120；事件 100；场景首访 220、重访 80；叠加段落 80；笔记本 60；幕目标 60；档案标题 20、正文 200；结局 600。

### 7.3 单回合字数

M3 指标 `turn_chars_p95`（hard，max 350）：基线角色、贪心探索型全部耗时回合，`render_turn` → `resolve_text` 的完整输出（不含菜单、开局文本与常驻命令）按 7.2 口径计字，取 p95：升序排列后取下标 `(95 × n + 99) // 100 − 1`。换幕回合按 C0 第 11.2 节"进入新场景"渲染（追加入口场景文本与叠加段落）。只在 G6（全文生成）之后计算，G7 改文后重算。

---

## 8. 元层契约（新增 `contracts/meta.py`）

数值放在 `MetaConfig`（默认值见元层第 5.5 节），带版本号，改动即升版本。

### 8.1 目录

```
CatalogItem { id, name, description, tags: list[ItemTag] (1–3), kind: ItemKind,
              numeric: list[NumericModifier], uses: int | None, price: int | None (1..10000), rarity: Rarity }
              # kind == consumable ⇒ uses ∈ 1..3；kind == passive ⇒ uses is None；其余约束见 5.5
Catalog     { version: str, items: list[CatalogItem] }
```

- 目录冻结为 `catalog/<version>.frozen.json`。只增不删；停止投放改 `price = None`；任何改动（含改价）都发新版本，已发布版本的内容不可变。玩家已拥有的停发道具保留使用权，可以携带并满足钩子；但钩子的见证仍按第 6.2 节要求目录中有可购道具。
- 新版只能在原有顺序末尾追加道具，既有 ID 的标签、类型、次数、数值修正和稀有度不变。玩法改变须用新 ID。停发禁止兑换，不撤销剧本中已经声明的带出来源。
- 各字段的合法域（ID 唯一、标签去重、同类修正去重、实例 `uses_left` 与 kind 一致等）见〔验收 B1〕。

### 8.2 持久状态（单文件世界存档）

```
Profile { profile_id, created_at, name, background: BackgroundId | None,
          proficiency: tuple[int, ...], proficiency_xp: tuple[int, ...],
          erosion: int (0..E_MAX), points: int (0..10⁹),
          inventory: list[ItemInstance],
          carry: list[str],               # ≤ CARRY_SLOTS，instance_id 不重复且都在 inventory 中
          active_run: str | None,         # 进行中的 run_id；非空时 carry 中的实例被锁定
          status: "active" | "retired", hardcore: bool }
SettlementSummary { run_id, profile_id, scenario_id, package_sha256, ending: EndingId | "ABANDON",
                    outcome, points_delta, erosion_delta, items_lost, items_gained, xp_gained, settled_at }
World { schema_version, rules_version: str,          # MetaConfig 版本
        catalog_version: str, library_sha256: str,  # 当前目录及在用发行包清单
        profiles: list[Profile],
        main_arc: int, main_arc_scenarios: list[str],        # 推进过主线的 Meta.id，有序
        codex: list[{scenario_id, codex_id, title, text, world_anchors}],  # 首次解锁时的展示快照
        first_clears: list[{scenario_id, reward_key}],
        xp_claimed: list[{scenario_id, xp_key}],
        rest_claimed: list[str],                             # 用过免费休整的 Meta.id
        relics_claimed: list[{scenario_id, reward_key, item: CatalogItemId}],   # 已带出过的 relic
        history: list[SettlementSummary] }
```

- **世界存档是一个文件** `world.json`，每次写入都是"整份写同目录临时文件、刷盘、`os.replace`"。结算、训练、治疗、兑换、创角、退场都是对 `World` 的纯函数转换，一次提交。程序是单进程，所有世界变更串行执行，每次都基于内存中最新的 World。
- **角色锁**。只有 `status == active` 且 `active_run` 为空的角色可以开局或办理训练、治疗、兑换、换装。登记后该角色整份档案锁定到本局结算，其他角色可正常游玩。世界级一次性收益按结算提交顺序领取，以提交时最新的账本为准。
- **写入顺序**（写死，保证任何时刻断电都可恢复）：
  1. 开局：先写局存档（含不可变的开局快照与空动作表），再提交登记了 `active_run` 的 World。
  2. 启动时：`active_run` 已登记却找不到局存档 → 视为存档缺失，保留锁并只读诊断，恢复匹配的局存档后再继续（第 1 条已先写局存档）；局存档存在但没有任何 World 指向它、且 `history` 中无此 `run_id` → 删除该孤立局存档。
     - 局存档无法恢复时，玩家可在诊断界面确认**按放弃结清**。此时只用 World 中的信息结算：下场视为 `lost`、无收益；携带实例的次数保持不变（无法知道局内消耗）；按第 8.4 节第 4 步从 `carry` 中的非遗物遗失 1 件；侵蚀按 `lost` 加 `OUTCOME_EROSION`；`history` 记 `ABANDON` 并注明"局存档缺失"；随后清锁。
  3. 结算：先提交含新 `history` 记录的 World，再删除局存档。启动时发现局存档的 `run_id` 已在 `history` 中 → 视为已结算，只读，随后删除。
  4. 终止步已写入局存档但尚未结算时中断：下次启动重放到终局，**正常结算**，不得改为放弃。
- 各字段合法域、主键唯一与引用一致性见〔验收 B2〕。

### 8.3 局存档与重放

```
RunSave { schema_version, run_id, profile_id,
          package_sha256, contracts_version, catalog_version, rules_version,    # 版本锁
          profile_at_entry: Profile, entry_context: EntryContext,
          carried: list[ItemInstance], reserved: list[int], hook_instance: dict[HookId, str],
          oracle_seed: int (0..SEED_MAX),
          actions: list[ActionId], oracle_answers: list[ChoiceTrace],
          final_logical_key: str | None, numeric_state: list[int | None], saved_at }
```

- **开局**：
  1. 由携带实例推出开局上下文：钩子 h 满足，当且仅当某个携带实例的目录道具含 `requires_tag`。
  2. `hook_instance`：在匹配的实例中，优先 `kind == consumable` 且 `uses_left ≥ 1` 的，同类按槽位顺序取第一个；没有消耗型时取被动型。分配给钩子的消耗型实例 `reserved = 1`（`consume_on_use = false` 时同样预留，终局返还）；被动实例 `reserved = 0`。
  3. 唯一输入是从 `profile_at_entry` 取得的角色快照（八项熟练度、按第 8.5 节换算的侵蚀分段、按 `carry` 槽序取出的实例）。结合剧本和锁定目录按上两步推导钩子及预留，再构造 `ActorProfile` 与第 4.3 节的 `EntryContext`。未启用侵蚀绑定时只有后者的 `erosion_band` 为 None。局存档中重复存放的派生值只供核对。
  4. `run_id` 与 `oracle_seed` 的取法实现自定（之后只从存档读取）。
- **读档**（写死）：版本锁中任一项与当前运行环境不同 → `E_VERSION_LOCK`，只读诊断，恢复匹配环境后才可继续或放弃。否则用 `oracle_factory(oracle_seed, ActorProfile, catalog)` 从 `initial_state(entry_context)` 重放 `actions`，逐步比对 trace 与 `oracle_answers`，结束时比对 `final_logical_key` 与 `numeric_state`。任一不符 → `E_REPLAY_DIVERGED`。
- **一局只有一条存档线**：局存档按回合追加，读档只能从该局最新的检查点继续，不提供回到早期回合的分叉存档位（单人作品不需要"读旧档重来"；这样每局有唯一的动作序列与结算）。
- 每个检查点另存 `SHA256(logical_key_bytes(idx, s))` 的小写十六进制值与显示字段摘要，供重放核对〔验收 E1〕。
- 正式加载入口只接受 `PlayPackage`（第 9 节）；开发与测试用的裸剧本入口与之隔离。

### 8.4 结算

```
settle(world, run_save, package, catalog, config, *, abandon: bool, settled_at: str,
       heir: HeirSpec | None) -> (World, SettlementSummary)
HeirSpec { profile_id, name, created_at, proficiency: tuple[int, ...], background: BackgroundId | None }
```

确定性纯函数。`settle` 自己从 `run_save` 重放得到全部 `StepLog`、终局状态与 `numeric_state`，调用方不能另给终局或结局；`abandon` 只在重放未到终局时允许。`settled_at` 与 `heir`（仅在本局会触发退场时必填，配点须合法）由调用方提供并在结算前持久化。`run_id` 已在 `history` 中时返回 `(world, 原记录)`（幂等）；否则要求当前角色的 `active_run == run_id`，开局快照的 `active_run` 为空，其余角色字段逐项相同。角色、包或版本不符均拒绝。按以下顺序执行（写死）：

**第 1 步：确定下场**。正常结局取 `ending.meta`；放弃视为 `outcome = lost, reward = none`，没有结局 ID，不做任何与结局 ID 相关的登记。

**第 2 步：本局消耗**（所有下场都执行），按实例类型分支：
- **被动实例**：`reserved = 0`，`numeric_state = None`，永不扣次，`uses_left` 保持 None。
- **消耗型实例**：设开局次数 u、预留 r、数值层剩余可用 v（`0 ≤ v ≤ u − r`）。新次数 = `v + r − [r == 1 且该钩子 consume_on_use 且 hook_spent]`，因此落在 `[0, u]` 且钩子只扣一次。
- 新次数为 0 的实例从 `inventory` 与 `carry` **同时**移除。

**第 3 步：收益**。计分集合 Q 默认取本局 `seen_knowledge`。对 `survive` 和安全 `hidden`，Q 取**终局耗时回合开始前**的已获集合，即从终态 `seen_knowledge` 扣去该步 `knowledge_granted`。该步行为和事件新授的知识仍记入笔记，不能用来给本次撤离取得贡献资格或提高积分。令 `k = |Q ∩ key_knowledge_ids| / |key_knowledge_ids|`，`contrib = k > 0`。结算和 M3 的 `key_seen` 均取该分子。下表之外的项为 0。

| 下场 | 积分 | 首通登记 | 经验 | 带出 | 档案 | 主线 | 休整 |
|---|---|---|---|---|---|---|---|
| dead、lost（含隐藏死亡、放弃） | 0 | 无 | 0 | 无 | 无 | 无 | 无 |
| 安全的 `survive` 或 `hidden`，且 `contrib` 为假 | 0 | 无 | 0 | 无 | 无 | 无 | 无 |
| type `survive` 且 `contrib` 为真 | 按公式 | 有 | 按规则 | 仅 common | 无 | 无 | 按资格 |
| 安全的 `hidden` 且 `contrib` 为真 | 按公式 | 有 | 按规则 | 全部 | **无** | 无 | 按资格 |
| type `true_end` | 按公式 | 有 | 按规则 | 全部 | 解锁 | 按规则 | 按资格 |

- **积分**：唯一导出的纯评分函数 `score(ending_type, meta, key_seen, key_total, difficulty, first, config) -> int`，M3 与结算共用。表中积分为 0 的行直接返回 0；否则 `k = key_seen / key_total`，`raw = BASE_R[reward] × DIFF_MULT_PCT[difficulty]/100 × (30 + 70k)/100`，`first` 为假时再乘 `REPEAT_RATIO_PCT/100`，全程有理数计算，最后**四舍五入（半数进位）**为整数（例：65 × 10% = 6.5 → 7）。`first = (scenario_id, reward_key) ∉ first_clears`；"首通登记"为"有"的行在 `first` 为真时登记。
- **入账封顶**：`points` 加上本局积分后超过 10⁹ 时截到 10⁹，`SettlementSummary` 同时记录应得与实际到账。
- **经验**：按 `StepLog` 顺序：有检定、结果为 success、`action_granted` 非空的回合，取该行为的 `xp_key`（`ActionDef.xp_key`，缺省为行为 ID；副本升级时同一行为必须保持同一 `xp_key`，不同行为不得共用）。`(scenario_id, xp_key) ∉ xp_claimed` → 该标签 +1 并登记；同一 `xp_key` 在一局中只算第一次。每标签每局最多 `XP_CAP_PER_RUN`；**超出上限的那几次不登记**（以后的局仍可领取）。已在 `PROF_MAX` 的标签跳过且不登记；每次升档后按新档重新判断。经验达到 `XP_PER_LEVEL[当前档]` 时升一档，余量清零。`xp_claimed` 是世界级的，多个角色共享一次领取权。
- **带出**：每个 `exportable` 物品的数量 = `export_bank` 值 + 结局状态中的数量；每 1 个生成一个实例，`instance_id = hex(stable_hash(run_id, "export", 物品ID, 序号))`（序号按该物品从 0 起，`hex` 为小写、无前缀），`uses_left` 取目录 `uses`；新实例只进仓库，不进携带。**relic 去重**：`(scenario_id, reward_key, 目录道具)` 已在 `relics_claimed` 中时不再生成该 relic；首次生成时登记。common、rare 可重复获得。
- **档案**。对 `unlock_on` 含本结局的条目，按 `(scenario_id, codex_id)` 首次解锁时复制发行包中的展示内容。升级、停用和再次解锁都不覆盖，新增条目使用新 ID。
- **主线**：type `true_end` 且 `scenario_id ∉ main_arc_scenarios` → `main_arc += 1` 并登记。
- **休整资格**：outcome 为 `escaped`（不含带伤）、`contrib` 为真、`difficulty` 序号 ≥ `rating(profile_at_entry)`，且 `scenario_id ∉ rest_claimed` → 本局**可以**休整。是否实际使用、登记 `rest_claimed` 在第 5 步决定。

**第 4 步：遗失**（outcome ∈ {dead, lost}）：第 2 步之后仍在携带、稀有度不是 relic 的实例，按携带顺序排成列表 L；L 非空时删除 `Random(stable_hash(run_id, "loss")).choice(L)`（Python 3.12 `random.Random`），从 `inventory` 与 `carry` 同时移除；为空则跳过。

**第 5 步：侵蚀**：先算未减免的 `Δ0 = Σ_{meta_binding 变量} max(0, 结局档位 − 开局档位) + OUTCOME_EROSION[outcome]`；`OUTCOME_EROSION`：escaped 0、escaped_wounded 1、dead 3、lost 3。若本局可以休整且 `clamp(erosion + Δ0 − REST_RELIEF, 0, E_MAX) < clamp(erosion + Δ0, 0, E_MAX)`（即休整确实减免至少 1 点），则使用休整：`Δ = Δ0 − REST_RELIEF` 并登记 `rest_claimed`；否则 `Δ = Δ0`，不登记（资格留给以后）。`erosion = clamp(erosion + Δ, 0, E_MAX)`。`SettlementSummary.erosion_delta` 记截断后的实际差值（可为负）。

**第 6 步：退场**：`hardcore` 且 `erosion ≥ E_MAX` → 该角色 `status = retired`，并在本局全部结清之后按 `heir` 创建继承人：继承人 `hardcore = true`，`points = floor(旧角色本局结清后的余额 × HARDCORE_KEEP_POINTS_PCT / 100)`；旧角色仓库与携带中的 relic 实例从旧角色移出、转给继承人（每件只转一次，不留双份引用）；旧角色的非遗物随角色注销；熟练度、经验按 `heir` 配点重置，侵蚀为 0。世界级记录（档案、主线、账本、历史）不变。

**第 7 步：提交**：清空 `active_run`，追加 `history`，返回新 `World`。

- `rating(p) = clamp(1 + (Σ proficiency − 8) // 4, 1, 4)`。
- **训练**：花 `TRAIN_COST[当前档]` 升一档，该标签经验余量清零；已在 `PROF_MAX` 拒绝。**治疗**：每点费用 `min(HEAL_CAP, HEAL_BASE + HEAL_STEP × 当前侵蚀)`，逐点计算；侵蚀为 0 拒绝。所有消费先校验余额、目标与角色状态，任何一项不满足则整份 World 不变。
- **创角**：熟练度全 1，再分配 `NEW_CHARACTER_POINTS` 点（单项不超过 `NEW_CHARACTER_SINGLE_MAX`），或选一个背景预设（同样点数的固定分配，可再微调）。背景**只是配点预设**，不额外赠送修正或道具。
- **资产边界**。普通新角色积分、经验、侵蚀为 0，仓库和携带为空。模式在创角时选定，退场角色只读。高压传承依第 6 步覆盖初始资产，除此以外不在角色间转移资产。
- **兑换**。只允许兑换当前目录中有标价的道具。扣除相应积分，生成一个新实例放入该角色仓库，次数取目录初值，不自动携带。不提供回售。

### 8.5 MetaConfig

```
MetaConfig { version: str,
             BASE_R: dict[RewardClass, int], DIFF_MULT_PCT: dict[Difficulty, int], REPEAT_RATIO_PCT: int,
             XP_CAP_PER_RUN: int, XP_PER_LEVEL: tuple[int, int, int, int],
             TRAIN_COST: tuple[int, int, int, int], HEAL_BASE: int, HEAL_STEP: int, HEAL_CAP: int,
             REST_RELIEF: int, NEW_CHARACTER_POINTS: int, NEW_CHARACTER_SINGLE_MAX: int,
             HARDCORE_KEEP_POINTS_PCT: int, backgrounds: list[Background] }
Background { id: BackgroundId, name, description, proficiency_delta: tuple[int, ...] }  # Σ = NEW_CHARACTER_POINTS
```

- 侵蚀分段（写死）：0（0–3）、1（4–6）、2（7–10）。侵蚀的叙述表现只在展示层（主神空间、状态命令）按冻结的分段模板显示，不进入剧本条件与菜单。

### 8.6 版本升级（写死，取代跨版本继续游玩）

单人单机，没有必要支持"带着进行中的副本升级"：
- **升级前置条件**：World 中所有角色的 `active_run` 都为空。升级规则版本（MetaConfig）、目录版本、执行器版本或发行包时，若存在进行中的副本，拒绝升级（LOAD `E_ACTIVE_RUN_UPGRADE`），提示先用当前版本完成或放弃。
- 因此局存档的版本锁在正常使用中总是一致；`E_VERSION_LOCK` 只用于文件被手工替换的情形，此时给出只读诊断，不尝试结算。
- **目录兼容**（仅变更目录时）。世界当前目录用于兑换、实际装备、钩子匹配和结算，`RunSave.catalog_version` 锁住该版本。发行包记录的是冻结校验所用目录（无目录引用时可空）。切换目录时逐包核对，旧 ID 语义保持、所有引用仍有效且各钩子的首个可购见证不变时，原包可继续上架。见证变化时须按新目录重验并重新发行，未通过或无见证就停用。新增道具只可能落入已验证的开局集合（第 4.3 节），数值变化不改变分支支撑集。
- 在用发行包清单按稳定副本 ID 指向唯一包摘要，随目录版本一起由 World 选定。`library_sha256` 取该清单的 JCS SHA-256。旧包保留只读，不允许从旧清单开局。
- World 的升级是一次原子提交：目录、新包等不可变对象先写入，最后一次 `os.replace` 切换到新 World。

---

## 9. 发行投影

```
PlayScenario   # Scenario 去掉：truth、archetype_data、全部 narration_seed、spoiler_terms、
               # KnowledgeDef.fact_refs 与 note、各变量 note
PlayPackage { play: PlayScenario, key_knowledge_ids: tuple[KnowledgeId, ...],
              catalog_version: str | None, source_sha256: str, sha256: str }
project_for_play(frozen: FrozenScenario) -> PlayPackage
```

- `catalog_version` 取冻结来源的 `Provenance.catalog_version`，与世界当前目录的兼容条件见第 8.6 节。
- `sha256` = SHA-256(JCS(PlayPackage 去掉 `sha256` 字段后的全部内容))。加载时先按原版本规则校验再使用。
- 派生关系（写死，`project_for_play` 构造，正式加载时复核本地可查的部分）：`source_sha256 = frozen.sha256`；`key_knowledge_ids = tuple(k for k in index.knowledge_ids if k in key_knowledge(source) and k 不是摘要知识)`，必须非空、无重复、都是包内知识。
- `codex_entries` 保留（去掉 `fact_refs`），运行时只在解锁后展示。`PlayScenario` 各子模型的字段白名单见〔验收 E2〕。本地哈希只防损坏与误用，不防玩家查看文件。

---

## 10. 分幕对照测试（硬门禁）

**参照语义**：M1 提供仅供测试的开关 `_projection: bool = True`。为 False 时，第 7.5 步只切换 `scene`、`return_scene`、`step`、`visited` 并清零 `edge_prev`；不清零、不重置其他字段，可带出物不转存。

**归一化映射 π**：对参照语义下的状态 h，π(h) = 以 h 的当前幕为准做投影：只保留 `vis(当前幕)` 中的非档位变量，其余重置为初值；`used`、`fired` 只保留当前幕行为与事件的位；`edge_prev` 只保留当前幕事件的位。

**比较项**（逐开局，开局来源和合验项按第 8、9 项归并）：
1. 状态对应：参照图中每个可达状态 h，π(h) 在投影图中可达；投影图中每个状态都是某个 π(h)。
2. 菜单：h 与 π(h) 的菜单（标签、可选性）相同。
3. 转移：同一行为与同一 trace，两边要么产生同一故障码，要么 `π(参照后继) == 投影后继`（逻辑部分）且 `rendered` 相同。
4. 性质：注定转移分类按实际拥有该边的开局逐一比较。在对应键上，`safe_win`、注定、`dist_true`、`dist_safe`、`luck`、`maxturns`、`reach_scenes`、`reach_events` 相同（用 `export_proof_details`）。
5. 文本：比较 `text_usage` 的 `min_knowledge` 之前，**两侧**都先把每次取样的知识快照限制到取样时实际所在幕的 `vis` 上，再按 (slot, 变体) 求交。（只裁参照侧会误拒：结局对象的 vis 是多幕交集，比取样时的可见域小。）
6. 同路径量：固定种子跑同一组模拟，逐局比较 `visited`、`knowledge_granted` 序列、`hook_spent`、可带出物**总量**（`export_bank + items` 合计，而非分别相等）与 `settle` 的结果。
7. 故障见证：一边报出的故障路径，在另一边按开局、动作与**答案**前缀重放，必须产生同一故障码；不要求两边选中同一条见证。
8. 开局来源按投影键比较。`src_proj(k) = ⋃{src_ref(h) | π(h) = k}`，即逐开局比较是否属于该集合。不能要求每个参照历史单独带齐全部来源，也不能让一个开局借用另一个开局的早到证据。同路径量仍按第 6 项比较。
9. 补充比较 `dist_act_true`、`path_usage`、`timeout_silent_turns`、`clock_pressure`、撤离集合与 `w`、菜单保底和第 6.5 节判决。不要求两图规模、首次见证、合成缓存命中数或内存相同。参照侧只在有上界的测试夹具上运行，正式剧本不跑参照图。

**夹具**（`fixtures/acts/`，`acts_test` 规模档）：
- 正例：**三幕接力**（A→B→C，两次换幕）；多入口合流；接口传递与不传递；入口偏移三档；空装与带钩两个开局，带钩开局分别覆盖钩子使用与未使用的路线，另测未使用且不传钩子物品时与空装在后幕合流、再走一步仍有两个来源；"带钩早到、空装迟到"的跨幕注定（第 6.3 节逐开局判定）；打断场景中换幕；once 行为；on_edge 事件（含"接口 flag 首步翻转"与"先点纯展示"）；tier_cross 事件；跨幕可带出物（接力两幕、提前结局、获得后部分使用）；隐藏死亡但另有稳定生路；两件互斥装备映射到同一开局。
- 负例（断言预期错误码与见证可重放）：只有隐藏死亡作保底；越域结局变体；无征兆的跨幕长必败；入口存在待触发事件；分支超预算（单独测试，含恰等上限通过、多 1 拒绝）；授予最后一份摘要材料的行为同时换幕（`E_SUMMARY_UNDELIVERED`）；跨幕 `move_to` 的 V3 拒绝与绕过静态层后的 `F_ACT_SCOPE`。
- 正例跑完 M2、M3 与 `settle`；全部比较项一致才算通过。

---

## 11. 规模档配置（取代 C0 第 13.1 节）

```
ScaleConfig {
  tier; acts: (int, int); scenes: (int, int); actions: (int, int)        # 全剧本
  ticks_per_act: (int, int); max_steps_per_act: int
  max_tiered_vars
  max_irreversible_flags; max_reversible_flags; max_effectful_once        # 每幕（按归属幕）
  max_knowledge; max_knowledge_per_act                                    # 全剧本 / 每幕 vis(k) 中的知识数
  max_interface_vars; max_hooks; max_entry_bindings
  state_budget_per_act; edge_budget_per_act; max_step_branches; act_state_target
  redundancy_key; redundancy_final; min_choice_points; requires_cross_act_cp: bool
}
```

| 字段 | small | medium | acts_test |
|---|---|---|---|
| acts | (1, 1) | (3, 4) | (2, 3) |
| scenes / actions | (8, 12) / (60, 100) | (20, 30) / (200, 300) | (4, 10) / (15, 60) |
| ticks_per_act / max_steps_per_act | (4, 6) / 24 | (4, 6) / 18 | (2, 4) / 12 |
| max_tiered_vars | 2 | 3 | 2 |
| 每幕 不可逆 / 可逆 flag / 有效果 once | 8 / 4 / 12 | 8 / 2 / 6 | 6 / 2 / 6 |
| max_knowledge / per_act | 25 / 25 | 60 / 12 | 12 / 8 |
| max_interface_vars | 0 | 5 | 3 |
| max_hooks / max_entry_bindings | 1 / 0 | 1 / 0 | 1 / 0 |
| state_budget_per_act / edge_budget_per_act | 10⁶ / 4×10⁶ | 10⁶ / 4×10⁶ | 10⁵ / 4×10⁵ |
| max_step_branches | 256 | 256 | 256 |
| act_state_target（软，超出报 `W_ACT_STATES`） | 150,000 | 150,000 | — |
| redundancy_key / redundancy_final | 2 / 3 | 3 / 3 | 1 / 1 |
| min_choice_points / requires_cross_act_cp | 2 / 否 | 3 / 是 | 1 / 否 |

- 中档"每幕 16–18 步"：18 是校验上限，16–18 是生成目标（16 不是拒绝下限）；"每幕 10–15 万状态"是生成目标，`act_state_target` 只报警告，只计真实状态（合成另报）；恰等目标不警告。
- `E_DIM_LIMIT` 按上表口径检查。冗余阈值 ≤ 3（三元组枚举不变）。
- **正式档配置不可覆盖**：`small`、`medium` 的 ScaleConfig 与发行指标注册表由档位、`Meta.difficulty` 与规则版本唯一确定并冻结，调用方不能传入自定义值。`acts_test` 与技术夹具通过单独的测试入口传入配置，其产物不得进入发行。
- `acts_test` 的 `min_choice_points = 1` 表示只要求一个 final 抉择点，**明确豁免** C0 "至少一个 mid 加一个 final"的要求；该档只用于测试。
- 每幕计数口径（flag、知识、接口、有效果 once 等）见〔验收 C2〕。

---

## 12. 模拟与指标（修改 C0 第 13.2、13.5 节）

### 12.1 指标注册表

每项指标登记：名称、生产者、角色、开局、hard / soft、阈值。`MetricsConfig` 中出现未注册的名称 → LOAD `E_METRIC_UNKNOWN`。**发行注册表**由档位、`Meta.difficulty` 与规则版本唯一生成（下表加难度覆盖），含本批 `sim_runs` 与种子；正式发行不读调用方提供的阈值表，空表、重复项、把 hard 改为 soft、非有限阈值一律拒绝。只有技术夹具允许空表。**发行验收汇总器**（M10；Phase 1 之前由 `sim check` 代行）合并 M2、M3、M12a 的产出，检查注册表中每个 hard 指标都有值，缺失报 `E_METRIC_MISSING`。soft 指标缺值时记录原因（`Report.stats_missing: list[(name, reason)]`），不报错；`Report.stats` 中禁止 NaN 与无穷。发行还须有第 6.3 节最终菜单保底的通过判决，缺失不得发行。纯 M2 入口（只校验）不做发行验收。报告的键含角色、策略与开局，避免同名覆盖〔验收 F1〕。

**精确比较**（写死）：比例类指标一律保留整数分子与分母，阈值按十进制精确解析为有理数，hard 判定用整数交叉相乘，不用浮点。例：`knowledge_gap` 在两组局数相同为 N 时判定 `100 × (wins_informed − wins_greedy) ≥ pct × N`；两组局数不同 → 报"矩阵不完整"并拒绝。分位数用整数最近秩。报告中的小数只用于显示，在判定之后生成。

| 名称 | 生产者 | 角色 / 开局 | 类型 | 阈值 |
|---|---|---|---|---|
| `meaningful_ratio`、`display_ratio`、`clock_pressure`、`luck_dependency`、`safe_min_turns`、`timeout_silent_turns` | M2 | 基线 / c0（`timeout_silent_turns` 为 R∪） | C0 原表 | C0 原表；难度覆盖见下 |
| `act_states_max` | M2 | — | soft | 只报告 |
| `cost_dilemmas` | M2（按剧本静态计算一次，C0 原口径） | — | C0 原表 | C0 原表 |
| `option_density`、`info_drought_p90`、`knowledge_gap`、`informed_true_rate`、`ending_diversity` | M3 | 基线 / c0 | C0 原表 | C0 原表；难度覆盖见下 |
| `weak_informed_true_rate` | M3 | 弱 / c0 | hard | ≥ 0.30 |
| `strong_knowledge_gap` | M3 | 强 / c0 空装 | hard | ≥ 0.25 |
| `hook_knowledge_gap` | M3 | 强 / 见证开局 | soft | 只报告，无钩子时记“不适用（无钩子）” |
| `turn_chars_p95` | M3（G6 之后） | 基线 / c0 | hard | ≤ 350 |
| `survive_floor_ratio` | M3 | 基线 / c0 | soft | 只报告 |
| `route_diversity`、`mid_divergence` | M3 | 基线 / c0 | soft | 未定义时记缺值原因（路线少于两局记"样本不足"，不得写 0） |

- **难度覆盖**：元层第 13 节的难度表是**生成目标**，同时作为 `informed_true_rate` 下限与 `luck_dependency` 上限的**显式覆盖**（取代 C0 原表的 0.50 与 3）。每个剧本按冻结的 `Meta.difficulty` 取阈值；模拟实测值只归档，推荐与结算均按冻结难度。
- 技术夹具（F1）的 metrics 阈值可以为空，不作发行校准。

### 12.2 角色与策略

- **同开局对照**。基线取 `BASELINE_PROFILE`，弱角色熟练度全 0、band 2，强角色熟练度全 3、band 0。三者都空装、开局 c0。另有钩子时，加跑一组强角色带钩样本，槽 0 放 `witness(h)` 的一个满次数实例，按第 8.3 节推导开局。各项 gap 均取本组知情型真结局率减贪心型真结局率。
- **角色来源**。模拟的 `loadout` 是第 8.3 节同形的角色快照（熟练度、侵蚀分段、有序携带实例），按本节各组设置构造。与实玩共用推导规则，禁止另传 `profile` 或指定开局。
- **配对**。三个空装角色各跑全部策略，带钩样本只跑知情与贪心。每格 `sim_runs` 局。按（角色、开局、策略）分组，原四策略的多样性指标不混入撤离型或带钩记录。各角色同局号同策略共用种子。知情与贪心还共用 C0 第 13.5 节的两路种子，均以 `"informed"` 代入 `policy.name`。两者作答都先抽一次均匀盲选，知情型有可推答案时再覆盖。两路随机流仍彼此独立，首次决策分歧后轨迹可分开。
- `knowledge_gap` 衡量这对策略在给定样本中的胜率差。强角色硬门只检验提高熟练度后差距是否保留。带钩结果受菜单变化影响，单列观察。这些值都不能证明真人推理能力或覆盖所有装备组合。
- **`due(cp)`**：只考虑 `cp.scene` 属于当前幕的抉择点；条件 (b) 为 `total_steps(cur) − s.step ≤ dist_act_true(s) + steps_per_tick(cur)`；`dist_act_true(s)` 为 None 时取 `completed_ticks(s) ≥ ticks(cur) − 1`。
- **静态场景图**只含本幕 normal 场景与本幕 `move_to` 边；`seek` 不跨幕。"就地停留"的候选须排除任一结果含 `move_to`、`enter_interrupt`、`exit_interrupt`、`advance_act` 或 `end_scenario` 的行为；候选为空时回到探索选择。
- **每局步数上限**：`Σ_k total_steps(k) + 幕数` 个耗时回合。
- **撤离型**（`evacuate`）：目标为 type `survive` 的安全终点。逆序计算 `w(s)`：survive 安全终点为 0，其他终止状态与故障为 ∞；非终止状态 `w(s) = min over 可选非展示行为 a ( time_cost(a) + max over 分支 w(s′) )`。`EV = {s : w(s) 有限}`，即存在一个行为其全部分支都保证撤离。`s ∈ EV` 时选达到最小值的行为（平局按声明顺序）；`s ∉ EV` 时按速通型选择，并记一次"回退"。
- **`survive_floor_ratio`**：只在 `initial_state(c0) ∈ EV` 时发布，= 撤离型全部局（失败计 0）的积分总和 ÷ 知情型全部局的积分总和（两组局数相同，积分都按首通用 `score` 计算）。初态不在 EV → 缺值原因"无保证撤离"；分母为 0 → 缺值原因"知情型零收益"。
- 撤离型使用完整状态，以上比值只比较两种策略的首通积分。另按角色、开局、策略及结局类型附重复积分总和与耗时回合总数（同批轨迹按 `first = false` 重新计分，失败计零，含安全隐藏结局）。这些明细不计入指标注册表。两者都不能证明不存在更赚钱的路线。
- `RunRecord` 新增：`profile`、`entry_context`、第 8.4 节的计分集合 Q、`final_seen_knowledge`、`final_export_bank`、`turn_chars: list[int]`、`guaranteed_at_entry: bool`、`fallback_count: int`。
- `simulate(sc, idx, policy, oracle_factory, n, seed, analysis, plugin, *, loadout, catalog)`；`sim_metrics` 按 `(角色, 开局, 策略)` 接收记录，另接收 `MetaConfig` 与计分所需的 `key_knowledge_ids`。种子派生按本节配对规则，不含角色名或开局。

---

## 13. 流水线契约（修改 C0 第 14 节；**已冻结，正文见 [`C0-v2-pipeline.md`](C0-v2-pipeline.md)**）

- `GenSpec` 增加 `difficulty`、`world_anchors`（≤ 2）、`content_prefs`、`catalog_version`。
- `MacroPlan`：删除顶层 `time` 与 `ticks`；`acts` 每项含 `time`、幕钟规划、**入口槽**（G2 只定槽位与用途，G3 生成场景后把槽绑定到场景 ID）、`entry_offset`、`goal_text`、`interface_plan`、本幕拥有的全局变量与全局事件；`endings` 每项带 `meta`；另有 `entry_hooks`、`codex_plan`、摘要知识规划。
- 合并顺序（G5.5）：全局事件按 MacroPlan 顺序，再按场景顺序合并局部事件（C0 第 14.6 节不变）；钩子、档案 ID 在 G2 分配。
- 阶段门：G5.5 之前只做静态预算估算（每幕知识数、接口数、flag 与 once 数）；G5.5 合并后做精确的状态图校验；G6 之后计算 `turn_chars_p95` 与 TEXT 门；`survive_floor_ratio` 在有预发行快照后计算。笔记本条目与档案正文由 G6 生成。
- 生成通过率、盲测与性能的计量口径见裁定稿第 8.2–8.3 节。
- 待第 13 节单独冻结时处理（GPT 复审 N29）：G5.5 合并时 `journal` 尚未生成，需要结构版单独类型或明确的不可发行占位；G6 后重建完整模型并验词表，G7 改文后重算 p95 与 TEXT，改条件、效果或绑定则重跑图与模拟。

---

## 14. 生产与消费对照表的增补（C0 第 17 节）

| 模块 | 需要的数据 | 提供方 |
|---|---|---|
| M1 | 归属幕、每幕时钟、可带出物与钩子下标 | `ScenarioIndex`（C0） |
| M1 | 生效的修正 | `Oracle.applied()`（M13） |
| M1 | 代价类别、态度类别与极性、是否饱和 | `TieredDef` + 实时档位 |
| M2 | 开局集合、目录见证 | `entry_contexts(sc, catalog)`、`initial_state`、冻结目录 |
| M2 | 换幕转移、终止来源 | `StepLog.act_advanced`、`terminated_by` |
| 发行汇总 | 菜单保底判决 | M2 对最终菜单复用真实图与保底回合数递推（第 6.3 节） |
| 插件 | 开局、基线、抉择后果 | `Analysis.entry_keys/keys/state/menu/edges/in_baseline/dist_true/dist_safe` |
| M3 | 角色参数、装备、开局 | 第 8.3、12.2 节的角色快照与推导规则、`oracle_factory(seed, profile, catalog)` |
| M3 | 本幕距离、评分 | `Analysis.dist_act_true`；`score`（meta.py） |
| M3 | 单回合字数 | `render_turn`、`resolve_text`（M1） |
| M12a | 编译期盲测题 | M2 的可推理状态见证路径（第 6.5 节）经 M1 重放的笔记本与该状态候选文字，见编译器设计第 4.3 节 |
| 汇总器 | 各指标 | M2 `Report.stats`、M3 `sim_metrics`、M12a |
| M11 | 发行包 | `PlayPackage`、`project_for_play` |
| M11 | 笔记本 | `State.seen_knowledge` + `KnowledgeDef.journal`，顺序取各步 `knowledge_granted` |
| M11 | 回顾 | 重放得到的 `StepLog`（实际经过的场景边、最近 3 回合的 `rendered`）+ `Act.goal_text` |
| M11 | 修正角标 | `StepLog.modifiers_applied` |
| M11 | 存档、读档、结算、世界存档 | `RunSave`、`settle`、`World`（meta.py）；原子写入由存储层实现 |
| 结算 | 关键知识、可带出物、修正剩余次数、目录稀有度 | `PlayPackage.key_knowledge_ids`；`export_bank` + 结局 `items`；`Oracle.numeric_state()`；`Catalog` |
| 本地日志 | 每回合记录 | JSONL：局头记录 `run_id`、`source_sha256`、包摘要、目录、规则与执行器版本、开局；每回合记录回合序号、场景前后、菜单、所选行为、trace、`knowledge_granted`、真实活跃耗时（字段细节〔验收 E3〕）。抉择正确率离线按 `source_sha256` 关联完整剧本计算；运行时不读取抉择答案 |
| 主神空间 | 档案、元剧情节点 | `World.codex`、`World.main_arc`、元剧情包 |

---

## 15. rc7 实现验收（增补 C0 第 15 节；细项见 C0-v2-acceptance-backlog.md）

1. 第 1 节 C1–C6 与 F13 各有"修复前失败、修复后通过"的回归测试（复现脚本见标签 `contracts-2.0` 中 `docs/design/gpt-review.md` 第 188–386 行与 `docs/design/gpt-final-review.md` 附录）。C6 另测"只保留索引时剧本存活、释放索引并回收后为 0"。
2. 第 0.1 节迁移：两份补录可完成迁移；回归按五层执行。
3. 第 5.6 节数值层契约测试（整数断言）。
4. 第 4.2 节纯展示引理测试覆盖多开局与换幕入口。
5. 第 10 节分幕对照测试通过（正例全部一致、负例按预期报错）。
6. `settle` 单元测试：第 8.4 节每一步与表中每一行；首通与重复；零贡献安全隐藏结局、终局回合赠线索（同块结束、后续事件结束两种）与前一回合取得线索；放弃；死亡遗失不丢遗物；带出稀有度限制与 relic 去重；被动携带不报错；钩子只扣一次；经验上限与"超出不登记"；改行为 ID 但保留 `xp_key` 不重领；主线去重；休整只在实际减免时消耗资格；退场后的传承（遗物只转一次）；幂等返回原记录。
7. 世界存档：在第 8.2 节每个写入点注入中断后恢复，文件要么是旧快照、要么是新快照，绝不混合；开局与结算中断后能继续或结清。
8. 局存档：每个存档点读档后重放到下一次检定与终局，菜单、结果、次数、净资产与不中断的连续运行一致。
9. 字节金样：剧本、发行包、世界存档、局存档的跨进程序列化一致（第 1.1 节），含 U+E000 与 U+10000 混排的排序金样。
10. 精确比较：每个 hard 比例指标测试"恰等阈值、上下各差 1 胜"三种输入（第 12.1 节）。
11. 修正逐步金样：压线换幕、同一步集齐摘要、被动钩子、部分生效、耗尽与饱和（第 3.7、5.4 节）。
12. [`C0-v2-acceptance-backlog.md`](C0-v2-acceptance-backlog.md) 中分配给各模块的条目。

---

## 16. 对 GPT 最终审查（F1–F30）的处理

| F | 处理 | 位置 |
|---|---|---|
| F1 | 结局与 tier_cross 按可能生效的幕取可见域交集；多幕下 tier_cross 不得移动、进出打断或换幕 | 3.6 |
| F2 | `edge_prev` 一律初始化为 false，不预扫 | 4.2、4.3 |
| F3 | 可带出物初值必须为 0；离开可见域时转存一次并清零 | 3.2、4.2 |
| F4 | 首个实际执行到的终止效果生效；末格恰好一个去向事件；征兆须在其前；tick ID 全剧唯一 | 3.3、4.2 |
| F5 | 对照测试改为基于归一化映射 π 的等价比较；证明明细导出；`acts_test`（原 twoact_test）规模档 | 6.4、10、11 |
| F6 | 冻结目录快照参与校验；钩子必须有可携带见证；运行时由实例推出开局 | 4.3、6.2、8.3 |
| F7 | 次数归属实例并共享；钩子预留一次；被动先合并，消耗型按槽与下标且有边际收益才扣；遗物只能是被动 | 5.4、5.5、8.4 |
| F8 | 每种下场的收益与记录写成表；失败类奖励固定为无；放弃独立处理；先结清本局再传承 | 3.4、8.4 |
| F9 | `settle` 补全入参与返回；单文件世界存档原子提交；一个角色一个进行中的副本 | 8.2、8.4 |
| F10 | 指标注册表、汇总器、缺值原因，禁止 NaN | 12.1 |
| F11 | 迁移补录清单与两份已审核补录；回归分五层；技术夹具独立配置 | 0.1 |
| F12 | 概率改为整数权重；修正总量与目录条数受限；预览不扣次 | 5.3–5.6 |
| F13 | 距离用 None；`time_cost` 上界（现行实现缺陷，Phase 0 收尾修复） | 1 |
| F14 | 开局位集传播；独占内容按 ID 集合差三栏报告；轨迹带开局；确定性顺序 | 6.2 |
| F15 | 换幕计入关键知识；摘要知识的严格形式与冗余规则；跨幕抉择改为 V4 新码 | 3.7、3.8、6.5 |
| F16 | 跨幕注定只用真实同形入口判超时；末格判断改用 `terminated_by` | 6.3 |
| F17 | `clock_pressure` 改为最优真结局路线上最忙一幕的占用率；`dist_act_true` 递推写死 | 6.3 |
| F18 | `StepLog` 记投影前快照与首次授予顺序；回顾用实际经过的边与幕目标；日志字段 | 4.2、14 |
| F19 | 发行包哈希覆盖全部载荷；局存档版本锁与终态核对；正式与开发加载入口隔离 | 8.3、9 |
| F20 | 全部 JCS 载荷的整数域、集合排序、字节金样 | 1.1 |
| F21 | 稳定奖励键与经验键；世界级档案与结算历史；满级、超上限、训练余量、取整与传承顺序写死 | 3.4、8.2、8.4 |
| F22 | 背景只做等值配点预设；休整改为每副本一次、无伤、有贡献；侵蚀叙述只在展示层 | 8.4、8.5 |
| F23 | 档案只在真结局解锁；剧透词许可表 | 3.4、7.1 |
| F24 | 分支按询问树叶子计（含故障）；主图与合成图同受限；按源幕计数；超限返回报告与上下文 | 6.1 |
| F25 | 难度表为生成目标并显式覆盖两项阈值；三类角色的装备与开局写死；配对种子；停留排除终止行为 | 12 |
| F26 | 撤离型改为保证撤离集合上最坏耗时最小；评分函数抽出；失败计 0 | 12.2 |
| F27 | 入口槽；阶段门：静态估算 → 合并后精确校验 → G6 后字数 | 7.3、13 |
| F28 | 新字段的层级与错误码；`large` 删除；V2 首错顺序 | 2.3、3.1–3.4、6.6 |
| F29 | 冻结范围（第 13 节单独冻结）；计量口径见裁定稿第 4 节 | 页首、13、裁定稿 |
| F30 | C6 验收补索引寿命测试 | 1、15 |

---

## 17. 对 GPT 全面复审（N01–N30）的处理

分类：**契约** = 本文写入会改变判决的规则；**简化** = 用一条更强的产品规则让问题不再出现；**验收** = 契约只留原则，细节进 [`C0-v2-acceptance-backlog.md`](C0-v2-acceptance-backlog.md)；**延后** = 随第 13 节单独冻结。

| N | 分类 | 处理 | 位置 |
|---|---|---|---|
| N01 | 契约 | 补录增加 `scenario_id`、`source_sha256`、可选 `note`；严格校验与键集合恰好覆盖；两份补录已改 | 0.1 |
| N02 | 契约 + 验收 | 迁移为纯函数返回四元组，冻结单独一步；裸输入来源为空；hidden 奖励键用结局 ID；不能迁移的输入；夹具配置机械转换 | 0.1；〔A1〕 |
| N03 | 契约 + 验收 | 版本号全匹配正则；哈希按写入版本；集合按元素 JCS 字节排序、重复报错；各模型的无序字段清单 | 0、1.1；〔A2〕 |
| N04 | 验收 | Phase 0 回归的故障层隔离与新断言 | 〔A3〕 |
| N05 | 契约 | `unsafe_terminal` 定义；CI、BG 的定义与引用位置；新 ID 规则 | 2.2、2.3 |
| N06 | 契约 | `act` 省略即 null；非条件事件两字段同为 None；单幕 tier_cross 归属；`F_ACT_SCOPE` | 3.1、3.5 |
| N07 | 契约 | 摘要改为真实转移上的后置条件 `E_SUMMARY_UNDELIVERED`；材料须全局、≥2、集合互异 | 3.7 |
| N08 | 契约 | `infer_closure` 与 `proof_closure` 分开；`key_knowledge_ids` 不含摘要；跨幕抉择取全部非故障分支 | 3.8、6.5 |
| N09 | 契约 + 验收 | 终止效果一律禁 tags（`E_TERMINAL_TAGS`）；去向事件排在末格最后；时间、快照、`action_changed` 等日志细节 | 3.3、3.5；〔C3〕 |
| N10 | 契约 + 验收 | 唯一谓词 `eligible` 与 `witness(h)`；passive 的 uses 为 None；目录只追加、改价也升版本；停发道具保留使用权 | 6.2、8.1；〔B1〕 |
| N11 | 契约 | 修正逐条裁剪、只在改变 P 时生效与扣次；`query_ordinal`、`delta`；预览纯读；饱和仍抽样；单结果不抽样 | 5.3、5.4 |
| N12 | 契约 | 按首次展开的答案叶计边；合成搜索不短路；超限检测顺序与恰等通过 | 6.1 |
| N13 | 验收 | 发现序、见证结构、`meaningful_ratio` 计数、`TextUsage` 去重（来源位一次拓扑传播已证明等价） | 〔C4〕 |
| N14 | 契约 | 跨幕注定只在实际换幕目标上建索引、逐开局判定、不得借用其他开局的早到 | 6.3 |
| N15 | 契约 + 验收 | None 不参与运算；`dist_act_true` 判断顺序；`CATALOG`、`RELEASE` 层；完整错误码表 | 6.3、6.6；〔C1〕 |
| N16 | 契约 + 验收 | 删除候选用语豁免；叠加段按场景；`10×最长 ≤ 13×最短`；计字口径与 p95 下标；取样时刻与首访 / 重访 | 7；〔D1〕 |
| N17 | 验收 | 世界、角色、规则的完整合法域；入账封顶写入契约 | 8.4；〔B2〕 |
| N18 | 契约 | 结算按实例类型分支；耗尽与遗失同时移出两表；遗失用 `Random(...).choice`；新实例编号；遗物转移不留双份 | 8.3、8.4 |
| N19 | 契约 | 单一 `score` 带结局类型；首通登记列；安全 hidden 不解锁档案；稳定 `xp_key`；同键一局只算一次 | 3.2、8.4 |
| N20 | 简化 + 契约 | 单进程串行；开局先局档后世界、结算先世界后删局档；启动时清孤立锁与孤立局档；终局后中断照常结算；`settle` 自行重放，`settled_at` 与 `heir` 作为参数 | 8.2、8.4 |
| N21 | 简化 | 有进行中副本时禁止升级（`E_ACTIVE_RUN_UPGRADE`），跨版本继续不再需要 | 8.6 |
| N22 | 契约 + 验收 | `source_sha256` 与 `key_knowledge_ids` 的派生关系；Play 字段白名单 | 9；〔E2〕 |
| N23 | 契约 + 验收 | 文本比较两侧都按取样时的幕裁剪；补充比较项；参照图只在测试夹具上运行；证明与路径量测试 | 10；〔C5〕 |
| N24 | 契约 + 验收 | `acts_test`（2–3 幕）与三幕接力夹具；正式档配置不可覆盖；mid 豁免明示；每幕计数口径 | 10、11；〔C2〕 |
| N25 | 契约 | hard 指标一律有理数精确比较 | 12.1 |
| N26 | 契约 + 验收 | 发行注册表唯一生成；`cost_dilemmas` 留在 M2；未定义不写 0；报告键 | 12.1；〔F1〕 |
| N27 | 契约 | EV 外为 ∞；只有初态有保证时才发布保底比；记录回退 | 12.2 |
| N28 | 契约 | 角色只从一份携带快照推出；强角色用同一见证；停留排除全部空间与终止效果 | 8.3、12.2 |
| N29 | 延后 | 记入第 13 节待办 | 13 |
| N30 | 简化 + 验收 | 一局只有一条存档线（不提供早期回合分叉存档）；局头带来源摘要；日志字段与重放不重复追加 | 8.3、14；〔E1、E3〕 |

**经济建议的处理**：安全 hidden 重复刷遗物 → relic 按 `(副本, 奖励键, 道具)` 去重；多个摘要虚增 k → 摘要不计入 `key_knowledge_ids`，且同材料集合的摘要禁止重复；休整资格白白耗掉 → 只在实际减免至少 1 点时消耗。零知识重复真结局的收益保留（记忆优势是玩法的一部分），M3 另报重复局收益供观察。

## 18. rc7 修订

本节按 rc7 设计复审报告（标签 `contracts-2.0` 中的 `docs/design/gpt-rc7-design-review.md`）的编号列出改动。页首与第 15 节的版本从 rc6 改为 rc7 待审，拟冻结范围补齐第 17、18 节。第 13 节仍单独审签。第 16、17 节只记录当时的处理。

| 编号 | 本文位置 | rc6 | rc7 |
|---|---|---|---|
| D01 | 0.1、6.2–6.3、6.6、10、12.1、14 | 全状态策略可获救即通过 | 另验按耗时回合与实际菜单能执行的保底策略。两份迁移样板单验新增性质 |
| D02 | 0.1、6.2、6.5–6.6、10、14 | 终局题只须可推，后幕场景有差即算分歧 | 终局题须有可推且答对才可通往真结局的状态，真结局路径至少答对一题。跨幕两边均有可生还的后幕场景且集合有别 |
| D03 | 3.7–3.8 | 摘要事实范围及条件一侧的展开未定 | 事实限于材料，防门控双向展开，推理仍在摘要处停止 |
| D04 | 7.1、14 | 盲测按依赖汇集线索 | 从一条真实前缀还原笔记和候选，与仅候选组对照。同步编译器的文字规则 |
| D05 | 8.4、12.2、15 | 安全隐藏结局零调查也能积累，终局赠线索可计贡献 | 普通生还和安全隐藏结局按终局回合前的贡献发奖，另报重复积分和耗时 |
| D06 | 8.3、12.2、14 | 仅凭携带推导角色 | 熟练度、侵蚀分段、有序实例共同作为唯一输入，统一推导角色和开局 |
| D07 | 6.2、12.1–12.2 | 强角色硬门混入钩子菜单，两策略独立抽样 | 空装同开局硬门，带钩另报，知情与贪心配对。难度推荐按冻结目标 |
| D08 | 8.2–8.4，联动 4.2、8.6 | 角色锁范围不清，缺档自动解锁，版本错配仍提示放弃 | 锁定整份角色，结算单验局号，缺档保留锁，错版只读。元层同步唯一存档线、升级禁令和首个终止效果 |
| D09 | 8.1–8.2、8.4、8.6、9 | 目录追加后旧包适用范围未定，档案只记 ID | 世界选定目录与在用包，区分冻结版本和实玩版本，见证变更须重验，档案保留首获正文 |
| D10 | 10 | 开局来源未写明多对一归并口径 | 对同一投影键取来源并集，逐开局比分类，同路径比资产 |
| D11 | 8.2、8.4 | 创角资产、兑换与角色间转移边界未定 | 普通新角色空仓零余额，按价单件兑换，除传承外资产独立 |

**L1 审签补充（2026-12-13）**：

| 编号 | 位置 | GPT rc7 | L1 定稿 |
|---|---|---|---|
| L1-a | 6.3 菜单保底 | 每轮只按当前菜单分组 | 按玩家读到的全部内容（每回合渲染文本与菜单）逐步细分分组，组只细分不合并。只看菜单会把"文字已经告诉玩家发生了什么、但菜单相同"的合格剧本误拒，迫使生成器为保底制造不同菜单 |
| L1-b | 8.2 写入顺序 | 局存档缺失时永久保留角色锁 | 保留锁并只读诊断，但允许玩家确认后仅凭 World 按放弃结清，避免外部误删存档后角色永久不可用、世界无法升级 |
