"""Retry policy and the Screener HTTP client's retry (fakes only: no network, no real sleeping)."""
from datetime import datetime, timezone

import pytest
import requests

from equity_agent.errors import NetworkError
from equity_agent.retry import RetryPolicy, call_with_retry, parse_retry_after, retryable_status
from equity_agent.screener_client import ScreenerClient


class Resp:
    def __init__(self, status=200, headers=None, text="ok"):
        self.status_code, self.headers, self.text = status, headers or {}, text


class Session:
    """Returns / raises the queued items in order, then 200."""

    def __init__(self, items):
        self.items, self.calls, self.headers = list(items), 0, {}

    def get(self, url, params=None, timeout=None):
        self.calls += 1
        item = self.items.pop(0) if self.items else Resp()
        if isinstance(item, Exception):
            raise item
        return item


def _client(tmp_path, items, **kw):
    c = ScreenerClient(cache_dir=tmp_path, session=Session(items), min_interval=0.0, **kw)
    c.sleeps = []
    c._sleep = c.sleeps.append
    c._rand = lambda: 0.0
    return c


def test_policy_backoff_is_exponential_capped_and_jittered():
    p = RetryPolicy(attempts=5, base=2.0, factor=2.0, max_delay=10.0, jitter=0.25)
    assert [p.delay(n, rand=lambda: 0.0) for n in (1, 2, 3, 4)] == [2.0, 4.0, 8.0, 10.0]
    assert p.delay(1, rand=lambda: 1.0) == pytest.approx(2.5)
    assert 2.0 <= p.delay(1) <= 2.5


def test_policy_honours_retry_after_up_to_a_cap():
    p = RetryPolicy(max_retry_after=120.0)
    assert p.delay(1, retry_after=30, rand=lambda: 0.0) == 30
    assert p.delay(1, retry_after=1, rand=lambda: 0.0) == 2.0  # never shorter than the back-off
    assert p.delay(1, retry_after=9999, rand=lambda: 0.0) == 120.0


def test_parse_retry_after_seconds_and_http_date():
    assert parse_retry_after("7") == 7.0
    assert parse_retry_after(None) is None and parse_retry_after("soon") is None
    now = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    assert parse_retry_after("Thu, 01 Jan 2026 00:00:45 GMT", now=now) == 45.0
    assert parse_retry_after("Thu, 01 Jan 2015 00:00:45 GMT", now=now) == 0.0
    assert retryable_status(429) and retryable_status(503) and not retryable_status(404)


def test_call_with_retry_bounded():
    calls, sleeps = [], []

    def fn():
        calls.append(1)
        if len(calls) < 3:
            raise NetworkError("down")
        return "ok"

    assert call_with_retry(fn, (NetworkError,), RetryPolicy(attempts=3), sleep=sleeps.append, rand=lambda: 0.0) == "ok"
    assert sleeps == [2.0, 4.0]
    calls.clear()
    with pytest.raises(NetworkError):
        call_with_retry(lambda: (_ for _ in ()).throw(NetworkError("x")), (NetworkError,), RetryPolicy(attempts=2),
                        sleep=sleeps.append)


def test_http_get_retries_connection_errors_then_succeeds(tmp_path):
    c = _client(tmp_path, [requests.ConnectionError("reset"), requests.Timeout("slow")])
    assert c._http_get("https://x/").status_code == 200
    assert c.session.calls == 3 and c.sleeps == [2.0, 4.0]


def test_http_get_honours_retry_after_on_429(tmp_path):
    c = _client(tmp_path, [Resp(429, {"Retry-After": "17"}), Resp(503)])
    assert c._http_get("https://x/").status_code == 200
    assert c.sleeps == [17.0, 4.0]


def test_http_get_gives_up_after_bounded_attempts_without_a_final_sleep(tmp_path):
    c = _client(tmp_path, [Resp(429)] * 10, retries=3)
    with pytest.raises(NetworkError) as exc:
        c._http_get("https://x/")
    assert c.session.calls == 3 and len(c.sleeps) == 2
    assert "after 3 attempt(s)" in str(exc.value) and "HTTP 429" in str(exc.value)
    assert exc.value.exit_code == 5


def test_http_get_does_not_retry_client_errors_and_policy_is_overridable(tmp_path):
    c = _client(tmp_path, [Resp(404)])
    assert c._http_get("https://x/").status_code == 404 and c.session.calls == 1
    c = _client(tmp_path, [Resp(500)] * 9)
    c.retry_policy = RetryPolicy(attempts=5, base=1.0)
    with pytest.raises(NetworkError):
        c._http_get("https://x/")
    assert c.session.calls == 5 and c.sleeps == [1.0, 2.0, 4.0, 8.0]


def test_offline_never_requests(tmp_path):
    c = _client(tmp_path, [], offline=True)
    with pytest.raises(NetworkError):
        c._http_get("https://x/")
    assert c.session.calls == 0
