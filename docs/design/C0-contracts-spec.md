# C0 契约规格（contracts/）

> **rc7 修订（2026-12-12，契约 2.0，待 L1 审签）**：元层、分幕与 Phase 0 缺陷修复见 [`C0-rc4-meta-and-acts.md`](C0-rc4-meta-and-acts.md)（文件名沿用 rc4）。与本文冲突时以它为准。历版标注的修订节号仍指该文件。

> 状态：**v1.0-rc3**（已整合两轮独立审核（Claude 31 条、Gemini 13 条；审核原文已删除，可从 git 历史查阅）；第 17 节为生产与消费对照表；rc3 为 T-C0 实现反馈的裁定，见第 18 节）
> 依据：`docs/design/L1-scenario-compiler.md` v0.4。C0 对设计文档的修订汇总在第 16 节。
> 地位：`contracts/` 包的唯一实现依据。本文与设计文档冲突时以本文为准；本文没写到的，以设计文档为准。**本文只能由 L1 修改。**

**分两部分**：
- **C0-core**（第 1–13 节、第 15 节）：Phase 0 所需，随 v1.0.0 冻结。
- **C0-pipeline**（第 14 节）：**草案**。Phase 1 开工前由 L1 复审后再冻结，不属于 v1.0.0 的冻结范围。

---

## 1. 通用约定 〔rc5：版本、整数域与集合序列化见第 0、1.1 节〕

| 项 | 约定 |
|---|---|
| I/O 模型 | 剧本、产物、报告、配置等所有需要读写文件的模型：Pydantic v2，`model_config = ConfigDict(frozen=True, extra="forbid")` |
| 运行期模型 | `State` 等搜索热路径上的结构**不用 Pydantic**，用 `@dataclass(frozen=True, slots=True)`（第 9 节） |
| 联合类型 | 判别联合：条件按 `op` 区分，效果按 `type`，原型数据按 `archetype`。事件是带 `kind` 字段的单一模型（第 8.6 节），由 V2 `E_EVENT_DEF` 约束 |
| 默认值 | 类型为 `X \| None` 的字段默认 `None`；`cost_tags`、`disposition_tags`、`tags`、`aliases`、`cross_events` 默认空列表。序列化时默认值照常写出（`exclude_defaults=False`），所以默认值不影响哈希 |
| 列表语义 | 凡是"按顺序"的列表（效果、变体、事件、变量定义），顺序本身就是语义，不得重排 |
| 文本字段 | UTF-8；除换行符 `\n` 外，不含任何 C0 / C1 控制字符 |
| 整数 | 一律非负，除非另行注明 |
| JSON Schema | `contracts/schema_export.py` 导出 `Scenario`、`Report`、配置模型的 JSON Schema |
| 规范化序列化 | `model_dump(mode="json", by_alias=True, exclude_none=False, exclude_defaults=False)`，再做 RFC 8785（JCS）规范化，然后算 SHA-256 |
| JSON 中的映射 | 不使用以非字符串为键的 dict；需要整数键时改用有序列表 |
| 版本 | `CONTRACTS_VERSION = "1.0.0"`。剧本的 `meta.schema_version` 必须等于 `"1.0"`，即主版本号.次版本号（`E_SCHEMA_VERSION`） |

### 1.1 校验分层（写死） 〔rc5：新码层级与 V2 首错顺序见第 6.6 节；LOAD 新增版本锁与重放检查〕

| 层 | 实现位置 | 内容 | 报错方式 |
|---|---|---|---|
| **V1 字段级** | Pydantic 字段类型、正则、长度约束、`field_validator` | 类型；ID 正则；列表长度下限；枚举；VariantList 的 default 规则；`Check.outcomes_allowed` 的规则；`meta.schema_version`；文本字符；narration_seed 非空 | 抛 `PydanticCustomError(code, message)`，其 `type` 就是错误码 |
| **V2 单模型级** | 只依赖本模型自身字段的 `model_validator` | 第 12.1 节中标为 V2 的规则 | 同上 |
| **V3 全剧本静态** | **M2 实现** `static_checks(sc) -> list[Issue]`；**不得写进 Pydantic** | 需要整份剧本作上下文、但不需要搜索状态的规则 | 一次收集全部问题，不遇错即停 |
| **V4 可达性** | M2（及原型插件） | 需要状态搜索的规则、性质与指标 | 同上 |

- M2 负责把 Pydantic 的 `ValidationError` 逐条转换为 `Issue`。错误码用 C0 提供的 `issue_code_for(error_type) -> str`（`issues.py`）求得：`type` 在 `ALL_CODES` 中则原样返回，否则（Pydantic 内建错误，如 `missing`、`extra_forbidden`）返回 `E_SCHEMA`。
- **嵌套模型的报错顺序**：Pydantic 先校验子模型再校验父模型，所以子模型的 V2 错误先于父模型报出。这是规定行为，不另作调整。
- 第 12.1 节为每个错误码标注了所属层。
- 另有 **LOAD 加载层**：加载 `FrozenScenario` 时校验哈希（`E_HASH_MISMATCH`），不属于 V1–V4。
- 同一对象同时违反多条 V2 规则时，按第 12.1 节 V2 表中的先后顺序只报第一条。

### 1.2 包结构 〔rc5：新增 `contracts/meta.py`、`contracts/migrations/`、发行包与存档模型〕

```
contracts/
├── __init__.py
├── constants.py         # 第 2 节
├── ids.py               # 第 3 节
├── enums.py             # 第 4 节
├── conditions.py        # 第 5 节（含静态辅助函数实现）
├── effects.py           # 第 6 节
├── text.py              # 第 7 节（含 text_slot_id 规则）
├── truth.py             # 第 8.1 节
├── qualities.py         # 第 8.2 节
├── scenario.py          # 第 8.3–8.8 节
├── hashing.py           # stable_hash（第 1.2 节）
├── freeze.py            # 第 8.8 节（规范化哈希、冻结与加载，C0 实现）
├── archetypes/
│   ├── __init__.py      # ArchetypePlugin Protocol（第 8.10 节）
│   └── investigation.py # 第 8.9 节（含 derivable 实现）
├── state.py             # 第 9 节（State、ScenarioIndex、build_index、位掩码辅助函数、logical_key 等实现）
├── oracle.py            # 第 10 节
├── interpreter_api.py   # 第 11 节（只有 Protocol、签名与异常）
├── analysis.py          # 第 11.4 节（只有模型与签名）
├── issues.py            # 第 12 节（错误码常量集中定义）
├── config.py            # 第 13 节
├── simulation.py        # 第 13.5 节（只有 Policy Protocol、模型与签名）
├── pipeline.py          # 第 14 节（草案）
├── patch.py             # 第 14.7 节（草案）
└── schema_export.py
```

**C0 中有实现的纯函数**（其余文件只有模型、Protocol 与签名）：
- `conditions.py` 的静态辅助函数
- `text.py` 的 `text_slot_id` 生成函数
- `state.py` 的 `build_index`、`ScenarioIndex`、位掩码辅助函数、`logical_key`、`logical_key_bytes`、`completed_ticks`、`cur_act`
- `archetypes/investigation.py` 的 `derivable`、`key_knowledge`
- `hashing.py` 的 `stable_hash(*parts: str | int) -> int`：SHA-256 的前 8 字节按大端解释为整数；输入是各参数转为字符串后用 `|` 连接得到的 UTF-8 字节串。全项目凡写 `H(...)` 处都指这个函数

---

## 2. 常量（`constants.py`） 〔rc4：见第 2 节〕

| 名称 | 值 | 含义 |
|---|---|---|
| `CONTRACTS_VERSION` | `"1.0.0"` | 契约版本 |
| `EPSILON` | `0.05` | 数值层每个声明分支的最小概率 |
| `MAX_TIER_STEP` | `1` | 单次代价或态度结算最多变化的档数 |
| `MAX_CASCADE_DEPTH` | `3` | 事件级联深度上限 |
| `DOOM_TURN_LIMIT` | `3` | 结构型注定后，未标征兆时允许的最大耗时回合数 |
| `MAX_TIERS` | `5` | cost / disposition 的档位数上限 |
| `ID_MAX_LEN` | `64` | ID 最大长度 |

---

## 3. ID 规范（`ids.py`） 〔rc4：见第 2.2 节〕

**格式**：`<前缀>_<slug>`，其中 slug 匹配 `[a-z0-9]+(_[a-z0-9]+)*`，总长 ≤ `ID_MAX_LEN`。
**场景局部 ID**：`<前缀>_<场景slug>__<slug>`，以双下划线分隔，例如 `KN_ward3__bloodstain`。
- 全局 ID 不得包含 `__`。
- 局部 ID 的场景 slug 必须对应一个存在的场景（V3）。

| 前缀 | 种类 | 可否为局部 |
|---|---|---|
| `EN` | 实体 | 否 |
| `TM` | 时间点 | 否 |
| `FC` | 事实 | 否 |
| `LW` | 法则 | 否 |
| `TW` | 反转 | 否 |
| `KN` | 知识 | 是 |
| `PG` | 进度 | 是 |
| `IT` | 物品 | 否 |
| `FL` | 标记 | 是 |
| `DP` | 态度 | 否 |
| `CS` | 代价 | 否 |
| `AT` | 幕 | 否 |
| `SC` | 场景 | 否 |
| `AC` | 行为 | **必须是局部** |
| `EV` | 事件 | 是 |
| `ED` | 结局 | 否 |
| `OV` | 叠加段落 | 是 |
| `CN` | 结论 | 否 |
| `CP` | 抉择点 | 否 |
| `RQ` | 检定标签 | 否（取自全局标签表） |

- 每种 ID 定义为带正则约束的 `Annotated[str, ...]` 类型，例如 `KnowledgeId`、`SceneId`。
- 全部 ID 在剧本内唯一（V3，`E_ID_DUP`）。
- 行为 ID 的场景 slug 必须等于其所属场景的 slug（V3，`E_LOCAL_SCOPE`）。

---

## 4. 枚举（`enums.py`） 〔rc4：见第 2.3 节〕

| 枚举 | 取值 |
|---|---|
| `RiskLevel` | `low` / `mid` / `high` / `extreme` |
| `Intensity` | `light` / `mid` / `heavy` |
| `Direction` | `up` / `down` |
| `Outcome` | `success` / `failure` / `partial`（**规范顺序**即此顺序） |
| `EndingType` | `true_end` / `survive` / `fail` / `hidden` |
| `SceneKind` | `normal` / `interrupt` |
| `EventKind` | `conditional` / `tick` / `tier_cross` |
| `TriggerMode` | `once` / `on_edge` |
| `Repeat` | `once` / `repeatable` |
| `ActionTag` | `investigate` / `move` / `social` / `trade` / `risk` / `wait` |
| `ScaleTier` | `small` / `medium` / `large` |
| `Archetype` | `investigation`（Phase 3 再加入 `rule_horror`） |
| `ToneBeat` | `setup` / `unease` / `reveal` / `collapse` / `aftermath` |
| `CmpOp` | `eq` / `ne` / `lt` / `le` / `gt` / `ge` |
| `Severity` | `error` / `warning` |

- **非失败结局** = 类型为 `true_end`、`survive`、`hidden` 的结局。
- `ActionTag` 仅供生成与统计时分类使用，**不承载语义**。纯展示行为、抉择点候选这两种身份一律由定义推出（`is_display`，以及原型数据中的抉择点），不用标签表示。

---

## 5. 条件 AST（`conditions.py`）

### 5.1 节点类型 〔rc5：`clock_cmp` 读当前幕；不得读取三个显示字段，见第 4.1 节〕

