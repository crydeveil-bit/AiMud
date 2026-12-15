# 《换名环廊》结算承诺与实物领取验收报告

基线 `origin/main@8419042`，分支 `codex/v4-settlement-commitments`。按 [L1 裁定书](L1-RULING-V4-SETTLEMENT-AND-ENTITLEMENTS.md) 实现。全程离线。未修改冻结归档、夹具、M1、M2、M3、盲测统计、设计文档或依赖。

**重新签发后，16 步全证但中题全错的路线从 160 分降至 80 分，不占首通。** 只把代码更新到新分支，再加载归档原有的 `play.json`，仍按原规则得 160 分。测试明确区分两种输入。旧包没有中题答案，不能追溯判分。

## 一、从发行包重放到真实结算

使用 [原始冻结稿](v2-live-medium-s1-v4-frozen/frozen.json) 在临时目录签发新包，重新加载后走 M1、重放与正式 `settle`。独立用 D2、seed 1、三幕 v2 离线编译，再从 M2 实图搜索三条见证。两组的奖励结果一致。

| 真实轨迹 | 归档重签步数 | 新编译步数 | 首局积分 | 首通、主线、档案 |
| --- | ---: | ---: | ---: | --- |
| 一档，全证且全部正确 | 16 | 16 | 160 | 均有 |
| 二档，全证且两道中题均错，终题正确 | 16 | 16 | 80 | 均无 |
| 三档，零知识仍到达真结局 | 15 | 16 | 0 | 均无 |

- **证明时点**以实际候选提交前的重放状态为准。递归展开结论，组内合取、组间析取并去掉真超集。按 §3.8 对所需摘要同时核验摘要及其原件。只有摘要、提交当步新授、下一幕补发、未提交终题或终题误选却误达真结局都不能获奖。保留真实经历和扣费。
- **互斥证明**在末幕两个互斥入口各配置一份专属原件。任取一组均获足证资格。实际获得 7/8 关键原件时，原公式算出 146 分，一档得 146，二档得 73。二刷二档按 15 整除 2 得 7 分。
- **积分与首通分开**。连续补救、补救、完美、补救实得 80、8、160、8 分。二档和撤离领过正积分后，按作品与稳定奖励键衰减。结局换 ID 后复测仍分别为 8 分和 2 分。原有经验、休整和遗物条件沿用，三档不发任何收益。
- **结局图鉴**从历史派生。二档、安全撤离、隐藏负伤会登记。三档、旧档“猜中脱身”和放弃不解锁。当前包的记录优先，同版优先显示完美通关。仅重显当前包中单一版本的已达结局正文，避免把未经历的条件分支展示出来。

## 二、实物防刷

下表每行从新世界开局。首局持两次钥匙，实际扣一次且已在局内拿到纸。第二局重载世界，走普通入口取纸并完美通关。

| 首局结局 | 两局积分 | 两局各新增复写纸 | 首通登记时机 |
| --- | --- | --- | --- |
| 一档真结局 | 160 → 16 | 1 → 0 | 首局 |
| 二档真结局 | 80 → 160 | 1 → 0 | 第二局 |
| 隐藏负伤 `ED_portrait` | 0 → 160 | 1 → 0 | 第二局 |
| 安全撤离 `ED_safe` | 20 → 160 | 1 → 0 | 第二局 |
| 失败 `ED_white` 或三档硬蒙 | 0 → 160 | 0 → 1 | 第二局 |

- 正式中档的普通带出槽按角色、作品、物品槽去重。堆叠也只领一件。不同角色、作品或槽互不占用。换结局或耗尽已领物品不重置名额。安全撤离仍只允许 common，隐藏生还保留原品类限制，遗物沿用世界级登记。
- 已验证零知识存活带纸、死亡和失踪禁领、同局幂等、世界提交前后中断恢复和阻止从主神空间直接清账。旧世界没有领取记录时按空集处理，不追溯扣减已发物品。旧中档也执行新实物和非真结局规则。small 与技术夹具保持旧行为。

## 三、契约变化与信任边界

| 提交 | 增量 |
| --- | --- |
| `5711fb1` | 可选 `PlayPackage.settlement`、PlayPackage 快照、共享的最小证明展开、签发和验证 |
| `f6af635` | 可选 `World.exports_claimed`、回执 `clear_tier` 与非首通正积分的 `reward_key`、World 快照、商定的结算与图鉴、存档事务和 CLI |
| `634f4f0` | 中档编排器自动签发、编译与质量探针接线、新生成三幕的三档回放测试和操作说明 |

新字段为空时省略，保持旧包、旧世界的规范字节和存档摘要。无改动的 `RunSave` 继续锁定原包。正式中档签发用包外 32 字节随机密钥，以剥离承诺与外层摘要的规范包摘要派生每包密钥。逐题按序号将候选归属、正确项和每组知识分域计算 HMAC-SHA256。整份承诺另作认证，最终包摘要覆盖承诺。原发行包 129,953 字节，重签后 131,495 字节。

