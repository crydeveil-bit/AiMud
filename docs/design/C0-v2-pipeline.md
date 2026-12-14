# C0 契约 2.0 第 13 节：生成流水线契约（G0–G7）

> 状态：**已冻结（2026-12-13，L1 审签，随 Phase 1A 启动）**。日期：2026-12-13。作者：L1。
> 定位：本文件取代 `C0-contracts-spec.md` 第 14 节与 `C0-v2-meta-and-acts.md` 第 13 节草案，作为 `src/aimud/contracts/pipeline.py`、`patch.py`、`llm.py` 以及 Phase 1A 全部生成模块（M4–M10、M12a）的唯一契约依据。
> **红线不变**：运行时零 LLM；LLM 只在编译期生成与审校；结构、拓扑、可达性与引用由代码决定；任何修改都必须重新通过静态校验与硬门禁；禁止在未冻结结构前生成正文。

---

## 1. 通用约定与检查点

- 所有流水线 I/O 模型继承 `ContractModel`（`frozen=True, extra="forbid"`），遵循 `C0-v2-meta-and-acts.md` 第 1.1 节的整数域（`[-SEED_MAX, SEED_MAX]`）、无序集合 JCS 字节排序与非有限浮点拒绝规则。
- **按内容哈希做检查点**：每个阶段写为纯函数（LLM 调用通过注入的 `LLMClient` 完成），产出装入 `LayerEnvelope[T]` 后持久化为只读 JSON；下层只接收上层已冻结的 `LayerEnvelope` 并把上层 `content_hash` 写入 `parents`。

```python
Layer = Literal["G0", "G1", "G2", "G3", "G4", "G5", "G5.5", "G6", "G7"]

class LayerEnvelope(BaseModel, Generic[T]):
    layer: Layer
    content: T
    content_hash: Digest               # SHA-256(JCS(content))
    parents: list[Digest]              # 上游 LayerEnvelope.content_hash，按依赖声明顺序
    prompt_version: str | None = None  # 纯代码层为 None；LLM 层必填（如 "G1/truth.v1"）
    model_id: str | None = None        # 纯代码层为 None；LLM 层填实际模型标识
    created_at: Timestamp              # ISO-8601 UTC
```

- **提示词版本规范**：全部提示词存放在仓库 `prompts/<layer>/<name>.v<N>.md`（UTF-8），禁止把长提示词硬编码在 Python 源码中；修改提示词即升 `<N>`，并记入 `Provenance.prompt_versions`。

---

## 2. M4 统一 LLM 封装契约（`contracts/llm.py`）

M4 将模型厂商隔离在薄封装层之后，禁止任何上游或下游模块直接调用厂商 SDK。

```python
ModelTier = Literal["strong", "mid", "light"]

class ProviderEndpoint(ContractModel):
    adapter: Literal["openai_compatible", "anthropic"]
    base_url: Text                     # 如 https://api.openai.com/v1 或自定义中转地址
    api_key_env: StableKey             # 环境变量名（绝不直接写密钥）
    model_id: StableKey
    input_usd_per_mtok: FiniteFloat    # 用于本地估算 cost_usd
    output_usd_per_mtok: FiniteFloat
    cache_read_usd_per_mtok: FiniteFloat = 0.0
    timeout_sec: PositiveInt = 120

class LLMConfig(ContractModel):
    """本地模型路由配置（默认读取 llm_config.json，不提交密钥）。"""
    tiers: dict[ModelTier, ProviderEndpoint]
    run_budget_usd: FiniteFloat        # 单副本编译预算上限；超限触发 BudgetLimitExceeded
    batch_budget_usd: FiniteFloat      # 批量生成总预算上限
    log_dir: Text = "logs/llm"         # 本地 JSONL 调用日志目录

class LLMCallLog(ContractModel):
    call_id: StableKey
    run_id: StableKey                  # 本次剧本编译任务 ID
    layer: Layer
    tier: ModelTier
    provider: StableKey
    model_id: StableKey
    prompt_version: StableKey
    attempt: PositiveInt               # 1..max_retries+1
    input_tokens: NonNegInt
    output_tokens: NonNegInt
    cache_read_tokens: NonNegInt = 0
    cost_usd: FiniteFloat              # >= 0
    latency_ms: NonNegInt
    status: Literal["ok", "schema_retry", "error", "budget_abort"]
    error_summary: Text = ""
    timestamp: Timestamp

class LLMResponse(BaseModel, Generic[T]):
    parsed: T
    model_id: StableKey
    provider: StableKey
    prompt_version: StableKey
    attempts: PositiveInt
    total_cost_usd: FiniteFloat
    total_latency_ms: NonNegInt
    logs: tuple[LLMCallLog, ...]

class BudgetLimitExceeded(Exception):
    """本次编译累计费用超过预算上限时抛出；编排器须保存当前检查点后中止。"""
```

