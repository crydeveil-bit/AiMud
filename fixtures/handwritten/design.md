# T-F2 检查点 A：《沉钟镇》设计

> 依据：任务书 `docs/tasks/phase0/T-F2-handwritten.md`；契约 C0 v1.0-rc3；`CLAUDE.md` 第 4 节画风。
> 状态：**检查点 A 已通过 L1 审阅；结构骨架已按状态数实测调整（第 13 节，优先于前文）**（附裁定：`clear` 不授予知识，见 C0 19497ee 的 `E_CP_GATED` 变相门控条款）。本文只定结构与真相，场景正文与成品文本在审阅通过后再写。文中引号内的句子是语气样例，不是定稿。

---

## 0. 种子卡（细化，不替换）

| 轴 | 内容 |
|---|---|
| 外壳 | 民国三十七年（1948）冬，江南水乡沉钟镇。你是县政府民政科的文书，带着本镇**秋季造报的户口副本**来复核：霜降以后，镇上每月报上来的户口数一直在减，却没有一条死亡或迁出登记。 |
| 异常 | 户籍正册每过一夜少一个名字，镇民都说"本来就是这么多人"。子夜钟楼敲完十二下，还会有第十三下。 |
| 信息差 | 镇民的说法一致，物证却对不上：你手里的副本、钟夫梁上的刻痕、药铺的赊账、祠堂后屋的无字牌位。只有**不在册的人**（船户阿根、药铺学徒阿七）记得那些消失的人。 |
| 空间 | 枢纽（石桥）辐射出户房、钟楼、祠堂、药铺、码头；第二幕由阿根撑船进入雾里的下埠，不能回头。 |
| 情绪母题 | 被"记下"才算存在。恐惧不来自死亡，而来自被抹平：最坏的结局里你没有死，只是在复核表上签了"户口无误"。 |
| 禁用套路 | 不出现鬼影、尖叫、血；不写"恐怖""诡异""毛骨悚然"一类词；靠数目对不上、细节多出一份来制造不安。 |

---

## 1. 真相圣经

### 1.1 真相一句话

庚子年大水那夜，镇上士绅以钟楼的**第十三响**为号打开东闸，把水放进下埠，淹死了三十九口不在户籍的船户；户房学徒周慎之（老周）此后四十八年，每年腊月把这三十九人以**"现存"**抄进一本附册，替他们在册上留着位置。今年霜降，老周刚下葬，他孙子、现任户房书办周砚为了应付县里"清查空户"的公文，把这本"全是空户"的附册烧了。从第二天子夜起，沉在下埠河底的旧钟每夜响一声，从正册末行取走一个活人，补进死者的数里。你到镇时，已经响过三十六夜，还差三夜。

### 1.2 实体（`EN_`）

| ID | 名称 | anchors（1–3） |
|---|---|---|
| `EN_you` | 你（县民政科文书） | 外来者；名字只在流寓簿上；带着秋季副本和县印 |
| `EN_town` | 沉钟镇 | 江南水乡；上镇街户在册；告示写着"现有一千二百零七口" |
| `EN_lower_quay` | 下埠 | 镇东低洼的河埠；庚子年后无人居住；常年被雾和水盖着 |
| `EN_drowned` | 下埠三十九口 | 船户，不入户籍；庚子年八月廿三夜淹死；无坟、无碑 |
| `EN_old_bell` | 旧钟（沉钟） | 庚子年敲过第十三响；次年沉入下埠河底；内壁刻着三十九个名字 |
| `EN_new_bell` | 钟楼的钟 | 宣统元年重铸；老魏只敲十二下 |
| `EN_register` | 户籍正册 | 在户房；被取走的名字不留刮痕，户号自动接上 |
| `EN_appendix` | 附册·下埠 | 老周私立；每年腊月重抄，三十九口全写"现存"；霜降夜被烧 |
| `EN_county_copy` | 秋季副本 | 你带来的县存副本；霜降前造报，名字比正册多 |
| `EN_county_order` | 清查空户令 | 县里今秋下发；要求各镇销去"有户无人"的空户 |
| `EN_zhou_shen` | 老周（周慎之） | 庚子年是户房学徒，第十三响是他敲的；今秋去世 |
| `EN_zhou_yan` | 周砚 | 现任户房书办；烧了附册；他的名字是正册末三行的最后一行 |
| `EN_wei` | 老魏 | 钟夫；在册，已经"随众"；每夜在梁上刻一道，自己说不出为什么 |
| `EN_agen` | 阿根 | 船户，不在册；奶奶是庚子年的幸存者；记得每一个消失的人 |
| `EN_aqi` | 阿七 | 药铺学徒，船上捡来的孩子，不在册 |
| `EN_keeper` | 济生堂掌柜 | 在册；给老周送过终；给老魏赊了三十六帖安神药 |
| `EN_sluice` | 东闸 | 下埠上游的老水闸；闸房墙上留着庚子年的记事 |
| `EN_wang_xiaoman` | 王小满 | 王家满月的女儿；正册倒数第一行；第一夜（第三十七响）被取走 |
| `EN_chen_bride` | 陈家新妇 | 秋天嫁进来；正册倒数第二行；第二夜（第三十八响）被取走 |

### 1.3 时间线（`TM_`）

`TM_flood`（光绪二十六年八月廿三子夜）→ `TM_bell_sunk`（光绪二十七年春，旧钟沉入下埠）→ `TM_recast`（宣统元年，重铸新钟）→ `TM_yearly`（此后每年腊月，老周重抄附册）→ `TM_zhou_dies`（民国三十七年秋，老周去世）；`TM_audit`（同年秋，清查空户令到镇）→ `TM_burn`（霜降夜，周砚烧附册）→ `TM_first_strike`（霜降次夜，第一次第十三响）→ `TM_arrival`（第三十七日午后，你到镇）。

`before`：flood < bell_sunk < recast < yearly < zhou_dies < burn；audit < burn；burn < first_strike < arrival。无环。

### 1.4 事实（`FC_`）

