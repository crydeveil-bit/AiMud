# C0 契约规格审核报告（针对 v1.0-draft）

> 审核对象：`docs/design/C0-contracts-spec.md` v1.0-draft
> 上位依据：`docs/design/L1-scenario-compiler.md` v0.4、`CLAUDE.md`
> 审核人：独立契约审核（只读，未改动任何其他文件；未阅读既往 review 文件）
> 日期：2026-12-12

## 总体结论

C0 的骨架完整、方向正确：判别联合、ID 规范、单一 `step` 语义、oracle 抽象、错误码目录都已具备，大部分条款已经可以直接交给 Sonnet 实现。但**按现稿开工，至少有三处会让不同实现者写出行为不同、甚至无法自洽的代码**：一是 11.1 第 7 步的事件队列算法本身有缺陷，会对设计允许的 3 层级联误报 `F_CASCADE_DEPTH`，而且没说清"出队时是否重新判定条件"；二是"Schema 级约束"和"M2 校验"的边界没有划清，错误码怎样从 Pydantic 传出来也没有规定；三是 M3 的四种模拟策略没有写成算法，而 `knowledge_gap`、`informed_true_rate` 等**硬门禁**正依赖这些策略。另外，`luck_dependency`、注定转移分类、冗余度、关键知识、`E_CP_UNINFERABLE` 这几处"写死"的定义，要么能被理解成两种算法，要么能构造出"通过全部校验、实际推不出答案"的反例。M2 给 M3 和 M12a 的分析产物接口、开局渲染函数、调查原型规则在 Phase 0 由谁实现，也都还缺。建议 L1 先处理下文的 3 条阻断和与 Phase 0 相关的重要项，再开 M1 和 M13。

**统计**：共 31 条：阻断 3 条，重要 16 条，建议 10 条，存疑 2 条。

---

## 问题清单

### C1　阻断　§11.1 第 7 步、§8.6：事件队列会误报级联深度，出队语义不明

**问题**
1. once 条件事件要等出队执行时才记入 `fired`。因此在它排队、还没执行的这段时间里，每执行一个别的事件之后的"再扫描"都会把它重新入队，而且深度 +1。深度检查发生在入队时（7.4），所以重复入队的副本会触发 `F_CASCADE_DEPTH`，哪怕这个副本出队后本来会因为"本步已执行过"被跳过。
2. 事件入队后、出队前，它的 `when` 可能已经变假，比如前面的格事件把玩家 `move_to` 到了别处。规格没说出队时要不要重新判定。
3. §8.6 写跨档事件"每次发生对应的跨档都执行"，同时又写"同一步内最多执行一次"，两句自相矛盾。

**反例 1（误报）**：设计允许 ≤3 层级联。
```
EV_a (conditional, when: flag(FL_x))          # 本步行为 set_flag(FL_x) → 深度 1
EV_b (conditional, when: flag(FL_y))          # EV_a 设 FL_y → 深度 2
EV_c (conditional, when: flag(FL_z))          # EV_b 设 FL_z → 深度 3
EV_d (conditional, when: flag(FL_z))          #               → 深度 3
```
执行过程：EV_b 执行后再扫描，EV_c 和 EV_d 以深度 3 入队。EV_c 执行后再扫描时，EV_d 仍满足 `when`，也还不在 `fired` 中，于是以**深度 4** 再次入队，触发 `F_CASCADE_DEPTH`。可这个剧本实际只有 3 层级联，是合法的。M2 会把它报成 `E_FAULT_REACHABLE`，LLM 修复也无从下手。

**反例 2（出队语义分歧）**：玩家在 S1 执行 `move_to(SC_lab)`，同一步越过第 3 格。初始队列是 [格事件 T3（`move_to(SC_hall)`），局部事件 `EV_lab__door`（`when: all[at_scene(SC_lab), …]`）]。
- 实现 A：出队时不再判定条件，于是 `EV_lab__door` 照常执行，玩家人在大厅，却看到"实验室门在身后合上"。
- 实现 B：出队时重新判定条件，于是跳过它；它不记入 `fired`，下次进入实验室时才触发。

两种实现的状态图不同，而且只有 B 的文本是自洽的。

**修改建议**（改写 7.2–7.4 的条文）：
> 7.1 维护本步集合 `executed`（本步已执行的事件）与 `pending`（已在队列中未执行的事件）。
> `enqueue(e, d)`：若 `e ∈ executed ∪ pending` 则忽略（**先去重，后查深度**）；否则若 `d > MAX_CASCADE_DEPTH` → `F_CASCADE_DEPTH`；否则入队并加入 `pending`。
> 7.2 条件扫描：按 `events` 声明顺序遍历 conditional 事件，令 `v = eval(when)`。once：`v ∧ e ∉ fired` → `enqueue(e, d)`；on_edge：`v ∧ ¬edge_prev[e]` → `enqueue(e, d)`。扫描时更新所有 on_edge 事件：`edge_prev[e] ← v`。
> 7.3 出队 `(e, d)`，从 `pending` 移除。**若 e 为 conditional 且此刻 `when` 不成立 → 跳过**：不执行、不记 `fired`，也不触发再扫描。否则执行以下步骤：`executed += {e}`；若 e 是 once 条件事件，则 `fired += {e}`；执行 effects（遇 `end_scenario` 立即返回）；处理 tags，产生的跨档事件 `enqueue(x, d+1)`；最后做一次 `scan(d+1)`。
> §8.6 改为："tick / tier_cross 事件每个格、每次跨档各产生一次触发请求；同一事件在同一步内至多执行一次，重复的触发请求被丢弃。"

（"出队时重新判定"是需要 L1 拍板的选项，见决策点 D1。）

---

### C2　阻断　§1、§6"通道约束"、§8.x 各约束表、§12.1、§15 第 2 条：没划清"Schema 级约束"与"M2 校验"的边界，也没规定错误码怎样传出

