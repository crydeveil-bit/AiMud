# 规划器开发输入

`postoffice.structural.json` 来自仓库既有离线邮局桩的 G5.5 输出。下列命令在仓库根目录按原声明顺序重建并比对，不写入夹具。

```sh
PYTHONPATH=tests uv run python - <<'PY'
from pathlib import Path
from aimud.compiler import merge_structural
from aimud.contracts.pipeline import StructuralScenario
from compiler.sample import SPEC
from compiler.test_flow import layers

path = Path("fixtures/compiler_v2/postoffice.structural.json")
expected = StructuralScenario.model_validate_json(path.read_bytes())
assert merge_structural(SPEC, *layers()).content == expected
PY
```

- `post.json` 用回封邮戳鉴别原属。两个抉择共享观察和证据。
- `witness.json` 使用同一份机械模块的在场证人反事实。交接簿、封袋时间、考勤区间和一次错选的代价改变。用 `fixtures.alternate_post` 同步创作事实与叙事种子，接线仍需编译器处理。
- `photo.json` 给出《合影背面》三个问题的命题、误解、排除依据和错选后果。源文件始终只读，四幕按 RFC §2.2 用 `fixtures.four_acts` 在内存拆出排字房。
- 所有文件只用于离线开发。题意、正确项、消融结果、私有绑定、结构检查点和候选轨迹不得下发给游玩端或盲测会话。

## 单次求解

以下命令在新目录写入诊断。仅当 G5.5、M2、M3 预览与语义复核全过时才有 `G5.5.json`。输出目录必须不存在，以避免失败重跑被误认为旧判决。种子 37 可以复现时钟压力失败与重排。

```sh
uv run python -m aimud.compiler.planner \
  --structure fixtures/compiler_v2/postoffice.structural.json \
  --intent fixtures/compiler_v2/post.json --catalog fixtures/catalog/v1.frozen.json \
  --seed 37 --route B --out runs/post-37
```

`--route A` 可重复传 `--program` 登记本机整剧程序，不提供时仅尝试源程序。每份程序先走正式冷验。即使登记成功，换种子、入口条件或命名表也要重新验收。`--hook` 和 `--no-hook` 可指定是否要求目录钩子。

`aimud.compiler.planner.engine.plan` 的创作输入受 `Intent` 限制。作者提交创作声明，可信宿主持有机械模块。当前原型以一套已声明的调查模块和幕划分为起点，支持更换供证地点、候选后果、同幕支路、开局钩子、入口和证据窗口。它没有从任意自由文本发明整套新机制的接口。
