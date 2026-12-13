# 任务书：T1A-M7 分层生成器（G1–G6 与 G5.5 确定性合并）

- **目标**：在 `src/aimud/compiler/` 实现完整分层生成流水线（M7a：G1 真相圣经、G2 分幕宏观结构；M7b：G3 纯代码确定性骨架 + 中模型语义与合同；M7c：G4 场景展开、G5 横切叠加、G5.5 确定性合并与候选打乱、G6 全量文本渲染）及版本化提示词（`prompts/G1..G6/`）。
- **范围（只允许改动）**：
  - `src/aimud/compiler/**`（新建）
  - `prompts/G1/**`、`prompts/G2/**`、`prompts/G3/**`、`prompts/G4/**`、`prompts/G5/**`、`prompts/G6/**`（新建）
  - `tests/compiler/**`（新建）
- **输入 / 输出契约**：
  - `docs/design/C0-v2-pipeline.md` 第 3、4.2–4.8 节
  - `docs/design/style-guide.md` 全文（注入 G6 上下文）
  - `docs/design/L1-scenario-compiler.md` 第 3 节
- **依赖**：T1A-C0、T1A-M4、T1A-M5、T1A-M6。
- **禁区**：
  - 不得修改 `src/aimud/contracts/**`、`src/aimud/llm/**`、`src/aimud/seeder/**`、`src/aimud/archetypes/**`。
  - G3 的拓扑连通性、打断槽位、入口槽绑定与关键知识冗余落位**必须由纯代码在固定种子下确定性构造**，禁止交由 LLM 自由发明场景图或修改拓扑。
  - 单元测试全部使用 `FakeLLMClient`，零真实 API 调用。

## 1. 核心规格清单

1. **G1 真相圣经（`g1_truth.py`，`tier="strong"`）**：
   - 输入 `LayerEnvelope[SeedCard]` + `GenSpec`；调用 M4 生成 `Truth`；
   - 本层代码门禁：时间线无环、无 `(entity, attr, time)` 冲突、引用完整、`spoiler_terms` 均为去空白长度 ≥ 2 的专有短语、若指定 `world_anchors` 则已注入实体；通过后封装 `LayerEnvelope[Truth]`。
2. **G2 宏观结构（`g2_macro.py`，`tier="strong"`）**：
   - 输入 `GenSpec`、`SeedCard`、`Truth`、`Catalog`、`ScaleConfig`；调用 M4 生成 `MacroPlan`；
   - 本层代码门禁：调用 `aimud.archetypes.planning.validate_macro_investigation` + 检查幕数/步数/接口/档位/钩子见证/摘要静态规则/结局类型/保底无检定 + 静态状态预算估算（每幕知识与 once 软提示）；通过后封装 `LayerEnvelope[MacroPlan]`。
3. **G3 场景骨架与合同（`g3_skeleton.py`，代码出骨架 + `tier="mid"` 填语义）**：
   - **纯代码确定性骨架器 `build_topology_skeleton(seed, seed_card, macro, scale)`**：
     - 依据 `spatial_structure`（`linear`、`hub_spoke`、`ring`、`layered`、`open`）与各幕 `scene_budget` 生成 `SceneId`、每幕连通 `exits`、打断槽位、入口槽绑定（`entry_slot -> SceneId`）、抉择点落位；
     - 按 `required_redundancy(macro, scale)` 把每条关键知识的独立途径分配到不同场景（或同场景无共享门槛的独立组），并用 `verify_contract_redundancy` 断言达标；
     - 保证固定 `seed` 下输出完全可复现。
   - **中模型语义填充**：仅填充 `summary`、`tone_beat`、`related_facts`、`must_not_reveal`、`interactables`；代码合并并补全 `BoundMacroRefs`（将 G2 全局事件中的入口槽替换为具体 `SceneId`），产出 `LayerEnvelope[G3Artifact]`。
4. **G4 场景展开（`g4_scene.py`，`tier="mid"`，支持按场景独立调用/并行）**：
   - 输入单个 `SceneContract` + 只读上下文（`Truth` 相关事实与实体锚点、`MacroPlan` 全局变量/抉择点声明）；生成 `SceneExpansion`；
   - 本层代码门禁：合同 `exits`/`must_provide`/`survival_safe`/`choice_points` 全部兑现、局部 ID 归属正确、预算不超、极性合规、normal 场景有恒可用行为、interrupt 场景以合法退出收尾。
5. **G5 横切叠加层（`g5_overlay.py`，`tier="mid"`）**：
   - 输入全部 `SceneExpansion` 摘要 + 全局档位/时钟规划，产出 `LayerEnvelope[OverlayArtifact]`（仅含 `narration_seed` 与条件，不改动 G4 产物）；代码核对全部引用存在且符合幕作用域。
6. **G5.5 确定性合并（`g55_merge.py`，纯代码）**：
   - `merge_structural(spec, seed_card, truth, macro, g3, expansions, overlay) -> LayerEnvelope[StructuralScenario]`：
     - 严格按 `C0-v2-pipeline.md` §4.7 顺序合并 Qualities、Events、`label_variants`（插在 default 前）；
     - 对每个 `ChoicePoint`，按 `stable_hash(spec.seed, cp.id)` 确定性打乱候选行为在 `scene.actions` 中的相对位置，非候选行为位置不动。
7. **G6 全量文本渲染（`g6_render.py`，`tier="mid"`，支持按场景独立调用/并行）**：
   - 输入已冻结的 `StructuralScenario`、`G3Artifact`、M2 的各文本位最小知识摘要与 `docs/design/style-guide.md`；
   - 按场景渲染 `SceneText`/`Action.label`/`OutcomeBlock.text`/`SceneOverlay.text` 与局部事件，再统一渲染全局事件、`Ending.text`、`KnowledgeDef.journal`、`CodexEntry`、`Act.goal_text`，汇总为 `TextRenderBundle` 并调用 `assemble_scenario` 重建完整 `Scenario` 且校验 `strip_texts(assembled) == structural`。

## 2. 验收标准
1. **G3 确定性骨架测试**：覆盖全部 5 种 `spatial_structure`（小档 1 幕与中档 3 幕），验证固定种子输出逐字节一致、每幕全连通、冗余度由构造 100% 满足 `verify_contract_redundancy`。
2. **G5.5 合并与打乱测试**：验证 Qualities/Events 顺序、`label_variants` 位于 default 之前、抉择点候选打乱确定性且不影响非候选相对顺序。
3. **G1→G6 端到端 Mock 流水线测试**：用 `FakeLLMClient` 跑通完整 G1 → G2 → G3 → G4 → G5 → G5.5 → `materialize_structural_preview` → M2 `validate` → G6 → `assemble_scenario` → 完整 `Scenario` 通过 M2 + M12a 代码门禁，并验证每层本层代码门禁能准确拦截违规输出。
4. 全部提示词文件位于 `prompts/G1..G6/*.v1.md` 且由 M4 `load_prompt` 加载，G6 提示词显式包含 `style-guide.md` 禁用规则与重复动作文本规则。
5. `uv run pytest tests/contracts tests/llm tests/seeder tests/archetypes tests/compiler -q`、`uv run ruff check`、`uv run ruff format --check`、`uv run mypy --strict src/aimud/compiler` 全部通过。

## 3. 交付物
代码 + G1–G6 提示词文件 + 单元测试 + 简短说明。
