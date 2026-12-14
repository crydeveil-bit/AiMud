# AiMud 交接文档（L1 决策层）

> 最近更新：2026-12-14。Phase 1A 全部 7 个模块（`T1A-C0` 至 `T1A-M10`）已完成并通过集成测试，历经首轮实盘联调、19 笔加固及独立架构评审（`RFC-COMPILER-ARCHITECTURE.md`）。**L1 已正式拍板 Compiler v2 架构裁定（`docs/reports/live-compile-2026-12-14/L1-RULING-COMPILER-V2.md`）**：采纳路线 B（谜题意图驱动的 Python 联合规划，路线 A 作离线对照）并启动 **¥0 API 费用的双轨离线实现与验证**（轨道 1 先重构后半段 G6/G7/M8/M4；轨道 2 建设路线 B 联合规划器并覆盖 1/3/4 幕）。协作者接手请优先阅读该裁定书与 RFC。
> 本文是接手者的入口：先读本文，再按第 3 节的顺序读其他文档。项目规范 `CLAUDE.md` 是强制约束，与本文冲突时以它为准。

---

## 1. 项目是什么

**AiMud**：克苏鲁 / 诡秘画风（Weird Fiction）的**无限流菜单式 MUD**，单人游玩。

- **编译期**：LLM 生成"副本剧本"，代码穷举状态空间做校验，然后冻结成只读 JSON。
- **运行期**：零 LLM。程序显示预渲染的文本和编号菜单，玩家选编号，代码推进状态。
- **元层**：角色在副本之间成长（熟练度、道具、积分、侵蚀），在主神空间里治疗、训练、兑换、查看档案，推进主线。

### 1.1 方向红线（用户反复强调）

1. **这是 MUD，不是自由跑团。** 每个状态下能做什么在生成期就枚举并写死，玩家只能从编号菜单里选。
2. **运行时零 LLM。** 全部叙事文本在编译期预渲染、校验、冻结。
3. **剧本层与数值层解耦。** 剧本只写语义占位符（考验类型、风险档）；剧本声明的叙事状态，数值层**必须有严格对应的实现**。
4. **只做单人游戏**，不做多人与社交，也不预留接口。
5. **不商用**，个人游玩的小品级作品，但剧本必须足够有趣；**必须支持中档规模**（小档内容量不够）。

### 1.2 用户偏好

- 中文交流；汇报直接给结论和建议，不要罗列一堆选项。
- 技术栈交给决策层定，原则是"优先套用最佳的架构"。
- 设计文档会交给外部模型（Gemini / GPT）审查。**现行审查方式**（用户 2026-12-12 决定）：审查重点是方案与设计是否合理，实现细节不是重点（编码时会暴露）；外部模型可以直接在 `gpt/...` 分支上修改文档并附改动清单，L1 逐条核对 diff 后决定合并，不直接推 main。
- 不要大范围搜索用户磁盘，需要文件时直接问位置。

### 1.3 已定、不再讨论的决定

- 真结局可达性只在开局检查；局内用掉道具后可以失去真结局。
- 每局只有一条存档线，不能读回早期回合；有进行中副本时禁止升级规则、目录、执行器或发行包。
- 分幕方案、整数概率公式、"本步首个实际执行到的终止效果生效"。
- 元层四条玩法数值（死亡丢 1 件非遗物、默认不退场 / 高压传承 40%、背景只是等值配点预设、休整每副本一次且须实际减免）按建议值冻结，试玩后可通过升规则版本号调整。
- 道具不能回售；除高压传承外，资产不在角色间转移。
- **试玩推迟**到游戏基本成型（契约 2.0 实现完、副本与主神空间可完整游玩）之后，届时一并校准指标阈值与元层数值。

---

## 2. 协作模式：三层模型（`CLAUDE.md` 第 1 节，强制）

| 层 | 角色 | 职责 | 禁止 |
|---|---|---|---|
| **L1 决策层** | 主对话 | 架构决策、模块划分、接口契约、验收标准、任务书；开启并管理子会话；集成验收 | 不写业务代码 |
| **L2 模块负责人** | 每个模块一个子会话 | 解读任务书、拆子任务、派给编码子代理、审核、返工、写报告 | 不改契约 |
| **L3 编码执行者** | L2 派出的子代理 | 写代码和单元测试 | 不改契约，不越出范围 |

