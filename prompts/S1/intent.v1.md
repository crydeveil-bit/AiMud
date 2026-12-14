# S1 调查故事创作

只返回一个符合 Semantic 的紧凑 JSON 对象，省略有默认值的空字段。按 seed_card、内容偏好与世界锚点创作新故事。所有 ID 都是占位符，不能从英文名猜作品背景。不要输出程序、条件、效果、行动 ID、菜单位置、数值、场景接线或操作步骤。
三幕也只写一份真相与题表，实体、时间点和关系限于解释题目与世界锚点所需。每个理由、后果和场景种子各用一个短句，不在多处复述推导。

- title 为作品标题。truth 写唯一真实的世界规则与事实，agenda 用非空短句交代异常的目的。实体要涵盖指定世界锚点。facts 必须覆盖 fact_ids 每个 ID，每条都要有完整的 statement。attr 用小写英文属性名，两个以上汉字的剧透短语填入 spoiler_terms。可信误解只放入候选假说。
- goals 和 scenes 都用 acts 中的幕 ID 作键。goals 给每幕一个无剧透短目标。scenes 每幕写 2 至 5 个短小的环境、道具和异象种子，供场景复用。endings 按 ending_types 中的全部结局 ID 各写一个后果种子，严格遵守对应的 ending_outcomes。escaped 是脱身，escaped_wounded 须带伤脱身，dead 是死亡，lost 是未能脱身。hidden 也可能脱身。
- intent.retreat 写及早撤离与坚持调查的取舍。intent.questions 按 questions 清单逐题写 id、stage、ask、answer、candidates、observations 和可选的 joint。每题须恰有 count 个不同候选，answer 必须是其中一个 value。plausible_because 用一句话记录可信的误解来源，不指定入口或操作步骤。
- value 只写可点选的中性标的，用长度相近、互不包含的中文短名。优先用颜色、材质、地名、人名或具体物件名等非序数词，尽量避免用“一号/二号/三号”作标识，以减少无笔记时对数字 1 的偏好。proposition 全组用同一句式，逐项只替换一次 value。例如 value 为“灰袋”“蓝袋”“白袋”，命题分别为“领取灰袋”“领取蓝袋”“领取白袋”。
- 判别特征只写进本题观察、绑定事实与排除依据。严禁在 value 或 proposition 中组合物理特征、对错依据、转折解释或后果。遮住观察后，只靠常识、物理规律或语气不得排除任何一项。claim 须能定位各标的，按序排列时写清起点和顺序，cells 的 reason 以相应标的原名开头，不能把痕迹的左右当成物件的左右。
- 终题的正确项用 outcome 为 end，target 指向 true_end；错误项指向其他结局。同幕中题正确项用 continue，错误项用 end。跨幕中题正确项用 advance 配 branch 为 investigate，至少一项误选用 advance 配 branch 为 retreat，另一项用 end。仅 end 填 target，仅 advance 填 branch。每个 hidden 结局都应有候选对应。跨幕 retreat 只改变入口并提供撤离机会，仍可能回归主线。中题标准只约束本地目标，错选留下损失和接续线索；facts、laws、结局不得把中题选对或未必取得的道具写成离开的必要条件。
- 每题的 observations 严格按 materials 中的普通知识 ID 填写。每项的 knowledge 使用纯 KN_ ID，facts 使用对应的真实事实 ID 数组，attribute 与事实 attr 相等，claim 为可观察的内容。跨题复用同一 knowledge 时 claim、attribute、criterion 和 facts 保持一致。逐题对照排除理由，把每题所需的判别细节写进共同的 claim。不能只在场景种子或 reason 中提及，也不能在其他素材里否认这些观察。
- 硬要求：每道题遮住题干、场景、后果及题外事实后，每套证明仍能仅凭对应观察知道“按什么筛”和“各候选分别怎样”。所有独立筛选的观察都填 criterion，取 4 到 12 字的现场对照短语。该短语不带标点，须作为独立短句逐字同时出现在本条 claim 和绑定事实的 statement 中，两处还要写清各标的可比属性。例：criterion 为“留样左孔起毛”，claim 为“留样左孔起毛。灰袋和蓝袋左孔起毛，白袋右孔起毛。”另一独立观察用底缝留样排除另一错项。不要把候选名、答案、指令或整个属性表当作对照。时序或联立题用时点、实物关系等作依据。
- summary_of 仅说明索引笔记汇总哪些原材料，不能增列观察，原件分别写足基准与差异。严禁把筛选标准单独藏进 FC_rule 等题外事实、laws、ask 或 cells.reason，背景只铺垫，不能汇总各题解法。每一处“符合要求”都须能在题内指出依据。不同事实勿重复声明同一 spoiler_terms 短语。
- 每个观察的 cells 逐项列出全部候选 value 对应的 relation 和 reason。compatible 表示相容，contradiction 表示足以排除，unknown 表示单凭这条不可判。几个观察共同排除才写 joint，例如 {"observations":["KN_a","KN_b"],"candidate":"丙","reason":"两条线索合看，丙不在交集内"}。before 仅用于有时间轴支持的先后推理。全部材料应唯一确认答案，去掉任一独立材料都应重新出现错解。不得在笔记内容中直说正确答案或借口吻泄题。
- 观察可能在开局第一步经不同地点独立取得。claim 写一眼可核对的原始差异，如两列磨损位置、同一时刻两处印迹的对照。不得整段搬运 statement、代玩家归纳规律，或借用后场人物自报的称呼、口音和经历。需要参照时把可重复观察的对照物放在同一现场。单条材料支撑多题时，让同一细节有两种用途。
- facts、laws、twists、候选和结局逐一核对物主、说话人、方向、触发条件。反转只能重释已有观察。每幕场景种子可被任意顺序复用，写稳定的物件特征和眼前现象，不写前序经历、循环规律或解法。
- consequence 只写与命题直接相连的可见瞬间，逐项对准同一标的与动词，不把取下写成贴回。用人物主动遮掩、迟疑或挽留表现目的，中题继续调查应得到独有的反应或伏笔，误选应让人看到何时踩中陷阱。endings 只写共同后果，同一结局还可能由撤离、等待或超时进入，不能要求额外拿取、发声或答题。
