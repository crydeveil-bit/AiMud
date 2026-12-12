#!/bin/bash
# f1_t3 预算 500 万重跑（时间 + RSS），各 10 分钟上限
cd "$(dirname "$0")/.."
UV="$APPDATA/Python/Python311/Scripts/uv.exe"
G=bench/generated
timeout 600 "$UV" run python bench/run_validate.py $G/f1_t3.json --scale $G/f1_t3.b5m.scale.json --metrics fixtures/micro/metrics.json --no-memory --json > bench/results/f1_t3_b5m.time.json 2>/dev/null || echo '{"status":"timeout_or_error"}' > bench/results/f1_t3_b5m.time.json
echo "t3 time done $(date +%T)"
timeout 600 "$UV" run python bench/run_validate.py $G/f1_t3.json --scale $G/f1_t3.b5m.scale.json --metrics fixtures/micro/metrics.json --rss > bench/results/f1_t3_b5m.rss.json 2>/dev/null || echo '{"status":"timeout_or_error"}' > bench/results/f1_t3_b5m.rss.json
echo ALLDONE
