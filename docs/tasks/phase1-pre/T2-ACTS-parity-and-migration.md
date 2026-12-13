# 任务书：T2-ACTS 分幕对照测试（硬门禁）、五层迁移回归与性能验收

- **目标**：构造三幕接力正负例夹具（`fixtures/acts/`，`acts_test` 规模档），跑通关闭投影参照语义 vs 投影语义的全部 9 项分幕对照测试（硬门禁）；完成《望乡站》与《沉钟镇》的 1.0 → 2.0 五层回归；输出同机单进程性能基准报告（`bench/`），收口 P1-pre 全部集成验收。
- **范围（只允许改动）**：
  - `fixtures/acts/**`（新建）
  - `tests/acts/**`（新建）
  - `tests/migrations/**`（新建）
  - `bench/**`（更新基准脚本与 `bench/results.md`）
- **输入 / 输出契约**：
  - `docs/design/C0-v2-meta-and-acts.md` 第 0.1、10、11、15 节（第 2、5 条）
  - `docs/design/C0-v2-acceptance-backlog.md` 条目 **A1(黄金回归)、C5、G**
  - `docs/design/L1-review-rulings.md` 第 8.2–8.3 节
- **依赖**：T2-C0、T2-M1、T2-M13、T2-M2、T2-M3、T2-META 全部完成。
- **禁区**：
  - 不得修改 `src/aimud/**`（若对照测试或回归暴露实现 bug，停下报告 L1 派回对应模块修复）。
  - 不得修改 `fixtures/micro/scenario.json`、`fixtures/handwritten/scenario.json` 原 1.0 文件（保留原文件，2.0 迁移回归以它们 + `migration_v2.json` 为只读输入）。

## 1. 核心规格清单

### 1.1 分幕对照测试夹具与 9 项比对（C0-v2 §10；验收 C5）
- **测试目录与正例夹具**（`fixtures/acts/positive_3acts.json` + 配套冻结测试目录 `fixtures/acts/catalog.json`，`acts_test` 档）：
  - 必须全部覆盖 §10 所列场景：三幕接力（A→B→C，两次换幕）；多入口合流；接口传递与不传递；入口偏移三档；空装与带钩两个开局（含带钩使用/未使用，及未使用且不传钩子物品时在后幕与空装合流、再走一步仍有两个来源）；“带钩早到、空装迟到”的跨幕注定（逐开局判定）；打断场景中换幕；once 行为；on_edge 事件（含接口 flag 首步翻转与先点纯展示）；tier_cross 事件；跨幕可带出物（接力两幕、提前结局、获得后部分使用）；隐藏死亡但另有稳定生路；两件互斥装备映射到同一开局。
- **负例夹具**（逐项断言预期错误码且见证可重放）：
  1. 只有隐藏死亡作保底 → `E_NO_SAFE_ENDING`；
  2. 越域结局变体 → `E_ACT_SCOPE`；
  3. 无征兆的跨幕长必败 → `E_DOOM_UNCONTROLLED`；
  4. 换幕入口存在待触发条件事件 → `E_EVENT_AT_ENTRY`；
  5. 分支超预算（恰等上限通过、多 1 拒绝）→ `E_BRANCH_BUDGET`；
  6. 授予最后一份摘要材料的行为同时换幕 → `E_SUMMARY_UNDELIVERED`；
  7. 跨幕 `move_to`（V3 `E_ACT_SCOPE` 与绕过静态层后 M1 `F_ACT_SCOPE`）及跨幕回退（保留原 Phase 0 负例 `F_ACT_BACKWARD`）。
- **归一化映射 π 与 9 项全量比对**（参照语义 `_projection=False` vs 投影语义 `_projection=True`）：
  1. 状态集合双射对应（`π(h)` 覆盖全部投影状态）；
  2. 菜单（标签、可选性）一致；
  3. 转移（故障码一致，或 `π(参照后继) == 投影后继` 且 `rendered` 一致；按验收 C5 去重并另比开场与整回合渲染）；
  4. 性质（经 `export_proof_details` 比对 `safe_win`、`doomed`、逐开局注定分类、`dist_true`、`dist_safe`、`luck`、`maxturns`、`reach_scenes`、`reach_events`）；
  5. 文本 `text_usage`（两侧先按取样时所在幕的 `vis` 裁剪知识快照再求交）；
  6. 同路径量（固定种子跑模拟，比对 `visited`、`knowledge_granted`、`hook_spent`、`export_bank + items` 总量与 `settle` 结果）；
  7. 故障见证互重放产生同一故障码；
  8. 开局来源 `src_proj(k) = ⋃{src_ref(h) | π(h) = k}`；
  9. `dist_act_true`、`path_usage`、`timeout_silent_turns`、`clock_pressure`、撤离集合 `EV` 与 `w`、菜单保底判决及 §6.5 抉择后果判决。

### 1.2 两份样板五层迁移回归（C0-v2 §0.1；验收 A1）
用 `fixtures/micro/migration_v2.json`（《望乡站》，D1）与 `fixtures/handwritten/migration_v2.json`（《沉钟镇》，D2）执行 `migrate_v1_to_v2` 并验证五层回归：
1. **结构黄金样例**：按 C0-v2 §0.1 在旧语义对比项上逐状态验证与 1.0 一致（望乡站 41,158 状态、沉钟镇 728,004 状态）；
2. **数值差异清单**：换用 2.0 整数概率与角色矩阵重跑模拟，记录新基线指标表；
3. **新期望**：版本号、错误码、哈希、配置、菜单保底（`check_menu_plan`）与 §6.5 抉择后果在两份样板上独立验证；
4. **多幕回退负例保留**：确保原 `test_interp_effects.py` 跨幕回退覆盖已由三幕夹具接续；
5. **技术夹具 F1**：通过 V1–V4 与字数上限 TEXT 门，保留空阈值表豁免。

### 1.3 同机单进程性能基准（验收 G；裁定稿 §8.2）
- 更新 `bench/` 脚本与 `bench/results.md`：在同机、同 Python 版本、单进程、固定输入上，对《沉钟镇》与三幕正例（及一个三幕压力样本骨架）分别记录：
  - 正向展开、逆序性质、合成开销、公共开销的按源幕耗时；
  - 逐幕活动数据、保留图内存与全图峰值 RSS（1 GB = 10⁹ 字节），以及每状态平均字节数（对比重构前 2.8 KB/状态 与目标 < 0.5 KB/状态、每幕 ≤ 30 秒、≤ 1 GB）。

## 2. 验收标准
1. `tests/acts/` 全部 9 项分幕对照比对与 7 类负例测试全部通过。
2. `tests/migrations/` 五层回归测试全部通过（含《沉钟镇》完整状态数与菜单保底验证）。
3. `bench/results.md` 输出完整的同机单进程性能实测数据，并标明是否达到每幕 ≤ 30 秒、≤ 1 GB 目标（若未达标，给出热点分布供 L1 决策是否引入 Rust/Cython）。
4. 全仓库验证全绿：
   - `uv run pytest`
   - `uv run ruff check`
   - `uv run ruff format --check`
   - `uv run mypy --strict src/aimud`

## 3. 交付物
三幕夹具 + 分幕对照测试 + 迁移五层回归测试 + 性能基准报告（`bench/results.md`）+ 简短总结。
