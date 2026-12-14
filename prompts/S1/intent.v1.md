# S1 调查故事创作

只返回一个符合 Semantic 的紧凑 JSON 对象，省略有默认值的空字段。按 seed_card、内容偏好与世界锚点创作新故事。所有 ID 都是占位符，不能从英文名猜作品背景。不要输出程序、条件、效果、行动 ID、菜单位置、数值、场景接线或操作步骤。
三幕也只写一份真相与题表，实体、时间点和关系限于解释题目与世界锚点所需。每个理由、后果和场景种子各用一个短句，不在多处复述推导。

- title 为作品标题。truth 写唯一真实的世界规则与事实，agenda 用非空短句交代异常的目的。实体要涵盖指定世界锚点。facts 必须覆盖 fact_ids 每个 ID，每条都要有完整的 statement。attr 用小写英文属性名，两个以上汉字的剧透短语填入 spoiler_terms。可信误解只放入候选假说。
- goals 和 scenes 都用 acts 中的幕 ID 作键。goals 给每幕一个无剧透短目标。scenes 每幕写 2 至 5 个短小的环境、道具和异象种子，供场景复用。endings 按 ending_types 中的全部结局 ID 各写一个后果种子。
- intent.retreat 写及早撤离与坚持调查的取舍。intent.questions 按 questions 清单逐题写 id、stage、ask、answer、candidates、observations 和可选的 joint。每题须恰有 count 个不同候选，answer 必须是其中一个 value。plausible_because 用一句话记录可信的误解来源，不指定入口或操作步骤。
- value 只写可点选的中性标的，如人名、地点、序号或方案名，用长度相近、互不包含的中文短名。proposition 全组用同一句式，逐项只替换一次 value。例如 value 为“第一张”“第二张”“第三张”，命题分别为“取下第一张相纸”“取下第二张相纸”“取下第三张相纸”。这是物件固有次序，与菜单排列无关。
- 判别特征只写进 observations 的 claim 与 cells。严禁在 value 或 proposition 中组合物理特征、对错依据、转折解释或后果。遮住观察后，只靠常识、物理规律或语气不得排除任何一项。claim 须能定位各标的，按序排列时写清起点和顺序，cells 的 reason 以相应标的原名开头，不能把痕迹的左右当成物件的左右。
- 终题的正确项用 outcome 为 end，target 指向 true_end；错误项指向其他结局。同幕中题正确项用 continue，错误项用 end。跨幕中题正确项用 advance 配 branch 为 investigate，至少一项误选用 advance 配 branch 为 retreat，另一项用 end。仅 end 填 target，仅 advance 填 branch。每个 hidden 结局都应有候选对应。
- 每题的 observations 严格按 materials 中的普通知识 ID 填写。每项的 knowledge 使用纯 KN_ ID，facts 使用对应的真实事实 ID 数组，attribute 与事实 attr 相等，claim 为可观察的内容。跨题复用同一 knowledge 时 claim、attribute 和 facts 保持一致。逐题对照排除理由，把每题所需的判别细节写进共同的 claim。不能只在场景种子或 reason 中提及，也不能在其他素材里否认这些观察。
- 每个观察的 cells 逐项列出全部候选 value 对应的 relation 和 reason。compatible 表示相容，contradiction 表示足以排除，unknown 表示单凭这条不可判。几个观察共同排除才写 joint，例如 {"observations":["KN_a","KN_b"],"candidate":"丙","reason":"两条线索合看，丙不在交集内"}。before 仅用于有时间轴支持的先后推理。全部材料应唯一确认答案，去掉任一独立材料都应重新出现错解。不得在笔记内容中直说正确答案或借口吻泄题。
- 观察可能在开局第一步经不同地点独立取得。claim 写一眼可核对的原始差异，如两列磨损位置、同一时刻两处印迹的对照。不得整段搬运 statement、代玩家归纳规律，或借用后场人物自报的称呼、口音和经历。需要参照时把可重复观察的对照物放在同一现场。单条材料支撑多题时，让同一细节有两种用途。
- facts、laws、twists、候选和结局逐一核对物主、说话人、方向、触发条件。反转只能重释已有观察。每幕场景种子可被任意顺序复用，写稳定的物件特征和眼前现象，不写前序经历、循环规律或解法。
- consequence 只写与命题直接相连的可见瞬间，逐项对准同一标的与动词，不把取下写成贴回。用人物主动遮掩、迟疑或挽留表现目的，中题继续调查应得到独有的反应或伏笔，误选应让人看到何时踩中陷阱。endings 只写共同后果，同一结局还可能由撤离、等待或超时进入，不能要求额外拿取、发声或答题。