**接口（Protocol）**：

```python
class LLMClient(Protocol):
    def generate_structured(
        self,
        schema: type[T],
        *,
        run_id: str,
        layer: Layer,
        tier: ModelTier,
        system_prompt: str,
        user_prompt: str,
        prompt_version: str,
        max_retries: int = 3,
        temperature: float | None = None,
    ) -> LLMResponse[T]: ...
```

**写死的行为约束**：
1. **L0 结构化重试**：调用厂商原生结构化输出 / 工具调用并用 `schema.model_validate(...)` 校验；失败时把 Pydantic 错误路径与错误码回喂重试，最多重试 `max_retries`（默认 3）次，总计最多 `max_retries + 1` 次尝试。每次尝试都写一条 `LLMCallLog` 到本地 JSONL。
2. **预算熔断与原子预占（2026-12-14 L1 裁定修订）**：M4 维护单次 `run_id` 与批次累计费用；发起下一次调用前按保守上界原子预占预算，若累计已用加预占超出预算上限，立即抛 `BudgetLimitExceeded`（写一条 `status="budget_abort"` 日志）；网络请求应在全局批次锁外执行以支持受控并发，返回后按实结算（传输中断无用量时记待核敞口）。**预算中止必须留在批量通过率分母中。**
3. **双适配器与无硬编码密钥**：M4 内置 `openai_compatible`（覆盖 OpenAI、DeepSeek、各类中转站与本地服务）与 `anthropic` 原生双适配器；密钥仅从 `ProviderEndpoint.api_key_env` 指定的环境变量读取，禁止出现在代码、配置文件或日志中。测试环境注入确定性 `FakeLLMClient`，不发起真实网络请求。
4. **模型分层默认映射**（通过配置注入，可在不改代码时更换厂商）：
   - `strong`：G1 真相圣经、G2 宏观结构、M9 Critic；
   - `mid`：G3 语义填充、G4 场景展开、G5 叠加层、G6 全量文本渲染、M8 补丁修复、M12a 盲测推理；
   - `light`：M12a 未声明可交互实体抽取、语义防剧透。

---

## 3. 结构版与全文版分离（解决 N29，写死）

G5.5 合并与结构校验时，正文与笔记本条目尚未由 G6 生成。为防止未渲染占位文本混入发行产物，契约明确划分**结构态**与**完整态**：

1. **结构态模型**（`StructuralScenario` 及子模型 `DraftKnowledgeDef`、`DraftAction`、`DraftOutcomeBlock`、`DraftEvent`、`DraftScene`、`DraftEnding`、`DraftSceneOverlay`、`DraftCodexPlan`）：
   - 全部 `narration_seed` 必填非空；
   - 全部正文位（`TextVariant.text`、`SceneOverlay.text`、`KnowledgeDef.journal`、`CodexEntry.title/text`）为 `None`（不要求正文存在，仅保留变体的 `when` 条件列表结构 `DraftVariant(when: Condition | None, seed: NarrationSeed)`）。
   - `StructuralScenario` **不能**传给 `freeze()` 或 `project_for_play()`（类型层直接隔离）。