| ID | entity / attr / time | 陈述 | spoiler_terms |
|---|---|---|---|
| `FC_sluice_signal` | sluice / opened_on / flood | 庚子那夜，士绅以第十三响为号开东闸，水进了下埠 | `开闸的号`、`以钟为号` |
| `FC_zhou_rang` | zhou_shen / role_in_flood / flood | 那一响是学徒周慎之敲的 | `是他敲的` |
| `FC_drowned_count` | drowned / count / flood | 下埠淹死三十九口 | `三十九口`、`三十九个名字` |
| `FC_drowned_unregistered` | drowned / registered / — | 船户不入户籍正册，死了也没有一条记录 | — |
| `FC_bell_sunk` | old_bell / location / bell_sunk | 旧钟沉在下埠河底 | `旧钟沉`、`沉在下埠` |
| `FC_bell_recast` | new_bell / cast_year / recast | 钟楼的钟是宣统元年重铸的 | — |
| `FC_names_in_bell` | old_bell / inscription / bell_sunk | 旧钟内壁刻着三十九个名字 | `钟里刻着` |
| `FC_appendix_living` | appendix / status_listed / yearly | 老周每年腊月把三十九口以"现存"抄进附册 | `附册`、`抄作现存` |
| `FC_appendix_burned` | appendix / fate / burn | 霜降夜周砚把附册当空户烧了 | `烧了附册` |
| `FC_audit_cause` | county_order / consequence / audit | 烧附册是为了应付县里的清查空户令 | `为了清查空户` |
| `FC_strike_source` | old_bell / strikes / first_strike | 第十三响不是钟楼敲的，是河底那口钟 | `从河底`、`不是这口钟` |
| `FC_strike_count` | town / thirteenth_count / arrival | 到你来时第十三响已响三十六夜 | `三十六道`、`三十六夜` |
| `FC_vanished_count` | register / missing / arrival | 正册比副本少三十六名，每夜少末行一名 | `少了三十六` |
| `FC_only_registered` | register / scope / — | 被取走的只限正册上的人；不在册的人记得 | `不在册的记得` |
| `FC_taken_to_quay` | lower_quay / holds / — | 被取走的人到了下埠，补进死者的数 | `到了下埠` |
| `FC_next_names` | register / last_lines / arrival | 正册末三行依次是王小满、陈家新妇、周砚 | `周砚是最后一行` |
| `FC_settle_condition` | drowned / settles_when / — | 三十九口以现存之名在册，第十三响就无名可取 | —（只在结局与编译期使用） |

数字"三十六""三十九"只在对应知识到手之后的文本里出现，M12a 用 spoiler_terms 把关。

### 1.5 法则（`LW_`）

| ID | statement | cost | exploit_hint |
|---|---|---|---|
| `LW_name_debt` | 不在任何册上的死者，每个子夜借第十三响从正册末行取走一个活人，直到取够自己的数目；被取走的人从册上、从在册者的记忆里一起退去 | 每夜一人 | 让死者在册上"在"：以现存登记，第十三响就无名可取 |
| `LW_outside_remember` | 不在册的人不随之遗忘；外来者在镇上待得越久、越多去数那第十三响，也会慢慢随众 | 失数（代价变量） | 去问册外的人 |
| `LW_settlement` | 取够的那一夜账就平了：在册者的记忆就此定稿，再没人知道少过谁，见证者也一样 | 时钟耗尽即失败 | 赶在第三夜之前 |

### 1.6 反转（`TW_`）

| ID | statement | reinterprets |
|---|---|---|
| `TW_signal` | 第十三响原本是开闸的号令，现在只是那一响还在 | `FC_strike_source`、`FC_sluice_signal` |
| `TW_ghost_households` | 附册里的"空户"不是吃空额的假户，是老周替死人留的位置 | `FC_appendix_living`、`FC_appendix_burned` |
| `TW_your_office` | 这一切由你所在县署的清查空户令开始；你来复核的，正是自己衙门造成的缺口 | `FC_audit_cause` |
| `TW_last_name` | 第三十九个名字是周砚，烧附册的人自己排在最后 | `FC_next_names` |

`agenda`：下埠的死者要在册上有一个位置；他们不在乎是谁让出来的。

---

## 2. 结论 DAG

```
KN_strike_river ─┐
KN_bell_sunk ────┴─> CN_source            ← mid 抉择点
KN_tally ────────┐
KN_drowned ──────┴─> CN_count ─┐
KN_bound ──────────────────────┴─> CN_debt ─┐
KN_appendix ────────────────────────────────┴─> CN_settle   ← final 抉择点
```

| ID | statement | fact_refs | support_sets |
|---|---|---|---|
| `CN_source` | 第十三响来自下埠河底的旧钟 | strike_source, bell_sunk | `[[KN_strike_river, KN_bell_sunk]]` |
| `CN_count` | 第十三响在给下埠的死者计数：已响三十六，死者三十九，还差三夜 | strike_count, vanished_count, drowned_count | `[[KN_tally, KN_drowned]]` |
| `CN_debt` | 死者不在任何册上，所以每夜从正册取一个活人补位 | drowned_unregistered, only_registered | `[[CN_count, KN_bound]]` |
| `CN_settle` | 把三十九口以"现存"登入县册，第十三响就无名可取 | appendix_living, settle_condition | `[[CN_debt, KN_appendix]]` |

- 层级：`CN_settle` 深 3 层，满足"≥2 个结论层级"。
- 每个结论只给一组 support_set：任何备选组里的知识都会变成关键知识、要求 3 条途径，所以刻意不加备选组。
- **关键知识**（按 C0 第 8.9 节写死的定义）：final 展开得 `KN_tally`、`KN_drowned`、`KN_bound`、`KN_appendix`（各需 ≥3 条）；mid 展开得 `KN_strike_river`、`KN_bell_sunk`（各需 ≥2 条，实际给了 3 条）。没有任何 `move_to` 或主线进度行为用 `has` 门控，所以规则 2 不会新增关键知识（`progress_spines` 为空列表）。

---

## 3. 抉择点

### 3.1 `CP_river`（mid，码头 `SC_dock`）

- **情境**：阿根答应撑船之后，问你："往哪里撑？"
- **候选**（统一为：`visible_when = all[flag(FL_cp_river)==false, flag(FL_boat)==true, clock_cmp(ge, 2)]`、`enabled_when = None`、repeatable、无检定、`time_cost = 1`）：

| 候选行为 | value | 正确 | 结果 |
|---|---|---|---|
| `AC_dock__cp_quay` | 下埠的旧河道 | ✓ | `set_flag(FL_cp_river)`，`move_to(SC_oldquay)` |
| `AC_dock__cp_sluice` | 东闸 | | `set_flag`，`move_to(SC_sluice)`；cost 失数 light |
| `AC_dock__cp_bend` | 钟楼底下的河湾 | | `set_flag`，`move_to(SC_sluice)`；cost 失数 mid；结果文本是先在河湾空等了一程，第十三响的余波从下游来，阿根才改道把你放在东闸 |

- **考验的推理**：定位。要同时知道"第十三响从河上来，不是钟楼"（`KN_strike_river`）和"旧钟沉在下埠"（`KN_bell_sunk`）。只知道庚子大水的人会选东闸（出事的地方）；只听出声音在水上的人会选钟楼底下（以为是回声）。
- **改变后续走向**：选对直接落在下埠，离沉钟一步；选错落在东闸，要多走 2 步（`AC_sluice__downstream` 的 `time_cost = 2`），代价更重，但能看到开闸号令的真相（`KN_signal`）。`SC_sluice` 只能经错误候选到达，因此 quay 与 sluice 的 `reach_scenes` 不同，可以满足 `E_CP_MID_NO_EFFECT`。
- **这一步就是第二幕的不可回头点**：候选的 `move_to` 指向第二幕，之后没有任何回到第一幕的转移。
- `clock_cmp(ge, 2)`：第一夜子时以前阿根不肯撑（"得等它响过一回，水才让路"）。这同时撑住了时钟压力的下限，见第 9 节。

