"""The thread and time templates themselves (quality/threads.py): each passes correct code and catches
a planted mistake. The mistakes follow ErChoi-com/agent-harness templates/c/test_templates.c."""
from __future__ import annotations

import queue
import threading
import time

from quality import structures as S
from quality import threads as T
from test_quality_properties import _broken, _raises, ints


class _Account:
    """Adds to a balance; `safe` holds the lock while it does."""

    def __init__(self, safe: bool):
        self.balance, self.safe, self.lock = 0, safe, threading.Lock()

    def add(self, amount):
        if self.safe:
            with self.lock:
                self.balance = self.balance + amount
        else:
            self.balance = self.balance + amount


def _amounts(rng):
    return [rng.randint(1, 9) for _ in range(40)]


# ------------------------------------------------------------------ safe_under_threads
def test_a_lost_update_is_caught():
    def add(account, amount, inside):
        account.add(amount)

    def adds_up(account, amounts, results):
        return account.balance == sum(amounts)
    T.safe_under_threads(lambda: _Account(True), add, _amounts, holds=adds_up)
    assert "the result is wrong after 4 threads" in _broken(
        T.safe_under_threads, lambda: _Account(False), add, _amounts, holds=adds_up)


def test_more_threads_inside_than_allowed_are_caught():
    def enter(gate, item, inside):
        with gate, inside:
            pass
    few = lambda rng: list(range(8))  # noqa: E731
    T.safe_under_threads(lambda: threading.Semaphore(2), enter, few, holds=lambda *a: None, at_most=2,
                         seeds=range(10))
    assert "threads inside at once, at most 2 allowed" in _broken(
        T.safe_under_threads, lambda: threading.Semaphore(3), enter, few, holds=lambda *a: None, at_most=2)
    assert "never tested" in _broken(T.safe_under_threads, lambda: None, lambda *a: None, few,
                                     holds=lambda *a: None, at_most=2)
    with _raises(ValueError, "give more threads"):
        T.safe_under_threads(lambda: None, enter, few, holds=lambda *a: None, at_most=4)


def test_a_deadlock_fails_and_does_not_hang():
    def two_locks_in_either_order(locks, item, inside):
        first, second = locks if item % 2 else locks[::-1]
        with first:
            time.sleep(0.001)
            with second:
                pass
    assert "not finished after" in _broken(
        T.safe_under_threads, lambda: (threading.Lock(), threading.Lock()), two_locks_in_either_order,
        lambda rng: list(range(8)), holds=lambda *a: None, timeout=0.5)


def test_threads_left_in_a_deadlock_slow_nothing_down():
    def work():
        t = time.perf_counter()
        sum(i * i % 7 for i in range(300_000))
        return time.perf_counter() - t
    before = min(work() for _ in range(5))
    test_a_deadlock_fails_and_does_not_hang()
    after = min(work() for _ in range(5))
    assert after < 3 * before, f"{after / before:.1f} times as slow with the stuck threads there"


# ------------------------------------------------------------------ linearizable
class _Counts:
    def __init__(self, safe: bool):
        self.n, self.lock, self.safe = {}, threading.Lock(), safe

    def add(self, key, amount):
        if self.safe:
            with self.lock:
                self.n[key] = self.n.get(key, 0) + amount
        else:       # with a wait between reading and writing, or the threads meet there on one seed in ten only
            before = self.n.get(key, 0)
            time.sleep(0.001)
            self.n[key] = before + amount

    def get(self, key):
        return self.n.get(key, 0)


def test_linearizable():
    """A textbook counter shared by threads: catches an add that reads, waits and writes back."""
    book = S.a_counter(lambda rng: 1, add=_Counts.add, get=_Counts.get)
    T.linearizable(lambda: _Counts(True), book.model, book.steps, seeds=range(60))
    assert "no one-at-a-time order gives these results" in _broken(
        T.linearizable, lambda: _Counts(False), book.model, book.steps, agree=lambda c, m: c.get(1) == m[1])


# ------------------------------------------------------------------ no_starvation
class _Worker:
    """One thread that runs what is submitted: in turn, or always the newest first."""

    def __init__(self, waiting):
        self.waiting = waiting
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        while (task := self.waiting.get()) is not None:
            task()

    def submit(self, task, rng=None):
        self.waiting.put(task)

    def close(self):
        self.waiting.put(None)
        self.thread.join(1)


def test_no_starvation():
    turns = dict(wait=_Worker.submit, rival=_Worker.submit, patience=60, close=_Worker.close, seeds=range(3))
    T.no_starvation(lambda: _Worker(queue.Queue()), **turns)
    assert "still waiting after 60 rivals ran" in _broken(
        T.no_starvation, lambda: _Worker(queue.LifoQueue()), **{**turns, "wait": _wait_at_the_bottom})
    with _raises(ValueError, "must be above the backlog"):
        T.no_starvation(lambda: None, wait=None, rival=None, patience=5)


def _wait_at_the_bottom(worker, task, rng):
    with worker.waiting.mutex:
        worker.waiting.queue.insert(0, task)
        worker.waiting.not_empty.notify()


# ------------------------------------------------------------------ finishes_within
def test_finishes_within():
    """Catches a call that never ends; an allowed refusal in time is an answer."""
    T.finishes_within(abs, ints, seconds=2)

    def refuses(x):
        raise TimeoutError
    T.finishes_within(refuses, ints, seconds=2, allowed=(TimeoutError,))
    assert "not finished after 0.2s" in _broken(T.finishes_within, lambda x: threading.Event().wait(5), ints,
                                                seconds=0.2)
