"""手动计时，单独执行 uv run pytest tests/orchestrator/offline_track1.py -s。"""

from collections import Counter
from statistics import median
from time import sleep

from aimud.llm import FakeLLMClient
from aimud.orchestrator import compile_scenario
from aimud.orchestrator.diagnostics import replay
from compiler.sample import CATALOG, SPEC, respond


def test_offline_waits(tmp_path):
    def stub(req):
        sleep(0.02)
        return respond(req)

    hashes = set()
    for workers in (1, 4):
        times = []
        for i in range(3):
            name = f"run-{workers}-{i}"
            client = FakeLLMClient(stub)
            result = compile_scenario(
                SPEC,
                catalog=CATALOG,
                llm_client=client,
                workdir=tmp_path,
                run_id=name,
                workers=workers,
            )
            rows = replay(tmp_path / name)
            assert result.status == "frozen", result.message
            hashes.add(result.frozen.sha256)
            times.append(result.wall_seconds)
            latency = sorted(e["latency_ms"] for e in rows if e["event"] == "attempt")
            print(
                name,
                result.frozen.sha256,
                result.retries,
                round(times[-1], 3),
                len(rows),
                len(latency),
                median(latency),
                latency[int(len(latency) * 0.95)],
                max(latency),
                Counter(q.prompt_version for q in client.calls),
            )
        print("median", workers, median(times))
    assert len(hashes) == 1
