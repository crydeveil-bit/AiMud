# V4 首次三幕实盘探针（`live_v4_medium_s1`）真实数据与优化交接简报

- **日期**：2026-12-15
- **基线**：`origin/main` 已合入 `codex/v4-quality-gates`（`2f5426a`）+ `codex/v4-settlement-commitments`（`6488f33`），外加 L1 刚提交的两笔最小工程适配：
  - `7a09d41`：`adapters.py` 为出站 HTTP 补齐诚实 `User-Agent: AiMud/1.0` 及 `opencode.ai` 域名的 `x-opencode-session: <run_id>`（Windows `test_adapters.py` 94/94 全绿）；
  - `1237d4a`：针对实盘暴露的 3 个微摩擦做最小修复（`narrative.py` 位移匹配去空白、`evidence.py` 允许纯肯定连接词 `同为/均为/皆为` 等、`adapters.py` 对 HTTP 200 SSE 提前 EOF 复用 `max_timeout_retries` 重试、`render.v2.md` 提醒 `detail` 原字照抄；Windows 190/190 全绿）。
- **实盘环境**：OpenCode Go（`https://opencode.ai/inference/go/openai/v1`）+ **`deepseek-v4.1-flash`**（DeepSeek V4.1 Flash 1214）；`strong`: `thinking=enabled, reasoning_effort=high, max_tokens=49152, stream_deadline=600s`；`mid`: `thinking=enabled, reasoning_effort=low, max_tokens=32768`；`light`: `thinking=disabled, max_tokens=4096`；`workers=4`。
- **脱敏归档目录**：`v4-live-medium-s1-probe/`（已通过密钥零泄漏扫描）：
  - `call-summary.json`、`events.jsonl`、`checkpoints.json`、`result.json`
  - `G0-2f7f4e8813f7.json`、`G1-314ac0353f60.json`（成功过关的《回印楼的空相》完整 S1）、`G5.5-f4a02861e040.json`
  - `passed-g6-samples.json`（Seg 2 已通过的 18 个 G6 分片：3 组共写题 + 15 个 V4 新房间全文）
  - `rejected-samples.json`（全 3 段合计 17 次门禁拒稿的精确 `issues` + 对应模型原文）

---

## 一、实盘总览：质量质变已证实，但暴露 3 处高摩擦瓶颈

| 段落 | 代码 | 结果 | 耗时 | 调用与吞吐 | 缓存命中 | 截断 | 核心观察 |
| :---: | :---: | :--- | :---: | :--- | :---: | :---: | :--- |
| **Seg 1** | `7a09d41` | `failed` (`G1`, `AdapterError`) | 32.6s | `G1` 1 次 157.8KB SSE 提前 EOF | — | 0 | 触发 `1237d4a` 补齐 SSE EOF 重试 |
| **Seg 2** | `7a09d41` | `failed` (`G6/SC_ruler`, `E_RENDER_INCOMPLETE`) | 23m15s | `G1`: 2 次 `68.7K out` (`116 tok/s`)；`G6`: 30 次 `213.7K out` (`99.4 tok/s`) | G1 `48.7%`；G6 `35.0%`（预热后峰值 `99.1%`） | **0** | **《回印楼的空相》前 15 个场景质量飞跃**（30 房独立地名地标、零复读、零静默传送）；12 次重试全部来自 2 个字面匹配摩擦（空格 `走到 底片抽屉` + `evidence` 润色/连接词） |
| **Seg 3** | `1237d4a` | `failed` (`G1/S1`, `E_CP_UNINFERABLE`) | 41m12s | `G1`: 4 次 `149.4K out`（单次 37K–42K，`60.4 tok/s`，含 1 次 `600s stream_timeout`） | **G1 `98.5%`** | **0** | **4 次 `G1/S1` 全部逻辑完美却 4/4 被 `observation_evidence` 误杀** |

