# 任务书：T2-C0 契约 2.0 模型、纯函数与 1.0→2.0 迁移

- **目标**：按契约 2.0（`C0-v2-meta-and-acts.md` 第 0–9、11–12、14–15 节）升级 `src/aimud/contracts/` 全套模型、错误码、Protocol、配置与纯函数，并实现 `contracts/meta.py`、`contracts/play.py` 与 `contracts/migrations/`。
- **范围（只允许改动）**：
  - `src/aimud/contracts/**`
  - `tests/contracts/**`（含 `tests/contracts/snapshots/*.schema.json`）
- **输入 / 输出契约**：
  - `docs/design/C0-v2-meta-and-acts.md`（权威；与 `C0-contracts-spec.md` 冲突时以它为准）
  - `docs/design/C0-v2-acceptance-backlog.md` 条目 **A1、A2、A3(C1/C4)、B1(模型)、B2(模型)、C1(错误码)、E2**
- **依赖**：Phase 0 收尾（提交 `fe0dd68`）。
- **禁区**：
  - 不修改 `src/aimud/interpreter/`、`oracle/`、`validator/`、`sim/`、`runtime/`（下游模块由后续任务书分别升级）。
  - 不修改 `fixtures/micro/scenario.json`、`fixtures/handwritten/scenario.json` 等 1.0 原始文件（两份 1.0 样本与 `migration_v2.json` 只作为迁移测试的只读输入）。
  - 不实现 V3/V4 搜索逻辑或解释器/数值层/存储层实现；不提前冻结第 13 节流水线草案。

## 1. 核心规格清单

### 1.1 版本、整数域与规范序列化（C0-v2 §0、§1.1；验收 A2）
- `CONTRACTS_VERSION = "2.0.0"`、`SCHEMA_VERSION = "2.0"`。
- `Meta.schema_version`：V1 全匹配 `^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$`（仅 ASCII 数字，无前导零、无空白与换行）；加载要求主版本 `== 2` 且次版本 `<= 0`，否则 `E_SCHEMA_VERSION`。
- 整数域：所有 JCS 序列化载荷中的整数在 `[-SEED_MAX, SEED_MAX]` 内；拒绝布尔值代替整数；禁止浮点 `NaN` 与无穷（覆盖剧本、发行包、目录、世界存档、局存档、补录、报告、配置、日志）。
- 无序集合序列化：在模型中显式标注无序集合字段；序列化按**元素 JCS UTF-8 字节升序**排序；输入含重复元素时报错，不靠序列化静默去重。保序字段（物品槽、事件列表、候选、变体、动作与答案序列、历史等）保持原顺序。
- 次版本哈希规则：按写入版本模型规范化哈希范围（剧本只含 `scenario`）校验哈希，再补可选默认值。

### 1.2 常量、ID 与枚举（C0-v2 §2）
- 常量：`PROF_MAX = 4`、`E_MAX = 10`、`CARRY_SLOTS = 3`、`SEED_MAX = (1 << 53) - 1`、`MAX_CHECK_SHIFT_TOTAL = 2`，以及 §5.3 概率整数常量（`PROB_EPSILON_PCT = 5`、`CHECK_DENOM = 300` 等）。
- ID 前缀：新增 `HK`（`HookId`）、`CX`（`CodexId`）、`CI`（`CatalogItemId`）、`BG`（`BackgroundId`），沿用 C0 长度与字符集规则；`reward_key`、`xp_key` 非空、区分大小写。
- 枚举：新增 `EndingOutcome`、`RewardClass`、`Polarity`、`Difficulty`、`Rarity`、`ItemKind`、`CostClass`、`DispClass`、`ItemTag`；`ScaleTier` 改为 `small` / `medium` / `acts_test`（删除 `large`，读入报 `E_SCHEMA`）。
- 删除 `NON_FAILURE_ENDING_TYPES`，新增 `SAFE_OUTCOMES = frozenset({EndingOutcome.escaped, EndingOutcome.escaped_wounded})` 与辅助函数 `is_safe_outcome(outcome)`。

