"""Tool server access rules: ticker pattern, path confinement, bearer tokens, rate limit, start-up rules and the
ASGI bearer check. None of this needs the ``mcp`` package."""
import asyncio
import json
import os

import pytest

from equity_agent.filings import ALLOWED_HOSTS
from equity_agent.server.config import ConfigError, ServerConfig
from equity_agent.server.http import SCOPE_KEY, BearerAuth
from equity_agent.server.security import (MAX_BATCH_TICKERS, MAX_FILING_URLS, RateLimiter, SecurityError, TokenSet,
                                          check_batch_tickers, check_filing_urls, check_fresh_hours, check_size,
                                          check_ticker, confine, normalise_ticker, normalise_token_id, parse_tokens,
                                          token_id, token_workspace)

TOKEN = "test-token-0123456789abcdef"
OTHER = "other-token-0123456789abcdef"


# --------------------------------------------------------------------------- #
# ticker
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("raw, want", [
    ("TATATECH", "TATATECH"), (" tatatech\n", "TATATECH"), ("tcs.ns", "TCS"), ("RELIANCE.BO", "RELIANCE"),
    ("M&M", "M&M"), ("BAJAJ-AUTO", "BAJAJ-AUTO"), ("MCDOWELL-N", "MCDOWELL-N"), ("3MINDIA", "3MINDIA"),
    ("A" * 20, "A" * 20),
])
def test_ticker_accepted(raw, want):
    assert normalise_ticker(raw) == want


@pytest.mark.parametrize("raw", [
    "", " ", "A" * 21, "../etc/passwd", "..", "A..B", "A/B", "A\\B", "TCS/../X", ".HIDDEN", "-RENDER", "--refresh",
    "_X", "TC S", "TC\nS", "TCS\x00", "TCS;ls", "TCS$(id)", "TCS%2F", "TCS.", "ÀBC", "tcs/", None, 123,
    ["TCS"],
])
def test_ticker_rejected(raw):
    with pytest.raises(SecurityError) as exc:
        normalise_ticker(raw)
    assert exc.value.code == "invalid_ticker"
    assert check_ticker is normalise_ticker


def test_filing_urls_accepted():
    assert check_filing_urls(None) == []
    assert check_filing_urls([]) == []
    urls = [f"https://{host}/corporate/xbrl/INDAS_{i}.xml" for i, host in enumerate(ALLOWED_HOSTS)]
    assert check_filing_urls(urls + [urls[0]]) == urls  # deduplicated preserving order
    upper = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/RESULT_1.XML"
    assert check_filing_urls([f"  {upper}  "]) == [upper]
    ten = [f"https://nsearchives.nseindia.com/corporate/xbrl/f{i}.xml" for i in range(MAX_FILING_URLS)]
    assert len(check_filing_urls(ten)) == MAX_FILING_URLS


@pytest.mark.parametrize("bad", [
    "https://nsearchives.nseindia.com/corporate/xbrl/a.xml",  # bare string instead of list
    123,
    {"url": "https://nsearchives.nseindia.com/a.xml"},
    [f"https://nsearchives.nseindia.com/corporate/xbrl/f{i}.xml" for i in range(MAX_FILING_URLS + 1)],
    [None],
    [123],
    [""],
    ["   "],
    ["http://nsearchives.nseindia.com/corporate/xbrl/a.xml"],  # plain HTTP
    ["file:///etc/passwd.xml"],
    ["/etc/passwd.xml"],
    ["tests/fixtures/filings/TATATECH/x.xml"],
    ["--render"],
    ["--fetch-filing=https://nsearchives.nseindia.com/a.xml"],
    ["-x.xml"],
    ["https://evil.example.com/corporate/xbrl/a.xml"],
    ["https://nsearchives.nseindia.com.evil.com/a.xml"],
    ["https://127.0.0.1/a.xml"],
    ["https://user@nsearchives.nseindia.com/corporate/a.xml"],
    ["https://nsearchives.nseindia.com@evil.com/a.xml"],
    ["https://nsearchives.nseindia.com:8443/corporate/a.xml"],
    ["https://nsearchives.nseindia.com/corporate/a.xml?download=1"],
    ["https://nsearchives.nseindia.com/corporate/a.xml#sec"],
    ["https://nsearchives.nseindia.com/corporate/../secret.xml"],
    ["https://nsearchives.nseindia.com/./a.xml"],
    ["https://nsearchives.nseindia.com/corporate/a.pdf"],
    ["https://nsearchives.nseindia.com/corporate/.xml"],
    ["https://nsearchives.nseindia.com/corporate/a b.xml"],
    ["https://nsearchives.nseindia.com/corporate/a.xml\n--render"],
    ["https://nsearchives.nseindia.com/corporate/a.xml\x00"],
])
def test_filing_urls_rejected(bad):
    with pytest.raises(SecurityError) as exc:
        check_filing_urls(bad)
    assert exc.value.code == "invalid_filing_url"


