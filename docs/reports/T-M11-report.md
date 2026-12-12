# T-M11 完成报告：命令行运行时

> 依据：`docs/tasks/phase0/T-M11-cli.md`、C0 v1.0-rc3 第 8.8、11、11.2 节。L2：Opus；编码：Sonnet 子代理；L2 审核后做了一处显示修正（debug / 故障 trace 中的枚举改为纯值）。

## 1. 交付清单

| 文件 | 内容 |
|---|---|
| `src/aimud/runtime/__main__.py` | `python -m aimud.runtime` 入口 |
| `src/aimud/runtime/cli.py` | `main(argv)`：argparse（`play <scenario> [--seed N] [--debug] [--transcript FILE]`）、控制台 UTF-8、种子、加载错误映射、transcript 落盘（`finally`，故障 / Ctrl-C 也写） |
| `src/aimud/runtime/loader.py` | `load_scenario(path) -> LoadedScenario`：顶层含 `scenario` + `sha256` 走 `load_frozen`（校验哈希），否则按裸 `Scenario` 加载 |
| `src/aimud/runtime/game.py` | `run_game(sc, oracle, *, input_fn, output_fn, debug, header_lines) -> int`（输入输出与 oracle 均可注入）；`TranscriptRecorder` |
| `tests/runtime/runtime_helpers.py` | `ScriptedOracle`、`plan()`（用解释器镜像推进，算出各行为的菜单编号与期望文本）、`play()` |
| `tests/runtime/test_runtime_play.py`、`test_runtime_cli.py` | 19 个测试 |

行为要点：
- 叙事文本只来自 `resolve_text(render_opening / render_turn)`，菜单只来自 `menu`；运行时自己输出的只有界面元素（标题行、种子、分隔线、提示、结局类型名）。
- 可选项按 `menu` 顺序编号 `1..n`；不可选项原位显示为 `· <label>（暂不可行）`，不占编号；不显示检定、风险、耗时。
- 输入：编号 → `step`；`q` → `确定退出吗？(y/n)`，`y` 退出、其余取消；其他输入（含 `0`、越界、空、全角数字）提示无效并重显菜单，不推进。EOF 视为退出。
- 结束：显示 `render_turn` 给出的结局文本后追加 `【结局：真结局 / 生还 / 失败 / 隐藏】`。
- 退出码：正常结束 / 退出 0；加载失败 1（`E_HASH_MISMATCH`、`E_SCHEMA`、文件不存在）；`ScenarioFault` 2（打印故障码、refs、message、trace）。
- `--seed` 缺省取 `time.time_ns() % 2**31`，开局总打印 `种子：N`；数值层为 `ReferenceOracle(seed)`。
- 裸剧本开局打印 `（未冻结剧本：未校验哈希，仅供开发）`。

## 2. 验收标准逐条结果

| # | 标准 | 结果 | 证据 |
|---|---|---|---|
| 1 | 脚本化回放：F1 真结局、保底、失败各一条 | ✅ | `test_replay` 参数化 4 条：真结局（read_board → examine_stairs → descend → measure_rope[success] → call_stationmaster）、生还（examine_stairs → descend → cut_rope）、超时失败（to_archive / back ×4）、答错失败（… → call_child）。断言各回合叙事文本按序出现、菜单标签出现、结局行正确、返回 0 |
| 2 | 同种子同输入 transcript 逐字节相同 | ✅ | `test_transcript_deterministic_and_chinese`（CLI，种子 7，两次 `--transcript` 文件 bytes 相等）；`test_determinism_reference_oracle`；手动：`--seed 1` 两次 `cmp` 输出 `IDENTICAL` |
| 3 | 无效输入、灰色项编号、`q` 取消与确认 | ✅ | `test_invalid_inputs_do_not_advance`、`test_menu_rendering_and_numbering_skips_disabled`、`test_quit_cancel_and_confirm`、`test_eof_is_quit` |
| 4 | 篡改冻结文件 → `E_HASH_MISMATCH`，非零退出 | ✅ | `test_tampered_frozen`；手动：`加载失败：E_HASH_MISMATCH：哈希不一致：声明 3a93…，实际 84dd…`，`exit=1`。合法冻结文件不显示"未冻结"（`test_frozen_ok_no_notice`） |
| 5 | AST 扫描：runtime 无网络 / LLM 导入 | ✅ | `test_no_network_or_llm_imports`：黑名单（socket、ssl、http、urllib、requests、httpx、aiohttp、websockets、anthropic、openai、langchain、litellm、google、grpc 等）+ 白名单（所用标准库、`aimud`、`pydantic`）；并断言不导入 `aimud.validator` / `aimud.sim` |
| 6 | pytest、ruff、mypy | ✅ | 见下 |

