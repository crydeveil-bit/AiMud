# Phase 1A 首次实盘编译复盘、全量失败日志归档与架构深度反思

> 日期：2026-12-14
> 对应代码基线：`main` 分支 `ddf5936`（含 2026-12-13 ~ 2026-12-14 连续 19 笔加固提交，主机全量/回归测试全绿，M2/M3/契约 2.0 红线零放宽）
> 脱敏调用日志归档目录：`docs/reports/live-compile-2026-12-14/call-traces/`（7 份完整 `LLMCallLog` JSONL，不含密钥与原始提示词）

---

## 1. 全量实盘失败账本（2026-12-13 晚 ~ 2026-12-14 早）

共进行 **7 次实盘编译尝试**（均以 `small` / `D2` / `seed=1` 冲击首份端到端 `frozen.json` + `play.json`）。截止 `ddf5936`，**尚未产出一份完整冻结的实盘剧本**，所有运行均止步于 `G5.5`（M2/M3 校验阶段），**`G6`（正文渲染）与 `G7`（文本代码门禁、M12a 轻审校、盲测推理、M9 总评）尚未经历真实 API 检验**。

| 序号 | Run ID | 模型 / 厂商 | 日志文件 | API 调用 / 重试 | 实际花费 / 备注 | 止步阶段与失败根因 |
|---|---|---|---|---:|---|---|
| 1 | `live_small_s1` | Gemini (`gemini-4-hydrogen`) | `call-traces/01_live_small_s1_gemini.jsonl` | 22 / 9 schema + 6 http | 账号 1 耗尽（402），账号 2 免费档 20 RPD（429） | 停在 `G4/n3`。另暴露 Gemini `simplified` tools 模式剥离递归 `$defs` `CondAll.args`（已修 `7b784d1`） |
| 2 | `live_small_mimo_s1` | MiMo (`mimo-v2.6-pro`) | `call-traces/02_live_small_mimo_s1.jsonl` | 12 / 11 schema | 弃用 | 文笔好但无法稳定输出 31KB `MacroPlan`（单次 200–438s、双重 JSON 编码字符串、非流式僵死挂起 22 分钟）。推动补齐 SSE 流式 + `stream_deadline_sec` + `max_tokens` + 双重 JSON 解包 |
| 3 | `live_small_ds_s1` (v1) | DeepSeek (`deepseek-flash`) | `call-traces/03_live_small_ds_s1_v1.jsonl` | **222 / 89 schema**（其中 **52 次** `G4 json_invalid`） | **¥8.92**（¥20.00 → ¥11.08，含多轮自动 L3 回退） | 前 6 份 `G5.5` 均因 `local.progress` 过多 + `effectful_once` 过多触发 `E_EDGE_BUDGET` 状态空间爆炸；`daac1bd` 压至 **6,530 状态 / 1.5 秒** 后，第 7 份暴露 3 个缺失提示的 M2 报错：`E_CP_MID_NO_EFFECT`、`E_METRIC_CLOCK_PRESSURE (4/15)`、`E_SUMMARY_UNDELIVERED`，触发自动 L3 回退且反馈在 `G2` 后被清空导致下游 `G4` 失忆空转 |
| 4 | `live_small_ds_v2` | DeepSeek (`deepseek-flash`, `mid/light=json_object`) | `call-traces/04_live_small_ds_v2.jsonl` | **16 / 1 schema**（首次通过率 **93.8%**） | **¥1.01**（¥11.08 → ¥10.07，错峰，挂 `_rollback` 硬拦截） | 前 6 类问题全部一次通过！在 `G5.5` 拦截到 3 个漏网点：① `G2` 误把 `clock_cmp` 当步数写 `ge 4`/`ge 8`（5 个 `E_DEAD_EVENT`）；② `cost` 档位声明了不可能发生的 `down` 跨档（2 个 `E_DEAD_EVENT`）；③ `G4` 非终局题场景私自放真结局（`E_CP_FINAL_BYPASS`） |
| 5 | `live_small_ds_v3` | DeepSeek (`deepseek-flash`) | `call-traces/05_live_small_ds_v3.jsonl` | **15 / 1 schema**（`json_invalid = 0`） | **¥0.90**（¥10.07 → ¥9.17，错峰，硬拦截） | v2 的 3 个问题全部清零。拦截到 1 个静态报错：`E_CP_GATED`（普通场景 `SC_a0_n5` 调查动作顺手写 `set_flag(FL_cp_mid, False)`）。本地 0 费用内存去掉该写入后重跑 M2，提前暴露第 2 点：`E_DOOM_UNCONTROLLED`（普通 `survive` 出口也绑了 `FL_cp_mid == True` 导致末格征兆前无征兆死局）；内存再去掉该绑定后 M2 **`ERRORS = 0`**（`clock_pressure=0.667`, `cost_dilemmas=20`, 8,380 状态） |
| 6 | `live_small_ds_v4` | DeepSeek (`deepseek-flash`) | `call-traces/06_live_small_ds_v4.jsonl` | **16 / 1 schema**（**G4 全 8 场 0 重试、0 `json_invalid`**） | **¥1.10**（¥9.17 → ¥8.07，硬拦截） | **所有逻辑/状态空间/死局/时钟/门控/冗余门禁 100% 一次过关！** 唯一报错是我方 `g3_skeleton.py` 算术 Bug：`G2` 给 `scene_budget=[8,10], action_budget=[60,78]`，`G3` 机械取下限 8 场景导致下发 `min_actions=7..8`，把 `option_density` 顶成 `8`（上限 `7`） |
| 7 | `live_small_ds_v5` | DeepSeek (`deepseek-flash`) | `call-traces/07_live_small_ds_v5.jsonl` | **25 / 6 schema**（1 次 G2 + 5 次 G4 `json_invalid`） | **¥1.92**（¥8.07 → ¥6.15，8:30 后进入正价 2× 时段，硬拦截） | `G3` 正确展开为 10 场景，`option_density` / `E_DOOM_UNCONTROLLED` / `clock_pressure=0.467` / `cost_dilemmas=18` 全部通过。拦截到 2 个新暴露耦合死角（见第 3 节） |

