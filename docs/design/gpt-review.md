# AiMud 设计与交付进度审阅报告

**建议保留当前架构，先修复三项高优先级问题，再冻结 Phase 1 接口。** 当前版本已能校验、模拟和运行一部手写小档副本。距离目标还要验证三件事，分别是中档分幕校验是否准确、AI 能否稳定生成可玩的副本，以及玩家能否在连续几局中感受到成长和推理的价值。

| 审阅范围 | 说明 |
|---|---|
| 版本 | 2026-12-12，`main` 的 [7a80886](https://github.com/crydeveil-bit/AiMud/tree/7a808864ba6a324a9d15152e24319a4d643d5359) |
| 目标 | 单人、本地、菜单式文字冒险。编译期生成与冻结，运行时零 LLM 调用。每个中档副本目标时长 90–120 分钟。 |
| 参考 | [交接说明](../../HANDOVER.md)、[项目规范](../../CLAUDE.md)、[元层与产品化 v0.1](L1-meta-layer-and-product.md)、[编译器设计](L1-scenario-compiler.md)、[C0 契约](C0-contracts-spec.md)、[缺口评估](gap-review.md) |
| 审阅性质 | 独立审阅。基准提交中没有 `docs/design/gemini-review.md`，无法按[终审提示词](review-prompts.md)逐条复核 Gemini 意见。本文的建议尚待项目决策层裁定。 |

## 1. 设计目标与交付进度

**当前处于 Phase 0 收尾和 Phase 1 准备阶段。** [七项工程任务](../tasks/phase0/00-overview.md)均已交付。[原定退出标准](../reports/phase0-summary.md#2-退出标准逐条)达到 4/5，尚缺玩家亲自试玩至少两遍后的反馈。独立复核又找到了原验收集没有覆盖的边界情况，见第 2 节。

按照已经可运行的能力、剩余实现范围和技术风险，**完整产品的工程进度粗估约 25%–30%**。这个区间用于安排工作优先级。项目尚无分项工时预算，不能据此推算交付日期。以下各项以可核验的交付物为准。

| 设计目标 | 当前证据 | 达成判断 |
|---|---|---|
| 统一剧本语义和离线运行 | C0、M1、M11、M13 已能加载冻结剧本、渲染菜单、处理检定和事件并走到结局。参考数值层已接入。 | 小档单局已跑通。正式角色属性与道具修正待实现。 |
| 冻结前保证可玩性 | M2 可从一个初始状态全图穷举。M3 有四种策略，调查插件已集成。 | 已验证样板。校验与模拟仍有 C1–C6 所列缺口。 |
| AI 离线生产剧本 | [流水线模型](../../src/aimud/contracts/pipeline.py)和[补丁模型](../../src/aimud/contracts/patch.py)为草案。G5.5 可复用校验与模拟，G7 已有冻结哈希。 | 从种子到成品的生成、修复和质量审查尚未贯通。库内自动生成中档副本 0 个，修复后通过率、成本和多样性均未测。 |
| 中档精确校验 | 已声明叙事幕和接口变量。当前解释器使用全局时钟，搜索仍从单一入口开始。 | 独立幕钟、入口投影、跨幕证明和多开局验证尚未实现。 |
| 连续游玩与长期成长 | 现有局内物品、代价和态度可供后续复用。元层已有 v0.1 草案。 | 主神空间、结算、侵蚀、退场、传承与剧本库还没有跨副本运行记录。 |
| 中断续玩与体验验证 | 命令行能记录文本。仓库有三份脚本对局。 | 尚缺读档、笔记本和真人时长。正式前端按计划在 Phase 2 后设计。 |

### 样板与中档的差距

按[元层 §7.4、§17](L1-meta-layer-and-product.md#17-修订后的路线图)及[交接说明 §1.1.1](../../HANDOVER.md)评估。中档已提前进入关键路径，旧编译器设计中“小档 MVP、Phase 3 再扩中档”的排期需要同步更新。

| 指标 | 手写样板《沉钟镇》 | 中档目标 |
|---|---:|---:|
| 叙事幕 | 2 幕共用一个时钟 | 3–4 幕，各自计时 |
| 场景 | 10 | 20–30 |
| 行为 | 65 | 200–300 |
| 抉择点 | 2 | 至少 3，含跨幕影响 |
| 时间预算 | 全剧本 24 步 | 每幕最多 24 步 |
| 真人时长 | 无实测记录 | 90–120 分钟 |

重放[三份脚本记录](../../fixtures/handwritten/playthroughs/)后，每局选择 20–22 次，实际显示叙事正文 2,274–2,864 个字符。统计包括开场、结果、事件、场景、叠加段落与结局，按显示次数累加，排除菜单和输入。场景数、行为数分别达到中档下限的 50% 和 32.5%。这两项衡量内容量，真人是否愿意投入 90 分钟仍需另测。

### 基准验收

- 全量 pytest 共 **1,162 项通过**。Ruff 检查与格式检查通过，严格 mypy 检查 51 个源文件通过。
- 《沉钟镇》校验与四种策略各 500 局模拟共计 2,000 局，报告零错误、零警告。随机、贪心、知情、速通的真结局率依次为 1.2%、6.8%、83.6%、100%。选项密度 7、信息干旱第 90 百分位 5，均达到现行允许上限。
- [知情策略](../../src/aimud/validator/plugins/investigation.py#L710-L729)在证据可推导后读取正确候选。知情与贪心相差 76.8 个百分点，说明已知正确答案对该样板有显著作用。真人看过线索后能否自行得出答案仍需盲测。

## 2. 当前代码问题与设计风险

### 2.1 现有实现中可复现的六个问题

下表路径相对 [src/aimud/](../../src/aimud/)，行号对应基准提交。C1–C3 会造成错误放行或中断模拟，建议在生成器接入前解决。C4–C6 会影响冻结、批量校验或长期运行。

| 编号与优先级 | 位置 | 如何触发及影响 | 修复与回归标准 |
|---|---|---|---|
| C1 高 | [`contracts/archetypes/investigation.py:32,77–78`](../../src/aimud/contracts/archetypes/investigation.py#L32)，C0 §8.9 第 440 行 | 只限制了证据组的数量。把微型夹具两个结论的 `support_sets` 改成 `[[]]`，校验遍历 41,158 个状态后仍报零问题。`all([])` 恒真，空知识推出两个结论，关键知识集合为空，冗余检查也失效。 | 为内层列表增加非空约束并同步 JSON Schema。在解析阶段拒绝纯空组、有效组与空组混排。不要以删除空组来掩盖坏输入。 |
| C2 高 | [`sim/policies.py:91–113,245–250`](../../src/aimud/sim/policies.py#L91-L113)，C0 §13.5 | 把 F1 的终局抉择及三项候选迁到打断场景并同步 ID，V3/V4 通过，计 46,279 状态。贪心型与知情型首局均抛 `KeyError('SC_whisper')`。导航只为普通场景建表，却按任意目标直接索引。 | 目标不在静态图中时按无路径处理，回退探索。回归覆盖从普通场景追踪该目标，以及实际进入打断场景后正常答题。 |
| C3 高 | [`sim/__main__.py:68,127`](../../src/aimud/sim/__main__.py#L68)、[`contracts/config.py:38`](../../src/aimud/contracts/config.py#L38)、[`sim/runner.py:41`](../../src/aimud/sim/runner.py#L41)、[`sim/metrics.py:150`](../../src/aimud/sim/metrics.py#L150) | 为 F1 临时配置唯一硬指标 `option_density ≥ 1000`。20 局测得 5，正确退出 1。指定 0 或 −1 局，四种策略均未运行，指标消失，进程退出 0。 | 命令行、配置和正式检查入口都要求正局数。最终合并报告核对已启用的每个硬指标，缺值或未知名称应报错。保留独立的纯校验命令。 |
| C4 中 | [`contracts/scenario.py:231`](../../src/aimud/contracts/scenario.py#L231)、[`contracts/freeze.py:20–29`](../../src/aimud/contracts/freeze.py#L20-L29) | F1 的 `meta.seed = stable_hash("micro")` 即 1758164748809903919，校验通过，冻结前 JCS 编码抛 `IntegerDomainError`。生成器若写入常见的 64 位种子会在末步失败。 | 序列化整数限定在安全范围内，或为需保真保存的 64 位种子定义字符串编码。覆盖 2⁵³−1、2⁵³ 及实际哈希值，保证能在生成前报错或完整往返。 |
| C5 中 | [`interpreter/_core.py:579–592`](../../src/aimud/interpreter/_core.py#L579-L592)、[`validator/search.py:334,376–381`](../../src/aimud/validator/search.py#L334) | 对 F1 首个行为添加 12 个二值代价询问，V3 无问题。一步生成 4,096 个分支，只有 3 个不同逻辑后继。整张分支列表返回后才检查去重状态预算，百万状态上限控制不了单步峰值。 | 对包含事件级联的单步询问树和全图边数分别设预算。枚举期间计数并及早拒绝，报告行为与触发链。超限不得截断后宣告通过，也不能随意合并影响运气计算的 trace。 |
| C6 中 | [`interpreter/_text.py:76,102–105`](../../src/aimud/interpreter/_text.py#L76) | 全局文本缓存强引用剧本，导致本应清理缓存的终结器不能在剧本用完时触发。在同一进程分别加载并释放 10 个 F1 剧本实例，强制回收后，对照组存活 0 个，调用过 `resolve_text` 的存活 10 个。批量运行会持续积累。 | 缓存只持有剧本弱引用和文本表，或让单局对象拥有缓存。重复加载并销毁后，存活数应回落到基线。 |

以上实验使用 [F1 微型夹具](../../fixtures/micro/)的独立副本及其配套规模、指标配置。C3 仅在临时目录内替换指标。文末附复现命令。

### 2.2 接入元层前要裁定的六项设计问题

以下是接入 v0.1 后的风险。现有 Phase 0 尚未实现跨副本奖励、幕钟及开局钩子。

#### D1　保底判定必须和结算使用同一个“生还”定义

元层 §5.1 第 177 行允许隐藏结局对应死亡或失踪。[`contracts/enums.py:41–43`](../../src/aimud/contracts/enums.py#L41-L43) 和 [`validator/properties.py:43–65,154–157`](../../src/aimud/validator/properties.py#L43-L65) 则将所有隐藏结局计作非失败。如果玩家能稳定抵达隐藏死亡，真正逃脱只能靠运气，旧算法仍会判定保底成立。

建议按 `outcome` 是否逃脱来初始化安全终点，统一应用于保底、可生还距离、注定失败分析和模拟策略。单独定义角色是否会因结算后的侵蚀退场。若要保持旧算法，先禁止死亡或失踪的隐藏结局。用“唯一确定出口是隐藏死亡”的剧本验收，必须拒绝。

#### D2　分幕校验需要补齐入口状态和跨幕判定

元层 §7.2–7.3 第 260–276 行与 C0 §9、§11.1、§12.2 需一起修订。判定两个入口可以合并的标准是，对后续相同动作和回答，菜单、逻辑后继、故障及所验性质都相同。

- **入口身份。** 同样的接口变量可以通往两个不同入口场景，其中一个必死。即使场景相同，一次性事件是否已经触发也可能改变下一步。保留入口场景、全局档位、时间余裕、未来仍会读写的值与推理依赖。跨幕有效的 `used/fired/edge_prev` 须保留，能证明属于旧幕的位才可丢弃。首版限制打断必须在本幕返回，禁止普通移动绕过换幕。
- **换幕时点。** 规定换幕先记请求，在结清旧幕耗时、代价和事件后统一提交。写死终局、强制换幕与主动换幕冲突时的优先级。每步最多提交一次。C0 第 330–331 行原先要求最后一格绑定失败与预兆，需要区分普通幕尾和最终截止。排序改用幕序与幕内步数，不能继续只看 `step`。
- **保留玩家的选择权。** 玩家可以任选好或坏出口，与唯一动作随机落到好或坏出口，出口集合完全一样，保底结论相反。保留动作分组和各自的回答树。按幕正向发现真实入口，逆向计算各入口的保证生还、可能生还、真结局距离、运气依赖、最长剩余回合与可达场景和事件。
- **注定失败。** 若一次无征兆的结构型选择让玩家跨幕进入必败局面，之后还能走四回合，按终止处理会漏报。需定义跨幕超时如何还原，避免把上一幕第 20 步写到下一幕第 0 步上。参考 [`validator/properties.py:36,380,407`](../../src/aimud/validator/properties.py#L36)。按 C0 第 907–908 行，合成状态单独记忆与统计，同主图一起受每幕状态预算限制，不能作为真实可达的证据。
- **模拟器同改。** [`sim/runner.py:39,58`](../../src/aimud/sim/runner.py#L39) 和 [`sim/policies.py:208–222`](../../src/aimud/sim/policies.py#L208-L222) 使用单钟。要用全局总回合上限，对比本幕剩余步数与通往仍可获真结局的本幕出口距离，排除已经过期的抉择。投影删除知识不能算作获得知识。

**验收**　对同一份两幕小样，分别用保留完整历史的全图搜索和分幕搜索计算，对比每个开局的性质、距离、运气、注定转移分类、证据途径、文本知识交集及故障轨迹。两边共享同一套 `step` 语义。差异清零后再扩大规模。

#### D3　每个合法入口都要满足初始条件，推理证据应来自同一开局

元层 §6.1–6.3，第 222–248 行及 R7。若两个钩子需要同一标签，单独触发一个可能根本做不到。把这些虚构开局加入并集会让实际不可用的行为看起来可达。即使组合合法，无装备局可猜对，有装备局才能找到证据，合并统计也会掩盖基线问题。

建议由冻结目录和携带规则产生合法开局，标记各状态与证据途径来自哪些开局。对每个合法开局验保底，对基线独立验真结局、候选可推导和证据冗余。其他开局至少报告真结局是否可达，选本前明确提示受限情况。R7 中“其余性质在并集图上判定”需补基线例外。

C0 第 555–562、886 行还假定纯展示不改变状态。为模拟草案中的钩子，将 F1 起点改为 `SC_archive`，将 `EV_smoke` 触发条件改为持有旧车票。再手动给初始状态注入一张票，展示动作 `AC_archive__look_portrait` 会在零耗时下触发两个事件。无票对照组的逻辑状态保持不变。该变体只用来验证新入口的风险。当前搜索在 [`validator/search.py:329–333`](../../src/aimud/validator/search.py#L329-L333) 跳过展示行为。所有开局及换幕入口都应在显示菜单前完成事件处理，或拒绝存在待触发事件的入口，并确认展示行为保持逻辑状态。

#### D4　“只改变概率”可保留，现有分配公式达不到下界

元层 §4.2 第 143–148 行与 C0 §10、§13.4。前提是每次询问的所有历史下，所有声明结果均保持正概率，数值层私有计数不影响菜单、转移和终局判定。满足时无需把消耗品次数加入可达性搜索，但模拟和重放仍须保存次数。

现行默认数值表符合下界。为模拟草案的低风险、熟练度 1、三种结果，本次实验临时把成功率从 0.85 调为 0.93。套用 [`oracle/reference.py:72–78`](../../src/aimud/oracle/reference.py#L72-L78) 的截断再归一，实测得到 0.902913、0.048544、0.048544。后两者低于契约的 0.05，仍为正数，所以这里直接违反的是数值契约。建议单结果取 1。多结果时成功率上限为 1−(结果数−1)ε，其余按比例分配，先固定触底的项，再分配剩余概率。明确态度向上和向下修正的方向。

#### D5　结算与存档还缺少数据和唯一性约束

| 位置 | 反例与影响 | 建议 |
|---|---|---|
| 元层 §5.2、§7.2、§9.3、§11.1，第 181、265、348、391 行 | 换幕丢掉非接口知识，发行包又剥离 `key_knowledge` 所需的原型数据（[`contracts/archetypes/investigation.py:103–124`](../../src/aimud/contracts/archetypes/investigation.py#L103-L124)）。终局无法准确恢复全程线索比例。 | 编译期预计算关键知识集合，发行包带结算映射。局内按首次获取顺序维护全局集合和笔记本。未来推理需要的证据须另进幕间接口。规定分母为零时拒绝调查剧本或禁用该项。 |
| 元层 §2.2、§5.2–5.3、§6.1，第 79–81、186、193、223 行 | 同一代价同时绑定开局和结算，侵蚀 8 入场便有 2 档。全程零新增，平安退出也会累加到 10 并永久退场。关闭退场后，10 又没有对应分段。 | 只折算相对开局新增的档位，或禁止同一变量双向绑定。用 ≥ 上限判断退场。休闲模式把满值归入最高段。约束绑定变量能表示三个档位。 |
| 元层 §3、§4.3、§5.2、§6.1 | 一件多标签道具可同时产生两个局部物品。消耗后再按标签扣账无法确定来源，钩子物品若可带出还可能复制库存。 | 按携带实例分配钩子，固定命中顺序及共享次数。借入物品默认不可导出。核对本局消费、死亡遗失与净带出的数量守恒。 |
| 元层 §9–10，第 334–371 行 | 多个存档槽可从同一局分叉。仅持有种子并用记录答案重放，随机流未必前进。版本升级新增默认字段会改变现有 JCS 哈希。 | 同一局共享稳定的 `run_id`，首次结算原子写入，重复提交无副作用。老包先按原版本验哈希，再迁移并生成新包。锁定规则与目录版本，记录随机状态或按原规则推进抽样次数。测试中途恢复后下一次检定与连续运行完全一致。 |

#### D6　防刷指标还需覆盖经验和主线进度

依据元层 §2.1、§5.2–5.4、§12.2，用冻结版《沉钟镇》和参考数值层种子 7 实测以下路径。表中只记录现有剧本事实，元层后果为对草案的推演。

| 走法 | 步数 | 结局 | 关键知识 | 对规则的启示 |
|---|---:|---|---:|---|
| 重复同一交涉 | 21 | 生还 | 2/6 | 同一检定可成功 17 次。如果按成功次数给经验，低积分仍能练级。 |
| 先收集再撤离 | 21 | 同一生还结局 | 6/6 | 相同步数能得到全部知识倍率。只测空等会低估收益。应保留有调查贡献的合理撤离奖励。 |
| 记住答案后重玩 | 13 | 真结局 | 0/6 | 已知答案可直接通关。若每次真结局都使主线加一，重复同一副本就能推进主线。 |

保留允许猜答案的规则。主线按世界内稳定的副本 ID 首次真结局推进，跨角色、跨存档和跨内容版本去重。首通奖励与可重复收益分账。经验按有新贡献的首次成功计算，每副本设上限。保底无贡献时不发可积累资源。比较四种策略的每回合净积分、经验、带出、侵蚀与主线收益。C0 §13.5 的贪心策略没有最速生还目标，需要单独构造撤离策略。零真结局样本下，收益比未定义，应报告无法验收。

## 3. 整个项目的前五项风险

| 排名 | 风险及最早暴露阶段 | 降低风险的验证 |
|---|---|---|
| 1 | 分幕合并错误导致“已证明”与实际游玩分离。契约原型期即可暴露。 | 两幕全图对照，含不同入口、隐藏死亡、跨幕无征兆必败及互斥装备。 |
| 2 | 已观察到单步分支膨胀与高内存占用。反复生成和修复可能超预算，可在小档批量试验中量化。 | 同时记录真实入口数、可达与合成状态、最宽询问树、总边数、时间和峰值内存。以超限拒绝替代近似放行。 |
| 3 | 已复现空证据和零局模拟两类错误放行。若沿用相同规则，后续统计的生成通过率可能偏高。 | 将 C1–C4 加到常规回归，固定一批未参与调参的种子，所有失败和预算中止都并入分母。 |
| 4 | 模拟高分掩盖真人推理困难。手写样板试玩即可暴露。 | 对同一抉择盲测玩家实际见到的线索组合，记录能否解释判断、何时开始猜、何处想退出。不要用知情型的正确答案查询代替真人推理。 |
| 5 | 重玩收益压倒调查，或无过错退场消耗长期投入。最小结算原型即可暴露。 | 用 D6 三条脚本实测路线加零贡献等待做回归，加入退场边界、双存档、同副本换版本、连续失败后无钱治疗等长程测试。 |

**实测性能**　在 macOS arm64、Python 3.12.15 上单独校验冻结样板，728,004 个逻辑状态、2,749,438 条转移、0 个合成状态，耗时 36.93 秒，进程峰值 RSS 2.47 GB。主图搜索占 29.41 秒，约 80%，注定转移分析占 2.35 秒。与[仓库基准记录](../../bench/results.md#3-各阶段耗时秒不开-tracemalloc)的热点分布一致。当前小档的耗时与内存都高于每幕 30 秒、1 GB 的目标。分幕后的结果尚待单独测量。优先测量主图中的重复转换和常驻边表。合成搜索记忆化对其他高分支样本仍有价值。真实入口依赖上幕结果，不能直接把各幕视作相互独立的并行任务。

## 4. 关键决策与元层 §18 的九个开放问题

| 问题 | 首选方案和取舍 |
|---|---|
| 1 侵蚀 | 默认只改变概率。剧情确实需要时才启用开局绑定，并对全部合法入口重验。 |
| 2 幕钟 | 采用独立幕钟和三档余裕，保留迟到引起的剧情后果。若关键谜题依赖确切时刻，再针对该幕保留有限个剩余步数，并测入口增长。 |
| 3 伏笔 | 笔记本永久保留。后续推理、事件和文本条件引用的知识进入接口，能证明等价时可改传摘要。新增 b 个可独立变化的布尔量，入口组合最多放大 2ᵇ 倍。 |
| 4 结算 | 建议先把 `survive_floor_ratio ≤ 0.15` 作为观察指标。实际可领资源按 D6 去重并封顶。保留调查后安全撤离的收益，防止玩家因害怕损失而完全回避风险。 |
| 5 退场 | 首轮试玩默认关闭永久退场，另提供显式开启的高压模式。若保留默认开启，先消除重复计费，提供风险预告并在多局试玩中验证恢复机会。传承主线、档案及世界首通记录。 |
| 6 成长 | 保留八种检定标签。背景先作为配点预设，等真实使用频率显示玩法差异再引入职业。草案中的新角色只有 4 点，基线全 1 共 8 点（元层第 78、244 行），应加真实可创建的均衡与专精档。 |
| 7 开局数量 | 初版默认最多 1 个独立钩子，不做侵蚀绑定。预算按实际可达并集决定，超限先缩减单幕状态。若每个入口都保留独立持久位且复制相同图，样板 2 个入口约 146 万、24 个约 1,747 万状态。该数字是条件估算，实际入口可能合并，分幕后每幕基数也会变。 |
| 8 元剧情 | 使用小型、有限节点的菜单状态机，复用文本选择和存档。只有剧情真正需要完整事件语义时才扩展 M1，避免给无时钟剧情套用最后一格必失败的规则。 |
| 9 其他必要系统 | 补世界级结算历史，明确定义同局分叉、角色退场、剧本更新与重复领取之间的关系。再补中断后恢复目标与线索的简短回顾，可直接从冻结笔记和动作日志生成。 |

**Phase 1 范围。** 建议先用小档验证端到端生成，同时手写一份中档压力样本。备选是直接生成中档，能更早暴露长剧本问题，但生成、修复和分幕错误会互相干扰。在分幕对照通过前，优先选前一种。

## 5. 建议路线图

| 阶段 | 交付与通过标准 | 可并行任务 |
|---|---|---|
| Phase 0 收尾 | 修复 C1–C4 并补回归。无效输入应有明确报告，合法打断场景应能完成模拟。完成《沉钟镇》真人两遍试玩，核对菜单、推理和节奏。 | C5 设单步分支和总边数预算。C6 回收测试应与对照组一致。 |
| P1-pre | 先定 D1–D5 的契约、结算数据来源和全局首通规则。两幕夹具全图和分幕结果逐项一致。 | 风格规范、日志格式和费用测量设计。 |
| Phase 1A | **先小档跑通生成，同时验证手写中档样本。** 先用固定目录和少量道具测结算。固定种子批次自动修复后通过率 ≥90%，硬指标、多样性达标，记录每个合格副本的总成本与失败原因。 | 模型调用封装、确定性种子、文本门禁可在接口稳定后并行。 |
| Phase 1B | 扩到 3–4 幕，达到同样质量门槛。按既定目标每幕 ≤30 秒、≤1 GB，记录整局峰值、真实入口、分支和修复次数。 | 多副本可并行，单个剧本按入口依赖调度。 |
| Phase 1.5 | 用至少两个不同副本跑通主神空间、带入带出、治疗、退场与传承。重复读档不重复记账，恢复后的下一次检定一致。 | 目录审阅与元剧情内容。 |
| Phase 2 | 真人试玩 5–10 个中档，记录实际时长、做决定的依据、是否愿意再开一局，调整难度和退场。保留前端后置决定。 | 用本地对局日志复算指标，校准盲测与内容审核。 |
| Phase 3 | 调查原型通过真人验收后再引入规则怪谈。大档按需要评估。 | 正式前端在 Phase 2 之后另行设计。 |

## 6. 可行性判断

**技术上值得继续，游戏性还缺真人证据。** 现有单一解释器、冻结数据和独立校验器提供了可用基础。最可能先卡在中档入口组合与校验成本，其后是能否持续生成“同一玩家愿意再玩”的推理内容。一个手写样本不足以估计自动生成通过率或玩家连续游玩几十小时的意愿，当前没有依据给出成功概率。

---

## 附录　复核方法

在基准提交的仓库根目录运行。原项目使用 Python 3.12 和 uv，以下命令适用于 bash 或 zsh。性能结果取决于机器和运行负载。

```bash
uv sync --locked
uv run --frozen pytest -q
uv run --frozen ruff check src tests
uv run --frozen ruff format --check src tests
uv run --frozen mypy --strict src
uv run --frozen python -m aimud.sim check fixtures/handwritten/scenario.json
```

<details>
<summary>展开复现实验 C1–C6 和接入实验 D3、D4（不含样板答案）</summary>

以下命令读入微型夹具，只在内存或临时目录中构造测试数据。它展示基准提交的行为，修复后预期结果应随之改变。

```bash
uv run --frozen python - <<'PYTHON'
import gc
import json
import subprocess
import sys
import weakref
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from aimud import interpreter as m1
from aimud.contracts.archetypes.investigation import derivable, key_knowledge
from aimud.contracts.config import MetricsConfig, ScaleConfig
from aimud.contracts.enums import OUTCOME_ORDER, RiskLevel
from aimud.contracts.freeze import canonical_bytes
from aimud.contracts.hashing import stable_hash
from aimud.contracts.oracle import ActorState, CheckQuery
from aimud.contracts.scenario import Scenario
from aimud.contracts.state import build_index, logical_key
from aimud.oracle import CHECK_SUCCESS_P, ReferenceOracle, make_reference_oracle
from aimud.sim.policies import GreedyExplorerPolicy, InformedPolicy
from aimud.sim.runner import simulate
from aimud.validator.core import validate
from aimud.validator.plugins.investigation import InvestigationPlugin
from aimud.validator.static import static_checks

root = Path("fixtures/micro")
raw = (root / "scenario.json").read_text(encoding="utf-8")
scale = ScaleConfig.model_validate_json((root / "scale.json").read_bytes())
metrics = MetricsConfig.model_validate_json((root / "metrics.json").read_bytes())


def check(doc):
    sc = Scenario.model_validate(doc)
    plugin = InvestigationPlugin(scale)
    rpt, graph = validate(sc, scale, metrics, plugin)
    print("V3/V4", rpt.passed, "问题", len(rpt.issues), "状态", dict(rpt.stats).get("state_count"))
    return sc, graph, plugin


def empty_support():
    print("C1 空证据")
    doc = json.loads(raw)
    for c in doc["structure"]["archetype_data"]["conclusions"]:
        c["support_sets"] = [[]]
    sc, _, _ = check(doc)
    print(
        "无知识可推导",
        sorted(derivable(sc.structure.archetype_data, frozenset())),
        "关键知识",
        sorted(key_knowledge(sc)),
    )


def interrupt_cp():
    print("C2 打断场景中的抉择")
    doc = json.loads(raw)
    scenes = {s["id"]: s["actions"] for s in doc["scenes"]}
    cp = next(
        c for c in doc["structure"]["archetype_data"]["choice_points"] if c["id"] == "CP_well"
    )
    cp["scene"] = "SC_whisper"
    for c in cp["candidates"]:
        a = next(x for x in scenes["SC_well"] if x["id"] == c["action"])
        scenes["SC_well"].remove(a)
        a["id"] = c["action"] = c["action"].replace("AC_well__", "AC_whisper__")
        scenes[cp["scene"]].append(a)
    sc, graph, plugin = check(doc)
    for policy in (GreedyExplorerPolicy(), InformedPolicy()):
        try:
            records = simulate(
                sc,
                build_index(sc),
                policy,
                make_reference_oracle,
                1,
                metrics.sim_seed,
                graph,
                plugin,
            )
            print(policy.name, records[0].ending)
        except KeyError as err:
            print(policy.name, repr(err))


def zero_runs():
    print("C3 硬指标 option_density >= 1000")
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "metrics.json"
        doc = metrics.model_dump(mode="json")
        doc["thresholds"] = [{"name": "option_density", "kind": "hard", "min": 1000}]
        path.write_text(json.dumps(doc))
        for n in (20, 0, -1):
            p = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "aimud.sim",
                    "check",
                    root / "scenario.json",
                    "--scale",
                    root / "scale.json",
                    "--metrics",
                    path,
                    "--runs",
                    str(n),
                    "--json",
                ],
                text=True,
                capture_output=True,
            )
            result = json.loads(p.stdout) if p.stdout else {}
            print(
                "runs",
                n,
                "exit",
                p.returncode,
                "density",
                dict(result.get("stats", [])).get("option_density"),
                "issues",
                [i["code"] for i in result.get("issues", [])],
            )


def large_seed():
    print("C4 种子与 JCS")
    doc = json.loads(raw)
    doc["meta"]["seed"] = stable_hash("micro")
    sc, _, _ = check(doc)
    try:
        canonical_bytes(sc)
    except ValueError as err:
        print(repr(err))


def branching():
    print("C5 单步分支与后继")
    doc = json.loads(raw)
    action = doc["scenes"][0]["actions"][0]
    action["outcomes"][0][1]["cost_tags"] = [{"var": "CS_dread", "intensity": "light"}] * 12
    sc = Scenario.model_validate(doc)
    idx = build_index(sc)
    problems = static_checks(sc, scale) + InvestigationPlugin(scale).static_checks(sc)
    branches = m1.successors(sc, idx, m1.initial_state(sc, idx), action["id"])
    print(
        "V3 问题",
        len(problems),
        "分支",
        len(branches),
        "不同逻辑后继",
        len({logical_key(b.result.state) for b in branches if b.result is not None}),
    )


def retention():
    print("C6 释放剧本引用后检查存活数量")

    def load_one(render):
        sc = Scenario.model_validate_json(raw)
        idx = build_index(sc)
        ref = m1.render_opening(sc, idx, m1.initial_state(sc, idx))[0]
        if render:
            m1.resolve_text(sc, ref)
        return weakref.ref(sc)

    for render in (False, True):
        refs = [load_one(render) for _ in range(10)]
        gc.collect()
        print("resolve_text", render, "存活", sum(ref() is not None for ref in refs))


def design_probes():
    print("草案接入实验，非当前默认行为")
    doc = json.loads(raw)
    doc["structure"]["start_scene"] = "SC_archive"
    ev = next(e for e in doc["events"] if e["id"] == "EV_smoke")
    ev["when"] = {"op": "item_cmp", "var": "IT_old_ticket", "cmp": "ge", "value": 1}
    sc = Scenario.model_validate(doc)
    idx = build_index(sc)
    for n in (0, 1):
        s0 = replace(m1.initial_state(sc, idx), items=(n,))
        r = m1.step(sc, idx, s0, "AC_archive__look_portrait", ReferenceOracle(7))
        print(
            "持票",
            n,
            "耗时",
            r.state.step - s0.step,
            "事件",
            r.log.events_fired,
            "逻辑自环",
            logical_key(r.state) == logical_key(s0),
        )
    with patch.dict(CHECK_SUCCESS_P, {RiskLevel.low: 0.85 + 0.08}):
        q = CheckQuery("RQ_lore", RiskLevel.low, OUTCOME_ORDER, ActorState(()), "AC_archive__test")
        print("三分支", ReferenceOracle(7).distribution(q))


for probe in (empty_support, interrupt_cp, zero_runs, large_seed, branching, retention, design_probes):
    probe()
PYTHON
```

</details>

<details>
<summary>展开 D6 的三条实验路线（含《沉钟镇》谜底，建议先试玩）</summary>

以下三条路线用于检验结算草案，与第 1 节统计正文长度的三份原有记录不同。脚本只调用现有冻结剧本、解释器和参考数值层。

```bash
uv run --frozen python - <<'PYTHON'
from pathlib import Path

from aimud import interpreter as m1
from aimud.contracts.archetypes.investigation import key_knowledge
from aimud.contracts.freeze import load_frozen
from aimud.contracts.state import build_index, knowledge_set
from aimud.oracle import ReferenceOracle


def play():
    print("《沉钟镇》现有剧本，含剧透。仅验证路线，未模拟元层奖励。")
    sc = load_frozen(
        Path("fixtures/handwritten/scenario.frozen.json").read_text(encoding="utf-8")
    ).scenario
    idx = build_index(sc)
    keys = key_knowledge(sc)
    for route in (
        ["to_dock"] + ["agen_flood"] * 17 + ["leave"],
        [
            "to_belltower",
            "beam",
            "ask_ringer",
            "back",
            "to_registry",
            "guestbook",
            "ashes",
            "back",
            "to_dock",
        ]
        + ["agen_flood"] * 9
        + ["leave"],
        ["to_dock", "hire"]
        + ["back", "to_dock"] * 3
        + ["cp_quay", "to_bellpit", "clear", "cp_living"],
    ):
        s = m1.initial_state(sc, idx)
        oracle = ReferenceOracle(7)
        successes = 0
        while route and not s.ended:
            a = "cover" if s.scene == "SC_midnight" else route.pop(0)
            res = m1.step(sc, idx, s, "AC_" + s.scene[3:] + "__" + a, oracle)
            successes += int(a == "agen_flood" and res.log.outcome == "success")
            s = res.state
        print(
            s.step,
            s.ended,
            "关键知识",
            len(keys & knowledge_set(idx, s)),
            "/",
            len(keys),
            "重复交涉成功数",
            successes,
            "档位",
            s.tiers,
        )


play()
PYTHON
```

</details>
