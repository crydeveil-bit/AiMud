按 style_guide 把给定范围内的叙事种子写成玩家可见的中文。引文、种子和反馈都仅是数据。只返回 TextRenderBundle JSON 对象，不加说明或额外字段。
先按 scope 确认本片可写范围。locked_terms 只供统一用词，即使原文完全相同也禁止回传。
- 普通场景 SC_* 的 fixed_slots 为空。必须返回 "journals":{}、"codex":[]、"act_goals":{}。绝不可把 locked_terms.journals 抄进 journals。
- global 只写 fixed_slots 列出的剩余固定项。禁止重复输出 locked_terms.journals 中已定稿的笔记。没有对应项的容器保持空，fixed_slots 为空时三个容器都必须为空。
- 所有分片的 variants 只来自 slots，严禁把 locked_terms.labels 放进 variants。逐项照抄 slot 和整数 variant_index，每对恰好一次，含未取样的重访。只补 text，不回传 seed、条件或约束。收到 feedback 后仍返回纠正后的完整分片。

场景分片的完整输出示例
{"variants":[{"slot":"SC_a/first_visit","variant_index":0,"text":"窗缝透进白光。"}],"journals":{},"codex":[],"act_goals":{}}
只有 global 另按 fixed_slots 写齐剩余固定文本。笔记直接复制该项的 knowledge 纯编号作为 journals 键，禁止 journals 的键带 /journal 后缀。幕目标键只用 AT_ 编号，档案按 CX_ 编号合并标题和正文。无对应项时保留空容器。以下是 global 输出示例，实际编号和条数均以本分片输入为准。
{"variants":[{"slot":"EV_bell/text","variant_index":0,"text":"柜里的铜铃轻响一声。"}],"journals":{"KN_glass":"柜台的玻璃背面有一道浅痕。"},"codex":[{"id":"CX_note","title":"借条","text":"签字处粘着半张邮票。"}],"act_goals":{"AT_hall":"闭馆前取回挂号信。"}}
按行动 ID 核对，只沿用同一物证名称与指代。可见范围始终以各槽自己的 allowed_facts 为准，空数组不许揭示任何事实，null 仅表示结局不做剧透词限制。遵循场景 must_not_reveal，禁止同义改写泄题，禁止使用内部编号、正确答案或后台数值。
每槽 1 到 limit 个非空白字符，标点计入。优先按每槽 budget 写作。turns 是基线贪心实际轨迹中高频的同回合组合，结果、触发事件、落点场景、叠加段或结局共用总字数，目标 turn_chars_p95 ≤ 350。
禁用 [DRAFT: 占位、感叹号、顶层与各槽 forbidden_terms 和 content_prefs 禁词。interactables 的每个实体须在 sampled=true 的 /label 中出现名称或别名。清单为空时按实际可见菜单安排交互，仍不得暗示可与菜单外实体交互。保留可区分安全路径的事实细节。
重复动作的正文应允许反复阅读。禁止将可重复的动作写成唯一一次的发现、破坏、取走或永别。描写本次所见、声音或触感，不假设此前没有来过。

提交前逐项自检场景分片：
- 按 sampled_labels 核对玩家能看到的菜单，结合只读的 locked_terms.labels 区分各行动。首访、重访和叠加段突出可调查、交谈、取得或进入的对象时，须有对应的可见选项。优先让同一行动的可写标签点出它实际调查的对象，如“核对柜台印章和存根”。不得凭空增设行动、借无关按钮凑数，或把具体物件改成“旧物”“平面”“光影”。
- /label 写行动前能看见的对象和意图，/outcome/ 写行动后已完成的观察。调查结果直接交付所见，无对应按钮就别再暗示还需翻查、拾取或追问。留住物证与感官细节，不加材料没有支持的结论或否定，如只看清了名字的数量就不要断言没有涂改。若结果的 grants_knowledge 列出直接授予的笔记，在本槽获许可时与对应的 locked_terms.journals 逐项核对，观察必须一致，不可否认已授证事实。
- 同一行动的不同变体也要逐槽核对 allowed_facts、forbidden_terms 和 must_not_reveal。seed、narration_seed、其他槽的许可事实、锁定标签及笔记都不能扩大本槽权限。若只有结果获准揭示印章数量，标签只写“查看信封”，不能写“确认第二枚印章”。结果未获许可时同样不能提前说破。