**问题**：C0 反复说"在 Schema 层强制"（§6 通道约束、§8.1"Schema 级校验"），§15.2 也要求"每条 Schema 级约束都有正反例测试"。但很多约束需要整份剧本作上下文，例如引用存在、局部作用域、幕顺序、极性、`E_NO_ALWAYS_ACTION`、`E_CP_*`。规格没说哪些写成 Pydantic validator，哪些写成 M2 的函数。

**两种实现**：
- 实现 A：全写进 `Scenario.model_validator`。一旦失败就抛 `ValidationError`，只能报第一个错，错误码退化成 `E_SCHEMA`。G4 的 `SceneExpansion` 片段（缺全局上下文）在单独校验时也会失败。
- 实现 B：Pydantic 只管形状，其余都交给 M2。这样一来 §15.2 说的"Schema 级约束"在 C0 里几乎没有可测的内容，C0 和 M2 都可能以为对方在做。

另外，M2 需要一次收集**全部**问题并给出具体错误码（M8 修复依赖错误码），这与 Pydantic 遇错即停的模式天然冲突。

**修改建议**：在 §1 后新增"§1.1 校验分层（写死）"：
> | 层 | 位置 | 内容 | 报错方式 |
> |---|---|---|---|
> | V1 字段级 | Pydantic 字段类型 / 正则 / 长度 / `field_validator` | 类型、ID 正则、列表长度下限、枚举、VariantList 的 default 规则、`Check.outcomes_allowed` 含 success 且不重复、`TieredDef.tiers` 连续、各 `initial` 在取值范围内 | `PydanticCustomError(code, …)`，`type` 字段即错误码；M2 把 ValidationError 逐条转成 `Issue` |
> | V2 单模型级 | 仅依赖本模型字段的 `model_validator` | `E_OUTCOME_KEYS`、`E_DISPLAY_DEF`、`E_DISPLAY_TAG`、`E_REPEAT_TIME`、`E_SEED_EMPTY`、`conditional ⇔ when` | 同上 |
> | V3 全剧本静态 | `contracts/static_checks.py` 不实现；由 M2 实现 `static_checks(sc) -> list[Issue]`，**不得写进 Pydantic** | 引用完整、ID 唯一、局部作用域、极性、幕顺序、§8.3、§8.5、§8.7、`E_CP_*` 中的静态部分 | 收集全部，不遇错即停 |
> | V4 可达性 | M2 | §12.1"可达性与性质"、`E_FAULT_REACHABLE`、指标 | 同上 |
>
> §15.2 改为"每条 V1/V2 约束都有正反例测试，且断言错误码"。§12.1 的每个错误码都标明所属层（V1–V4）。

---

### C3　阻断　§13.2 指标口径 vs 设计 §4.1：模拟策略没有算法级定义，而硬门禁依赖它

**问题**：`option_density`、`info_drought_p90`、`knowledge_gap`、`informed_true_rate` 都是硬门禁，取值完全由 M3 的策略决定，可 C0 对策略只字未提，设计文档 §4.1 也只有一句话。以下几点会直接改变指标数值：
- "能带来新知识的行为"要怎么判断：是静态查看行为各结果的 `grant_knowledge`（看不到事件授予的知识），还是试执行 `step`？
- "未选过"的作用域是本局还是本次进入场景？
- 同优先级的多个行为怎么打破平局？没有新知识可拿时怎么办？
- **什么时候去碰抉择点**？候选行为本身不授予知识，贪心型可能拖到时钟耗尽都不选，那么两种策略的真结局率都接近 0，`knowledge_gap` 失去意义。更关键的是，知情型和贪心型选择抉择点的**时机**必须相同，否则 `knowledge_gap` 量到的就不是"知识的价值"。
- 随机型的候选集合包不包括纯展示行为？包括的话会在原地空转。
- 速通型的"最短距离"是乐观（合作 oracle）、期望，还是最坏情况？
- 每局的 RNG：策略和 oracle 是否用独立的随机流？各局种子怎样从 `sim_seed` 派生？

**分歧举例**：实现 A 中，贪心型只要遇到候选就以 1/3 概率选中；实现 B 中，贪心型只在没有新知识可拿时才盲猜。两者的 `knowledge_gap` 可以相差 0.3 以上，同一份剧本在 A 下通过、在 B 下不通过。

**修改建议**：新增"§13.5 模拟策略（写死）"与 `Policy` Protocol：
```
class Policy(Protocol):
    name: str
    def choose(self, sc, s: State, menu: list[MenuItem], rng: Random, ctx: RunContext) -> ActionId
RunContext { tried: set[ActionId] }          # 本局已选过的行为
RunRecord  { policy, run_index, seed, steps: list[StepLog], ending: EndingId | None }
simulate(sc, policy, oracle_factory, n, seed) -> list[RunRecord]
# 第 i 局：policy_rng = Random(H(seed, policy.name, i, "p"))，oracle 种子 = H(seed, policy.name, i, "o")
```
建议条文：
> 候选集 A = menu 中 enabled 且非纯展示的行为。
> **NEW(a)** ⇔ a 的某个结果的 effects 含 `grant_knowledge(K)` 且 `K ∉ s.knowledge`（静态查看，不试执行）。
> **CP(a)** ⇔ a 是某个抉择点的候选。
> **随机型**：在 A 中均匀随机。
> **贪心探索型**：
> 1. 若 A 中有某个抉择点 cp 的候选，并且满足以下任一条件：(a) A 中没有满足 NEW 的行为；(b) `completed_ticks ≥ ticks − 1`；(c) `cp.stage == final` 且 cp 的 `infer_from` 可推出 —— 则在 cp 的候选中均匀随机。
>    **注**：(c) 是"贪心型同样会去碰抉择点"的时机条件，贪心型照样盲猜；时机与知情型完全一致。
> 2. 否则在 {a ∈ A \ CP : NEW(a)} 中按"未选过优先"、再按声明顺序取第一个。
> 3. 否则在 {a ∈ A \ CP : a ∉ tried} 中取声明顺序第一个。
> 4. 否则在 A \ CP 中均匀随机。
>
> **知情型**：与贪心型逐条相同，只有第 1 步中"在候选中均匀随机"一处改为：若 `infer_from` 全部可推出则选 `is_correct` 的候选，否则均匀随机。
> **速通型**：见 C4 的 `dist_true` 表；选使 `min over branches (1 + dist_true(s'))` 最小的行为，平局取声明顺序；所有行为的这个值都是 ∞ 时，改用 `dist_safe`。

