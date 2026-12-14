# Compiler v2 首次实盘（`live_v2_small_s1` /《第七道刻痕》）问题复盘与全链路死角排查任务书

- **日期**：2026-12-14
- **基线提交**：`fb66b22`（`main` 分支，在 `7d58753` 基础上含本地两笔实盘修复 `2df928a`、`fb66b22`）
- **实测配置**：`--engine v2 --workers 4 --scale small --difficulty D2 --seed 1`，模型为 DeepSeek V4.1 Flash（`strong=high`、`mid=low`、`light=disabled`，`stream=true`，`structured_mode=json_object`）
- **实测产物目录**：`docs/reports/live-compile-2026-12-14/v2-live-small-s1/`（29 个脱敏文件，涵盖 4 轮完整 `events.jsonl`、8 份 `G7` 审校快照、5 份 `M8` 补丁、原稿与修复后完整组装 `Scenario`、`call-summary.json`）

---

## 一、总体判断：Compiler v2 主干已经成立，但 `G6 ↔ G7 ↔ M8` 闭环存在关键信息断层

相比旧版 `legacy` 管线在 `G5.5` 连夜陷入 DSL 打地鼠，本次 `--engine v2` 首次真实 API 实盘验证了架构升级的核心假设：

| 阶段 | 实盘结果 | 关键指标 |
|---|---|---|
| `G0` + `S1` 语义意图 | **一次通过** | 47.4s，产出完整推理意图《第七道刻痕》（7 盏壁灯 / 铜扶手七道刻痕 / 登记册六个名字） |
| Route B Python 联合规划 + 全量 M2 + M3 | **一次通过，0 错误** | **2.5s**（旧版耗费整晚仍卡死于此） |
| `G6` 见证前缀共写 + 并发分片渲染（`workers=4`） | 修掉 `locked_terms` 回抄后 **100% 一次通过** | `G6/questions-CP_mid` 13.2s；剩余 8 分片 42.6s 并发通过 |
| `G7` 代码门禁 + `check_menu_plan` + 全文 M3（`turn_chars_p95`） | **一次通过，0 错误** | 本地全绿 |
| `G7` `M_SEMANTIC_SPOILER`（14 批） | **全部转绿** | 原稿 2 处微剧透经 `M8` 1 轮精准清零，后续单次 0.01s 缓存命中 |
| `G7` `M_UNDECLARED_INTERACTABLE`（11 场） | **卡在最后 1 场** | 经 `fb66b22` 修复后由 9/11 误杀降为 3/11，再经 2 轮 `M8` 降为 **1/11（仅剩 `SC_a0_n0`）**，被 L1 护栏主动刹停（零回退） |
| `G7` 盲测（`M12a/blind`）+ `M9` Critic + 冻结 | **尚未抵达** | 受上面最后 1 处拦住，但本文已把将要喂给盲测与 M9 的真实组装剧本一并归档供预先排雷 |

**4 轮累计账单**：`$0.241` USD（约 ¥1.75 CNY，含 3 轮旧版误杀空转 + 2 轮新版 `M8` 盲猜），**0 次 L2/L3/L4 结构回退**。

---

## 二、4 轮实盘时间线与归档索引

详见 `v2-live-small-s1/call-summary.json`、`v2-live-small-s1/events.jsonl` 与 `v2-live-small-s1/results/`：

1. **Run 1（`7d58753`，`$0.0596`，9 次调用）**：
   - `S1` → Route B + M2 + M3 → `G6/questions-CP_mid` → `G6/SC_a0_n1..n3` 全过；
   - 仅卡在 `G6/SC_a0_n0`：`G6/render.v2` 把 `locked_terms.journals` 原样抄进了输出 `journals`，且 `check_part()` 只报泛化 `E_RENDER_INCOMPLETE` 未说明多余/缺失槽名。
   - **已在 `2df928a` 修复**。
2. **Run 2（`2df928a`，`$0.1311`，94 次调用，3 轮 `M8`）**：
   - 断点续跑，`G6` 剩余 8 分片 **42.6s 一次全绿**；代码门禁、`check_menu_plan`、全文 M3 一次全绿；
   - 进入 `G7` 后爆发 **`M_UNDECLARED_INTERACTABLE` 大面积误杀（9/11 场景）**（见 `G7/01-G7-a76326be51da.json`）：根因是 `v2` 的 `lowering.py:210` 硬编码 `interactables=[]`，而旧 `prompts/M12a/interactables.v1.md` 写着“只要未声明就报”；
   - `M8` 被迫空转 3 轮（`patches/patch-01..03`），不仅仍剩 6 场误杀（`门框`/`门洞`/`墙缝`/`亮痕`），还把原稿高质量意象（`铜扶手`、`登记册`、`镜面`）削弱成`墙沿`/`一页纸`/`内侧的痕迹`。
   - **已在 `fb66b22` 修复提示词**（空 `interactables` 仅对照 `menu`，排除纯建筑/氛围与离场背景）。