2. **结构预览物化**（纯函数 `materialize_structural_preview(structural: StructuralScenario) -> Scenario`，C0 实现）：
   - 为每个未渲染的 `DraftVariant`、`SceneOverlay`、`journal`、`CodexEntry` 填入确定性、带保留前缀的不可发行占位串：
     - 普通文本位：`f"[DRAFT:{slot}#{variant_index}]"`（截断至该文本位字数上限内，确保不触发 V1 长度错）；
     - 笔记本：`f"[DRAFT:{knowledge_id}]"`（≤ 60 字）；
     - 档案：`title = f"[DRAFT:{codex_id}]"`，`text = f"[DRAFT:{codex_id}/text]"`。
   - **硬防线**：`freeze()` 与 `project_for_play()` 拒绝任何文本位或 `journal`/`codex` 含有 `"[DRAFT:"` 前缀的 `Scenario`（报 `E_DRAFT_TEXT`，layer `RELEASE`）。
   - 由此，G5.5 可以直接把 `materialize_structural_preview` 的输出交给现有的 M2 `validate` 与 M3 `check(..., full_text=False)`，与全文阶段共用 **100% 同一套**解释器、校验器与模拟代码，零语义分叉。
3. **全文装配**（纯函数 `assemble_scenario(structural: StructuralScenario, bundle: TextRenderBundle) -> Scenario`，C0 实现）：
   - 按 `text_slot_id` + `variant_index`、知识 ID、档案 ID、幕 ID 一一填充全部正文；缺失任一文本位或存在多余键即报错（`E_RENDER_INCOMPLETE`）；
   - 填充后的 `Scenario` 经完整 V1/V2 校验；不得改变任何结构字段（条件、效果、tags、ID、顺序、幕钟、抉择点），由代码校验 `strip_texts(assembled) == structural` 强保证。

---

## 4. 各层产物契约（`contracts/pipeline.py`）

### 4.1 G0：规格与种子（M5，纯代码）

```python
class ContentPrefs(ContractModel):
    banned_motifs: list[Text] = []     # 用户内容边界（禁用母题或元素）
    banned_elements: list[Text] = []

class RecentSeedTuple(ContractModel):
    genre_shell: Text
    anomaly_nature: Text
    emotional_motif: Text

class GenSpec(ContractModel):
    scale: Literal[ScaleTier.small, ScaleTier.medium]
    archetype: Archetype = Archetype.investigation
    difficulty: Difficulty
    seed: SafeSeed                     # 0..SEED_MAX
    world_anchors: list[Text] = Field(default_factory=list, max_length=2)
    content_prefs: ContentPrefs = ContentPrefs()
    catalog_version: StableKey         # 锁定冻结目录版本
    banned_fingerprints: list[Digest] = []
    recent_tuples: list[RecentSeedTuple] = []

class SeedCard(ContractModel):
    genre_shell: Text
    anomaly_nature: Text
    info_gap_structure: Text
    spatial_structure: Literal["linear", "hub_spoke", "ring", "layered", "open"]
    emotional_motif: Text
    banned_tropes: list[Text] = Field(min_length=2, max_length=3)
    difficulty: Difficulty
    world_anchors: list[Text] = Field(default_factory=list, max_length=2)
    fingerprint: Digest                # 结构指纹（SHA-256）
```

- **本层门禁**：固定 `seed` 下采样完全可复现；`fingerprint not in banned_fingerprints`；`(genre_shell, anomaly_nature, emotional_motif)` 不命中 `recent_tuples`（最多重采样固定次数，耗尽则报错并计入通过率分母）。

### 4.2 G1：真相圣经（M7a，强模型）

- **产物**：直接复用 `contracts/truth.py` 的 `Truth`。
- **本层代码门禁**：
  1. V1/V2 通过；
  2. 时间线无环（`E_TIMELINE_CYCLE`）；同一 `(entity, attr, time)` 无多值冲突（`E_FACT_CONFLICT`）；全部内部引用存在（`E_REF_MISSING`）；
  3. `spoiler_terms` 均为非空、去空白后长度 ≥ 2 的高区分度专有短语（禁止单字通用词）；
  4. 若 `GenSpec.world_anchors` 非空，对应锚点实体必须以固定锚点特征出现在 `Truth.entities` 中。

### 4.3 G2：宏观结构（M7a，强模型 + 代码）