（具体的时机条件可以再调，但必须写死，并对两种策略完全相同。）

---

### C4　重要　§11、§12、设计 §7（M2→M3、M2→M12a）：缺 M2 分析产物接口

**问题**：设计文档要求 M2 给速通型提供"到真结局的最短距离表"，给 M12a 提供"可达状态分析"（死变体、最小知识集）。C0 没有任何对应模型或函数，也没有 `validate(...)` 的签名。还有一个隐藏问题：`visited` 不进逻辑状态，所以 M2 无法精确知道哪些逻辑状态下显示的是 `first_visit` 文本，而 M12a 对 `first_visit` 变体的最小知识集计算正依赖这一点。

**分歧**：M2 实现者可能导出整张图，也可能只导出距离；M12a 可能自己再跑一遍搜索，从而违反"唯一语义"原则。

**修改建议**：新增 `contracts/analysis.py`：
```
validate(sc, scale: ScaleConfig, metrics: MetricsConfig) -> tuple[Report, Analysis]   # M2 实现

Analysis {
  state_count: int
  dist_true:  Mapping[LogicalKey, int]   # 合作 oracle 下，到 true_end 的最少耗时行为数；不可达不入表
  dist_safe:  Mapping[LogicalKey, int]   # 到任一非失败结局
  safe_win:   frozenset[LogicalKey]      # 保底可达吸引子
  doomed:     frozenset[LogicalKey]
  text_usage: list[TextUsage]
}
TextUsage { slot: TextSlotId, variant_index: int, state_count: int,
            min_knowledge: frozenset[KnowledgeId],         # 适用状态 knowledge 的交集（结果文本再并上本结果授予的知识）
            first_visit_overapprox: bool }
```
同时写死 `first_visit` 的适用口径：
> 凡经由 `entered_new_scene` 的转移到达的状态，都视为 `first_visit` 与 `revisit` 均可能适用（过近似）。防剧透检查因此偏严，是安全的；死变体检查可能漏报，视为可接受。

---

### C5　重要　§8.9、设计 §2.3 / §7：调查原型规则在 Phase 0 无人实现，也没有插件接口

**问题**：设计文档说 `E_CP_*` 和冗余度规则"由 M6 注册到 M2"，可 M6 排在 Phase 1，而 Phase 0 的手写小档剧本恰好是调查原型。Phase 0 的 M2 要不要实现 `E_CP_*`？M3 的知情型需要"可推出"判定，这个判定由谁提供？C0 既没有 `ArchetypePlugin` Protocol，也没有 `derivable` 辅助函数。结果会是 M2 和 M3 各写一套"可推出"，违反唯一语义原则。

**修改建议**：
- 在 `contracts/archetypes/investigation.py` 中**实现**纯函数 `derivable(data, knowledge) -> frozenset[ConclusionId]`（最小不动点：反复扫描结论，直到不再新增为止），并配单元测试。它与 §5.3 的辅助函数性质相同，属于 C0。
- 在 `contracts/archetypes/__init__.py` 中定义：
```
class ArchetypePlugin(Protocol):
    archetype: Archetype
    def static_checks(self, sc) -> list[Issue]: ...                 # V3
    def graph_checks(self, sc, graph: StateGraphView) -> list[Issue]: ...   # V4（E_CP_UNINFERABLE、E_CP_MID_NO_EFFECT、冗余度）
    def informed_choice(self, sc, s: State, candidates) -> ActionId | None: ...
```
- Phase 0 由 M2 子会话按这个 Protocol 实现调查插件（放在 M2 的目录下），Phase 1 再整体迁移给 M6。见决策点 D7。

---

### C6　重要　§9.2、§11.1：初始状态不扫描事件，纯展示行为因此不再是"无操作"

**问题**：`initial_state` "不执行事件扫描"。如果某个 once 条件事件在初始状态下就成立（典型例子是起始场景的局部事件"初入病房"），它会在玩家的**第一个**行为之后才触发，而这个行为可能是纯展示行为（`time_cost = 0`）。后果有三：
1. 叙事错位：玩家"看了看窗外"之后才看到开场事件文本；
2. 纯展示行为在初始状态下改变了逻辑状态，打破了"纯展示行为 = 自环"这个隐含引理。C12 的"回合"计数和设计文档 5.3 的剪枝都依赖这条引理；
3. on_edge 事件的 `edge_prev` 在初始化时取 true，所以它在开局永远不会触发，与 once 事件的行为不对称。

**修改建议**（推荐做法，见决策点 D2）：增加 V4 校验 `E_EVENT_AT_INIT`：
> 不存在 conditional 事件，其 `when` 在初始状态下成立（once 事件），或其 `when` 在初始状态下成立却期望靠边沿触发（on_edge 事件）。开场叙事写进起始场景的 `first_visit` 文本。

并在 §11 的说明中写入引理：
> 在满足 `E_EVENT_AT_INIT` 的剧本中，纯展示行为产生的后继状态与原状态的 `logical_key` 相同。

M1 的单元测试必须覆盖这条引理。

---

### C7　重要　§11、§11.2：缺开局渲染函数

**问题**：`render_turn` 只负责某一步之后的输出。游戏开始时要显示起始场景的 `first_visit` 文本和命中的叠加段落，C0 没有对应函数。M11 只能自己拼，拼法又会与 §11.2 第 4 步各写一套。

**修改建议**：在 §11 中增加
> `render_opening(sc, s0) -> list[str]` = `select_variant(start_scene.first_visit, s0)` + s0 下命中的全部叠加段落（排序规则同 §7）。

---

### C8　重要　§5.2 vs 设计 §1.3：极性规则是否覆盖文本条件，两份文档冲突