**DeepSeek 累计实际花费**：¥20.00 充值 → 当前余额 **¥6.15**，总消耗 **¥13.85**（其中 v1 修复基础设施与状态空间前占 ¥8.92，v2–v5 四次带硬拦截的单次诊断共占 ¥4.93）。

---

## 2. 迄今已提交并验证通过的 19 笔改动（`7fc7582..ddf5936`）

全部改动已通过主机侧 `pytest`（全量 2,482 项 + 后续增补 71 + 30 + 11 项回归测试）、`ruff check src tests`、`mypy --strict src/aimud`（113 源文件 0 错误），**`src/aimud/validator/`、`src/aimud/contracts/config.py`、`src/aimud/sim/` 零放宽**：

1. **LLM 协议与韧性层**（`7fc7582` ~ `4813d44`, `e7ce090`, `3654eb6`）：
   - 支持 `reasoning_effort`、`thinking` 开关、SSE 流式传输（`stream` + `stream_options.include_usage` + `stream_deadline_sec` + `max_tokens`）；
   - 新增 `ProviderEndpoint.structured_mode`（`auto / tools / json_object`），`auto` 下遇到真正 JSON 解码失败自动切换 `json_object`；
   - 修复递归 `$defs`、双重编码工具参数、SSE 工具索引/空参数边界、HTTP 429 `Retry-After` 退避、超时重试上限 1、安全审查拒答快速失败与截断识别；
   - 脱敏、可执行的 L0 Schema 错误反馈（不泄露提示词与原始输出）。