```python
class EntrySlotPlan(ContractModel):
    slot_id: StableKey                 # G2 分配的入口槽名，G3 绑定到具体 SceneId
    purpose: Text

class TickPlan(ContractModel):
    tick: PositiveInt
    events: list[EventId] = Field(min_length=1)

class GlobalEventDraft(ContractModel):
    """G2 声明的全局条件/格/跨档事件草案；暂用 entry_slot 或待 G3 绑定的场景占位。"""
    id: EventId
    kind: EventKind
    act: ActId | None = None           # 全局条件/格事件必填；tier_cross 为 None
    when: Condition | None = None
    trigger_mode: TriggerMode | None = None
    effects: list[Effect]              # 跨幕换幕可先填目标幕，入口场景由 G3 绑定 entry_slot
    cost_tags: list[CostTag] = []
    disposition_tags: list[DispositionTag] = []
    is_doom_omen: bool = False
    narration_seed: NarrationSeed
    text_variants: list[DraftVariant] = Field(min_length=1)

class ActPlan(ContractModel):
    id: ActId
    order: NonNegInt
    time: TimeModel
    ticks: list[TickPlan]
    entry_slots: list[EntrySlotPlan] = Field(min_length=1)
    entry_offset: OffsetTable | None = None
    goal_seed: NarrationSeed
    interface_vars: list[str] = []     # <= ScaleConfig.max_interface_vars；终幕为空
    scene_budget: tuple[PositiveInt, PositiveInt]
    action_budget: tuple[PositiveInt, PositiveInt]

class EndingPlan(ContractModel):
    id: EndingId
    type: EndingType
    meta: EndingMeta
    brief: Text
    text_variants: list[DraftVariant] = Field(min_length=1)

class ChoicePointCandidatePlan(ContractModel):
    value: Text
    is_correct: bool
    consequence_note: Text

class ChoicePointPlan(ContractModel):
    id: ChoicePointId
    act: ActId                         # 所在幕（具体场景由 G3 落位）
    stage: Literal["mid", "final"]
    infer_from: list[ConclusionId] = Field(min_length=1)
    consume_flag: FlagId
    candidates: list[ChoicePointCandidatePlan] = Field(min_length=3)

class SurvivalStepPlan(ContractModel):
    act: ActId
    description: Text
    required_knowledge: list[KnowledgeId] = []
    uses_check: Literal[False] = False # 保底线严禁依赖必需检定

class SurvivalPlan(ContractModel):
    safe_endings: list[EndingId] = Field(min_length=1)
    steps: list[SurvivalStepPlan] = Field(min_length=1)

class CodexPlan(ContractModel):
    id: CodexId
    fact_refs: list[FactId] = Field(min_length=1)
    world_anchors: list[Text] = []
    unlock_on: list[EndingId] = Field(min_length=1)
    seed: NarrationSeed

class MacroPlan(ContractModel):
    title: Text
    acts: list[ActPlan] = Field(min_length=1)
    global_qualities: DraftQualities   # 全部全局变量（含档位与摘要知识）
    global_events: list[GlobalEventDraft]
    progress_spines: list[ProgressId] = []
    endings: list[EndingPlan] = Field(min_length=3)
    conclusions: list[Conclusion] = Field(min_length=1)
    choice_points: list[ChoicePointPlan] = Field(min_length=2)
    entry_hooks: list[EntryHook] = []
    codex_plans: list[CodexPlan] = []
    survival: SurvivalPlan
```

- **本层代码门禁**：
  1. 幕数、每幕格数/总步数、档位变量数、接口数、钩子数、抉择点数全部满足 `ScaleConfig`；
  2. 结论 DAG 无环，全部 `infer_from` 依赖的知识均已声明且符合幕作用域；
  3. 摘要知识静态规则（`E_SUMMARY_DEF`）与结局类型约束（`E_ENDING_META`）通过；
  4. 钩子在锁定 `Catalog` 中存在可携带见证（`E_HOOK_NO_WITNESS`）；
  5. **早期状态预算估算（静态门）**：检查每幕全局变量数、可逆 flag、知识位（小档/每幕经验软告警：知识位 > 10 或预期有效果 once > 6 时给出收缩提示）。

