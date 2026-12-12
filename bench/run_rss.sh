#!/bin/bash
# 用 RSS 口径依次重跑大场景（每个 10 分钟上限）；结果 bench/results/<name>.rss.json
cd "$(dirname "$0")/.."
UV="$APPDATA/Python/Python311/Scripts/uv.exe"
M=fixtures/micro/metrics.json
r() { timeout 600 "$UV" run python bench/run_validate.py "$2" --scale "$3" --metrics "$4" --rss > bench/results/$1.rss.json 2>/dev/null || echo '{"status":"timeout_or_error"}' > bench/results/$1.rss.json; echo "$1 rss done $(date +%T)"; }
G=bench/generated
r f1 fixtures/micro/scenario.json fixtures/micro/scale.json $M
r handwritten fixtures/handwritten/scenario.json bench/results/_small_scale.json bench/results/_small_metrics.json
r f1_x4_b5m $G/f1_x4.json $G/f1_x4.b5m.scale.json $M
r f1_flags8 $G/f1_flags8.json $G/f1_flags8.scale.json $M
echo ALLDONE
