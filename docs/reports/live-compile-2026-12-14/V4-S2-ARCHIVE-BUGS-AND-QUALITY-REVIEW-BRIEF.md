# V4 优化后双实盘（`live_v4_medium_s1_v2` + `live_v4_medium_s2`《回字相馆》）验收数据、最后 2 处阻断 Bug 与全本质量审校简报

- **日期**：2026-12-15
- **代码基线**：`origin/main @ c0e56da`（已合入 `codex/v4-probe-optimization`）
- **实盘环境**：OpenCode Go（1x 额度时段）+ `deepseek-v4.1-flash`（DeepSeek V4.1 Flash 1214），`--engine v2 --scale medium --difficulty D2 --workers 4 --s1-effort low`，挂回退硬拦截。
- **脱敏归档目录**（均已通过密钥零泄漏扫描）：
  1. `v4-live-medium-s2-probe/`（`seed=2`《回字相馆》· 中式民俗/规则型/被误导/ring/献祭）：含全本组装剧本 `assembled-final.json`（326 KB，完整 30 场/210 行动/6 结局/13 笔记/3 叠加段/档案/真相）、`call-summary.json`、`events.jsonl`、`checkpoints.json`、`G0`/`G1`/`G5.5`、全部 4 轮 `G7/` 轻审校产物，以及 `spoiler-deadlock-samples.json`。
  2. `v4-live-medium-s1-v2-planner/`（`seed=1`《回廊换脸夜》）：含 `G0`/`G1`/`planner-summary.json`/`events.jsonl`/`result.json`，可直接离线 6 秒复现 `pool[1]` 通过。

---

## 一、`c0e56da` 优化大获全胜：实盘量化对比

| 指标 | 优化前（`live_v4_medium_s1`） | 优化后 `s1_v2`（`seed=1`） | 优化后 `s2`《回字相馆》（`seed=2`） |
| :--- | :--- | :--- | :--- |
| **`G1/S1` 首次通过** | 4/4 连挂（41 分钟、149K out） | **1 次直过**（3.9 分钟、21.6K out、`0` 重试） | **1 次直过**（5.4 分钟、27.6K out、`0` 重试） |
| **`G6` 题组共写** | 6 次调用、3 次证据拒稿 | — | **3 组全部本地排版（0 次 LLM 调用、0 重试）** |
| **`G6` 单场景输出均值** | `8,331` tokens/场 | — | **`4,791` tokens/场（-42.5%）**，`0` 截断，Cache `60.3%` |
| **30 场景 + 210 行动全门禁** | 卡死在 `SC_ruler` | 停在 `G5.5` | **M2 / text / menu / M3 / `M12a/interactables`（0 错） / 全 30 场景 `M12a/spoiler`（0 错）全部清场！** |

---

## 二、卡在“一发冻结”终点线前的最后 2 个确定性阻断 Bug + 2 个实盘成本优化点

### 阻断 Bug 1【P0】：`P0-05` 在 `model_gates.py:208-253` 制造了两处无法收敛的 `M_SEMANTIC_SPOILER` 死锁

《回字相馆》在首轮 `G7` 轻审校后，30 个场景 + 210 个行动经 1 轮修补即全部清场（`24 → 8 → 7 → 7`），但最后 **7 个槽位（5 个结局 + 2 条背景笔记）陷入永久死锁**，最终触发 L2 回退拦截（完整对照见 `v4-live-medium-s2-probe/spoiler-deadlock-samples.json`）：

1. **死锁 A（`KN_future/journal`、`KN_worker/journal` 与 `sealed` `twists` 冲突）**：
   - `KN_future` 写的是自己明确许可的事实 `FC_future`：*“暗房底片显出的不是旧人遗容，而是明日会被摄走魂魄的活人。”*
   - `KN_worker` 写的是自己明确许可的事实 `FC_worker`：*“修片工是上一任献祭者之子，留在馆中既是学徒，也是随时可顶替的备祭。”*
   - 但 `S1` 写的 `TW_photo`、`TW_worker` 前半句与 `FC_future`/`FC_worker` 高度重合；`model_gates.py:221-223` 将全部 `twists` 无条件塞入 `sealed`，导致非思考 `light` 档把“照实写出本条许可事实”的笔记永久判定为泄露 `sealed`！
2. **死锁 B（5 个结局 `ED_true/white/portrait/erase/late` 被错塞进无思考剧透门禁且报错文案误导）**：
   - `prompts/M12a/spoiler.v1.md:17` 让**无思考的 `light` 档**（每批仅输出 6–7 token 的整数列表）在 `ED_*` 上改查“结局是否违背 `ending_truth` 或 `sealed`、预设非共同入口”；
   - 更致命的是 `model_gates.py:245-252` 对所有命中项一律写死返回 **`M_SEMANTIC_SPOILER: "文本可能泄露当前尚未许可的事实。"`**！
   - 结果：一方面 `light` 档对 `ED_white`/`ED_portrait`/`ED_erase` 这种完全合法的高质量结局出现大量误判，另一方面对真正存在瑕疵的结局（如 `ED_late` 仍写“把修片工围在暗房中央”、`ED_true` 被 `M8` 越删越短丢失反转兑现）**完全没有告知 `M8` 到底违背了哪条规则**，`M8` 看到“可能泄露事实”反而去删结局真相，陷入 3 轮死循环！
   - **建议根治**：
     - 非结局槽位构建 `sealed` 时，排除已被本槽 `allowed` 事实覆盖的 `twist.reinterprets` 前提（或在 `S1` 校验 `twist` 与 `fact` 边界，同时明确 `allowed` 优先于 `sealed`）；
     - 将**结局一致性审查**从无思考 `light` `M12a/spoiler.v1` 中彻底剥离——或者交给带推理的独立结局一致性门禁（输出具体违规类型与精确原因，而不是伪装成 `M_SEMANTIC_SPOILER`），或者交由 `M9 Critic`（`strong/high`）统一把关，确保 `ED_*` 绝不再进入“按剧透去删结局”的荒谬闭环。

