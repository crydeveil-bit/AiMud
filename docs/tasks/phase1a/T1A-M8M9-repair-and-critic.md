# 任务书：T1A-M8M9 修复器（M8：确定性修复、RFC 6902 ID 补丁与回退建议）与 Critic（M9）

- **目标**：实现 **M8 修复器**（`src/aimud/repair/`：常见校验问题的确定性修复、按 ID 定位的 `PatchSet` 作用域校验与纯 Python RFC 6902 JSON Patch 翻译/应用、LLM 补丁生成与 L1–L4/T 回退路由建议）与 **M9 Critic**（`src/aimud/critic/`：强模型 6 维度定性审校与无效 ID 过滤）。
- **范围（只允许改动）**：
  - `src/aimud/repair/**`（新建）
  - `src/aimud/critic/**`（新建）
  - `prompts/M8/**`、`prompts/M9/**`（新建）
  - `tests/repair/**`、`tests/critic/**`（新建）
- **输入 / 输出契约**：
  - `docs/design/C0-v2-pipeline.md` 第 4.9、5 节
  - `docs/design/L1-scenario-compiler.md` 第 4.3、5.4 节
  - `docs/design/style-guide.md`
  - `src/aimud/contracts/patch.py`、`pipeline.py`、`llm.py`
- **依赖**：T1A-C0、T1A-M4。
- **禁区**：
  - 不得修改 `src/aimud/contracts/**`；不得引入第三方 `jsonpatch` 库（按纯 Python 实现受限 RFC 6902 翻译与应用，零新依赖）。
  - M8 **不直接执行回退或管理检查点**，只返回 `RepairDirective` 交给 M10 执行。
  - 单测全部使用 `FakeLLMClient`，零真实 API 调用。

## 1. 核心规格清单

### 1.1 M8：ID 补丁翻译、作用域门禁与 RFC 6902 应用（`src/aimud/repair/patcher.py`）
- `validate_patch_scope(target: StructuralScenario | Scenario, patch_set: PatchSet) -> None`：
  - 若 `patch_set.mode == "text_only"` 且存在非 `SetTextSlot` / `SetJournal` 操作 → 抛 `PatchScopeError(E_PATCH_SCOPE)`；
  - 若 `patch_set.scope != "global"`，核对每条操作的目标（行为、局部事件、局部变量、场景文本位、场景叠加段）均归属该 `SceneId`；任一条越界或引用不存在 ID → 整包拒绝并抛 `PatchScopeError(E_PATCH_SCOPE)`，原对象零修改。
- `translate_to_rfc6902(doc: dict[str, Any], patch_set: PatchSet) -> list[dict[str, Any]]`：
  - 将每条 `PatchOp` 确定性翻译为标准 RFC 6902 操作列表（`{"op": "replace"|"add"|"remove", "path": "/...", "value": ...}`），列表元素通过 ID 查找精确索引，正确转义 JSON Pointer（`~` → `~0`、`/` → `~1`）。
- `apply_patch_set(target: T, patch_set: PatchSet) -> tuple[T, list[dict[str, Any]]]`：
  - 先 `validate_patch_scope`，再翻译并在深拷贝上应用 RFC 6902，最后用 `type(target).model_validate(...)` 重做完整 V1/V2 校验；任一步失败原对象保持不变并抛明确异常。

### 1.2 M8：确定性修复与回退路由决策（`src/aimud/repair/router.py`）
- `deterministic_fix(target, issues) -> PatchSet | None`：
  - 优先处理无需调用 LLM 即可确定性修复的问题（例如：缺失末格/结构型注定 `is_doom_omen` 标记、候选 `visible_when` 缺少 `flag(consume_flag)==false` 统一项、场景缺少恒可用等待/退出行为的兜底补丁、纯展示 `time_cost` 修复等）。
- `decide_repair(target, issues, *, llm_client, run_id, retries_in_stage) -> RepairDirective`：
  - 按 `L1-scenario-compiler.md` §5.4 分级决策：
    - 纯文本/画风/字数/剧透词/候选长度问题 → `T` 级（`mode="text_only"`，调中模型生成 `PatchSet`）；
    - 单场景内结构问题（局部作用域、预算、单场景行为门控、单场景死行为，且 `retries_in_stage < 3`）→ `L1`（先试 `deterministic_fix`，否则调中模型生成限定该场景 `scope=scene_id` 的 `PatchSet`）；
    - 跨场景问题（连通性、冗余度不足、跨幕抉择分歧不足）→ `L2` 回退建议（`target_layer="G3"` + `affected_scenes`）；
    - 宏观结构性问题（全局时钟压力、状态预算超限、保底线不可达、结局不可达）→ `L3` 回退建议（`target_layer="G2"`）；
    - 真相冲突或多次修复失败（`retries_in_stage >= 3`）→ `L4` 回退建议（`target_layer="G1"` 或换种子）。

### 1.3 M9：Critic 审校器（`src/aimud/critic/reviewer.py`）
- `review_scenario(sc: Scenario, *, llm_client: LLMClient, run_id: str) -> CriticReport`：
  - 调用 `tier="strong"` 模型加载 `prompts/M9/critic.v1.md`（附 `docs/design/style-guide.md` 软告警清单），对 6 个维度（`weirdness`、`novelty`、`twist`、`npc`、`choice_tension`、`prose`）给出 `CriticReport`。
  - **严格过滤规则（写死）**：构建 `sc` 中全部合法 ID 集合（实体、事实、场景、行为、事件、结局、叠加、知识、结论、抉择点、幕）；逐条过滤 `CriticIssue.refs` 中不存在的 ID，过滤后 `refs` 为空的整条丢弃（记入返回统计）。Critic 只出问题单，绝不直接修改剧本。

## 2. 验收标准
1. **RFC 6902 翻译与应用单测**：覆盖全部 10 种 `PatchOp`（含 `SetTextSlot`、`SetJournal`、`AddAction`/`after`、`ReplaceCondition`），验证生成的 RFC 6902 路径精确、应用后通过 V1/V2；V1/V2 失败时原对象零污染。
2. **作用域硬门禁单测**：`scope="SC_a"` 试图改 `SC_b` 行为、`mode="text_only"` 试图调用 `ReplaceCondition` 或 `SetField` → 整包报 `E_PATCH_SCOPE`。
3. **路由分级单测**：覆盖 `deterministic_fix`、L1（单场景补丁）、L2（回 G3）、L3（回 G2）、L4（重试 ≥3 回 G1）、T（纯文本重写）。
4. **M9 Critic 单测**：验证不存在 ID 被自动过滤、全无效 `refs` 的 issue 被整条丢弃、有效 issue 完整保留。
5. `uv run pytest tests/contracts tests/llm tests/repair tests/critic -q`、`uv run ruff check`、`uv run ruff format --check`、`uv run mypy --strict src/aimud/repair src/aimud/critic` 全部通过。

## 3. 交付物
代码 + 提示词文件（`prompts/M8/`、`prompts/M9/`）+ 单元测试 + 简短说明。
