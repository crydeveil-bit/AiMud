# T-C0 完成报告：契约包 + 工程初始化 + 微型夹具 F1

- L2：T-C0 子会话（Opus）；编码：3 个 Sonnet 子代理（A 模型层、B 状态与签名、C 夹具 F1），A 返工 1 次（配置模型的非负约束）。
- 依据：`docs/design/C0-contracts-spec.md` v1.0-rc2；任务书 `docs/tasks/phase0/T-C0-contracts.md`。
- 环境：本机原先没有 uv 与 Python 3.12，L2 用 `pip install --user uv` 安装 uv 0.13.14，再用 `uv python install 3.12` 装上 CPython 3.12.16。

## 1. 交付清单

**工程**：`pyproject.toml`（依赖按总览第 2.2 节一次写全：pydantic≥2.7、rfc8785；dev：pytest、hypothesis、ruff、mypy；配置了 ruff、mypy strict + pydantic 插件、pytest `testpaths=["tests"]`）、`uv.lock`、`.python-version`、`README.md`、`src/aimud/__init__.py`。`.gitignore` 未改。

**契约包** `src/aimud/contracts/`（C0 第 1.2 节的结构）：
`constants.py ids.py enums.py conditions.py effects.py text.py truth.py qualities.py scenario.py freeze.py state.py oracle.py interpreter_api.py analysis.py issues.py config.py simulation.py pipeline.py patch.py schema_export.py archetypes/__init__.py archetypes/investigation.py`

**测试** `tests/contracts/`：`conftest.py`（最小合法剧本构造器）、`test_v1_v2.py test_conditions.py test_text.py test_ids.py test_investigation.py test_is_display.py test_freeze.py test_schema_export.py test_config.py test_issues.py test_models_misc.py test_state.py test_signatures.py test_fixture_micro.py`，快照 `snapshots/*.schema.json`（5 个；`UPDATE_SNAPSHOTS=1` 重写）。

**夹具 F1** `fixtures/micro/`：`scenario.json`（望乡站：3 normal + 1 interrupt 场景、22 行为、9 事件、2 幕）、`scale.json`、`metrics.json`、`README.md`（覆盖表逐行对应任务书第 3 节；元素用途表；五条预期路径；关键知识与独立途径表）。

## 2. 验收标准逐条结果

| # | 标准 | 结果 |
|---|---|---|
| 1 | C0 第 15 节 1–8 | 通过，见下表 |
| 2 | 每个 V1/V2 码正例 + 反例，断言 `type` | 通过。`test_v1_v2.py` 用参数化表覆盖 13 个码及其各子条件（如 E_TIER_DEF 6 个子条件、E_ID_FORMAT 的全局/局部/AC 必须局部/超长/错前缀、E_TEXT_CHARS 的 `\t \r \x00 \x7f \x85` 与合法 `\n`）；另测 V2 顺序（Action：E_OUTCOME_KEYS 先于 E_DISPLAY_DEF；Event：E_EVENT_DEF 先于 E_EFFECT_AFTER_END） |
| 3 | 纯函数测试 | 通过。`referenced_ids`、`knowledge_polarity`、`structurally_equal`、`text_slot_id`、`build_index`、全部位掩码辅助（`knowledge_mask`∘`knowledge_set` 往返，含 hypothesis 随机子集与全部掩码穷举）、`logical_key`（仅 visited 不同 → 相等；逐字段不同 → 不等）、`logical_key_bytes`（打乱各类变量声明顺序后字节相同）、`completed_ticks`（含超 ticks 截断）、`cur_act`（打断中取返回点的幕）、`derivable`（多 support_set、多层、需多轮的逆序声明、不动点）、`key_knowledge`（两部分分别测、负极性/双重否定/非主线进度/事件条件）、`is_display`（每个条件逐一破坏） |
| 4 | 哈希 | 通过。两次哈希相同；改任一文本字符哈希改变；规范化与键顺序无关；`load_frozen` 对篡改文件抛 `ScenarioLoadError(code=E_HASH_MISMATCH)` |
| 5 | JSON Schema 快照 | 通过（`test_schema_export.py`；CLI 也测） |
| 6 | F1 可读入；README 覆盖表逐项对应 | 通过。`test_fixture_micro.py` 13 项：三个 JSON 读入 + 覆盖表逐项结构断言 + 引用自查 |
| 7 | pytest / ruff / mypy | 通过（输出见下） |

C0 第 15 节：