| `op` | 字段 | 求值语义 |
|---|---|---|
| `true` | — | 恒真 |
| `all` | `args: list[Condition]`（≥1） | 全部为真 |
| `any` | `args: list[Condition]`（≥1） | 至少一个为真 |
| `not` | `arg: Condition` | 取反 |
| `has` | `k: KnowledgeId` | `k ∈ knowledge` |
| `progress_cmp` | `var: ProgressId`, `cmp: CmpOp`, `value: int` | `progress[var] <cmp> value` |
| `item_cmp` | `var: ItemId`, `cmp`, `value: int` | `items[var] <cmp> value` |
| `tier_cmp` | `var: CostId \| DispositionId`, `cmp`, `value: int` | `tiers[var] <cmp> value`（档位下标） |
| `flag` | `var: FlagId`, `value: bool` | `flags[var] == value` |
| `clock_cmp` | `cmp`, `value: int` | `completed_ticks(state) <cmp> value` |
| `at_scene` | `scene: SceneId` | `scene == scene` |

- 求值是全函数：引用的变量必定存在（由 V3 保证），永不抛异常。
- 条件中没有引用 `used`、`fired`、`visited`、`step` 的节点。

### 5.2 知识极性 〔rc5：引用受幕作用域约束，见第 3.6 节〕

**定义**：`has(K)` 节点的极性，等于从根到它的路径上 `not` 个数的奇偶：偶数为正，奇数为负。

**规则**（V3，`E_POLARITY`）：
- 负极性 `has` **允许**出现在：
  - 纯展示行为的 `visible_when`；
  - 任何 `TextVariant.when`；
  - 任何 `SceneOverlay.when`。
- 其余条件位置（非展示行为的 `visible_when` / `enabled_when`、事件的 `when`）中，`has` 必须为正极性。

**理由**：极性规则只为状态转移服务，文本不参与转移。

### 5.3 静态辅助函数（C0 实现）

- `referenced_ids(cond) -> frozenset[str]`
- `knowledge_polarity(cond) -> list[tuple[KnowledgeId, bool]]`：每个 `has` 节点及其是否为正极性。
- `structurally_equal(a, b) -> bool`：两个条件按规范化 JSON 判等。

---

## 6. 效果原语（`effects.py`） 〔rc4：见第 3.5 节〕

| `type` | 字段 | 语义 | 运行时故障（`ScenarioFault`） |
|---|---|---|---|
| `set_progress` | `var`, `value: int` | 设为 value | 越出 [min, max] → `F_PROGRESS_RANGE` |
| `add_progress` | `var`, `delta: int`（可为负） | 加 delta | 结果越界 → `F_PROGRESS_RANGE` |
| `grant_knowledge` | `k` | 加入 knowledge；已持有时无变化 | — |
| `give_item` | `var`, `count: int ≥ 1` | 加 count | 超过上限 → `F_ITEM_RANGE` |
| `take_item` | `var`, `count: int ≥ 1` | 减 count | 不足 → `F_ITEM_RANGE` |
| `set_flag` | `var`, `value: bool` | 设为 value | 不可逆 flag 由 true 设为 false → `F_FLAG_IRREVERSIBLE` |
| `move_to` | `scene: SceneId` | 切换场景；若当前在打断场景中，同时清空 `return_scene` | 目标是打断场景 → `F_MOVE_TO_INTERRUPT`；目标幕的 order < `cur_act(s)` 的 order → `F_ACT_BACKWARD` |
| `enter_interrupt` | `scene: SceneId` | `return_scene ← 当前场景`；切换到目标场景 | 目标不是打断场景 → `F_NOT_INTERRUPT`；已在打断场景中 → `F_NESTED_INTERRUPT` |
| `exit_interrupt` | — | 切换到 `return_scene` 并将其清空 | 不在打断场景中 → `F_NOT_IN_INTERRUPT` |
| `end_scenario` | `ending: EndingId` | `ended ← ending`，**立即终止本步** | — |

**当前幕**：`cur_act(s)` = `s.scene` 所在的幕；若 `s.return_scene ≠ None`，则取 `s.return_scene` 所在的幕。打断场景自身的 `act` 字段**只用于预算归属**，不参与幕的判定。

**原则**：
- 故障表示剧本有缺陷。M2 在穷举中遇到任何可达故障都报为 `E_FAULT_REACHABLE`，附上路径与故障码。
- 运行时（M11）遇到故障时中止游戏并打印诊断。

**通道约束**（cost / disposition 没有对应的效果原语，因此在类型层面就无法直接修改）：
- 局部变量只能被其所属场景的行为、局部事件、场景文本（`SceneText`）和该场景的叠加段落修改或引用（V3，`E_LOCAL_SCOPE`）。
  - 例外：`Conclusion.support_sets` 可以引用任何场景的局部知识，因为结论只在编译期分析中使用。
- `end_scenario` 必须是所在 effects 列表的最后一项（V2，`E_EFFECT_AFTER_END`）。

**同一步内的嵌套打断**：同一步中先后两次执行 `enter_interrupt`（例如行为进入打断后，格事件又进入打断），按 `F_NESTED_INTERRUPT` 报故障。
- 错误信息必须给出修复指引："把后一个打断改为在打断结束后由条件事件触发，或合并两个打断。"

---

## 7. 文本模型（`text.py`） 〔rc4：见第 7 节〕

```
TextVariant   { when: Condition | None, text: str }     # when 为 None 表示 default
VariantList   = list[TextVariant]                       # ≥1 项；恰好 1 个 default，且为最后一项（V1，E_VARIANT_DEFAULT）
SceneText     { first_visit: VariantList, revisit: VariantList }
SceneOverlay  { id: OverlayId, scene: SceneId, when: Condition, order: int, text: str }
TextRef       { slot: str, variant_index: int }
```

**文本位 ID**（`text_slot_id`，C0 实现，写死）：

| 文本位 | slot |
|---|---|
| 选项文字 | `<action_id>/label` |
| 行为结果文本 | `<action_id>/outcome/<outcome>/text` |
| 事件文本 | `<event_id>/text` |
| 场景首访文本 | `<scene_id>/first_visit` |
| 场景重访文本 | `<scene_id>/revisit` |
| 叠加段落 | `<overlay_id>`（`variant_index` 恒为 0） |
| 结局文本 | `<ending_id>/text` |

**选择规则**：
- `select_variant(sc, s, variants) -> int`：返回第一个 `when` 成立的项的下标；都不成立时返回 default 的下标。
- `active_overlays(sc, s) -> list[OverlayId]`：`scene == s.scene` 且 `when` 成立的全部叠加段落，按 `order` 升序；`order` 相同时按 id 字典序。

**`when` 的求值时点**：

| 文本位 | 求值时点 |
|---|---|
| 场景文本、叠加段落、选项文字 | 显示时的状态 |
| 行为结果文本 | 本步**执行效果之前**的状态（第 11.1 节第 3 步之后、第 4 步之前） |
| 事件文本 | 该事件**执行之前**的状态 |
| 结局文本 | 结局状态 |

---

## 8. 剧本模型

### 8.1 真相圣经（`truth.py`，运行时不读取）

```
Entity     { id: EntityId, name: str, aliases: list[str], anchors: list[str] (1–3) }
TimePoint  { id: TimePointId, label: str }
Timeline   { points: list[TimePoint], before: list[tuple[TimePointId, TimePointId]] }
Fact       { id: FactId, entity: EntityId, attr: str, value: str, time: TimePointId | None,
             statement: str, spoiler_terms: list[str] }
Law        { id: LawId, statement: str, cost: str, exploit_hint: str }
Twist      { id: TwistId, statement: str, reinterprets: list[FactId] (≥1) }
Truth      { entities, timeline, facts, laws, agenda: str, twists }
```

**约束**：
- `attr` 匹配 `[a-z][a-z0-9_]*`（V1）。
- `before` 构成的图无环（V3，`E_TIMELINE_CYCLE`）。
- 同一 `(entity, attr, time)` 只允许一个 `value`（V3，`E_FACT_CONFLICT`）。
- 所有引用都存在（V3，`E_REF_MISSING`）。

### 8.2 状态变量（`qualities.py`） 〔rc4：见第 3.1–3.2 节〕

```
KnowledgeDef  { id, fact_refs: list[FactId] (≥1), note: str }
ProgressDef   { id, min: int = 0, max: int, initial: int, note }        # min ≤ initial ≤ max（V2，E_RANGE_DEF）
ItemDef       { id, name: str, max: int ≥ 1, initial: int, note }       # 0 ≤ initial ≤ max（V2，E_RANGE_DEF）
FlagDef       { id, reversible: bool, initial: bool = False, note }     # 不可逆 flag 的 initial 必须为 False（V2，E_RANGE_DEF）
TierDef       { index: int, name: str }
TierCrossDef  { tier: int, direction: Direction, event: EventId }
TieredDef     { id, kind: "cost" | "disposition", tiers: list[TierDef] (2..MAX_TIERS),
                initial: int, cross_events: list[TierCrossDef], note }
              # V2，E_TIER_DEF：
              #   tiers.index = 0..n-1 连续；0 ≤ initial < n；cross_events.tier ∈ [0, n-1]；
              #   kind == cost ⇔ id 前缀为 CS；kind == disposition ⇔ id 前缀为 DP；
              #   cross_events 中 (tier, direction) 不重复；不得出现不可能发生的 (0, up) 与 (n-1, down)
Qualities     { knowledge, progress, items, flags, tiered }
```

**约束**：
- 每个 `kind == tier_cross` 的事件**恰好**被一个 `TierCrossDef` 引用；`TierCrossDef.event` 必须是 tier_cross 事件（V3，`E_TIER_EVENT_REF`）。

**跨档语义**：
- 升档时，对每个满足 `old < T ≤ new` 的 T，触发 `(T, up)` 对应的事件。
- 降档时，对每个满足 `new ≤ T < old` 的 T，触发 `(T, down)` 对应的事件。
- 被截断的变化量不产生跨档。
- 一次跨越多个档位时依次触发：升档由低到高，降档由高到低。

### 8.3 时间与时钟（`scenario.py`） 〔rc4：见第 3.3 节〕

```
TimeModel   { ticks: int ≥ 1, steps_per_tick: int ≥ 1 }      # total_steps = ticks × steps_per_tick
TickEntry   { tick: int, events: list[EventId] }
ClockDef    { ticks: list[TickEntry] }                       # 按 tick 升序，恰好覆盖 1..ticks
```

**约束**：

| 规则 | 层 | 错误码 |
|---|---|---|
| `ClockDef.ticks` 的 tick 值恰好为 1..ticks 且升序；每个 tick 事件恰好出现一次；格中列出的事件都是 tick 事件 | V3 | `E_CLOCK_KEYS` |
| 最后一格中至少一个事件的 effects 含 `end_scenario`，且所指结局 **type 必须为 `fail`** | V3 | `E_CLOCK_END_UNBOUND` |
| `ticks ≥ 2` 时，倒数第二格与最后一格**各自**至少有一个事件 `is_doom_omen == True`；`ticks == 1` 时，该格至少一个 | V3 | `E_TIMEOUT_OMEN_MISSING` |

### 8.4 行为（`scenario.py`） 〔rc5：结果块询问上限与换幕限制见第 3.5、6.1 节〕

```
Check           { tag: RequirementTagId, risk: RiskLevel, outcomes_allowed: list[Outcome] }
                # 含 success；无重复；按规范顺序 success, failure, partial 排列（V1，E_CHECK_DEF）
CostTag         { var: CostId, intensity: Intensity }
DispositionTag  { var: DispositionId, direction: Direction, intensity: Intensity }
OutcomeBlock    { effects: list[Effect], cost_tags: list[CostTag],
                  disposition_tags: list[DispositionTag], is_doom_omen: bool = False,
                  narration_seed: str, text: VariantList }
Action          { id: ActionId, label: VariantList, visible_when: Condition,
                  enabled_when: Condition | None, repeat: Repeat, check: Check | None,
                  time_cost: int, outcomes: list[tuple[Outcome, OutcomeBlock]], tags: list[ActionTag] }
                # outcomes 按规范顺序排列
```