### 3.2 `CP_ledger`（final，沉钟 `SC_bellpit`）

- **情境**：清开钟口的淤泥后，内壁刻满了名字。你摊开秋季副本，翻到末页的空白，拿出县印。
- **候选**（统一为：`visible_when = all[flag(FL_cp_ledger)==false, flag(FL_bell_open)==true]`、repeatable、无检定、`time_cost = 1`；全部以 `end_scenario` 结束）：

| 候选行为 | value（选项文字的骨架，长度与语气对称） | 正确 | 结局 |
|---|---|---|---|
| `AC_bellpit__cp_living` | 把钟里的名字逐户写上，注"现存" | ✓ | `ED_true_settled` |
| `AC_bellpit__cp_dead` | 把钟里的名字逐户写上，注"已故" | | `ED_fail_reconciled`（销籍等于再关一次门；剩下几响一口气敲完） |
| `AC_bellpit__cp_vanished` | 把霜降后不见的名字一个个补回去 | | `ED_fail_taken`（补一个，墨迹退一个，最后退到你自己） |
| `AC_bellpit__cp_self` | 在末行写上你自己的名字 | | `ED_fail_taken`（钟收下了你，第十三响照旧） |

- 结局前先 `set_progress(PG_bellpit__answer, n)` 记下所选候选，让结局文本按候选变化（局部 progress，只在终止状态出现，不增加非终止状态）。
- **考验的推理**：债的性质与偿还方式。要知道：响了几次、死了几个（`CN_count`）；被取走的只限在册的人（`KN_bound`）→ 死者缺的是"在册"；老周的做法是把他们抄作**现存**（`KN_appendix`）。三个诱饵各对应一种只推到一半的理解：
  - "已故"：知道要给死者记账，却没看出他们要的是"在"，不是一条死亡登记——这是最体面、也最容易被选中的错。
  - "补回去"：只看到症状，以为恢复名单就好。
  - "写自己"：把它理解成"还差一个人"的配额。
- **候选不受关键知识门控**：门控只用 `FL_bell_open`（由 `AC_bellpit__clear` 设置，该行为本身不需要任何知识）。`clear` **不授予任何知识**（C0 `E_CP_GATED` 变相门控条款：写入候选条件变量的行为不得授予 infer_from 展开后的知识）；它只描写内壁刻满了字，不点出数目。附册的做法要另外读内壁（`AC_bellpit__read`）或在第一幕查到。
- 选项文字里的"现存""已故"不是剧透词（`FC_appendix_living` 的 spoiler_terms 是"附册""抄作现存"），玩家在不知道附册的情况下也能看到这四个选项。

---

## 4. 场景地图

```
                第一幕 AT_town（order 0）
   SC_registry 户房      SC_belltower 钟楼
            \               /
SC_shrine 祠堂 ── SC_bridge 石桥（起点）── SC_pharmacy 药铺
                         |
                    SC_dock 码头 ──(CP_river，不可回头)──┐
                                                       │
     SC_midnight 子夜（打断，由第 2、4 格格事件进入）       │
                                                       ▼
                第二幕 AT_river（order 1）
   SC_sluice 东闸 ──(下行，耗时 2)──> SC_oldquay 下埠旧街 ──> SC_bellpit 沉钟（CP_ledger）
        ▲ 错误候选                      ▲ 正确候选
```

10 个场景（9 normal + 1 interrupt）。枢纽-辐射：每个辐射点只连回石桥，菜单里移动项少，选项密度可控。

### 4.1 各场景与行为

记号：**[恒]** 恒可用；**[展]** 纯展示（time 0）；**[once]** 有效果的 once；`chk` 检定（tag / risk / outcomes）；`→K` 授予知识；`c+` 失数代价；`d±` 戒心态度。未标耗时的均为 `time_cost = 1`。菜单顺序即下表的顺序，同时决定贪心探索型的游览路线（第 10 节）。

**SC_bridge 石桥**（起点；first_visit 是开场：午后班船离岸，下一班要三天后）
| 行为 | 说明 |
|---|---|
| `watch` [恒] | 在桥头看人来往 → `KN_leftovers`（馄饨摊多摆一副碗筷，摊主说不出为什么）。文本按时钟、知识变化 |
| `ask_vendor` | `visible: has(KN_leftovers)`；问摊主那副碗；d+ light；得到的是一套整齐的说辞 |
| `to_registry` / `to_belltower` / `to_dock` / `to_shrine` / `to_pharmacy` | 移动（菜单顺序即此顺序） |
| `sign` | `visible: tier_cmp(CS_lost, ge, 3)`；"在复核表上签字：户口无误" → `ED_fail_reconciled`。选项腐化的诱饵 |
| `notice` [展] | 读桥头告示："现有一千二百零七口"。变体：知道 `KN_tally` 后，你注意到墨色是新的 |

**SC_registry 户房**（周砚）
| 行为 | 说明 |
|---|---|
| `compare` | 拿秋季副本逐页对正册 → `KN_tally`；c+ light。**第一次确定不对劲**：副本上的名字在正册里没有刮痕、没有空行，户号自己接上了；周砚看了一眼："这几户？没听过。" |
| `guestbook` | 翻流寓簿 → `KN_bound`（流寓簿一页没少；只少正册）。周砚顺口讲规矩："册上写现存，人就算在；写了亡故就销户。" |
| `lastpage` | 看正册最后一页 → `KN_next_name`。文本按时钟：末行依次是王小满、陈家新妇、周砚 |
| `ashes` [once] | chk finesse/low/[s,f]；扒火盆里的纸灰；s → `KN_appendix`（残页：附册·下埠……现存……，数目烧掉了） |
| `press_zhou` [once] | chk persuasion/mid/[s,f,p]；`enabled: tier_cmp(DP_wary, lt, 2)`；s → `KN_appendix` + `KN_audit`；p → `KN_audit`；全部 d+ |
| `copy_help` | 帮周砚誊一页册子；d− light |
| `county_order` [展] | 翻自己带来的公文。知道 `KN_audit` 后变体改写 |
| `back` [恒] | 回石桥 |

**SC_belltower 钟楼**（老魏）
| 行为 | 说明 |
|---|---|
| `beam` | 看梁上的刻痕 → `KN_tally`（三十六道，每夜一道，打霜降起；老魏："手痒，记个数"） |
| `ask_ringer` | 问老魏子夜敲几下 → `KN_strike_river`（"十二下。我敲十二下。那一下不是这口钟。"）；`enabled: DP_wary lt 2` |
| `inscription` | chk perception/low/[s,f]；擦开钟上的铭文 → `KN_bell_sunk`（宣统元年重铸；旧钟庚子后沉了） |
| `ring` [once] | 自己拉一下钟绳 → `KN_strike_river`（音色和那第十三下不同）；c+ mid，d+ mid |
| `drink` | 陪老魏喝两口；d− mid |
| `back` [恒] | |

