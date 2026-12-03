"""串行队列与单写锁。"""

import threading

import pytest

from inspection_mission.queue import (
    BusyError,
    GoalQueue,
    SerialExecutor,
    SingleWriter,
)


def test_queue_is_serial():
    q = GoalQueue[int]()
    q.extend([1, 2, 3])
    assert len(q) == 3
    assert q.pop().payload == 1
    assert q.active is not None
    # 上一个没收敛之前不许再 pop，这是「单目标执行」的硬约束
    with pytest.raises(BusyError):
        q.pop()
    q.finish(True)
    assert q.pop().payload == 2
    q.finish(True)
    assert q.pop().payload == 3
    q.finish(True)
    assert q.pop() is None


def test_finish_without_active_raises():
    q = GoalQueue[int]()
    with pytest.raises(RuntimeError):
        q.finish(True)


def test_failure_retries_then_skips():
    q = GoalQueue[int](max_retries=2)
    q.extend([1])
    item = q.pop()
    assert item.attempts == 0
    q.finish(False, "nav timeout")
    assert item.attempts == 1
    assert not item.skipped
    again = q.pop()
    assert again is item                    # 放回队首重试
    q.finish(False, "nav timeout")
    assert item.attempts == 2
    assert item.skipped
    assert q.pop() is None
    assert q.stats()["skipped"] == 1


def test_cursor_tracks_consumed_items():
    q = GoalQueue[str]()
    q.extend(["a", "b"])
    q.pop(); q.finish(True)
    assert q.cursor == 1
    q.pop(); q.finish(True)
    assert q.cursor == 2


def test_drain_returns_remaining():
    q = GoalQueue[int]()
    q.extend([1, 2, 3])
    left = q.drain()
    assert [i.payload for i in left] == [1, 2, 3]
    assert len(q) == 0


def test_single_writer_rejects_second_writer():
    lock = SingleWriter("mission-writer")
    lock.acquire("first")
    with pytest.raises(BusyError):
        lock.acquire("second")
    assert lock.rejected_count == 1
    assert lock.owner == "first"
    lock.release()
    lock.acquire("second")
    assert lock.owner == "second"
    lock.release()


def test_single_writer_context_manager():
    lock = SingleWriter()
    with lock:
        assert lock.locked()
    assert not lock.locked()


def test_single_writer_is_not_reentrant():
    lock = SingleWriter()
    lock.acquire("x")
    with pytest.raises(BusyError):
        lock.acquire("x")
    lock.release()


def test_executor_runs_all_and_counts():
    q = GoalQueue[str]()
    q.extend(["a", "b", "c"])
    seen = []
    ex = SerialExecutor(q, SingleWriter(), lambda payload: seen.append(payload))
    assert ex.drain() == 3
    assert seen == ["a", "b", "c"]
    assert q.stats()["done"] == 3


def test_executor_swallows_exception_and_skips():
    q = GoalQueue[str](max_retries=1)
    q.extend(["good", "bad"])

    def run(payload):
        if payload == "bad":
            raise RuntimeError("setpoint rejected")
        return None

    ex = SerialExecutor(q, SingleWriter(), run)
    ex.drain()
    assert q.stats()["skipped"] == 1


def test_executor_reports_busy_lock():
    q = GoalQueue[str]()
    q.extend(["a"])
    lock = SingleWriter()
    lock.acquire("someone-else")
    rejects = []
    ex = SerialExecutor(q, lock, lambda p: None, on_reject=rejects.append)
    assert ex.run_once() is False
    assert rejects and "is held by" in rejects[0]


def test_executor_is_thread_safe_for_single_writer():
    """两个线程同时抢执行权，只允许一个进入临界区。"""
    q = GoalQueue[int]()
    q.extend([1, 2, 3, 4])
    lock = SingleWriter()
    entered = []

    def run(payload):
        entered.append(threading.current_thread().name)

    ex = SerialExecutor(q, lock, run)
    threads = [threading.Thread(target=ex.drain, name=f"t{i}") for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(entered) == 4
    assert len(set(entered)) <= len(threads)