**`is_display(action)`**（C0 定义）：`check is None`；只有 success 一个结果，且其 effects、cost_tags、disposition_tags 均为空；`time_cost == 0`；`repeat == repeatable`。

**约束**：

| 规则 | 层 | 错误码 |
|---|---|---|
| `outcomes` 的结果集合 = `check.outcomes_allowed`；无检定时 = `{success}`；按规范顺序排列 | V2 | `E_OUTCOME_KEYS` |
| `time_cost == 0` ⇔ `is_display(action)` | V2 | `E_DISPLAY_DEF` |
| 每个结果的 `narration_seed` 非空 | V1 | `E_SEED_EMPTY` |

（"可重复的非展示行为必须耗时"已由 `E_DISPLAY_DEF` 蕴含，不再单设错误码。）

### 8.5 场景 〔rc4：见第 3.5–3.6 节〕

```
Scene  { id: SceneId, kind: SceneKind, act: ActId, text: SceneText, actions: list[Action] }
```

**恒可用行为**：`visible_when` 为 `{op: true}`、`enabled_when is None`、`repeat == repeatable`、`time_cost ≥ 1`，且所有结果的 effects 中都不含 `enter_interrupt`。

| 规则 | 层 | 错误码 |
|---|---|---|
| `kind == normal`：至少一个恒可用行为 | V3 | `E_NO_ALWAYS_ACTION` |
| `kind == interrupt`：至少一个恒可用行为，且其每个结果 effects 的最后一项是 `exit_interrupt` | V3 | `E_INTERRUPT_NO_EXIT` |
| 打断场景中每个行为的每个结果，effects 的最后一项是 `exit_interrupt`、`move_to` 或 `end_scenario` | V3 | `E_INTERRUPT_EXIT` |
| 打断场景中的行为不得含 `enter_interrupt` | V3 | `E_NESTED_INTERRUPT` |

- 菜单顺序 = `actions` 的声明顺序。

### 8.6 事件 〔rc4：见第 3.1、4.2 节〕

```
Event  { id: EventId, kind: EventKind, when: Condition | None, trigger_mode: TriggerMode | None,
         effects: list[Effect], cost_tags: list[CostTag], disposition_tags: list[DispositionTag],
         is_doom_omen: bool = False, narration_seed: str, text: VariantList }
```

**约束**：

| 规则 | 层 | 错误码 |
|---|---|---|
| `kind == conditional` ⇔ `when` 与 `trigger_mode` 均非 None | V2 | `E_EVENT_DEF` |
| 局部事件的 `kind` 必须为 `conditional`；其 `when` 必须是 `all`，且直接子项中含 `at_scene(本场景)` | V3 | `E_LOCAL_EVENT_SCOPE` |
| `narration_seed` 非空 | V1 | `E_SEED_EMPTY` |
| 不存在这样的 conditional 事件：它的 `when` 在初始状态下就成立 | V3 | `E_EVENT_AT_INIT` |

**触发语义**：
- **tick / tier_cross 事件**：每到达一个格、每发生一次对应的跨档，就产生一次触发请求。同一事件同一步内至多执行一次，重复的请求丢弃。这两类事件不记入 `fired`。
- **once 条件事件**：执行时记入 `fired`，此后不再触发。
- **on_edge 条件事件**：条件由假变真时触发，可以多次触发。

开场叙事一律写进起始场景的 `first_visit` 文本，因此有 `E_EVENT_AT_INIT` 这条规则。

### 8.7 幕、结构与结局 〔rc4：见第 3.4–3.6 节〕

```
Act        { id: ActId, order: int, interface_vars: list[str] }
Structure  { start_scene: SceneId, acts: list[Act],
             progress_spines: list[ProgressId], archetype_data: ArchetypeData }
Ending     { id: EndingId, type: EndingType, text: VariantList }
```

**约束**（V3，`E_STRUCTURE`）：
- `start_scene` 是 normal 场景，且属于 order 最小的幕。
- `acts.order` = 0..n-1 连续。
- 至少一个 `true_end`、至少一个 `fail`、至少一个 `survive` 结局。

### 8.8 剧本顶层与冻结封装 〔rc4：见第 3.7、0 节〕

```
Meta       { id: str, title: str, schema_version: str, seed: int, archetype: Archetype,
             genre_shell: str, scale: ScaleTier, style_profile: str }
Scenario   { meta, truth, qualities, time: TimeModel, clock: ClockDef, structure,
             scenes: list[Scene], events: list[Event], endings: list[Ending],
             overlays: list[SceneOverlay] }
Provenance { layer_hashes: list[tuple[str, str]], prompt_versions: list[tuple[str, str]],
             model_ids: list[tuple[str, str]], created_at: str }
FrozenScenario { scenario: Scenario, sha256: str, provenance: Provenance }
```

- `sha256` = SHA-256(JCS(按第 1 节的选项序列化后的 scenario))。
- 加载冻结剧本时校验哈希（`E_HASH_MISMATCH`）。
- C0 实现以下函数（`freeze.py`）：
  - `canonical_bytes(sc) -> bytes`、`scenario_sha256(sc) -> str`
  - `freeze(sc, provenance) -> FrozenScenario`
  - `load_frozen(json_text: str) -> FrozenScenario`：哈希不符抛 `ScenarioLoadError(code=E_HASH_MISMATCH)`

### 8.9 调查原型数据（`archetypes/investigation.py`） 〔rc4：见第 1（C1）、3.6 节〕

```
Conclusion      { id: ConclusionId, statement: str, fact_refs: list[FactId] (≥1),
                  support_sets: list[list[KnowledgeId | ConclusionId]] (≥1 组，每组 ≥1 项) }
ChoiceCandidate { action: ActionId, value: str, is_correct: bool }
ChoicePoint     { id: ChoicePointId, scene: SceneId, stage: "mid" | "final",
                  infer_from: list[ConclusionId] (≥1), candidates: list[ChoiceCandidate],
                  consume_flag: FlagId }
InvestigationData { archetype: "investigation", conclusions, choice_points }
ArchetypeData   = InvestigationData
```

**C0 实现的纯函数**：
- `derivable(data, knowledge: frozenset[KnowledgeId]) -> frozenset[ConclusionId]`：最小不动点。从空集开始，反复扫描全部结论；某结论的某个 support_set 中每一项都满足"是知识且在 knowledge 中，或是结论且已在当前集合中"，就把该结论加入。直到不再新增为止。
- `key_knowledge(sc) -> frozenset[KnowledgeId]`：见下文"关键知识"。

**结论 DAG 无环**（V3，`E_CONCLUSION_CYCLE`）。

**关键知识（写死）** = 以下两部分的并集：
1. 对每个抉择点、其 `infer_from` 中的每个结论：递归展开该结论的全部 support_set 后出现的所有知识。
2. 行为的 `visible_when` 或 `enabled_when` 中正极性 `has(K)` 的 K，前提是该行为的某个结果满足以下任一条件：
   - effects 含修改 `structure.progress_spines` 中某变量的 `set_progress` / `add_progress`；
   - effects 含 `move_to`。

**途径与冗余度（写死）**：
- **途径** p 由一个来源 `src` 确定：一个行为（它的全部结果合起来算一条途径）或一个事件，其 effects 含 `grant_knowledge(K)`。途径有三个属性：
  - `scene`：行为所属的场景；局部事件取其 `at_scene` 所指场景；全局事件取 ⊤，⊤ 与任何场景都视为相同。
  - `gates`：行为取 `visible_when ∪ enabled_when` 中，`has`、`flag`、`progress_cmp`、`item_cmp` 引用的变量 ID；事件取其 `when` 中的同类变量 ID。
- **有效途径**：存在一条可达转移，转移前 K 不在 knowledge 中，并且该转移执行了这条途径的 `grant_knowledge(K)`。由 V4 判定。
- **独立**：`indep(p, q) ⇔ p.src ≠ q.src ∧ (p.scene ≠ q.scene ∨ p.gates ∩ q.gates = ∅)`。
- **冗余度达标**：存在一个大小 ≥ 阈值、两两独立的有效途径子集。阈值 ≤3，枚举三元组即可。
- **阈值**（取自规模档配置）：
  - 终局抉择点依赖的关键知识：≥ `redundancy_final`（`E_REDUNDANCY_FINAL`）；
  - 其余关键知识：≥ `redundancy_key`（`E_REDUNDANCY`）。
- 冗余度的强度是否合适（例如是否改为在结论层面计算冗余），待 Phase 0 用手写剧本实测后由 L1 定。

**抉择点硬规则**：

| 规则 | 层 | 错误码 |
|---|---|---|
| 候选 ≥3 个，恰好 1 个正确，候选行为互不重复 | V3 | `E_CP_CANDIDATES` |
| 所有候选行为都属于 `scene`；它们的 `visible_when`、`enabled_when`、`repeat`、`time_cost`、`check` 结构完全相同；`visible_when` 是 `all`，其直接子项中含 `flag(consume_flag) == false` | V3 | `E_CP_UNIFORM` |
| `consume_flag` 不可逆，并且在全部抉择点之间唯一；每个候选行为的每个结果都含 `set_flag(consume_flag, true)` 或 `end_scenario` | V3 | `E_CP_CONSUME` |
| 一个行为至多属于一个抉择点 | V3 | `E_CP_SHARED` |
| 候选行为的条件中，不得引用 `infer_from` 递归展开后的任何知识（记为 Kcp，含摘要时依赖、读取与授予三处均按 rc7 第 3.8 节展开）；并且，候选条件中引用的每个 flag / progress / item 变量，凡是有效果写入它的行为或事件（**本抉择点的候选行为自身除外**），都不得授予 Kcp 中的知识（防止"看得到候选就一定知道答案的一部分"这种变相门控） | V3 | `E_CP_GATED` |
| 存在可达状态 s：玩家在 `cp.scene`；cp 的候选在 s 中可见且可选；并且 `infer_from ⊆ derivable(knowledge_set(s))`。用 `Analysis.states`、`menus` 计算 | V4 | `E_CP_UNINFERABLE` |
| 抉择点数量 ≥ `min_choice_points`；至少 1 个 mid、至少 1 个 final | V3 | `E_CP_COUNT` |
| `stage == mid`：存在某个可达状态 s（cp 的候选在 s 中可见且可选）和两个候选 a、b，使得 a 在 s 下全部后继出发可达的场景集合之并（或会执行的事件集合之并），与 b 的对应并集不同。场景集合 = 各分支 `reach_scenes[target]` 之并；事件集合 = 各分支 `Edge.events_fired` 与 `reach_events[target]` 之并 | V4 | `E_CP_MID_NO_EFFECT` |
| 调查型 final 的正确候选与真结局路径、中档 mid 的跨幕后果 | V4 | rc7 第 6.5 节 |

**候选顺序**：G5.5 合并时，按 `stable_hash(meta.seed, cp.id)` 作为种子，确定性地打乱候选行为在 `actions` 中的相对位置，避免"正确项总在第一个"。

### 8.10 原型插件接口（`archetypes/__init__.py`） 〔rc5：插件按 R0 读图、经 `Analysis` 只读接口访问，见第 6.2、6.4 节〕