**SC_shrine 祠堂**
| 行为 | 说明 |
|---|---|
| `stele` [展] | 读庚子水碑："赖东闸之力，上镇无一伤亡。"知道 `KN_drowned` 后变体：碑上没写下埠 |
| `backroom` [once] | chk stealth/low/[s,f,p]；推开后屋 → s/p: `KN_drowned`（三十九块无字牌位，每块底下刻一条小船）；p/f: d+ |
| `accounts` | 翻祠堂公账 → `KN_bell_sunk` + `KN_signal`（"庚子八月廿三，钟夫加敲一响，赏钱二百"；"次年春，雇船沉旧钟于下埠"） |
| `elder` | chk persuasion/mid/[s,f]；问守祠的周四爷 → 只得到一致的说辞（"下埠从来没住过人"）；s: d−，f: d+ |
| `incense` | 给牌位上香；d− light |
| `back` [恒] | |

**SC_pharmacy 济生堂**
| 行为 | 说明 |
|---|---|
| `ledger` | 翻赊账 → `KN_tally`（老魏三十六帖安神药，一夜一帖，从霜降起）；d+ light |
| `apprentice` | 和阿七说话 → `KN_bound`（"王家的满月酒怎么不摆了？"——全镇只有他问） |
| `keeper` | chk persuasion/low/[s,f]；`enabled: DP_wary lt 2`；问老周临终的事 → s: `KN_appendix`（"他每年腊月来借灯油，说要把'现存'的抄一遍。临走还念叨今年没抄。"） |
| `grind` | 帮着碾药；d− light |
| `back` [恒] | |

**SC_dock 码头**（阿根）
| 行为 | 说明 |
|---|---|
| `waterline` | 看石阶上的水痕 → `KN_strike_river`（每夜退一指，新痕都在子夜之后；镇上人说河一向这么低） |
| `agen_flood` | chk persuasion/low/[s,f]；问阿根庚子年 → s: `KN_drowned` + `KN_bell_sunk`（奶奶数过，三十九口；"老钟是我爷爷撑船沉下去的"） |
| `agen_vanished` | 问他认不认得不见的人 → `KN_bound`（他一个个叫得出名字："你们册上的人，我们记得。"） |
| `hire` | `visible: flag(FL_boat)==false`；chk persuasion/mid/[s,f]；s → `FL_boat` |
| `say_number` | `visible: flag(FL_boat)==false`；`enabled: has(KN_drowned)`；对阿根说出那个数 → `FL_boat`（确定性，"知识即钥匙"） |
| `cp_quay` / `cp_sluice` / `cp_bend` | `CP_river` 候选，见第 3.1 节（声明顺序打乱，正确项不放第一） |
| `leave` | `visible: clock_cmp(ge, 5)`；搭末班船回县城 → `ED_survive_boat` |
| `back` [恒] | |

**SC_midnight 子夜**（interrupt；`act = AT_town`，只作预算归属；第 2、4 格格事件 `enter_interrupt` 进入）
| 行为 | 说明 |
|---|---|
| `count` | 数钟声 → `KN_strike_river`（第十三下从低处来，从河上）；c+ mid；`exit_interrupt` |
| `window` | chk perception/mid/[s,f]；推窗 → s: `KN_next_name`（户房的灯亮着，周砚守着册子看末行一点点淡下去）；`exit_interrupt` |
| `cover` [恒] | 捂住耳朵等它过去；`exit_interrupt` |

文本按 `clock_cmp` 区分第一夜和第二夜（first_visit / revisit 天然对应两夜）。

**SC_sluice 东闸**（第二幕；只经 `CP_river` 的错误候选到达）
| 行为 | 说明 |
|---|---|
| `gearhouse` | 读闸房墙上的记事 → `KN_drowned`（"下埠船户三十九口，未报"） |
| `agen_gate` | 问阿根这道闸 → `KN_signal`（"奶奶说钟敲到十三，闸就开了"） |
| `wheel` | chk physique/mid/[s,f]；扳那只绞盘；s → `KN_signal`；全部 c+ mid |
| `downstream` [恒] | 沿旧河床走到下埠，`time_cost = 2` → `move_to(SC_oldquay)` |
| `shore` | `visible: clock_cmp(ge, 5)`；拉着船绳回岸赶班船 → `ED_survive_boat` |

**SC_oldquay 下埠旧街**（第二幕）
| 行为 | 说明 |
|---|---|
| `doors` | 数街两边的门 → `KN_drowned`（三十九扇，门牌都在，没有一块写着户主） |
| `house` | 进门牌最小的那间 → `KN_where`（王小满的银锁挂在门后，绳子是新的） |
| `call` [once] | chk will/high/[s,f]；喊一声王小满 → s: `KN_where`；全部 c+ heavy |
| `to_bellpit` [恒] | 往水声低的地方走 → `move_to(SC_bellpit)` |
| `shore` | `visible: clock_cmp(ge, 5)` → `ED_survive_boat` |

**SC_bellpit 沉钟**（第二幕；`CP_ledger` 所在）
| 行为 | 说明 |
|---|---|
| `clear` [once] | 清开钟口的淤泥 → `set_flag(FL_bell_open)`；c+ heavy；不授予知识，只写内壁刻满了字 |
| `read` | `visible: flag(FL_bell_open)==true`；借灯读内壁 → `KN_appendix`（名字底下一行小字："光绪二十七年起，岁岁腊月，现存。慎之。"） |
| `cp_living` / `cp_dead` / `cp_vanished` / `cp_self` | `CP_ledger` 候选，见第 3.2 节 |
| `wait` [恒] | 守着钟 |
| `shore` | `visible: clock_cmp(ge, 5)` → `ED_survive_boat` |

**说明**：所有行为 ID 都是 `AC_<场景slug>__<上表名>`，例如 `AC_dock__say_number`。

---

## 5. 时钟

`time = {ticks: 6, steps_per_tick: 4}`，`total_steps = 24`。一格约半天：三天三夜。

| 格 | 步数 | 事件 | 内容 | 征兆 |
|---|---|---|---|---|
| 1 | 4 | `EV_tick_dusk1` | 第一日黄昏：各家关门前在门口数人，数完说"齐了" | |
| 2 | 8 | `EV_tick_night1` | 第一夜子时：钟楼开始敲 → `enter_interrupt(SC_midnight)`（第三十七响） | |
| 3 | 12 | `EV_tick_day2` | 第二日：王家门口晾的小衣裳收了，没人记得收给谁。变体：知道 `KN_next_name` 时直写"王小满不在了" | |
| 4 | 16 | `EV_tick_night2` | 第二夜子时 → `enter_interrupt(SC_midnight)`（第三十八响） | |
| 5 | 20 | `EV_tick_dusk3` | 第三日黄昏：末班船靠岸；下埠的水退到屋脊；你在本子上写下一千二百零七，又划掉 | ✓ |
| 6 | 24 | `EV_tick_night3` | 第三夜子时：第三十九响 → `end_scenario(ED_fail_reconciled)` | ✓ |