### 1.3 剧本模型与效果原语（C0-v2 §3）
- **归属幕**：全局非档位变量（knowledge/progress/item/flag）与全局条件事件新增 `act: ActId | None = None`；局部变量、局部事件、tick 事件、tier_cross 事件、档位变量的 `act` 必须为 `None`（V2 `E_ACT_FIELD`，序列化时 `None` 省略）。
- **状态变量**：
  - `KnowledgeDef` 新增 `journal: str`（按 §7.2 去空白码点计 1–60 字，空报 V1 `E_TEXT_EMPTY`）与 `summary_of: list[KnowledgeId] = []`。
  - `ItemDef` 新增 `max: int`（1..99）与 `exportable: CatalogItemId | None = None`（非空时 `initial` 必须为 0，V2 `E_RANGE_DEF`）。
  - `TieredDef` 新增 `cost_class`、`disp_class`、`polarity`、`meta_binding: Literal["erosion"] | None = None`、`entry_binding: Literal["erosion"] | None = None`，按 §3.2 做 V2 `E_TIER_DEF` 校验。
  - `Action` 新增 `xp_key: str | None = None`。
- **分幕与幕钟**：`TimeModel`、`ClockDef` 从 `Scenario` 移入 `Act`；新增 `OffsetTable`（V2 `E_OFFSET_DEF`）与 `Act.entry_scenes`、`Act.entry_offset`、`Act.goal_text`（0–60 字）。
- **结构、结局与档案**：新增 `EntryHook`、`EndingMeta`、`CodexEntry`；`Ending` 增 `meta: EndingMeta`；`Structure` 增 `entry_hooks: list[EntryHook] = []`；`Scenario` 删顶层 `time`/`clock`，增 `codex_entries: list[CodexEntry] = []`；`Meta` 增 `difficulty`、`world_anchors`（≤2）；`Provenance` 增 `contracts_version`、`validator_version`、`catalog_version`、`cost_usd`、`wall_seconds`、`retries`、`migrations`。
- **终止效果 `AdvanceAct`**：新增 `AdvanceAct(type="advance_act", act: ActId, entry: SceneId)`。`EndScenario` 与 `AdvanceAct` 统称终止效果：必须是 effects 最后一项、至多一个（V2 `E_EFFECT_AFTER_END`）；含任一终止效果的 `OutcomeBlock` 或 `Event` 不得带 `cost_tags`/`disposition_tags`（V2 `E_TERMINAL_TAGS`）。
- **关键知识与展开纯函数**（§3.8）：实现 `infer_closure`、`proof_closure`；更新 `key_knowledge(sc)`（含 `AdvanceAct` 门控与摘要材料展开，且 `key_knowledge_ids` 不含摘要知识本身）。

### 1.4 状态、索引、接口与错误码（C0-v2 §4、§5.1–5.2、§6.4、§6.6；验收 C1）
- `State` 新增 3 个显示字段（不进 `logical_key`）：`seen_knowledge: int`、`export_bank: tuple[int, ...]`、`hook_spent: int`；新增辅助函数 `seen_knowledge_set`、`get_export_bank`、`is_hook_spent`。
- `ScenarioIndex` 新增 `act_ids`、`owner_act`、每幕 `TimeModel`、`exportable_item_ids`、`hook_ids`；`completed_ticks(idx, s)` 改用 `cur_act(idx, s)` 的幕钟。
- 新增 `EntryContext`、`entry_contexts(sc, catalog)`、`RunnableScenario` Protocol；`build_index(sc: RunnableScenario)`。
- `StepLog` 新增 `act_advanced`、`terminated_by`、`knowledge_granted`、`action_granted`、`modifiers_applied`。
- `Oracle` 新增 `AppliedModifier`、`CheckQuery`/`CostQuery`/`DispositionQuery` 新字段（`cost_class`、`disp_class`、`beneficial`、`saturated`）、`Oracle.applied()`、`Oracle.numeric_state()`、`NumericModifier`（`CheckShift`/`CostDamp`/`DispShift`）、`ActorProfile`、`BASELINE_PROFILE`。
- `Analysis` 改为 §6.4 只读 Protocol（方法访问 + `Edge` 增 `advanced`、`terminated_by` + `ProofDetails` 模型）。
- `issues.py` 完整收录 §6.6 与验收 C1 的全部错误码（含 V1/V2/V3/V4/LOAD/TEXT/CATALOG/RELEASE/FAULT 层）、`Issue.layer` 增 `CATALOG`/`RELEASE`、`TraceStep` 增 `entry_context: EntryContext | None = None`、`Report` 增 `stats_missing: list[tuple[str, str]] = []`；V2 首错顺序按 §6.6 追加 `E_ACT_FIELD`、`E_OFFSET_DEF`、`E_TERMINAL_TAGS`。

