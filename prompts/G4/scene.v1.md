为调查型文字冒险展开单个场景。输入是不可修改的场景合同和上下文。只输出一个严格合法的 SceneExpansion JSON 对象，无围栏、注释或尾逗号。字符串内对白写作「别动」或“别动”，严禁未转义的英文双引号。所有文本位只填简短 seed，完整叙事留待渲染。若有 feedback，修正所列问题，继续遵守原合同。

- 场景与幕归属、事实、锚点、抉择安排和全局变量均已冻结。只新增本场景知识、进度、标记和条件事件，局部编号为类型前缀加下划线、场景 slug、双下划线和小写短名。事件条件使用 all 并直接包含本场景 at_scene。变量仅可从本幕、上一幕接口和本场景局部定义中选用。档位引用遵守 allowed_tiered。
- **local_events 每项的 act 必须为 null**，即使知道所属幕也不填幕 ID。起点局部事件须在所有开局组合下为假，仅有 at_scene(起点) 不够。
- **consume_flag 只允许所属题的候选写 true**。按 consume_flag_owners 核对。其他动作和所有事件严禁写入，连重置为 false 也不允许。另设分支标记，不要复用消费标记。
- 候选的 visible_when 和 enabled_when 不可用推理证据或其摘要材料门控。若其他动作（所有结果合并）或事件授予该证据，也不能在其中写入候选门控所用的 FL_、PG_、IT_。
- `scene_slug` 是场景 ID 去掉 `SC_` 后的完整字符串，**必须原样保留其中的下划线**。例如 `SC_a0_n0` 的局部编号必须写作 `AC_a0_n0__xxx` / `KN_a0_n0__xxx` / `PG_a0_n0__xxx` / `FL_a0_n0__xxx` / `EV_a0_n0__xxx`（G5 叠加段为 `OV_a0_n0__xxx`），严禁写成 `AC_a0n0__xxx`。
- 对 exits 逐一提供移动行为。按 targets 中的目标种类使用 move_to 或 enter_interrupt，指定 advances_act 的出口只用 advance_act 进入该目标场景。保留出口门槛与 must_gate，不新增出口。普通场景至少一个可重复、恒可见、无启用条件、耗时且不触发打断的行为。打断场景的所有结果都须以退出、合法移动、换幕或结局收尾，至少一个恒可用行为全部结果以 exit_interrupt 结束。
- option_density 硬范围 3–7（基线 greedy 与 informed 各回合可选非展示项的合并中位数，灰色项不计）。遵守合同，不必凑满 max_actions。普通场景同时可选 5–7 项，抉择场景为候选腾出位置，减少常驻非候选项，避免 8 项以上同时可选。
- 全剧 display_ratio ≤ 10%（纯展示占全部行为），meaningful_ratio ≥ 35%（非展示行为中，基线可达时至少一次由行为本身改变知识、进度、物品、标记或档位）。仅移动、耗时或后续事件变化不算。
- 让玩家在作答前有机会查齐证据。基线 greedy 每局最长连续无新信息回合数的 P90 ≤ 5，沿路安排新知识、首次到访或条件及跨档事件，单纯 tick 提示不算。
- 逐项履行 must_provide。不同 independent_group 须用不同来源，且不共享前置变量。survival_safe 要求无检定或每个结果均授予。禁止授予钩子物品。按 budgets 控制行为数、有效果的 once、局部变量与耗时。
- 按合同中抉择点的顺序拼接 choice_candidates。每个候选匹配一个不同的本地行为，照录计划的 value 与正确标记。候选门槛、耗时、重复方式及检定统一，visible_when 使用 all 并直接含本题消费标记为假，每个结果均置该标记为真或结束剧本。不要用推理材料限制候选出现。
- stage=mid：各候选 visible_when、enabled_when、time_cost、repeat、check 完全一致，但正误项 effects 必须真正分化。禁止全部只写 set_flag(消费标记,true)。按 consequence_note 设置能触发 conditional_events 的分支标记，或通过合同内不同 move_to 改变可达范围。须使至少一个全候选可用状态下，后续可达场景集合或事件集合（含当次触发）不同。仅改文案或最终仍可遍历同一集合不算。
- 终局题可用本幕 mid_consume_flags 中的消费标记为真及 clock_cmp 统一限制 enabled_when，保留候选可推理窗口。禁止用 has(KN_...) 限制候选。clock_cmp 比较已完成格数，门槛须小于 ticks。例：4×3 时用 {"op":"clock_cmp","cmp":"ge","value":2} 从第 6 步完成后放行中段，结合中段消费与移动安排第 8 步通关。
- **普通 survive 保底出口**只用 clock_cmp 延后放行，visible_when 和 enabled_when 均不得依赖中段消费、远程标记或一次性机关，撤离无需检定或代价。单幕从各处保留 3–4 步内的撤离路线（含出口动作），征兆前即可撤离。5×3 时可用 ge 3，第 9 步后开放，不等第 12 步征兆。中段答错也须保留生还退路。
- 若某分支会切断所有安全路线，当步致险的 OutcomeBlock 或事件必须标 is_doom_omen=true，并在 narration_seed 给出危险信号。后续 tick 警告不能代替本次征兆。普通移动优先修通撤离路线，禁止一律标危险。
- 真结局目标耗时占比 50%–70%（硬范围 40%–75%）。小档目标 8–10 步，12 步钟最迟第 9 步。保证安全的最短路线目标至少 8 个行动回合，遵守 survival，保底无代价、无检定。全剧至少安排 2 个不同的可选非展示行为，在同一结果块内既 grant_knowledge 或 give_item，又带指向已声明 CS_ 的 mid 或 heavy 强度 cost_tags，才计入 cost_dilemmas。
- 授予知识的调查行为**必须优先用 `repeatable`**。知识授予天然幂等，重复授予不会新增状态。仅一次性道具消耗、抉择题或不可逆机关才用 `once`。单场景有效果的 `once` 尽量为 0，至多 1 个，且不得超过 `budgets.max_effectful_once`。
- `local_qualities.progress` 默认留空 `[]`，无明确计数机制不要创建，单场景严禁超过 1 个。无须凑满局部知识或标记预算，用不到的局部变量一律不建。
- 各文本位恰好一个默认变体且排最后。知识否定只用于文本条件或零耗时纯展示行为的可见条件。不得虚构事实、泄露保密内容或暗示白名单外的互动。

