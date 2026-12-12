#!/bin/bash
# 依次对各剧本做计时与内存两次运行，结果写入 bench/results/*.json（超时记 timeout）
cd "$(dirname "$0")/.."
UV="$APPDATA/Python/Python311/Scripts/uv.exe"
M=fixtures/micro/metrics.json
run() { # name scenario scale metrics
  for mode in time mem; do
    f=bench/results/$1.$mode.json
    if [ $mode = time ]; then extra="--no-memory"; else extra="--memory-only"; fi
    timeout 600 "$UV" run python bench/run_validate.py "$2" --scale "$3" --metrics "$4" $extra --json > "$f" 2>"$f.err" \
      || echo "{\"status\": \"timeout_or_error\"}" > "$f"
    echo "$1 $mode done $(date +%T)"
  done
}
G=bench/generated
run f1 fixtures/micro/scenario.json fixtures/micro/scale.json $M
for n in f1_flags2 f1_flags4 f1_flags8 f1_t2 f1_x2; do run $n $G/$n.json $G/$n.scale.json $M; done
run f1_x4 $G/f1_x4.json $G/f1_x4.scale.json $M
run f1_x4_b5m $G/f1_x4.json $G/f1_x4.b5m.scale.json $M
run f1_x2_t2 $G/f1_x2_t2.json $G/f1_x2_t2.scale.json $M
run f1_t3 $G/f1_t3.json $G/f1_t3.scale.json $M
run f1_t3_b5m $G/f1_t3.json $G/f1_t3.b5m.scale.json $M
SM='from aimud.contracts.config import SMALL_METRICS,SMALL_SCALE;open("bench/results/_small_scale.json","w").write(SMALL_SCALE.model_dump_json());open("bench/results/_small_metrics.json","w").write(SMALL_METRICS.model_dump_json())'
"$UV" run python -c "$SM"
run handwritten fixtures/handwritten/scenario.json bench/results/_small_scale.json bench/results/_small_metrics.json
echo ALLDONE