### 1.5 元层模型与发行投影（C0-v2 §8、§9；验收 B1、B2、E2）
- 新增 `src/aimud/contracts/meta.py`：`CatalogItem`、`Catalog`（含 §5.5 与验收 B1 合法域校验）、`ItemInstance`、`Profile`、`SettlementSummary`、`World`、`RunSave`、`HeirSpec`、`Background`、`MetaConfig`（含默认值常量，按 `L1-meta-layer-and-product.md` §5.5 冻结）、纯函数 `rating(profile)` 与 `score(ending_type, meta, key_seen, key_total, difficulty, first, config) -> int`（严格有理数 + 半数进位四舍五入）。
- 新增 `src/aimud/contracts/play.py`：`PlayScenario`（白名单剥离 `truth`、`archetype_data`、`narration_seed`、`spoiler_terms`、`fact_refs`、`note` 等，满足 `RunnableScenario`）、`PlayPackage`、`project_for_play(frozen)`、`load_play_package(json_text)`（校验全载荷哈希与 `key_knowledge_ids` 派生合法性，见验收 E2）。

### 1.6 规模档与发行指标注册表（C0-v2 §11、§12.1）
- 更新 `ScaleConfig` 与冻结常量 `SMALL_SCALE`、`MEDIUM_SCALE`、`ACTS_TEST_SCALE`（删除 `LARGE_SCALE`）。
- 在 `config.py` 实现发行指标注册表与 `release_metrics_config(scale_tier, difficulty, rules_version)`（含难度对 `informed_true_rate`、`luck_dependency` 的显式覆盖），并支持精确有理数阈值解析。

### 1.7 1.0 → 2.0 迁移（C0-v2 §0.1；验收 A1）
- 新增 `src/aimud/contracts/migrations/`：`MigrationSupplement`、`MigrationResult`、`migrate_v1_to_v2(...)`（纯函数，无文件写入；严格校验补录键集合、重复 JSON 键、未知字段、`scenario_id`/`source_sha256`、`text_overrides` 越界与重复；合幕、补字段、配置机械转换、拒绝不可迁移输入）。

## 2. 验收标准
1. **A1（迁移）**：用 `fixtures/micro/migration_v2.json` 与 `fixtures/handwritten/migration_v2.json` 对两份 1.0 剧本执行 `migrate_v1_to_v2` 成功，写盘再读入与内存对象相等；故意加未知键、重复 JSON 键、缺 journal、重复/越界 `text_overrides`、错 `source_sha256`、超 `SEED_MAX` 种子、旧 `large` 档，均报 `E_SCHEMA` / 明确错误且不产出结果。
2. **A2（规范序列化）**：无序集合按元素 JCS 字节升序排序、重复元素报错；U+E000 与 U+10000 混排金样测试通过；跨进程字节金样一致；拒绝布尔代整数、NaN、无穷；版本号 `02.0`、`2.00`、全角数字、末尾换行均被拒绝。
3. **B1 / B2（目录与世界模型合法域）**：验收清单 B1、B2 中全部反例（长度 7 的 XP 表、负背景增量、实例重复归属、重复角色 ID、passive 带 uses、consumable 越界等）均在模型校验层拒绝。
4. **C1（错误码总表）**：全部 V1/V2 错误码均有正例 + 反例测试并断言 `PydanticCustomError.type` 与 V2 首错顺序。
5. **E2（发行投影）**：`PlayScenario` 不含任何剥离字段且满足 `RunnableScenario`；篡改 `key_knowledge_ids` 后重算包哈希，加载被拒。
6. `score()` 纯函数覆盖表内每一行与半数进位边界（如 `65 * 10% = 6.5 -> 7`）；`schema_export` 快照已更新。
7. 命令全绿：
   - `uv run pytest tests/contracts`
   - `uv run ruff check src/aimud/contracts tests/contracts`
   - `uv run ruff format --check src/aimud/contracts tests/contracts`
   - `uv run mypy --strict src/aimud/contracts`

## 3. 交付物
代码 + 单元测试 + 更新的 JSON Schema 快照 + 简短说明（含任何发现的契约边界问题）。