- 最后一格绑定 `fail` 结局；倒数两格各有征兆事件：满足 `E_CLOCK_END_UNBOUND`、`E_TIMEOUT_OMEN_MISSING`。
- 打断只由格事件触发，而打断场景里每个行为都在第 4 步 `exit_interrupt`，所以不会发生嵌套打断（`F_NESTED_INTERRUPT`）。跨档事件不进打断，避免和格事件在同一步撞上。
- 第 2、4 格的打断在第二幕同样发生，`exit_interrupt` 回到第二幕的场景，不触发 `F_ACT_BACKWARD`。

**条件事件**
| ID | 类型 | when | 内容 |
|---|---|---|---|
| `EV_countdown` | once，全局 | `all[has(KN_tally), has(KN_drowned)]` | "你在副本背面写下两个数，一个在上，一个在下。"不给效果，留给玩家自己做减法 |
| `EV_registry__last_line` | once，局部 | `all[at_scene(SC_registry), has(KN_next_name), clock_cmp(ge, 4)]` | 周砚把正册合上之前，你看见末行是他自己的名字（揭开 `TW_last_name`） |

---

## 6. 结局

| ID | type | 触发 | 内容要点（文本变体） |
|---|---|---|---|
| `ED_true_settled` | true_end | `AC_bellpit__cp_living` | 你按户写下三十九个名字，每行注"现存"，盖骑缝印。那一夜钟楼敲了十二下就停了。第二天镇上说"本来就是这么多人"——这次多了三十九个谁也不认得的名字。消失的人没有回来。变体：按时钟写还剩几个人在册上（第二夜前：陈家新妇和周砚；之后：只剩周砚）；知道 `KN_audit` 时多一句你回县里怎么写报告；知道 `KN_signal` 时写到东闸 |
| `ED_survive_boat` | survive | `AC_dock__leave` 及第二幕三个 `shore` | 你搭末班船离开。报告写"户口数有出入，原因待查"。几年后县里的新地图上找不到沉钟镇的名字。变体：从第二幕离开时你回头看见下埠的屋脊 |
| `ED_fail_reconciled` | fail | 时钟耗尽；`cp_dead`；石桥的 `sign` | 第三十九响后，你数到十二。你在复核表上签了"户口无误"。变体：`cp_dead` 时是钟在你眼前一口气敲完；`sign` 时没有钟声 |
| `ED_fail_taken` | fail | `cp_vanished`、`cp_self` | 副本末页你的名字墨迹未干，然后淡下去。镇上的人说，县里从来没有派人来过 |

满足 `E_STRUCTURE`：至少 1 个 true_end、1 个 survive、1 个 fail；任务书要求的"2 个失败结局，其中 1 个是时钟耗尽"也满足。**不设隐藏结局**（任务书写的是"可选"；为控制状态数和行为预算，本版不做）。

**保底生还**：从起点到码头，一直等到第 5 格以后（`leave` 的条件是 `clock_cmp(ge, 5)`），再搭末班船，全程无检定、无代价。路上的两次打断都可以用确定性的 `cover` 退出。所以 s0 ∈ `safe_win`。把班船限制在第三天傍晚，既有叙事理由（三日一班），也防止探索型策略在码头随手把"离开"试掉。

---

## 7. 代价与态度

**`CS_lost` 失数**（cost，4 档，initial 0）：`0 清楚 / 1 恍惚 / 2 失数 / 3 随众`
| 跨档 | 事件 | 叙事 | 机制 |
|---|---|---|---|
| (1, up) | `EV_lost_1` | 你发现自己在笔记本上写的是镇上的数目 | — |
| (2, up) | `EV_lost_2` | 回想昨夜的钟声，你记得的是十二下，翻了笔记才知道是十三 | 开启选项腐化：若干 label 变体（例如 `compare` 变成"再对一遍——其实也对得上"）、石桥叠加段落 |
| (3, up) | `EV_lost_3` | 复核表已经用你的笔迹填好，只差签名 | 石桥出现诱饵 `sign` |

失数只升不降（C0 没有降低代价的效果原语），所以只有 3 个跨档。来源：`compare`（light）、`ring`（mid）、`count`（mid）、`cp_sluice`（light）、`cp_bend`（mid）、`wheel`（mid）、`call`（heavy）、`clear`（heavy）。

**`DP_wary` 镇民戒心**（disposition，3 档，initial 0）：`0 客气 / 1 提防 / 2 闭门`
| 跨档 | 事件 | 叙事 | 机制 |
|---|---|---|---|
| (1, up) | `EV_wary_1` | 街上的人对你笑得很齐 | — |
| (2, up) | `EV_wary_2` | 镇公所和药铺对你落了门闩 | `press_zhou`、`ask_ringer`、`keeper` 的 `enabled_when` 变为不可选（灰色） |
| (0, down) | `EV_wary_0d` | 有人往你手里塞了一只烤山芋，没说话 | — |
| (1, down) | `EV_wary_1d` | 药铺的侧门又开了 | 解除灰色 |

来源：升是 `ask_vendor`、`press_zhou`、`ring`、`backroom`、`elder`（f）、`ledger`；降是 `copy_help`、`drink`、`incense`、`grind`、`elder`（s）。阿根和阿七不在册，戒心不影响他们。

**跨幕**：两个变量都是全局变量，跨幕延续，列进 `AT_town.interface_vars`（另含 `FL_boat`、`FL_cp_river` 与全部全局知识）。第二幕不再产生戒心变化（下埠没有镇民），只有失数继续累积。闭门只让一些途径变灰，不封死任何非失败结局，所以不会造成结构型注定。

---

## 8. 关键知识与独立途径

`indep(p, q) ⇔ src 不同 ∧ (scene 不同 ∨ gates 不相交)`。下表每条知识的途径**两两场景不同**，所以两两独立，不依赖 gates 的分析。`DP_wary` 的门控是 `tier_cmp`，不计入 gates。

| 知识 | 层级 | 阈值 | 途径（来源 / 场景 / 门控） |
|---|---|---|---|
| `KN_tally` | final | 3 | ① `AC_registry__compare` / registry / ∅　② `AC_belltower__beam` / belltower / ∅　③ `AC_pharmacy__ledger` / pharmacy / ∅ |
| `KN_drowned` | final | 3 | ① `AC_dock__agen_flood` / dock / ∅　② `AC_shrine__backroom` / shrine / ∅　③ `AC_oldquay__doors` / oldquay / ∅　④ `AC_sluice__gearhouse` / sluice / ∅ |
| `KN_bound` | final | 3 | ① `AC_registry__guestbook` / registry / ∅　② `AC_pharmacy__apprentice` / pharmacy / ∅　③ `AC_dock__agen_vanished` / dock / ∅ |
| `KN_appendix` | final | 3 | ① `AC_registry__ashes` / registry / ∅　② `AC_registry__press_zhou` / registry / ∅（与①同场景，gates 都为空，也独立）　③ `AC_pharmacy__keeper` / pharmacy / ∅　④ `AC_bellpit__read` / bellpit / {`FL_bell_open`} |
| `KN_strike_river` | mid | 2 | ① `AC_midnight__count` / midnight / ∅　② `AC_belltower__ask_ringer` / belltower / ∅　③ `AC_dock__waterline` / dock / ∅　（④ `AC_belltower__ring`） |
| `KN_bell_sunk` | mid | 2 | ① `AC_belltower__inscription` / belltower / ∅　② `AC_shrine__accounts` / shrine / ∅　③ `AC_dock__agen_flood` / dock / ∅ |