### 4.4 G3：场景骨架与场景合同（M7b，代码出骨架 + 中模型填语义）

- **分工写死（2026-12-14 L1 裁定修订，见 `docs/reports/live-compile-2026-12-14/L1-RULING-COMPILER-V2.md`）**：
  - **代码层**（固定种子可复现）：根据 `SeedCard.spatial_structure`、容量试算与谜题意图生成场景 ID 列表、幕内有向/多入口可达拓扑（`exits`）、可选打断场景槽位（每幕 0 或 1 个，不再强制每幕必有打断或普通场双向全连通；仅要求本幕全部 `normal` 场景从至少一个合法入口槽可达，允许中段抉择经 `advance_act` 进入下一幕不同入口并含独占支场后汇合）、入口槽绑定（`entry_slot -> SceneId`）、抉择点落位及独立途径分配。编译器可维护私有绑定索引，但严禁随 `PlayPackage` 下发。
  - **中模型层**：只为每个场景填充语义摘要（`summary`）、情绪节拍（`tone_beat`）、`related_facts`、`must_not_reveal` 与 `interactables` 白名单，**不得修改拓扑、出口或途径落位**。

```python
class ExitSpec(ContractModel):
    target_scene: SceneId
    gate_condition: Condition | None = None
    advances_act: ActId | None = None  # 若该出口为换幕动作，指明目标幕

class ProvideDuty(ContractModel):
    kind: Literal["knowledge", "item"]
    target_id: KnowledgeId | ItemId
    independent_group: NonNegInt       # 同目标不同 group 须满足独立途径定义
    survival_safe: bool = False        # True 表示属于保底生还线，须无检定或 fail-forward

class GateDuty(ContractModel):
    target_description: Text
    condition: Condition

class SceneBudgets(ContractModel):
    min_actions: PositiveInt
    max_actions: PositiveInt
    max_effectful_once: NonNegInt
    max_local_knowledge: NonNegInt
    max_local_flags: NonNegInt
    max_time_cost: PositiveInt
    allowed_tiered: list[TieredId]

class SceneContract(ContractModel):
    scene: SceneId
    act: ActId
    kind: SceneKind
    summary: Text
    exits: list[ExitSpec]
    related_facts: list[FactId]
    must_provide: list[ProvideDuty]
    must_gate: list[GateDuty] = []
    must_not_reveal: list[FactId] = []
    choice_points: list[ChoicePointId] = []
    budgets: SceneBudgets
    interactables: list[EntityId]
    expected_entry: Text               # 仅供上游提示，不作为强语义约束
    tone_beat: ToneBeat

class BoundMacroRefs(ContractModel):
    """G3 完成的入口槽绑定与全局事件场景引用补全。"""
    entry_slot_bindings: dict[str, SceneId]
    bound_global_events: list[DraftEvent]

class G3Artifact(ContractModel):
    contracts: list[SceneContract]
    bound_macro: BoundMacroRefs
```

### 4.5 G4：场景展开（M7c，中模型，按场景并行）

```python
class SceneExpansion(ContractModel):
    scene: SceneId
    first_visit_variants: list[DraftVariant] = Field(min_length=1)
    revisit_variants: list[DraftVariant] = Field(min_length=1)
    actions: list[DraftAction]
    local_events: list[DraftEvent] = []
    local_qualities: DraftQualities    # 仅允许本场景局部 ID
    choice_candidates: list[ChoiceCandidate] = []
```

- **本层代码门禁（按场景立即拦截）**：
  1. 合同履行：`exits`、`must_provide`（含 `survival_safe` 途径无必需检定）、`choice_points` 全部兑现；
  2. 局部 ID 前缀匹配本场景 slug；引用符合幕作用域与极性规则；
  3. 未超 `SceneBudgets`；normal 场景至少 1 个恒可用行为，interrupt 场景行为以合法退出收尾且有恒可用 `exit_interrupt`。

### 4.6 G5：横切叠加层（M7c，中模型，并行）

