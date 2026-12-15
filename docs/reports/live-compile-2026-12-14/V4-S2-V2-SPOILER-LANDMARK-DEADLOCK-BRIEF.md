# V4 Live Probe `live_v4_medium_s2_v2` 停机复盘与跨层可满足性加固需求

- **基线提交**：`main @ 792c9c5`（含 `origin/codex/v4-s2-freeze-quality` 全部改动）
- **运行参数**：`engine=v2`, `scale=medium`, `difficulty=D2`, `seed=2`, `workers=4`, `--s1-effort low`, OpenCode Go `deepseek-v4.1-flash`（`mid.stream_deadline_sec=600`）
- **归档目录**：`docs/reports/live-compile-2026-12-14/v4-live-medium-s2-v2-fail/`
- **实测结果**：
  - 耗时 `36m35s`（`2192.8s`），花费 `$0.1913`（9 次重试），**0 超时、0 截断、0 触发回退**。
  - `G0 → G1/S1 → G5.5` 全通；`G6` **27/30 场一次或二次通过**（未再出现 `M_SEMANTIC_SPOILER` 死锁，也未进 `G7`）。
  - 在第 28 场终题房 `SC_type` 连续 4 轮在 `E_RENDER_INCOMPLETE ↔ E_SPOILER_TERM` 之间震荡耗尽重试，最终停机于 `G6 / E_SPOILER_TERM SC_type/first_visit 0`。

---

## 一、致命死角：`S1` 剧透词与强制必写地标/幕目标发生数学互斥

本次生成的《留影堂夜值》（见 `G1.json`）：
- `FC_rule.spoiler_terms = ["本名", "职责牌"]`
- `AT_hall` 第 7 间（`SC_type`）强制场景串：`牌厅｜三枚职责牌｜牌架上并排挂着阿蘅、阿栎、阿棠的名牌，牌面职责与下方印泥手模都可逐项复核，案上摊着值夜簿和认牌印。`
- `AT_hall` 幕目标：`在供影厅职责牌前认下今夜该认的人，结束闭馆异象。`

结果 `G6` 渲染 `SC_type/first_visit` 时无解：
1. `check_part` 要求逐字嵌入本场 `landmark = "三枚职责牌"`（含 `"职责牌"`）；
2. `text_checks` 禁止未授权 `FC_rule` 的槽出现 `"职责牌"`（`E_SPOILER_TERM`）；
3. 第 1、3 轮删地标避剧透 → 报 `E_RENDER_INCOMPLETE`；第 2、4 轮写回地标 → 报 `E_SPOILER_TERM`；4 轮后硬停。
4. 即使 `SC_type` 没炸，`G6/global` 里的 `AT_hall` 幕目标也会在 `职责牌` 上再撞一次同样的死锁。

---

## 二、为什么这类疏漏会反复冒出来（给协作者的横展开根因要求）

本质不是“再补一个 `if term in landmark` 的点修”就够了，而是当前架构存在**跨层约束割裂**：
- **正向必写约束**（`place`、`landmark`、`stage_objects`、`destination`、新加的 `wayfinding.via/goal`、`evidence_rows`、`recorded_before` 证据表、候选值、`act_goals`、`title`、实体正名）与 **负向禁写约束**（`spoiler_terms`、`forbidden_terms`、`forbidden_groups`、`foreign_landmarks`）分散在 `S1`、`G5.5`、`G6 context`、`check_part` 和 `text_checks` 中，彼此**没有统一的可满足性前置校验（preflight）**。
- 每次新增一条正向要求（如强制地标、`wayfinding`）或收紧一条负向禁用规则，只要两者在某个随机种子下字符串重叠，就会绕过 `G1`，白跑半小时 `G6` 后在单场死循环。

### 建议协作者本次做**系统性横展开加固**（而非仅修单个字段）：

1. **`G1 / validate_intent` 静态互斥全覆盖**：
   - `truth.facts[*].spoiler_terms` 不得命中**任何**非该事实专属解锁的公开文本载体：全剧 30 间 `place`、`landmark`、`setting`、`goals`、`title`、世界实体正名、各题 `candidates`、以及跨事实的 `observations` 公开描述（或精确按该事实可见范围做子集检查，至少对所有无条件展示的 `place/landmark/goals/title/candidates` 零容忍）。
   - 同时检查 `S1` 里 `place` / `landmark` 与 `foreign_landmarks`、各词条长度/包含关系的互不冲突；`prompts/S1/intent.v1.md` 同步补一句硬要求（剧透词不得取自地名、地标、幕目标、标题或候选名）。
2. **`G6` 零 LLM 前置可满足性预检（`preflight_render_jobs`）**：
   - 在 `pipeline.py` 进入 `_render_group` 调任何 G6 LLM 之前，对所有已构造的 `RenderJob` 的每个槽做一次纯本地 5ms 检查：
     - 收集该槽全部**必写子串**（`place`、`landmark`、`destination`、`wayfinding` 的 `via`/`goal`、固定表/前缀、`evidence_rows` 等）与该槽全部**禁写子串**（`forbidden_terms`、`forbidden_groups[i]`、全局 `forbidden_terms`、`foreign_landmarks` 等）；
     - 一旦存在交集（含包含关系）或必写总字数已超过 `limit`，**立刻零消耗拦截并精准报错定位到具体冲突源（`S1` 哪个字段撞了哪个 `spoiler_term`/规则）**，绝不允许进入 30 场 G6 渲染空烧额度。
   - **顺带把 `M8` 修复上下文也纳入同一套可满足性不变式审计**，确认不存在“必须改写 A 又禁止动 A / 必写词撞禁写词”的隐性死锁。

---

## 三、顺带观察到的 5 次偶发 `E_RENDER_INCOMPLETE`（可一并优化降重试）

本次 27 场里另有 5 场首轮 `E_RENDER_INCOMPLETE`（二轮全过，共多花 5 次 G6 调用，详细原始输出见 `failed_artifacts/`）：
1. **3 场 `revisit` 漏写本场 `place/landmark`**：`SC_supply/revisit`、`SC_red/revisit`、`SC_camera/revisit`（均为刚引入 `wayfinding` 提示后的重访槽，模型顾着写 `via`/`goal` 指路忘了嵌入本场 `place`/`landmark`）。可检查 `prompts/G6/render.v2.md` 对 `revisit + wayfinding` 的表述是否把地标要求挤弱，或在 `g6_context` 提醒重访同样保留本场地名与地标。
2. **2 场移动结果未命中位移词正则**：`AC_proof__bath`、`AC_returns__bath` 报 `按钮及结果须明确移动到底库`（请查看 `failed_artifacts/` 中对应 `resp_*.json`，确认是模型漏写目的地名还是用了“回到/折返/走回底库”等合法汉语位移词未纳入移动检测词表）。

---

## 四、本轮交付验收预期

1. 对 `v4-live-medium-s2-v2-fail/G1.json` 回放验证：新 `validate_intent` 必须在 **0 次 LLM 调用**下直接拒收该 S1（精准指出 `FC_rule` 的 `"职责牌"` 撞了 `SC_type` 地标与 `AT_hall` 幕目标）；
2. `G6` 零 LLM 预检单测覆盖：人为构造 `landmark`/`place`/`destination`/`wayfinding`/`goal` 与 `spoiler_terms`/`foreign_landmarks` 撞词以及必写超长用例，均在首次 G6 请求前被拦截；
3. 排查完上述 5 处 `E_RENDER_INCOMPLETE` 的成因并给出测试覆盖。