```
$ uv run pytest tests/runtime -q        → 19 passed in 1.19s
$ uv run ruff check src/aimud/runtime tests/runtime         → All checks passed!
$ uv run ruff format --check src/aimud/runtime tests/runtime → 8 files already formatted
$ uv run mypy src/aimud/runtime          → Success: no issues found in 5 source files（项目配置为 strict）
$ uv run pytest -q（全仓，审核时）       → 688 passed
```

其他：`ScenarioFault` → 退出码 2（`test_fault_exit_code_2`，越界检定结果触发 `F_ORACLE_CONTRACT`）；默认输出不含 `[debug]`、`RQ_`、`risk`、`CS_`、`DP_`，`--debug` 输出含调试块（`test_default_output_has_no_debug_or_numbers`、`test_debug_mode_blocks`）；transcript 为 UTF-8、`\n` 换行、含中文标题。Windows 控制台中文经手动运行确认无乱码。

## 3. 契约问题

无。

## 4. 已知局限与建议

- **F1 观察（供 L1 / T-M2 参考，非 M11 问题）**：种子 0 下 `measure_rope` 检定失败、未获得 `KN_well_rope`，`call_stationmaster` 仍可选并直接到达真结局——F1 的终局候选不受知识门控，猜中即真结局。是否合意由调查原型插件 / 校验器的指标判断（盲猜率等），M11 只如实执行。
- 菜单式在非交互 stdin（管道）下不回显输入；transcript 文件中有 `> N` 回显。
- 未提供存档 / 读档、回退；Phase 0 试玩不需要。
- 长段落不做自动折行，依赖终端宽度。

## 5. 样例：F1 真结局路径 transcript

命令：`uv run python -m aimud.runtime play fixtures/micro/scenario.json --seed 1 --transcript out.txt`，输入 `1 2 2 1 1`（种子 1 下 `measure_rope` 检定成功）。以下为 `out.txt` 全文：

```
种子：1
（未冻结剧本：未校验哈希，仅供开发）
《望乡站（微型夹具 F1）》

雾从铁轨尽头压过来，站牌上的字被潮气泡得发胀，站台上的鞋摆成一排。
────────────────────────────────────────
1. 读站牌上的字
2. 清点站台边的鞋
3. 查看通往井边的石阶
· 沿石阶走下去（暂不可行）
4. 进入档案室
5. 回应站台尽头的低语
6. 点亮煤油灯
> 1

站牌被潮气泡胀，下方一行小字仍然清楚：十一个名字，按到站先后排列。

────────────────────────────────────────
1. 清点站台边的鞋
2. 查看通往井边的石阶
· 沿石阶走下去（暂不可行）
3. 进入档案室
4. 回应站台尽头的低语
5. 点亮煤油灯
> 2

石阶一直向下，边缘磨得发亮，像是常有人沿着它走。

────────────────────────────────────────
1. 清点站台边的鞋
2. 沿石阶走下去
3. 进入档案室
4. 回应站台尽头的低语
5. 点亮煤油灯
> 2

你扶着潮湿的石壁往下走，数到第四十级，脚下是井台。

井口蒙着薄雾，井绳垂进黑暗里，绳身是湿的。

────────────────────────────────────────
1. 丈量井绳
2. 向井里喊站长的名字
3. 向井里喊一个孩子的名字
4. 向井里喊自己的名字
5. 割断井绳
6. 在井边站着等
> 1

你一寸寸量过井绳，磨痕全朝上，是从井下被人拉过。

一阵风沿站台刮过去，灯火矮了下去，灭了。

────────────────────────────────────────
1. 向井里喊站长的名字
2. 向井里喊一个孩子的名字
3. 向井里喊自己的名字
4. 割断井绳
5. 在井边站着等
> 1

你喊出站长的名字。井绳松开，水面平了下去，什么都没有被带走。

井绳松开，水面平了。账簿上最后一行被划去，你走出车站，雾已经散了。

【结局：真结局】
```