```python
class LabelVariantPatch(ContractModel):
    action: ActionId
    variants: list[DraftVariant] = Field(min_length=1)  # 仅条件变体（when 非 None），插入 default 之前

class DraftSceneOverlay(ContractModel):
    id: OverlayId
    scene: SceneId
    when: Condition
    order: NonNegInt
    narration_seed: NarrationSeed

class OverlayArtifact(ContractModel):
    label_variants: list[LabelVariantPatch] = []
    scene_overlays: list[DraftSceneOverlay] = []
```

- **本层门禁**：只引用已存在的 `ActionId` / `SceneId` / 变量 ID；不修改 G4 产物；全部变体与叠加段符合幕作用域。

### 4.7 G5.5：结构合并与硬校验（M10，纯代码）

- **合并顺序（写死，继承 C0 §14.6）**：
  1. `Qualities`：全局在前（MacroPlan 顺序），局部按 `scenes` 声明顺序在后；
  2. `events`：全局事件在前（MacroPlan 顺序），局部事件按 `scenes` 声明顺序在后；
  3. `label_variants`：按 `OverlayArtifact` 顺序插在对应 `Action.label` 的 `default` 项之前；
  4. 抉择点候选：对每个 `ChoicePoint`，按 `stable_hash(meta.seed, cp.id)` 确定性打乱其在 `scene.actions` 中的相对位置，非候选行为位置不动。
- **G5.5 门禁**：`materialize_structural_preview` → M2 `validate`（全量 V1–V4、多开局、三重预算、分幕性质、调查插件 §6.5）+ M3 `check(..., full_text=False)`（角色矩阵 + 除 `turn_chars_p95` 外的全部硬指标）。未通过转 M8 结构修复（L1–L4）；通过后**冻结结构 `LayerEnvelope[StructuralScenario]`**。

### 4.8 G6：全量文本渲染（M7c，中模型，支持先共写再并行）

> **2026-12-14 L1 裁定补充**：结构冻结后，允许 G6 内部先按共享知识题组在真实见证前缀上联合共写“笔记（`journals`）+ 抉择候选标签（`/label`）”，并结合高频同回合 `TextRef` 组合分配 `turn_chars_p95` 预算，再渲染其余场景/事件/目标/档案/结局；最终仍统一组装为标准 `TextRenderBundle` 并校验剥离文本后结构严格相等。

```python
class RenderedVariant(ContractModel):
    slot: StableKey                    # text_slot_id
    variant_index: NonNegInt
    text: Text

class RenderedCodex(ContractModel):
    id: CodexId
    title: Text
    text: Text

class TextRenderBundle(ContractModel):
    variants: list[RenderedVariant]
    journals: dict[KnowledgeId, Journal]
    codex: list[RenderedCodex] = []
    act_goals: dict[ActId, Text]
```

- **只读上下文**：`Truth.entities` 锚点、`SceneContract`、`narration_seed`、M2 提供的本场景各文本位可达最小知识摘要、`docs/design/style-guide.md`。
- **G6 后门禁（全部代码硬门）**：
  1. `assemble_scenario` → 完整 V1/V2；
  2. M12a **TEXT 门禁**：完整性、无死变体（`E_TEXT_DEAD_VARIANT`）、防剧透词表（`E_SPOILER_TERM`）、静态字数上限（`E_TEXT_LENGTH`）、可交互项覆盖（`E_INTERACTABLE_UNCOVERED`）、候选长度比 `10 * max <= 13 * min`（`E_CP_ASYMMETRIC`）、画风禁用词 lint（`W_STYLE_LINT` / `E_STYLE_FORBIDDEN`）；
  3. M2 **菜单保底**（`check_menu_plan` → `E_NO_MENU_PLAN`）；
  4. M3 **全文指标**（`turn_chars_p95 <= 350` 与最终发行汇总 `release_eligible == 1`）。

### 4.9 G7：编译期模型审校、Critic、盲测推理与冻结（M12a + M9 + M10）