def test_batch_tickers_and_fresh_hours_validation():
    assert check_batch_tickers(["tcs.ns", "TATATECH", "TCS", "m&m.bo"]) == ["TCS", "TATATECH", "M&M"]
    fifty = [f"SYM{i}" for i in range(MAX_BATCH_TICKERS)]
    assert len(check_batch_tickers(fifty)) == MAX_BATCH_TICKERS
    for bad in (None, "", "TCS", "TCS,INFY", b"TCS", 123, {}, [],
                [f"SYM{i}" for i in range(MAX_BATCH_TICKERS + 1)],
                ["TCS"] * (MAX_BATCH_TICKERS + 1),
                ["TCS", "../etc/passwd"], ["TCS", "--refresh"], ["TCS", None]):
        with pytest.raises(SecurityError) as exc:
            check_batch_tickers(bad)
        assert exc.value.code == "invalid_ticker"

    assert check_fresh_hours(0) == 0.0
    assert check_fresh_hours(24) == 24.0
    assert check_fresh_hours(12.5) == 12.5
    for bad_fh in (True, False, -0.01, -24, float("nan"), float("inf"), float("-inf"), "24", None):
        with pytest.raises(SecurityError) as exc:
            check_fresh_hours(bad_fh)
        assert exc.value.code == "invalid_argument"


# --------------------------------------------------------------------------- #
# paths
# --------------------------------------------------------------------------- #
def test_confine_keeps_paths_inside(tmp_path):
    base = tmp_path / "out"
    base.mkdir()
    assert confine(base, "TCS_summary.json") == base.resolve() / "TCS_summary.json"
    assert confine(base, "history", "TCS.jsonl") == base.resolve() / "history" / "TCS.jsonl"
    assert confine(base) == base.resolve()
    assert confine(base, "a/../b.json") == base.resolve() / "b.json"


@pytest.mark.parametrize("parts", [("..",), ("../x.json",), ("a", "..", "..", "x"), ("/etc/passwd",),
                                   ("history/../../x",), ("x\x00y",)])
def test_confine_rejects_escapes(tmp_path, parts):
    base = tmp_path / "out"
    base.mkdir()
    with pytest.raises(SecurityError) as exc:
        confine(base, *parts)
    assert exc.value.code == "path_not_allowed"


def test_confine_rejects_symlink_out(tmp_path):
    base = tmp_path / "out"
    base.mkdir()
    secret = tmp_path / "secret.json"
    secret.write_text("{}")
    link = base / "TCS_summary.json"
    try:
        os.symlink(secret, link)
    except (OSError, NotImplementedError):  # no symlink right on this platform: nothing to escape through
        return
    with pytest.raises(SecurityError):
        confine(base, "TCS_summary.json")


def test_sibling_directory_with_same_prefix_is_outside(tmp_path):
    base = tmp_path / "out"
    base.mkdir()
    (tmp_path / "out2").mkdir()
    with pytest.raises(SecurityError):
        confine(base, "../out2/x.json")


# --------------------------------------------------------------------------- #
# tokens
# --------------------------------------------------------------------------- #
def test_token_check():
    ts = TokenSet([TOKEN, OTHER])
    assert ts.identify(TOKEN) == token_id(TOKEN)
    assert ts.identify(OTHER) == token_id(OTHER) != token_id(TOKEN)
    for bad in (None, "", TOKEN[:-1], TOKEN + "x", TOKEN.upper(), "x"):
        assert ts.identify(bad) is None
    assert ts.identify_header(f"Bearer {TOKEN}") == token_id(TOKEN)
    assert ts.identify_header(f"bearer {TOKEN}") == token_id(TOKEN)
    for bad in (None, "", TOKEN, f"Basic {TOKEN}", "Bearer", "Bearer ", f"Bearer {TOKEN} extra"):
        assert ts.identify_header(bad) is None
    assert TOKEN not in token_id(TOKEN)