**问题**：C0 写的是"其余**所有**条件位置中的 `has` 必须为正极性"，这就包括 `TextVariant.when`、`SceneOverlay.when`、结局文本。设计文档 §1.3 只列出了行为条件、事件条件和跨档条件。

**分歧**：按 C0 实现，叠加段落"只在尚不知道 K 时出现"（例如"墙上的字迹你还看不懂"）就无法表达。按设计文档实现，M2 对文本条件不查极性。

**哪边对**：极性规则存在的理由是让知识支配剪枝成立，也就是"多知道一点，可选行为不会变少"。文本不影响状态转移，豁免不会破坏剪枝。防剧透的最小知识集是在全状态集上计算的，它被禁止使用剪枝（设计 5.3），所以也不受影响。**设计文档对。**

**修改建议**：§5.2 改为
> 负极性的 `has` 允许出现在：纯展示行为的 `visible_when`；任何 `TextVariant.when`、`SceneOverlay.when`。其余条件位置（非展示行为的 `visible_when` / `enabled_when`、事件 `when`）必须为正极性。

---

### C9　重要　§13.2 `luck_dependency`：定义可被理解成两种算法，而且会低估运气依赖

**问题**：口径写的是"玩家最优策略下……最少需要的有利结算次数的最小值"，"有利结算 = 检定 success，或代价 Δ = 0"。
- 解释 A（0-1 最短路）：边权等于本步 trace 中有利答案的个数，在合作 oracle 下求最短路。
- 解释 B（博弈）：oracle 是对手，玩家每拿到一次有利结算就消耗一次"运气"。

两者结果不同，而且"有利结算"的枚举本身就不完备：
- **反例**：真结局要求 `tier_cmp(DP_nurse ≥ 2)`，唯一的途径是两次 `disposition_tags {DP_nurse, up, light}`。每次需要 Δ = 1，这是运气，但 disposition 不在"有利结算"之列。按解释 A 算出的 `luck_dependency` 是 0，实际需要 2 次好运。
- partial 也没有归类。检定 `allowed = [success, failure, partial]` 而路线需要"非 failure"时，partial 算不算运气？
- `outcomes_allowed = [success]` 的确定性检定，A 会把它算成 1 次有利结算，显然不对。

**修改建议**（推荐解释 B 的形式化版本，不再需要列举"什么是有利"）：
> 令 G 为可达状态图。非展示行为严格推进 `step`，因此去掉纯展示自环后 G 是 DAG。对 `successors(s, a)` 的分支按 trace 前缀建成询问树。定义
> - `L(s) = 0`，若 `s.ended` 是 true_end；`L(s) = ∞`，若 s 是其他终止状态；
> - 否则 `L(s) = min over 非展示可选行为 a 的 V(root(s, a))`；
> - 询问树结点 n：叶子 → `L(后继状态)`；只有一个子结点 → `V(子结点)`；多个子结点 →
>   `V(n) = min( max_i V(c_i), 1 + min_i V(c_i) )`；
>   含义是：要么让 oracle 任意取值，要么花 1 次"运气"指定取值。
>
> `luck_dependency = L(s0)`。按 `step` 从大到小做一遍 DP 即可算出，复杂度与状态图规模呈线性关系。

---

### C10　重要　§13.4 参考数值层概率表：有三处与契约或设计冲突

1. `allowed = [success]` 时，"截断在 [ε, 1−ε] 并归一化"会把 success 截成 0.95，可剩下的概率无处可分。这与设计 §1.3"只含 [success] 即确定性"冲突。
2. `allowed = [success, partial]`（不含 failure）时，"从失败的概率中划出 1/3 给 partial"中的"失败概率"无从定义。实现 A 让 partial = 1 − p_s；实现 B 给 partial 1/3 的失败概率，剩下的概率无处安放。
3. 结果的抽样顺序没有规定。`CheckQuery.allowed` 用剧本声明的顺序，同一个随机数在不同声明顺序下对应的结果不同。

**修改建议**：
> - `|allowed| = 1`：直接返回该结果，**不消耗随机数**。
> - 设 `p_s` 为查表所得的成功率。若 `allowed` 含 failure 与 partial：`p_p = (1 − p_s) / 3`，`p_f = (1 − p_s) · 2/3`；若只含 partial：`p_p = 1 − p_s`；若只含 failure：`p_f = 1 − p_s`。然后把每项截断到 `[ε, 1 − ε]` 并归一化。
> - 每次询问恰好消耗一次 `rng.random()`，按固定顺序 success → failure → partial 累积区间取值。`CheckQuery.allowed` 一律按此顺序给出。

---

### C11　重要　§10、§11.1 第 5 步、§11 `successors`：档位已饱和时要不要询问 oracle；分支去重；Δ 越界

**问题**：
- cost 已在最高档时，还要不要询问 oracle？实现 A 照样询问，`successors` 因此多出一个状态相同的分支，trace 也多一项。实现 B 跳过询问，于是 RNG 消耗序列不同，同一种子在两种实现下打出的局面不同，StepLog 也无法对齐。
- `successors` 要不要合并后继状态相同的分支，没有规定。合并与否会影响 C9 的 DP 和分支计数统计。
- §11.1 第 3 步只规定检定结果越界时报 `F_ORACLE_CONTRACT`；cost 或 disposition 返回的 Δ 越界时怎么处理，没有写。

**修改建议**：
> 第 5 步：**无论档位是否饱和，每个 tag 都询问 oracle 一次**，Δ 应用后再截断。返回值 `∉ {0..MAX_TIER_STEP}` → `ScenarioFault("F_ORACLE_CONTRACT")`。
> `successors` **不合并**分支，每个 oracle 答案组合对应一个 Branch；状态去重由调用方按 `logical_key` 完成。

---

### C12　重要　§12.1 `E_DOOM_UNCONTROLLED`、设计 §5.1：注定转移分类缺少归责规则和还原语义，计算代价也没有说明

