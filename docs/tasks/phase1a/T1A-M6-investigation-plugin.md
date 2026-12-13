# 任务书：T1A-M6 调查原型插件正式迁出与生成辅助接口

- **目标**：按 `C0-contracts-spec.md` §8.10 与 `L1-scenario-compiler.md` §7 的模块规划，将调查原型插件从 `src/aimud/validator/plugins/investigation.py` 正式迁移为独立模块 `src/aimud/archetypes/`（原路径保留兼容只读转发），并补充供 G2/G3 复用的原型规划校验工具。
- **范围（只允许改动）**：
  - `src/aimud/archetypes/**`（新建）
  - `src/aimud/validator/plugins/investigation.py`（仅改为从 `aimud.archetypes.investigation` 转发导出，保持零破坏）
  - `tests/archetypes/**`（新建）
- **输入 / 输出契约**：
  - `docs/design/C0-contracts-spec.md` 第 8.9–8.10 节
  - `docs/design/C0-v2-meta-and-acts.md` 第 3.7–3.8、6.5 节
  - `docs/design/C0-v2-pipeline.md` 第 4.3–4.4 节
- **依赖**：T1A-C0。
- **禁区**：
  - 不得修改 `src/aimud/contracts/**` 或 `src/aimud/validator/` 下其他文件。
  - 不改变任何现有 V3/V4 错误码判定与 `informed_choice` 行为（全部既有 `tests/validator`、`tests/sim`、`tests/acts` 必须 100% 原样通过）。

## 1. 核心规格清单

1. **包结构与插件注册表**（`src/aimud/archetypes/`）：
   - `src/aimud/archetypes/investigation.py`：承接现有 `InvestigationPlugin` 的全部完整实现（`static_checks`、`graph_checks`、`informed_choice`）。
   - `src/aimud/archetypes/__init__.py`：导出 `InvestigationPlugin` 与工厂函数 `get_plugin(archetype: Archetype, scale: ScaleConfig) -> ArchetypePlugin`（未知原型抛 `ValueError`）。
   - `src/aimud/validator/plugins/investigation.py`：仅保留兼容转发 `from aimud.archetypes.investigation import InvestigationPlugin as InvestigationPlugin`（以及任何被既有测试导入的内部符号）。
2. **供 G2 / G3 复用的原型规划检查函数**（`src/aimud/archetypes/planning.py`）：
   - `validate_macro_investigation(plan: MacroPlan, scale: ScaleConfig) -> list[Issue]`：
     - 结论 DAG 无环（`E_CONCLUSION_CYCLE`）；
     - 抉择点数 ≥ `scale.min_choice_points`、含 mid 与 final、每个候选 ≥ 3 且恰 1 正确、消费 flag 不可逆且互异；
     - 每个 `ChoicePointPlan.infer_from` 依赖展开的知识均在对应幕 `vis(k)` 内；
     - 返回每个关键知识所需的最严冗余度阈值映射 `required_redundancy(plan, scale) -> dict[KnowledgeId, int]`（区分 `redundancy_final` 与 `redundancy_key`，摘要知识展开至其 `summary_of` 材料）。
   - `verify_contract_redundancy(contracts: Sequence[SceneContract], required: Mapping[KnowledgeId, int]) -> list[Issue]`：
     - 校验 G3 产出的场景合同中，每条关键知识的 `must_provide` 途径已按不同场景或独立 `independent_group` 分配到满足 `required[k]` 条，从 G3 构造层直接兜底冗余度。

## 2. 验收标准
1. `get_plugin(Archetype.investigation, SMALL_SCALE)` 返回合规 `ArchetypePlugin`；旧路径 `from aimud.validator.plugins.investigation import InvestigationPlugin` 与新路径指向同一类。
2. `validate_macro_investigation`、`required_redundancy`、`verify_contract_redundancy` 覆盖正例（含多层结论、摘要展开、中档 3 幕）与反例（结论环、缺 mid/final、冗余不足、越幕引用）。
3. 既有全部校验、模拟、分幕对照测试无一退化：
   - `uv run pytest tests/contracts tests/archetypes tests/validator tests/sim tests/acts -q`
   - `uv run ruff check`、`uv run ruff format --check`、`uv run mypy --strict src/aimud/archetypes src/aimud/validator/plugins/investigation.py`

## 3. 交付物
代码 + 单元测试 + 简短说明。
