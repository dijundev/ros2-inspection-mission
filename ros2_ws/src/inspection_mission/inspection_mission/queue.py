"""串行目标队列 + 单写锁。

真机上最容易出的事故是「两个目标同时下发」：上层重试了一次，或者人手动点了
「去 A 点」，而自动任务正在去 B 点。两个 setpoint 流叠加，机器人会走出一条
谁都没规划过的路径。

所以这里做两件事：
1. GoalQueue 只允许一个 active goal，新目标到来时要么排队、要么被拒绝；
2. SingleWriter 是一把不可重入的独占锁，保证同一时刻只有一个执行上下文在写。
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Generic, TypeVar

T = TypeVar("T")


class BusyError(RuntimeError):
    """已有执行上下文持锁。调用方应把这次下发判为「拒绝」，不要重试到成功。"""


class SingleWriter:
    """单写锁。get_owner() 用于日志里追「谁在写」。"""

    def __init__(self, name: str = "writer"):
        self.name = name
        self._lock = threading.Lock()
        self._owner: str | None = None
        self._rejected = 0

    def acquire(self, owner: str = "", *, timeout: float = 0.0) -> None:
        ok = self._lock.acquire(blocking=timeout > 0, timeout=timeout) if timeout > 0 else self._lock.acquire(False)
        if not ok:
            self._rejected += 1
            raise BusyError(f"{self.name} is held by {self._owner!r}, rejected {owner!r}")
        self._owner = owner or "anonymous"

    def release(self) -> None:
        self._owner = None
        self._lock.release()

    def __enter__(self) -> "SingleWriter":
        self.acquire(threading.current_thread().name)
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()

    @property
    def owner(self) -> str | None:
        return self._owner

    @property
    def rejected_count(self) -> int:
        return self._rejected

    def locked(self) -> bool:
        return self._lock.locked()


@dataclass
class QueueItem(Generic[T]):
    payload: T
    attempts: int = 0
    done: bool = False
    skipped: bool = False
    error: str = ""


@dataclass
class GoalQueue(Generic[T]):
    """串行目标队列。pop 之前必须持有 active 标记，pop 之后必须调 finish。"""

    max_retries: int = 1
    _items: deque[QueueItem[T]] = field(default_factory=deque)
    _active: QueueItem[T] | None = None
    _cursor: int = 0
    _done_count: int = 0
    _skipped_count: int = 0

    def __len__(self) -> int:
        return len(self._items) + (1 if self._active is not None else 0)

    def push(self, payload: T) -> None:
        self._items.append(QueueItem(payload=payload))

    def extend(self, payloads: list[T]) -> None:
        for p in payloads:
            self.push(p)

    @property
    def active(self) -> QueueItem[T] | None:
        return self._active

    @property
    def cursor(self) -> int:
        """下一个要执行的项在当前队列里的下标（不含已消费的）。"""
        return self._cursor

    def pop(self) -> QueueItem[T] | None:
        if self._active is not None:
            raise BusyError("pop() while a goal is still active; call finish() first")
        while self._items:
            item = self._items.popleft()
            if item.done or item.skipped:
                continue
            self._active = item
            return item
        return None

    def finish(self, ok: bool, error: str = "") -> None:
        """收敛当前项。失败且重试次数未耗尽时，把该项放回队首。"""
        item = self._active
        if item is None:
            raise RuntimeError("finish() without an active goal")
        if ok:
            item.done = True
            self._active = None
            self._cursor += 1
            self._done_count += 1
            return
        item.error = error
        item.attempts += 1
        self._active = None
        if item.attempts < self.max_retries:
            self._items.appendleft(item)   # 重试：放回队首，但 cursor 不动
            return
        item.skipped = True
        self._skipped_count += 1
        self._cursor += 1

    def stats(self) -> dict[str, int]:
        return {
            "remaining": len(self._items),
            "done": self._done_count,
            "skipped": self._skipped_count,
            "active": 1 if self._active is not None else 0,
        }

    def drain(self) -> list[QueueItem[T]]:
        out = list(self._items)
        self._items.clear()
        return out


class SerialExecutor:
    """把「拿锁 → 出队 → 执行 → 收敛」这套顺序固化下来，避免各处自己写。"""

    def __init__(
        self,
        queue: GoalQueue[T],
        lock: SingleWriter,
        run_one: Callable[[T], None],
        *,
        on_reject: Callable[[str], None] | None = None,
    ):
        self.queue = queue
        self.lock = lock
        self.run_one = run_one
        self.on_reject = on_reject

    def run_once(self, owner: str = "") -> bool:
        try:
            self.lock.acquire(owner or "serial-executor")
        except BusyError as exc:
            if self.on_reject:
                self.on_reject(str(exc))
            return False
        try:
            item = self.queue.pop()
            if item is None:
                return False
            try:
                self.run_one(item.payload)
            except Exception as exc:  # noqa: BLE001 - 执行层异常统一收敛成 skip/重试
                self.queue.finish(False, f"{type(exc).__name__}: {exc}")
                return False
            self.queue.finish(True)
            return True
        finally:
            self.lock.release()

    def drain(self, owner: str = "") -> int:
        n = 0
        while self.run_once(owner):
            n += 1
        return n


def make_payload_dict(**kw: Any) -> dict[str, Any]:
    return dict(kw)
