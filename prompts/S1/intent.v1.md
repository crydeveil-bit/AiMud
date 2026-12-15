# S1 调查故事创作

只交一个符合所给 schema 的紧凑 JSON，省略可选空字段。按 seed_card、内容偏好与世界锚点创作。ID 是地址，别从英文猜情节。不写程序、条件、效果、行动 ID、菜单位置或场景接线。直接定稿，无需输出自检或备选方案。

## 推理与证据

按 questions 的 id、stage、count 逐题给 ask、answer、candidates 和 observations。每个 value 是长度相近、互不包含的中性标的，优先颜色、材质或人名等非序数词，尽量避免用“一号/二号/三号”作标识。全组 proposition 用同一动词紧接 value，仅替换物名，不加空格。answer 必须是其中一个 value。遮住笔记，不能靠常识、物理规律、数字偏好或语气排除任何一项。plausible_because 简述可信误解。

按 observation_format 只用一种格式。每题严格覆盖 materials 的普通 KN_，不增列 summary_of。开局就可能取得观察，物证与对照可在每个现场通过留样、拓印或记录复核，不借后场人物、其他题、题干或背景规则。笔记不代玩家作结论。

- table 模式每个观察就是一个完整物证表。例，若 KN_holes 绑定 FC_holes，只交
{"knowledge":"KN_holes","entity":"EN_bags","attr":"holes","spoiler_terms":["左孔起毛"],"sample":"左孔起毛","cells":{"灰袋":"左孔起毛","蓝袋":"左孔起毛","白袋":"右孔起毛"}}
  sample 是筛选基准，即要匹配的正向样本属性，cells 键是全部候选原名，值是同一维度的互斥外观，均用 2–6 个汉字。相同属性逐字相同，不用同义改写。只留等于 sample 的候选，例如本行留下灰袋、蓝袋；另一行留灰袋、白袋，交集唯一。不能拿“末行缺签”等槽位状态代替待找的“守灯连签”。程序生成对照、事实、属性值、关系和理由，不另写 claim、criterion、reason 或 FC_holes；不在 truth.facts 重交绑定事实。两行连样本合计需能写入 60 字摘要。
- full 模式按 schema 填完整观察，knowledge、facts、attribute 绑定本条许可事实与 attr。独立判别行用 criterion 写正向现场样本，claim 与 fact.statement 均以该样本独立成句，写全物名和 detail；cells 逐项列 relation 和以物名紧接 detail 起首的 reason。compatible 相容，contradiction 排除，unknown 不判。共用同一观察的 claim、criterion 和事实须一致，给各题提供足够差异。确需联立才写 joint，before 需要真实时间轴支持。

每套证明单凭本题笔记就能唯一定位，删去任一独立材料都应重新出现错解。按 material_acts 安排获取时机，过渡幕不造题。不要在题外汇总解法。

## 真相与后果

title 为短标题，若用店名、馆名等专名须与实体正名一致。truth.entities 覆盖世界锚点。truth.facts 只填 fact_ids 列出的每个 ID，statement 完整，attr 为小写英文，spoiler_terms 每项至少两字且不在不同事实重复声明。观察中的 entity 必须引用已定义实体。背景事实不得旁泄样本属性，写修片工的职业时别提前写出用来选片的袖侧。agenda 交代异常的目的，twists 有可核实铺垫和真结局兑现。背景不得单独点出后题唯一人选并交代所求身份。twists 只写相对 reinterprets 新增的因果与代价，不重复前提。每处只用一句，时间轴和关系只写必要项。

终题各项 outcome=end，真解 target 指向 true_end。中题同幕真解 continue，跨幕真解 advance 配 branch=investigate；跨幕至少一项误选 advance 配 branch=retreat，另一项 end。其余误选 end 指向非真结局。仅 end 填 target，仅 advance 填 branch。覆盖每个 hidden 结局。分支 retreat 仍向下一幕推进，不能写退回上一幕。独立的 retreat 字段写所有安全撤离入口共有的代价，误选仍可能补救，中题选对与可选道具都不能是脱身必要条件。consequence 只写该动作、标的直接引发的瞬间，用人物行动表现动机或落阱因果。

## 空间

goals 按 acts 给无剧透短目标。scenes 逐幕严格按 rooms 等长同序写“短地名｜独有地标｜一行布景”。地名 2–6 字、地标 2–8 字，全剧各自唯一且互不包含。每处用不同空间用途和瞬间，禁止搬运主物、NPC 或预设前序经历。null 为普通房，题号格摆出全部候选及后果所需器具。时钟进度不固定。

endings 逐一覆盖 ending_types，按 ending_outcomes 写共同后果。escaped 脱身，escaped_wounded 带伤脱身，dead 死亡，lost 未脱身。后果的主语是玩家“你”，与其他角色分开交代。真结局即使中题全错仍须成立，写出兑现反转的关键动作和人物去留。核对 timeouts 和多入口，不能预设某个地点、动作、持物或后幕经历。