**问题**：
1. **归责**：一次转移包括"行为结果 + 本步触发的全部事件"。规格只说"结构型注定转移**所在的**行为结果或事件必须标 `is_doom_omen`"。**反例**：玩家执行"等待"（结果没有征兆），这一步越过第 3 格，格事件 `set_flag(FL_exit_sealed)`（不可逆，没有征兆），同时一个跨档事件带征兆。这次转移算不算"有征兆"？实现 A 只看行为结果；实现 B 看本步执行过的任一元素；实现 C 只看"导致注定的那个元素"，而这无法判定。
2. **还原语义**：超时型的判定是"把 s′ 的 `step` 还原为 s 的 `step`、其余不变"。但 s′ 里已经包含本步格事件造成的改动，还原 `step` 后这些格事件会在下次越格时**再执行一次**。还原出的状态通常不在可达集里，可能因为格事件被重复执行而"误判为非注定"，结构型注定就被归成了超时型，不再需要征兆。
3. **计算**：还原状态不在可达图中，判断它是否注定需要从它出发重新做一次前向搜索。最坏情况下，每个注定转移都要一次局部搜索，状态预算没有涵盖这部分。

**修改建议**（建议条文）：
> - **征兆判定**：转移 s →(a, trace) s′ 视为"有征兆"，当且仅当所选结果的 `is_doom_omen` 为真，或 `StepLog.events_fired` 中某个事件的 `is_doom_omen` 为真。
> - **超时型判定**：令 r = s′ 但 `r.step = s.step`。若 r 非注定，则为超时型。r 是否注定，用从 r 出发、与主搜索共享记忆表的前向搜索判定；这类附加状态计入 `state_budget`。（承认还原状态可能重复执行格事件，这是定义的一部分，不另作修正。）
> - **≤3 回合判定**：`maxturns(s′)` = 从 s′ 出发、在所有行为和所有 oracle 分支上，到终止状态的最长路径上非展示行为的个数（DAG 上做 DP）；要求 `maxturns(s′) ≤ DOOM_TURN_LIMIT`。
> - 注定集合：`NonDoomed` = 从非失败终止状态出发、沿任意边做反向闭包所得的集合；`doomed = 可达 \ NonDoomed`。

---

### C13　重要　§8.9"关键知识"：定义的文字有误，无法实现

**问题**：原文是"出现在任何 `progress_cmp` 门控条件、或 `move_to` 所在行为的 `visible_when` 中的知识"。`has(K)` 不可能"出现在 `progress_cmp` 中"。这句话至少有两种读法：
- A：与 `progress_cmp` 同处一个条件树中的 `has`；
- B：门控"修改主线进度的行为"的 `has`（设计文档 §2.3 的原意）。

另外，原文只看 `visible_when`，`enabled_when` 门控的移动被遗漏了，作者可以借此绕开冗余度要求。

**修改建议**：
> **关键知识** = 以下集合的并：
> (1) 对每个抉择点 cp、每个 `c ∈ cp.infer_from`，递归展开 c 的全部 support_set 后出现的知识；
> (2) 行为 a 的 `visible_when` 或 `enabled_when` 中正极性 `has(K)` 的 K，前提是 a 的某个结果的 effects 含：修改 `structure.progress_spines` 中某变量的 `set_progress` / `add_progress`，或者 `move_to`。

---

### C14　重要　§8.9"独立途径 / 冗余度"：事件途径的场景未定义，途径是否须可达未定义，缺算法

**问题**：
1. 途径可以是事件，可全局事件没有"来源场景"。两种读法：A，全局事件与任何场景都"不同"，于是总算独立；B，全局事件与任何场景都"相同"。按 A，作者只要再写一个全局事件就能凑够冗余度。
2. 途径要不要在可达状态中真的执行过？一个永远灰色的分支，或者只能在 K 已持有之后才触发的途径，算不算数？
3. "最大两两独立子集"是最大团问题。规模很小，但要写明算法以保证结果一致。

**修改建议**：
> - 途径 p 的属性：`src`（行为 ID 或事件 ID；同一行为的不同结果合并为一条途径），`scene`（行为所属场景；局部事件取其 `at_scene` 所指场景；全局事件取 ⊤，即与任何场景都相同），`gates`（行为：`visible_when ∪ enabled_when` 中 has / flag / progress_cmp / item_cmp 引用的变量 ID；事件：`when` 中的同类变量 ID）。
> - **只计"有效途径"**：存在一条可达转移，在其前状态中 `K ∉ knowledge`，并且该转移执行了此途径的 `grant_knowledge(K)`。
> - `indep(p, q) ⇔ p.src ≠ q.src ∧ (p.scene ≠ q.scene ∨ p.gates ∩ q.gates = ∅)`，⊤ 与任何场景都相等。
> - 冗余度：只需判定"是否存在大小 ≥ 阈值的两两独立子集"。阈值 ≤ 3，枚举三元组即可，复杂度 O(n³)。

---

### C15　重要　§8.9 `E_CP_UNINFERABLE` vs 设计 §2.3 第 5 条：逐条可得不等于能同时获得

**问题**：C0 写的是"所需知识**都至少**被一个可达的 `grant_knowledge` 授予"，设计文档写的是"至少一个 support_set 的全部知识都可获得"。两种写法都只检查**单条**知识可达，不检查它们能否在**同一局**中同时持有。

**反例（通过全部校验，却永远推不出答案）**：
```
CP_mid  候选 A → move_to(SC_archive)；候选 B → move_to(SC_chapel)；候选 C → move_to(SC_well)
KN_ledger 只能在 SC_archive 获得；KN_bell 只能在 SC_chapel 获得
CN_culprit.support_sets = [[KN_ledger, KN_bell]]
CP_final.infer_from = [CN_culprit]
```
三个中段候选通往不同的幕后区域（`F_ACT_BACKWARD` 禁止回头）。两条知识各自可达，所以 `E_CP_UNINFERABLE` 通过；但任何一局都无法同时持有两者，终局抉择注定只能盲猜。`knowledge_gap` **可能**会报警，但硬门禁不应依赖统计指标兜底。