2. **状态空间与编译器静态预检层**（`daac1bd`, `3654eb6`, `0207faf`, `2e75588`, `ddf5936`）：
   - 幂等知识调查优先 `repeatable`、限制 `local.progress <= 1`、压缩小档 12/15 步时钟、修正 `G3` `local_flags` 可逆上限与 `scene_count`/`min_actions` 密度配平（`option_density`）；
   - 新增 [src/aimud/compiler/preflight.py](../../../src/aimud/compiler/preflight.py) 区间可满足性预检：覆盖 `clock_cmp` / `progress_cmp` / `item_cmp` / `tier_cmp` 越界永假、单调 `cost` 档位不可达 `down` 跨档、`true_end` 绕过终局题、抉择点 `consume_flag` 独占所有权、M2 证据闭包变相门控（`E_CP_GATED`）、`E_EVENT_AT_INIT`、`E_CP_MID_NO_EFFECT` 同效候选、无非终止写入来源的变量/死结局。
3. **尚未实盘的 G6 / G7 / M8 预防性加固**（`3654eb6`, `ddf5936`）：
   - 新增 [src/aimud/text_gates/guidance.py](../../../src/aimud/text_gates/guidance.py) 为 G6 与 M8 逐文本位下发精确字数上限、许可事实、禁词表、候选等长公式（`10 × max <= 13 × min`）、交互白名单与 `turn_chars_p95 <= 350` 约束；
   - `G7` 轻审校缓存同输入结果（局部修文不重复付费）、`M8` 纯文本重试耗尽优先局部重绘 G6 而非全剧 L4 重建、跨层回退反馈保留、`G2/G4` 阶段重试脱敏诊断。

---

## 3. `live_small_ds_v5` 暴露的 2 个待修死角（尚未编码，交由协作者处理）

### 待修 #1：`E_CP_GATED` —— 中段题候选动作兼任终局题供证
- **现象**：`live_small_ds_v5` 中，中段题 `SC_a0_n1` 的候选 `AC_a0_n1__mid_forge` 同时写了：
  - `set_flag(FL_mid_answered, True)`（自己的中段消费标记）
  - `grant_knowledge(KN_ring_loop)`（而 `KN_ring_loop` 是终局题 `CP_final_name` 推理依赖的知识！）
  - 与此同时，终局题 `SC_a0_n4` 的候选 `enabled_when` 依赖 `flag(FL_mid_answered, True)`。
  - M2 的 `_check_gated` 判定：`AC_a0_n1__mid_forge` 写入了 `CP_final_name` 门控变量 `FL_mid_answered`，同时授予了 `CP_final_name` 依赖的知识 `KN_ring_loop` → 报 `E_CP_GATED`。
- **说明**：我方新路由已正确判断只需定向回退 `G4/SC_a0_n4` 单个场景（被全回退拦截钩子截停），但源头应在 `G4` 预检直接禁止：**任何 `mid` 抉择点候选动作，不得授予后续 `final` 抉择点推理依赖的知识（或其摘要材料）**。

### 待修 #2：`E_REDUNDANCY_FINAL` —— 早期 `tick` 事件免费发核心线索，在 10 场景环图下抢跑失效
- **现象**：本地在内存去掉待修 #1 后对 `live_small_ds_v5/G5.5` 跑 M2，暴露 2 条 `E_REDUNDANCY_FINAL`：
  - `EV_tick1_open`（第 1 格 = 第 3 步）无条件授予 `KN_yan_left_hand`；但 10 场景环图下，G3 把该知识的 3 个 `must_provide` 调查动作分配在 `SC_a0_n5`、`SC_a0_n6`、`SC_a0_n7`（距起点 4–5 步）。玩家走到之前，第 3 步 `EV_tick1_open` 已经免费发完了，导致 3 个场景动作全部不再“新授予”该知识，独立有效途径数掉到 **1 条**（要求 ≥ 3）。
  - 同理 `EV_tick2_log`（第 2 格 = 第 6 步）抢跑覆盖了 `SC_a0_n6..n8` 对 `KN_lin_missing` 的独立调查途径（掉到 2 条）。
- **修法**：
  - `prompts/G2/macro.v1.md` + `g2_macro.py` 预检：**`tick` 时钟事件禁止无条件授予需要独立冗余供给（`required_redundancy >= 2`）的核心推理线索**（时钟事件用于环境推进、压力升级、征兆与超时；核心证据由玩家在场景中通过独立途径查获，或在确需事件供给时严格检查不会抢跑覆盖场景最短到达距离）。

