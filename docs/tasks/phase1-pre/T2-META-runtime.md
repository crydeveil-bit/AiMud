# 任务书：T2-META 元层系统、单文件世界存档与运行时 2.0

- **目标**：实现契约 2.0 第 8–9 节的完整元层闭环（`src/aimud/meta/`：单文件 `world.json` 原子存储与崩溃恢复、确定性 `settle`、创角/训练/治疗/兑换/换装、升级禁令与目录兼容、主神空间与有限节点元剧情状态机），并升级 `src/aimud/runtime/` 为只读 `PlayPackage`、单存档线重放、常驻命令与本地 JSONL 日志（含 `aimud.tools.playstats`）。
- **范围（只允许改动）**：
  - `src/aimud/meta/**`（新建）
  - `src/aimud/runtime/**`
  - `src/aimud/tools/**`（新建 `playstats.py`）
  - `tests/meta/**`（新建）、`tests/runtime/**`
- **输入 / 输出契约**：
  - `docs/design/C0-v2-meta-and-acts.md` 第 8、9、14、15 节（第 6–9 条）
  - `docs/design/L1-meta-layer-and-product.md` 第 2–5、9–12 节
  - `docs/design/C0-v2-acceptance-backlog.md` 条目 **B2、E1、E3**
- **依赖**：T2-C0、T2-M1、T2-M13。
- **禁区**：
  - 不得修改 `src/aimud/contracts/**`、`src/aimud/interpreter/**`、`src/aimud/oracle/**`。
  - 元剧情状态机不得复用 M1（`L1-meta-layer-and-product.md` §12.2 明确要求单独实现有限节点菜单状态机）。
  - 正式运行入口只接受 `PlayPackage`，禁止静默回退加载含真相的裸剧本。

## 1. 核心规格清单

### 1.1 确定性结算 `settle` 与主神空间操作（C0-v2 §8.4–8.5；验收 B2）
- `settle(world, run_save, package, catalog, config, *, abandon, settled_at, heir) -> (World, SettlementSummary)`：
  - 自行从 `run_save` 重放全部动作得终态与 `numeric_state`；`run_id` 已在 `history` 时幂等返回 `(world, 原记录)`；校验角色锁 `active_run == run_id`、开局快照一致、包与版本锁一致；`abandon=True` 仅在未到终局时允许。
  - 严格按 §8.4 第 1–7 步执行：
    1. 确定下场（放弃为 `lost/none`，无结局 ID）；
    2. 本局消耗（被动不扣；消耗型按 `v + r - [r==1 and consume_on_use and hook_spent]`，归零同时移出 `inventory` 与 `carry`）；
    3. 收益（`survive` 与安全 `hidden` 扣终局回合 `knowledge_granted` 算 `Q` 与 `k`；调 `score` 算积分并封顶 `10^9`；首通登记；经验按 `xp_key` 去重与 `XP_CAP_PER_RUN` 封顶且超限/满级不登记；带出按 `export_bank + 结局 items` 与稀有度限制、`relic` 按 `(scenario_id, reward_key, CI)` 去重；档案仅 `true_end` 解锁并保存首获展示快照；主线按 `scenario_id` 去重；休整资格判断）；
    4. 遗失（`dead/lost` 时从仍在携带的非遗物用 `Random(stable_hash(run_id, "loss")).choice(L)` 移出 1 件）；
    5. 侵蚀（相对开局新增档位 + `OUTCOME_EROSION`；休整仅在实际减免 ≥ 1 点时使用并登记 `rest_claimed`；`erosion_delta` 记截断后实际差值）；
    6. 高压退场（`hardcore and erosion >= E_MAX` → 旧角色 `retired`，按 `heir` 建继承人，转 40% 净积分与全部 `relic` 实例且不留双份引用，非遗物注销）；
    7. 清锁、追加 `history`、返回新 `World`。
- 纯函数操作（全部校验不通过时整份 `World` 不变，验收 B2）：创角（含等值配点背景预设）、训练（清余量，满级拒绝）、治疗（逐点 `min(HEAL_CAP, HEAL_BASE + HEAL_STEP * erosion)`，0 侵蚀拒绝）、兑换（有标价单件入仓不自动携带，不回售）、整理携带、缺失局档时由玩家确认仅凭 World 按放弃结清（§8.2 L1-b）。

