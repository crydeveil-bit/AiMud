# Compiler v2 首份冻结真剧（《门厅刻痕》）实盘调优与 `medium`（三幕）预检任务书

- **日期**：2026-12-14
- **基线提交**：`2e3eebc`（`main` 分支：已合入 `feat/compiler-v2-live-blindspots` `f73b9f3`，并追加 `2e3eebc` 给 `prompts/M12a/spoiler.v1.md` 补充正反示例）
- **首份真实冻结剧本归档**：`docs/reports/live-compile-2026-12-14/v2-live-small-s1-frozen/`（28 个脱敏文件，含完整 `frozen.json`、`play.json`、`events.jsonl`、`call-summary.json`、`G1`/`G5.5`、全部 9 份 `G7` 审校与 6 份 `M8` 补丁）

---

## 一、实盘里程碑：首次端到端跑通并冻结，各项主干指标达标

| 维度 | 实盘数据（`live_v2_small_s1_v2` / 《门厅刻痕》） |
|---|---|
| `S1` → Route B + M2/M3 → `G6` 12 分片 | **全部一次通过**（0 结构回退；`S1` 53.1s，`G6` 并发 ~45s；M2 744 状态 0 错误；M3 `release_eligible=1.0`，`turn_chars_p95=170`） |
| `M12a/interactables`（11 场） | **11/11 一次全绿，0 误杀**（上一轮治本修复彻底兑现） |
| `M12a/spoiler`（14 批） | 补正反示例（`2e3eebc`）后 1 轮 20s 修补即 **14/14 全部清零** |
| 36 试次配对盲测（`M12a/blind.v1`） | `CP_mid`：**有笔记 `9/9` vs 仅选项 `5/9`**；`CP_final`：**有笔记 `9/9` vs 仅选项 `4/9`**，两题全绿无泄题 |
| `M9 Critic`（强推理审稿） | 首次即过（**158.3s**，`$0.064`），`dropped_issues = 0`（10 条意见引用 100% 合法） |
| 零 LLM 运行时实机试玩 | `play.json` 零 `truth`/`is_correct` 泄露、0 个 `[DRAFT:`；5 步到达 `ED_true` 且存档重放 100% 一致 |
| 累计费用与余额 | 含中途试验与续跑共 `$0.293`（≈ ¥2.12，正常一次冷跑到冻结预计 ~¥1.2–1.5）；当前 DeepSeek 余额剩余 `¥3.31` |

---

## 二、进入 `medium`（三幕）实盘前必须重点调优的三大板块

首份冻结真剧不仅跑通了工程闭环，更暴露出 **叙事质量（M9 Critic 实锤）**、**实盘耗时/稳定性** 与 **`medium` 规模扩容风险** 三大高价值优化空间。请协作者结合 `v2-live-small-s1-frozen/` 全部实盘产物系统诊断并落地调优：

### 板块 1：吸收 `M9 Critic` 的 10 条真实审稿意见，从上游提升剧本叙事与推理品质

归档的最终 `G7` 审校（`v2-live-small-s1-frozen/G7/09-*.json`）中，`M9 Critic` 给出了 **5 条 `error` + 5 条 `warning`（0 条幻觉 ID）**，几乎每一条都直指上游 `S1` / `Route B` / `G6` 的真实机制短板：

1. **核心证据“时空穿越”与单条笔记塞入跨场结论（M9 error #2 & warning #3）**：
   - `SC_a0_n0` 首步动作 `AC_a0_n0__stamp` 就授予了整剧唯一的 `KN_mark`，但 `KN_mark` 的正文却直接写了`“巡夜者自报称呼贴浅痕，最深处旧名同其口音”`——玩家此时根本还没去 `SC_a0_n1`，压根没见过巡夜者也没听过他自报称呼！同时 `AC_a0_n0__stamp` 的行动结果也只观察到刻痕深浅，笔记却替玩家一步写完了整条规律。
   - **请排查**：在 `small` 与 `medium` 的 Route B 规划 / `S1` / `G6/joint.v1` 中，为何出现“单知识节点被放在开局首场授予，却承载后场 NPC 特征”？应如何通过：
     - 规划层控制证据授予点与 NPC/场景的因果先后（或拆成多条独立可观察笔记 / 在首场就交代可观察对照物），
     - `S1` 与 `G6/joint.v1` 明确要求“笔记只记录当前授予动作及之前路径上**玩家亲眼可见/亲耳可闻**的事实，严禁提前引用尚未出场的人物的言行”？
