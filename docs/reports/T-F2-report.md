# T-F2 报告：手写小档调查剧本《沉钟镇》

- 负责：L2（Opus）。叙事文本由 L2 本人撰写；`build.py` 骨架、`tools/count_states.py`、`tools/text_check.py` 由 Sonnet 子代理编写，L2 审核和修改；冻结和自玩脚本由 L2 编写。
- 日期：2026-12-12。
- 依据：任务书 `docs/tasks/phase0/T-F2-handwritten.md`；C0 v1.0-rc3 及裁定 19497ee（`E_CP_GATED` 变相门控）、ec28caa（TextUsage 口径）、f13bcf6（info_drought 新信息口径）。
- 草稿提交：38a5e74。本次定稿在它之上提交。

## 1. 交付

| 文件 | 内容 |
|---|---|
| `fixtures/handwritten/design.md` | 种子卡、真相圣经、结论 DAG、抉择点、场景地图、时钟与结局、关键知识途径表；第 13 节为状态数实测与调整，第 14 节为成品文本阶段，第 15 节为自玩修订 |
| `fixtures/handwritten/build.py` | 组装结构 → 套用 `texts.py` → `Scenario` 校验 → 写 `scenario.json` → 自检 → `freeze` 写 `scenario.frozen.json` 并用 `load_frozen` 回读核对 |
| `fixtures/handwritten/texts.py` | 全部成品文本（按文本位键替换），约 11,500 字 |
| `fixtures/handwritten/scenario.json` | 剧本 `handwritten_chenzhong` |
| `fixtures/handwritten/scenario.frozen.json` | 冻结版本，sha256 `2f383572d63d22d8feffedf60af7270b7ab9d1b6cb731dd3abd49ed38012987f`。provenance：`layer_hashes = [("source","handwritten")]`，`prompt_versions = []`，`model_ids = [("source","handwritten")]`，`created_at` 为固定值，保证重复构建字节一致 |
| `fixtures/handwritten/playthroughs/` | 三份自玩 transcript（真结局、生还、失败） |
| `fixtures/handwritten/tools/count_states.py` | 只用公开 API 的分层 BFS 状态计数 |
| `fixtures/handwritten/tools/text_check.py` | 近似 M12a 的文本自查（剧透词、额外数字词、死变体、占位符），口径已同步 ec28caa |
| `fixtures/handwritten/tools/selfplay.py` | 脚本化自玩：用同种子 oracle 预演出菜单编号，再喂给真实的 `python -m aimud.runtime play` |
| `fixtures/handwritten/tools/*.last.json` | 计数、文本自查、校验器、一键检查的最近输出 |

重建：`uv run python fixtures/handwritten/build.py`。自玩：`uv run python fixtures/handwritten/tools/selfplay.py`。

## 2. 验收

| # | 项 | 结果 |
|---|---|---|
| 1 | 检查点 A 经 L1 审阅 | 通过（骨架与状态数、成品文本也分别经 L1 审阅） |
| 2 | V1 / V2：`Scenario.model_validate_json` | 通过 |
| 2 | `python -m aimud.validator` | 0 error、0 warning，结果：通过 |
| 2 | `python -m aimud.sim check` | 0 error、0 warning，全部硬指标达标，结果：通过 |
| 2 | 冻结 | `freeze` 生成，`load_frozen` 回读，哈希一致 |
| 2 | 自玩 | 真结局、生还、失败各一局，均经 M11 CLI 走到结局，见第 5 节 |
| 3 | 文本自查 | 见第 4 节 |
| 4 | 指标、状态数、耗时、契约问题 | 见第 3、6 节 |

## 3. 指标实测（定稿版本）

**规模**（`SMALL_SCALE`，未放宽）

| 项 | 值 | 上限 / 要求 |
|---|---|---|
| 场景 | 10（含打断场景 `SC_midnight`） | 8–12 |
| 行为 | 65（纯展示 3） | 60–100 |
| 时钟 | 6 格 × 4 步 = 24 步 | ticks 4–6，total_steps ≤ 30 |
| 不可逆 flag | 4 | ≤ 8 |
| 有效果的 once 行为 | 2 | ≤ 12 |
| 知识 | 8（关键 6） | ≤ 25 |
| 结局 | 真 1、生还 1、失败 2（其一为时钟耗尽） | — |
| 抉择点 | mid `CP_river` 3 候选；final `CP_ledger` 4 候选 | 各 ≥ 3 |