契约（`docs/design/C0-*.md` 与 `src/aimud/contracts/`）只能由 L1 决定修改。

### 2.1 Phase 0 验证过的 L1 工作循环

1. 写任务书（模板见 `CLAUDE.md`；范例见 `docs/tasks/phase0/`）。把 `docs/design/C0-v2-acceptance-backlog.md` 中属于该模块的条目逐条抄进验收标准。
2. 开子会话并给简报：必读文件顺序（`CLAUDE.md` → 任务书 → 契约相关章节 → 已有代码与报告）、环境（第 5 节）、**共享目录纪律**（只改自己范围；禁止 `git stash` / `checkout` / `reset` / `clean`；只 `git add` 自己的路径；不推送）、发现契约问题停下报告、完成标志（验收通过、报告提交、汇报提交号）。
3. 子会话交付后，**L1 自己复跑验收命令**（测试、ruff、mypy、剧本校验、一键检查），不能只看报告。
4. 逐条裁定契约问题，写进契约文档，再把需要改代码的部分发回对应会话。
5. 互不依赖的模块并行；同一组文件同一时间只能有一个写入者。

### 2.2 经验教训

- 采纳修改意见时，先查数据从哪里来：新增读取需求要在契约的"生产与消费对照表"登记并确认提供方。
- 写代码是检验契约最有效的方式；模拟策略和指标也会出错，要看具体局面数据定位。
- 每个阶段结束时，重新检查早期列为"非目标"的内容会不会卡住下一阶段。
- 外部审查若每轮都只挑实现细节，不会收敛；审查要聚焦设计层面。

---

## 3. 文档地图（建议阅读顺序）

| 顺序 | 文件 | 内容 |
|---|---|---|
| 1 | `CLAUDE.md` | 项目规范：三层分工、技术栈、核心原则、画风。**强制** |
| 2 | 本文 | 现状与交接 |
| 3 | `docs/design/L1-scenario-compiler.md` | 编译器总体设计 v0.4.2：DSL、生成流水线 G0–G7、指标、性质、模块划分。页首列出被契约 2.0 取代的条文 |
| 4 | `docs/design/L1-meta-layer-and-product.md` | 元层与产品化设计 v0.3：角色、道具、结算、主神空间、分幕的设计意图与玩法规则 |
| 5 | `docs/design/C0-contracts-spec.md` | 接口契约基础版（1.0-rc3）：全部模型、执行语义、判定算法、错误码、模拟策略。被 2.0 修改的章节标题处有标注 |
| 6 | `docs/design/C0-v2-meta-and-acts.md` | **契约 2.0 修订（已冻结）**：元层、分幕、Phase 0 缺陷修复的规范性定义，与基础版冲突时以它为准。第 16–18 节是各轮审查问题的去向；第 13 节（流水线）仍是草案，Phase 1A 前单独冻结 |
| 7 | `docs/design/C0-v2-acceptance-backlog.md` | 契约 2.0 的实现细节验收清单（A–G 组），写任务书时逐条编入 |
| 8 | `docs/design/L1-review-rulings.md` | L1 裁定稿：外部审查意见的裁定、路线图（第 8.3 节为现行）、计量口径（第 8.2 节）、产品简化（第 9 节） |
| 9 | `docs/reports/phase0-summary.md`、`docs/reports/T-*.md` | Phase 0 集成验收总结与各模块完成报告（解释现有代码的实现选择） |
| 10 | `docs/tasks/phase0/` | Phase 0 的总览与 7 份任务书（任务书格式范例） |
| 11 | `fixtures/handwritten/design.md` | 手写小档剧本《沉钟镇》的设计，是生成器的质量标杆 |
| 12 | `fixtures/micro/README.md`、`bench/results.md` | 微型技术夹具的覆盖表；性能实测记录 |

- 迁移补录：`fixtures/micro/migration_v2.json`、`fixtures/handwritten/migration_v2.json`（1.0 → 2.0，已审核）。
- 历次外部审查报告与审查提示词已在冻结后删除，需要时用 `git show contracts-2.0:docs/design/<文件名>` 查阅：`gpt-review.md`（含 Phase 0 缺陷 C1–C6 的复现脚本，第 188–386 行）、`gpt-final-review.md`（F1–F30）、`gpt-full-recheck.md`（N01–N30）、`gpt-rc7-design-review.md`（D01–D11）、`L1-meta-layer-review.md`（Gemini）、`gap-review.md`（12 个产品缺口）、`review-prompts.md`。

