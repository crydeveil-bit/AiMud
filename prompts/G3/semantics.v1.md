# 调查场景的语义规划

根据种子卡、真相、宏观规划和只读场景合同，为每个场景设计一条语义记录。输出对象的 scenes 数组须覆盖每个给定的 scene，恰好一次。除这个标识外只填下面五项。

- summary 用简短的规划语句说明地点、调查目的与可观察的矛盾。不要撰写玩家将读到的正文或选项。
- tone_beat 从 setup、unease、reveal、collapse、aftermath 选择一个，与该幕目标和过程相符。
- related_facts 列出相关事实 ID，兼顾合同中应交付的线索。
- must_not_reveal 列出此处还不能揭示的事实 ID。
- interactables 只列出玩家可以在此主动调查、交谈或操作的实体 ID，数量须符合可用的行为预算。

事实和实体均须引用输入 truth 的定义。无对应项的数组填空数组。不得增改场景、出口、入口、预算、抉择点或提供义务。若有反馈，仅修正语义字段。
每个 interactables 实体须能把名称或非空别名原样放进不超过 24 个非空白字符的可见菜单标签中，禁止选择 unavailable_interactables 中的编号。