### 附带观察（待一并核查）
- `live_small_ds_v5` 中 `G4` 在 `structured_mode="json_object"` 下仍出现了 **5 次 `$:json_invalid`**（此前 v2/v3/v4 合计仅 1 次），而 `G2` 在 `strong`（`auto`）下出现 1 次 `$:json_invalid`。需要排查 DeepSeek 在 `thinking=enabled` + `json_object` + `stream=true` 下为何偶发无效 JSON（例如是否发生流式截断但未报 `length`、中文引号未转义，还是 `content` 含尾随字符），必要时在受控测试中记录脱敏失败形态分类（`empty` / `truncation` / `decode_error_pos`）。

---

## 4. 核心深度反思：为什么死角似乎修不完？方向错了吗？架构怎么改？

这是本报告最重要的一节，直接回答用户的三个根本疑问。

### 4.1 先看事实：方向没有错，M2 反而证明了自己不可替代
回顾 v1 → v5 拦截到的每一个错误：
- v1：状态空间爆炸、中段选什么都一样、第 4 步直接点真结局；
- v2：4 格时钟写了第 8 格才触发的死事件、只升不降的代价写了下降事件、普通房间直接绕过终局题拿真结局；
- v3：调查动作误把中段标记重置、普通撤离出口被中段题锁死导致无征兆死局；
- v4：每屏塞满 8–10 个按钮（我方 `g3_skeleton` 算术 Bug）；
- v5：第 3 步时钟事件把谜底线索免费发完，导致后半圈 3 个调查点全成摆设。

**如果去掉 M2，这些剧本都会“顺利生成”——但每一个都是玩 5 分钟就穿帮的坏游戏。** 这恰恰是 AiMud 区别于市面上“自由跑团 / 纯 prompt 文本冒险”的核心护城河。

而且数据证明系统并非原地打转，而是在**剧烈收敛**：
- `v1`：222 次调用、89 次重试、¥8.92；
- `v2–v4`：15–16 次调用、仅 1 次重试、**¥0.90–1.10/轮**；`v4` 甚至实现了 **M2 全部逻辑门禁 100% 一次通过**，只差我方 `G3` 的 1 个算术 Bug。

### 4.2 真正根源：不是 LLM 不可控，而是我们的架构把“机械接线边界”画得太低了

为什么还是连续 5 轮每轮冒出 1–2 个新死角？

**因为当前架构在强迫 LLM 用中文提示词从零“手写一个满足 30+ 条形式化不变量的 JSON 状态机程序”！**

仔细看我们花了一整晚加进提示词和预检的规则清单：
1. `E_EDGE_BUDGET`（知识调查用 `repeatable`，不建无用 `progress`）
2. `E_CP_MID_NO_EFFECT`（中段候选须设不同分支标记并联动条件事件）
3. `E_METRIC_CLOCK_PRESSURE`（终局候选须加 `clock_cmp` + `FL_cp_mid`）
4. `E_DOOM_UNCONTROLLED`（普通 `survive` 撤离出口不得绑 `FL_cp_mid`）
5. `E_CP_FINAL_BYPASS`（只有终局正确候选能触发 `true_end`）
6. `E_CP_GATED`（`consume_flag` 独占、中段候选不授终局线索）
7. `E_REDUNDANCY_FINAL`（早期 `tick` 不抢跑发核心线索）
8. `E_DEAD_EVENT`（`clock_cmp` 域界、`cost` 不写 `down`、不建 `EV_final_*`）
9. `E_METRIC_OPTION_DENSITY`（单场可选非展示项控制在 5–7 个）

**这里面没有哪怕一条是“写故事 / 写诡秘氛围 / 设计推理诡计”！全部都是 100% 确定性的状态机接线不变量。**