2. **核心真相归属与“行动 ↔ 结局”脱节（M9 error #1 & #4 & warning #1）**：
   - `FC_mark` 说最深旧名“与巡夜者口音相同”（巡夜者是前任被替换者），但 `ED_true` 却写成“玩家按自己的口音念出最深处的字”；
   - `AC_a0_n4__west` 选的是`“沿划痕最深的一侧走”`，结果也只写沿墙走、且 `SC_a0_n4` 明说“铜牌上没有字”，而 `ED_true` 却突然变成“想起最深处那个字并念完”；
   - `ED_safe` 预设玩家“把铜牌放回原处”（开局直接撤离或守夜根本没拿过铜牌）；`ED_fail` 预设“你应了一声”（超时事件 `EV_t5` 从未让玩家应声）。
   - **请排查**：`G6/global` 渲染结局和全局事件时，目前拿到了哪些上下文？是否缺少**每个结局的全部实际入口行动（含撤离/错选/超时）摘要**、**关键终局动作的字面文案**、以及**跨场景固定道具特征摘要**（导致 `EV_t2` 写“秒针过格”与 `SC_a0_n3`/`n7` 明确写的“无指针挂钟”自相矛盾，M9 warning #2）？
3. **跨场道具/NPC 位置错乱（M9 warning #5）与中段抉择张力（M9 error #3 & #5）**：
   - `SC_a0_n3` 首访只写墙上无指针挂钟，但 `AC_a0_n3__lamp5` 却凭空出现“铜牌侧面的刻痕”和“提灯人”；排查 `G6/render.v2` 为什么会在不含铜牌/巡夜者的场景里写出它们。
   - `M9 error #3` 指出：在当前 `small` 拓扑中，玩家可经 `SC_a0_n1 → walk1 → SC_a0_n2 → lamp5 → SC_a0_n4` 完全绕过 `CP_mid`，且未拿 `KN_mark` / `FL_mid` 也可直接点 `AC_a0_n4__west` 进真结局。请从 Route B 结构规划与 M2 契约角度核查：这是有意保留的“无门控直猜容错”还是 `small` 模板里可优化的路线张力（**注意：严禁破坏 M2 `E_CP_GATED` / `E_CP_FINAL_BYPASS` 等红线**）？同时检视 `CP_mid` 错误分支为何没有写出“落入陷阱的瞬间”。

---

### 板块 2：压缩实盘耗时、减少无效修补与 `M_OPTION_LEAK` / `M_SEMANTIC_SPOILER` 一次过关率

分析 `v2-live-small-s1-frozen/events.jsonl` 与 `call-summary.json` 中暴露的 3 个工程摩擦点：

1. **首次渲染触发 28 处 `M_SEMANTIC_SPOILER`（消耗 3 轮 M8 + 约 90s）**：
   - 即使 `2e3eebc` 补了正反示例后把最后残余降到了 4 处，为什么 `G6/render.v2` 首次渲染仍会大面积触碰 `allowed_facts=[]` 限制？
   - 同时检查：`M12a/spoiler.v1` 每批最多 12 条（在 `light` 非思考模式下易串味与同批抖动），若将批大小适当收小（例如 4–6 条）或配合 `light` 档开启 `thinking=enabled, reasoning_effort=low`（本地配置建议），对准确率和总成本的权衡如何？
2. **减少 `M_OPTION_LEAK` 反复拉锯（本轮占了 2 轮 M8 + 2 次 36 试次盲测）**：
   - `G7/06` 中 `CP_mid` 与 `CP_final` 仅选项均命中 `7/9`；第 1 轮 `M8` 修完 `CP_final` 降到 `5/9` 过关，但 `CP_mid` 反升至 `8/9`——原因非常具体：**3 个选项里只有正确项单独出现了一个具体物证名词（`铜牌上的字`）**，其余两项都偏泛化（`说话时谁在应声` / `早年在门边做什么`），导致无笔记盲测模型一眼挑出“唯一提物证”的选项！
   - 请优化 `prompts/G6/joint.v1.md` 与 `prompts/M8/patch.v2.md`：明确要求同组候选必须**具体物证密度对齐**（要么三项都锚定场景中的具象物证/细节，要么三项都用同层级动作表述，严禁仅正确项携带唯一具象名词）。
