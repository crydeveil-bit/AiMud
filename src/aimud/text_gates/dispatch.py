"""隔离每个编译任务的本地审计身份；不向模型协议添加任何字段。"""

from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from itertools import batched


@dataclass(frozen=True, slots=True)
class CallSite:
    scope: str
    seed: int | None = None
    witness: str = ""
    materials: str = ""
    trial: int | None = None
    group: str = ""


site: ContextVar[CallSite] = ContextVar("call_site")


@contextmanager
def at_call(point: CallSite) -> Iterator[None]:
    token = site.set(point)
    try:
        yield
    finally:
        site.reset(token)


def ordered[T, R](items: Sequence[T], work: Callable[[T], R], workers: int) -> list[R]:
    """逐窗口派发；当前窗口出现中止后不再派发，已发出的工作全部结算。"""
    if not 1 <= workers <= 8:
        raise ValueError("并发度应在 1..8 之间")
    if workers == 1 or len(items) < 2:
        return [work(item) for item in items]
    results: list[R] = []
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="compile") as pool:
        for window in batched(items, workers):
            tasks = [pool.submit(work, item) for item in window]
            results.extend(task.result() for task in tasks)
    return results