**校验器统计**

| 项 | 值 |
|---|---|
| state_count | 728,004（预算 1,000,000） |
| transition_count | 2,749,438 |
| fault_branch_count / synthetic_state_count | 0 / 0 |
| meaningful_ratio | 0.645 |
| display_ratio | 0.046 |
| clock_pressure | 0.542 |
| luck_dependency | 1 |
| cost_dilemmas | 4 |
| safe_min_turns | 21 |
| timeout_silent_turns | 2 |

**模拟指标**（`sim check` 默认局数与种子）

| 项 | 值 | 说明 |
|---|---|---|
| option_density | 7 | 正好在上限 |
| info_drought_p90 | 5 | 正好在上限 |
| knowledge_gap | 0.768 | |
| informed_true_rate | 0.836 | |
| ending_diversity | 4 | |
| route_diversity | 0.577 | |
| random：true_rate / mean_turns | 0.012 / 23.4 | |
| greedy：true_rate / mean_turns | 0.068 / 23.1 | |
| informed：true_rate / mean_turns | 0.836 / 23.2 | |
| speedrunner：true_rate / mean_turns | 1.0 / 13.6 | |

按 L1 决定，`option_density`、`info_drought_p90` 不再调余量，保持现状定稿。

**耗时**（单进程，本机）

| 步骤 | 耗时 |
|---|---|
| `python -m aimud.validator`（含全状态空间搜索） | 113–123 s |
| `sim check`：validate / random / greedy / informed / speedrunner | 123 s / 0.5 s / 3.4 s / 0.6 s / 0.3 s |
| `tools/count_states.py` | 66–86 s（约 1 万状态/秒） |
| `tools/text_check.py`（含全状态遍历） | 79–86 s |

终止状态 345,917 个，占 47%；`SC_bellpit` 占全部状态的 54%（见 design.md §13.3）。

## 4. 文本自查

- **剧透词**：`text_check` 按 ec28caa 口径计算每个文本位的适用状态和 min_knowledge。结果为剧透 0、额外数字词违规 0（三十六 → `KN_tally`、三十九 → `KN_drowned`、附册 → `KN_appendix`）、死变体 0、占位 0。未被知识引用的事实，其 spoiler_terms 只在结局文本中出现。
- **菜单不泄露检定、风险与答案**：选项文字只写动作，不写难度、代价和成功率。失数达到第 2 档后，部分选项会出现"腐化"变体（如"读桥头的告示：一千二百零七口，对的"）。这是叙事状态的表现，内容是错误认知，不是答案。
- **抉择点对称**：
  - mid 三个候选统一为"让阿根把船撑往……"，长 14 / 13 / 13 字。
  - final 四个候选统一以"在副本末页，"开头，长 23 / 22 / 23 / 22 字。正确项"注‘现存’"和最体面的诱饵"注‘已故’"只差两个字。
- **知识变体**：有 4 处叠加段落，以及多处结果文本和场景重访文本的知识变体，都是"知道之后再看，同一个地方变了"。另有时钟、失数段落。

## 5. 自玩

三局都由 `tools/selfplay.py` 喂输入，走真实 CLI（`python -m aimud.runtime play scenario.frozen.json --seed N --transcript …`）。

| 局 | 种子 | 回合 | 路线概要 | 结局 |
|---|---|---|---|---|
| `true_seed7.txt` | 7 | 21 | 户房（对册、流寓簿、纸灰）→ 钟楼（问老魏、子夜数钟、铭文）→ 码头（阿根讲庚子年、雇船）→ 选旧河道 → 下埠 → 沉钟（清淤、读钟壁）→ 注"现存" | 真结局 |
| `survive_seed11.txt` | 11 | 22 | 石桥 → 祠堂（水碑、四爷、后屋）→ 码头 → 选东闸（错）→ 闸房、问闸、扳绞盘 → 下埠（数门、进屋）→ 赶末班船 | 生还 |
| `fail_seed23.txt` | 23 | 20 | 药铺（赊账、阿七）→ 钟楼（刻痕、拉钟）→ 码头 → 选河湾（错）→ 东闸 → 下埠（喊名）→ 沉钟 → 注"已故" | 失败（`ED_fail_reconciled`） |

**通读后修掉的文本**（只改 `texts.py`，结构未动；改后重跑校验器、一键检查、文本自查、冻结，全部通过，状态数仍为 728,004）：

