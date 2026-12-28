"""The thin MCP layer, over real HTTP: a uvicorn server on a loopback port and the SDK's streamable-HTTP client.
Covers the bearer check on the MCP endpoint, the eight registered tools and full report + batch flows made only
through tool calls. Needs the optional ``mcp`` package (requirements.txt installs it; the engine does not need it)."""
import asyncio
import base64
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("mcp", reason="the optional 'mcp' package (tool server) is not installed")

from equity_agent.server.app import build_app, main  # noqa: E402
from equity_agent.server.config import ServerConfig  # noqa: E402

pytestmark = pytest.mark.filterwarnings("ignore:Use `streamable_http_client` instead:DeprecationWarning")

from coverage_helpers import INSURER, rejected_cache  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
# the industrial fixtures plus a synthetic insurer, the company type that is still rejected with exit 3
FIXTURES = rejected_cache()
AGENT = ROOT / "tests" / "fixtures" / "agent"
TOKEN = "test-token-0123456789abcdef"
TOOLS = {"start_draft", "start_render", "start_batch", "job_status", "get_research_pack", "validate_inputs",
         "get_summary_and_files", "get_batch_coverage"}


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    import uvicorn

    cfg = ServerConfig(tokens=(TOKEN,), output_dir=tmp_path_factory.mktemp("server_mcp") / "out", cache_dir=FIXTURES,
                       offline=True, rate_limit=100).validate()
    app, service = build_app(cfg)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    thread = threading.Thread(target=lambda: srv.run(sockets=[sock]), daemon=True)
    thread.start()
    end = time.time() + 20
    while not srv.started and time.time() < end:
        time.sleep(0.02)
    assert srv.started
    yield f"http://127.0.0.1:{port}", service
    srv.should_exit = True
    thread.join(20)
    service.jobs.shutdown()


def _http(url, token=None, method="GET", body=None):
    req = urllib.request.Request(url, method=method, data=body)
    req.add_header("Accept", "application/json, text/event-stream")
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _session(base, fn, token=TOKEN):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async def go():
        async with streamablehttp_client(f"{base}/mcp", headers={"Authorization": f"Bearer {token}"}) as (r, w, _):
            async with ClientSession(r, w) as session:
                await session.initialize()
                return await fn(session)

    return asyncio.run(go())


async def _call(session, name, **args):
    result = await session.call_tool(name, args)
    payload = json.loads(result.content[0].text)
    if payload.get("ok") is False:
        assert result.isError is True, (name, payload, result)
    else:
        assert not result.isError, (name, payload, result)
    return payload


def test_mcp_endpoint_refuses_requests_without_the_token(server):
    base, _ = server
    init = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                       "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                                  "clientInfo": {"name": "t", "version": "0"}}}).encode()
    for token in (None, "wrong-token-0123456789abcdef"):
        status, body = _http(f"{base}/mcp", token, "POST", init)
        assert status == 401 and b"unauthorized" in body
        assert _http(f"{base}/files/TATATECH/pdf", token)[0] == 401
    status, body = _http(f"{base}/mcp", TOKEN, "POST", init)
    assert status == 200 and b"equity-research-agent" in body
    assert _http(f"{base}/healthz") == (200, b'{"status": "ok"}')


def test_eight_tools_are_listed(server):
    base, _ = server

    async def fn(session):
        return await session.list_tools()

    tools = {t.name: t for t in _session(base, fn).tools}
    assert len(tools) == 8 and set(tools) == TOOLS
    for tool in tools.values():
        assert tool.description and "ctx" not in tool.inputSchema.get("properties", {})
    assert set(tools["start_draft"].inputSchema["properties"]) == {"ticker", "refresh", "filing_urls", "pptx"}
    assert tools["start_draft"].inputSchema["required"] == ["ticker"]
    assert set(tools["start_render"].inputSchema["properties"]) == {"ticker", "narrative", "analyst_inputs", "pptx"}
    assert tools["start_render"].inputSchema["required"] == ["ticker", "narrative"]
    assert set(tools["start_batch"].inputSchema["properties"]) == {
        "tickers", "refresh", "refresh_if_new_results", "fresh_hours", "sector_report",
    }
    assert tools["start_batch"].inputSchema["required"] == ["tickers"]
    assert set(tools["get_batch_coverage"].inputSchema["properties"]) == {"include_content"}
    for tool_name in ("start_render", "validate_inputs"):
        props = tools[tool_name].inputSchema["properties"]
        for param in ("narrative", "analyst_inputs"):
            schema = props[param]
            assert schema != {} and "anyOf" in schema, (tool_name, param, schema)
            advertised = {branch.get("type") for branch in schema["anyOf"]}
            assert {"object", "string"} <= advertised, (tool_name, param, schema)


