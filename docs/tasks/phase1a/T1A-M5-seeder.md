# 任务书：T1A-M5 种子词库采样器、结构指纹与初始测试冻结目录

- **目标**：实现 M5（`src/aimud/seeder/`：正交 8 轴词库、固定种子确定性采样、结构指纹与近期三元组/`ContentPrefs` 去重），并产出 Phase 1A 所需的初始冻结测试道具目录 `fixtures/catalog/v1.frozen.json`。
- **范围（只允许改动）**：
  - `src/aimud/seeder/**`（新建）
  - `tests/seeder/**`（新建）
  - `fixtures/catalog/**`（新建）
- **输入 / 输出契约**：
  - `docs/design/L1-scenario-compiler.md` 第 2.1 节
  - `docs/design/L1-meta-layer-and-product.md` 第 3、8.2、14.2 节
  - `docs/design/C0-v2-meta-and-acts.md` 第 5.5、6.2、8.1 节
  - `docs/design/C0-v2-pipeline.md` 第 4.1 节
- **依赖**：T1A-C0。
- **禁区**：
  - 不得修改 `src/aimud/contracts/**`；不得使用全局 `random`（所有采样必须使用基于 `GenSpec.seed` 的局部 `Random`）。

## 1. 核心规格清单

1. **正交种子词库**（`src/aimud/seeder/pools.py`）：
   - 题材外壳（≥ 10 种：中式民俗、民国异闻、规则怪谈、科幻惊悚、都市异闻、深海孤岛、历史秘境、荒村旧校、铁路驿站、工业遗迹等）；
   - 异常本质（7 种：规则型、感染型、空间型、时间型、身份型、契约型、观测型）；
   - 信息差结构（5 种：被误导、NPC 说谎、叙述者不可信、真相分层、多方各知一部分）；
   - 空间结构（5 种：`linear`、`hub_spoke`、`ring`、`layered`、`open`）；
   - 情感母题（≥ 10 种：愧疚、执念、献祭、遗忘、替代、归属、滞留、越界、欠账、冒名等）；
   - 禁用套路池（≥ 12 条：“原来是一场梦”“主角就是凶手”“最后一页日记解释一切”“反派长篇大论自爆真相”等，每次抽 2–3 条）。
2. **确定性采样与去重**（`src/aimud/seeder/sampler.py`）：
   - `sample_seed_card(spec: GenSpec, *, max_attempts: int = 64) -> LayerEnvelope[SeedCard]`：
     - 过滤命中 `spec.content_prefs.banned_motifs` / `banned_elements` 的候选；
     - 用 `Random(spec.seed)` 确定性抽取各轴与 2–3 条不重复禁用套路；
     - 计算规范结构指纹 `fingerprint`（SHA-256 of JCS over 核心正交轴）；
     - 校验 `fingerprint not in spec.banned_fingerprints` 且 `(genre_shell, anomaly_nature, emotional_motif)` 不命中 `spec.recent_tuples`；冲突时确定性重试直至 `max_attempts`，耗尽抛 `SeedExhaustedError`。
   - 提供 `structural_fingerprint(sc: Scenario | StructuralScenario) -> Digest`：供 G7 成品多样性去重（基于原型、题材外壳、空间拓扑度序列、幕数、抉择点数与结论 DAG 深度计算规范指纹）。
3. **Phase 1A 初始冻结测试目录**（`fixtures/catalog/v1.frozen.json` + 校验测试）：
   - 24–32 件诡秘画风道具，严格通过 `Catalog` 校验（§5.5 & 验收 B1）；
   - 覆盖全部 7 种 `ItemTag`（`TG_light`、`TG_ward`、`TG_lockpick`、`TG_medicine`、`TG_record`、`TG_weapon`、`TG_key`），**每个标签至少有 1 件 `price is not None` 的可购道具**（确保任何合法钩子都能找到 `witness(h)`）；
   - 覆盖 `common` / `rare` / `relic`、`passive` / `consumable` 以及 `CheckShift` / `CostDamp` / `DispShift` 全部修正类型，并包含 1 件已停发（`price = None`）道具以覆盖见证跳过停发项的场景。

## 2. 验收标准
1. 固定 `GenSpec.seed` 重复调用 `sample_seed_card`，输出 `LayerEnvelope[SeedCard]` 与 `content_hash` 逐字节一致。
2. `banned_fingerprints`、`recent_tuples` 与 `content_prefs` 过滤有效；全部候选被禁时抛出 `SeedExhaustedError`。
3. 批量采 100 个连续种子（滚动更新 `banned_fingerprints` 与最近 5 条 `recent_tuples`），零碰撞、全部轴分布覆盖均衡。
4. `fixtures/catalog/v1.frozen.json` 通过 `Catalog.model_validate_json`，全部 7 种 `ItemTag` 均有可购见证；支持作为后续 M7 / M10 / M11 测试的唯一标准目录。
5. `uv run pytest tests/contracts tests/seeder -q`、`uv run ruff check`、`uv run ruff format --check`、`uv run mypy --strict src/aimud/seeder` 全部通过。

## 3. 交付物
代码 + 单元测试 + `fixtures/catalog/v1.frozen.json` + 简短说明。