3. **Run 3（`fb66b22`，`$0.0024`，11 次调用，6.52s）**：
   - 在 Run 2 留下的 `G6` 上复跑 `M12a/interactables`，14 条 `spoiler` 100% 缓存命中；
   - 11 场中 **9 场一次通过**，仅剩 `SC_a0_n0`（`摊开的那页只有六个名字`）与 `SC_a0_n9`（`摊开的册页`），被 L1 护栏立即刹停（`G7/05-G7-52606607c98a.json`）。
4. **Run 4（`fb66b22`，`$0.0480`，25 次调用，2 轮 `M8`）**：
   - 将 `G6` 回切至未受损首轮原稿 `G6-01-original-4038bee3228b.json`（保留`铜扶手`/`登记册`/`镜面`文笔），放行最多 2 轮 `M8` 纯文本修补；
   - 第 0 轮 `G7`（`G7/06`）：3 场 `M_UNDECLARED_INTERACTABLE`（`SC_a0_n0`/`n6`/`n9`）+ 2 处 `M_SEMANTIC_SPOILER`（`SC_a0_n1`）；
   - `M8` 第 1 轮（`patches/patch-04-8a4361d15d44.json`，60.8s，`$0.0185`）：**两处剧透 1 轮清零**；但 3 场交互提示仍未清完（`G7/07`）；
   - `M8` 第 2 轮（`patches/patch-05-e5cb78b98b8f.json`，91.7s，`$0.0255`）：`SC_a0_n6` 与 `SC_a0_n9` 均转绿，**全场仅剩 `SC_a0_n0` 一句 `摊开的那页只有六个名字`**（`G7/08`），触达 2 轮护栏停止。

---

## 三、已确认的核心根因（必须彻底治本）

### 根因 1：`M8` 修复 `M_UNDECLARED_INTERACTABLE` 时完全“蒙眼盲改”（最痛点！）
- **代码位置**：
  - `src/aimud/text_gates/model_gates.py:95-110`：轻模型挑出的具体对象词已做过原文子串校验（`any(name in text for text in prose)`），但这些词只拼进了 `issue.message`，`issue.refs` 仅填了场景级 `[scene.id]`（如 `["SC_a0_n0"]`）。
  - `src/aimud/repair/router.py:155-160`：出于防注入设计，发给 `M8` 的 `issues` 仅包含 `code`、`layer`、`severity`、`safe_issue_refs(i)`，**不传 `message`**。
  - `src/aimud/repair/diagnostics.py:73-122`：`text_focus` 对 `E_NO_MENU_PLAN`、`M_BLIND_INFERENCE_FAIL`、`turn_chars_p95` 都构造了精细 `diagnostics`，唯独对 `M_UNDECLARED_INTERACTABLE` 只加了 `focus.scene_scope.add(ref)`，**既没给命中槽位，也没给命中词句**。
- **实盘恶果（铁证见 `patches/patch-04` 与 `patches/patch-05`）**：
  - `M_SEMANTIC_SPOILER` 因为 `refs` 精确到 `["AC_a0_n1__east/label", "0"]`，`M8` 第 1 轮就精准修复；
  - 而 `M_UNDECLARED_INTERACTABLE` 下，`M8` 面对 `SC_a0_n0` 整整 10+ 个文本槽完全不知道哪句触发了报错：
    - 第 1 轮盲目把 `铜扶手`、`登记册`、`镜面` 改成了 `墙面内侧`、`光影里`、`一件旧物`、`旁边的平面`（严重伤害文笔！），却保留了真正报错的 `摊开的那页只有六个名字`；
    - 第 2 轮依然猜偏，只改了 `AC_a0_n0__stamp/label[1]`（`镜中 → 光影中`），完全没动 `AC_a0_n0__stamp/outcome/success/text`！

### 根因 2：`v2` 下 `interactables=[]` 与 `M12a/interactables` 审查口径及 `outcomes` 语义冲突
- `src/aimud/compiler/planner/lowering.py:210` 在 `v2` 下固定输出 `interactables=[]`。
- 同时 `prompts/M12a/interactables.v1.md` 仍会把 `outcomes` 里**玩家点完调查动作后已经直接看到的证据观察结论**（如 `低头，摊开的那页只有六个名字`）当成“未声明交互对象”。
- 即使真是正文/菜单不对齐（例如原稿 `SC_a0_n0` 首访写`门厅中央的登记册摊开着`，而按钮只写`查看铜扶手内侧的痕迹`），`M8` 也应当**优先在相关菜单项 `label` 补齐语义对应**（如`核对铜扶手刻痕与登记册`），而不是把正文里的核心道具全部删成“旧物 / 平面”。