### 阻断 Bug 2【P0】：`planner/engine.py` 在 `seed=1`（`live_v4_medium_s1_v2`）漏掉 `pool[1]` 合法解

- 离线复现（归档于 `v4-live-medium-s1-v2-planner/`）：`《回廊换脸夜》` 的 `G1/S1` 一次过关后，原始候选池 `pool[1]`（`Layout(family='hub_spoke', density=4, offset=1, slack=0)`）经 `verify_preview` 6 秒即可 **`passed=True, errors=[]`**；
- 但 `pool[0]` 撞 `E_SUMMARY_UNDELIVERED` 后，`_reprioritize(..., failure='delivery')` 将 `pool[1]` 排到 `open (density=3)` 之后，3 次尝试仅耗 `18.9s`（90s 预算还剩 71s，池内还剩 21 个候选）便因硬编码 `attempts=3` 提前 `search_exhausted` 失败。
- 建议重新审视 `_reprioritize(delivery)` 排序与纯 Python 正式规划尝试上限（例如在 90s 时间窗内允许适度放宽至 5–6 次纯 CPU 尝试，不增加任何 LLM 成本）。

### 附带发现的 2 个高价值性能/成本优化点（来自 `call-summary.json`）

1. **`M12a` 轻审校跨轮未复用未改动分片的缓存**：`M8` 仅改 `global` 的结局/笔记后，`bundle.content_hash` 变动导致 `M12a/interactables.v1` 把完全未变的 30 个场景整整重跑了 **4 轮（120 次调用）**，`M12a/spoiler.v1` 跑了 **158 次调用**——若轻审校缓存键按实际被审场景/批次正文内容寻址（而不是绑定整包 `bundle` 哈希），M8 修复后的复验可直接跳过 90%+ 未改动项。
2. **`M8/patch.v2` 在修复 `global` 时出现 `3/6` 次 `schema_retry`**：`M8/patch.v2` 共 6 次尝试输出 63,862 tokens（均超 10K/次），其中 3 次触发 `schema_retry`（疑似 16,384 截断或大补丁思考超限），值得检查 `M8/patch.v2` 修复 `global` 多结局时的输出上限与上下文精简空间。

---

## 三、请协作者（`astra ultra`）同步通读《回字相馆》全本并做剧本质量诊断

本次归档的 `v4-live-medium-s2-probe/assembled-final.json` 是 V4 架构产出的**第一部完整 30 场景/210 行动/6 结局全本剧本**（《回字相馆》，中式民俗/规则型/献祭）。请协作者不要只修上面的 2 个阻断 Bug，而是**认真通读 `assembled-final.json` 全本并跑一遍 `bench/compiler_v2_quality.py`**，从“真正做好玩的游戏”视角做一次彻底体检：

1. **剧本自身质量诊断**：
   - 30 个场景的空间衔接、氛围统一性、是否存在细节前后打架（如 `SC_*` 邻室描写矛盾、称呼漂移：`回字相馆` vs `回光相馆` 等）；
   - 3 道推理题（`CP_bag`/`CP_crop`/`CP_role`）的可读性与公平性、本地排版后的笔记读起来会不会过于机械/死板，有没有办法在保证 100% 证据完整的同时让笔记更有中式民俗/怪谈代入感；
   - 6 个结局（`ED_true` 反转兑现是否被 `M8` 改残、`ED_late` 是否仍只写暗房导致一/三幕超时串味、`ED_safe`/`ED_portrait`/`ED_white`/`ED_erase` 与真相/规律是否自洽）；
   - **可见导航实测**：用 `reading_probe` 测《回字相馆》实际多少局能走通（对比旧稿《换名环廊》32/32 超时），看如何进一步优化玩家在 30 场景间的寻路体验与无收益重复调查密度。
2. **其他可优化方向**：
   - 结合 `events.jsonl` 与 `call-summary.json`，评估还有哪些降耗时、提质量、稳冻结或为后续“多母本模块池（含属性检定/时间轴题型）”铺路的顺手改进。

请协作者在新特性分支上先修通这 2 个阻断 Bug + 缓存/M8 痛点 + 你认为高收益的剧本质量优化，附完整剧本质量评测报告与离线全绿验收（`ruff`、`mypy --strict` 含 `win32`、`pytest`），推分支通知 L1 验收并开跑 V4 一发全通冻结实盘！