def test_two_step_report_through_tool_calls_only(server):
    base, service = server
    narrative = (AGENT / "TATATECH_narrative.json").read_text(encoding="utf-8")
    analyst = json.loads((AGENT / "TATATECH_analyst_inputs.json").read_text(encoding="utf-8"))

    async def poll(session, job_id):
        for _ in range(3000):
            job = (await _call(session, "job_status", job_id=job_id))["job"]
            if job["status"] in ("done", "failed"):
                return job
            await asyncio.sleep(0.1)
        raise AssertionError("job did not finish")

    async def fn(session):
        out = {}
        started = await _call(session, "start_draft", ticker="tatatech")
        assert started["ok"] and started["started"] and started["job"]["status"] in ("queued", "running")
        out["dup"] = await _call(session, "start_draft", ticker="TATATECH")
        out["draft"] = await poll(session, started["job"]["job_id"])
        out["pack"] = await _call(session, "get_research_pack", job_id=started["job"]["job_id"])
        broken = json.loads(narrative)
        broken["headline"] = ""
        out["invalid"] = await _call(session, "validate_inputs", ticker="TATATECH", narrative=broken,
                                     analyst_inputs=analyst)
        out["valid"] = await _call(session, "validate_inputs", ticker="TATATECH", narrative=narrative,
                                   analyst_inputs=analyst)  # a JSON string and an object both work
        render = await _call(session, "start_render", ticker="TATATECH", narrative=narrative,
                             analyst_inputs=analyst)
        out["render"] = await poll(session, render["job"]["job_id"])
        out["result"] = await _call(session, "get_summary_and_files", job_id=render["job"]["job_id"],
                                    include_content=["pdf", "excel"])
        out["bad_ticker"] = await _call(session, "start_draft", ticker="../../etc/passwd")
        out["unknown_job"] = await _call(session, "job_status", job_id="does-not-exist")
        out["bad_filing"] = await _call(session, "start_draft", ticker="TATATECH",
                                        filing_urls=["file:///etc/passwd.xml"])
        out["bank"] = await poll(session, (await _call(session, "start_draft", ticker=INSURER))["job"]["job_id"])
        return out, started["job"]["job_id"]

    out, draft_id = _session(base, fn)
    assert out["dup"]["started"] is False and out["dup"]["job"]["job_id"] == draft_id
    assert out["draft"]["status"] == "done" and out["draft"]["exit_code"] == 0
    assert out["pack"]["ok"] and "flags_to_answer" in out["pack"]["research_pack"]
    assert out["invalid"]["valid"] is False and "headline is required" in out["invalid"]["narrative"]["errors"][0]
    assert out["valid"]["valid"] is True
    assert out["render"]["status"] == "done" and out["render"]["report_stage"] == "final"
    result = out["result"]
    assert result["summary"]["report_stage"] == "final" and result["summary"]["status"] == "ok"
    files_by_key = {f["key"]: f for f in result["files"]}
    pdf_item, excel_item = result["contents"]
    # 1 MB default cap (M4): >1 MB PDF returns file_too_large inline, while <1 MB XLSX returns base64
    assert not pdf_item["ok"] and pdf_item["error"]["code"] == "file_too_large"
    xlsx = base64.b64decode(excel_item["content_base64"])
    assert excel_item["ok"] and xlsx.startswith(b"PK") and len(xlsx) == files_by_key["excel"]["bytes"]
    assert out["bad_ticker"] == {"ok": False, "error": out["bad_ticker"]["error"]}
    assert out["bad_ticker"]["error"]["code"] == "invalid_ticker"
    assert out["unknown_job"]["ok"] is False and out["unknown_job"]["error"]["code"] == "job_not_found"
    assert out["bad_filing"]["ok"] is False and out["bad_filing"]["error"]["code"] == "invalid_filing_url"
    assert out["bank"]["status"] == "failed" and out["bank"]["exit_code"] == 3
    # full binary PDF and Excel over the authenticated download route
    status, body = _http(f"{base}/files/TATATECH/pdf", TOKEN)
    assert status == 200 and body.startswith(b"%PDF") and len(body) == files_by_key["pdf"]["bytes"]
    status_xl, body_xl = _http(f"{base}/files/TATATECH/excel", TOKEN)
    assert status_xl == 200 and body_xl == xlsx
    # the token that made the calls is what the rate limit counted
    assert {j.token_id for j in service.jobs.jobs()} == {"tok-" + __import__("hashlib").sha256(TOKEN.encode()).hexdigest()[:12]}