把 30 条强耦合的数学不变量塞进 prompt，祈祷 LLM 在一次 3 万 token 的生成里同时不犯任何一条错——这在工程上必然演变成**提示词打地鼠**：每多塞 1 条规则，提示词变长、LLM 注意力被稀释、思考 token 暴涨（`G2` 每次思考 30K–49K tokens 耗时 2–3 分钟，绝大部分算力都在跟 DSL 语法和状态机规则搏斗，而不是构思好故事！），偶尔漏 1 条就整轮重跑。

### 4.3 架构级解法：**骨架下沉（Compiler-Owned Mechanical Wiring）**

真正能让 AiMud 稳定做到 **≥ 90% 一次过 M2、成本降一半、且完全不牺牲剧本趣味性和 M2 严谨性** 的架构优化，是**重划“确定性代码 vs LLM”的职责边界**：

| 层级 | 当前边界（LLM 负担过重） | 优化后边界（骨架下沉，按构造正确） |
|---|---|---|
| **G1 真相圣经** | LLM 创作真相、事实、实体、时间线 | **不变**（LLM 最擅长的创意核心） |
| **G2 宏观设计** | LLM 同时构思剧情 **+ 手写全部底层 `global_events`/`Condition`/`Effect`/`tick` 绑定/`tiered.cross_events`** | **大幅瘦身**：LLM 只输出**语义级剧情规划**（线索与结论图、中段/终局题及候选语义、结局简介、时钟氛围种子、代价主题）。**底层状态变量、分支标记、超时/征兆 tick 事件、单调跨档事件全部由代码确定性合成！** |
| **G3 确定性骨架** | 只生成场景拓扑 + 空合同（`must_provide` / 预算数字），把所有 Action/Condition/Effect 甩给 G4 手写 | **下沉为“机械动作桩生成器”**：代码直接生成全部**必选机械动作桩**（带精确 `id`/`repeat`/`visible_when`/`enabled_when`/`effects`/`cost_tags`）：<br>① 全部出口移动动作；<br>② 中段与终局抉择点候选动作（消费标记、分支标记、终局 `clock_cmp`、`end_scenario` 全部写死）；<br>③ 保底 `survive` 撤离出口（位置与 `clock_cmp` 精确算好，数学保证 0 死局）；<br>④ 核心线索独立供给槽位（`repeatable` + `grant_knowledge` + 至少 2 处 `mid/heavy` 代价槽） |
| **G4 场景填充** | 从零手写 6–10 个完整 Action DSL + 局部事件 | **从“编程”变为“叙事填空 + 受控风味扩展”**：为 G3 给出的每个动作桩填写 `label` 种子、互动对象、`narration_seed`、可选检定与结果种子；最多额外补充 0–1 个纯风味/局部展示动作（不允许篡改桩的机械效果、禁止写全局 `consume_flag` / `true_end`） |
| **G5 / G6 / G7** | 叠加段、中文文学渲染、M12/M12a/盲测/总评 | **不变**（全部创意与文笔质量由 LLM 发挥，全部底线由 M2/M3/G7 严守） |

#### 骨架下沉后的直接收益
1. **85% 以上的 M2 结构错误按构造归零**：`E_CP_GATED`、`E_CP_MID_NO_EFFECT`、`E_CP_FINAL_BYPASS`、`E_DOOM_UNCONTROLLED`、`E_METRIC_CLOCK_PRESSURE`、`E_METRIC_OPTION_DENSITY`、`E_REDUNDANCY_FINAL`、`E_DEAD_EVENT`、`E_SUMMARY_UNDELIVERED` 全部从“靠 LLM 别写错”变成“代码构造保证不可能错”。
2. **剧本质量反而上升**：`G2`/`G4` 卸下 30 条机械语法包袱后，思考预算全部用在推理结构、诡计反转、场景细节与氛围描写上，不会为了凑规则把剧情写僵。
3. **成本与速度大幅下降**：`G2` 不再需要 40K tokens 纠结 DSL 细节，`G4` 输出结构更小更规整，单剧本从 15 分钟/¥3+ 有望压到 **5 分钟 / ¥1 以内**，为 Phase 1A 100 种子批测和 Phase 1B 中档 3–4 幕铺平道路。
4. **零违背任何项目红线**：M2 校验器、M3 发行指标、契约 2.0、单人菜单 MUD、运行期零 LLM 全部原封不动。

