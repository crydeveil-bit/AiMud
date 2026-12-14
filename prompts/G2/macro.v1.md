根据 spec、seed_card、truth、catalog 和 scale 规划一部调查型文字冒险。只输出符合 MacroPlan 的结构化对象。保留真相圣经中的事实和实体 ID。若有 feedback，修复所列问题并重新核对全局一致性。此阶段规划分幕、线索与后果，只写叙事种子，不写玩家正文，不自行构造场景图。

1. 按从零开始的连续 order 规划各幕。每幕给出场景与行为数量上下限，使总预算落在 scale 内。首幕只有一个入口，不设偏移。入口槽名全剧唯一。换幕的 entry、同幕移动与 at_scene 条件的 scene 均用入口槽占位。槽名 quay 写作 SC_quay，已有 SC_ 前缀则直接使用，由 G3 绑定。每幕逐格列出从 1 开始的完整时钟，格事件恰好绑定一次。全局 tick 与 conditional 事件标注 act，跨档事件的 act 为空。倒数两格给出可观察的超时征兆。非末格 tick 不得直接结束或换幕。末格的最后一个事件结束于失败结局，或在非终幕换到下一幕。变体的唯一默认项放在最后。
2. 列出所有全局知识、进度、物品、标记和档位。变量只在所属幕与经前幕接口传入的幕可见。接口只传递下一幕确需的变量，不传档位，终幕留空。每幕预期有效果的一次性行动尽量控制在六次以内。小规模（small）优先用 **4×3=12 步**（4 格，每格 3 步），也可用 5×3=15 步。small 只能有 1 幕，格数 4–6。**`global_qualities.progress` 默认留空 `[]`**，最多 1 个且 `max` ≤ 2。全局知识 6–8 条（含摘要）、物品 ≤ 1、标记 ≤ 3，为局部扩展预留状态和边预算。其他规模每幕知识尽量控制在十条以内，并预留局部扩展余量。
3. 每个结论以可核查的事实为依据，支撑组只引用已声明的知识或结论，依赖不成环。保证本幕能看到推理所需知识。单幕 small 默认不建摘要（summary_of 留空），摘要主要用于跨幕压缩。若创建，禁止把材料的唯一或首次格事件来源放在含 end_scenario 的同格（即使分属不同事件），须在更早的格交付。摘要材料组合不得重复，至少取两个本幕可见的不同非摘要知识，事实仅取自材料。按材料先后用 all 连接 has 条件，由同幕唯一全局 conditional 事件一次授予摘要，不附带其他效果和标签。
4. 规划中段题和终局题。每题分配独有的不可逆消费标记、三个以上互异且同样可信的候选和唯一正确项，说明每项后果。中档至少一道中段题使正误选择通向不同且仍有安全出口的后幕场景。只有选对终局题才能走到真结局。不要用获知证据作为显示或启用候选的门槛。
5. 同时规划真结局、普通生还与失败。真结局用安全命运和 standard 或 major 奖励，普通生还用安全命运和 none 或 minor，失败用死亡或失踪和 none。奖励键不能重复。保底线从开局可执行，无须装备或检定，逐步写明所需知识。档案只由真结局解锁，关联的世界锚点限定在 spec.world_anchors 内。
6. 有入口钩子时，只选目录中有可购见证的标签。钩子物品在首幕，初值零，上限一，不可带出，禁止由事件授予。带出物另用目录中存在的 ID。