```
class ArchetypePlugin(Protocol):
    archetype: Archetype
    def static_checks(self, sc: Scenario) -> list[Issue]: ...                        # V3
    def graph_checks(self, sc: Scenario, idx: ScenarioIndex,
                     analysis: Analysis) -> list[Issue]: ...                         # V4
    def informed_choice(self, sc: Scenario, idx: ScenarioIndex, s: State,
                        candidates: list[ActionId]) -> ActionId | None: ...
        # 知情型策略的抉择逻辑：可推出时返回正确候选，否则返回 None（由策略自行盲猜）
```

- **阈值来源**：插件以构造参数接收 `ScaleConfig`，并暴露只读属性 `scale`。`validate` 检查 `plugin.scale == scale`，不一致时抛 `ValueError`。
- **Phase 0**：由 M2 子会话按此 Protocol 实现调查插件，放在 M2 的目录下。
- **Phase 1**：整体迁移给 M6。
- M2 与 M3 都只能通过插件和 `derivable` 访问"可推出"判定，不得各自另写一套。

---

## 9. 状态（`state.py`）

### 9.1 索引与状态结构 〔rc4：见第 4.1 节〕

```
ScenarioIndex     # 由 Scenario 构造，C0 实现
  knowledge_ids: tuple[KnowledgeId, ...]     # 按 qualities 声明顺序（全局在前，局部在后，见 14.6）
  progress_ids, item_ids, flag_ids, tiered_ids: tuple[str, ...]
  once_action_ids: tuple[ActionId, ...]
  once_event_ids: tuple[EventId, ...]        # once 条件事件
  edge_event_ids: tuple[EventId, ...]        # on_edge 条件事件
  pos(id) -> int                             # ID → 在对应元组中的下标

@dataclass(frozen=True, slots=True)
class State:
    # —— 逻辑状态 ——
    scene: SceneId
    return_scene: SceneId | None
    step: int
    knowledge: int                   # 位掩码，第 i 位 ⇔ index.knowledge_ids[i] 已持有
    progress: tuple[int, ...]        # 按 index.progress_ids
    items: tuple[int, ...]
    flags: tuple[bool, ...]
    tiers: tuple[int, ...]
    used: int                        # 位掩码，按 index.once_action_ids
    fired: int                       # 位掩码，按 index.once_event_ids
    edge_prev: tuple[bool, ...]      # 按 index.edge_event_ids
    ended: EndingId | None
    # —— 显示状态 ——
    visited: int                     # 位掩码，按 index.scene_ids
```

`ScenarioIndex` 另含 `scene_ids: tuple[SceneId, ...]`（按 `scenes` 声明顺序）。

**位掩码辅助函数**（C0 实现，任何模块不得自行做位运算解读）：
- `has_knowledge(idx, s, k) -> bool`、`knowledge_set(idx, s) -> frozenset[KnowledgeId]`、`knowledge_mask(idx, ks) -> int`
- `is_used(idx, s, a)`、`is_fired(idx, s, e)`、`is_visited(idx, s, sc)`
- `get_progress(idx, s, var)`、`get_item`、`get_flag`、`get_tier`

**状态身份**：
- **`logical_key(s) -> LogicalKey`**：全部逻辑状态字段按上面的声明顺序组成的元组（掩码直接取整数）。`LogicalKey = tuple`，可哈希，作为 M2 的状态身份。
- **`logical_key_bytes(idx, s) -> bytes`**：用于持久化与跨语言比对。把掩码展开为排序后的 ID 列表，再做规范化 JSON 编码。
- `visited` 不进逻辑状态。
- M1 在单步内部可以使用可变的工作副本，只在返回时构造冻结的 `State`。

### 9.2 初始状态 〔rc4：见第 4.3 节〕

`initial_state(sc)`：
- `scene = start_scene`，`return_scene = None`，`step = 0`。
- 各变量取 `initial`；knowledge、used、fired 都为空。
- `edge_prev[e] = 在初始状态上求值 e.when 的结果`。由 `E_EVENT_AT_INIT` 可知，它一定为 false。
- `ended = None`，`visited = {start_scene}`。
- 初始化时不执行事件处理。

**引理**（M1 必须有单元测试覆盖）：在满足 `E_EVENT_AT_INIT` 的剧本中，纯展示行为的后继状态与原状态的 `logical_key` 相同。

### 9.3 派生量 〔rc4：见第 4.1 节〕

均定义在 `state.py`，由 C0 实现：
- `completed_ticks(idx, s) = min(s.step // steps_per_tick, ticks)`（`ScenarioIndex` 保存 `ticks` 与 `steps_per_tick`）
- `is_terminal(s) = s.ended is not None`
- `cur_act(idx, s)`：见第 6 节（`ScenarioIndex` 保存场景到幕的映射）。

---

## 10. 数值层接口（`oracle.py`） 〔rc4：见第 5 节〕

```
ActorState        { tiers: tuple[int, ...] }        # MVP：按 index.tiered_ids 排列的档位
CheckQuery        { tag, risk, allowed: tuple[Outcome, ...], actor: ActorState, source: ActionId }
                  # allowed 按规范顺序 success, failure, partial
CostQuery         { var: CostId, intensity, actor, source: str }
DispositionQuery  { var: DispositionId, direction, intensity, actor, source: str }
                  # source：产生这次询问的行为或事件 ID

class Oracle(Protocol):
    def check(self, q: CheckQuery) -> Outcome: ...
    def cost(self, q: CostQuery) -> int: ...
    def disposition(self, q: DispositionQuery) -> int: ...

class ExactOracle(Oracle, Protocol):
    def distribution(self, q: CheckQuery | CostQuery | DispositionQuery) -> list[tuple[OracleAnswer, float]]: ...

OracleAnswer = Outcome | int
QueryKey     = str        # "check:<action_id>"、"cost:<var>@<source>"、"disp:<var>@<source>"
ChoiceTrace  = tuple[tuple[QueryKey, OracleAnswer], ...]       # 按询问顺序
```

**契约**：
- `check` 的返回值 ∈ `allowed`；`allowed` 中每个结果在任何 `actor` 下概率 ≥ `EPSILON`。唯一的例外：`|allowed| = 1` 时概率为 1。
- `cost`、`disposition` 的返回值 ∈ {0, …, `MAX_TIER_STEP`}，每个取值概率 ≥ `EPSILON`。
- 实现必须能用种子固定，构造函数接收 `seed: int`。

**契约测试**：
- 对 `ExactOracle.distribution` 精确断言：支撑集合等于声明集合；概率 ≥ ε；总和为 1（误差 1e-9）。
- 另做抽样冒烟测试：样本量 10⁴，容差 0.02（约 4σ），用固定种子 0。
- `distribution` 的列表顺序：检定按规范顺序 success → failure → partial；代价与态度按取值升序。
- oracle 可以假定询问已通过剧本校验（例如 `allowed` 只会是合法形态）；收到非法询问时抛 `ValueError` 即可。

**Δ 的应用**：cost 一律升档；disposition 按 direction 升或降。结果截断在 [0, n−1]。

---

## 11. 解释器接口（`interpreter_api.py`，M1 实现） 〔rc4：见第 1（C5）、4.2、4.4 节〕

```
MenuItem    { action: ActionId, enabled: bool, label: str }
            # 菜单只显示选项文字和是否可选，不显示检定、风险、耗时

StepLog     { action: ActionId, outcome: Outcome, trace: ChoiceTrace,
              tier_crossings: list[tuple[str, int, Direction]],
                  # 第 5 步与事件 tags 产生的全部实际跨档（含没有绑定事件的），按产生顺序
              ticks_crossed: list[int],     # 第 6 步实际处理的格；第 4 步提前结束时为空
              events_fired: list[EventId],
              scene_before: SceneId, scene_after: SceneId,
              entered_new_scene: bool,      # scene_after ≠ scene_before（含进入或离开打断）
              ended: EndingId | None,
              rendered: list[TextRef],      # 按显示顺序：结果文本、各事件文本
              action_changed: bool,
                  # 第 5 步结束时（第 4 步因 end_scenario 提前结束时，取结束时）与步前相比，
                  # knowledge / items / progress / flags / tiers 是否有任一不同
              knowledge_before_action: int,           # 步前 knowledge 掩码
              knowledge_after_action: int,            # 第 5 步结束时（或提前结束时）的 knowledge 掩码
              event_knowledge_before: list[int],      # 与 events_fired 等长：各事件执行前的 knowledge 掩码
              event_knowledge_after: list[int] }      # 与 events_fired 等长：各事件执行后的 knowledge 掩码

StepResult  { state: State, log: StepLog }
Branch      { trace: ChoiceTrace, result: StepResult | None, fault: ScenarioFault | None }

class ScenarioFault(Exception): code: str; refs: list[str]; message: str; trace: ChoiceTrace
class IllegalAction(Exception): ...
```

**函数签名**：

```
initial_state(sc, idx) -> State                          # build_index 在 state.py，见第 9 节
menu(sc, idx, s) -> list[MenuItem]
step(sc, idx, s, action, oracle) -> StepResult
successors(sc, idx, s, action) -> list[Branch]
eval_condition(sc, idx, s, cond) -> bool
select_variant(sc, idx, s, variants) -> int
active_overlays(sc, idx, s) -> list[OverlayId]
render_opening(sc, idx, s0) -> list[TextRef]
render_turn(sc, idx, before: State, result: StepResult) -> list[TextRef]
resolve_text(sc, ref: TextRef) -> str
```

**各函数语义**：
- `menu`：返回 `visible_when` 成立、且（若为 once）不在 `used` 中的行为，按声明顺序。`enabled` = `enabled_when is None` 或其成立。已结束的状态返回空列表。
- `successors`：用穷举预言机按深度优先遍历所有答案组合，每个组合都执行同一个 `step`。
  - 每个分支 result 与 fault 恰有其一。
  - **不合并**后继状态相同的分支；状态去重由调用方按 `logical_key` 完成。
  - 分支顺序：按 trace 的字典序；Outcome 按规范顺序，整数升序。

### 11.1 `step` 执行顺序（写死） 〔rc4：见第 4.2 节〕

1. **可选性**：`s.ended is None`；`action` 属于 `s.scene`；`visible_when` 成立；`enabled_when` 为 None 或成立；若为 once，则不在 `used` 中。任一不满足 → `IllegalAction`。
2. 若为 once：`used += {action}`。
3. **检定**：
   - 有 check：`outcome = oracle.check(...)`；返回值不在 `allowed` 中 → `ScenarioFault("F_ORACLE_CONTRACT")`。
   - 无 check：`outcome = success`，不询问。
   - 按"效果执行前"的状态，选定结果文本的变体，记入 `rendered`。
4. **结果效果**：按顺序执行 `effects`。遇到 `end_scenario` → 记录结局，执行 `step += time_cost`（不处理 tags、不收集格事件、不运行事件队列），然后**跳到第 8 步**。
   - 这样所有非展示转移都严格满足 `s′.step > s.step`；无论结局在第 4 步还是第 7 步触发，结局状态的 `step` 都已计入本步耗时。
5. **结果 tags**：先按声明顺序处理 cost_tags，再处理 disposition_tags。
   - **每个 tag 都询问 oracle 一次，无论档位是否已饱和。**
   - 每次询问的 `actor.tiers` 取**实时**档位，即前面的 tag 已应用后的值。
   - 返回值 ∉ {0..`MAX_TIER_STEP`} → `ScenarioFault("F_ORACLE_CONTRACT")`。
   - 应用 Δ 并截断；按第 8.2 节收集跨档触发请求，放入 `cross_buf`（保持产生顺序）。
