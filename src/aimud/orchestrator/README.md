# Phase 1A 剧本编译

在仓库根目录使用 Python 3.12 和 `uv`。下列命令会向配置的服务发请求并产生费用。离线回归只需运行 `uv run pytest tests/orchestrator`。

## 输入

`--llm-config` 接受 [LLMConfig](../../../tests/contracts/snapshots/LLMConfig.schema.json) 对应的本地 JSON。为 `strong`、`mid`、`light` 三档配置服务、实际模型 ID、每百万 token 的输入、输出和缓存读取费率。用 `api_key_env` 指定环境变量名，密钥本身只放入运行环境。单次与批次预算都以美元计，达到任一上限即在下次请求前熔断。建议将配置、日志和工作目录放在仓库外。

`--spec` 接受 [GenSpec](../../../tests/contracts/snapshots/GenSpec.schema.json) JSON。省略时使用小档、D2、种子 1 和所给目录的版本。命令行指定的规模、难度与起始种子覆盖规格中的对应值。

## 单次编译和续跑

```sh
uv run python -m aimud.orchestrator compile --run-id sample-1 \
  --workdir "$HOME/aimud-runs" --llm-config "$HOME/llm_config.json" \
  --catalog fixtures/catalog/v1.frozen.json --scale small --difficulty D2 --seed 1
```

同一运行编号在同一工作目录下续跑。先读取 `result.json` 中的状态和失败阶段。预算中止后可更新额度再执行原命令，已用费用会计入新额度。更换模型、规格或冻结目录会使原有检查点失效。不要并发执行同一运行编号。

- `checkpoints.json` 记录当前检查点、重试和费用。各层产物文件名包含内容摘要的前十二位。G4 按场景保存，G6 分场景与全局，G7 另有逐次审校记录。
- 成功后 `frozen.json` 供审计，`play.json` 供运行时加载。重跑会将旧版输出移入 `history/`，只有本次通过全部硬门才重新发布。
- L1 结构修复最多三轮，L2、L3、L4 各最多回退三次。L2 保留输入未变且不受影响的场景。
- T 修复分两类，`text` 包括文本检查和轻审校，`blind` 包括所有题的推理失败和选项泄题。每类最多三轮，同次编译累计最多六轮，补丁被拒也扣一轮。检查点的 `text_retries` 记录本轮分项，`retries.T` 记录本轮合计，`prior_text_retries` 保留回退或提示更新前的用量。旧检查点未分项的 `retries.T` 仍计入总上限。
- G7 记录每题九对盲测的选择、命中数和置信下界，选项未显著泄题的记录仍需人工抽查。仅因候选泄题而耗尽修复次数时，保留原结构、全部渲染和失败的 G7 判决，停止发行。相同输入直接续跑不会重抽试次。

## 中档发行与离线结算

正式编译 `medium` 时，编排器在首次模型请求前读取本机结算密钥。首次使用时会生成 32 字节随机文件，默认保存在用户主目录的 `.aimud/settlement.key`。可用环境变量 `AIMUD_SETTLEMENT_KEY_FILE` 改指定文件路径。请把密钥放在仓库和运行目录之外，单独备份，勿附在剧本、日志或报告中。同一世界的承诺版副本共用一把密钥。

在同一台机器上离线运行新中档包时，建议给 `aimud.runtime play` 或 `hub` 加 `--require-settlement`。首次安装即拒绝没有承诺的文件。加载旧包或混合库时省略此参数。只要包带承诺，世界在打开和升级时都会核验，密钥丢失或不匹配时请恢复原文件。跨机器复验可在目标机器上从可信冻结件重新签发，使用独立世界。重签后的包摘要不同，原有在途局档须继续使用原包和原密钥。

编程调用时，`project_for_play(frozen, settlement_key=key)` 为中档签发承诺，直接调用 `settle` 时使用相同关键字参数。不传密钥的 `project_for_play(frozen)` 只用于复原历史投影和未启用承诺的规模。运行时不读取冻结源。

## 固定批次

```sh
uv run python -m aimud.orchestrator batch --run-id small-100 \
  --workdir "$HOME/aimud-runs" --llm-config "$HOME/llm_config.json" \
  --catalog fixtures/catalog/v1.frozen.json --seeds 100
```

默认从起始种子连续取 100 个。`--seeds 3,7,11` 可以预先指定种子清单。批次目录内先登记 `plan.json`，之后逐个更新 `report.json` 与 `report.md`。每个单独运行的目录名为批次编号加连字符和种子。人工豁免用 `--manual-waivers` 单列，不增加自动通过数。所有已登记种子都计入分母，退出码 0 要求自动通过率达到 90%。没有合格剧本时均摊费用为 null。

## Compiler v2 后段与离线复验

`compile` 和 `batch` 接受 `--workers 1..8`，默认串行。并行仅覆盖 G6 同阶段的独立分片、G7 独立轻审校批次和独立盲测试次。每个窗口在退出前结清已发送的请求。不要用多个进程同时操作同一批次账本或同一运行目录。

G6 先按共享证据的题组共写候选和笔记，再把允许看到的术语交给普通场景与全局分片。M3 的 500 局基线贪心回合为文字分配提供参考，实际 p95 由全文正式矩阵判定。G7 在 M9 前先保存审校判决，恢复时按见证路径、相关笔记和候选、模型和提示、题号、配对序号、组别等核对材料。同一正文的两次独立试验仍有各自的记录。

- M4 发送前预占单剧与批次费用。缺用量的未决传输会占用 `pending_usd`，加额度不清账。供应商回报高于申明的估计时，日志标记 `above_estimate` 并按实记账。实际费率、上游隐藏 token 和无用量中断仍需向供应商对账。
- `events.jsonl` 串接脱敏请求标识、传输和结算、局部门禁、失败、补丁与回退。原始检查点、`private/`、`reviews/`、`history/`、`frozen.json` 和 M4 账本留在受控目录。只有验收通过的 `play.json` 可供游玩。
- 结构补丁按基线和作用域读集重放。若读集已冲突，拒绝套用并记录 `patch_conflict`。成功的文本修复在同一次索引切换中发布分片、总包、已用次数和 G7 作废指针。
- `aimud.orchestrator.playback.Playback(root)` 是只读离线答卷源。用原规格和目录，把它作为 `compile_scenario` 的 `llm_client`，另选空工作目录即可冷跑。一个录制目录限一组输入。缺失、被修改或读集变化的答卷不能用联网请求补齐。离线回放复核结构和试次，无法模拟原供应商延迟和账单。

以下子命令均离线执行，只向标准输出返回 JSON。可选 `text-gates --g3 文件 --prefs 文件` 附加 G3 合同与偏好。主机固定可信路径和权限参数。不得把这些接口提供给盲测会话。

```sh
S=fixtures/handwritten_medium/scenario.json
C=fixtures/catalog/v1.frozen.json
uv run python -m aimud.orchestrator.tools validate "$S" --catalog "$C"
uv run python -m aimud.orchestrator.tools sim-check "$S" --catalog "$C"
uv run python -m aimud.orchestrator.tools text-gates "$S" --catalog "$C"
uv run python -m aimud.orchestrator.tools replay "$RUN_DIR"
uv run python -m aimud.orchestrator.tools patch "$S" "$PROPOSAL" \
  --base-sha256 "$VALIDATED_SHA256" --scope SC_gate --allow 'SC_gate/first_visit#0'
```

`patch` 仅预览白名单内的纯文本改动。返回码 0 表示本次工具检查通过，1 表示拒绝，2 表示输入错误。补丁预览没有提交或发行权限。
