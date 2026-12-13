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
- 结构和文本修复各最多三轮，L2、L3、L4 各最多回退三次。L2 保留输入未变且不受影响的场景。G7 记录每题九对盲测的选择、命中数和置信下界，选项未显著泄题的记录仍需人工抽查。

## 固定批次

```sh
uv run python -m aimud.orchestrator batch --run-id small-100 \
  --workdir "$HOME/aimud-runs" --llm-config "$HOME/llm_config.json" \
  --catalog fixtures/catalog/v1.frozen.json --seeds 100
```

默认从起始种子连续取 100 个。`--seeds 3,7,11` 可以预先指定种子清单。批次目录内先登记 `plan.json`，之后逐个更新 `report.json` 与 `report.md`。每个单独运行的目录名为批次编号加连字符和种子。人工豁免用 `--manual-waivers` 单列，不增加自动通过数。所有已登记种子都计入分母，退出码 0 要求自动通过率达到 90%。没有合格剧本时均摊费用为 null。
