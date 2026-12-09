"""Retry with exponential backoff for temporary errors (429, 5xx, timeouts)."""
from __future__ import annotations

import random
import time
from typing import Callable, Optional, TypeVar

T = TypeVar("T")


class TemporaryError(Exception):
    """Worth retrying: rate limit, server error, network hiccup."""

    def __init__(self, message: str, retry_after: Optional[float] = None, status: Optional[int] = None):
        super().__init__(message)
        self.retry_after = retry_after
        self.status = status


class PermanentError(Exception):
    """Not worth retrying: bad data, missing permission, bad credentials."""

    def __init__(self, message: str, code: Optional[str] = None):
        super().__init__(message)
        self.code = code


class RetriesExhausted(Exception):
    def __init__(self, message: str, attempts: int, last: Exception):
        super().__init__(message)
        self.attempts = attempts
        self.last = last


def with_retry(
    fn: Callable[[], T],
    what: str,
    max_attempts: int = 4,
    base_delay: float = 1.0,
    max_delay: float = 20.0,
    on_retry: Optional[Callable[[str, int, float, Exception], None]] = None,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Call fn(); on TemporaryError wait 1s, 2s, 4s ... (+ jitter, or the
    server's Retry-After) and try again, up to max_attempts in total."""
    attempt = 0
    while True:
        attempt += 1
        try:
            return fn()
        except TemporaryError as e:
            if attempt >= max_attempts:
                raise RetriesExhausted(f"{what}: gave up after {attempt} attempts ({e})", attempt, e) from e
            delay = e.retry_after if e.retry_after is not None else base_delay * (2 ** (attempt - 1))
            delay = min(max_delay, delay) + random.uniform(0, 0.25 * base_delay)
            if on_retry:
                on_retry(what, attempt, delay, e)
            sleep(delay)
