"""Retry with exponential back-off and jitter for network requests (standard library only).

Used by ``ScreenerClient._http_get`` (every Screener request) and by the batch runner's ticker-level retry. A
policy bounds the number of attempts; the wait after attempt ``n`` is ``base * factor ** (n - 1)`` capped at
``max_delay``, plus up to ``jitter`` of itself (so parallel processes do not retry in step). A ``Retry-After``
response header (seconds or an HTTP date) replaces the computed wait when it is longer, up to
``max_retry_after``. Sleeping and the random source are injectable, so tests never wait.
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable, Optional

RETRY_STATUS = (429,)  # plus every 5xx


@dataclass(frozen=True)
class RetryPolicy:
    attempts: int = 3  # total tries, the first one included
    base: float = 2.0  # seconds before the second try
    factor: float = 2.0
    max_delay: float = 60.0
    jitter: float = 0.25  # up to +25% of the wait, drawn uniformly
    max_retry_after: float = 120.0  # a longer Retry-After is cut to this

    def delay(self, attempt: int, retry_after: Optional[float] = None,
              rand: Callable[[], float] = random.random) -> float:
        """Seconds to wait after failed attempt ``attempt`` (1-based)."""
        wait = min(self.base * self.factor ** max(0, attempt - 1), self.max_delay)
        wait += wait * self.jitter * rand()
        if retry_after is not None and retry_after > 0:
            wait = max(wait, min(float(retry_after), self.max_retry_after))
        return wait


DEFAULT_POLICY = RetryPolicy()


def retryable_status(status: int) -> bool:
    return status in RETRY_STATUS or status >= 500


def parse_retry_after(value, now: Optional[datetime] = None) -> Optional[float]:
    """Seconds asked for by a ``Retry-After`` header: a number of seconds or an HTTP date. None when absent or
    unreadable; never negative."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - (now or datetime.now(timezone.utc))).total_seconds())


def response_retry_after(resp) -> Optional[float]:
    """``Retry-After`` of a requests-style response (anything with ``headers``), in seconds."""
    headers = getattr(resp, "headers", None) or {}
    try:
        return parse_retry_after(headers.get("Retry-After"))
    except AttributeError:
        return None


def call_with_retry(fn: Callable[[], object], retry_on: tuple, policy: RetryPolicy = DEFAULT_POLICY,
                    sleep: Callable[[float], None] = time.sleep, rand: Callable[[], float] = random.random,
                    on_retry: Optional[Callable[[int, BaseException, float], None]] = None):
    """Call ``fn`` until it succeeds or ``policy.attempts`` tries raised one of ``retry_on``; the last error is
    re-raised. An exception may carry ``retry_after`` (seconds)."""
    attempt = 0
    while True:
        attempt += 1
        try:
            return fn()
        except retry_on as exc:
            if attempt >= policy.attempts:
                raise
            wait = policy.delay(attempt, getattr(exc, "retry_after", None), rand)
            if on_retry is not None:
                on_retry(attempt, exc, wait)
            sleep(wait)