**修改建议**：
> `E_CP_UNINFERABLE`（V4）：对每个抉择点 cp，存在可达状态 s 满足：`s.scene == cp.scene`；cp 的候选在 s 中可见且可选；并且 `cp.infer_from ⊆ derivable(s.knowledge)`。

---

### C16　重要　§8.3、§8.7、设计 §5.1：时钟终局可以绑定 survive 结局，保底可达因而形同虚设

**问题**：§8.3 说最后一格指向"任一已声明的结局，**通常**是 fail"。

**反例**：最后一格绑定 `ED_dawn`（type = survive）。玩家从开局反复选"等待"就能到达非失败结局，于是保底可达自动成立；同时任何状态都不会"注定"，`E_DOOM_UNCONTROLLED` 失效。整套保底生还线的设计（设计 §2.2）都被架空了。同理，起始场景里如果有一个恒可用行为"立刻离开"直接 `end_scenario(survive)`，效果相同。

**修改建议**：
> - §8.3：最后一格的 `end_scenario` 所指结局，其 type **必须为 `fail`**（`E_CLOCK_END_UNBOUND`）。（生存类原型需要"撑到天亮"时，在 Phase 3 修订原型接口时再放开。）
> - 新增软指标 `safe_min_turns`：在对手 oracle 下，保底策略到达非失败结局所需的最少耗时回合数，小档下限 8（Phase 2 校准）。以此阻止"开局就能逃"的平凡解。

---

### C17　重要　§6 `move_to` / `enter_interrupt`、§8.7：打断场景与"幕"的关系未定义

**问题**：`F_ACT_BACKWARD` 按"当前场景所在幕"判定，而打断场景也有 `act` 字段。由格事件触发的通用打断（例如"走廊追逐"）很可能声明在第 0 幕，却在第 2 幕被进入。
- **反例**：`SC_chase` 属于 `AT_0`，其中某个行为 `move_to(SC_lobby)`（`AT_0`）。玩家在 `AT_2` 被格事件打断进入 `SC_chase`，选了这个行为后回到了第 0 幕。按"当前场景（`SC_chase`）的幕"判定不会报 `F_ACT_BACKWARD`，幕单调性（设计 §5.3 按幕分解的前提）就被打破了。
- `enter_interrupt` 本身完全不检查幕。

**修改建议**：
> "当前幕" `cur_act(s)` = `s.scene` 所在幕；若 `s.return_scene ≠ None`，则取 `s.return_scene` 所在幕。`move_to` 目标幕的 order 必须 ≥ `cur_act(s)` 的 order，否则 `F_ACT_BACKWARD`。打断场景的 `act` 字段只用于预算归属，不参与此判定。

---

### C18　重要　§13.2 指标口径：其余几处歧义

1. **`meaningful_ratio`**：原文是"执行后关键资源发生变化"，但"执行后"指什么没说清。A 读法：整步（含格事件和条件事件）之后的状态差，那么每个越格的"等待"都会因格事件改了 flag 而算作有意义，指标可以被注水。B 读法：只看本行为结果的 effects 和 tags。**建议**：
   > 比较第 5 步结束时与行为执行前的状态，在 knowledge / items / progress / flags / tiers 上是否有差异；不计第 6–7 步。
2. **`info_drought_p90`**：A 是把所有局的所有干旱段混在一起取 p90；B 是每局取最长段，再对各局取 p90。两者差异很大。**建议**：选 B（干旱衡量的是最坏体验），局末未结束的段也计入。
3. **`clock_pressure`**：以 `end_scenario` 结束的那一步不执行第 6 步，所以"最短耗时步数"可以是 A（终止状态的 `step` 值）或 B（路径上 `time_cost` 之和）。**建议**：选 B。
4. **`option_density`**：处于打断场景中的回合计不计入？**建议**：计入，与玩家感受一致。
5. **`ending_diversity`**：是否包括速通型和随机型？原文是"四种策略"，与设计文档一致，无需改动，只需确认。

---

### C19　重要　§1、§9：把 `State` 定为 Pydantic 冻结模型会使 M2 的穷举代价过高

**问题**：§1 规定"所有模型"都用 Pydantic 加 `frozen=True`，`State` 的映射字段又要求不可变映射。M2 在小档下的状态预算是 10⁶ 个状态，按每个状态约 8 个行为、每个行为 2–4 个分支估算，大约要执行 3×10⁷ 次 `step`。如果每次效果应用都构造一个新的、经过校验的 Pydantic 实例，单次就是几十微秒的量级，总耗时达到小时级。Phase 0 的"实测状态数与耗时"会测到的只是实现选型的开销，而不是剧本复杂度本身。`logical_key` 返回 bytes，每个状态还要额外序列化一次。

**修改建议**：
> - `State` 不是 Pydantic 模型，而是 `@dataclass(frozen=True, slots=True)`。各映射用"按剧本变量声明顺序排列的元组"表示（`progress: tuple[int, ...]` 等），并由 `ScenarioIndex`（变量 ID → 下标）提供命名访问。
> - `logical_key(state)` 返回可哈希的元组；另提供 `logical_key_bytes`，用于持久化和跨语言实现。
> - M1 在单步内部可以使用可变的工作副本，只在返回时冻结。
> - 冻结剧本、问题报告等 I/O 模型仍用 Pydantic。

---

### C20　建议　§11 `StepLog.rendered`、§14.6 `text_slot_id`：日志里应记录文本位引用，而不是字符串

**问题**：`step` 每执行一次都要选好并保存结果文本和事件文本的字符串。M2 穷举时这些全是浪费；M12a 反而需要知道"哪个文本位的第几个变体"被选中，才能做死变体检查。`text_slot_id` 只在 §14.6 举了一个例子，没有给出规则。

**修改建议**：把 `text_slot_id` 的生成规则移到 C0-core（§7）并写全，例如 `AC_x/label`、`AC_x/outcome/<o>/text`、`EV_x/text`、`SC_x/first_visit`、`SC_x/revisit`、`OV_x`、`ED_x/text`。`StepLog.rendered` 改为 `list[TextRef]`，其中 `TextRef { slot: str, variant_index: int }`，由 `render_turn` 再换成字符串。