### 已证实的重大正面收益
1. **0 次 `max_tokens` 截断**：`strong` 抬到 `49,152` 后，单次 42.3K tokens 的 `G1/S1` 全部自然 `finish_reason=stop`。
2. **V4 场景质量脱胎换骨**（详见 `passed-g6-samples.json` 与 `G1-314ac0353f60.json`）：
   - 《回印楼的空相》30 个房间全部拥有独特、强氛围的 `短地名｜独有地标｜布景`（如 `零钱账房｜算盘压纸镇`、`侧巷脚门｜铁皮门插销`、`显影暗槽｜红灯计时器`、`定影瓷盆｜木夹晾片绳`、`后廊转角｜煤油壁灯罩`），同幕 10 场景复读彻底消失；
   - 第一幕 10/10 场景 + 第二幕前 3 场连续 **13 个场景零重试一次过关**，所有 `investigate+move` 按钮自然写出 `查袋底缝线后前往热水小间`、`用道具查孔眼后前往寄物隔间`、`查边片扣位后前往裁纸窄桌`，静默传送彻底清零。
3. **`x-opencode-session` 缓存生效**：稳态下 `G1` 缓存命中 **98.5%**、`G6` 稳定片缓存命中高达 **99.1%**。

---

## 二、实盘坐实的 3 大核心瓶颈（亟需架构级根治）

### 瓶颈 1【P0，最高优】：`S1` 三重手抄同一张证据表，导致 `G1/S1` 出现 4/4 连续误杀

在 Seg 3 中，4 次 `G1/S1` 尝试全部产出了**逻辑 100% 成立、无任何歧义**的谜题，却 4 次全部死在 `evidence.py:observation_evidence()` 对 `claim`/`fact.statement` 的逐字相等要求（完整原文见 `rejected-samples.json`）：

| 尝试 | 观察 | `criterion` / `cells.detail` | 模型写的 `claim`（与 `fact`） | 被杀原因 |
| :---: | :---: | :--- | :--- | :--- |
| 1 | `KN_cuff` | `残衣袖口墨月牙` / `有墨月牙`、`无墨月牙` | `残衣袖口墨月牙。铜片、陶片画面袖口有墨月牙，银片画面袖口无墨月牙。` | `detail` 前多带了主语 `画面袖口` |
| 2 | `KN_holes` | `袋口左孔起毛` / `左孔起毛`、`右孔起毛` | `袋口左孔起毛。灰袋、白袋袋口左孔起毛，蓝袋袋口右孔起毛。` | `detail` 前多带了 `criterion` 中的公共名词 `袋口` |
| 3 | `KN_cuff` | `袖口三枚暗扣` / `三枚暗扣`、`两枚暗扣` | `袖口三枚暗扣。蓝片、白片袖口三枚暗扣，灰片袖口两枚暗扣。` | `detail` 前多带了 `criterion` 中的公共名词 `袖口` |
| 4 | `KN_seam` | `底缝留有红蜡` / `底缝红蜡`、`底缝无蜡` | `底缝留有红蜡。灰布袋、白布袋底缝留有红蜡，蓝布袋底缝无蜡。` | `claim` 比 `detail` 多“留有”二字 |

**根因与建议方向**：
- `S1` 既然已经在结构化字段 `(criterion, cells[candidate].detail)` 里交出了完整的可见属性对照表，要求 LLM 再手动把同一张表一字不差地重复抄进 `claim`、`reason`、`fact.statement` 四处，纯属无意义的高失误机械劳动；
- **建议根治**（不弱化任何 P0-03 证据完整性校验）：
  1. 在 `S1` 阶段让 `cells` 与 `criterion` 成为单一事实源（Single Source of Truth）：或者由 Python 确定性从 `(criterion, cells)` 派生/校验规范表（`compact_row` 已经在 `evidence.py:137` 写好了），或者至少在 `observation_evidence` 中把 `criterion` 作为公共词干前缀允许合法叠加（如 `袋口` + `左孔起毛`），避免把高质量谜题成批误杀。
  2. 同步复查 `S1/intent.v1.md`：给一个完整的 3 候选 `observation + cells + fact` 黄金范例，并砍掉互相打架的重复手抄要求。

### 瓶颈 2【P0】：V4 `S1` 在 `high` 推理下思考量翻倍至 37K–42K tokens，单次耗 8–10 分钟且触发 600s 超时