---

## 4. 当前状态

### 4.1 代码（Phase 0 + P1-pre 契约 2.0 + Phase 1A 编译器流水线，已通过离线验收并完成首轮实盘加固）

| 模块 | 代码 | 作用 |
|---|---|---|
| C0 契约 2.0 | `src/aimud/contracts/` | 契约 2.0 模型、`meta.py`、`play.py`、`pipeline.py`、`llm.py`、`migrations/`、Schema 快照 |
| M1 解释器 2.0 | `src/aimud/interpreter/` | `RunnableScenario`、`step`/`successors`、分幕与离幕投影、入口偏移、`branch_limit`、`_projection` 参照开关 |
| M13 正式数值层 2.0 | `src/aimud/oracle/` | 整数百分点权重、修正裁剪与边际扣次、钩子预留、全组合整数契约测试 |
| M2 校验器 2.0 | `src/aimud/validator/` | 目录见证、多开局并集与三重预算、分幕性质、菜单保底（L1-a）、抉择后果、`Analysis` 压缩重构、文本校验工具 |
| M3 模拟与汇总 2.0 | `src/aimud/sim/` | 角色矩阵、配对随机流、分幕导航与撤离型 `evacuate`、`turn_chars_p95`、有理数精确比较、发行验收汇总器 |
| META & M11 运行时 2.0 | `src/aimud/meta/`、`src/aimud/runtime/`、`src/aimud/tools/` | 单文件 `world.json` 原子存储与崩溃恢复、确定性 `settle`、升级禁令、只读 `PlayPackage`、单存档线重放、常驻命令、JSONL 日志与 `playstats`、主神空间与独立元剧情状态机 |
| Phase 1A 编译流水线 | `src/aimud/llm/`、`seeder/`、`archetypes/`、`compiler/`、`text_gates/`、`repair/`、`critic/`、`orchestrator/` | G0–G7 完整编排、SSE 流式与 `structured_mode` (`auto/tools/json_object`)、`preflight.py` 静态区间可满足性预检、`guidance.py` G6/M8 共享写作约束、检查点续跑与分片缓存 |

- 主机全量与回归测试全绿（全仓 **2,482+ passed**；`ruff check` 与 `mypy --strict src/aimud` 113 个源文件 0 错误）。
- 三幕《无舌钟》9 项对照测试（硬门禁）与两份样板五层回归全部通过。性能实测：`Analysis` 内存从 3,318 B/状态降至 493 B/状态（峰值 RSS 降 83.7%），三幕压力骨架 14.7 万状态最慢一幕 3.20 秒、峰值 104 MB，现阶段不引入 Rust/Cython。
- **首轮实盘联调总结（2026-12-13 ~ 2026-12-14）**：见 `docs/reports/live-compile-2026-12-14/POSTMORTEM-AND-ARCHITECTURE-REVIEW.md` 及同目录 `call-traces/` 下 7 份完整脱敏调用日志。实盘暴露出的核心架构教训是：当前将过多纯机械状态机接线（30+ 条 M2 不变量）交由 LLM 通过提示词手写，导致提示词/预检“打地鼠”；建议先补完 `v5` 两处死角跑出首份真实 `G6 → G7 → play.json` 验明后半段，再推进 **“G3 骨架下沉（Compiler-Owned Mechanical Wiring）”** 架构升级。

### 4.2 设计

契约 2.0（第 0–12、14–18 节）已冻结并全部落地。第 13 节生成流水线契约（`docs/design/C0-v2-pipeline.md`）与画风规范（`docs/design/style-guide.md`）已冻结，Phase 1A 模块任务书见 `docs/tasks/phase1a/`。

---

## 5. 环境与常用命令