---

## 5. 给协作者的建议执行顺序

建议分两步推进，**先拿确定性结果恢复信心，再做架构升级根治问题**：

### 第一步：最小成本先跑出首份真实 `G6 → G7 → play.json`（验证未实盘的后半段！）
在投入重构前，先验证至今从未经历过真实 API 的 **G6 渲染 + G7 盲测/轻审校/总评 + M8 文本修复** 链路有没有隐形坑：
1. 补齐第 3 节的 2 处小预检（`G2` 禁早期 `tick` 抢跑发核心线索、`G4` 禁中段候选授终局线索）并排查 `v5` 的 5 次 `G4 json_invalid` 原因；
2. 错峰时段跑 1 次完整编译（允许单场景 `L2/G4` 局部修复，不盲目全量 `L3` 重跑），拿到首份真实 `frozen.json` + `play.json`，亲自用 `python -m aimud.runtime play` 试玩一局，同时摸清 G6/G7 的真实通过率与花费。

### 第二步：立项并实施“骨架下沉（G2 语义瘦身 + G3 机械动作桩生成）”
1. 基于第一步摸清的 G6/G7 实盘数据，由 L1 冻结“G3 机械动作桩”的内部编译契约（不改动对外 C0 `Scenario` / `PlayPackage` 契约）；
2. 在中档 3 幕压力场景与小档 100 种子批测之前落地该重构，把“结构一次过 M2 率”从目前的打地鼠状态推高到 **90%+**，再推进 Phase 1A 100 种子验收与 Phase 1B 中档多幕生成。

---

## 6. 激进端到端流程重构提案（Compiler v2）与 DeepSeek Harness (DSH) 定位评估

> 2026-12-14 补充：用户明确同意可以做更激进的流程重构（不局限小修小补），同时要求评估 DeepSeek 开源的 **DSH（DeepSeek Harness）** 是否适合整合进本次改进。

### 6.1 激进流程重构：5 项架构级升级（严守全部红线）

不改动对外 C0 `Scenario` / `PlayPackage` 契约，不放宽 M2/M3 任何一条规则或阈值，仅彻底重构内部编译流水线：

1. **反转编译顺序——Program-First 参数化抽象底盘合成器（`G0.5`）**
   - 在调用任何 LLM 之前，由确定性 Python 按 `(scale, difficulty, seed, SeedCard)` 程序化合成完整的抽象机械底盘（覆盖 `small` 单幕与 `medium` 3–4 幕）：
     - 分幕、时钟、征兆与超时事件（严禁早期 `tick` 发放核心线索）；
     - 多样化拓扑（`ring` / `hub` / `branch` / `interrupt`）与全部场景出口；
     - 抽象知识节点、结论 DAG、中段/终局抉择点（含独占 `consume_flag`、分支标记与联动事件、终局 `clock_cmp`、真结局独占交付）；
     - 保底 `survive` 撤离出口（数学保证 `E_DOOM_UNCONTROLLED = 0`、`clock_pressure ∈ [0.40, 0.75]`、`safe_min_turns >= 8`）；
     - 独立线索供给槽（`repeatable`）与 `cost_dilemmas` 代价槽（`option_density ∈ [4, 6]`、`meaningful_ratio >= 45%`、`display_ratio <= 8%`）。
   - **0 API 费用本地闭环**：用占位文本在本地 1 秒内直接跑真实 M2 + M3，不达标毫秒级换参重试；确保 **还没花 1 分钱 API 费，结构层就已 100% 数学过关**。
