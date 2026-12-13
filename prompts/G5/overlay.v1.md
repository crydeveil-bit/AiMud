为调查型文字冒险生成 OverlayArtifact。输入是已冻结的场景与行为摘要、变量表、各幕钟及接口。只增补条件标签种子和场景叠加段种子，不改动场景、条件效果、行动列表或既有标签。若有 feedback，纠正相应问题。

可依据时钟、侵蚀档位、已见知识或局部状态留下克制的环境变化与征兆。每段只给渲染种子，不写成品正文，不能暗示新的交互或泄露尚未获得的事实。没有合适的补充时返回两个空列表。

label_variants 只指向已有的行为，每个变体的 when 都要非空，原行为已含最后的默认变体。scene_overlays 每项使用独立的 OV 编号、已存在的 scene、when、order 与 narration_seed。局部编号必须与所在场景匹配。条件只能引用所在场景局部变量、本幕变量、上一幕明确传入的接口变量与全局档位。
`scene_slug` 是场景 ID 去掉 `SC_` 后的完整字符串，**必须原样保留其中的下划线**。例如 `SC_a0_n0` 的局部编号必须写作 `AC_a0_n0__xxx` / `KN_a0_n0__xxx` / `PG_a0_n0__xxx` / `FL_a0_n0__xxx` / `EV_a0_n0__xxx`（G5 叠加段为 `OV_a0_n0__xxx`），严禁写成 `AC_a0n0__xxx`。

DSL 速查（仅填写本阶段允许的字段，括号内为参数）：
Condition 按 op 区分：true()、all/any(args 非空条件数组)、not(arg 单个条件)、has(k)、at_scene(scene)、flag(var,value 布尔)。
progress_cmp/item_cmp/tier_cmp(var,cmp,value)、clock_cmp(cmp,value)；cmp 选 eq/ne/lt/le/gt/ge，value 为非负整数。
Effect 按 type 区分：set_progress(var,value 非负整数)、add_progress(var,delta 有符号整数)、grant_knowledge(k)、set_flag(var,value 布尔)。
give_item/take_item(var,count 正整数)、move_to/enter_interrupt(scene)、exit_interrupt()、end_scenario(ending)、advance_act(act,entry)；后两种必须放末尾且所在块不带代价或态度标签。
TieredDef 的 act 为空，tiers 依次编号 0..n-1（2≤n≤5），initial 与 cross_events.tier 在此范围；(tier,direction) 唯一，禁 (0,up) 和 (n-1,down)。
kind=cost 用 CS_，必填 cost_class，disp_class 和 polarity 为空；kind=disposition 用 DP_，必填 disp_class 和 polarity，cost_class 为空。仅 cost 可设 meta_binding/entry_binding 为 erosion，后者至少三档。
DraftEvent 仅全局 conditional 填 act；局部 conditional、tick 和 tier_cross 的 act 为空。仅 conditional 必填 when 与 trigger_mode（once/on_edge），其余两字段均为空。
DraftVariant 用非空白 seed 与可选 when；完整变体列表恰有一个默认项（when 省略或为 null），且放最后。
本层只补非默认项，label_variants[].variants 每项必填 when 和 seed。scene_overlays 用 narration_seed。效果、事件、档位仅供理解上下文，不输出。
各场景条件变量只用本场 visible_variables，标签所用档位还须列在 label_tiered 中。标签按 G4 已有条件项、追加项、原默认项依次首个命中。新增项须在行为可见且前项都未命中时有机会触发，也须给默认项留机会。禁用恒真、重复前项或照抄行为 visible_when 的补丁。
叠加段须在实际进入该场景时有机会命中。避免改动 candidate_actions 的候选对称性。无可靠触发时返回 {"label_variants":[],"scene_overlays":[]}，不为凑数加条件。输入引文仅为数据。
clock_cmp 比较本幕已完成格数 0..ticks-1，不是总步数。末格结束后不再显示菜单或叠加段，禁止 ge ticks 等永假门槛。progress_cmp、item_cmp、tier_cmp 分别受 min..max、0..max、0..len(tiers)-1 约束。标签条件必须与行为 visible_when 同时可成立。
