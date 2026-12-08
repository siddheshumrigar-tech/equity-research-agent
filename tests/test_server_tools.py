"""The six tools as plain functions (``ToolService``), offline against the fixtures: start, status, research pack,
validate-only, summary and files. The ``mcp`` package is not needed."""
import base64
import hashlib
import json
from pathlib import Path

import pytest

from equity_agent.server.config import ServerConfig
from equity_agent.server.service import ToolService, output_files

from coverage_helpers import INSURER, rejected_cache

ROOT = Path(__file__).resolve().parents[1]
# the industrial fixtures plus a synthetic insurer, the company type that is still rejected with exit 3
FIXTURES = rejected_cache()
AGENT = ROOT / "tests" / "fixtures" / "agent"
TOKEN = "test-token-0123456789abcdef"
NARRATIVE = (AGENT / "TATATECH_narrative.json").read_text(encoding="utf-8")
ANALYST = (AGENT / "TATATECH_analyst_inputs.json").read_text(encoding="utf-8")


def _service(out, **kw):
    kw.setdefault("rate_limit", 100)
    cfg = ServerConfig(tokens=(TOKEN,), output_dir=out, cache_dir=FIXTURES, offline=True, **kw).validate()
    return ToolService(cfg)


@pytest.fixture(scope="module")
def svc(tmp_path_factory):
    service = _service(tmp_path_factory.mktemp("server_tools") / "out")
    yield service
    service.jobs.shutdown()


@pytest.fixture(scope="module")
def draft(svc):
    """A finished TATATECH draft, started through the tool."""
    r = svc.start_draft("tatatech.ns")
    assert r["ok"] and r["started"] and r["job"]["status"] in ("queued", "running") and r["job"]["exit_code"] is None
    job = svc.jobs.wait(r["job"]["job_id"], 300)
    assert job.status == "done", job.log_tail
    return r["job"]["job_id"]


# --------------------------------------------------------------------------- #
# start + status
# --------------------------------------------------------------------------- #
def test_job_status(svc, draft):
    r = svc.job_status(draft)
    assert r["ok"] and r["job"] == {**r["job"], "job_id": draft, "kind": "draft", "ticker": "TATATECH",
                                    "status": "done", "exit_code": 0, "error": None, "interrupted": False,
                                    "report_stage": "draft"}
    json.dumps(r)  # every tool result is JSON
    for bad in ("nope", "", None, "../x"):
        r = svc.job_status(bad)
        assert not r["ok"] and r["error"]["code"] == "job_not_found"


def test_start_draft_returns_the_fresh_draft(svc, draft):
    r = svc.start_draft("TATATECH")
    assert r["ok"] and r["started"] is False and r["job"]["job_id"] == draft and "fresh" in r["note"]


@pytest.mark.parametrize("ticker", ["../../etc/passwd", "A/B", "", "--render", None, "X" * 21])
def test_bad_ticker_is_refused_by_every_tool(svc, ticker):
    for call in (lambda: svc.start_draft(ticker), lambda: svc.start_render(ticker, NARRATIVE),
                 lambda: svc.validate_inputs(ticker, NARRATIVE), ):
        r = call()
        assert not r["ok"] and r["error"]["code"] == "invalid_ticker"
    for call in (lambda: svc.get_research_pack(ticker), lambda: svc.get_summary_and_files(ticker)):
        r = call()
        assert not r["ok"] and r["error"]["code"] in ("invalid_ticker", "missing_argument")
    assert not any(j.ticker != "TATATECH" and j.ticker != INSURER for j in svc.jobs.jobs())


def test_failed_job_reports_exit_code_and_error(svc):
    r = svc.start_draft(INSURER)
    svc.jobs.wait(r["job"]["job_id"], 300)
    job = svc.job_status(r["job"]["job_id"])["job"]
    assert job["status"] == "failed" and job["exit_code"] == 3
    assert job["error"]["code"] == "company_type_not_supported" and job["error"]["exit_code"] == 3
    pack = svc.get_research_pack(job_id=r["job"]["job_id"])
    assert not pack["ok"] and pack["error"]["code"] == "company_type_not_supported"