---

### C21　建议　§6 `enter_interrupt`：同一步内由事件造成的嵌套打断

**问题**：静态的 `E_NESTED_INTERRUPT` 只检查打断场景中的行为。可在同一步里，玩家行为进入打断后，又有格事件执行 `enter_interrupt`；或者两个事件先后进入打断，都会触发运行时的 `F_NESTED_INTERRUPT`。这种情况在 LLM 生成的剧本中会频繁出现，修起来也很麻烦。

**建议**：Phase 0 先保持报故障的语义（M2 能通过 `E_FAULT_REACHABLE` 发现），但在错误信息里给出修复指引；L1 另行决定是否改为"后到的打断被丢弃，并记入 StepLog"。见决策点 D9。

---

### C22　建议　§12.1：`E_DEAD_ACTION` 与 `E_GREY_FOREVER` 没有区分定义

**建议条文**：
> `E_DEAD_ACTION`：在所有可达状态中，该行为都不出现在 `menu` 中（不可见，或 once 行为已被消耗）。
> `E_GREY_FOREVER`：出现在 `menu` 中，但在所有可达状态中 `enabled == False`。
> 两者都只针对非展示行为；纯展示行为不可见时报 warning `W_DEAD_DISPLAY`。

另外建议增加 warning `W_DEAD_OUTCOME`：某个结果分支在任何可达转移中都没有出现过。在当前语义下这只可能由故障导致，可以留作防御性检查。

---

### C23　建议　缺失的 Schema 约束和错误码（汇总）

以下约束建议补入相应章节，并在 §12.1 中登记：
- `ProgressDef`：`min ≤ initial ≤ max`；`ItemDef`：`0 ≤ initial ≤ max`；`TieredDef`：`0 ≤ initial < len(tiers)`；`TierCrossDef.tier` 在 [0, n−1] 内（`E_TIER_DEF`）。
- 每个 tier_cross 事件**恰好**被一个 `TierCrossDef` 引用（`E_TIER_EVENT_REF`）。
- `end_scenario` 必须是所在 effects 列表的最后一项（`E_EFFECT_AFTER_END`）。
- `meta.schema_version` 与 `CONTRACTS_VERSION` 不匹配（`E_SCHEMA_VERSION`）。
- `ClockDef.tick_events` 的键集合不是 1..ticks，或格事件没有恰好出现一次（`E_CLOCK_KEYS`）。
- §14.7 用到的 `E_PATCH_SCOPE` 没有登记在 §12.1 中。
- `F_ORACLE_CONTRACT` 应同时覆盖 Δ 越界的情况（见 C11）。
- `E_DIM_LIMIT` 中的 `max_knowledge` 是否计入局部知识，需要写明。建议计入，因为状态空间按全部知识计算。

---

### C24　建议　§8.9 `E_CP_UNIFORM`：均匀性约束不够严

**问题**：现在只要求 `visible_when` 和 `enabled_when` 相同。候选之间的 `check`、`time_cost`、`repeat` 可以不同；菜单顺序可能泄露答案（LLM 习惯把正确项放在第一个）；同一个 `consume_flag` 可以被多个抉择点共用；同一个行为可以同时是两个抉择点的候选。

**建议条文**：
> `E_CP_UNIFORM` 追加：同一抉择点的候选，`repeat`、`time_cost`、`check`（含 tag、risk、outcomes_allowed）完全相同。
> `consume_flag` 在全部抉择点之间唯一；一个行为至多属于一个抉择点（`E_CP_SHARED`）。
> G5.5 合并时，按 `H(meta.seed, cp.id)` 确定性地打乱候选行为在 `actions` 中的相对顺序。
> §11 写明：菜单（`MenuItem`）只显示 label 和是否可选，**不显示**检定、风险与耗时。

---

### C25　建议　§1、§7、§8.3、§8.8：序列化细节

- **"不含控制字符"** 会把换行符 `\n` 也排除在外，而多段文本需要换行。建议改为："不含 `\n` 以外的 C0/C1 控制字符"。
- **哈希的输入**：`SHA-256(JCS(scenario))` 没有规定用哪种 `model_dump` 选项（是否 `exclude_none`、`exclude_defaults`、`by_alias`）。建议写死为 `model_dump(mode="json", by_alias=True, exclude_none=False, exclude_defaults=False)`。
- **`ClockDef.tick_events: dict[int, …]`** 在 JSON 中键会变成字符串，JCS 排序后是 "1", "10", "2"，严格模式下解析行为也不一。建议改成 `list[TickEntry { tick: int, events: list[EventId] }]`，按 tick 升序排列。

---

### C26　建议　§14.5–14.6：合并时事件与变量的顺序是语义的一部分，却没有规定

条件扫描"按 `events` 的声明顺序"进行，所以 G5.5 把各场景的 `local_events` 合并进 `Scenario.events` 时，**合并顺序本身就决定了运行行为**。建议写死：
> 合并顺序 = G2 全局事件（按 MacroPlan 中的顺序）→ 各场景局部事件（按 `scenes` 的声明顺序，场景内保持 G4 的顺序）。`Qualities` 各列表同理。

另外，`OverlayArtifact.label_variants` 怎样与 G4 的 `Action.label` 合并（插在 default 之前？），也应写明。

---

### C27　建议　C0 内部的小不一致，以及与设计文档的出入

- §7 的签名是 `select_variant(variants, state)`，§11 的签名是 `select_variant(sc, s, variants)`。以 §11 为准统一。
- §8.6 要求 tick / tier_cross 事件的 `trigger_mode` "必须取 once 且不起作用"，容易误导。建议改为 `trigger_mode: TriggerMode | None`，只允许 conditional 事件取非 None 值。
- 纯展示行为：设计 §1.3 要求"无任何 tags"，C0 要求"tags 含 `display`"。以 C0 为准没有问题，但 `display` 标签完全可以由定义推出，`E_DISPLAY_TAG` 属于冗余约束。建议让 M1 / M11 直接用 `is_display(action)` 判定，删除这条要求，或改为由合并步骤自动补上标签。
- §8.7 新增了"至少一个 survive 结局"的要求，设计文档中没有。建议保留，并回写到设计文档。