### 1.2 单文件世界存储、写入顺序与版本升级（C0-v2 §8.2、§8.6；验收 E1）
- `world.json` 每次写入采用“同目录临时文件 → flush + fsync → `os.replace`”原子替换。
- 写入顺序写死：开局先写 `RunSave` 再提交带 `active_run` 的 `World`；结算先提交带 `history` 的 `World` 再删 `RunSave`；启动恢复正确处理：① 孤立局档（无指向且不在 `history`）自动删除；② 已在 `history` 的局档只读并删除；③ 终局已写入局档但未结算时重放到终局正常结算；④ `active_run` 存在但缺局档时保留锁并进入只读诊断（允许确认按放弃结清）。
- 升级禁令：存在任一 `active_run` 非空的角色时，升级规则/目录/执行器/发行包一律拒绝并报 `E_ACTIVE_RUN_UPGRADE`。目录切换时逐包核对旧 ID 语义与各钩子 `witness(h)` 是否不变（§8.6）。

### 1.3 单存档线重放、运行时 2.0 与本地日志（C0-v2 §8.3、§9、§14；验收 E1、E3）
- 正式加载入口只接受 `PlayPackage`（`load_play_package`），开发/测试裸剧本入口明确隔离。
- 每回合自动原子覆写唯一局存档（无早期回合分叉）；检查点存 `SHA256(logical_key_bytes(idx, s))` 与显示字段/次数/修正/随机流摘要。
- 读档严格校验版本锁（不符报 `E_VERSION_LOCK`，只读诊断禁止继续或放弃），然后从 `profile_at_entry` 重推 `ActorProfile`/`EntryContext`/`reserved`/`hook_instance` 并用 `oracle_seed` 逐回合重放，核对菜单合法、trace、检查点与终态（不符报 `E_REPLAY_DIVERGED`），重放不重复写日志、不发奖。
- 常驻命令：`笔记本`（按首次授予顺序读 `seen_knowledge` + `journal`）、`状态`（档位叙事描述，无数字）、`携带`、`回顾`（实际经过的场景边 + 最近 3 回合 `render_turn` + `Act.goal_text`）、`存档`、`读档`、`放弃`（二次确认）、`帮助`、`退出`；修正生效在结果文本后显示克制角标（如 `[护符生效，余 0 次]`）。
- 本地 JSONL 日志（验收 E3）与 `aimud.tools.playstats` 统计汇总（重放不追加，明确暂停/退出/读档计时边界）。
- 主神空间菜单 + 独立有限节点元剧情状态机（无时钟、无检定、复用文本选择与存档）。

## 2. 验收标准
1. **§15(6) `settle` 全覆盖单测**：§8.4 每一步与收益表每一行、首通/重复、零贡献安全 hidden、终局回合赠线索（同块/事件两种）vs 前一回合、放弃、死亡不丢遗物、带出稀有度与 relic 去重、被动携带、钩子只扣一次、经验上限与超限不登记、`xp_key` 稳定不重领、主线去重、休整仅实际减免消耗、高压退场传承（遗物单份转移）、幂等返回。
2. **§15(7–8) / 验收 E1 崩溃恢复与重放**：在开局两步间、每步写入、结算两步间、放弃、退场、库发布各注入中断并验证恢复；每个存档点读档重放到下一次检定与终局，与不中断连续运行完全一致；版本锁错配报 `E_VERSION_LOCK`、篡改答案/检查点报 `E_REPLAY_DIVERGED`。
3. **验收 B2 / E3**：全部非法操作（余额不足、满级训练、锁定角色换装、有进行中副本升级等）拒绝且 `World` 不变；JSONL 日志格式与 `playstats` 汇总通过；至少两个不同副本跑通主神空间完整循环。
4. `uv run pytest tests/contracts tests/interpreter tests/oracle tests/meta tests/runtime`、`ruff check`、`ruff format --check`、`mypy --strict src/aimud/meta src/aimud/runtime src/aimud/tools` 全部通过。

## 3. 交付物
代码 + 单元测试 + 简短说明。