3. **`M9 Critic` 单次耗时 158.3 秒（`$0.064`）——对 `medium` 是头号超时风险！**
   - 1 幕 `small`（58KB）的 `M9` 在 `strong/high` 下就跑了 **158.3 秒**，而我们 `llm_config.json` 的 `strong.stream_deadline_sec` 是 `300` 秒！
   - 到 3 幕 `medium`（体积约 2 倍、约 117KB）时，`M9` 极易逼近甚至撞穿 `300s` 流式截止线，直接超时白烧 `$0.10+`！
   - 请重点评估并优化：
     - `M9` 输入序列化能否在不丢失任何审稿所需文案/结构信息的前提下进一步去冗余压缩？
     - `prompts/M9/critic.v1.md` 能否约束思考/输出聚焦（例如限制最多输出 N 条最高优先级问题、禁止冗长展开），以及实测/推算 `medium` 下 `M9` 推荐的 `tier` / `reasoning_effort` / `stream_deadline_sec` / `max_tokens` 参数。

---

### 板块 3：`medium`（三幕）实盘前全链路离线预检与预算测算

在花费真实 API 余额跑第一本 `medium`（3 幕）之前，请用离线测试/压测把 `medium` 全链路彻底过一遍，并在报告中给出明确数据：

1. **三幕结构与规模实测（`--engine v2 --scale medium --difficulty D2 --seed 1`）**：
   - Route B 规划出的幕数、场景数、知识数、抉择点数（预计 3 题 = 54 试次盲测？）、M2 状态/边数与校验耗时、Windows 内存峰值。
2. **`S1` / `G6` / `G7` / `M8` / `M9` 在 `medium` 下的体量与边界**：
   - `S1` 输出 JSON 字节数与 `output_limit=32768` 是否充裕？
   - `G6` 总分片数、共写题组数、最大单分片输入/输出字节数？
   - `G7` `M12a/interactables` 场景数、`M12a/spoiler` 批次数、`M12a/blind` 总试次数？
   - `M8` 在三幕触发 `global` 文本修补时，请求体积与 `output_limit` 阶梯（`4096 → 8192 → 16384`）是否安全？
   - `M9` 输入总字节数，以及在 `strong/high` vs `strong/medium` 或 `stream_deadline_sec=480` 下的超时安全余量。
3. **单次 `medium` 实盘费用与配置建议**：
   - 基于《门厅刻痕》实盘的真实 token 单价（见 `v2-live-small-s1-frozen/events.jsonl`），估算跑完一本三幕 `medium` 预计需要多少 USD / CNY（当前余额 `¥3.31`，请明确判断是否足够一次 `medium` 实盘，或建议 `run_budget_usd` 应从 `0.6` 调到多少、`light` 档是否应开启 `thinking: enabled, reasoning_effort: low`）。
   - 核查三幕特有的 `advance_act`、跨幕 `CP_mid`、跨幕共享笔记、多幕 `act_goals`、`codex`、`overlays`、`interrupt` 场景是否还有任何离线死角。

---

## 三、交付要求与红线

1. 在新的特性分支开发并推送，附上一份简明清晰的《调优与 Medium 预检报告》（放 `docs/reports/live-compile-2026-12-14/`），给出：
   - 对板块 1–3 的逐项优化改动说明；
   - `medium` 三幕离线全链路压测指标、费用估算与 `llm_config.json` 建议参数表。
2. **硬红线不变**：
   - 严禁削弱 `M1` / `M2` / `M3`、盲测统计判据或合同 2.0 门禁；
   - 保持 Windows 跨平台兼容（无 Unix 专用模块、UTF-8 LF）；
   - `ruff check src tests`、`ruff format --check src tests`、`mypy --strict src/aimud` 与全部离线回归测试全绿；
   - 不调用真实付费 API，推送分支后告知分支名和核心结论，由 L1 在 Windows 主机独立验收合并后启动 `medium` 实盘。