6. **时间**：`old = completed_ticks(s)`；`step += time_cost`；`new = completed_ticks(s)`；`tick_buf` = 格 old+1 .. new 的事件，按格序号，同一格内按列表顺序。
7. **事件队列**（维护本步集合 `executed`、`pending`）：
   1. `enqueue(e, d)`：若 `e ∈ executed ∪ pending` → 忽略（**先去重**）；否则若 `d > MAX_CASCADE_DEPTH` → `ScenarioFault("F_CASCADE_DEPTH")`（**后查深度**）；否则入队尾，并加入 `pending`。
   2. `scan(d)`：按 `events` 声明顺序遍历全部 conditional 事件，令 `v = eval(when)`。
      - once：`v ∧ e ∉ fired` → `enqueue(e, d)`；
      - on_edge：`v ∧ ¬edge_prev[e]` → `enqueue(e, d)`；
      - 遍历过程中更新所有 on_edge 事件：`edge_prev[e] ← v`。
   3. 初始化：依次 `enqueue(x, 1)` 处理 `cross_buf` 中每个事件，然后处理 `tick_buf` 中每个事件，最后执行 `scan(1)`。
   4. 循环直到队列为空：出队 `(e, d)`，从 `pending` 移除。
      - **若 e 是 conditional 事件且此刻 `when` 不成立 → 跳过**：不执行、不记 `fired`、不再扫描。
      - 否则：
        1. `executed += {e}`；若 e 是 once 条件事件，`fired += {e}`；
        2. 按执行前的状态选定事件文本的变体，记入 `rendered`；
        3. 执行 effects，遇 `end_scenario` 记录结局，**跳到第 8 步**；
        4. 处理 tags（同第 5 步），新产生的跨档触发请求依次 `enqueue(x, d+1)`；
        5. `scan(d+1)`。
8. **返回**：若 `scene_after ≠ scene_before`，把 `scene_after` 加入 `visited`。组装 StepLog 并返回。从第 4 步或第 7 步跳来时同样执行本步。

**说明**：
- 因为最后一格的格事件含 `end_scenario`，到达时钟终点的那一步必然结束游戏。
- 执行顺序即优先级：第 4 步的玩家效果先于第 7 步的任何事件。

### 11.2 渲染（写死） 〔rc5：换幕回合按"进入新场景"渲染，见第 7.3 节〕

**`render_opening(s0)`** = `[start_scene/first_visit 选中的变体] + [s0 下 active_overlays 中的每一段]`。

**`render_turn(before, result)`**：
1. `result.log.rendered`（行为结果文本、各事件文本，按顺序）。
2. 若已结束：追加结局文本，然后返回。
3. 若 `entered_new_scene`：
   - 追加新场景的文本：`scene_after ∉ before.visited` 时取 first_visit，否则取 revisit；
   - 再追加 after 状态下 active_overlays 中的全部段落。
4. 否则：只追加"在 after 中命中、在 before 中未命中"的叠加段落。

菜单由调用方另行调用 `menu` 获取。

### 11.3 模拟与分析的入口签名 〔rc4：见第 5.1 节〕

```
simulate(sc, idx, policy, oracle_factory: Callable[[int], Oracle], n: int, seed: int,
         analysis: Analysis, plugin: ArchetypePlugin) -> list[RunRecord]          # M3
    # analysis 供速通型读取 edges / dist_true / dist_safe；plugin 供知情型调用 informed_choice
sim_metrics(sc, idx, records: Mapping[str, list[RunRecord]],
            metrics: MetricsConfig) -> tuple[list[Issue], list[tuple[str, float]]]   # M3
    # records 以策略名为键；计算第 13.2 节中依赖模拟的指标，返回问题与统计值
validate(sc, scale: ScaleConfig, metrics: MetricsConfig,
         plugin: ArchetypePlugin) -> tuple[Report, Analysis | None]              # M2
    # 有 V3 error 时不做搜索；触发 E_STATE_BUDGET 时中止。这两种情况 Analysis 为 None
```

### 11.4 分析产物（`analysis.py`，M2 产出，M3 / M12a 使用） 〔rc4：见第 6.4 节〕

`Analysis` 是 M2 在内存中交给下游的只读对象，**不序列化**，因此可以用 Mapping 和 State。

```
Edge {                                        # 只保留下游需要的摘要，不存完整 StepLog，以控制内存
  action: ActionId, outcome: Outcome, trace: ChoiceTrace, target: LogicalKey,
  events_fired: tuple[EventId, ...], ended: EndingId | None
}
Analysis {
  state_count: int
  s0: LogicalKey
  states: Mapping[LogicalKey, State]          # 全部可达逻辑状态（取首次到达时的 State；visited 无意义，不得读取）
  edges: Mapping[LogicalKey, list[Edge]]      # 每个非终止状态下，所有可选非展示行为的全部分支，按菜单顺序再按 trace 顺序
  menus: Mapping[LogicalKey, list[MenuItem]]  # 每个非终止状态的完整菜单（含灰色项与纯展示项）
  dist_true: Mapping[LogicalKey, int]
      # 合作 oracle 下（可以任选答案），到 true_end 的最少耗时步数（time_cost 之和）；到不了的状态不入表
  dist_safe: Mapping[LogicalKey, int]         # 同上，目标为任一非失败结局
  reach_scenes: Mapping[LogicalKey, frozenset[SceneId]]
      # 从该状态出发（含自身）沿任意边可达的所有状态的 scene 并集
  reach_events: Mapping[LogicalKey, frozenset[EventId]]
      # 从该状态出发沿任意边，所有转移的 events_fired 并集
  text_usage: list[TextUsage]
  path_usage: list[PathUsage]                 # 每条途径是否有效（第 8.9 节）
}
TextUsage { slot: str, variant_index: int, state_count: int,
            min_knowledge: frozenset[KnowledgeId], first_visit_overapprox: bool }
PathUsage { knowledge: KnowledgeId, src: str, effective: bool }
```

- `safe_win`、`doomed` 是 M2 的内部结果，不放进 `Analysis`。
- `text_usage` 由 M2 在搜索过程中，直接用每次 `successors` 返回的 StepLog 累计，搜索结束后不再需要日志。
- 内存估算与 `state_budget` 的校准一并在 Phase 0 实测；超出可接受范围时由 L1 决定精简字段。
- 插件的 `graph_checks` 与 M3、M12a 只能通过 `Analysis` 读取图信息，不得重新搜索。

**各文本位的适用状态（写死）**：

| 文本位 | 适用状态 | `min_knowledge` |
|---|---|---|
| `SC_x/first_visit` | 场景为 start_scene 时包含 s0；另加所有 `entered_new_scene` 且 `scene_after == x` 的转移的目标非终止状态 | 交集 |
| `SC_x/revisit` | 所有 `entered_new_scene` 且 `scene_after == x` 的转移的目标非终止状态 | 交集 |
| `AC_x/label` | 所有非终止可达状态中，该行为出现在 `menus` 里的（**含灰色项**） | 交集 |
| `OV_x` | 所有非终止可达状态 s（含 s0）中，`s.scene == overlay.scene` 且 `when` 成立的 | 交集 |
| `AC_x/outcome/<o>/text`（非展示行为） | 所有执行该行为且结果为 o、并选中该变体的转移（变体按**步前**状态选定） | 这些转移的 `knowledge_after_action` 的交集（文本在效果执行后才显示） |
| `AC_x/outcome/success/text`（纯展示行为） | 所有非终止可达状态中，该行为在菜单里且可选的（纯展示行为不进状态图，按菜单单独统计；无效果，前后状态相同） | 交集 |
| `EV_x/text` | 所有执行该事件、并选中该变体的执行（变体按该事件**执行前**状态选定） | 这些执行的 `event_knowledge_after` 的交集 |
| `ED_x/text` | 所有 `ended == x` 的可达终止状态 | 交集 |

**场景文本的过近似**：对经由 `entered_new_scene` 的转移到达的状态，M2 无法确定 visited（不在逻辑状态中），因此 first_visit 与 revisit 都视为可能适用。
- 这样防剧透检查偏严，是安全的；死变体检查可能漏报，可以接受，以 `first_visit_overapprox = True` 标出。
- **豁免**：若全图中没有任何 `entered_new_scene` 转移进入某场景，则该场景的 `revisit` 文本免于死变体检查（例如不可重访的起始场景）。

---

## 12. 问题报告与判定算法（`issues.py`） 〔rc5：TraceStep 增开局字段、`stats_missing`、跨幕判定见第 6、12.1 节〕

```
TraceStep { action: ActionId, answers: ChoiceTrace }
Issue     { code: str, severity: Severity, message: str, refs: list[str],
            trace: list[TraceStep] | None, layer: "V1" | "V2" | "V3" | "V4" | "LOAD" | "TEXT" | "MODEL" }
Report    { scenario_id: str, issues: list[Issue], stats: list[tuple[str, float]] }
          # passed = 不存在 severity == error 的问题
```

错误码以常量形式集中定义在 `issues.py`，任何模块不得使用字面字符串。

### 12.1 错误码目录 〔rc7：见第 6.6 节〕

**V1 字段级**

| 码 | 含义 |
|---|---|
| `E_SCHEMA` | 其他 Pydantic 类型错误 |
| `E_ID_FORMAT` | ID 格式错误 |
| `E_VARIANT_DEFAULT` | 变体列表的 default 缺失、重复或不在最后 |
| `E_CHECK_DEF` | `outcomes_allowed` 不含 success、重复，或顺序不对；检定标签不在第 13.3 节的全局表中（`RequirementTagId` 定义为该表 8 个值的 Literal） |
| `E_SCHEMA_VERSION` | `meta.schema_version` 不等于 `"1.0"` |
| `E_SEED_EMPTY` | 行为结果或事件的 narration_seed 为空 |
| `E_TEXT_CHARS` | 文本含非法控制字符 |

**V2 单模型级**

| 码 | 含义 |
|---|---|
| `E_OUTCOME_KEYS` | 结果集合与检定声明不符 |
| `E_DISPLAY_DEF` | 违反纯展示行为的定义（含"可重复的非展示行为不耗时"） |
| `E_EVENT_DEF` | 事件字段与 kind 不匹配 |
| `E_RANGE_DEF` | 变量初始值越界；不可逆 flag 的初值为 true |
| `E_TIER_DEF` | 档位定义不合法（第 8.2 节） |
| `E_EFFECT_AFTER_END` | `end_scenario` 后面还有效果 |

同一模型同时违反多条时，按上表顺序只报第一条。

**V3 全剧本静态（M2 `static_checks`）**

| 码 | 含义 |
|---|---|
| `E_ID_DUP` | ID 重复 |
| `E_REF_MISSING` | 引用的 ID 不存在 |
| `E_LOCAL_SCOPE` / `E_LOCAL_EVENT_SCOPE` | 局部作用域违规 |
| `E_TIMELINE_CYCLE` / `E_FACT_CONFLICT` / `E_CONCLUSION_CYCLE` | 见第 8.1、8.9 节 |
| `E_TIER_EVENT_REF` | 跨档事件引用关系不合法 |
| `E_CLOCK_KEYS` / `E_CLOCK_END_UNBOUND` / `E_TIMEOUT_OMEN_MISSING` | 见第 8.3 节 |
| `E_NO_ALWAYS_ACTION` / `E_INTERRUPT_NO_EXIT` / `E_INTERRUPT_EXIT` / `E_NESTED_INTERRUPT` | 见第 8.5 节 |
| `E_POLARITY` | 见第 5.2 节 |
| `E_EVENT_AT_INIT` | 见第 8.6 节 |
| `E_STRUCTURE` | 见第 8.7 节 |
| `E_DIM_LIMIT` | 违反规模档维度约束（第 13.1 节）：scenes、actions、ticks 检查区间上下限；其余 `max_*` 只检查上限；`total_steps ≤ max_total_steps` |
| `E_CP_CANDIDATES` / `E_CP_UNIFORM` / `E_CP_CONSUME` / `E_CP_SHARED` / `E_CP_GATED` / `E_CP_COUNT` | 见第 8.9 节（插件） |

