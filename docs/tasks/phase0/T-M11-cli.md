# 任务书：T-M11 命令行运行时

- **目标**：一个零 LLM 的菜单式命令行游戏程序：加载冻结剧本，显示预渲染文本与编号菜单，玩家输入编号推进。供你试玩手写剧本。
- **范围**：`src/aimud/runtime/**`、`tests/runtime/**`。
- **输入 / 输出契约**：C0 第 8.8 节（`load_frozen`）、第 11 节（`menu`、`step`、`render_opening`、`render_turn`、`resolve_text`）、第 11.2 节（渲染顺序）。
- **依赖**：T-C0、T-M1、T-M13。
- **禁区**：不修改契约与解释器；不得出现任何 LLM 调用或网络访问；不得自行拼装叙事文本（只显示 `resolve_text` 的结果与菜单）。

## 1. 交付

- 命令：`uv run python -m aimud.runtime play <scenario.json> [--seed N] [--debug] [--transcript <file>]`
  - 输入文件可以是 `FrozenScenario`（校验哈希）或裸 `Scenario`（开发用，启动时打印一行"未冻结"提示）。
  - `--seed`：数值层种子；默认取当前时间并在开局打印，便于复现。
- **每回合显示**：
  1. 本回合文本（开局为 `render_opening`，之后为 `render_turn`），段落之间空一行；
  2. 分隔线；
  3. 菜单：可选项编号为 `1..n`，按 `menu` 顺序；灰色项显示但不编号，前缀 `·`，标注"（暂不可行）"；**不显示检定、风险、耗时**（C0 第 11 节）。
  4. 提示符 `> `。
- **输入**：编号 → 执行；`q` → 确认后退出；其他输入 → 提示无效并重新显示菜单，不推进状态。
- **结束**：显示结局文本与结局类型名（真结局 / 生还 / 失败 / 隐藏），然后退出。
- `--debug`：每回合额外打印 step、completed_ticks、当前场景 ID、各档位、已得知识 ID、检定结果与 oracle trace。默认关闭，以免剧透。
- `--transcript`：把玩家看到的全部内容（含输入）写入 UTF-8 文本文件。
- Windows 控制台：启动时把 stdout / stdin 设为 UTF-8（`sys.stdout.reconfigure(encoding="utf-8")`），中文不得乱码。
- 运行时故障（`ScenarioFault`）：打印故障码、refs 与 trace，退出码 2。

## 2. 验收标准

1. **脚本化回放测试**：把输入序列喂给运行时（通过可注入的输入 / 输出函数，不依赖真实终端），在 F1 上走完真结局、保底结局、失败结局各一条完整路径，断言输出中依次出现对应文本与菜单。
2. 同种子、同输入序列两次运行的 transcript 逐字节相同。
3. 无效输入、灰色项编号、`q` 取消与确认，各有测试。
4. 篡改冻结文件 → 打印 `E_HASH_MISMATCH` 并以非零码退出。
5. 静态检查：`src/aimud/runtime` 中不得导入任何网络或 LLM 相关库（测试中用 AST 扫描 import 断言）。
6. `uv run pytest tests/runtime`、`ruff`、`mypy` 通过。

## 3. 交付物

代码 + 测试 + `docs/reports/T-M11-report.md`（附一段 F1 真结局路径的 transcript 样例）。