def test_token_comparison_is_constant_time(monkeypatch):
    import equity_agent.server.security as sec

    calls = []
    real = sec.hmac.compare_digest
    monkeypatch.setattr(sec.hmac, "compare_digest", lambda a, b: calls.append((len(a), len(b))) or real(a, b))
    ts = TokenSet([TOKEN, OTHER])
    assert ts.identify(TOKEN) is not None  # a match on the first token still checks the second
    assert ts.identify("short") is None
    assert calls == [(32, 32)] * 4  # every token every time, on equal-length digests


def test_token_set_rules():
    with pytest.raises(ValueError):
        TokenSet([])
    with pytest.raises(ValueError, match="at least 16"):
        TokenSet(["short"])
    for low_entropy in ("a" * 24, "ab" * 12, "1234567" * 3):
        with pytest.raises(ValueError, match="distinct|entropy|variety"):
            TokenSet([low_entropy])
    assert len(TokenSet(["01234567" * 2])) == 1  # 8 distinct chars and >= 16 length
    assert parse_tokens(f" {TOKEN} , {OTHER},, ") == (TOKEN, OTHER)
    assert parse_tokens(None) == ()


def test_token_workspace_confines_and_normalises(tmp_path):
    base = tmp_path / "out"
    base.mkdir()
    tid = token_id(TOKEN)
    assert tid.startswith("tok-") and len(tid) == 16
    assert normalise_token_id(None) == "default"
    assert normalise_token_id("") == "default"
    assert normalise_token_id(tid) == tid
    assert token_workspace(base, tid) == base.resolve() / tid
    assert token_workspace(base, None) == base.resolve() / "default"
    for bad in ("../evil", "a/b", "a\\b", ".jobs", ".hidden", "..", "history", "a\x00b", 123):
        with pytest.raises(SecurityError) as exc:
            token_workspace(base, bad)
        assert exc.value.code == "path_not_allowed"


def test_size_cap():
    assert check_size("narrative", "abc", 3) == 3
    with pytest.raises(SecurityError) as exc:
        check_size("narrative", "abcd", 3)
    assert exc.value.code == "content_too_large"
    with pytest.raises(SecurityError):
        check_size("narrative", "é" * 2, 3)  # bytes, not characters


# --------------------------------------------------------------------------- #
# rate limit
# --------------------------------------------------------------------------- #
def test_rate_limit_sliding_window_per_key():
    now = [1000.0]
    rl = RateLimiter(2, 60, clock=lambda: now[0])
    rl.hit("a")
    rl.hit("a")
    with pytest.raises(SecurityError) as exc:
        rl.hit("a")
    assert exc.value.code == "rate_limited" and exc.value.extra["retry_after"] == 60
    assert rl.retry_after("a") == pytest.approx(60)
    rl.hit("b")  # another token has its own allowance
    now[0] += 59
    with pytest.raises(SecurityError):
        rl.hit("a")
    now[0] += 1.5
    assert rl.retry_after("a") == 0
    rl.hit("a")


# --------------------------------------------------------------------------- #
# start-up rules
# --------------------------------------------------------------------------- #
def _cfg(tmp_path, **kw):
    kw.setdefault("tokens", (TOKEN,))
    return ServerConfig(output_dir=tmp_path / "out", cache_dir=tmp_path / "cache", **kw)


def test_refuses_to_start_without_token(tmp_path):
    with pytest.raises(ConfigError, match="EQUITY_AGENT_SERVER_TOKEN"):
        _cfg(tmp_path, tokens=()).validate()
    with pytest.raises(ConfigError, match="at least 16"):
        _cfg(tmp_path, tokens=("short",)).validate()
    with pytest.raises(ConfigError, match="distinct|entropy|variety"):
        _cfg(tmp_path, tokens=("a" * 24,)).validate()
    with pytest.raises(ConfigError):
        ServerConfig.from_env({"EQUITY_AGENT_OUTPUT_DIR": str(tmp_path)}).validate()


def test_plain_http_only_on_loopback_or_behind_proxy(tmp_path):
    assert _cfg(tmp_path).validate().host == "127.0.0.1"
    for host in ("localhost", "127.0.0.1", "::1"):
        _cfg(tmp_path, host=host).validate()
    for host in ("0.0.0.0", "192.168.1.5", "example.com", "::"):
        with pytest.raises(ConfigError, match="plain HTTP"):
            _cfg(tmp_path, host=host).validate()
        assert _cfg(tmp_path, host=host, behind_tls_proxy=True).validate().scheme == "http"