**LOAD 加载层**

| 码 | 含义 |
|---|---|
| `E_HASH_MISMATCH` | 加载 `FrozenScenario` 时哈希不一致 |

**V4 可达性与性质（M2 搜索）**

| 码 | 含义 |
|---|---|
| `E_STATE_BUDGET` | 可达状态数超过预算；立即中止搜索 |
| `E_FAULT_REACHABLE` | 某个可达状态下执行会产生故障（附故障码与路径） |
| `E_DEAD_SCENE` | 场景不可达 |
| `E_DEAD_ACTION` | 非展示行为在所有可达状态中都不出现在菜单里 |
| `E_GREY_FOREVER` | 非展示行为出现在菜单里，但在所有可达状态中都不可选 |
| `E_DEAD_EVENT` | 事件在任何可达转移中都不执行 |
| `E_DEAD_ENDING` | 结局不可达 |
| `E_NO_SAFE_ENDING` | 保底可达不成立 |
| `E_TRUE_END_UNREACHABLE` | 真结局不可达 |
| `E_DOOM_UNCONTROLLED` | 结构型注定转移既无征兆，也没在限定回合内结束 |
| `E_CP_UNINFERABLE` / `E_CP_MID_NO_EFFECT` | 见第 8.9 节（插件） |
| `E_REDUNDANCY` / `E_REDUNDANCY_FINAL` | 见第 8.9 节（插件） |
| `E_METRIC_<NAME>` | 硬指标不达标 |
| `W_METRIC_<NAME>` | 软指标不达标（warning） |
| `W_DEAD_DISPLAY` | 纯展示行为不可达（warning） |

（`successors` 对可选行为必然穷举其全部允许结果，所以不设"死结果分支"警告。）

**TEXT 文本代码门禁（M12a）**

| 码 | 含义 |
|---|---|
| `E_TEXT_DEAD_VARIANT` | 死变体 |
| `E_SPOILER_TERM` | 出现了不该出现的剧透词 |
| `E_INTERACTABLE_UNCOVERED` | 合同中的可交互实体在菜单里没有对应行为 |
| `E_CP_ASYMMETRIC` | 抉择点候选文字不对称 |

**MODEL 文本模型门禁（M12a，编译期）**：`M_UNDECLARED_INTERACTABLE`、`M_SEMANTIC_SPOILER`、`M_OPTION_LEAK`、`M_BLIND_INFERENCE_FAIL`。严重度都为 error，但允许人工复核后豁免。

**补丁（Phase 1）**：`E_PATCH_SCOPE`。

**运行时故障码**（由 `ScenarioFault` 携带）：`F_PROGRESS_RANGE`、`F_ITEM_RANGE`、`F_FLAG_IRREVERSIBLE`、`F_MOVE_TO_INTERRUPT`、`F_ACT_BACKWARD`、`F_NOT_INTERRUPT`、`F_NESTED_INTERRUPT`、`F_NOT_IN_INTERRUPT`、`F_CASCADE_DEPTH`、`F_ORACLE_CONTRACT`。

### 12.2 性质的判定算法（M2，写死） 〔rc4：见第 6 节〕

**状态图 G**：
- 结点 = 可达逻辑状态。
- 每个可选的非展示行为 a，以及它的每个分支，对应一条边 `s →(a, trace) s′`。
- 纯展示行为是自环（第 9.2 节的引理），不计入。
- 非展示行为严格推进 `step`（含提前结束的情况，见第 11.1 节第 4 步），所以每条边都满足 `s′.step > s.step`，G 是 DAG。所有倒序动态规划按 `step` 从大到小处理结点即为合法的拓扑序。

**保底可达（`safe_win`）**按完整状态求最小不动点。面向玩家的发行保证还须通过 rc7 第 6.3 节的菜单保底检查。
- 初始：非失败终止状态。
- 迭代：非终止状态 s 加入集合，当且仅当存在行为 a，使得 a 的**全部**分支的后继都已在集合中。
- `E_NO_SAFE_ENDING` ⇔ s0 ∉ `safe_win`。

**真结局可达**：s0 能沿任意边到达某个 `ended` 为 true_end 的状态。

**注定（`doomed`）**：
- `NonDoomed` = 从非失败终止状态出发，沿边反向闭包得到的集合。
- `doomed` = 可达集 \ `NonDoomed`。

**注定转移的分类**：边 `s → s′`，s ∉ doomed，s′ ∈ doomed。
- **征兆**：所选结果的 `is_doom_omen` 为真，或 `StepLog.events_fired` 中任一事件的 `is_doom_omen` 为真，即视为"有征兆"。
- **超时型**（满足任一即是）：
  1. s′ 是失败终止状态，且其结局由**最后一格**的格事件触发（即本步 `ticks_crossed` 含 `ticks`，且结局在第 7 步产生）。
  2. 否则，令 r = s′，但把 `r.step` 设为 `s.step`；若 r 不注定，即为超时型。
- **还原状态 r 的处理**（写死）：
  - 从 r 出发做前向搜索，**只用于判定 r 是否注定**。
  - r 及由它派生、主图中不存在的状态都是**合成状态**：不并入 G，不计入 `state_count`，不参与死代码检查、`TextUsage`、指标统计与 `Analysis`。
  - 合成状态单独建记忆表；遇到主图中已有的状态时，直接复用主图的 `NonDoomed` 结论。新增的合成状态计入 `state_budget`。
  - 在合成状态上发生的 `ScenarioFault` **不报** `E_FAULT_REACHABLE`，该分支视为到不了非失败结局。
  - 还原后的状态可能重复执行格事件，这是定义的一部分，不另作修正。
- **结构型**：除超时型以外的情况。要求"有征兆"，或者 `maxturns(s′) ≤ DOOM_TURN_LIMIT`。
  - `maxturns(s′)` = 从 s′ 出发，沿所有行为、所有分支到终止状态的最长路径上，非展示行为的个数。
- 不满足 → `E_DOOM_UNCONTROLLED`。

**运气依赖度（`luck_dependency`，"运气令牌"博弈）**：
- 对每个状态 s 和行为 a，把 `successors(s, a)` 的分支按 trace 前缀组织成询问树：每个询问是一个结点，每个答案是一条边，叶子是后继状态。
- 定义：
  - `L(s) = 0`，若 s 以 true_end 结束；`L(s) = ∞`，若 s 是其他终止状态；
  - 否则 `L(s) = min over 可选非展示行为 a 的 V(root(s, a))`。
  - 询问树结点 n 的值 V(n)：
    - 叶子：`L(后继状态)`；
    - 只有一个子结点：`V(子结点)`；
    - 有多个子结点：`V(n) = min( max_i V(c_i), 1 + min_i V(c_i) )`。即要么让 oracle 任取，要么花一次"运气"指定答案。
- `luck_dependency = L(s0)`，按 `step` 从大到小一遍 DP 算出。

**`safe_min_turns`**（软指标）：在 `safe_win` 上，玩家最优、oracle 对抗时，到达非失败结局所需的最少耗时回合数。用 minimax DP 计算。

**`timeout_silent_turns`**（软指标）：对每个超时型注定转移 s → s′：
- 若该转移自身有征兆，或 s′ 已终止，贡献 0；
- 否则，贡献从 s′ 出发、到"首个带征兆的转移或终止状态"为止的最长路径上的转移数（每条转移都是一个耗时回合）。
- 指标值取全部贡献的最大值；不存在超时型注定转移时为 0。

---

## 13. 配置（`config.py`）

### 13.1 规模档配置 〔rc4：见第 11 节〕

```
ScaleConfig {
  tier; scenes: (int, int); actions: (int, int); ticks: (int, int); max_total_steps: int
  max_tiered_vars; max_irreversible_flags; max_reversible_flags; max_effectful_once; max_knowledge
  state_budget; redundancy_key; redundancy_final; min_choice_points
}
```

| 字段 | small | medium（占位） | large（占位） |
|---|---|---|---|
| scenes | (8, 12) | (20, 30) | (50, 80) |
| actions | (60, 100) | (200, 300) | (500, 800) |
| ticks | (4, 6) | (6, 8) | (8, 12) |
| max_total_steps | 24 | 60 | 120 |
| max_tiered_vars | 2 | 3 | 4 |
| max_irreversible_flags | 8 | 8（每幕） | 8（每幕） |
| max_reversible_flags | 4 | 4（每幕） | 4（每幕） |
| max_effectful_once | 12 | 12（每幕） | 12（每幕） |
| max_knowledge（**含局部知识**） | 25 | 60 | 120 |
| state_budget | 1,000,000 | 1,000,000（每幕） | 1,000,000（每幕） |
| redundancy_key / redundancy_final | 2 / 3 | 3 / 3 | 3 / 3 |
| min_choice_points | 2 | 3 | 4 |

- **"每幕"的上限**（medium / large）：`ScaleConfig` 暂无字段表达，Phase 3 前由 L1 补充口径；Phase 0 只用 small。
- **有效果的 once 行为**：`repeat == once`，且至少一个结果的 effects 或 tags 非空。
- small 的数值在 Phase 0 实测后由 L1 校准；medium、large 在 Phase 3 校准。

### 13.2 指标阈值与口径 〔rc4：见第 7、12 节〕

```
MetricThreshold { name: str, kind: "hard" | "soft", min: float | None, max: float | None }
MetricsConfig   { tier, thresholds: list[MetricThreshold], sim_runs: int = 500, sim_seed: int = 20261211 }
```

| name | kind | min | max | 口径（写死） |
|---|---|---|---|---|
| `option_density` | hard | 3 | 7 | 贪心探索型与知情型合并统计全部回合（**含打断场景中的回合**）的 `RunRecord.option_counts`，取 `statistics.median` |
| `meaningful_ratio` | hard | 0.35 | — | 非展示行为中，至少在一条可达转移上 `StepLog.action_changed == True` 的比例（M2 在搜索中统计） |
| `display_ratio` | hard | — | 0.10 | 纯展示行为数 ÷ 行为总数 |
| `info_drought_p90` | hard | — | 5 | 贪心探索型。一个回合是**有新信息的**，当且仅当满足任一：`new_knowledge` 为 True；进入了本局此前未到过的场景（打断场景也算；起始场景视为开局已到过）；`events_fired` 中含 conditional 或 tier_cross 事件（tick 事件不算）。每局取连续「无新信息」回合的最长段长度（局末未结束的段也计入）；对各局的值取 p90，用最近秩法：排序后取下标 `ceil(0.9 × n) − 1` |
| `clock_pressure` | hard | 0.40 | 0.75 | M2：s0 到 true_end 的最短路径上 `time_cost` 之和（合作 oracle）÷ total_steps |
| `knowledge_gap` | hard | 0.40 | — | 知情型真结局率 − 贪心探索型真结局率 |
| `informed_true_rate` | hard | 0.50 | — | 知情型在参考数值层下的真结局率 |
| `luck_dependency` | hard | — | 3 | 第 12.2 节 |
| `ending_diversity` | soft | 3 | — | 四种策略全部局中出现过的不同结局数 |
| `route_diversity` | soft | 待定 | — | 贪心探索型：每局的场景序列为 `[start_scene] + [log.scene_after for log in logs if log.entered_new_scene]`；取各局序列两两编辑距离的均值（Phase 2 定阈值） |
| `cost_dilemmas` | soft | 2 | — | 满足条件的**非展示行为个数**：该行为至少一个结果既授予知识或物品、又带 intensity ≥ mid 的 cost_tag |
| `mid_divergence` | soft | 待定 | — | Phase 2 定义 |
| `safe_min_turns` | soft | 8 | — | 第 12.2 节 |
| `timeout_silent_turns` | soft | — | 待定 | 第 12.2 节（Phase 2 定阈值） |