def test_rate_limit_through_the_tool(tmp_path):
    service = _service(tmp_path / "out", rate_limit=1)
    try:
        assert service.start_draft(INSURER, token_id="tok-a")["ok"]
        r = service.start_draft("TCS", token_id="tok-a")
        assert not r["ok"] and r["error"]["code"] == "rate_limited"
        r = service.start_render("TCS", NARRATIVE, token_id="tok-a")
        assert not r["ok"] and r["error"]["code"] == "rate_limited"
    finally:
        service.jobs.shutdown()


# --------------------------------------------------------------------------- #
# research pack
# --------------------------------------------------------------------------- #
def test_research_pack_by_ticker_and_by_job(svc, draft):
    on_disk = json.loads((svc.workspace() / "TATATECH_research_pack.json").read_text(encoding="utf-8"))
    for r in (svc.get_research_pack("tatatech"), svc.get_research_pack(job_id=draft),
              svc.get_research_pack("TATATECH", draft)):
        assert r["ok"] and r["ticker"] == "TATATECH" and r["research_pack"] == on_disk
        assert r["job"]["job_id"] == draft
    pack = on_disk
    for key in ("flags_to_answer", "tokens", "narrative_schema", "analyst_inputs_schema"):
        assert key in pack, key


def test_research_pack_errors(svc, draft):
    assert svc.get_research_pack("TCS")["error"]["code"] == "not_found"  # no draft yet
    assert svc.get_research_pack()["error"]["code"] == "missing_argument"
    assert svc.get_research_pack(job_id="nope")["error"]["code"] == "job_not_found"
    assert svc.get_research_pack("TCS", draft)["error"]["code"] == "job_ticker_mismatch"


# --------------------------------------------------------------------------- #
# validate only
# --------------------------------------------------------------------------- #
def _outputs(svc):
    ws = svc.workspace()
    return {p.name: (p.stat().st_mtime_ns, p.stat().st_size) for p in ws.iterdir() if p.is_file()}


def test_validate_valid_inputs_without_rendering(svc, draft):
    before = _outputs(svc)
    jobs_before = len(svc.jobs.jobs())
    r = svc.validate_inputs("TATATECH", NARRATIVE, ANALYST)
    assert r["ok"] and r["valid"] and r["would_render"]
    assert r["narrative"] == {"checked": True, "errors": [], "lint": r["narrative"]["lint"]}
    assert any("450" in line for line in r["narrative"]["lint"])  # the fixture's uncited figure
    assert r["analyst_inputs"] == {"checked": True, "errors": []}
    assert "DCF_RELATIVE_DIVERGENCE" in r["high_flags_to_answer"]
    assert _outputs(svc) == before and len(svc.jobs.jobs()) == jobs_before  # nothing rendered, nothing written
    assert not list(svc.jobs.dir.glob("validate-*"))
    # structured arguments (objects instead of JSON strings) are accepted too
    r2 = svc.validate_inputs("tatatech", json.loads(NARRATIVE), json.loads(ANALYST))
    assert r2["valid"] and r2["narrative"]["lint"] == r["narrative"]["lint"]


def test_validate_matches_the_render_checks(svc, draft):
    """Same errors and lint as the engine's own loaders (what --render runs)."""
    from equity_agent.checks import high_flags
    from equity_agent.narrative import load_narrative
    from equity_agent.pipeline import analyse

    res = analyse("TATATECH", cache_dir=FIXTURES, offline=True, analyst_inputs_path=AGENT / "TATATECH_analyst_inputs.json")
    nar = load_narrative(AGENT / "TATATECH_narrative.json", res, [f.code for f in high_flags(res.flags)])
    r = svc.validate_inputs("TATATECH", NARRATIVE, ANALYST)
    assert r["narrative"]["lint"] == nar.lint
    assert r["high_flags_to_answer"] == [f.code for f in high_flags(res.flags)]