### 根因 3：`G6` 生成侧未提前对齐 `menu` 与首访/结果中的关键实体
- 对比 `assembled-original.json` 可见，原稿 `SC_a0_n0`、`SC_a0_n6`、`SC_a0_n9` 都在 `first_visit` / `outcomes` 写了 `登记册`、`铜镇纸`、`镜面朝下扣着`，但 `G6/render.v2.md` 生成对应 `menu` 标签时没顺手覆盖这些实体，导致白白多花 1–2 轮 `M8`（每次 60–90 秒，占了整次编译一半以上耗时与费用）。

---

## 四、请协作者重点排查的全链路“死角清单”

我们不希望再出现“修完一个坑、实盘跑一步又踩下一个坑”的循环。请协作者结合归档的真实产物（`v2-live-small-s1/assembled-original.json`、`assembled-latest.json`、`G5.5`、`G1`、`events.jsonl`），**把从 `S1 → Route B → G6 → G7 → M8 → M9 → Freeze`（以及 medium 多幕场景）完整扫一遍，列出并修复所有真实死角**：

### 死角 A：全量 `Issue` 到 `M8` 的“盲修”审计
- 逐一检查 `src/aimud/repair/router.py`（`_TEXT`、`_CROSS`）与 `src/aimud/repair/diagnostics.py`、`src/aimud/text_gates/guidance.py`：
  - 除了 `M_UNDECLARED_INTERACTABLE`，还有哪些错误码（例如 `M_OPTION_LEAK`、`E_STYLE_FORBIDDEN`、`E_SPOILER_TERM`、`E_INTERACTABLE_UNCOVERED`、`E_TEXT_LENGTH`、`E_CP_ASYMMETRIC`、`M_SEMANTIC_SPOILER` 等）在发给 `M8` 时**丢掉了关键定位信息**（精确槽位、命中词、超长字符数/上限、禁用词、候选长度差、许可事实等），导致 `M8` 盲猜或反复 `patch_rejected`？
  - 在不引入任何 prompt injection 风险的前提下（只回传经代码对原文校验过的安全结构化切片 / 代码计算的标量），把所有这类信息断层一次性补齐。

### 死角 B：`v2` `lowering.py` 的 `interactables=[]` 与 `M12a/interactables` 的长期定位
- 请评估并给出最干净的统一方案：
  1. `v2` 的 `lowering.py` 是否应当从 `S1` / `semantic.py` 填充场景级 `interactables`，还是刻意保持 `[]` 并让 `M12a/interactables` 完整基于 `menu` 工作？
  2. `M12a/interactables` 对 `outcomes` 的审查边界：如何既能抓到真实“结果中新引出却无按钮的交互承诺”，又绝不误杀“动作已交付的观察结论 / 线索描述（如‘摊开的那页只有六个名字’）”？
  3. 能否让 `M12a` 在 `M8` 阶段告诉 `M8`“优先补齐 `menu` 标签或收口观察陈述，严禁把核心具象名词弱化成‘旧物/平面/光影’”？

### 死角 C：预检即将进入的 **盲测（`M12a/blind`）** —— 用真实归档数据静态跑通检查！
- 请直接检查 `v2-live-small-s1/assembled-original.json` 和 `assembled-latest.json` 中的 `KN_mark` 笔记与 `CP_mid` / `CP_final` 候选标签：
  - `KN_mark`：`铜扶手内侧有七道刻痕，深浅各异，最新一道还带体温；镜中映出七名持灯者，登记册摊开页上只数得出六个名字。`
  - `CP_mid` 与 `CP_final` 共用 `KN_mark`，其中 `CP_final` 正确候选涉及“按残影补回被涂掉的名字”，但“残影/被涂掉”目前写在 `SC_a0_n1/first_visit` 而非 `KN_mark` 笔记里！
  - 请排查：
    1. 如果 `CP_final` 盲测未过并进入 `M8` `T` 修复，`diagnostics.py` 的 `_questions()` 能否正常把 `KN_mark` 笔记和 `CP_final` 候选交付给 `M8`？
    2. `M8` 改写 `KN_mark` 时，会不会碰到 `allowed_facts` / `must_not_reveal` / `set_journal` / `E_PATCH_SCOPE` / `E_CP_ASYMMETRIC` / `options_only` 泄露等任何死角？
    3. `G6/joint.v1` 共写阶段为什么让 `CP_final` 没被单独纳进 `G6/questions-*`（只看到 `G6/questions-CP_mid`，没看到 `G6/questions-CP_final`）？**这是一个极高危嫌疑点——请重点检查 `render_jobs()` 是否漏掉了 `CP_final` 的共写作业，或为什么两个题共用 `KN_mark` 时 `CP_final` 证据没有一并写进 `KN_mark`！**