**有效性**：每条途径都存在"此前尚未持有该知识"的可达转移，因为每条知识至少有一条途径在第一幕开局就可选，且没有先后依赖。只有第二幕的途径需要先过 `CP_river`；`AC_sluice__gearhouse` 需要走错误候选——仍然可达。
**有检定或 once 的途径**都有无检定、可重复的兄弟途径兜底，所以 `luck_dependency` 不依赖这些检定。

**非关键知识**（文本变体、反转、信息节奏用）：`KN_leftovers`（bridge）、`KN_next_name`（registry、midnight）、`KN_signal`（shrine、sluice ×2）、`KN_audit`（registry）、`KN_where`（oldquay ×2）。

**利用知识状态的文本变体 / 叠加段落**（"知道之后再看，同一个地方变了"，至少 3 处，实际 6 处）：
1. `OV_bridge__bowls`（`has(KN_where)`）：馄饨摊那副多出来的碗。
2. `OV_belltower__gap`（`all[has(KN_tally), has(KN_drowned)]`）：梁上最后一道刻痕后面，还空着三道的位置。
3. `OV_registry__brazier`（`has(KN_appendix)`）：火盆，现在知道烧的是什么。
4. `OV_dock__fog`（`has(KN_bell_sunk)`）：下埠方向的雾，底下有东西。
5. `AC_shrine__stele` 的结果变体（`has(KN_drowned)`）：碑上缺了下埠。
6. `SC_registry` 的 revisit 变体（`has(KN_audit)`）：周砚的桌上压着县里那份公文。
另有：时钟叠加段落（黄昏、子夜之后）、失数 ≥2 的腐化段落与 label 变体。重要场景（石桥、户房、钟楼、码头、下埠、沉钟）的 first_visit 和 revisit 都分开写。

---

## 9. 玩家体验弧线

1. **开场（石桥，第 0 步）**：午后班船靠岸，船夫说下一班要三天后。桥头告示写着"现有一千二百零七口"，你的副本上是一千二百四十三。数目不对还不算什么——镇子小，造报出错常有。
2. **第一次不对劲（第一日）**：多数玩家会先去户房。副本上的名字在正册里查不到，可是没有刮痕、没有空行，户号一个挨一个接得严丝合缝。周砚看了一眼你的副本："这几户？没听过。"语气里没有一点戒备。回到桥头，馄饨摊多摆的那副碗筷，现在有了意思。
3. **物证互相咬合（第一日下午）**：钟楼梁上三十六道刻痕，药铺三十六帖安神药，副本少了三十六个名字——三处来源各自给出同一个数。只有阿七问王家的满月酒怎么不摆了，只有阿根叫得出那些名字。黄昏，每家关门前都在门口数一遍人，数完说"齐了"。
4. **第一夜（第 8 步，打断）**：钟楼敲完十二下，停了一拍，第十三下从低处、从河上来。数下去要付失数；捂耳朵什么也得不到。
5. **第二日**：王小满不在了，没人记得收起那件小衣裳。三十九和三十六放在一起，玩家会自己做减法：还差三夜。这时可以找阿根撑船——**mid 抉择点：往哪里撑**。船一离岸，镇子退进雾里，就回不去了（不可回头点）。
6. **第二幕**：下埠的水退到了门槛，三十九扇门，门牌都在，没有一块写着户主。王小满的银锁挂在门后。沉钟半埋在泥里，清开淤泥，内壁刻满名字。如果走错去了东闸，会先看到开闸号令的真相，也多付两步和一档失数。
7. **final 抉择点**：在副本末页写什么。要把"只取在册的人""数目""老周年年抄作现存"三件事放在一起，才会选"现存"而不是更体面的"已故"。
8. **时钟压力**：第三日黄昏的末班船是最后的退路（生还）；第三夜第三十九响之后，你会在复核表上签字，并且觉得这样没错。

---

## 10. 可校验性设计要点

| 检查 | 设计上的保证 |
|---|---|
| 保底可达 | 码头等到第 5 格后 `leave`，全程确定性（第 6 节） |
| 真结局可达 | 码头 `hire`/`say_number` → 第 2 格后 `cp_quay` → `to_bellpit` → `clear` → `cp_living` |
| 时钟终点必是失败、最后两格各有征兆 | 第 5 节 |
| 注定受控 | 结构型注定只出现在终局候选（目标即终止状态，`maxturns = 0`）与诱饵 `sign`（终止状态）；其余失败都是超时型。第二幕每个 normal 场景都有 `shore` 和恒可用行为，进入第二幕本身不构成注定 |
| 抉择点不被关键知识门控 | 候选只用 consume_flag、`FL_boat`/`FL_bell_open` 与 `clock_cmp`；`FL_boat` 可经不需要知识的 `hire` 取得，`FL_bell_open` 由不需要知识的 `clear` 设置 |
| mid 真正改变走向 | quay 与 sluice/bend 的可达场景集合不同（`SC_sluice` 只经错误候选可达） |
| 无软锁 / 嵌套打断 / 幕回退 | 每个 normal 场景有恒可用行为；打断只由格事件进入；第二幕没有回到第一幕的 `move_to` |
| 知识极性 | 负极性 `has` 只用于纯展示行为的 `visible_when` 和文本 |
| `E_EVENT_AT_INIT` | 两个条件事件都要求持有知识，开局不成立 |
| 死代码 | `SC_sluice` 经错误候选可达；`sign` 需要第一幕失数到 3 档，合作 oracle 下可由 `compare`+`ring`+`count` 等达到；`leave`/`shore` 需第 5 格后到达对应场景 |
| 选项密度 | 枢纽 6–7 项；辐射点 4–6 项；码头最多 8 项（拿到船后 + 末班船）；子夜 3 项 |
| 贪心 / 知情型的游览顺序 | 石桥菜单把户房、钟楼、码头排在前面：探索型先拿到 `KN_tally`、`KN_bound`、`KN_appendix`，再拿到 `KN_strike_river`、`KN_bell_sunk`（mid 可推出），然后去码头。码头的 `leave` 第 5 格后才出现，不会被"未试过优先"规则早早选中 |

**时钟压力估算**：最短真结局路径（合作 oracle）= 去码头 1 + `hire` 1 + 等到第 8 步 + 子夜打断里 `cover` 1 + `cp_quay` 1 + `to_bellpit` 1 + `clear` 1 + `cp_living` 1 → 13 步，`13 / 24 ≈ 0.54`，落在 [0.40, 0.75] 内。假如去掉 `clock_cmp(ge, 2)`，最短路径只有 6 步（0.25），不达标，所以这个门槛是必需的。

