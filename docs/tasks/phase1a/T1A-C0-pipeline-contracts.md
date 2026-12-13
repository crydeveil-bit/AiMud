# 任务书：T1A-C0 流水线契约定稿（`contracts/pipeline.py`、`patch.py`、`llm.py`）

- **目标**：按已冻结的 `docs/design/C0-v2-pipeline.md` 升级 `src/aimud/contracts/` 中的生成流水线模型、ID 补丁模型、LLM 封装契约、结构态/全文态转换纯函数与 3 个新错误码，并同步 JSON Schema 快照。
- **范围（只允许改动）**：
  - `src/aimud/contracts/pipeline.py`
  - `src/aimud/contracts/patch.py`
  - `src/aimud/contracts/llm.py`（新建）
  - `src/aimud/contracts/issues.py`
  - `src/aimud/contracts/freeze.py`
  - `src/aimud/contracts/play.py`
  - `src/aimud/contracts/schema_export.py`
  - `tests/contracts/**`（含 `tests/contracts/snapshots/*.schema.json`）
- **输入 / 输出契约**：`docs/design/C0-v2-pipeline.md` 全文。
- **依赖**：P1-pre 基线（`8f277d2`）。
- **禁区**：
  - 不修改现有运行时/校验/元层已有字段的语义，确保全部 1861 个既有测试继续全绿。
  - 不编写 LLM 网络调用、生成器或补丁应用引擎（只保留契约模型、Protocol、异常与纯函数转换）。

## 1. 核心规格清单

1. **新增错误码**（`contracts/issues.py`）：
   - `E_DRAFT_TEXT = "E_DRAFT_TEXT"`（`RELEASE_CODES`）
   - `E_RENDER_INCOMPLETE = "E_RENDER_INCOMPLETE"`（`TEXT_CODES`）
   - `E_STYLE_FORBIDDEN = "E_STYLE_FORBIDDEN"`（`TEXT_CODES`）
   - 同步加入 `ALL_CODES` 及对应分层集合。
2. **M4 LLM 契约**（新建 `contracts/llm.py`）：
   - `ModelTier`、`ProviderEndpoint`、`LLMConfig`、`LLMCallLog`、`LLMResponse[T]`、`BudgetLimitExceeded`、`LLMClient` Protocol（逐字段落实 `C0-v2-pipeline.md` §2，整数域与非有限浮点沿用 `ContractModel` 规则）。
3. **结构态与全文态分离**（`contracts/pipeline.py`、`freeze.py`、`play.py`）：
   - 定义 `DraftVariant`、`DraftKnowledgeDef`、`DraftAction`、`DraftOutcomeBlock`、`DraftEvent`、`DraftScene`、`DraftEnding`、`DraftSceneOverlay`、`DraftCodexPlan`、`DraftQualities`、`StructuralScenario`（`C0-v2-pipeline.md` §3）。
   - 实现三个纯函数：
     - `materialize_structural_preview(structural: StructuralScenario) -> Scenario`：填充带 `"[DRAFT:"` 前缀、且满足字数上限的确定性占位串；
     - `assemble_scenario(structural: StructuralScenario, bundle: TextRenderBundle) -> Scenario`：按 `text_slot_id` + `variant_index`、知识 ID、档案 ID、幕 ID 严格装配；缺项或多余键抛 `ValueError`（携带 `E_RENDER_INCOMPLETE` 语义）；
     - `strip_texts(sc: Scenario) -> StructuralScenario`：用于断言 `strip_texts(assembled) == structural`（零结构漂移）。
   - **发行防线**（`freeze.py` & `play.py`）：`freeze()` 与 `project_for_play()` 检测全部文本位、`journal`、`codex_entries`、`Act.goal_text` 中是否含 `"[DRAFT:"` 前缀，命中即抛 `ScenarioLoadError(E_DRAFT_TEXT, ...)`。
4. **G0–G7 产物模型**（`contracts/pipeline.py`）：
   - 升级 `LayerEnvelope[T]`（含 `G5.5`、`Digest`、`Timestamp`）以及 `ContentPrefs`、`RecentSeedTuple`、`GenSpec`、`SeedCard`、`MacroPlan`（含分幕 `ActPlan`、`EntrySlotPlan`、`GlobalEventDraft`、`EndingPlan`、`ChoicePointPlan`、`SurvivalPlan`、`CodexPlan`）、`G3Artifact`（`SceneContract`、`ExitSpec`、`ProvideDuty`、`GateDuty`、`SceneBudgets`、`BoundMacroRefs`）、`SceneExpansion`、`OverlayArtifact`、`TextRenderBundle`、`CriticIssue`、`CriticReport`、`BlindInferenceTrial`、`BlindInferenceSummary`。
5. **ID 补丁与修复路由模型**（`contracts/patch.py`）：
   - 保留 `SetField`、`AddAction`、`RemoveAction`、`AddEvent`、`RemoveEvent`、`AddQuality`、`RemoveQuality`、`ReplaceCondition`，新增 `SetTextSlot`、`SetJournal`；
   - `PatchSet` 增 `mode: Literal["structural", "text_only"]` 与 `ops: list[PatchOp] = Field(min_length=1)`；
   - 新增 `RepairDirective`（`C0-v2-pipeline.md` §5）。
6. **JSON Schema 导出**（`schema_export.py`）：新增导出 `GenSpec`、`SeedCard`、`MacroPlan`、`G3Artifact`、`StructuralScenario`、`TextRenderBundle`、`PatchSet`、`LLMConfig`、`CriticReport` 快照。

## 2. 验收标准
1. `StructuralScenario → materialize_structural_preview → Scenario` 可被 `build_index` 与现有验证链路读入，但调用 `freeze()` 或 `project_for_play()` 必须抛 `ScenarioLoadError(code=E_DRAFT_TEXT)`。
2. `assemble_scenario` 正例通过且 `strip_texts(assembled) == structural`；缺任意一个变体/journal/codex/goal 或多出未知键时拒绝。
3. 全部新增模型的 V1/V2 正反例测试（含 `GenSpec.seed` 超 `SEED_MAX`、`SeedCard.banned_tropes` 越界、`PatchSet.ops` 为空、`LLMConfig` 非有限费率等）。
4. 全仓库 `uv run pytest`（1861 + 新增契约测试全绿）、`uv run ruff check`、`uv run ruff format --check`、`uv run mypy --strict src/aimud` 全部通过。

## 3. 交付物
代码 + 单元测试 + 更新的 JSON Schema 快照 + 简短说明。