提交前逐项核对：
- 所有定义 ID 按类别唯一，全局 ID 禁用局部双下划线。知识、结论、档案的 fact_refs 只用 truth 已声明事实，列表内不重复。档案 unlock_on 非空且只含真结局，world_anchors 只取 spec.world_anchors，各列表内部去重。
- scene_budget、action_budget 均为 [下限,上限]，下限不大于上限。各幕区间之和须能满足 scale.scenes 和 scale.actions。场景数覆盖本幕入口数，入口占位不得互相冲突或撞用其他场景编号。G3 为每场预留至少 max(1,出口数) 个行为，再加全部候选数和单条知识最多的独立供给次数。按 redundancy_key、redundancy_final 给关键证据及摘要材料留足独立途径。
- option_density 硬范围 3–7（基线 greedy 与 informed 各回合可选非展示项合并求中位数）。小档优先 9–11 场，60 个行为宜分 10 场。普通场景同时可选 5–7 项，抉择场景减少常驻非候选项，避免 8 项以上同时可选。
- 把可推导整条证据链的途径安排在作答前，真结局保留少依赖随机结果的路线。D1–D4 的 luck_dependency 上限依次为 2/3/3/4，基线 informed 真结局率下限依次为 70%/60%/50%/40%，弱角色至少 30%。informed 比 greedy 的真结局率优势，基线至少 40 个百分点、强角色至少 25 个百分点。
- 按 scale 检查 acts、ticks_per_act、max_steps_per_act（格数×每格步数）、max_interface_vars（接口去重）、max_knowledge、max_knowledge_per_act（含传入）、每幕可逆与不可逆标记各自上限、max_tiered_vars、max_entry_bindings 和 max_hooks。progress_spines 只引用已定义进度且不重复。进度 min≤initial≤max，物品 0≤initial≤max≤99，exportable 非空时 initial 必须为 0。每个钩子独占一个物品。
- acts[].ticks 的 tick 从 1 到 time.ticks 连续有序，每格 events 非空，只列本幕 tick 事件 ID，所有 tick 事件各出现一次。末格唯一终止效果须在最后一个事件末尾。超时失败时，倒数第二格和末格各至少一个 is_doom_omen=true。advance_act 只指向下一幕已声明入口。EndingPlan 与 GlobalEventDraft 的 text_variants 各有且仅有一个默认项，必须置末。
- 抉择总数 ≥ scale.min_choice_points，mid、final 都要有。consume_flag 专属且本幕可见，不可逆标记 initial=false。只有本题候选可写 true，所有全局事件（tick、conditional、tier_cross）均严禁写任何消费标记，包括写 false。infer_from 只列已声明结论 ID，展开后的知识均在该幕可见。candidates 每项仅 value、is_correct、consequence_note 三字段，value 互异，禁止 action、effects 等额外字段。
- 每道 mid 在 consequence_note 写清正误分支的机制区别。预留独立分支标记和读取它的 conditional 事件或后继门槛，让正误选项的后续可达场景集合或触发事件集合确实不同。只置相同消费标记、只换文案或写入无人读取的变量都不够。
- 在 survival.steps 和候选后果中落实节奏。终局题可用中段消费标记和 clock_cmp 延后真结局，不能以知识 has 限制候选。保底步骤只引用本幕可见知识，uses_check=false，safe_endings 仅安全命运。hidden 若非安全命运，奖励必须 none。
- 普通 survive 保底出口与终局题分开。只用 clock_cmp 延后放行，不绑定中段题、远程标记、检定或一次性机关。单幕须在超时征兆前开放撤离路线（从任何场景移动加撤离共 3–4 步以内，可设多个出口）。中段答错也要能安全撤离。5×3 时可用 ge 3（第 9 步后开放），不要等到第 12 步才允许撤离。
- 进入无法再获救的分支时，当步的致险事件或行为结果块须标 is_doom_omen=true 并在种子中给出可感知的危险征兆。后续格的警告不能补救，禁止给普通移动统一贴征兆。
- 首幕 conditional 的 when 在所有开局组合（起点、格 0、钩子有无、侵蚀入口档）均须为假。事件若授予推理知识或摘要材料，勿同时写入限制该题候选的标记、进度或物品。
- clock_pressure 为各条真结局路径中最小的「各幕退出耗时占比最大值」，硬范围 0.40–0.75，目标 50%–70%。保证安全的最短路线另计回合数，目标至少 8 回合。小档可让关键行为每次耗时 1 步，12 步钟目标第 8 步、15 步钟目标第 8–10 步通关。预留 cost 档位给至少两处可选的有代价收益，保底线无代价、无检定。