**知情型粗估**（参考数值层）：石桥 `watch` → 户房 4–5 步（含一次 once 检定）→ 回桥（第 8 步左右碰上第一夜打断，`count` 拿到 `KN_strike_river`）→ 钟楼 `beam`/`inscription` → mid 可推出 → 码头 `agen_flood`、`hire` → `cp_quay`（约第 16 步，第二夜打断）→ 下埠 `doors` → 沉钟 `clear` → `read` → `cp_living`，约 20–21 步，余量约 3 步。检定失败的重试会吃掉余量，这是 `informed_true_rate` 的主要风险（第 12 节）。

---

## 11. 规模估算（对照 `SMALL_SCALE`）

| 维度 | 估算 | 上限 / 区间 | 备注 |
|---|---|---|---|
| 场景 | 10（9 normal + 1 interrupt） | 8–12 | |
| 行为 | 65 | 60–100 | bridge 9、registry 8、belltower 6、shrine 6、pharmacy 5、dock 10、midnight 3、sluice 5、oldquay 5、bellpit 8；写场景时增减 ±3（下限 60 有余量） |
| 纯展示行为 | 3（`notice`、`county_order`、`stele`） | 占比 ≤ 0.10 | ≈ 0.05 |
| 有效果的 once 行为 | 6（`ashes`、`press_zhou`、`ring`、`backroom`、`call`、`clear`） | ≤ 12 | 抉择点候选一律 repeatable（靠 consume_flag 消失），不占名额 |
| 不可逆 flag | 4（`FL_cp_river`、`FL_cp_ledger`、`FL_boat`、`FL_bell_open`） | ≤ 8 | 不设可逆 flag |
| 知识（含局部） | 11 全局 + 0 局部 | ≤ 25 | 刻意压低，见第 12 节第 1 条 |
| cost / disposition | 2（`CS_lost` 4 档，`DP_wary` 3 档） | ≤ 2 | 跨档事件 3 + 4 = 7 |
| progress | 1（`PG_bellpit__answer`，只在终止前写入） | — | `progress_spines = []` |
| item | 0 | — | 秋季副本和县印只作为叙事道具，不建模 |
| ticks / total_steps | 6 / 24 | 4–6 / ≤ 30 | |
| 事件 | 6 格 + 7 跨档 + 2 条件 = 15 | — | |
| 结局 | 4（true 1、survive 1、fail 2） | — | |
| 抉择点 | 2（mid 3 候选，final 4 候选） | ≥ 2 | |

---

## 12. 最可能过不了校验的地方（按风险排序）

1. **`E_STATE_BUDGET`（1,000,000）**——最大的未知数。逻辑状态 ≈ 场景 10 × 步数 25 × 知识子集 × 档位组合 12 × once/flag 位。11 个知识位、多数行为可以任意顺序执行，知识子集与步数、场景的乘积可能逼近甚至超过一百万。已采取的压缩：知识只有 11 位；一个行为常同时授予两条知识；有效果的 once 只有 6 个；没有物品和可逆 flag；第二幕不产生戒心变化。**建议**：T-M1 可用时，先用 `successors` 写个计数脚本对 `scenario.json` 实测（只读 M1 接口，不碰 `src/`）。超了的调节杠杆依次是：缩减带 cost/disp tag 的结果（档位乘数 ×12 是最大头）→ 合并 `KN_leftovers`/`KN_where` 这类非关键知识 → 再考虑 `steps_per_tick` 从 4 降到 3。
2. **`info_drought_p90 ≤ 5`**：探索型在第一幕把知识拿完以后，若 mid 候选还没解锁（第 2 格前或没拿到船），会出现长段无新知识的回合；第二幕有 `KN_where`、`KN_signal` 补位，但走对路线的局里第二幕新知识少。需要 M3 实测后调菜单顺序或补一两条非关键知识。
3. **`informed_true_rate ≥ 0.5` 与 `knowledge_gap ≥ 0.4`**：知情型约 20–21 步完成，余量约 3 步。户房的 once 检定、`hire` 的 mid 检定失败都会吃掉余量。贪心型真结局率约为（按时到达 × 1/4），差值应该够，但取决于知情型能不能稳定在 24 步内打完。杠杆：把 `hire` 降为 low，或把 `steps_per_tick` 提到 5（total 30，仍在上限内，但会增加状态数，和第 1 条冲突）。
4. **TEXT 门禁 `E_SPOILER_TERM`**：数字"三十六""三十九"贯穿全剧，任何在未持有对应知识的状态下可见的文本（格事件、叠加段落、选项文字、结局变体）都不能出现。格事件 `EV_tick_day2`、`EV_tick_dusk3` 的默认变体要特别小心。
5. **`E_CP_ASYMMETRIC`**：final 四个候选里两个以"钟里的名字"开头，两个不是。写定稿时要统一句式和字数。
6. **`E_DEAD_ACTION`（`sign`）**：要在第一幕把失数升到第 3 档，需要三次成功升档。合作 oracle 下可达，但如果校验器的可达性受状态剪枝影响，会是第一个报死的行为。
7. ~~契约疑问：`clear` 的变相门控~~ → L1 已裁定属于变相门控，`clear` 改为不授予知识（C0 19497ee）。`FL_boat` 的写入者 `hire`、`say_number` 都不授予 mid 的关键知识，同样合规。

---

## 13. 结构骨架与状态数实测（检查点 B，优先于前文）

骨架：`build.py` → `scenario.json`（文本为"【占位】"一句话，`narration_seed` 为真实要点），`Scenario.model_validate_json` 通过。计数：`tools/count_states.py`，只调用 `initial_state` / `menu` / `successors` / `logical_key`，按步分层 BFS，以 `logical_key` 去重。在 F1 上复现了 41,158。

### 13.1 实测过程

| 版本 | 改动（累积或单独，见说明） | 状态数 | 知识掩码 | used 掩码 |
|---|---|---|---|---|
| A 原设计 | — | **>3,000,000**（第 13 步时到 3M 封顶，每步约 ×1.6） | 1,738 | 53 |
| B | A − 5 个可重复降戒心行为 | >2M（第 13 步封顶） | 1,563 | 46 |
| BC | B − 5 个非关键知识 | >2M（第 21 步封顶） | 64 | 64 |
| BCD | BC − 大部分 cost tag | >2M（第 23 步封顶） | 64 | 64 |
| BCDE | BCD − 大部分 disposition tag | 1,686,513 | 64 | 64 |
| F | BCDE + 第一幕 4 个 once 改 repeatable | 202,467 | 64 | 4 |
| G | F + 恢复 `KN_signal`、`KN_where` | 567,081 | 256 | 4 |
| H | G + 恢复 `KN_audit` | 1,115,602 | 512 | 4 |
| I | F + 恢复全部 5 个非关键知识 | >3M | 2,048 | 4 |
| **G1（采用）** | 只做"去 3 个非关键知识 + 4 个 once 改 repeatable"，**其余全部保留原设计** | **728,004** | 256 | 4 |
| G2 | G1 − 降戒心行为 | 728,004（与 G1 相同） | | |
| G3 | G2 − 大部分 cost tag | 571,120 | | |