def test_validate_invalid_narrative_lists_every_error(svc, draft):
    nar = json.loads(NARRATIVE)
    nar["headline"] = ""
    nar["thesis_points"] = []
    nar["flag_responses"] = {}
    r = svc.validate_inputs("TATATECH", nar, ANALYST)
    assert r["ok"] and r["valid"] is False and r["would_render"] is False
    errs = r["narrative"]["errors"]
    assert any("headline is required" in e for e in errs) and any("thesis_points" in e for e in errs)
    assert any("DCF_RELATIVE_DIVERGENCE" in e for e in errs)  # unanswered high flag
    assert len(errs) >= 3 and r["analyst_inputs"]["errors"] == []
    # the render fails on the same content with exit code 6 and the same errors
    job = svc.start_render("TATATECH", nar, ANALYST)["job"]
    done = svc.jobs.wait(job["job_id"], 300)
    assert done.exit_code == 6
    for e in errs:
        assert e in done.error["message"]


def test_validate_wrong_symbol_and_bad_json(svc, draft):
    nar = json.loads(NARRATIVE)
    nar["symbol"] = "TCS"
    r = svc.validate_inputs("TATATECH", nar)
    assert not r["valid"] and any("does not match" in e for e in r["narrative"]["errors"])
    assert r["notes"] and "without" in r["notes"][0]
    r = svc.validate_inputs("TATATECH", "{not json")
    assert r["ok"] and not r["valid"] and "not valid JSON" in r["narrative"]["errors"][0]
    r = svc.validate_inputs("TATATECH", "[1, 2]")
    assert not r["valid"] and "JSON object" in r["narrative"]["errors"][0]
    r = svc.validate_inputs("TATATECH", str(AGENT / "TATATECH_narrative.json"))  # a path is not content
    assert not r["valid"] and "not a file path" in r["narrative"]["errors"][0]
    assert svc.validate_inputs("TATATECH")["error"]["code"] == "missing_content"


def test_validate_invalid_analyst_inputs(svc, draft):
    ai = json.loads(ANALYST)
    ai["driver_overrides"] = [{"driver": "sales_growth", "years": {"FY27": 0.11}, "rationale": "no source"}]
    r = svc.validate_inputs("TATATECH", NARRATIVE, ai)
    assert r["ok"] and r["valid"] is False and r["analyst_inputs"]["errors"]
    assert any("source" in e for e in r["analyst_inputs"]["errors"])
    assert r["narrative"]["checked"] and any("WITHOUT" in n for n in r["notes"])
    only = svc.validate_inputs("TATATECH", analyst_inputs=ANALYST)
    assert only["valid"] and only["would_render"] is False and only["narrative"]["checked"] is False
    # inputs that are well-formed but do not fit the model (a year outside the forecast) are errors too
    ai = json.loads(ANALYST)
    ai["driver_overrides"] = [{"driver": "sales_growth", "years": {"FY99": 0.11}, "rationale": "x",
                               "source": {"type": "concall", "title": "Call", "url": "https://example.com",
                                          "date": "2025-01-01"}}]
    r = svc.validate_inputs("TATATECH", NARRATIVE, ai)
    assert r["valid"] is False and r["analyst_inputs"]["errors"]


def test_validate_needs_a_draft_and_never_uses_the_network(tmp_path):
    cache = tmp_path / "empty_cache"
    cfg = ServerConfig(tokens=(TOKEN,), output_dir=tmp_path / "out", cache_dir=cache, offline=False).validate()
    service = ToolService(cfg)
    try:
        r = service.validate_inputs("TATATECH", NARRATIVE)  # offline is forced for this tool
        assert not r["ok"] and r["error"]["code"] == "draft_required" and "start_draft" in r["error"]["message"]
    finally:
        service.jobs.shutdown()


def test_content_size_cap(tmp_path):
    service = _service(tmp_path / "out", max_input_bytes=2000)
    try:
        big = json.dumps({"symbol": "TATATECH", "pad": "x" * 3000})
        for r in (service.validate_inputs("TATATECH", big), service.validate_inputs("TATATECH", NARRATIVE[:1500], big),
                  service.start_render("TATATECH", big), service.start_render("TATATECH", "{}", big),
                  service.start_render("TATATECH", json.loads(big))):
            assert not r["ok"] and r["error"]["code"] == "content_too_large"
        assert service.start_render("TATATECH", "")["error"]["code"] == "missing_content"
        assert service.start_render("TATATECH", "/etc/passwd")["error"]["code"] == "invalid_json"
        assert service.jobs.jobs() == []
    finally:
        service.jobs.shutdown()