盲猜上限与冗余度由第 8.9 节的规则保证，不列在本表。

### 13.3 全局检定标签表

```
RequirementTag { id: RequirementTagId, name: str, description: str }
```

| id | name | description |
|---|---|---|
| `RQ_perception` | 敏锐观察 | 察觉细节、异样与隐藏之物 |
| `RQ_stealth` | 潜行 | 不被察觉地行动或接近 |
| `RQ_persuasion` | 交涉 | 说服、套话、安抚或施压 |
| `RQ_physique` | 体魄 | 力量、耐力与承受伤害 |
| `RQ_lore` | 博识 | 民俗、典籍、学识与旧事 |
| `RQ_will` | 意志 | 抵抗恐惧、诱惑与认知侵蚀 |
| `RQ_finesse` | 灵巧 | 手上功夫：开锁、摸取、精细操作 |
| `RQ_intuition` | 直觉 | 凭直觉判断人与局势 |

### 13.4 参考数值层（M13 实现，概率表属于契约） 〔rc4：见第 5.3 节〕

**检定**：
- `|allowed| = 1`：直接返回该结果，**不消耗随机数**。
- 否则，查表得 `p_s`：`low` 0.85、`mid` 0.65、`high` 0.45、`extreme` 0.25。
  - allowed 同时含 failure 与 partial：`p_p = (1 − p_s) / 3`，`p_f = (1 − p_s) × 2/3`；
  - 只含 partial：`p_p = 1 − p_s`；
  - 只含 failure：`p_f = 1 − p_s`。
- 把每项截断到 [ε, 1 − ε] 后归一化。
- 每次询问恰好消耗一次 `rng.random()`，按规范顺序 success → failure → partial 累积区间取值。

**代价与态度**：
- 推进 1 档的概率：`light` 0.30、`mid` 0.55、`heavy` 0.80，截断到 [ε, 1 − ε]。
- 每次询问恰好消耗一次 `rng.random()`：值 < p 时返回 1，否则返回 0。
- 档位已饱和时同样询问、同样消耗随机数。

### 13.5 模拟策略（`simulation.py`，M3 实现，写死） 〔rc4：见第 1（C2）、12 节〕

```
class Policy(Protocol):
    name: str
    def choose(self, sc, idx, s: State, menu: list[MenuItem], rng: Random, ctx: RunContext) -> ActionId
RunContext { tried: set[ActionId] }        # 本局已选过的行为
RunRecord  { policy: str, run_index: int, seed: int,
             logs: list[StepLog],
             option_counts: list[int],      # 与 logs 等长：该回合做选择时，A 的大小（见下文记号）
             new_knowledge: list[bool],     # 与 logs 等长：该回合结束时 knowledge 是否比回合开始时多
             ending: EndingId | None }
```

**随机流**：第 i 局（从 0 开始）使用两个独立的随机流：
- 策略：`Random(H(sim_seed, policy.name, i, "p"))`
- oracle：种子为 `H(sim_seed, policy.name, i, "o")`
- 其中 `H` 即 `stable_hash`（第 1.2 节）。契约 2.0 的知情型与贪心型共用种子域，见 rc7 第 12.2 节。

**记号**：
- A = 菜单中可选、且非纯展示的行为。
- `NEW(a)` ⇔ a 的某个结果的 effects 含 `grant_knowledge(K)`，且 K 未持有（只做静态查看，不试执行）。
- `CP(a)` ⇔ a 是某个抉择点的候选。
- **静态场景图**：结点为 normal 场景；若场景 X 中某行为的某个结果含 `move_to(Y)`，则有边 X → Y。由 M3 在模拟开始前一次算好，不随状态变化。
- `due(cp)` ⇔ cp 的 `consume_flag` 仍为 false，并且满足以下任一条件：
  - (a) cp 的 `infer_from ⊆ derivable(knowledge_set(s))`；
  - (b) **时间紧迫**：`total_steps − s.step ≤ dist_true[logical_key(s)] + steps_per_tick`，即剩余时间只够走最快路线再加一格余量。`s` 不在 `dist_true` 中（已到不了真结局）时，(b) 取 `completed_ticks(s) ≥ ticks − 1`。
- `target` = 满足 `due` 的抉择点中，声明顺序最前的那个；没有则为 None。

**抉择与导航步骤**（贪心探索型与知情型共用，记为 `seek`）：
1. 若 `target` 非 None，且其候选在 A 中：在候选中做选择（各策略的选法见下）。
2. 否则，若 `target` 非 None、当前不在打断场景中、`target.scene ≠ s.scene`，并且静态场景图上存在从 `s.scene` 到 `target.scene` 的路径：
   - 取最短路径上的下一个场景 Y（多条最短路径时，取 Y 的 `scenes` 声明顺序最前者）；
   - 若 A \ CP 中存在某个结果含 `move_to(Y)` 的行为，选其中按菜单顺序的第一个。
3. 否则，若 `target` 非 None 且 `target.scene == s.scene`（人已在抉择点所在场景，但候选还不可选，例如缺少前置 flag 或时间未到）：**就地停留**。在 A \ CP 中、所有结果都不含 `move_to` / `enter_interrupt` 的行为里：
   - 优先取 `NEW` 且不在 `tried` 中的，按菜单顺序取第一个；
   - 否则取不在 `tried` 中的，按菜单顺序取第一个；
   - 否则在其中均匀随机（允许重试失败过的检定，或用恒可用行为等待）。
   - 这类行为不存在时，`seek` 不作选择。
4. 否则，`seek` 不作选择，交给探索步骤。

**策略定义**：
- **随机型**：在 A 中均匀随机。
- **贪心探索型**：
  1. 执行 `seek`；第 1 步在候选中均匀随机。
  2. 否则，在 `{a ∈ A \ CP : NEW(a)}` 中，优先取不在 `tried` 中的，再按菜单顺序取第一个。
  3. 否则，在 `{a ∈ A \ CP : a ∉ tried}` 中按菜单顺序取第一个。
  4. 否则，在 A \ CP 中均匀随机。
- **知情型**：与贪心探索型逐条相同，只有 `seek` 第 1 步不同：调用 `plugin.informed_choice`，返回非 None 就选它，否则在候选中均匀随机。
  - 契约 2.0 下两者作答先抽同一口径的盲选，知情型在能推理时以正确候选覆盖。差值衡量这对模拟策略的胜率差，真人推理另测。
- 所有"均匀随机"都对按**菜单顺序**排列的列表调用 `rng.choice`。
- **速通型**：从 `analysis.edges[logical_key(s)]` 读出各行为的分支，选使 `min over 分支 (time_cost(a) + dist_true(s′))` 最小的行为，平局取声明顺序。所有行为都不可达 true_end 时，改用 `dist_safe`；仍然都不可达时，按声明顺序取第一个。

**每局步数上限**：`ticks × steps_per_tick + 1` 个耗时回合（V3 保证不宽于 `max_total_steps + 1`），超出视为实现错误。

---

## 14. C0-pipeline（**草案**，Phase 1 开工前复审） 〔rc4：见第 13 节〕

本节只保留结构草案。L1 在 Phase 1 开工前复审并补全（包括 G2 的跨档事件规划等），之后才冻结。

### 14.1 产物封装

```
LayerEnvelope[T] { layer: "G0".."G7", content: T, content_hash: str,
                   parents: list[str], prompt_version: str | None, model_id: str | None }
```

### 14.2–14.5 各层产物

- G0：`GenSpec { scale, archetype, seed, banned_fingerprints }`、`SeedCard { genre_shell, anomaly_nature, info_gap_structure, spatial_structure, emotional_motif, banned_tropes, fingerprint }`
- G1：`Truth`（第 8.1 节）
- G2：`MacroPlan`。包含：
  - `acts`、全部全局变量（含档位与跨档事件规划）、`progress_spines`、`endings: list[EndingDecl]`、`time`、`ticks: list[TickPlan]`、`conclusions`、`choice_points: list[ChoicePointPlan]`、`survival: SurvivalPlan`、`budgets`
  - `ChoicePointPlan { id, stage, infer_from, consume_flag, candidate_values: list[{value, is_correct}] }`
- G3：`SceneSkeleton`、`SceneContract`。字段沿用设计文档第 3.2 节，并补充 `exits`、`budgets`。
- G4：`SceneExpansion { scene, actions, local_events, local_qualities, choice_candidates }`
- G5：`OverlayArtifact { label_variants, scene_overlays, tick_omens }`

### 14.6 合并规则（G5.5，已确定）

- `Scenario.events` 的合并顺序：G2 的全局事件（按 MacroPlan 中的顺序）→ 各场景局部事件（按 `scenes` 声明顺序；场景内保持 G4 的顺序）。
- `Qualities` 各列表的合并顺序同上：全局在前，局部按场景顺序在后。
- `OverlayArtifact.label_variants` 的合并：插在 G4 所写 `Action.label` 的 default 项之前，保持 G5 给出的顺序。
- 抉择点候选的位置按第 8.9 节确定性打乱。

### 14.7 ID 补丁（草案）

| op | 字段 |
|---|---|
| `set_field` | `target`, `field`（字段名路径；列表元素只能用其 ID 定位）, `value` |
| `add_action` / `remove_action` | `scene, action, after` / `action` |
| `add_event` / `remove_event` | `event` / `id` |
| `add_quality` / `remove_quality` | 只能是场景局部变量 |
| `replace_condition` | `target`, `field: visible_when \| enabled_when \| when`, `condition` |

- 补丁集合声明作用域 `scope: SceneId | "global"`，越界则整体拒绝（`E_PATCH_SCOPE`）。
- 补丁应用后必须重新通过 V1、V2 校验。

### 14.8 Critic 问题单

```
CriticIssue { dimension: str, severity: Severity, refs: list[str] (≥1), message: str, suggestion: str }
```

`refs` 为空或引用了不存在的 ID 的问题，直接丢弃。

---

## 15. 契约自身的验收（C0 实现子会话的验收标准） 〔rc4：见第 15 节〕

1. 第 1–13 节的全部模型、常量、枚举、ID 类型、Protocol 与签名都已实现。I/O 模型为 `frozen=True` 且 `extra="forbid"`；`State` 为冻结的 slots dataclass。
2. 每条 V1、V2 约束都有正例测试和反例测试，并且**断言错误码**（`PydanticCustomError.type`）。
3. C0 中有实现的纯函数都有单元测试：`referenced_ids`、`knowledge_polarity`、`structurally_equal`、`text_slot_id`、`build_index`、位掩码辅助函数、`logical_key`、`logical_key_bytes`、`completed_ticks`、`cur_act`、`derivable`、`key_knowledge`、`is_display`。
4. `schema_export.py` 能导出 JSON Schema，并有快照测试。
5. `interpreter_api.py`、`analysis.py`、`simulation.py`、`archetypes/__init__.py` 只含 Protocol、模型、签名和异常，不含解释器、校验器、模拟器的实现。
6. 第 12.1 节全部错误码以常量形式集中定义在 `issues.py`。
7. 不依赖 LLM、网络或文件系统（JSON Schema 导出脚本除外）。
8. 第 14 节只需实现为可导入的草案模型，不做测试要求。

---

## 16. C0 对设计文档 v0.4 的修订汇总 〔rc5：其中的每幕预算延期、旧征兆、剧透例外、性能与生成上限已被 rc5 第 3.3、7.1、11 节取代〕

以下各条以 C0 为准，设计文档下次修订时回写：