def test_tls_needs_cert_and_key(tmp_path):
    cert, key = tmp_path / "c.pem", tmp_path / "k.pem"
    with pytest.raises(ConfigError, match="both"):
        _cfg(tmp_path, host="0.0.0.0", tls_cert=str(cert)).validate()
    with pytest.raises(ConfigError, match="not found"):
        _cfg(tmp_path, host="0.0.0.0", tls_cert=str(cert), tls_key=str(key)).validate()
    cert.write_text("x")
    key.write_text("x")
    cfg = _cfg(tmp_path, host="0.0.0.0", tls_cert=str(cert), tls_key=str(key)).validate()
    assert cfg.tls and cfg.scheme == "https"


def test_config_from_env_and_flags(tmp_path):
    env = {"EQUITY_AGENT_SERVER_TOKEN": f"{TOKEN},{OTHER}", "EQUITY_AGENT_SERVER_PORT": "9001",
           "EQUITY_AGENT_OUTPUT_DIR": str(tmp_path / "o"), "EQUITY_AGENT_CACHE_DIR": str(tmp_path / "c"),
           "EQUITY_AGENT_SERVER_OFFLINE": "1", "EQUITY_AGENT_SERVER_RATE_LIMIT": "3",
           "EQUITY_AGENT_SERVER_BEHIND_TLS_PROXY": "true", "EQUITY_AGENT_SERVER_HOST": "0.0.0.0",
           "EQUITY_AGENT_SERVER_ALLOWED_HOSTS": "a.example, b.example"}
    cfg = ServerConfig.from_env(env, port=None, host=None).validate()
    assert (cfg.port, cfg.offline, cfg.rate_limit, cfg.behind_tls_proxy) == (9001, True, 3, True)
    assert cfg.tokens == (TOKEN, OTHER) and cfg.allowed_hosts == ("a.example", "b.example")
    assert cfg.output_dir == (tmp_path / "o").resolve() and cfg.output_dir.is_dir() and cfg.cache_dir.is_dir()
    assert cfg.max_file_bytes == 1_048_576 and cfg.proxy_ips == "127.0.0.1"
    assert cfg.max_request_bytes == 2 * cfg.max_input_bytes + 65536
    assert (cfg.max_validates_per_hour, cfg.max_queued_per_token, cfg.max_queued) == (120, 5, 10)
    cfg_proxy = ServerConfig.from_env({**env, "EQUITY_AGENT_SERVER_PROXY_IPS": "10.0.0.1, 172.17.0.0/16"}).validate()
    assert cfg_proxy.proxy_ips == "10.0.0.1, 172.17.0.0/16"
    assert ServerConfig.from_env(env, proxy_ips="192.168.1.1").proxy_ips == "192.168.1.1"
    with pytest.raises(ConfigError, match="proxy_ips"):
        _cfg(tmp_path, proxy_ips="   ").validate()
    cfg_limits = ServerConfig.from_env({
        **env,
        "EQUITY_AGENT_SERVER_MAX_VALIDATES_PER_HOUR": "45",
        "EQUITY_AGENT_SERVER_MAX_QUEUED_PER_TOKEN": "2",
        "EQUITY_AGENT_SERVER_MAX_QUEUED": "4",
    }).validate()
    assert (cfg_limits.max_validates_per_hour, cfg_limits.max_queued_per_token, cfg_limits.max_queued) == (45, 2, 4)
    for bad_kw in ({"max_validates_per_hour": 0}, {"max_queued_per_token": 0}, {"max_queued": 0}):
        with pytest.raises(ConfigError):
            _cfg(tmp_path, **bad_kw).validate()
    cfg_in = ServerConfig.from_env({**env, "EQUITY_AGENT_SERVER_MAX_INPUT_BYTES": "1000"}).validate()
    assert cfg_in.max_request_bytes == 2 * 1000 + 65536
    cfg_req = ServerConfig.from_env({**env, "EQUITY_AGENT_SERVER_MAX_REQUEST_BYTES": "4096"}).validate()
    assert cfg_req.max_request_bytes == 4096
    assert ServerConfig.from_env(env, max_request_bytes=8192).max_request_bytes == 8192
    with pytest.raises(ConfigError):
        _cfg(tmp_path, max_request_bytes=0).validate()
    assert ServerConfig.from_env(env, port=9002).port == 9002  # a flag wins over the environment
    with pytest.raises(ConfigError):
        ServerConfig.from_env({**env, "EQUITY_AGENT_SERVER_PORT": "abc"})