- Windows 10，Python 3.12，包管理用 uv。本机 uv **不在 PATH 上**：`%APPDATA%\Python\Python311\Scripts\uv.exe`。换机器时按 `README.md` 安装 uv 后 `uv sync`。
- git 主分支 `main`，远端 `origin`（GitHub 私有仓库）。提交签名用 `AiMud L1 <noreply@anthropic.com>`。
- 文档换行风格按文件各自保持（部分 CRLF、部分 LF），编辑后检查 diff 没有整文件换行变化。

```powershell
# 全量测试（约 2.5 分钟）；快速版加 -m "not slow"
& "$env:APPDATA\Python\Python311\Scripts\uv.exe" run pytest

# 校验剧本（默认小档规模与指标）
& "$env:APPDATA\Python\Python311\Scripts\uv.exe" run python -m aimud.validator fixtures/handwritten/scenario.json

# 一键检查：校验 + 四种模拟玩家各 500 局 + 指标（《沉钟镇》约 2 分钟）
& "$env:APPDATA\Python\Python311\Scripts\uv.exe" run python -m aimud.sim check fixtures/handwritten/scenario.json

# 试玩
& "$env:APPDATA\Python\Python311\Scripts\uv.exe" run python -m aimud.runtime play fixtures/handwritten/scenario.frozen.json --transcript play1.txt
```

微型夹具配套使用自己的配置：`--scale fixtures/micro/scale.json --metrics fixtures/micro/metrics.json`。

---

## 6. 关键技术风险

1. **状态空间膨胀（头号风险）。** 《沉钟镇》（10 场景、65 行为、8 知识、24 步）有 72.8 万状态，校验约 110 秒，峰值约 2.2 GB。中档靠按幕分解与离幕投影（契约 2.0 第 3–4、6 节），尚未实现。
2. **校验速度。** "生成 → 校验 → 修复"循环需要 ≤ 30 秒、≤ 1 GB；已知瓶颈是合成状态搜索。
3. **指标贴线。** 《沉钟镇》的 `option_density`、`info_drought_p90` 正好落在阈值上，阈值要在试玩后校准。
4. **文本规则。** 重复行为在状态里没有"做过"的记录，按"已知道某事"变化的文本必须同时能当成第一次读。

---

## 7. 下一步（按顺序）

1. **优先阅读 L1 裁定与架构 RFC**：
   - `docs/reports/live-compile-2026-12-14/L1-RULING-COMPILER-V2.md`（正式拍板与双轨任务书）
   - `docs/reports/live-compile-2026-12-14/RFC-COMPILER-ARCHITECTURE.md`（完整技术方案、离线反例与验证矩阵）
   - `docs/design/C0-v2-pipeline.md`（已同步 2026-12-14 四项 L1 裁定修订）
2. **轨道 1（后半段重构 + 零 API 故障注入验收，优先交付）**：落地 M4 非阻塞原子预算预占与脱敏事件日志、G6 笔记与候选联合共写 + `turn_chars_p95` 分配、G7 盲测粒度缓存与 M9 总评前持久化、原因驱动 M8 路由；离线全绿后由 L1 批准启动 18 次最小付费探针。
3. **轨道 2（前半段路线 B 联合规划器 + 路线 A 基线 + 零 API 100 种子 A/B 压测）**：落地支持 1/3/4 幕有向多入口分支与可选打断场的路线 B 规划器，重建小档/三幕《合影背面》/四幕变体，完成小档 100 + 中档（三幕 10 + 四幕 10）离线 M2+M3 A/B 对比。
4. **Phase 1A 实测验收**：小档固定 100 种子批次（自动修复后通过率 ≥ 90%，记录费用与失败归因）+ 手写中档样本通过分幕门。
5. **Phase 1B**：扩到中档 3–4 幕 100 种子（分幕分层统计，≥ 90%），验证每幕 ≤ 30 秒、≤ 1 GB。
6. **Phase 1.5**：主神空间与多副本完整元层游玩闭环验证。
7. **Phase 2**：用户试玩 5–10 个中档副本，校准指标阈值、Critic 与元层数值。

---

## 8. 交接注意事项

- 旧子会话不随本文交接；所需信息都在仓库文档与报告中，新会话从文档出发即可。
- git 历史保留完整决策轨迹；契约 2.0 冻结点为标签 `contracts-2.0`。
- 接手后第一件事：`uv sync`，跑一次全量测试确认环境，然后按第 3 节读前 8 份文档。
