#!/bin/bash
# 预算 500 万补跑：计时（含各阶段）+ RSS，各 10 分钟上限
cd "$(dirname "$0")/.."
UV="$APPDATA/Python/Python311/Scripts/uv.exe"
G=bench/generated
M=fixtures/micro/metrics.json
for n in f1_flags8 f1_x2_t2; do
  b=${n}_b5m
  timeout 600 "$UV" run python bench/run_validate.py $G/$n.json --scale $G/$n.b5m.scale.json --metrics $M --no-memory --json > bench/results/$b.time.json 2>/dev/null || echo '{"status":"timeout_or_error"}' > bench/results/$b.time.json
  echo "$b time done $(date +%T)"
  timeout 600 "$UV" run python bench/run_validate.py $G/$n.json --scale $G/$n.b5m.scale.json --metrics $M --rss > bench/results/$b.rss.json 2>/dev/null || echo '{"status":"timeout_or_error"}' > bench/results/$b.rss.json
  echo "$b rss done $(date +%T)"
done
echo ALLDONE
