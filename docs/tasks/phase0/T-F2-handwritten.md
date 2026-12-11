# 任务书：T-F2 手写小档剧本《沉钟镇》

- **目标**：手工创作一部完整的小档调查剧本，通过全部 error 级校验与硬指标，供你用 M11 试玩，验证"菜单式 MUD 是否有趣"；同时作为 Phase 1 生成器的质量标杆与 M2 的性能样本。
- **范围**：`fixtures/handwritten/**`、`docs/reports/T-F2-report.md`。
- **输入 / 输出契约**：产出一个符合 C0 的 `Scenario`（`fixtures/handwritten/scenario.json`）及其冻结版本（`scenario.frozen.json`）。规模取 C0 第 13.1 节 `SMALL_SCALE`，不得放宽。
- **依赖**：T-C0（起草即可开工）；定稿需要 T-M2（校验）与 T-M3（指标）。
- **禁区**：不修改契约与任何 `src/` 代码；校验不过时改剧本，不改规则。若认为某条规则让好剧本无法通过，写进报告的"契约问题"并报告 L1。

## 1. 题材种子（L1 给定，L2 可细化，不可替换）

- **外壳**：民国末年，江南水乡小镇"沉钟镇"。玩家是县里派来复核户籍的文书。
- **异常**：镇上的户籍册每过一夜少一个名字，镇民却都说"本来就是这么多人"。子夜钟楼会敲第十三下。
- **信息差结构**：镇民的说法彼此一致但与账册物证矛盾；真相藏在"谁被遗忘"与"钟声在数什么"之间。
- **空间结构**：枢纽 + 辐射（钟楼、祠堂、码头、药铺、户房、河埠等），第二幕进入一处不可回头的区域。
- **画风**：CLAUDE.md 第 4 节。冷峻白描，靠细节与矛盾制造不安；禁止 jump scare、形容词堆砌、直接说出"恐怖"。

## 2. 结构要求

- 规模：8–12 个场景（含 1–2 个打断场景），60–100 个行为，`ticks` 4–6，`total_steps ≤ 30`，2 幕；满足 `SMALL_SCALE` 全部上限。
- 调查原型：≥2 个结论层级；≥1 个 mid 抉择点、1 个 final 抉择点，各 ≥3 个候选；final 依赖的关键知识各有 ≥3 条两两独立的有效途径，其余关键知识 ≥2 条。
- 结局：至少 1 个真结局、1 个生还结局、2 个失败结局（其中 1 个是时钟耗尽）；可选 1 个隐藏结局。
- 数值状态：1 个代价变量（例如"迷失"，3–4 档）与 1 个态度变量（例如"镇民戒心"，3 档），每个跨档都有叙事事件。
- 每个结果、每个事件都有成品文本（不是占位符）；重要场景的 first_visit / revisit 不同；至少 3 处利用知识状态的文本变体或叠加段落（"知道之后再看，同一个地方变了"）。

## 3. 工作流程与检查点

1. **种子卡与真相圣经**（检查点 A）：写出 `fixtures/handwritten/design.md`，包含：真相圣经（实体、时间线、事实及 spoiler_terms、法则、反转）、结论 DAG、抉择点、场景地图、时钟与结局规划、关键知识与途径表。**交 L1 审阅通过后**再写场景。
2. **场景与文本**：建议用一个 Python 构建脚本 `fixtures/handwritten/build.py` 组装 JSON（便于修改与引用 ID），文本与结构分开存放亦可。构建脚本可由 Sonnet 子代理编写；**叙事文本由 Opus 撰写**（L2 本人或 Opus 子代理）。
3. **V1 / V2 自检**：`Scenario.model_validate_json` 通过。
4. **定稿**（T-M2、T-M3 完成后）：
   - `uv run python -m aimud.validator fixtures/handwritten/scenario.json` 无 error；
   - `uv run python -m aimud.sim check fixtures/handwritten/scenario.json` 全部硬指标达标；
   - 生成冻结版本 `scenario.frozen.json`。
5. **自玩**：L2 用 M11 至少走通真结局、生还、失败各一次，transcript 存 `fixtures/handwritten/playthroughs/`。

## 4. 验收标准

1. 检查点 A 已经 L1 审阅通过。
2. 第 3 节第 3–5 步全部完成，无 error，硬指标全部达标。
3. 文本自查（L2 逐段过一遍）：无剧透词提前出现（对照 `TextUsage` 与 spoiler_terms）；菜单选项文字不泄露检定、风险与答案；抉择点候选文字长度与语气对称。
4. 报告列出：全部指标实测值、状态数与校验耗时、写作中遇到的"规则让好设计难以通过"的地方。

## 5. 交付物

`fixtures/handwritten/`（`design.md`、`build.py`（如有）、`scenario.json`、`scenario.frozen.json`、`playthroughs/`）+ `docs/reports/T-F2-report.md`。