# --------------------------------------------------------------------------- #
# ASGI bearer check and download route
# --------------------------------------------------------------------------- #
def _request(app, path, token=None, method="GET", scheme="Bearer"):
    seen = {}

    async def inner(scope, receive, send):
        seen["token_id"] = scope.get(SCOPE_KEY)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"inner"})

    headers = [(b"authorization", f"{scheme} {token}".encode())] if token is not None else []
    scope = {"type": "http", "method": method, "path": path, "headers": headers}
    sent = []

    async def send(msg):
        sent.append(msg)

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    asyncio.run(app(inner)(scope, receive, send))
    status = sent[0]["status"]
    body = b"".join(m.get("body", b"") for m in sent[1:])
    return status, dict(sent[0]["headers"]), body, seen


@pytest.fixture()
def out(tmp_path):
    d = tmp_path / "out"
    ws = d / token_id(TOKEN)
    (ws / "history").mkdir(parents=True)
    (ws / "TCS_summary.json").write_text('{"status": "ok"}')
    (ws / "TCS_analyst_inputs.draft.json").write_text('{"draft": true, "symbol": "TCS"}')
    (ws / "TCS_Equity_Research_Report.pdf").write_bytes(b"%PDF-" + b"x" * 200_000)
    (ws / "coverage.json").write_text('{"schema": 1, "owner": "tok1"}')
    (ws / "coverage.xlsx").write_bytes(b"PK\x03\x04batch-xlsx")
    (ws / "coverage.pdf").write_bytes(b"%PDF-batch-pdf")
    (ws / "TCS_private_notes.txt").write_text("not an output file")
    (ws / ".jobs").mkdir()
    (ws / ".jobs" / "abc.json").write_text("{}")
    other_ws = d / token_id(OTHER)
    other_ws.mkdir(parents=True)
    (other_ws / "TCS_summary.json").write_text('{"status": "other_secret"}')
    (other_ws / "coverage.json").write_text('{"schema": 1, "owner": "tok2"}')
    (tmp_path / "secret.txt").write_text("secret")
    return d


def test_every_request_needs_the_token(out):
    app = lambda inner: BearerAuth(inner, TokenSet([TOKEN]), output_dir=out)  # noqa: E731
    for path in ("/mcp", "/files/TCS/summary", "/", "/anything"):
        for token, scheme in ((None, "Bearer"), ("wrong-token-0123456789", "Bearer"), (TOKEN, "Basic"), ("", "Bearer")):
            status, headers, body, seen = _request(app, path, token, scheme=scheme)
            assert status == 401 and seen == {}, (path, token)  # the wrapped app is never reached
            assert headers[b"www-authenticate"].startswith(b"Bearer")
            assert TOKEN.encode() not in body
    status, _, body, seen = _request(app, "/mcp", TOKEN, method="POST")
    assert (status, body) == (200, b"inner") and seen["token_id"] == token_id(TOKEN)


def test_health_route_needs_no_token_and_says_nothing(out):
    app = lambda inner: BearerAuth(inner, TokenSet([TOKEN]), output_dir=out)  # noqa: E731
    status, _, body, seen = _request(app, "/healthz")
    assert status == 200 and json.loads(body) == {"status": "ok"} and seen == {}