def test_validate_inputs_rate_limit_and_nonblocking_busy_guard(tmp_path):
    import threading
    import time

    service = _service(tmp_path / "out", max_validates_per_hour=2)
    try:
        # 1. Per-token rate limit on validate_inputs returns rate_limited with retry_after
        assert service.validate_inputs("TATATECH", NARRATIVE, token_id="tok-a")["ok"]
        assert service.validate_inputs("TATATECH", NARRATIVE, token_id="tok-a")["ok"]
        limited = service.validate_inputs("TATATECH", NARRATIVE, token_id="tok-a")
        assert not limited["ok"] and limited["error"]["code"] == "rate_limited"
        assert limited["error"]["retry_after"] >= 1
        # Another token has its own validation allowance
        assert service.validate_inputs("TATATECH", NARRATIVE, token_id="tok-b")["ok"]

        # 2. Concurrent validation returns busy + retry_after=2 immediately without blocking threads
        in_analyse = threading.Event()
        release_analyse = threading.Event()
        real_analyse = service._analyse

        def slow_analyse(analyse_fn, sym, analyst_path):
            in_analyse.set()
            assert release_analyse.wait(10)
            return real_analyse(analyse_fn, sym, analyst_path)

        service._analyse = slow_analyse
        holder_res = {}
        t = threading.Thread(
            target=lambda: holder_res.setdefault("r", service.validate_inputs("TATATECH", NARRATIVE, token_id="tok-c"))
        )
        t.start()
        assert in_analyse.wait(5)
        t0 = time.monotonic()
        busy = service.validate_inputs("TATATECH", NARRATIVE, token_id="tok-d")
        elapsed = time.monotonic() - t0
        assert elapsed < 0.5
        assert busy == {"ok": False, "error": {"code": "busy", "message": "Validation is currently busy; retry shortly.",
                                               "retry_after": 2}}
        # busy did NOT burn tok-d's validation allowance (max_validates_per_hour=2)
        release_analyse.set()
        t.join(10)
        assert holder_res["r"]["ok"]
        service._analyse = real_analyse
        assert service.validate_inputs("TATATECH", NARRATIVE, token_id="tok-d")["ok"]
        assert service.validate_inputs("TATATECH", NARRATIVE, token_id="tok-d")["ok"]
    finally:
        service.jobs.shutdown()


def test_validate_inputs_sanitizes_unexpected_exceptions_and_paths(tmp_path, monkeypatch):
    service = _service(tmp_path / "out")
    try:
        def crash_analyse(analyse_fn, sym, analyst_path):
            raise RuntimeError(
                "Traceback (most recent call last):\n"
                '  File "/app/equity_agent/pipeline.py", line 99, in analyse\n'
                f"OSError: cannot open {tmp_path / 'secret.db'} or /var/private/key.pem"
            )

        service._analyse = crash_analyse
        r = service.validate_inputs("TATATECH", NARRATIVE, token_id="tok-err")
        raw = json.dumps(r)
        assert not r["ok"] and r["error"]["code"] == "engine_error" and r["error"]["exit_code"] == 1
        assert "Traceback" not in raw and "/app/" not in raw and "/var/private" not in raw
        assert str(tmp_path) not in raw and "\n" not in r["error"]["message"]
    finally:
        service.jobs.shutdown()


# --------------------------------------------------------------------------- #
# render, summary and files
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def render(svc, draft):
    r = svc.start_render("TATATECH", NARRATIVE, ANALYST)
    assert r["ok"] and r["started"]
    job = svc.jobs.wait(r["job"]["job_id"], 300)
    assert job.status == "done", job.log_tail
    return r["job"]["job_id"]