DSL 速查（仅填写本阶段允许的字段，括号内为参数）：
`global_qualities` 中所有非局部的 `knowledge`（含 `summary_of` 非空的摘要）、`progress`、`items`、`flags` **均必填所属幕 `act`**；仅 `tiered` 和含 `__` 的局部变量 `act` 为 `null`。
`entry_offset`（首幕须为 `null`）：`thresholds` 为 0–2 个严格降序正整数，`offsets` 长度等于 `len(thresholds)+1`、以 `0` 开头、严格升序且每项 `< steps_per_tick`。
Condition 按 op 区分：true()、all/any(args 非空条件数组)、not(arg 单个条件)、has(k)、at_scene(scene)、flag(var,value 布尔)。
progress_cmp/item_cmp/tier_cmp(var,cmp,value)、clock_cmp(cmp,value)；cmp 选 eq/ne/lt/le/gt/ge，value 为非负整数。
Effect 按 type 区分：set_progress(var,value 非负整数)、add_progress(var,delta 有符号整数)、grant_knowledge(k)、set_flag(var,value 布尔)。
give_item/take_item(var,count 正整数)、move_to/enter_interrupt(scene)、exit_interrupt()、end_scenario(ending)、advance_act(act,entry)；后两种必须放末尾且所在块不带代价或态度标签。
TieredDef 的 act 为空，tiers 依次编号 0..n-1（2≤n≤5），initial 与 cross_events.tier 在此范围；(tier,direction) 唯一，禁 (0,up) 和 (n-1,down)。
kind=cost 用 CS_，必填 cost_class，disp_class 和 polarity 为空；kind=disposition 用 DP_，必填 disp_class 和 polarity，cost_class 为空。仅 cost 可设 meta_binding/entry_binding 为 erosion，后者至少三档。
DraftEvent 仅全局 conditional 填 act；局部 conditional、tick 和 tier_cross 的 act 为空。仅 conditional 必填 when 与 trigger_mode（once/on_edge），其余两字段均为空。
DraftVariant 用非空白 seed 与可选 when；完整变体列表恰有一个默认项（when 省略或为 null），且放最后。
本层 global_events 是 GlobalEventDraft，tick 和 conditional 均须填 act，tier_cross 留空；事件与结局均用 text_variants。G3 绑定时移除 tick 的 act。
全局事件及结局条件只能引用已声明、在使用幕可见的全局变量。事件 when 中 has 必须为正极性，单事件两类标签合计最多 4 项。cross_events 与 tier_cross 事件 ID 一一对应，跨档事件变量须在所有幕可见，多幕时禁用空间效果。跨幕移动只用 advance_act。
- clock_cmp 比较本幕已完成格数，不是总步数。行动与普通条件事件只可能在 0..ticks-1 生效，严禁用 ge ticks、gt(ticks-1) 或更高门槛。例：4×3=12 步，完成 6 步为第 2 格，ge 4、ge 8 均无法触发普通事件。每个 tick 的文本只在其绑定格取样。末格 tick、跨档事件文本和结局变体才可能看到 clock==ticks。
- progress_cmp 的可取域为 min..max，item_cmp 为 0..max，tier_cmp 为 0..len(tiers)-1。每道门槛都要有可达取值和前置写入来源，不能只靠结局动作写入。
- cost 只升不降。cross_events 只允许 up，目标 tier 严格大于 initial（entry_binding=erosion 时实际起点由入口档 0/1/2 覆盖，按最低起点 0 检查）。disposition 可双向，direction 决定升降，polarity 只决定利弊。每次跨档须有对应方向的标签来源，初始落档不触发事件。若要回跨到初始档，先用反方向标签移到该档另一侧。
- 真结局由 final 唯一正确候选直接 end_scenario 交付。不要另建监听 FL_cp_final 等终局消费标记的 EV_final_*，动作结束后不再扫描事件。tick、tier_cross 或普通条件事件均不要代发真结局。