def test_download_route_serves_only_output_files(out, monkeypatch):
    import equity_agent.server.http as http_mod

    to_thread_calls = []
    real_to_thread = http_mod.asyncio.to_thread

    async def tracked_to_thread(func, /, *args, **kwargs):
        to_thread_calls.append(getattr(func, "__name__", str(func)))
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(http_mod.asyncio, "to_thread", tracked_to_thread)
    ws = out / token_id(TOKEN)
    app = lambda inner: BearerAuth(inner, TokenSet([TOKEN, OTHER]), output_dir=out)  # noqa: E731
    status, headers, body, _ = _request(app, "/files/TCS/pdf", TOKEN)
    assert status == 200 and body == (ws / "TCS_Equity_Research_Report.pdf").read_bytes()
    assert headers[b"content-type"] == b"application/pdf" and headers[b"content-length"] == str(len(body)).encode()
    assert headers[b"cache-control"] == b"no-store"
    assert headers[b"content-disposition"] == b'attachment; filename="TCS_Equity_Research_Report.pdf"'
    assert headers[b"x-content-type-options"] == b"nosniff"
    assert {"_resolve_download", "open", "read", "close"} <= set(to_thread_calls)
    assert to_thread_calls.count("read") >= 4  # 200 KB+ streamed in 64 KiB worker-thread chunks
    status, _, body, _ = _request(app, "/files/tcs/TCS_summary.json", TOKEN)  # by file name; ticker is normalised
    assert status == 200 and json.loads(body) == {"status": "ok"}
    status, _, body, _ = _request(app, "/files/TCS/analyst_inputs_draft", TOKEN)
    assert status == 200 and json.loads(body) == {"draft": True, "symbol": "TCS"}
    assert _request(app, "/files/TCS/analyst_inputs_draft", OTHER)[0] == 404
    # OTHER cannot download TOKEN's PDF, and gets only OTHER's own TCS_summary.json
    status, _, body, _ = _request(app, "/files/TCS/pdf", OTHER)
    assert status == 404 and b"%PDF" not in body
    status, _, body, _ = _request(app, "/files/TCS/summary", OTHER)
    assert status == 200 and json.loads(body) == {"status": "other_secret"}
    status, headers, body, _ = _request(app, "/files/TCS/pdf", TOKEN, method="HEAD")
    assert status == 200 and body == b"" and int(headers[b"content-length"]) > 200_000
    for path in ("/files/TCS/TCS_private_notes.txt", "/files/TCS/../secret.txt", "/files/TCS/..%2Fsecret.txt",
                 "/files/TCS/.jobs/abc.json", "/files/TCS/excel", "/files/TCS/", "/files/TCS", "/files/TCS/pdf/x",
                 "/files/../TCS/pdf", "/files/..%2F/pdf", "/files/TCS//etc/passwd", "/files/NOPE/pdf",
                 f"/files/../{token_id(OTHER)}/TCS_summary.json"):
        status, _, body, _ = _request(app, path, TOKEN)
        assert status in (400, 404), path
        assert b"secret" not in body and b"not an output file" not in body and b"other_secret" not in body
    assert _request(app, "/files/TCS/pdf", TOKEN, method="POST")[0] == 405
    assert _request(app, "/files/TCS/pdf")[0] == 401


def test_batch_download_route_is_confined_and_per_token(out):
    ws = out / token_id(TOKEN)
    app = lambda inner: BearerAuth(inner, TokenSet([TOKEN, OTHER]), output_dir=out)  # noqa: E731
    status, headers, body, _ = _request(app, "/files/_batch/coverage_json", TOKEN)
    assert status == 200 and json.loads(body) == {"schema": 1, "owner": "tok1"}
    assert headers[b"content-type"] == b"application/json"
    status, headers, body, _ = _request(app, "/files/_batch/coverage_excel", TOKEN)
    assert status == 200 and body == (ws / "coverage.xlsx").read_bytes()
    assert b"spreadsheetml" in headers[b"content-type"]
    status, headers, body, _ = _request(app, "/files/_batch/coverage_pdf", TOKEN)
    assert status == 200 and body == (ws / "coverage.pdf").read_bytes()
    assert headers[b"content-type"] == b"application/pdf"
    status, headers, body, _ = _request(app, "/files/_batch/coverage_pdf", TOKEN, method="HEAD")
    assert status == 200 and body == b"" and int(headers[b"content-length"]) == len(b"%PDF-batch-pdf")
    # Cross-token isolation: OTHER sees only OTHER's coverage.json and 404s on TOKEN's coverage_pdf / coverage_excel
    status, _, body, _ = _request(app, "/files/_batch/coverage_json", OTHER)
    assert status == 200 and json.loads(body) == {"schema": 1, "owner": "tok2"}
    assert _request(app, "/files/_batch/coverage_pdf", OTHER)[0] == 404
    assert _request(app, "/files/_batch/coverage_excel", OTHER)[0] == 404
    # Auth, method, and strict key allow-list on /files/_batch/<key>
    assert _request(app, "/files/_batch/coverage_json")[0] == 401
    assert _request(app, "/files/_batch/coverage_json", TOKEN, method="POST")[0] == 405
    for bad_path in ("/files/_batch/coverage.json", "/files/_batch/TCS_summary.json", "/files/_batch/../secret.txt",
                     "/files/_batch/.jobs/abc.json", "/files/_batch/", "/files/_batch",
                     "/files/_BATCH/coverage_json", f"/files/_batch/../{token_id(OTHER)}/coverage.json"):
        status, _, body, _ = _request(app, bad_path, TOKEN)
        assert status in (400, 404), bad_path
        assert b"secret" not in body and b"tok2" not in body