def test_mcp_multi_token_isolation_on_tcs(tmp_path):
    import uvicorn
    from equity_agent.server.jobs import JobManager
    from equity_agent.server.service import ToolService

    tok_a = "token-alpha-0123456789abcdef"
    tok_b = "token-bravo-0123456789abcdef"

    def runner(job, cmd, env, manager):
        ws = manager.workspace(job.token_id)
        ws.mkdir(parents=True, exist_ok=True)
        (ws / f"{job.ticker}_research_pack.json").write_text(json.dumps({"owner": job.token_id}))
        (ws / f"{job.ticker}_summary.json").write_text(
            json.dumps({"status": "ok", "owner": job.token_id,
                        "report_stage": "final" if job.kind == "render" else "draft"})
        )
        (ws / f"{job.ticker}_Equity_Research_Report.pdf").write_bytes(f"%PDF-{job.token_id}".encode())
        return 0, ""

    cfg = ServerConfig(tokens=(tok_a, tok_b), output_dir=tmp_path / "out", cache_dir=FIXTURES,
                       offline=True, rate_limit=100).validate()
    service = ToolService(cfg, JobManager(cfg, runner=runner))
    app, _ = build_app(cfg, service=service)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    thread = threading.Thread(target=lambda: srv.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        end = time.time() + 20
        while not srv.started and time.time() < end:
            time.sleep(0.02)
        assert srv.started
        base = f"http://127.0.0.1:{port}"

        async def run_a(session):
            started = await _call(session, "start_draft", ticker="TCS")
            assert started["ok"] and started["started"]
            jid = started["job"]["job_id"]
            for _ in range(200):
                st = await _call(session, "job_status", job_id=jid)
                if st["job"]["status"] == "done":
                    break
                await asyncio.sleep(0.02)
            r = await _call(session, "start_render", ticker="TCS", narrative={"symbol": "TCS", "who": "A"},
                            analyst_inputs={"symbol": "TCS", "v": 1})
            rid = r["job"]["job_id"]
            for _ in range(200):
                st = await _call(session, "job_status", job_id=rid)
                if st["job"]["status"] == "done":
                    break
                await asyncio.sleep(0.02)
            return jid, rid

        draft_a, render_a = _session(base, run_a, token=tok_a)

        async def probe_from_b(session):
            # token_b cannot see token_a's jobs or TCS outputs
            s1 = await _call(session, "job_status", job_id=draft_a)
            s2 = await _call(session, "job_status", job_id=render_a)
            p1 = await _call(session, "get_research_pack", ticker="TCS")
            p2 = await _call(session, "get_research_pack", job_id=draft_a)
            f1 = await _call(session, "get_summary_and_files", ticker="TCS")
            f2 = await _call(session, "get_summary_and_files", job_id=render_a)
            # token_b starting TCS does NOT reuse token_a's fresh draft
            db = await _call(session, "start_draft", ticker="TCS")
            for _ in range(200):
                if (await _call(session, "job_status", job_id=db["job"]["job_id"]))["job"]["status"] == "done":
                    break
                await asyncio.sleep(0.02)
            # token_b renders without analyst_inputs
            rb = await _call(session, "start_render", ticker="TCS", narrative={"symbol": "TCS", "who": "B"})
            for _ in range(200):
                if (await _call(session, "job_status", job_id=rb["job"]["job_id"]))["job"]["status"] == "done":
                    break
                await asyncio.sleep(0.02)
            return s1, s2, p1, p2, f1, f2, db

        # Before token_b runs TCS, /files/TCS/pdf returns 404 for token_b while returning 200 for token_a
        assert _http(f"{base}/files/TCS/pdf", tok_b)[0] == 404
        st_a, pdf_a = _http(f"{base}/files/TCS/pdf", tok_a)
        assert st_a == 200 and b"PDF-tok-" in pdf_a

        s1, s2, p1, p2, f1, f2, db = _session(base, probe_from_b, token=tok_b)
        for bad in (s1, s2, p2, f2):
            assert not bad["ok"] and bad["error"]["code"] == "job_not_found"
        for missing in (p1, f1):
            assert not missing["ok"] and missing["error"]["code"] == "not_found"
        assert db["ok"] and db["started"] is True and db["job"]["job_id"] != draft_a

        # token_a's narrative, analyst_inputs, and PDF were NOT overwritten by token_b
        assert _http(f"{base}/files/TCS/pdf", tok_a)[1] != _http(f"{base}/files/TCS/pdf", tok_b)[1]
        assert json.loads(_http(f"{base}/files/TCS/narrative", tok_a)[1])["who"] == "A"
        assert json.loads(_http(f"{base}/files/TCS/analyst_inputs", tok_a)[1])["v"] == 1
        assert json.loads(_http(f"{base}/files/TCS/narrative", tok_b)[1])["who"] == "B"
        assert _http(f"{base}/files/TCS/analyst_inputs", tok_b)[0] == 404
    finally:
        srv.should_exit = True
        thread.join(20)
        service.jobs.shutdown()


def test_mcp_batch_coverage_collision_and_cross_token_isolation(tmp_path):
    import uvicorn
    from equity_agent.server.jobs import BATCH, JobManager
    from equity_agent.server.service import ToolService

    tok_a = "token-alpha-0123456789abcdef"
    tok_b = "token-bravo-0123456789abcdef"
    gate = threading.Event()

    def runner(job, cmd, env, manager):
        assert gate.wait(20)
        ws = manager.workspace(job.token_id)
        ws.mkdir(parents=True, exist_ok=True)
        if job.kind == BATCH:
            cov = {"schema": 1, "report_stage": "draft", "complete": True, "exit_code": 0,
                   "owner": job.token_id, "ranking": list(job.tickers),
                   "counts": {"total": len(job.tickers), "ok": len(job.tickers), "rejected": 0, "failed": 0},
                   "tickers": [{"symbol": s, "status": "ok"} for s in job.tickers]}
            (ws / "coverage.json").write_text(json.dumps(cov), encoding="utf-8")
            (ws / "coverage.xlsx").write_bytes(b"PK\x03\x04-" + job.token_id.encode())
            (ws / "coverage.pdf").write_bytes(b"%PDF-" + job.token_id.encode())
        else:
            (ws / f"{job.ticker}_research_pack.json").write_text("{}")
            (ws / f"{job.ticker}_summary.json").write_text('{"status": "ok", "report_stage": "draft"}')
            (ws / f"{job.ticker}_analyst_inputs.draft.json").write_text(
                json.dumps({"draft": True, "symbol": job.ticker, "owner": job.token_id}),
                encoding="utf-8",
            )
        return 0, ""

    cfg = ServerConfig(tokens=(tok_a, tok_b), output_dir=tmp_path / "out", cache_dir=FIXTURES,
                       offline=True, rate_limit=100).validate()
    service = ToolService(cfg, JobManager(cfg, runner=runner))
    app, _ = build_app(cfg, service=service)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    thread = threading.Thread(target=lambda: srv.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        end = time.time() + 20
        while not srv.started and time.time() < end:
            time.sleep(0.02)
        assert srv.started
        base = f"http://127.0.0.1:{port}"

        async def start_and_collide(session):
            b = await _call(session, "start_batch", tickers=["tcs.ns", "TATATECH", "TCS"],
                            refresh=True, refresh_if_new_results=True, fresh_hours=12.0)
            dup_batch = await _call(session, "start_batch", tickers=["MARUTI"])
            collide_draft = await _call(session, "start_draft", ticker="TCS")
            not_ready = await _call(session, "get_batch_coverage")
            return b, dup_batch, collide_draft, not_ready

        b, dup_batch, collide_draft, not_ready = _session(base, start_and_collide, token=tok_a)
        assert b["ok"] and b["started"] and b["job"]["tickers"] == ["TCS", "TATATECH"]
        assert not dup_batch["ok"] and dup_batch["error"]["code"] == "job_already_running"
        assert not collide_draft["ok"] and collide_draft["error"]["code"] == "job_already_running"
        assert not not_ready["ok"] and not_ready["error"]["code"] == "job_not_finished"

        gate.set()
        service.jobs.wait(b["job"]["job_id"], 10)

        # tok_a retrieves batch coverage + files over MCP and HTTP; tok_b is strictly isolated
        cov_a = _session(base, lambda s: _call(s, "get_batch_coverage", include_content=["coverage_pdf"]),
                         token=tok_a)
        assert cov_a["ok"] and cov_a["coverage"]["ranking"] == ["TCS", "TATATECH"]
        assert {f["key"] for f in cov_a["files"]} == {"coverage_json", "coverage_excel", "coverage_pdf"}
        assert base64.b64decode(cov_a["contents"][0]["content_base64"]).startswith(b"%PDF-tok-")

        cov_b = _session(base, lambda s: _call(s, "get_batch_coverage"), token=tok_b)
        assert not cov_b["ok"] and cov_b["error"]["code"] == "not_found"
        assert _http(f"{base}/files/_batch/coverage_json", tok_b)[0] == 404
        assert _http(f"{base}/files/_batch/coverage_pdf", tok_b)[0] == 404
        st_json, raw_json = _http(f"{base}/files/_batch/coverage_json", tok_a)
        assert st_json == 200 and json.loads(raw_json)["ranking"] == ["TCS", "TATATECH"]
        st_xlsx, raw_xlsx = _http(f"{base}/files/_batch/coverage_excel", tok_a)
        assert st_xlsx == 200 and raw_xlsx.startswith(b"PK")

        # start_draft with valid filing_urls passes validation and exposes analyst_inputs_draft per token
        filing_url = "https://nsearchives.nseindia.com/corporate/xbrl/INDAS_1.xml"
        draft_a = _session(base, lambda s: _call(s, "start_draft", ticker="TCS", filing_urls=[filing_url]),
                           token=tok_a)
        assert draft_a["ok"] and draft_a["started"] and draft_a["job"]["filing_urls"] == [filing_url]
        service.jobs.wait(draft_a["job"]["job_id"], 10)
        summary_a = _session(
            base,
            lambda s: _call(s, "get_summary_and_files", ticker="TCS", include_content=["analyst_inputs_draft"]),
            token=tok_a,
        )
        assert "analyst_inputs_draft" in {f["key"] for f in summary_a["files"]}
        st_draft_a, raw_draft_a = _http(f"{base}/files/TCS/analyst_inputs_draft", tok_a)
        assert st_draft_a == 200 and json.loads(raw_draft_a)["draft"] is True
        assert _http(f"{base}/files/TCS/analyst_inputs_draft", tok_b)[0] == 404
    finally:
        gate.set()
        srv.should_exit = True
        thread.join(20)
        service.jobs.shutdown()


def test_mcp_rejects_oversized_content_length_and_chunked_bodies(tmp_path):
    import http.client
    import uvicorn

    cfg = ServerConfig(tokens=(TOKEN,), output_dir=tmp_path / "out", cache_dir=FIXTURES,
                       offline=True, max_request_bytes=512).validate()
    app, service = build_app(cfg)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    thread = threading.Thread(target=lambda: srv.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        end = time.time() + 20
        while not srv.started and time.time() < end:
            time.sleep(0.02)
        assert srv.started
        base = f"http://127.0.0.1:{port}"

        # 1. Oversized Content-Length -> 413
        status, body = _http(f"{base}/mcp", TOKEN, "POST", b"{" + b" " * 1024 + b"}")
        assert status == 413
        data = json.loads(body)
        assert data["ok"] is False and data["error"] == "request_too_large"

        # 2. Oversized chunked body (no Content-Length) -> 413
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.putrequest("POST", "/mcp")
        conn.putheader("Authorization", f"Bearer {TOKEN}")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Accept", "application/json, text/event-stream")
        conn.putheader("Transfer-Encoding", "chunked")
        conn.endheaders()
        for chunk in (b'{"pad":"' + b"x" * 300, b"y" * 300 + b'"}'):
            conn.send(f"{len(chunk):X}\r\n".encode("ascii") + chunk + b"\r\n")
        conn.send(b"0\r\n\r\n")
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        assert resp.status == 413
        data = json.loads(raw)
        assert data["ok"] is False and data["error"] == "request_too_large"
    finally:
        srv.should_exit = True
        thread.join(20)
        service.jobs.shutdown()


def test_mcp_validate_limits_and_queue_caps(tmp_path):
    import uvicorn
    from equity_agent.server.jobs import JobManager
    from equity_agent.server.service import ToolService

    tok_a = "token-alpha-0123456789abcdef"
    tok_b = "token-bravo-0123456789abcdef"
    tok_c = "token-charlie-0123456789abcd"
    narrative = (AGENT / "TATATECH_narrative.json").read_text(encoding="utf-8")

    job_gate = threading.Event()
    job_started = threading.Event()

    def runner(job, cmd, env, manager):
        job_started.set()
        assert job_gate.wait(20)
        return 0, ""

    cfg = ServerConfig(tokens=(tok_a, tok_b, tok_c), output_dir=tmp_path / "out", cache_dir=FIXTURES,
                       offline=True, max_parallel=1, max_queued_per_token=2, max_queued=3,
                       max_validates_per_hour=1, rate_limit=10).validate()
    service = ToolService(cfg, JobManager(cfg, runner=runner))
    app, _ = build_app(cfg, service=service)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    thread = threading.Thread(target=lambda: srv.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        end = time.time() + 20
        while not srv.started and time.time() < end:
            time.sleep(0.02)
        assert srv.started
        base = f"http://127.0.0.1:{port}"

        # 1. Queue caps (per-token and global) and queue_position via MCP job_status
        async def queue_a(session):
            r0 = await _call(session, "start_draft", ticker="TCS")
            for _ in range(100):
                if (await _call(session, "job_status", job_id=r0["job"]["job_id"]))["job"]["status"] == "running":
                    break
                await asyncio.sleep(0.02)
            r1 = await _call(session, "start_draft", ticker="RELIANCE")
            r2 = await _call(session, "start_draft", ticker="MARUTI")
            r_full = await _call(session, "start_draft", ticker="TATATECH")
            s0 = await _call(session, "job_status", job_id=r0["job"]["job_id"])
            s1 = await _call(session, "job_status", job_id=r1["job"]["job_id"])
            s2 = await _call(session, "job_status", job_id=r2["job"]["job_id"])
            return r0, r1, r2, r_full, s0, s1, s2

        r0, r1, r2, r_full, s0, s1, s2 = _session(base, queue_a, token=tok_a)
        assert s0["job"]["status"] == "running" and s0["job"]["queue_position"] is None
        assert s1["job"]["status"] == "queued" and s1["job"]["queue_position"] == 1
        assert s2["job"]["status"] == "queued" and s2["job"]["queue_position"] == 2
        assert not r_full["ok"] and r_full["error"]["code"] == "queue_full"

        async def queue_b(session):
            rb = await _call(session, "start_draft", ticker="TCS")
            sb = await _call(session, "job_status", job_id=rb["job"]["job_id"])
            return rb, sb

        rb, sb = _session(base, queue_b, token=tok_b)
        assert sb["job"]["status"] == "queued" and sb["job"]["queue_position"] == 3

        # Global queue cap (3 queued total) rejects tok_c
        rc = _session(base, lambda s: _call(s, "start_draft", ticker="TCS"), token=tok_c)
        assert not rc["ok"] and rc["error"]["code"] == "queue_full"

        # 2. Concurrent validate_inputs returns busy + retry_after=2 over MCP without stalling job_status
        assert service._validate_lock.acquire(blocking=False)
        try:
            busy = _session(base, lambda s: _call(s, "validate_inputs", ticker="TATATECH", narrative=narrative),
                            token=tok_a)
            assert not busy["ok"] and busy["error"]["code"] == "busy" and busy["error"]["retry_after"] == 2
            st_check = _session(base, lambda s: _call(s, "job_status", job_id=r1["job"]["job_id"]), token=tok_a)
            assert st_check["ok"] and st_check["job"]["queue_position"] == 1
        finally:
            service._validate_lock.release()

        # 3. Per-token validate_inputs rate limit (max_validates_per_hour=1)
        v1 = _session(base, lambda s: _call(s, "validate_inputs", ticker="TATATECH", narrative=narrative), token=tok_a)
        assert v1["ok"] and v1["valid"]
        v2 = _session(base, lambda s: _call(s, "validate_inputs", ticker="TATATECH", narrative=narrative), token=tok_a)
        assert not v2["ok"] and v2["error"]["code"] == "rate_limited" and v2["error"]["retry_after"] >= 1
        vb = _session(base, lambda s: _call(s, "validate_inputs", ticker="TATATECH", narrative=narrative), token=tok_b)
        assert vb["ok"] and vb["valid"]

        job_gate.set()
        for jid in (r0["job"]["job_id"], r1["job"]["job_id"], r2["job"]["job_id"], rb["job"]["job_id"]):
            assert service.jobs.wait(jid, 10).public()["queue_position"] is None
    finally:
        job_gate.set()
        srv.should_exit = True
        thread.join(20)
        service.jobs.shutdown()


def test_server_command_refuses_to_start_without_token_or_tls(monkeypatch, capsys, tmp_path):
    for var in ("EQUITY_AGENT_SERVER_TOKEN", "EQUITY_AGENT_SERVER_HOST", "EQUITY_AGENT_SERVER_BEHIND_TLS_PROXY",
                "EQUITY_AGENT_SERVER_TLS_CERT", "EQUITY_AGENT_SERVER_TLS_KEY", "EQUITY_AGENT_SERVER_PROXY_IPS"):
        monkeypatch.delenv(var, raising=False)
    args = ["--output-dir", str(tmp_path / "o"), "--cache-dir", str(tmp_path / "c")]
    assert main(args) == 2
    assert "EQUITY_AGENT_SERVER_TOKEN" in capsys.readouterr().err
    monkeypatch.setenv("EQUITY_AGENT_SERVER_TOKEN", "a" * 24)
    assert main(args) == 2
    assert "distinct" in capsys.readouterr().err
    monkeypatch.setenv("EQUITY_AGENT_SERVER_TOKEN", TOKEN)
    assert main(args + ["--host", "0.0.0.0"]) == 2
    assert "plain HTTP" in capsys.readouterr().err

    # Verify uvicorn.run receives forwarded_allow_ips=cfg.proxy_ips (not "*") behind a TLS proxy (L1)
    import uvicorn

    captured = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: captured.update(kw))
    assert main(args + ["--host", "0.0.0.0", "--behind-tls-proxy"]) == 0
    assert captured["proxy_headers"] is True and captured["forwarded_allow_ips"] == "127.0.0.1"
    captured.clear()
    assert main(args + ["--host", "0.0.0.0", "--behind-tls-proxy", "--proxy-ips", "10.0.0.5"]) == 0
    assert captured["forwarded_allow_ips"] == "10.0.0.5"
    captured.clear()
    assert main(args) == 0
    assert captured["proxy_headers"] is False and captured["forwarded_allow_ips"] is None


def _write_self_signed_cert(cert_path: Path, key_path: Path) -> None:
    """Generate a temporary self-signed TLS certificate + key with SAN IP:127.0.0.1,DNS:localhost."""
    import datetime
    import ipaddress
    import subprocess

    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID

        priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(priv.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(
                x509.SubjectAlternativeName([
                    x509.DNSName("localhost"),
                    x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                ]),
                critical=False,
            )
            .sign(priv, hashes.SHA256())
        )
        key_path.write_bytes(
            priv.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.TraditionalOpenSSL,
                serialization.NoEncryption(),
            )
        )
        cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    except ImportError:
        subprocess.run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(key_path), "-out", str(cert_path), "-days", "1",
            "-subj", "/CN=localhost",
            "-addext", "subjectAltName=IP:127.0.0.1,DNS:localhost",
        ], check=True, capture_output=True)