```python
class CriticIssue(ContractModel):
    dimension: Literal["weirdness", "novelty", "twist", "npc", "choice_tension", "prose"]
    severity: Severity
    refs: list[str] = Field(min_length=1)   # 不存在的 ID 在入库前过滤；过滤后为空则整条丢弃
    message: Text
    suggestion: Text

class CriticReport(ContractModel):
    issues: list[CriticIssue]
    summary: Text

class BlindInferenceTrial(ContractModel):
    choice_point_id: ChoicePointId
    trial_index: NonNegInt
    permutation: tuple[NonNegInt, ...]      # 候选排列，有笔记组与仅候选组配对共用
    with_notes_pick: NonNegInt
    options_only_pick: NonNegInt
    correct_position: NonNegInt

class BlindInferenceSummary(ContractModel):
    choice_point_id: ChoicePointId
    n_trials: PositiveInt
    with_notes_hits: NonNegInt
    options_only_hits: NonNegInt
    with_notes_ci_low: FiniteFloat          # 95% Wilson 下界
    options_only_ci_low: FiniteFloat
    passed_inference: bool                  # 有笔记组显著优于随机且优于仅候选组
    flagged_option_leak: bool               # 仅候选组显著高于随机 → M_OPTION_LEAK
```

- **盲测推理预注册口径（写死，落实裁定稿 §8.2 与编译器设计 §4.3）**：
  - 题集：剧本内全部抉择点；每题从基线开局 `c0` 重放 M2 给出的真实前缀轨迹到达可推理状态（终局题与跨幕题取 §6.5 见证状态），按真实动作重建该次作答前的笔记本（`seen_knowledge` 对应 `journal`）+ 当时显示的候选选项文字；严禁拼互斥路径或暴露结论/ID/答案。
  - 配对与乱序：每题固定运行 `n_trials = 9` 次独立无记忆会话（由 `stable_hash(seed, cp.id, trial_index)` 生成候选排列），每次成对跑“有笔记组”和“仅候选组”（同一排列）。
  - 判定阈值（以单题候选数 $m \ge 3$、均匀随机 $p_0 = 1/m$ 计，精确单侧二项检验 $\alpha = 0.05$）：
    - **有笔记组通过**：命中率显著高于 $p_0$（例如 $m=3, n=9$ 时命中 $\ge 6/9$）且严格高于仅候选组至少 2 题；否则报 `M_BLIND_INFERENCE_FAIL`。
    - **选项泄题判定**：仅候选组命中率显著高于 $p_0$（$m=3, n=9$ 时命中 $\ge 6/9$）→ 报 `M_OPTION_LEAK`；未显著高于 $p_0$ 时仍记入人工抽查清单。
  - **盲测审计与缓存复用粒度（2026-12-14 L1 裁定补充）**：以 `(run_id/batch, seed, cp.id, witness_input_hash, relevant_journals_and_labels_hash, model_route_and_prompt_hash, trial_index, group)` 为最小审计单位；单题 9 对试次继续严格独立无记忆且不可合并，但修改无关结局或无关场景文字（未改变该题见证输入、相关笔记与候选标签）时允许复用该题既有试次；凡改动该题相关笔记、候选或见证须全量重跑该题 9 对并保留历史审计记录。
- **G7 文本模型门禁**：
  - `M_UNDECLARED_INTERACTABLE`（轻模型）：从场景与结果文本抽取暗示可交互的实体，对照 `SceneContract.interactables` 白名单报出未覆盖项。
  - `M_SEMANTIC_SPOILER`（轻模型）：对照该文本位最小知识集之外的事实陈述，检测同义改写式剧透。
- **G7 后的重验规则（N29，写死）**：
  - 仅修改文本（T 级补丁）→ 重跑 V1/V2 + TEXT 门 + `check_menu_plan` + `turn_chars_p95` + 受影响的模型门禁；
  - 任何涉及条件、效果、tags、绑定或结构的修改 → **必须回退 G5.5**，重跑完整 M2 状态图 + M3 矩阵，并重新渲染受影响文本位。
- **冻结与发行**：全部硬门通过 → 填写完整 `Provenance`（含 `layer_hashes`、`prompt_versions`、`model_ids`、`contracts_version`、`validator_version`、`catalog_version`、`cost_usd`、`wall_seconds`、`retries`）→ `freeze(sc, provenance)` → `project_for_play(frozen)`。