| # | 内容 | 结果 |
|---|---|---|
| 1 | 第 1–13 节全部模型、常量、枚举、ID、Protocol、签名；I/O 模型 frozen + forbid；State 为 frozen slots dataclass | 通过（`test_models_misc.py`、`test_state.py`、`test_signatures.py` 断言字段名与顺序同 C0） |
| 2 | V1/V2 正反例断言错误码 | 通过 |
| 3 | 纯函数单测 | 通过 |
| 4 | schema_export + 快照 | 通过 |
| 5 | 签名文件不含实现 | 通过（`test_signatures.py` 用 `ast` 断言四个文件顶层无 `def`、Protocol 方法体只有 `...`） |
| 6 | 错误码集中于 issues.py | 通过（`test_issues.py` 按 C0 12.1 手抄清单比对） |
| 7 | 不依赖 LLM、网络、文件系统 | 通过（grep：除 `schema_export.py` 外无 `open(`/`pathlib`/网络库） |
| 8 | 第 14 节可导入的草案 | 通过（导入 + mypy strict） |

命令输出摘要（L2 亲自复跑）：

```
uv run pytest tests/contracts            → 464 passed in 2.44s
uv run ruff check src tests              → All checks passed!
uv run ruff format --check src tests     → 39 files already formatted
uv run mypy --strict src/aimud/contracts → Success: no issues found in 23 source files
uv run python -m aimud.contracts.schema_export <dir> → 写出 FrozenScenario / MetricsConfig / Report / ScaleConfig / Scenario 五个 .schema.json
```

## 3. 契约问题（请 L1 裁定）

均未阻塞交付：每项都按下面写的"当前实现"先落地，改起来局部、可逆。

1. **E_SCHEMA 的口径（第 1.1、12.1 节）**。C0 说 V1 错误的 `type` 就是错误码，又说 E_SCHEMA = "其他 Pydantic 类型错误"。Pydantic 内建错误（`missing`、`int_parsing`、`extra_forbidden`、`union_tag_invalid`、`too_short`、`greater_than_equal` 等）的 `type` 是内建名，不是 `E_SCHEMA`。
   - **当前实现**：不改写内建错误；约定 M2 把 `type` 不在 `issues.ALL_CODES` 中的错误一律映射为 `E_SCHEMA`。测试按此断言。
   - **建议**：C0 写明这条映射，并在 `issues.py` 增加 `issue_code_for(error_type: str) -> str`，免得 M2、M11 各写一套。
2. **H 函数无归属**。`H(...)` 同时用于第 8.9 节（G5.5 打乱候选，`H(meta.seed, cp.id)`）与第 13.5 节（M3 随机流，定义为 SHA-256 前 8 字节大端、参数以 `|` 连接）。C0 第 1.2 节没把它列为 C0 实现的纯函数，第 8.9 节也没说用的是同一个 H。
   - **当前实现**：未实现。
   - **建议**：由 C0 统一实现 `stable_hash(*parts) -> int`。
3. **`E_DISPLAY_DEF` 的"⇔"**。`is_display` 的定义本身含 `time_cost == 0`，所以"`time_cost == 0` ⇔ `is_display`"实际只约束一个方向：`time_cost == 0` 时必须满足纯展示的其余条件。`time_cost > 0` 而其余条件都像展示的行为是合法的非展示行为。
   - **当前实现**：按字面。请确认这是本意。
4. **跨层的 V2 顺序**。第 1.1 节"同一对象按 V2 表顺序只报第一条"没覆盖嵌套。
   - **当前实现**：Pydantic 先校验子模型，所以 `OutcomeBlock` 的 E_EFFECT_AFTER_END 先于外层 `Action` 的 E_OUTCOME_KEYS 报出；已有测试固定这一行为。
5. **事件不是判别联合**。第 1 节说"事件按 kind 判别"，第 8.6 节却是带 `kind` 字段的单一 `Event` 模型，配合 V2 `E_EVENT_DEF`。
   - **当前实现**：按第 8.6 节。建议修改第 1 节的措辞。
6. **"每幕"的预算**。medium / large 的 `max_irreversible_flags`、`max_effectful_once`、`state_budget` 标注"每幕"，但 `ScaleConfig` 没有字段表达"每幕"。
   - **当前实现**：只写数值。M2 在 Phase 3 前需要 L1 定口径。
7. **`RequirementTag.description` 无内容**。第 13.3 节表中只有 name。
   - **当前实现**：`REQUIREMENT_TAGS` 的 description 为空串。