- 对比旧版《换名环廊》（DeepSeek 直连 `G1/S1` 仅 `20,671` output tokens），V4 `S1` 单次暴涨到 **`34,729` ~ `42,329` output tokens**（几乎翻倍），其中正文 JSON 仅约 11KB（~3K–4K tokens），**90% 以上全是长达 3.5 万+ token 的内部思考**；
- 在第三方站（60–73 tok/s）单次 `G1/S1` 耗时高达 **8.5–10+ 分钟**，Seg 3 第 3 次尝试直接撞穿 `stream_deadline_sec=600` 触发 `stream_timeout`；
- **建议根治**：
  1. 消除瓶颈 1 的三重手抄对齐焦虑，本身就能砍掉大量无效自检思考；
  2. 评估是否把 **30 个房间布景（`短地名｜独有地标｜布景`）** 从 `S1` 拆出为独立轻/中量步骤（或按幕并行 3 次 `mid` 生成每幕 10 房），让 `S1` 只专注核心真相、反转、3 道推理题与结局，把单次 `S1` 思考量压回 12K–18K 内；
  3. 同步评估 `S1` 在新结构下使用 `reasoning_effort="medium"` 或 `"low"` 是否既稳过门禁又提速 2–3 倍。

### 瓶颈 3【P1】：`G6` 证据逐字校验与自然中文润色冲突（Seg 2 占 9/12 次重试）

详见 `rejected-samples.json` 中 `G6/questions-CP_role`（3 次）、`G6/SC_proof`（3 次）、`G6/SC_ruler`（2 次）、`G6/SC_retouch`（1 次）：
- 模型在自然中文叙述中高频出现合理润色，导致 `covers_evidence` 反复打回：
  - `detail='右袖磨白'` → 模型写成 `右袖口磨白` / `右袖处磨白` / `右袖被磨得发白`；
  - `detail='封门独签'` / `'守灯连签'` → 模型写成 `封门、独签` / `守灯、连签`；
  - `detail='右拇压印'` → 模型写成 `右拇指印` / `留右拇痕`。
- 注：我们在 `1237d4a` 已对纯肯定连接词（`素边片、青边片同为右袖磨白`）和位移空格（`走到 底片抽屉`）做了保守修复，但上述“自然改字”仍需从机制或提示范例上进一步降低重试率（同时**绝不放宽**单字符截断、漏候选、极性反转等 P0-03 变异拦截！）。

---

## 三、请协作者（`astra ultra`）一并审阅实盘数据并横向发掘其他优化点

本次把全套脱敏实盘数据（含 `G1-314ac0353f60.json`、`G5.5-f4a02861e040.json`、`passed-g6-samples.json`、`rejected-samples.json`、`events.jsonl`、`call-summary.json`）完整归档，**请协作者不要只局限于修上面 3 个已知瓶颈，而是顺手把实盘数据彻底翻一遍，看看还有哪些我们没注意到的优化空间**，重点包括但不限于：

1. **审核 L1 本地两笔提交（`7a09d41`、`1237d4a`）**：检查 `adapters.py` 的 SSE EOF 重试与预算敞口、`evidence.py` 的肯定连接词白名单、`narrative.py` 的去空白位移匹配是否存在边角隐患。
2. **审阅 `passed-g6-samples.json` 的实际成文质量**：
   - V4 新生成的 15 个《回印楼的空相》场景正文、动作标签、笔记和调查结果里，还有没有机械腔、导航盲区（联想到 `reading_probe` 旧稿 32/32 超时，新稿的 30 房间地名与移动按钮是否真的改善了可见导航？）、或容易在后半程 `G7/M12a/M9` 翻车的苗头？
3. **审阅 `G6` 单片输出耗时与 token 效率**：
   - Seg 2 中 `G6` 单片平均 `7,122` output tokens（旧版 `5,348`，涨了 33%），为什么单场景思考量也变大了？`G6` payload 里有没有可以精简、提缓存命中、或降思考负担的字段？
4. **审阅断点续跑与依赖失效粒度**：
   - 本次我们修改 `evidence.py` / `render.v2.md` 后想续跑 `SC_ruler`，结果因依赖失效全盘重跑 `G1/S1`（多花 41 分钟）。在保证安全不混旧稿的前提下，是否存在更精准的分层失效或本地可控诊断模式？

请协作者在新特性分支上先给出**实盘数据分析 + 根治方案设计**并直接落地（附离线回归 + P0-03 变异不退化证明 + `ruff`/`mypy --strict`/`pytest` 全绿），完成后推分支通知 L1 在 Windows 验收并用新代码跑一轮一发通全链路的 V4 三幕实盘！
