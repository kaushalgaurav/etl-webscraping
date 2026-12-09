"""Remember expensive reads for the length of one piece of work (one chat turn).

The assistant may add up several figures in one reply; each lookup used to read
the survey's whole merged table again. Inside `active()` a read is done once and
reused; outside it nothing is remembered, so other callers behave as before.
"""
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

_memo: ContextVar[dict | None] = ContextVar("turn_cache", default=None)


@contextmanager
def active() -> Iterator[None]:
    token = _memo.set({})
    try:
        yield
    finally:
        _memo.reset(token)


def is_active() -> bool:
    return _memo.get() is not None


def remember(key: tuple, load: Callable[[], Any]) -> Any:
    """`load()` once per key while active (a failed load is not remembered)."""
    memo = _memo.get()
    if memo is None:
        return load()
    if key not in memo:
        memo[key] = load()
    return memo[key]