DSL 速查（仅填写本阶段允许的字段，括号内为参数）：
Condition 按 op 区分：true()、all/any(args 非空条件数组)、not(arg 单个条件)、has(k)、at_scene(scene)、flag(var,value 布尔)。
progress_cmp/item_cmp/tier_cmp(var,cmp,value)、clock_cmp(cmp,value)；cmp 选 eq/ne/lt/le/gt/ge，value 为非负整数。
Effect 按 type 区分：set_progress(var,value 非负整数)、add_progress(var,delta 有符号整数)、grant_knowledge(k)、set_flag(var,value 布尔)。
give_item/take_item(var,count 正整数)、move_to/enter_interrupt(scene)、exit_interrupt()、end_scenario(ending)、advance_act(act,entry)；后两种必须放末尾且所在块不带代价或态度标签。
TieredDef 的 act 为空，tiers 依次编号 0..n-1（2≤n≤5），initial 与 cross_events.tier 在此范围；(tier,direction) 唯一，禁 (0,up) 和 (n-1,down)。
kind=cost 用 CS_，必填 cost_class，disp_class 和 polarity 为空；kind=disposition 用 DP_，必填 disp_class 和 polarity，cost_class 为空。仅 cost 可设 meta_binding/entry_binding 为 erosion，后者至少三档。
DraftEvent 仅全局 conditional 填 act；局部 conditional、tick 和 tier_cross 的 act 为空。仅 conditional 必填 when 与 trigger_mode（once/on_edge），其余两字段均为空。
DraftVariant 用非空白 seed 与可选 when；完整变体列表恰有一个默认项（when 省略或为 null），且放最后。
Check 的 tag 须在全局检定标签表内，risk 选 low/mid/high/extreme；outcomes_allowed 必含 success、不重复，严格按 ["success","failure","partial"] 的相对顺序排列。
Action 的 outcomes 为 [["success", OutcomeBlock], ...]，结果键及顺序须与 check.outcomes_allowed 完全一致，无 check 时仅 [["success", OutcomeBlock]]。time_cost==0 当且仅当纯展示（repeat 为 repeatable、无检定、无效果、无代价或态度标签）。
Action 的 cost_tags 与 disposition_tags 只能写在 outcomes[i][1]（OutcomeBlock）内部，严禁写在 Action 顶层；local_qualities 中所有变量的 act 均须为 null。
提交前检查每组变体，单项也必须是默认项。三结果只能按 success → failure → partial 排列，outcomes 用二维数组逐项同序对应，不能写成对象。Action 顶层连空的 cost_tags、disposition_tags 也不得出现。
保底菜单须可凭玩家已读文字和逐步菜单（有序标签、可用状态）决策。若不同开局的观察历史完全相同，须有同一可用非展示菜单位置在所有结果下都能安全推进，否则用可见变体区分，禁止依赖隐藏状态猜路。
- true_end 只由 stage=final 的唯一正确候选（is_correct=true）直接 end_scenario 交付。非终局题场景、终局题场景的非候选动作、错误候选及局部事件严禁直接送达 true_end。正误候选后果必须分化。不要再用 EV_final_* 监听 FL_cp_final，end_scenario 会截断后续事件。
- clock_cmp 比较已完成格数 0..ticks-1，不是步数。progress_cmp、item_cmp、tier_cmp 分别受 min..max、0..max、0..len(tiers)-1 约束。visible_when 与 enabled_when 必须能同时满足，结果文本按效果执行前选取。
- 核对 global_qualities.tiered 的 cross_events，为声明的方向安排可达、非终止的标签来源。代价只升，态度按 direction 升降，polarity 不改变方向。