1. 时钟走完绑定的结局**必须为 fail 类型**（8.3）。
2. 文本条件豁免知识极性规则（5.2）。
3. 结构上要求至少有一个 survive 结局（8.7）。
4. 恒可用行为不得含 `enter_interrupt`（8.5）。
5. 起始状态下成立的条件事件一律禁止，开场内容写进 first_visit（8.6）。
6. 事件出队时重新检查条件，不成立就跳过（11.1）。
7. 打断场景中的"当前幕"取返回点所在的幕（6）。
8. `luck_dependency` 改为"运气令牌"博弈的定义（12.2）。
9. 新增软指标 `safe_min_turns`、`timeout_silent_turns`（13.2）。
10. 删除 `display` 与 `choice` 标签：纯展示和抉择点候选的身份都由定义推出（4、8.4）。
11. `State` 不使用 Pydantic（1、9）。
12. C0-pipeline（第 14 节）为草案，Phase 1 前复审。
13. 同一步的跨档事件按 tag **产生顺序**入队（设计文档第 1.6 节写的是"按变量声明顺序"）（11.1）。
14. 第 4 步触发结局时，照样计入本行为的耗时（11.1）。
15. 局部事件只能是 conditional 事件（8.6）。
16. 状态中的集合字段改为位掩码（9.1）。

---

## 17. 生产与消费对照表 〔rc4：见第 14 节〕

每一行是一项"某模块要读取的数据"，并写明由谁、通过哪个字段或函数提供。**新增或修改任何读取需求时，必须先在本表登记并确认有提供方。** 表中出现空的"提供方"即为契约缺口。

### 17.1 M1 解释器

| 需要的数据 | 提供方 |
|---|---|
| 剧本、索引 | `Scenario`；`build_index`（C0） |
| 检定、代价、态度的结果 | `Oracle`（M13，或 `successors` 内部的穷举预言机） |
| 位掩码读写、`completed_ticks`、`cur_act` | `state.py`（C0） |
| 文本位 ID | `text_slot_id`（C0） |

### 17.2 M2 校验器

| 需要的数据 | 提供方 |
|---|---|
| 全部转移及其故障 | `successors` → `Branch.result` / `Branch.fault`（M1） |
| 每个状态的菜单（含灰色项） | `menu`（M1） |
| 死事件、征兆、注定分类 | `StepLog.events_fired`、`outcome`、`ended`、`ticks_crossed`；`is_doom_omen` 从剧本静态查得 |
| 结局在第 4 步还是第 7 步产生 | 从剧本静态查得：所选结果的 effects 是否含 `end_scenario` |
| `meaningful_ratio` | `StepLog.action_changed` |
| 行为途径是否有效 | `StepLog.knowledge_before_action` + 所选结果的 effects（静态） |
| 事件途径是否有效 | `StepLog.events_fired` + `event_knowledge_before` |
| 结果文本、事件文本的适用状态与 `min_knowledge` | `StepLog.rendered`、`knowledge_before_action` / `after`、`event_knowledge_before` / `after` |
| 场景文本、选项文字、叠加段落、结局文本的适用状态 | 搜索得到的状态、`menu`、`active_overlays`、`select_variant`（M1）、`entered_new_scene` |
| 运气依赖度的询问树 | `Branch.trace` |
| 关键知识 | `key_knowledge`（C0） |
| 抉择点相关的静态与图检查 | `ArchetypePlugin.static_checks` / `graph_checks`（Phase 0 由 M2 子会话实现） |

### 17.3 原型插件（调查）

| 需要的数据 | 提供方 |
|---|---|
| 可推出的结论 | `derivable`（C0） |
| 状态的知识集合 | `knowledge_set(idx, s)`（C0） |
| 抉择点所在场景的可达状态与菜单（`E_CP_UNINFERABLE`） | `Analysis.states`、`Analysis.menus` |
| 候选的后继走向（`E_CP_MID_NO_EFFECT`） | `Analysis.edges`、`reach_scenes`、`reach_events` |
| 途径有效性（冗余度） | `Analysis.path_usage` |
| 知情型抉择 | 入参 `sc`、`idx`、`s`、`candidates` |

### 17.4 M3 模拟玩家

| 需要的数据 | 提供方 |
|---|---|
| 菜单与单步执行 | `menu`、`step`（M1） |
| 参考数值层 | `oracle_factory`（M13） |
| 速通型的分支与距离 | `Analysis.edges`、`dist_true`、`dist_safe` |
| 知情型抉择 | `plugin.informed_choice` |
| `due(cp)` 判定 | `derivable`、`knowledge_set`、`get_flag`、`completed_ticks`（C0） |
| 静态场景图 | 从剧本静态构造 |
| `option_density` | `RunRecord.option_counts` |
| `info_drought_p90` | `RunRecord.new_knowledge` |
| 真结局率、结局多样性 | `RunRecord.ending` + 结局类型（静态） |
| `route_diversity` | `StepLog.entered_new_scene`、`scene_after` |

### 17.5 M11 命令行运行时

| 需要的数据 | 提供方 |
|---|---|
| 冻结剧本及哈希校验 | `FrozenScenario`、`E_HASH_MISMATCH`（LOAD 层，由 M11 加载时执行） |
| 开局文本、每回合文本 | `render_opening`、`render_turn`、`resolve_text`（M1） |
| 菜单与单步执行 | `menu`、`step`（M1） |
| 数值层 | M13 |

### 17.6 M13 参考数值层

| 需要的数据 | 提供方 |
|---|---|
| 询问内容 | `CheckQuery` / `CostQuery` / `DispositionQuery`（C0） |
| 概率表 | 第 13.4 节 |

### 17.7 核对记录（rc2）

L1 已逐行核对本表，rc2 修订中因此补上的缺口：
- `simulate` 增加 `analysis` 与 `plugin` 入参（速通型、知情型原本无从取得所需数据）；
- 插件的 `graph_checks`、`informed_choice` 增加 `idx` 入参（状态知识为位掩码，需要索引解码）；
- 新增 `sim_metrics` 签名（原本没有任何模块负责由 `RunRecord` 算指标）；
- 速通型的分支改为从 `Analysis.edges` 读取。

---

## 18. rc3：T-C0 实现反馈的裁定 〔rc5：剧透例外的范围以第 7.1 节为准〕

| # | 问题 | 裁定 |
|---|---|---|
| 1 | Pydantic 内建错误的错误码 | 新增 `issue_code_for`，非本项目错误码一律映射为 `E_SCHEMA`（第 1.1 节） |
| 2 | `H` 无归属 | 新增 `hashing.py` 的 `stable_hash`，第 8.9 节与第 13.5 节共用（第 1.2 节） |
| 3 | `E_DISPLAY_DEF` 只约束一个方向 | **确认是本意**：`time_cost > 0`、其余条件都像展示的行为（例如"静候片刻"）是合法的非展示行为 |
| 4 | 嵌套模型的 V2 报错顺序 | 子模型先于父模型，写入第 1.1 节 |
| 5 | 事件不是判别联合 | 修正第 1 节措辞，以第 8.6 节为准 |
| 6 | "每幕"预算无法表达 | Phase 3 前补充；Phase 0 只用 small（第 13.1 节） |
| 7 | 检定标签无描述 | 第 13.3 节补上 description |
| 8 | 可选字段没有默认值 | 可空字段默认 `None`，几个列表字段默认空列表（第 1 节）。因 `exclude_defaults=False`，默认值照常序列化，不影响哈希 |
| 9 | 第 14 节草案字段 | 维持草案，Phase 1 前复审 |

T-C0 报告第 4 节的 21 项解释性选择全部认可。

**T-M1 反馈**（同属 rc3）：第 4 步提前结束时 `ticks_crossed` 为空；对不可选的行为调用 `successors` 直接抛 `IllegalAction`；oracle 越界故障的 `trace` 包含该越界答案作为最后一项。三项均维持 T-M1 现有实现。

**T-F2 反馈**（同属 rc3）：
- `E_CP_GATED` 增加变相门控条款（第 8.9 节）。
- 结果文本与事件文本的 `min_knowledge` 改为取"效果执行后"知识的交集（第 11.4 节）。原口径在可重复授予知识的行为上会误报剧透。
- 纯展示行为的结果文本按菜单单独统计适用状态（第 11.4 节）。
- **未被任何知识引用的事实**：其 `spoiler_terms` 在除结局文本以外的所有文本中都禁止出现（供 M12a 使用）。

**T-M3 反馈**（同属 rc3）：模拟策略原本有两个缺陷，导致《沉钟镇》的知情型把大量时间耗在往返上。第 13.5 节据此修订：
- `due` 的时间条件改为按 `dist_true` 估计剩余时间，原口径对"两个抉择点串联"的剧本太晚；
- `seek` 新增"就地停留"一步：人已在抉择点场景、但候选还不可选时，留在原场景重试或等待，不再被探索步骤带走；
- 每局步数上限改用剧本自身的总步数。
- `info_drought_p90` 的「新信息」从只看新知识，扩大为新知识、本局首次进入的场景、条件事件或跨档事件（第 13.2 节）。原口径会把「线索已集齐、正在赶往终局」的回合全部算作干旱，并迫使剧本靠增加知识位来过关，与状态预算直接冲突。

**T-M13 反馈**（同属 rc3，不改版本号）：抽样冒烟测试容差改为 0.02 并固定种子 0；`distribution` 列表顺序写死；oracle 可假定询问已通过校验（第 10 节）。

---

## 19. Phase 0 校准（依据 T-M2 实测与《沉钟镇》） 〔rc5：阈值按第 12.1 节注册表与难度覆盖〕

**实测**（纯 Python，单进程）：
- F1：41,158 状态，5.6 秒，峰值 84 MB。
- 《沉钟镇》（10 场景、65 行为、8 知识、24 步）：728,004 状态、275 万转移，110 秒，峰值约 2.2 GB（`Analysis` 约 2.8 KB/状态）。
- 放大实验：状态数对每个维度都是超线性增长。主因是时间预算与可逆 flag，其次是知识位与跨幕仍有效的 once 位；场景数与行为数本身不是主因。

**小档校准**（已写入第 13.1 节）：
- `max_total_steps` 30 → 24；
- 新增 `max_reversible_flags = 4`（V3，`E_DIM_LIMIT`）；
- `state_budget` 维持 1,000,000 作为硬上限。

**留待 Phase 1 开工前解决**：
- 性能：合成状态搜索改为后序记忆化（实测占 54–80% 耗时）；文本使用统计改为按需计算；评估按 step 层并行。目标是《沉钟镇》规模的校验 ≤ 30 秒、内存 ≤ 1 GB，以支撑修复循环。
- 生成约束：G2 / G3 的预算中加入"知识位 ≤ 10、跨幕 once 位 ≤ 3"一类经验上限，并在 G5.5 之前用状态计数做早期检查。
- 文本：知识条件的文本变体必须同时适合"第一次做"与"重复做"两种情形（T-F2 的发现），写入文本生成提示词与 Critic 检查项。

**T-M2 契约问题的其余裁定**：
- 从未被选中的文本变体在 `text_usage` 中没有条目；M12a 以"缺席"判定死变体。
- 含故障分支的行为：不计入 `safe_win`（不算"全部分支都在集合中"）；`luck_dependency` 中故障叶子取 ∞；`maxturns` 与 `dist` 忽略故障分支。这类剧本必然同时报 `E_FAULT_REACHABLE`。
- `timeout_silent_turns` 不计带征兆的那条转移本身。
- 抉择点的决策状态不可达时，`E_CP_UNINFERABLE` 与 `E_CP_MID_NO_EFFECT` 同时报出，可以接受。
- T-M2 报告第 5 节第 7 条的 V3 字面解读全部认可。