def test_summary_and_files(svc, render):
    ws = svc.workspace()
    r = svc.get_summary_and_files(job_id=render)
    assert r["ok"] and r["ticker"] == "TATATECH" and r["job"]["job_id"] == render
    s = r["summary"]
    assert s["status"] == "ok" and s["report_stage"] == "final" and s["valuation"]["rating"]
    assert s == {**json.loads((ws / "TATATECH_summary.json").read_text(encoding="utf-8")),
                 "files": s["files"], "analyst_inputs": s["analyst_inputs"]}
    assert s["files"]["excel"] == "TATATECH_Financial_Model.xlsx"  # names, not server paths
    assert s["analyst_inputs"] == "TATATECH_analyst_inputs.json"
    assert str(svc.out) not in json.dumps(r)
    files = {f["key"]: f for f in r["files"]}
    assert {"excel", "pdf", "summary", "research_pack", "narrative", "analyst_inputs"} <= set(files)
    for f in files.values():
        path = ws / f["name"]
        assert f["bytes"] == path.stat().st_size and f["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        assert f["download_path"] == f"/files/TATATECH/{f['key']}"
    assert "contents" not in r
    by_ticker = svc.get_summary_and_files("tatatech")
    assert by_ticker["summary"] == s and by_ticker["files"] == r["files"]


def test_file_content_on_request_with_a_size_cap(svc, render):
    ws = svc.workspace()
    assert svc.cfg.max_file_bytes == 1_048_576  # 1 MB default cap (M4)
    pdf_bytes = (ws / "TATATECH_Equity_Research_Report.pdf").read_bytes()
    assert len(pdf_bytes) > svc.cfg.max_file_bytes  # full report PDF exceeds 1 MB default -> use GET /files/...
    default_res = svc.get_summary_and_files("TATATECH", include_content=["pdf", "TATATECH_Financial_Model.xlsx",
                                                                         "summary", "nope", "../secret", "/etc/passwd"])
    pdf_def, xlsx, summ, nope, escape, absolute = default_res["contents"]
    assert not pdf_def["ok"] and pdf_def["error"]["code"] == "file_too_large" and "content_base64" not in pdf_def
    assert xlsx["ok"] and base64.b64decode(xlsx["content_base64"]).startswith(b"PK")
    assert summ["ok"] and json.loads(base64.b64decode(summ["content_base64"]))["symbol"] == "TATATECH"
    for bad in (nope, escape, absolute):
        assert not bad["ok"] and bad["error"]["code"] == "not_found" and "content_base64" not in bad

    old = svc.cfg.max_file_bytes
    svc.cfg.max_file_bytes = 4 * 1024 * 1024  # explicit higher limit allows >1 MB PDF inline
    try:
        pdf_ok = svc.get_summary_and_files("TATATECH", include_content=["pdf"])["contents"][0]
        svc.cfg.max_file_bytes = 1000
        capped_xlsx = svc.get_summary_and_files("TATATECH", include_content=["excel"])["contents"][0]
    finally:
        svc.cfg.max_file_bytes = old
    data = base64.b64decode(pdf_ok["content_base64"])
    assert pdf_ok["ok"] and data.startswith(b"%PDF") and hashlib.sha256(data).hexdigest() == pdf_ok["sha256"]
    assert data == pdf_bytes
    assert not capped_xlsx["ok"] and capped_xlsx["error"]["code"] == "file_too_large"
    assert "content_base64" not in capped_xlsx


def test_summary_errors(svc, draft):
    assert svc.get_summary_and_files("TCS")["error"]["code"] == "not_found"
    assert svc.get_summary_and_files()["error"]["code"] == "missing_argument"
    assert svc.get_summary_and_files(job_id="nope")["error"]["code"] == "job_not_found"


def test_output_file_list_ignores_other_files(tmp_path):
    (tmp_path / "TCS_summary.json").write_text("{}")
    (tmp_path / "TCS_analyst_inputs.draft.json").write_text('{"draft": true}')
    (tmp_path / "TCS_notes.txt").write_text("x")
    (tmp_path / "TCSX_summary.json").write_text("{}")
    assert [f["name"] for f in output_files(tmp_path, "TCS")] == [
        "TCS_summary.json",
        "TCS_analyst_inputs.draft.json",
    ]


def test_draft_with_filings_exposes_analyst_inputs_draft_and_validates_filing_urls(tmp_path):
    import shutil

    # 1. Invalid filing_urls rejected cleanly by start_draft
    service = _service(tmp_path / "out_bad")
    try:
        for bad in (["file:///etc/passwd.xml"], ["https://evil.example/a.xml"], ["--render"], "not-a-list"):
            r = service.start_draft("TATATECH", filing_urls=bad)
            assert not r["ok"] and r["error"]["code"] == "invalid_filing_url"
    finally:
        service.jobs.shutdown()

    # 2. Real draft with filings in cache writes <SYM>_analyst_inputs.draft.json and exposes it via summary_and_files
    cache = tmp_path / "cache"
    shutil.copytree(FIXTURES, cache)
    shutil.copytree(ROOT / "tests" / "fixtures" / "filings" / "TATATECH", cache / "TATATECH" / "filings")
    cfg = ServerConfig(tokens=(TOKEN,), output_dir=tmp_path / "out", cache_dir=cache,
                       offline=True, rate_limit=100).validate()
    svc_filings = ToolService(cfg)
    try:
        started = svc_filings.start_draft("TATATECH")
        assert started["ok"] and started["started"]
        done = svc_filings.jobs.wait(started["job"]["job_id"], 300)
        assert done.status == "done", done.log_tail
        res = svc_filings.get_summary_and_files("TATATECH", include_content=["analyst_inputs_draft"])
        assert res["ok"]
        files = {f["key"]: f for f in res["files"]}
        assert "analyst_inputs_draft" in files
        assert files["analyst_inputs_draft"]["name"] == "TATATECH_analyst_inputs.draft.json"
        assert files["analyst_inputs_draft"]["download_path"] == "/files/TATATECH/analyst_inputs_draft"
        assert res["summary"]["files"]["analyst_inputs_draft"] == "TATATECH_analyst_inputs.draft.json"
        content = res["contents"][0]
        assert content["ok"] and content["key"] == "analyst_inputs_draft"
        draft_obj = json.loads(base64.b64decode(content["content_base64"]))
        assert draft_obj["draft"] is True and draft_obj["symbol"] == "TATATECH"
        assert len(draft_obj["revenue_build"]["segments"]) == 2
    finally:
        svc_filings.jobs.shutdown()


def test_running_job_is_not_served(tmp_path):
    import threading

    release = threading.Event()

    def runner(job, cmd, env, manager):
        release.wait(30)
        return 0, ""

    from equity_agent.server.jobs import JobManager

    cfg = ServerConfig(tokens=(TOKEN,), output_dir=tmp_path / "out", cache_dir=FIXTURES, offline=True).validate()
    service = ToolService(cfg, JobManager(cfg, runner=runner))
    try:
        job_id = service.start_draft("TCS")["job"]["job_id"]
        for r in (service.get_research_pack(job_id=job_id), service.get_summary_and_files(job_id=job_id)):
            assert not r["ok"] and r["error"]["code"] == "job_not_finished"
        again = service.start_draft("TCS")
        assert again["started"] is False and again["job"]["job_id"] == job_id
    finally:
        release.set()
        service.jobs.shutdown()


def test_two_tokens_on_same_ticker_are_strictly_isolated(tmp_path):
    from equity_agent.server.jobs import JobManager
    from equity_agent.server.security import token_id

    tok_a = token_id("token-alpha-0123456789abcdef")
    tok_b = token_id("token-bravo-0123456789abcdef")

    def runner(job, cmd, env, manager):
        ws = manager.workspace(job.token_id)
        ws.mkdir(parents=True, exist_ok=True)
        (ws / f"{job.ticker}_research_pack.json").write_text(
            json.dumps({"owner": job.token_id, "ticker": job.ticker})
        )
        (ws / f"{job.ticker}_summary.json").write_text(
            json.dumps({"status": "ok", "owner": job.token_id,
                        "report_stage": "final" if job.kind == "render" else "draft"})
        )
        (ws / f"{job.ticker}_Equity_Research_Report.pdf").write_bytes(f"%PDF-{job.token_id}".encode())
        return 0, ""

    cfg = ServerConfig(tokens=(TOKEN,), output_dir=tmp_path / "out", cache_dir=FIXTURES, offline=True).validate()
    service = ToolService(cfg, JobManager(cfg, runner=runner))
    try:
        # 1. token_a finishes a TCS draft
        da = service.start_draft("TCS", token_id=tok_a)
        assert da["ok"] and da["started"]
        job_a = da["job"]["job_id"]
        service.jobs.wait(job_a, 10)

        # 2. token_b cannot read token_a's job_status, research_pack, or summary_and_files (by ticker or job_id)
        for bad in (
            service.job_status(job_a, token_id=tok_b),
            service.get_research_pack(job_id=job_a, token_id=tok_b),
            service.get_summary_and_files(job_id=job_a, token_id=tok_b),
        ):
            assert not bad["ok"] and bad["error"]["code"] == "job_not_found"
        for not_there in (
            service.get_research_pack("TCS", token_id=tok_b),
            service.get_summary_and_files("TCS", token_id=tok_b),
        ):
            assert not not_there["ok"] and not_there["error"]["code"] == "not_found"

        # 3. token_b starting TCS does NOT reuse token_a's fresh draft
        db = service.start_draft("TCS", token_id=tok_b)
        assert db["ok"] and db["started"] is True and db["job"]["job_id"] != job_a
        job_b = db["job"]["job_id"]
        service.jobs.wait(job_b, 10)
        assert service.get_research_pack("TCS", token_id=tok_a)["research_pack"]["owner"] == tok_a
        assert service.get_research_pack("TCS", token_id=tok_b)["research_pack"]["owner"] == tok_b

        # 4. token_a renders with narrative + analyst_inputs; token_b renders WITHOUT analyst_inputs
        ra = service.start_render("TCS", {"symbol": "TCS", "client": "A"}, {"symbol": "TCS", "k": 1}, token_id=tok_a)
        service.jobs.wait(ra["job"]["job_id"], 10)
        rb = service.start_render("TCS", {"symbol": "TCS", "client": "B"}, None, token_id=tok_b)
        service.jobs.wait(rb["job"]["job_id"], 10)

        # token_a's narrative and analyst_inputs are untouched by token_b
        sa = service.get_summary_and_files("TCS", include_content=["narrative", "analyst_inputs", "pdf"],
                                           token_id=tok_a)
        sb = service.get_summary_and_files("TCS", include_content=["narrative", "analyst_inputs", "pdf"],
                                           token_id=tok_b)
        contents_a = {c["key"]: c for c in sa["contents"]}
        contents_b = {c["key"]: c for c in sb["contents"]}
        assert json.loads(base64.b64decode(contents_a["narrative"]["content_base64"]))["client"] == "A"
        assert json.loads(base64.b64decode(contents_a["analyst_inputs"]["content_base64"]))["k"] == 1
        assert base64.b64decode(contents_a["pdf"]["content_base64"]) == f"%PDF-{tok_a}".encode()
        assert json.loads(base64.b64decode(contents_b["narrative"]["content_base64"]))["client"] == "B"
        assert not contents_b["analyst_inputs"]["ok"] and contents_b["analyst_inputs"]["error"]["code"] == "not_found"
        assert base64.b64decode(contents_b["pdf"]["content_base64"]) == f"%PDF-{tok_b}".encode()
    finally:
        service.jobs.shutdown()


def test_real_batch_and_get_batch_coverage_and_isolation(tmp_path):
    service = _service(tmp_path / "out")
    try:
        # Before any batch: get_batch_coverage returns not_found; invalid batch args fail cleanly
        assert service.get_batch_coverage(token_id="tok_a")["error"]["code"] == "not_found"
        assert service.start_batch([], token_id="tok_a")["error"]["code"] == "invalid_ticker"
        assert service.start_batch(["TCS", "../evil"], token_id="tok_a")["error"]["code"] == "invalid_ticker"
        assert service.start_batch(["TCS"], fresh_hours=-1.0, token_id="tok_a")["error"]["code"] == "invalid_argument"

        # Real offline batch across an industrial fixture + rejected insurer (exits 0: 1 ok, 1 rejected)
        started = service.start_batch(["tatatech.ns", INSURER, "TATATECH"], token_id="tok_a")
        assert started["ok"] and started["started"] is True
        batch_id = started["job"]["job_id"]
        assert started["job"]["kind"] == "batch" and started["job"]["ticker"] == "_BATCH"
        assert started["job"]["tickers"] == ["TATATECH", INSURER]

        done = service.jobs.wait(batch_id, 300)
        assert (done.status, done.exit_code, done.report_stage) == ("done", 0, "draft"), done.log_tail

        # Single-ticker resolvers reject a batch job_id with job_ticker_mismatch
        assert service.get_research_pack(job_id=batch_id, token_id="tok_a")["error"]["code"] == "job_ticker_mismatch"
        assert service.get_summary_and_files(job_id=batch_id, token_id="tok_a")["error"]["code"] == "job_ticker_mismatch"
        assert service.get_research_pack("TATATECH", token_id="tok_a")["ok"]

        # get_batch_coverage returns coverage.json, all 3 batch files, and base64 contents on request
        cov_res = service.get_batch_coverage(
            include_content=["coverage_json", "coverage_excel", "coverage_pdf", "nope", "../secret"],
            token_id="tok_a",
        )
        assert cov_res["ok"] and cov_res["job"]["job_id"] == batch_id
        cov = cov_res["coverage"]
        assert cov["complete"] is True and cov["exit_code"] == 0
        assert cov["counts"]["ok"] == 1 and cov["counts"]["rejected"] == 1 and cov["counts"]["failed"] == 0
        assert cov["ranking"] == ["TATATECH"]
        files = {f["key"]: f for f in cov_res["files"]}
        assert set(files) == {"coverage_json", "coverage_excel", "coverage_pdf"}
        for key, f in files.items():
            assert f["download_path"] == f"/files/_batch/{key}"
        c_json, c_xlsx, c_pdf, c_nope, c_esc = cov_res["contents"]
        assert c_json["ok"] and json.loads(base64.b64decode(c_json["content_base64"])) == cov
        assert c_xlsx["ok"] and base64.b64decode(c_xlsx["content_base64"]).startswith(b"PK")
        assert c_pdf["ok"] and base64.b64decode(c_pdf["content_base64"]).startswith(b"%PDF")
        assert not c_nope["ok"] and c_nope["error"]["code"] == "not_found"
        assert not c_esc["ok"] and c_esc["error"]["code"] == "not_found"

        # Inline size cap enforced on get_batch_coverage
        old_cap = service.cfg.max_file_bytes
        service.cfg.max_file_bytes = 200
        try:
            too_big = service.get_batch_coverage(include_content=["coverage_pdf"], token_id="tok_a")["contents"][0]
        finally:
            service.cfg.max_file_bytes = old_cap
        assert not too_big["ok"] and too_big["error"]["code"] == "file_too_large"

        # Cross-token isolation: tok_b cannot read tok_a's batch job or batch coverage
        assert service.job_status(batch_id, token_id="tok_b")["error"]["code"] == "job_not_found"
        assert service.get_batch_coverage(token_id="tok_b")["error"]["code"] == "not_found"
    finally:
        service.jobs.shutdown()


def test_get_batch_coverage_refuses_while_batch_is_running(tmp_path):
    import threading
    from equity_agent.server.jobs import JobManager

    release = threading.Event()

    def runner(job, cmd, env, manager):
        release.wait(30)
        return 0, ""

    cfg = ServerConfig(tokens=(TOKEN,), output_dir=tmp_path / "out", cache_dir=FIXTURES, offline=True).validate()
    service = ToolService(cfg, JobManager(cfg, runner=runner))
    try:
        started = service.start_batch(["TCS", "RELIANCE"], token_id="tok_a")
        assert started["ok"]
        not_done = service.get_batch_coverage(token_id="tok_a")
        assert not not_done["ok"] and not_done["error"]["code"] == "job_not_finished"
        dup = service.start_batch(["MARUTI"], token_id="tok_a")
        assert not dup["ok"] and dup["error"]["code"] == "job_already_running"
        collide = service.start_draft("TCS", token_id="tok_a")
        assert not collide["ok"] and collide["error"]["code"] == "job_already_running"
    finally:
        release.set()
        service.jobs.shutdown()