8. **可选字段没有默认值**。C0 只给 `is_doom_omen`、`FlagDef.initial`、`ProgressDef.min` 写了默认值，所以 `enabled_when`、`check`、`when`、`trigger_mode`、`TextVariant.when`、`Fact.time` 等在 JSON 中都必须显式写 `null`。
   - **当前实现**：按字面，全部必填。若想方便手写，请 L1 明确哪些字段默认 None。注意这会改变哈希输入，因为序列化用了 `exclude_defaults=False`，默认值也会写进规范化 JSON。
9. **第 14 节草案字段**。`EndingDecl`、`TickPlan`、`SurvivalPlan`、`SceneSkeleton`、`SceneContract`、budgets、`AddQuality.definition` 等的字段 C0 未给出，由实现者拟了最小草案，docstring 已标注"草案，Phase 1 前由 L1 复审"。不属于 v1.0.0 冻结范围，Phase 1 复审时可整体重写。

## 4. C0 写了但实现时做的解释性选择（供 L1 确认）

完整决定记录在 L2 的决定单 D1–D12（摘要如下）。

| # | 选择 | 理由 |
|---|---|---|
| 1 | 第 4 节枚举用 `StrEnum`；C0 内联的字面量（`TieredDef.kind`、`ChoicePoint.stage`、`Issue.layer`、`MetricThreshold.kind`、`InvestigationData.archetype`）用 `Literal` | JSON 值即字符串；类型检查友好 |
| 2 | `RequirementTagId` = 8 值 `Literal` + 前置校验：不在表中报 **E_CHECK_DEF**（不是 E_ID_FORMAT），在 `RequirementTag.id` 中同样如此 | 第 12.1 节把它归入 E_CHECK_DEF |
| 3 | ID 类型用自定义校验器而不是 `Field(pattern=)`，使错误码为 E_ID_FORMAT；JSON Schema 仍带 `pattern`。超长也报 E_ID_FORMAT。可局部前缀（KN PG FL EV OV）两种形式都接受，AC 只接受局部形式 | 第 3 节 |
| 4 | 组合 ID 类型 `TieredId`（CS/DP）、`SupportItemId`（KN/CN） | 避免联合类型重复报错 |
| 5 | E_TEXT_CHARS = Unicode 类别 `Cc` 中除 `\n` 以外的字符（U+0000–001F、U+007F–009F；`\t`、`\r` 非法；U+2028 等非 Cc 字符放行）；适用于所有自由文本字段（含 note、name、meta 各字符串、列表元素） | 第 1 节"C0 / C1 控制字符" |
| 6 | `Fact.attr` 不匹配报 E_SCHEMA（自定义） | 第 8.1 节只说 V1 |
| 7 | `narration_seed` 全为空白也算空（E_SEED_EMPTY） | "非空"取实质意义 |
| 8 | 所有 int 默认非负（含 `ProgressDef.min`、`ScaleConfig`、`MetricsConfig`）；只有 `add_progress.delta` 可负 | 第 1 节"整数一律非负，除非另行注明" |
| 9 | 运行期结构用 frozen slots dataclass：`State`、`ActorState`、三种 Query、`MenuItem`、`StepLog`、`StepResult`、`Branch`、`Edge`、`Analysis`、`TextUsage`、`PathUsage`、`RunRecord`；`RunContext` 可变；`ScenarioIndex` 为 frozen dataclass。Pydantic 只用于需读写文件的模型（含 `Issue`、`Report`、配置） | 第 1 节"I/O 模型 vs 运行期模型"；这些结构 C0 没指明种类 |
| 10 | 只有签名的函数用 `Protocol.__call__` 表达（如 `StepFn`、`SuccessorsFn`、`SimulateFn`），另给 `InterpreterModule` Protocol，M1 可写 `_check: InterpreterModule = aimud.interpreter` 让 mypy 核对模块签名；第 11.3 节的签名放在 `interpreter_api.py` | 契约文件不得含实现，又要可被类型检查 |
| 11 | `ScenarioFault(code, message, refs=(), trace=())`；`ScenarioLoadError(code, message)` 放 `freeze.py`；`IllegalAction` 无额外字段 | C0 只列了属性 |
| 12 | `text_slot_id(kind, owner, outcome=None)`，kind ∈ label/outcome/event/first_visit/revisit/overlay/ending；参数不合法抛 ValueError | 第 7 节只给了格式表，没给签名 |
| 13 | `initial_state`、`select_variant`、`active_overlays` 只作为 M1 的签名，不在 C0 实现 | 第 1.2 节的 C0 实现清单不含它们 |
| 14 | `ScenarioIndex` 额外字段 `scene_act`、`act_order`（供 `cur_act` 与 M1 的 F_ACT_BACKWARD）；`pos` 是跨种类的单一表，重复 ID 抛 ValueError；`once_action_ids` 按场景声明顺序再按行为顺序 | 第 9.3 节说"ScenarioIndex 保存场景到幕的映射" |
| 15 | `LogicalKey = tuple[Any, ...]`；`logical_key_bytes` 的 JSON 形如 `{scene, return_scene, step, knowledge:[排序ID], progress:{id:v}, items, flags, tiers, used:[...], fired:[...], edge_prev:{id:b}, ended}`，经 RFC 8785 编码 | 第 9.1 节只写了"展开为排序后的 ID 列表再规范化" |
| 16 | `Report.passed` 是普通 property，不参与序列化 | 避免 extra=forbid 下无法回读 |
| 17 | JSON Schema 用 `mode="validation"` 导出；文件名 `<Model>.schema.json`，`sort_keys`、`indent=2`、LF | — |
| 18 | `SMALL_METRICS` 收录第 13.2 节全部 14 行；"待定"与"—"都写 None（`route_diversity`、`mid_divergence`、`timeout_silent_turns` 因此没有任何界限）；只提供 small 的指标常量，medium / large 只有 `ScaleConfig` 占位 | 任务书"medium / large 也按表提供占位常量"指第 13.1 节的表 |
| 19 | `issues.py` 额外提供分层 frozenset（`V1_CODES` … `ALL_CODES`、`PATCH_CODES`）和 `metric_code(name, hard)`；`enums.py` 额外提供 `OUTCOME_ORDER`、`NON_FAILURE_ENDING_TYPES`；`constants.py` 额外提供 `SCHEMA_VERSION`、`ContractModel` 基类、`NonNegInt`；`ids.py` 额外提供 `id_prefix`、`is_local_id`、`local_scene_slug`、`scene_slug` | 便于下游不写字面量；都是纯增量 |
| 20 | `key_knowledge` 第 1 部分遇到不存在的结论 ID 时静默跳过（属于 V3 问题） | 契约函数不做 V3 |
| 21 | `derivable` 按"`KN_` 前缀为知识，否则为结论"区分 support_set 元素 | ID 前缀已由 `SupportItemId` 保证 |

