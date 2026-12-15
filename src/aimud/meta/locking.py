"""世界目录内的跨进程事务锁。锁文件始终保留，由内核在进程退出时释放锁。"""

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def world_lock(root: Path) -> Iterator[None]:
    root.mkdir(parents=True, exist_ok=True)
    # 不锁 world.json 自身，原子替换会更换文件对象。入口从不在持锁时等待玩家输入。
    with (root / ".world.lock").open("a+b") as lock:
        if sys.platform == "win32":
            import msvcrt

            # Windows 字节范围锁允许锁住 EOF 以外的字节。
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