def test_mcp_over_real_https_tls(tmp_path):
    """M7(a): Real TLS server (ssl_certfile + ssl_keyfile) with MCP ClientSession and /files download over HTTPS."""
    import ssl
    import httpx
    import uvicorn
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    from equity_agent.server.jobs import JobManager
    from equity_agent.server.service import ToolService

    cert_path = tmp_path / "cert.pem"
    key_path = tmp_path / "key.pem"
    _write_self_signed_cert(cert_path, key_path)
    ssl_ctx = ssl.create_default_context(cafile=str(cert_path))

    def runner(job, cmd, env, manager):
        ws = manager.workspace(job.token_id)
        ws.mkdir(parents=True, exist_ok=True)
        (ws / f"{job.ticker}_research_pack.json").write_text(
            json.dumps({"ticker": job.ticker, "tls": True, "flags_to_answer": []})
        )
        (ws / f"{job.ticker}_summary.json").write_text(
            json.dumps({"status": "ok", "report_stage": "draft"})
        )
        return 0, ""

    cfg = ServerConfig(
        tokens=(TOKEN,),
        host="127.0.0.1",
        tls_cert=str(cert_path),
        tls_key=str(key_path),
        output_dir=tmp_path / "out",
        cache_dir=FIXTURES,
        offline=True,
        rate_limit=50,
    ).validate()
    assert cfg.tls and cfg.scheme == "https"
    service = ToolService(cfg, JobManager(cfg, runner=runner))
    app, _ = build_app(cfg, service=service)

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(
        app,
        ssl_certfile=str(cert_path),
        ssl_keyfile=str(key_path),
        log_level="warning",
        access_log=False,
    ))
    thread = threading.Thread(target=lambda: srv.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        end = time.time() + 20
        while not srv.started and time.time() < end:
            time.sleep(0.02)
        assert srv.started
        base = f"https://127.0.0.1:{port}"

        def tls_client_factory(headers=None, timeout=None, auth=None):
            return httpx.AsyncClient(
                headers=headers,
                timeout=timeout,
                auth=auth,
                verify=ssl_ctx,
                follow_redirects=True,
            )

        async def run_tls_flow():
            async with streamablehttp_client(
                f"{base}/mcp",
                headers={"Authorization": f"Bearer {TOKEN}"},
                httpx_client_factory=tls_client_factory,
            ) as (r, w, _):
                async with ClientSession(r, w) as session:
                    await session.initialize()
                    listed = await session.list_tools()
                    started = await _call(session, "start_draft", ticker="TATATECH")
                    jid = started["job"]["job_id"]
                    for _ in range(200):
                        st = await _call(session, "job_status", job_id=jid)
                        if st["job"]["status"] == "done":
                            break
                        await asyncio.sleep(0.02)
                    bad = await _call(session, "job_status", job_id="missing-id")
                    return {t.name for t in listed.tools}, st, bad

        tool_names, st, bad = asyncio.run(run_tls_flow())
        assert tool_names == TOOLS
        assert st["ok"] and st["job"]["status"] == "done"
        assert not bad["ok"] and bad["error"]["code"] == "job_not_found"

        # Untrusted default CA rejects the self-signed cert (proving real TLS verification is active)
        with pytest.raises(httpx.HTTPError):
            httpx.get(f"{base}/healthz", timeout=5)

        # Trusted cert downloads /files/TATATECH/research_pack over HTTPS with security headers intact
        with httpx.Client(verify=ssl_ctx, timeout=10) as client:
            assert client.get(f"{base}/healthz").json() == {"status": "ok"}
            assert client.get(f"{base}/files/TATATECH/research_pack").status_code == 401
            dl = client.get(
                f"{base}/files/TATATECH/research_pack",
                headers={"Authorization": f"Bearer {TOKEN}"},
            )
            assert dl.status_code == 200
            assert dl.headers["cache-control"] == "no-store"
            assert dl.headers["x-content-type-options"] == "nosniff"
            assert 'filename="TATATECH_research_pack.json"' in dl.headers["content-disposition"]
            assert dl.json() == {"ticker": "TATATECH", "tls": True, "flags_to_answer": []}
    finally:
        srv.should_exit = True
        thread.join(20)
        service.jobs.shutdown()


def test_behind_tls_proxy_allowed_hosts_and_public_bind_warning(tmp_path, caplog):
    """M7(b) & L2: Public bind logs warning when allowed_hosts is empty, and enforces Host/Origin when set."""
    import http.client
    import logging
    import uvicorn
    from equity_agent.server.app import build_mcp
    from equity_agent.server.service import ToolService

    # 1. L2: Public bind without allowed_hosts logs a startup warning about DNS-rebinding & Origin checks
    warn_cfg = ServerConfig(
        tokens=(TOKEN,),
        host="0.0.0.0",
        behind_tls_proxy=True,
        output_dir=tmp_path / "out_warn",
        cache_dir=FIXTURES,
        offline=True,
    ).validate()
    svc_warn = ToolService(warn_cfg)
    try:
        with caplog.at_level(logging.WARNING, logger="equity_agent.server.app"):
            build_mcp(svc_warn, warn_cfg)
        assert any("EQUITY_AGENT_SERVER_ALLOWED_HOSTS" in rec.message and "Origin" in rec.message
                   for rec in caplog.records)
    finally:
        svc_warn.jobs.shutdown()

    # 2. Loopback bind and public bind WITH allowed_hosts do NOT emit that warning
    caplog.clear()
    cfg = ServerConfig(
        tokens=(TOKEN,),
        host="0.0.0.0",
        behind_tls_proxy=True,
        allowed_hosts=("reports.example.com",),
        output_dir=tmp_path / "out_proxy",
        cache_dir=FIXTURES,
        offline=True,
    ).validate()
    with caplog.at_level(logging.WARNING, logger="equity_agent.server.app"):
        app, service = build_app(cfg)
    assert not [r for r in caplog.records if "EQUITY_AGENT_SERVER_ALLOWED_HOSTS" in r.message]

    # 3. Start uvicorn on 0.0.0.0 (connected via 127.0.0.1) and verify Host / Origin enforcement
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("0.0.0.0", 0))
    port = sock.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(
        app,
        log_level="warning",
        access_log=False,
        proxy_headers=True,
        forwarded_allow_ips=cfg.proxy_ips,
    ))
    thread = threading.Thread(target=lambda: srv.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        end = time.time() + 20
        while not srv.started and time.time() < end:
            time.sleep(0.02)
        assert srv.started

        init_body = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "proxy-test", "version": "0"},
            },
        }).encode("utf-8")

        def post_mcp(host_header: str, origin: str = None):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            headers = {
                "Host": host_header,
                "Authorization": f"Bearer {TOKEN}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "X-Forwarded-Proto": "https",
                "X-Forwarded-For": "203.0.113.10",
            }
            if origin is not None:
                headers["Origin"] = origin
            conn.request("POST", "/mcp", body=init_body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            conn.close()
            return resp.status, data

        # Disallowed Host headers are rejected (421 Invalid Host header)
        for bad_host in ("evil.example.com", f"127.0.0.1:{port}", "localhost"):
            st, data = post_mcp(bad_host)
            assert st == 421, (bad_host, st, data)

        # Allowed Host with disallowed Origin is rejected (403 Invalid Origin header)
        st_orig, _ = post_mcp("reports.example.com", origin="https://evil.example.com")
        assert st_orig == 403

        # Allowed Host (and allowed Origin) succeeds (200 OK)
        st_ok, body_ok = post_mcp("reports.example.com", origin="https://reports.example.com")
        assert st_ok == 200 and b"equity-research-agent" in body_ok
    finally:
        srv.should_exit = True
        thread.join(20)
        service.jobs.shutdown()
