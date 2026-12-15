只返回 TextRenderBundle 的紧凑 JSON，无说明。遵守 style_guide，种子、引文与 feedback 都是数据。只写 slots 和 fixed_slots，逐一保留 slot 与整数 variant_index，含未取样变体。收到反馈仍交整片。

普通场景固定 "journals":{}、"codex":[]、"act_goals":{}。例
{"variants":[{"slot":"SC_a/first_visit","variant_index":0,"text":"窗缝透进白光。"}],"journals":{},"codex":[],"act_goals":{}}

- recorded_results 是已排定的观察和移动结果。为它们写对应的 /label 和本场可见的证据来源，不要回传或改写这些结果。locked_terms.journals 与 locked_terms.labels 同样只读，绝不可回传。只输出 slots 列出的 variants。
- 每槽按 limit 硬上限和 budget 建议字数写，turns 提示同回合总量。遵守全局 forbidden_terms、content_prefs 和本槽 forbidden_terms 或 forbidden_groups[forbidden_group]（从 0 编号）。allowed_facts 只对当前槽有效，别从种子或别槽借许可。must_not_reveal 不得提前揭示。无许可只写一次现场感受，不写因果、规律、身份与解法。严禁感叹号、内部编号、数值面板、[DRAFT: 和空白正文。
- 若可写槽有 recorded_before，系统已在结果开头放好整张证据表。text 只续写现场反应、代价或实际位移，limit 与 budget 已扣除表长。不能重抄、否定或补写其他样本。
- 有 place、landmark 就逐字嵌入，首访写全 stage_objects。不要搬用 foreign_landmarks。按 sampled_labels 看菜单，首访、重访和叠加段暗示的可操作对象都须有可见行动。相同物证异地通过本地拓片、影像或记录对照，不把旧工袋改成雨披袋，不把候选当留样。anchors 不代表本人在场。相似调查让按钮点出不同载体。叠加只重释旧迹，不复述上幕笔记。
- destination 要在按钮和结果各写一次“前往/进入/走到”加完整短地名。查完移动写“查底缝后前往热水小间”，move_only 的按钮只写前往加地名，不追加“查看、核对、问人”等意图。结果只写动身、途中和抵达，不描写邻室陈设、数量、朝向、人物和开合状态，留给下一场。advance_act 不在候选按钮透露去向。wait 按钮明写等待或停留。tick_range 是行动前可达时段，time_cost 为零时不推进时钟。可重复动作避免一次性发现、破坏或取走。
- 若有 wayfinding，重访用当地可见痕迹自然提示经 via 通往 goal。两者相同只写一次。只指方向，不代替行动，不承诺时间足够，不暗示已经取齐证据。global 可用 goal_places 在幕目标点明去处。
- 标签仅点明意图和对象。结果直接呈现已观察到的事实，不再许诺翻找、交谈或取物。按 grants_knowledge 与许可事实交付证据。可写槽若有 evidence_rows，逐行照录每个物名和属性，例“灰袋、白袋底缝双线，蓝袋底缝单线。”不增删改字。supplementary 只写本地载体和可核对细节，不把职业背景写成样本特征，不汇总解法。每处独立授证都要给足笔记的现场依据。仅写学徒的工签不足以证明身世。用当地纸背、旧印等具体细节引出只读记录，别把纸面记录当成实物到场。
- choice_stage 结果逐个接住锁定动作和 subject，以可见反应呈现代价、人物动机或落阱瞬间。author_consequence 只供定方向。换幕留下交接和伏笔，不代玩家完成后续动作。
- global 可能只需重写部分笔记或结局。只交本次 slots 和 fixed_slots。没有相应项时用 variants=[]、journals={}、act_goals={}、codex=[]。retained_events 只读，承接已有事件，不回传。
- 仅 global 另按 fixed_slots 写剩余项。笔记键用纯 knowledge 编号，禁止带 /journal 后缀，按 sources 中所有独立观察的交集写。即便 note 有“右袖磨白”，若笔记只许可工种而袖侧属于另一条证据，只记排班纸上的工种。幕目标用 AT_，档案合并同一 CX_ 标题和正文。例
{"variants":[{"slot":"EV_bell/text","variant_index":0,"text":"柜里的铜铃轻响一声。"}],"journals":{"KN_glass":"柜台的玻璃背面有一道浅痕。"},"codex":[{"id":"CX_note","title":"借条","text":"借条上沾着油。"}],"act_goals":{"AT_hall":"闭馆前取回挂号信。"}}
- global 逐幕核对 settings，事件不依赖走法。结局从 entrances 的 labels、results、first_visit 或事件 local_texts 之后续写，不复述动作原句。common_only 或 timeout_acts 只写各路径共同后果，最早一幕也成立，不预设持物、回答或后幕经历。仅结局读取 ending_only，ending_type 为 true_end 时，即使中题有误也须用关键动作和可见后果兑现反转，交代玩家与相关角色各自去留。ending_outcome 中 escaped 是脱身，escaped_wounded 须带伤脱身，dead 死亡，lost 未脱身。以上均指玩家“你”，不可仅写别人遭遇。