---

## 5. ID 补丁与修复路由契约（`contracts/patch.py`，M8 与 M10 接口）

**职责划分写死**：M8 负责确定性修复、把 LLM 产出的 ID 补丁校验并翻译为 RFC 6902 JSON Patch（纯 Python 翻译与应用，无新第三方依赖），以及给出回退建议；真正执行回退与检查点管理的是 M10。

```python
class SetTextSlot(ContractModel):
    """专供 T 级文本重写，禁止改动任何非文本字段。"""
    op: Literal["set_text_slot"] = "set_text_slot"
    slot: StableKey
    variant_index: NonNegInt = 0
    text: Text

class SetJournal(ContractModel):
    op: Literal["set_journal"] = "set_journal"
    knowledge: KnowledgeId
    journal: Journal

PatchOp = Annotated[
    SetField | AddAction | RemoveAction | AddEvent | RemoveEvent
    | AddQuality | RemoveQuality | ReplaceCondition
    | SetTextSlot | SetJournal,
    Field(discriminator="op"),
]

class PatchSet(ContractModel):
    scope: SceneId | Literal["global"]
    mode: Literal["structural", "text_only"]
    ops: list[PatchOp] = Field(min_length=1)

class RepairDirective(ContractModel):
    level: Literal["L0", "L1", "L2", "L3", "L4", "T"]
    action: Literal["deterministic_patch", "llm_patch", "rollback"]
    target_layer: Layer | None = None
    affected_scenes: list[SceneId] = []
    patch_set: PatchSet | None = None
    reason: Text
```

**强约束（`E_PATCH_SCOPE`）**：
1. `scope` 为某 `SceneId` 时，所有操作目标必须归属该场景（含其行为、局部事件、局部变量、场景文本与叠加段）；任一操作越界则整体拒绝整份 `PatchSet`。
2. `mode == "text_only"` 时，只允许 `SetTextSlot` 与 `SetJournal`；出现任何结构操作一律报 `E_PATCH_SCOPE` 整体拒绝。
3. 补丁翻译为 RFC 6902 并应用后，必须立刻通过 V1/V2 校验，否则回滚原对象并计入重试次数（每层最多 3 轮）。
4. **原因驱动路由（2026-12-14 L1 裁定补充）**：`M_BLIND_INFERENCE_FAIL`（证据已合法授予且事实获准、仅措辞未表达区分信息时）与 `E_NO_MENU_PLAN`（冲突历史已有合法可观察差异槽时）允许优先走 `T` 级纯文本修复，仅在缺证据、无合法差异槽或 `T` 重试耗尽后升级结构修复/回退；结构修复须可持久化复算或重放，避免重新合并上层时丢失，且严格遵守 N29。

---

## 6. 批量生成与 Phase 1A 验收计量（写死，对齐裁定稿 §8.2）

- **通过率**：预先登记固定计划种子列表（小档 100 个，中档 100 个）。`pass_rate = 全部硬门通过且成功冻结的唯一计划种子数 / 预登记计划种子总数`。超时、预算熔断、去重淘汰、重试耗尽、未完成均计入分母；重试不增加分子。
- **Phase 1A 退出门槛**：
  - 小档固定种子批次自动修复后通过率 **≥ 90%**（同时报告全批总费用、合格剧本均摊费用、墙钟时间、失败归因分布）；
  - 手写中档压力样本通过完整分幕校验与菜单保底（与小档生成报告分列）；
  - 测试目录（初始冻结目录）、入口见证、发行投影与评分闭环可用。
- **新增错误码**（编入 `contracts/issues.py`）：
  - `E_DRAFT_TEXT`（`RELEASE`）：`freeze` / `project_for_play` 拒绝未渲染的 `[DRAFT:...]` 占位文本；
  - `E_RENDER_INCOMPLETE`（`TEXT`）：G6 渲染产物缺失或冗余文本位；
  - `E_STYLE_FORBIDDEN`（`TEXT`）：命中 `docs/design/style-guide.md` 硬禁用清单（如感叹号、情绪标签词）。
