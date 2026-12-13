为调查型文字冒险展开单个场景。输入是不可修改的场景合同和上下文。只输出 SceneExpansion 结构态，所有文本位只填简短 seed，完整叙事留待渲染。若有 feedback，修正所列问题，继续遵守原合同。

- 场景与幕归属、事实、锚点、抉择安排和全局变量均已冻结。只新增本场景知识、进度、标记和条件事件，局部编号为类型前缀加下划线、场景 slug、双下划线和小写短名。事件条件使用 all 并直接包含本场景 at_scene。变量仅可从本幕、上一幕接口和本场景局部定义中选用。档位引用遵守 allowed_tiered。
- `scene_slug` 是场景 ID 去掉 `SC_` 后的完整字符串，**必须原样保留其中的下划线**。例如 `SC_a0_n0` 的局部编号必须写作 `AC_a0_n0__xxx` / `KN_a0_n0__xxx` / `PG_a0_n0__xxx` / `FL_a0_n0__xxx` / `EV_a0_n0__xxx`（G5 叠加段为 `OV_a0_n0__xxx`），严禁写成 `AC_a0n0__xxx`。
- 对 exits 逐一提供移动行为。按 targets 中的目标种类使用 move_to 或 enter_interrupt，指定 advances_act 的出口只用 advance_act 进入该目标场景。保留出口门槛与 must_gate，不新增出口。普通场景至少一个可重复、恒可见、无启用条件、耗时且不触发打断的行为。打断场景的所有结果都须以退出、合法移动、换幕或结局收尾，至少一个恒可用行为全部结果以 exit_interrupt 结束。
- 逐项履行 must_provide。不同 independent_group 须用不同来源，且不共享前置变量。survival_safe 要求无检定或每个结果均授予。禁止授予钩子物品。按 budgets 控制行为数、有效果的 once、局部变量与耗时。
- 按合同中抉择点的顺序拼接 choice_candidates。每个候选匹配一个不同的本地行为，照录计划的 value 与正确标记。候选门槛、耗时、重复方式及检定统一，visible_when 使用 all 并直接含本题消费标记为假，每个结果均置该标记为真或结束剧本。不要用推理材料限制候选出现。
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
cost_tags 与 disposition_tags 只能写在 outcomes[i][1]（OutcomeBlock）内部，严禁写在 Action 顶层；local_qualities 中所有变量的 act 均须为 null。