def test_request_body_limit_checks_content_length_and_streaming_chunks(out):
    def run_asgi(headers, chunks, max_request_bytes=100, catch_in_inner=False):
        seen = {"entered": False, "reads": 0, "parsed": False}
        idx = [0]

        async def inner(scope, receive, send):
            seen["entered"] = True
            buf = bytearray()
            try:
                while True:
                    msg = await receive()
                    buf.extend(msg.get("body") or b"")
                    if not msg.get("more_body", False):
                        break
            except Exception:
                if catch_in_inner:
                    # Simulate Starlette's ServerErrorMiddleware attempting to emit a 500 before re-raising
                    await send({"type": "http.response.start", "status": 500, "headers": []})
                    await send({"type": "http.response.body", "body": b"Internal Server Error"})
                raise
            seen["parsed"] = True
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": bytes(buf)})

        async def receive():
            seen["reads"] += 1
            if idx[0] >= len(chunks):
                return {"type": "http.request", "body": b"", "more_body": False}
            body, more = chunks[idx[0]]
            idx[0] += 1
            return {"type": "http.request", "body": body, "more_body": more}

        sent = []

        async def send(msg):
            sent.append(msg)

        auth = [(b"authorization", f"Bearer {TOKEN}".encode())] + list(headers)
        scope = {"type": "http", "method": "POST", "path": "/mcp", "headers": auth}
        app = BearerAuth(inner, TokenSet([TOKEN]), output_dir=out, max_request_bytes=max_request_bytes)
        asyncio.run(app(scope, receive, send))
        starts = [m for m in sent if m["type"] == "http.response.start"]
        assert len(starts) == 1  # never double http.response.start
        body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return starts[0]["status"], body, seen

    # 1. Malformed Content-Length -> 400 before invoking downstream app
    for bad_hdrs in (
        [(b"content-length", b"abc")],
        [(b"content-length", b"-5")],
        [(b"content-length", b"1_000")],
        [(b"content-length", b"10, 20")],
        [(b"content-length", b"10"), (b"content-length", b"20")],
    ):
        status, body, seen = run_asgi(bad_hdrs, [(b"{}", False)])
        assert status == 400 and not seen["entered"] and seen["reads"] == 0
        assert json.loads(body)["ok"] is False

    # 2. Oversized Content-Length -> 413 immediately without invoking downstream app or reading body
    status, body, seen = run_asgi([(b"content-length", b"101")], [(b"x" * 101, False)], max_request_bytes=100)
    assert status == 413 and not seen["entered"] and seen["reads"] == 0
    payload = json.loads(body)
    assert payload["ok"] is False and payload["error"] == "request_too_large"

    # 3. Chunked / no Content-Length exceeding cap -> aborts further chunk reads and returns clean 413
    chunks = [(b"a" * 60, True), (b"b" * 60, True), (b"c" * 60, False)]
    for catch_in_inner in (False, True):
        status, body, seen = run_asgi([], chunks, max_request_bytes=100, catch_in_inner=catch_in_inner)
        assert status == 413 and seen["entered"] and not seen["parsed"] and seen["reads"] == 2
        payload = json.loads(body)
        assert payload["ok"] is False and payload["error"] == "request_too_large"

    # 4. Inaccurate small Content-Length with larger streaming body -> still caught by receive byte counter
    status, body, seen = run_asgi([(b"content-length", b"10")], [(b"x" * 101, False)], max_request_bytes=100)
    assert status == 413 and not seen["parsed"] and json.loads(body)["error"] == "request_too_large"

    # 5. Within limit -> passes through cleanly
    status, body, seen = run_asgi([(b"content-length", b"50")], [(b"x" * 25, True), (b"y" * 25, False)],
                                  max_request_bytes=100)
    assert status == 200 and seen["parsed"] and body == b"x" * 25 + b"y" * 25