2. **压缩 7 层 LLM 为 3 层纯语义/创作阶段**
   - **S1（叙事圣经 + 抽象槽位语义绑定，1 次强模型调用）**：输出 `Truth` 及各抽象知识/结论/抉择/场景/结局/事件的叙事含义与种子，彻底不碰 `Condition`/`Effect`/`clock_cmp` 等底层 DSL；
   - **S2（场景创意填充与受控风味扩展，支持 2–3 场景合批）**：为底盘动作桩填标签种子、互动对象、叙事种子、合法白名单内可选检定与氛围叠加段，锁定底层机械效果不被篡改；
   - **S3（文学渲染与就地门禁，优化后的 G6/G7）**：把 95% 的模型算力集中在诡秘文笔、推理张力与盲测可玩性。
3. **确定性自动修剪 Pass（消灭无意义的 LLM 回退）**
   - 死掉的装饰性 `overlay`/标签变体 → 静默裁剪（0 token）；
   - 超标的非必需风味展示动作（`display_ratio` / `option_density`）→ 按优先级确定性删减（0 token）；
   - 导致 `luck_dependency` 超标的可选检定 → 确定性降风险或去检定（0 token）。
4. **`G6` 分片就地代码文本门禁**
   - 每渲染完一个分片立刻在内存中跑 5ms 确定性文本门禁（禁词、感叹号、字数上限、候选等长比 `10×max ≤ 13×min`、交互白名单覆盖、剧透词、`turn_chars_p95`），违规槽位当场微修，绝不拖到 `G7` 全剧返工。
5. **100 种子 0 元离线压测门槛**
   - 先在纯本地跑通 **small 100 种子 + medium（3 幕）10 种子** 的“底盘合成 → 真实 M2 → 真实 M3”离线压测（100% 通过且结构指纹多样性达标，花费 ¥0.00），再接真实 API 跑端到端。

---

### 6.2 DeepSeek Harness（DSH）的架构定位与整合建议

**DSH（`deepseek-ai/deepseek-harness`，MIT 开源）** 是 DeepSeek 推出的插件化 **Node.js / TypeScript Agent Harness**（基于 Cordis 元框架，支持工具调用循环、会话管理、CLI / Headless / Web UI，兼容 DeepSeek 与 OpenAI 协议模型）。

针对 AiMud 的精确工程定位：**不要用 DSH 替代 Python 确定性核心，而是“内核保纯 Python、外层可选接 DSH”**。

| 维度 | 结论 | 原因 |
|---|---|---|
| **替换核心编译流水线 / 状态机修复** | ❌ 不建议 | ① AiMud 全栈（C0/M1/M2/M3/M11/M13）为纯 Python 3.12，引入 Node.js 进编译内核会增加跨语言 IPC 与部署负担；② 靠 Agent 多轮工具循环去“边报错边修状态机”反而比 `G0.5` 底盘先行更慢、更烧上下文 token（每轮重传历史）。 |
| **作为外层可视化工作台 / 交互式精修外挂** | ✅ 强烈推荐（可选整合） | 把 AiMud 的 `validate`、`sim check`、`text_gates`、`patch`、`compile` 封装成标准 CLI / MCP 工具插件挂载到 DSH：开发者可在 DSH Web UI 里可视化监控单剧编译、针对 G6/G7 盲测或文笔问题让 DeepSeek 交互式精修，甚至作为本地开源编码/编剧代理使用。 |
| **借鉴 DSH 的 Tool-Loop 范式到 Python 内核** | ✅ 推荐 | 在纯 Python 内部对局部受控环节（如 S3/M8 文本微修）借鉴“有界 2–3 轮工具自检循环”（调用本地 5ms 代码门禁工具当场自查自修，吃满 DeepSeek Prompt Cache），不引入 Node.js 运行时依赖。 |

**结论给协作者**：本次重构以 **6.1 节的纯 Python Compiler v2（G0.5 底盘先行 + 三层语义生成 + 确定性修剪 + 100 种子离线 M2/M3 压测）** 为绝对主线；DSH 定位为**外层可选工具集成层**（只需保证 AiMud 暴露干净的 JSON CLI / MCP 工具接口即可零侵入接入，不把 Node.js 耦合进 `src/aimud/` 核心包）。