- 新字段仅公开版本、题目阶段、分组规模和摘要。没有答案、行动 ID、知识 ID 或证明组明文。普通菜单仍需要保留全部可执行行动。仅持有发行包及公开摘要不能直接枚举三个候选比对承诺。掌握本机密钥、完整冻结源或能控制运行进程的人不在此保密范围内。
- 变更答案、证明、题目数量、包体、来源或移植另一包承诺，即使重新计算公开哈希也无法通过强校验。世界打开、升级和实际结算均核验带承诺包。密钥不匹配时不降级。八个本机独立进程并发首次签发得到同一包摘要。
- **首次安装的边界**。允许导入历史包时，删掉承诺并重算公开摘要的文件可能与真正旧包逐字节相同。接收新包请加 `--require-settlement`，要求全部输入包通过认证。已登记的在用包受世界清单和局档摘要锁定，同作品升级及有结算历史的下架重发拒绝撤掉承诺。

## 四、L1 复验

在仓库根目录运行，下面的命令不请求模型。

```sh
uv run pytest -q tests/contracts/test_settlement_seal.py tests/meta/test_export_slots.py tests/runtime/test_settlement_matrix.py
uv run pytest -q tests/orchestrator/test_v2.py -k full_runtime
uv run python bench/compiler_v2_medium.py --stress
uv run python bench/compiler_v2_quality.py docs/reports/live-compile-2026-12-14/v2-live-medium-s1-v4-frozen
```

若需在 Windows 宿主手动试玩带承诺的《换名环廊》，可用下面的 PowerShell 在独立临时目录重签。程序默认从用户目录 `.aimud/settlement.key` 读取密钥。首次签发会创建该文件，可预先设置 `AIMUD_SETTLEMENT_KEY_FILE` 指定独立保密路径。密钥请单独备份，不要加入 Git 或分发归档。重签后使用新世界，进行中的旧局保留原包。

```powershell
$work = Join-Path $env:TEMP ("aimud-v4-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $work | Out-Null
$source = "docs/reports/live-compile-2026-12-14/v2-live-medium-s1-v4-frozen/frozen.json"
$play = Join-Path $work "play.json"
$world = Join-Path $work "world"
@'
from pathlib import Path
import sys
from aimud.contracts.freeze import load_frozen
from aimud.contracts.play import project_for_play
from aimud.meta.keys import local_key
frozen = load_frozen(Path(sys.argv[1]).read_text("utf-8"))
package = project_for_play(frozen, settlement_key=local_key(create=True))
Path(sys.argv[2]).write_bytes(package.model_dump_json().encode())
'@ | uv run python - $source $play
uv run python -m aimud.runtime hub $play --catalog fixtures/catalog/v1.frozen.json --world $world --require-settlement
```

直接调用 Python 时，`project_for_play(frozen)` 可复原旧投影。新中档传入 `settlement_key`。给 `load_play_package`、`Store` 或 `settle` 显式传密钥表示要求强校验。无密钥的解析只检查公开完整性，不能代替认证。正式运行不读取冻结源。

## 五、本地验收

- macOS，Python 3.12.15。未在原生 Windows 上运行。编译与回归全程零付费模型调用。
- `uv run pytest` 全仓 3,078 项通过，用时 748.58 秒。新增 55 项独立回归，另在既有 v2 端到端用例中核验真实新包的三档结算。
- `uv run ruff check` 通过。`uv run ruff format --check src tests bench` 通过，330 个文件已格式化。`uv run mypy --strict src/aimud` 及追加 `--platform win32 --no-incremental` 均为 153 个源文件、零问题。
- 另跑不限定路径的格式检查，仍只有基线冻结文件 `docs/design/C0-v2-pipeline.md` 中的 Markdown 代码块差异。按既有裁定，文档和配置均保持原状。
- 通过上面重签脚本的 Python 部分生成临时包，四次独立启动正式 `runtime hub --require-settlement` 并复用同一世界。依次硬蒙、补救、完美、再次完美，CLI 实发 0、80、160、16 分。存档合计 256 分，首通、主线、核心档案各一次。
- 压力探针使用本地 SSE。编译 35.33 秒，峰值 RSS 约 311 MiB，M2 耗时 1.70 秒，共 27,432 状态、129,430 边，`release_eligible=1`，实扣 $0。
- 质量探针同时复核了新编译包与旧归档包。两者菜单零错误、M3 通过，分别有 27,432 和 31,722 个状态。仅凭可见文字找路的代理在两包中仍各有 32/32 局超时。这个压力结果不能代替真人试玩，本轮也没有改动导航或推理难度。