---

### C28　建议　§10：数值层契约测试和 trace 格式

- "抽样统计每个分支的概率 ≥ ε"没有规定样本量和显著性水平，测试会不稳定。建议在 Protocol 之外再加一个 `ExactOracle(Protocol)`，提供 `distribution(q) -> dict[OracleAnswer, float]`。M13 实现它，契约测试据此精确断言；抽样测试只作冒烟检查，固定样本量 10⁴、容差 0.01。
- `ChoiceTrace` 中"询问的种类与来源"的字符串格式没有规定。建议写死为 `"check:<action_id>"`、`"cost:<var>@<source>"`、`"disp:<var>@<source>"`，供报告复现和比对。

---

### C29　存疑　§8.9 冗余度的强度：可能过严，也可能过松

- **过严**：结论有多个 support_set 时，本身就是冗余（例如 [[K1, K2], [K3]]）。可现在 K1、K2、K3 都被算作关键知识，每条都要满足 ≥2 或 ≥3 条途径，所需途径数会成倍增加，可能让小档的行为预算吃紧。可以考虑改为"在结论层面计算冗余"：以每个 support_set 为单位，要求存在若干个途径互不相交的 support_set。
- **过松**：两条途径只要在不同场景就算独立，哪怕两个场景都锁在同一扇 `has(K_key)` 门后。设计文档的定义也是如此。是否要把"场景入口的门槛"也计入 `gates`，需要 L1 判断。

这两点都是设计层面的取舍。建议在 Phase 0 的手写剧本中实测后再定。

---

### C30　存疑　设计 §5.1：超时型注定可能很早发生，却直到最后两格才有征兆

玩家在第 2 格就可能因为剩余时间不够走完任何非失败路线而陷入超时型注定，此后只能在没有任何提示的情况下再走 10 多个回合。现有规则只要求最后两格的格事件带征兆，不保证超时型注定发生时就有提示。这一点是否违背"注定状态受控"的初衷，需要 L1 判断。可选的补充：超时型注定转移发生时，`maxturns(s′)` 也必须 ≤ `DOOM_TURN_LIMIT` + 2 个格的步数。

---

### C31　建议　§14：C0-pipeline 过早冻结

第 14 节的流水线产物在 Phase 1 之前不会被实现，也就无从验证。现在把它与 C0-core 一起冻结，到 Phase 1 时必然需要修订，届时还要连带升级 `CONTRACTS_VERSION` 的主版本号或次版本号。另外，G2 的 `MacroPlan` 缺少跨档事件的规划（设计 §3.1 规定 G2 负责声明"全部全局变量与档位"及其跨档事件），说明这一节还不成熟。

**建议**：把第 14 节标为"草案，Phase 1 开工前由 L1 复审后冻结"，不计入 v1.0.0 的冻结范围。

---

## 需要 L1 拍板的决策点

| # | 决策 | 推荐 | 理由 |
|---|---|---|---|
| D1 | 事件出队时是否重新判定 `when`（C1） | **是**，条件已不成立就跳过，不记入 `fired` | 能消除"人已离开、局部事件照样触发"的文本矛盾；对 once 事件不会造成漏触发，因为之后的扫描会再次捕获 |
| D2 | 初始状态成立的条件事件怎么处理（C6） | **禁止**（`E_EVENT_AT_INIT`），开场内容写进 `first_visit` | 另一种做法是开局执行一次事件处理，但那需要 oracle，`initial_state` 会因此变成多分支，代价大 |
| D3 | `luck_dependency` 采用哪种定义（C9） | **运气令牌博弈 DP** | 不需要枚举"什么结算算有利"，自动覆盖 disposition 和 partial，能在 DAG 上线性求解 |
| D4 | 时钟终局结局的类型（C16） | **必须为 fail**，并新增软指标 `safe_min_turns` | 否则保底可达与注定检查会被平凡地满足 |
| D5 | 档位饱和时是否询问 oracle（C11） | **始终询问** | RNG 消耗序列和 trace 结构稳定，跨实现结果可以复现；状态去重交给 `logical_key` |
| D6 | 文本条件是否豁免极性规则（C8） | **豁免** | 极性规则只为状态转移剪枝服务，文本不参与转移；与设计文档一致 |
| D7 | Phase 0 中调查原型规则由谁实现（C5） | C0 定义 `ArchetypePlugin` 并实现 `derivable`；**Phase 0 由 M2 子会话实现调查插件**，Phase 1 迁移给 M6 | Phase 0 的手写剧本是调查原型，M2 和 M3 必须共用同一个"可推出"判定 |
| D8 | `State` 的实现形式（C19） | **非 Pydantic 的冻结 dataclass**，各映射用元组编码，`logical_key` 返回元组 | 状态穷举是性能热点；Pydantic 只用于 I/O 模型 |
| D9 | 同一步内由事件造成的嵌套打断（C21） | **MVP 维持报故障**，并在报错中给出修复指引 | 语义最简单，M2 能静态发现；是否放宽留到 Phase 1 根据实际生成情况再定 |
| D10 | 打断场景如何参与"幕"的判定（C17） | 当前幕取 `return_scene` 所在幕；打断场景的 `act` 只用于预算 | 保住幕单调性，这是按幕分解的前提 |
| D11 | 校验分层（C2） | **四层 V1–V4**；Pydantic 只做 V1 和 V2，错误码通过 `PydanticCustomError.type` 传出 | M2 需要一次收集全部问题，修复器依赖错误码 |
| D12 | C0-pipeline 是否随 v1.0.0 冻结（C31） | **不冻结**，标为草案 | 避免 Phase 1 时被迫升级版本；该节本身也还不完整 |
| D13 | 冗余度的强度（C29） | 先按 C14 的定义实现，**在 Phase 0 的手写剧本上实测**后再决定是否改为结论层冗余 | 目前缺少数据，过早收紧可能让小档的预算不够用 |