## 4.1 已知局限与建议

- **F1 只保证了 V1/V2**。
  - 结构由 L2 按 C0 的 V3 规则逐条设计：恒可用行为、打断出口、局部作用域、抉择点同构与消耗、极性、时钟、跨档引用、独立途径。
  - 测试只自查了 ID 唯一与引用存在。timeline 无环、事实不冲突只做了手工核对。
  - 按任务书，V3/V4 的符合性由 T-M2 确认，此后 `fixtures/micro/` 归 T-M2 维护。
- **F1 刻意放宽了规模**。`scale.json` 的 `max_effectful_once` 为 16，因为 F1 有 15 个有效果的 once 行为，超过 small 档的 12。
- **测试依赖 conftest 私有名**。`test_state.py` 为了在 hypothesis 用例中拿到构造器，导入了 `conftest._BUILDERS`，conftest 改名时需同步。
- **uv 不在 PATH 上**。全路径为 `%APPDATA%\Python\Python311\Scripts\uv.exe`，后续子会话可直接用全路径，或把它加入 PATH。

## 5. rc3 更新（C0 v1.0-rc3，L1 提交 a7cd1fc）

按 L1 对第 3 节 9 个契约问题的裁定（C0 第 18 节）更新实现，编码由 1 个 Sonnet 子代理完成，L2 审核并复跑。

| # | 裁定 | 实现 |
|---|---|---|
| 1 | `issue_code_for` | `issues.py` 新增 `issue_code_for(error_type) -> str`：在 `ALL_CODES` 中原样返回，否则 `E_SCHEMA`。`test_issues.py` 参数化测试；`test_v1_v2.py` 的 E_SCHEMA 反例都补了映射断言 |
| 2 | `stable_hash` | 新增 `hashing.py`：`stable_hash(*parts: str \| int) -> int`。`test_hashing.py` 含已知值（L2 独立用 hashlib 复核）：`stable_hash(42, "CP_well") = 16759851666775795376`、`stable_hash("a", 1) = 16088270529115459560`、`stable_hash(20261211, "greedy", 0, "p") = 11263111945761843656`；另测 int 与 str 等价、范围 [0, 2⁶⁴)、顺序敏感、零参数 |
| 3 | 默认值 | Pydantic I/O 模型中所有 `X \| None` 字段默认 `None`（`Action.enabled_when/check`、`Event.when/trigger_mode`、`TextVariant.when`、`Fact.time`、`Issue.trace`、`MetricThreshold.min/max`，以及草案 `LayerEnvelope.prompt_version/model_id`、`TickPlan.event`）；`cost_tags`、`disposition_tags`、`tags`、`aliases`、`cross_events` 默认空列表。新增 `test_defaults.py`：逐字段省略即得默认值；省略版与完整版 JSON 的 `canonical_bytes` 和 `scenario_sha256` 相同，序列化结果仍含这些键；F1 哈希与改动前相同（`3a932e3d…665e`，L2 改动前独立算出并核对）。JSON Schema 快照已重写，diff 只是这些字段移出 `required` 并带 `default` |
| 4 | 检定标签 description | `REQUIREMENT_TAGS` 按第 13.3 节逐字填写，`test_config.py` 逐字比对 |
| 5 | 嵌套报错顺序 | 原测试保留，docstring 注明"C0 rc3 第 1.1 节规定" |
| 6 | F1 精简 | 未精简（可选项）；哈希不变已由测试保证 |
| 3、6、9（其余） | 确认本意 / 措辞修正 / Phase 3 或 Phase 1 前再定 | 无需改代码 |