结论：
- **两个主要来源**：知识位（每多一位，状态约 ×1.4–2）；以及第一幕 once 行为的 used 位——到第二幕已没有意义，却和知识掩码相乘（6 个 once 位让状态 ×8）。
- **L1 怀疑的两项实测影响很小**：可重复的降戒心行为（G1 = G2），以及可重复的知识行为在已持有后仍可选。原因是档位组合本来就会铺满 12 种；而状态的增长主要来自"同一组合跨步数持续存在"，有没有多一条空耗分支差别不大。
- 所以保留了降戒心行为（行为数维持 65）和全部 cost / disposition tag。

### 13.2 采用的调整（相对前文）

1. **删除 3 个非关键知识**：`KN_leftovers`、`KN_next_name`、`KN_audit`。对应内容改为纯文本：
   - `watch`（馄饨摊的碗）、`lastpage`（末三行是谁，按 `clock_cmp` 变体）、`AC_midnight__window`（看见周砚守着末行）不再授予知识。
   - `press_zhou` 的 success 只授予 `KN_appendix`；"清查空户"的反转写进它的结果文本，partial 只有态度变化。
   - `ask_vendor` 改为一开始就可见。
   - 原本以这些知识为条件的文本变体改用关键知识或 `clock_cmp`。结局中"你回县里怎么写报告"的变体改以 `has(KN_appendix)` 为条件。
2. **第一幕 4 个 once 改为 repeatable**：`ashes`、`press_zhou`、`ring`、`backroom`。叙事上可以再扒一遍纸灰、再追问一次、再拉一次钟、再闯一次后屋；每次都照付代价与戒心。有效果的 once 只剩 `call`、`clear` 两个。
3. **删除局部事件 `EV_registry__last_line`**：它的 fired 位使状态从 72.8 万升到 90.5 万。"末行是周砚"改由 `lastpage` 结果文本与户房重访文本按 `clock_cmp(ge, 4)` 变体表达。
4. **`PG_bellpit__answer` 改名为全局 `PG_answer`**：结局文本要引用它，而局部变量不能被结局引用（`E_LOCAL_SCOPE`）。
5. `EV_countdown` 保留：它的 fired 位与"同时持有两条知识"完全同步，不增加状态。

### 13.3 采用版本的实测（`tools/count_states.last.json`）

| 项 | 值 |
|---|---|
| 可达状态 | **728,004**（预算 1,000,000，余量约 27%） |
| 其中终止状态 | 345,917（47%） |
| 转移 | 2,749,438 |
| 故障 | 0 |
| 耗时 | 66 s（约 1.1 万状态/秒，单进程） |
| 按场景 | `SC_bellpit` 391,079（54%）；`SC_oldquay` 98,274；其余每个 2.6–3.7 万 |
| 知识掩码 / 档位组合 / flag 组合 / used 掩码 | 256 / 12 / 4 / 4 |
| 各结局终止状态数 | fail_reconciled 95,777；fail_taken 108,520；survive 87,360；true 54,260 |

### 13.4 修订后的规模

行为 65（纯展示 3）；有效果的 once 2；不可逆 flag 4；知识 8（关键 6 + `KN_signal`、`KN_where`）；cost / disposition 2；事件 6 格 + 7 跨档 + 1 条件 = 14；场景 10；ticks 6 / 24 步。

### 13.5 对设计的影响与后续风险

- **体验**：失去的是三处"知道之后文本会变"的知识条件，以及"once 的一次性"压迫感，改为"可以重试、但每次都付代价"。推理链、两个抉择点、路线、结局都没变。第 8 节要求的知识变体仍有 4 处以上，靠关键知识满足。
- **信息干旱风险上升**：知识只有 8 条，贪心探索型的 NEW 行为变少，`info_drought_p90 ≤ 5` 更紧。要等 M3 实测。
- **余量只有约 27%**：再加任何一条知识或一个和知识不同步的 once / fired 位，大概率超预算。写成品文本本身不增加状态（变体与叠加段落不进状态），但写作中不能再加 once 条件事件。
- **给 L1 的观察**：终止状态占 47%，`SC_bellpit` 占 54%。沉钟处的"守着钟"让第二幕所有组合逐步持续，终局候选又把每个组合各复制出 4 个终止状态。若 M2 将来按"同一结局 + 同一步"合并终止状态（这会影响 `TextUsage` 中结局文本的 `min_knowledge`，属契约层面），状态数可接近减半。本剧本不依赖这一点。

---

## 14. 成品文本阶段（检查点 C）

- 文本放在 `texts.py`，由 `build.py` 的 `apply_texts()` 按文本位替换占位文本，结构代码一行未动。写完后重测：`count_states.py` 仍为 **728,004**，转移数仍为 2,749,438，证明结构未变。
- 新增 5 个只含文本的叠加段落（`OV_bridge__lastboat`、`OV_bridge__lost`、`OV_registry__lost`、`OV_oldquay__where`、`OV_bellpit__lost`），条件只引用现有变量。`OV_bridge__bowls` 的条件由 `has(KN_where)` 改为 `has(KN_bound)`：`KN_where` 只能在第二幕取得，原条件下这段在石桥永远不会出现。
- **防剧透写法**：凡授予知识 K 的可重复行为，结果文本都拆成两档：`[has(K) → 重复时的文本, default → 首次文本]`。原因是 C0 §11.4 的 min_knowledge 公式（步前交集 ∪ 新增交集）在"有时已持有、有时新得"的情况下两边都会丢掉 K。同时授予两条知识的结果（`agen_flood`、`accounts`）按持有组合拆成 3–4 档。
- 自查工具 `tools/text_check.py`（按 §11.4 计算适用状态与 min_knowledge 的近似 M12a）：剧透 0、额外数字词违规 0、死变体 0、占位 0。

---

## 15. 定稿与自玩修订（2026-12-12）

- 定稿：`build.py` 增加 `write_frozen()`，用 `aimud.contracts.freeze.freeze` 生成 `scenario.frozen.json`（provenance 写明手写、各提示词版本为空、`created_at` 固定），并用 `load_frozen` 回读核对哈希。
- 自玩：`tools/selfplay.py` 以同种子预演出菜单编号，再喂给 M11 CLI。三局 transcript 在 `playthroughs/`（真结局 seed 7、生还 seed 11、失败 seed 23）。
- 通读后只改文本：
  - **第 14 节的"首次 / 已持有"拆分有一个盲点**。`has(K)` 档原本写成"重复"口吻，但 K 常从别的途径先得到。改为：这类选项不再按知识分档，只留失数腐化变体；`has(K)` 档的结果文本改写为"首次做、但已知道"也成立的写法。
  - 子夜首访不再假设玩家在睡觉；`EV_lost_2` 去掉"昨夜"；`OV_oldquay__where` 改写。
- 改后状态数仍为 728,004；校验器、一键检查、文本自查全部通过。
