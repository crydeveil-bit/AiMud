# 任务书：T1A-M12A 文本代码门禁、画风 Lint 与编译期模型门禁

- **目标**：在 `src/aimud/text_gates/` 实现完整的 M12a 门禁套件：复用并扩展 `validator/text_checks.py`（补齐 `SceneContract.interactables` 覆盖检查与 `style-guide.md` 硬禁用词 lint），并经由 M4 实现三项编译期模型门禁（未声明可交互实体、语义防剧透、预注册 9 次配对盲测推理）。
- **范围（只允许改动）**：
  - `src/aimud/text_gates/**`（新建）
  - `prompts/M12a/**`（新建）
  - `tests/text_gates/**`（新建）
- **输入 / 输出契约**：
  - `docs/design/C0-v2-pipeline.md` 第 4.8–4.9 节
  - `docs/design/style-guide.md` 第 2 节（硬禁用清单）
  - `docs/design/C0-v2-meta-and-acts.md` 第 6.5、7 节
  - `docs/design/L1-scenario-compiler.md` 第 4.3、5.2 节（第 9–10 条）
  - `docs/design/L1-review-rulings.md` 第 8.2 节
- **依赖**：T1A-C0、T1A-M4。
- **禁区**：
  - 不得修改 `src/aimud/contracts/**` 或 `src/aimud/validator/**`。
  - 盲测推理严禁拼接互斥路径、补入未获线索或向模型暴露结论、内部 ID、正确标记、候选内部 `value` 或后续文本；单测必须使用 `FakeLLMClient`，零真实 API 调用。

## 1. 核心规格清单

### 1.1 文本代码门禁（`src/aimud/text_gates/code_gates.py`）
- `run_text_code_gates(sc, idx, analysis, *, contracts=None, content_prefs=None) -> list[Issue]`：
  1. 调用现有 `aimud.validator.text_checks.text_checks(sc, idx, analysis)`（覆盖死变体 `E_TEXT_DEAD_VARIANT`、剧透词表 `E_SPOILER_TERM`、静态字数 `E_TEXT_LENGTH`、候选长度比 `10*max <= 13*min` `E_CP_ASYMMETRIC`）；
  2. **画风硬 lint**（`E_STYLE_FORBIDDEN`，layer `TEXT`）：逐文本位机检 `docs/design/style-guide.md` 第 2.1 节全部禁用规则（中英文感叹号、廉价情绪标签词、Jump Scare 词、网文/系统数值词）及 `content_prefs` 禁用元素；
  3. **可交互项覆盖**（`E_INTERACTABLE_UNCOVERED`，layer `TEXT`，当传入 `contracts` 时）：对每个 `SceneContract.interactables` 中的实体，校验该场景菜单行为中存在对应引用或已声明不可交互（按实体名/别名或行为标签绑定规则）；
  4. 检测是否存在残留 `"[DRAFT:"` 占位文本（`E_DRAFT_TEXT`）。

### 1.2 编译期模型门禁（`src/aimud/text_gates/model_gates.py` + `prompts/M12a/`）
全部模型调用通过 `LLMClient.generate_structured(...)` 完成，提示词放 `prompts/M12a/` 并带版本号：
1. **未声明可交互实体**（`tier="light"` → `M_UNDECLARED_INTERACTABLE`，layer `MODEL`）：
   - 按场景送入场景首访/重访/叠加文本与 `SceneContract.interactables` 实体白名单（名称+别名）及当前菜单选项；模型结构化抽取暗示可交互但不在白名单/菜单中的实体，输出带 `scene_id` 引用的 `Issue`。
2. **语义防剧透**（`tier="light"` → `M_SEMANTIC_SPOILER`，layer `MODEL`）：
   - 对 `analysis.text_usage` 中适用文本位，仅传入文本正文与该文本位许可集合（`F(vis) ∩ F(min_knowledge)`）**之外**的未获事实陈述，由轻模型判断是否以同义改写方式泄露未获事实。
3. **预注册 9 次配对盲测推理**（`src/aimud/text_gates/blind_test.py`，`tier="mid"`）：
   - **真实前缀轨迹构造**：对每个 `ChoicePoint`，从基线开局 `c0` 沿 `analysis` 中真实边找到到达该题可推理状态的最短真实前缀（终局题与中档跨幕题按 `C0-v2` §6.5 取证明后果的见证状态），用 M1 `step` 重放该前缀，按首次授予顺序提取 `seen_knowledge` 对应的 `KnowledgeDef.journal` 组成玩家笔记本，并读取该状态下实际显示的全部候选 `label` 文字。
   - **配对乱序**：每题运行 `n_trials = 9` 次独立无记忆会话，第 `t` 次用 `stable_hash(sc.meta.seed, cp.id, t)` 生成候选排列 `permutation`，成对跑“有笔记组（笔记本 + 乱序候选）”与“仅候选组（仅乱序候选）”。
   - **精确统计判定**：用 Python `math.comb` 实现精确单侧二项 p 值与 95% Wilson 置信区间下界（零外部依赖）：
     - 有笔记组须满足单侧二项检验 `p <= 0.05` 且 `with_notes_hits >= options_only_hits + 2`，否则报 `M_BLIND_INFERENCE_FAIL`；
     - 仅候选组单侧二项检验 `p <= 0.05` → 报 `M_OPTION_LEAK`；未显著时仍输出 `BlindInferenceSummary` 供人工抽查。

## 2. 验收标准
1. 画风 lint 覆盖《沉钟镇》正例（零 `E_STYLE_FORBIDDEN`）与逐类反例（中英文感叹号、情绪标签词、Jump Scare 词、系统词、`content_prefs` 词均准确报出）。
2. 盲测推理单元测试（使用 `FakeLLMClient`）：
   - 验证传给模型的 prompt 中绝不含 `Conclusion.statement`、`ChoiceCandidate.value`、`is_correct` 或内部 ID；
   - 验证 3 选 1 / 4 选 1 下精确二项检验与 Wilson 下界数学正确（如 $m=3, n=9$ 时 6/9 显著、5/9 不显著）；
   - 验证有笔记命中 8/9 且仅候选 2/9 → 通过；有笔记 4/9 → 报 `M_BLIND_INFERENCE_FAIL`；仅候选 7/9 → 报 `M_OPTION_LEAK`。
3. 未声明可交互项与语义防剧透正反例单测通过；提示词文件均位于 `prompts/M12a/*.v1.md`。
4. `uv run pytest tests/contracts tests/llm tests/text_gates -q`、`uv run ruff check`、`uv run ruff format --check`、`uv run mypy --strict src/aimud/text_gates` 全部通过。

## 3. 交付物
代码 + 提示词文件（`prompts/M12a/`）+ 单元测试 + 简短说明。