**L2 的范围判断**：默认值规则只用于 Pydantic I/O 模型，没有用在运行期 dataclass（`State.return_scene`、`StepLog.ended`、`Branch.result/fault`、`Edge.ended`、`RunRecord.ending`）。理由：
- 这些 dataclass 字段在 C0 中按固定顺序声明，加默认值会迫使其后字段也带默认值或调整顺序；
- 它们不读写 JSON，不涉及"手写方便"。

若 L1 要求它们也带默认值，需先调整 C0 中的字段顺序。

**复跑结果**（L2）：

```
uv run pytest                            → 492 passed in 2.49s
uv run ruff check src tests              → All checks passed!
uv run ruff format --check src tests     → 42 files already formatted
uv run mypy --strict src/aimud/contracts → Success: no issues found in 24 source files
```

## 6. Phase 0 校准更新（C0 提交 5832e4d，第 13.1、19 节）

| 项 | 实现 |
|---|---|
| `ScaleConfig.max_reversible_flags: NonNegInt` | 紧跟 `max_irreversible_flags` 声明，无默认值（与同类字段一致） |
| `SMALL_SCALE` | `max_reversible_flags = 4`；`max_total_steps` 30 → 24 |
| `MEDIUM_SCALE` / `LARGE_SCALE` | `max_reversible_flags = 4`（占位，"每幕"口径仍待 Phase 3 前补充） |
| `fixtures/micro/scale.json` | 加 `"max_reversible_flags": 4`（F1 有 3 个可逆 flag：`FL_lamp_lit`、`FL_burned`、`FL_bell_rung`） |
| 测试 | `test_config.py`：第 13.1 表逐项比对含新字段与 24；缺字段报 `missing`、负数报内建错误、字段位置紧跟 `max_irreversible_flags`。`test_fixture_micro.py`：F1 可逆 flag 数 ≤ scale.json 上限。`ScaleConfig` 快照重写（只新增该属性及 required 中一项） |

**复跑结果**（L2）：

```
uv run pytest tests/contracts            → 494 passed
uv run ruff check src tests              → All checks passed!
uv run ruff format --check src tests     → 101 files already formatted
uv run mypy --strict src/aimud/contracts → Success: no issues found in 24 source files
```

**全仓库 `uv run pytest -m "not slow"`：未通过，原因在其他模块的测试辅助代码，按指示未改动**：

- **5 个收集错误**，都是 pydantic `missing`，缺的是 `max_reversible_flags`：
  - `tests/validator/test_static.py` 经 `tests/validator/vstatic_helpers.py:30` 附近的 `SCALE`；
  - `tests/validator/test_core.py`、`test_analysis.py`、`test_properties.py`、`test_text_usage.py` 经 `tests/validator/vcore_helpers.py:38` 附近的 `PERMISSIVE_SCALE`。
  - 两处都是手写 `ScaleConfig(...)`，需由 T-M2 的维护者补上 `max_reversible_flags=...`。
- **其余测试**：带 `--continue-on-collection-errors` 时 924 passed、0 failed（子代理运行结果）。读取 `fixtures/micro/scale.json` 的测试（sim、validator 的 mutations 与 plugin 辅助、`test_check_cli.py`）不受影响。
- **bench 产物**：`bench/generated/*.scale.json`、`bench/results/_small_scale.json` 是改动前生成的，缺新字段，再次加载会校验失败；后者的 `max_total_steps` 仍是 30。`bench/scale_up.py` 从 F1 的 scale.json 派生，会自动带上新字段。