1. **"已持有知识"变体被写成了"重复"口吻**。这是最主要的问题，共 19 个选项、21 段结果文本。凡授予知识 K 的可重复行为，原本拆成 `[has(K) → 重复文本, default → 首次文本]`。但 K 往往从别的途径先拿到。于是玩家第一次来码头就看到"再看石阶上的水痕"，第一次数下埠的门就读到"还是那个数。"。修法：
   - 删掉这类选项的知识变体，只留默认选项；保留失数腐化变体。
   - `has(K)` 档的结果文本改写为"首次做、但已经知道"也成立的写法。例如数门改为"……一路加到街尾，是三十九，和你知道的那个数一样。"
2. **子夜打断的首访文本**"钟声把你叫醒——也许你一直没睡"：打断可能发生在钟楼里、码头上，玩家正醒着说话。改为"钟楼在敲。一下，两下。你停下手里的事，数着。"
3. **`EV_lost_2`**"你想起昨夜的钟声……"：失数第 2 档可能在第一夜之前，或在第一夜当场达到，"昨夜"不成立。改为"你翻开笔记，看见自己写过一个‘十三’，圈了两道。你想不起来那是在数什么。"
4. **`OV_oldquay__where`**"门里有动静。你知道门后是谁。"：玩家可能正站在屋里，语义含混。改为"隔着几扇门，有很轻的脚步声，像小孩在泥里走。你没有过去。"

修订后三份 transcript 已重新生成，已检查以上问题不再出现。

**试玩感受**：真结局路线 21 回合、生还 22 回合、失败 20 回合，都接近 24 步时钟的尽头，时间压力能感觉到。两次子夜打断是全局最有气氛的地方。失败局选"已故"是诱饵设计中最自然的错误，结局"副本和正册一字不差"的落差成立。生还路线信息最少，读下来最平淡，符合"什么都没弄清就离开"的定位。

## 6. 规则让好设计难以通过的地方（契约问题）

1. **状态预算对知识位和 once 位极其敏感**：每多一位知识，状态约 ×1.4–2；第一幕的 once 位到第二幕已无意义，却和知识掩码相乘。为进预算：
   - 删掉了 3 条只用于文本变体和信息节奏的非关键知识；
   - 把 4 个 once 行为改为可重复；
   - 删掉了一个 once 条件事件，它的 fired 位让状态从 72.8 万升到 90.5 万。

   最终余量约 27%，写作阶段已不能再加任何会进状态的东西。**建议**：M2 按"同一结局 + 同一步"合并终止状态，本剧本可接近减半，详见 design.md §13.5；或允许"跨幕后清零的 used 位"。两者都涉及契约，由 L1 定夺。
2. **"重复做"无法在不增加状态的前提下表达**（自玩发现，见第 5 节第 1 条）。可重复行为没有 used 位，文本变体只能按知识分档。因此"已知道"和"做过一次"无法区分，`has(K)` 档的文本必须同时适合两种情况。这不是 bug，但对 Phase 1 生成器是一条写作约束。**建议**写进文本生成提示词和 Critic 检查项："按知识分档的变体，必须在‘首次执行但已从其他途径得知’时读起来成立。"
3. **TextUsage 旧口径迫使拆分变体**：已由 ec28caa 解决，结果文本改取效果执行后的知识交集，纯展示行为单独统计。现有的"首次 / 已持有"拆分保留，没有坏处。
4. **局部 progress 不能被结局引用**（`E_LOCAL_SCOPE`）：结局按所选候选变化文本，需要一个全局 progress `PG_answer`。不影响状态数，只是命名上的绕路。
5. **`E_CP_GATED` 变相门控**（19497ee）：`clear` 写入了候选的门控 flag，因此不得授予知识，钟壁上的字只能另设行为 `read` 去读。叙事上多了一步，但设计上也说得通。
6. **两项模拟指标无余量**：`option_density = 7`、`info_drought_p90 = 5` 都正好在上限。原因是删掉非关键知识后，贪心探索型能拿到的新信息变少。按 L1 决定不调整。将来若这两项口径收紧，本剧本会先不过线。

## 7. 未做 / 遗留

- 没有隐藏结局（任务书写的是"可选"；为控制状态数没有做）。
- 自玩由脚本按预定路线喂输入，不是人工逐回合选择。transcript 由 L2 逐段通读，但没有覆盖所有选项文本；石桥 `sign` 诱饵、`call` 的知情变体等分支没有在 transcript 中出现。