### 死角 D：预检即将进入的 **`M9` Critic** 与 **冻结 / 投影**
- 直接用 `v2-live-small-s1/assembled-latest.json`（或 `assembled-original.json`）在离线测试中构造真实 `M9` 请求 payload、校验：
  1. `prompts/M9/critic.v1.md` 在 `structured_mode=json_object`（DeepSeek 强要求 prompt 含 `"JSON"`）及 `output_limit` 上有没有任何隐藏坑？
  2. `review_with_stats()` 对 `CriticReport` 的 schema 校验、字段长度、引用白名单、`dropped_issues` 处理有没有可能在真实长剧本上触发 `StructuredOutputError` 或误降级？
  3. `freeze()` 与 `project_for_play()` 以及 `aimud.runtime` 回放在这份真实 `v2` 剧本上是否 100% 离线通过？

### 死角 E：检查点 / 断点续跑 / 缓存与费用保护死角
- 本次实盘已经遇到两个真实的检查点交互问题：
  1. **修改 `prompts/M12a/interactables.v1.md` 后重启同名 `run_id`**：`checkpoints.json` 里的 `entries["G7"]` 仍指向旧的失败 `Review`（因为 `G7` 的 `parents=[draft, graph, bundle]` 没变），如果不手动删 `entries["G7"]`，续跑会直接复读旧失败报告并直接进 `M8`，根本不重跑新提示词！建议检查 `G7` checkpoint 的 `context` 是否应当绑定 `G7` 相关提示词/模型版本哈希（仅在提示词变时失效 `G7` 汇总项，同时 `reviews/` 里的单次缓存仍自动按各自 `system_prompt` 精准复用）。
  2. **`M8` 修补后的耗时与费用**：单次 `M8` `mid` 调用耗时 60–91 秒（`output_tokens` 高达 ~15k，大量消耗在 thinking + 重复思考未定位的槽位）。补齐精准 `diagnostics` 后，能否同时收紧 `M8` 对局部场景的读写范围（`scope` / `target.slots`），把单轮 `M8` 从 60–90 秒压到 10–20 秒？
  3. **全量 `M10` 边界**：检查 `medium` 规模（3–4 幕）下 `v2` 的 `S1` → `Route B` → `G6` → `G7` → `M8` → `M9` 还有没有明显会炸的瓶颈（如 `M9` payload 过大、跨幕 `CP` 盲测共享笔记、多幕 `M8` 槽位超载等）。

### 死角 F：`G6/render.v2.md` 预防性优化
- 让 `G6` 在首次渲染时就能避免“正文突出物件却无菜单对应”与“未获知识前提前在 label/outcome 剧透”，争取把大部分场景直接控制在 **0 轮 `M8`**，把单剧本端到端实盘成本压到 ¥0.5–1.0 以内、耗时压到 2–3 分钟以内。

---

## 五、交付期望与约束

1. **先盘点再动手（或同分支一并提交分析报告 + 代码修复 + 全套离线回归测试）**：
   - 在特性分支工作（不要直接改写 `main` 历史），提交一份简明清晰的《死角排查与修复报告》（可放 `docs/reports/live-compile-2026-12-14/`），逐条回应上述死角 A–F 及你额外发现的任何死角。
   - 对每一项确认的根因给出干净、最小且治本的代码/提示词修复，并补充确定性离线测试（含直接使用 `v2-live-small-s1/assembled-original.json` 与 `assembled-latest.json` 的回归验证，确保离线 `M2`、`M3`、`code_gates`、`check_menu_plan`、`freeze`、`project_for_play`、runtime replay、`diagnostics` 构造、`G7` 缓存失效逻辑全绿）。
2. **硬红线不可破**：
   - 严禁削弱 `M1` / `M2` / `M3` / 合同 2.0 门禁或放水盲测判据；
   - 保持跨平台兼容（Windows 主机无 Unix `resource` 模块，注意 UTF-8 LF 与 `mypy --strict` / `ruff check` / `ruff format --check` 全绿）；
   - 严禁提交真实密钥或本地运行目录；
   - 所有改动以离线测试和静态检查全绿交付，**真实 API 实盘由 L1 在主机验收合并后统一执行**。
