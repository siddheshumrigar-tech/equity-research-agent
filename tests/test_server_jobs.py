"""Tool server job model: lifecycle, exit codes, one job per ticker, fresh-draft reuse, rate limit, persistence
across a restart and interrupted jobs. Real jobs run the CLI offline against the fixtures; the concurrency rules
use a stand-in runner so they need no timing. The ``mcp`` package is not needed."""
import json
import threading
import time
from pathlib import Path

import pytest

from equity_agent.server.config import ServerConfig
from equity_agent.server.jobs import (BATCH, BATCH_TICKER, DONE, DRAFT, FAILED, QUEUED, RENDER, RUNNING, TIMED_OUT,
                                      Job, JobManager)
from equity_agent.server.security import SecurityError

from coverage_helpers import INSURER, rejected_cache

ROOT = Path(__file__).resolve().parents[1]
# the industrial fixtures plus a synthetic insurer, the company type that is still rejected with exit 3
FIXTURES = rejected_cache()
AGENT = ROOT / "tests" / "fixtures" / "agent"
TOKEN = "test-token-0123456789abcdef"


def _cfg(out, **kw):
    kw.setdefault("rate_limit", 100)
    return ServerConfig(tokens=(TOKEN,), output_dir=out, cache_dir=FIXTURES, offline=True, **kw).validate()


class Gate:
    """Stand-in runner: every job blocks until released, then returns the queued result (default exit 0) and
    writes the files a draft would."""

    def __init__(self):
        self.release = threading.Event()
        self.started = threading.Event()
        self.results = []
        self.commands = []

    def __call__(self, job, cmd, env, manager):
        self.commands.append(cmd)
        self.started.set()
        assert self.release.wait(30)
        code = self.results.pop(0) if self.results else 0
        if code == 0:
            ws = manager.workspace(job.token_id)
            ws.mkdir(parents=True, exist_ok=True)
            if job.kind == BATCH:
                (ws / "coverage.json").write_text(json.dumps({"schema": 1, "report_stage": "draft", "tickers": []}))
            else:
                (ws / f"{job.ticker}_research_pack.json").write_text("{}")
                (ws / f"{job.ticker}_summary.json").write_text(json.dumps(
                    {"status": "ok", "report_stage": "final" if job.kind == RENDER else "draft"}))
        return code, "log line"


def _wait_status(mgr, job_id, status, timeout=10, token_id="default"):
    end = time.time() + timeout
    while time.time() < end:
        if mgr.get(job_id, token_id=token_id).status == status:
            return
        time.sleep(0.01)
    raise AssertionError(f"job did not reach {status}: {mgr.get(job_id, token_id=token_id).status}")


@pytest.fixture()
def gated(tmp_path):
    gate = Gate()
    mgr = JobManager(_cfg(tmp_path / "out"), runner=gate)
    yield mgr, gate
    gate.release.set()
    mgr.shutdown()


# --------------------------------------------------------------------------- #
# rules, with the stand-in runner
# --------------------------------------------------------------------------- #
def test_start_returns_at_once_and_job_runs_in_background(gated):
    mgr, gate = gated
    t = time.time()
    job, note = mgr.start_draft("tcs")
    assert time.time() - t < 1 and note == ""
    assert job.ticker == "TCS" and job.kind == DRAFT and job.status in (QUEUED, RUNNING) and job.exit_code is None
    _wait_status(mgr, job.id, RUNNING)
    assert mgr.get(job.id).started_at
    gate.release.set()
    done = mgr.wait(job.id, 10)
    assert (done.status, done.exit_code, done.error, done.report_stage) == (DONE, 0, None, "draft")
    assert done.finished_at and done.public()["job_id"] == job.id


def test_second_start_for_a_busy_ticker_returns_the_same_job(gated):
    mgr, gate = gated
    first, _ = mgr.start_draft("TCS")
    again, note = mgr.start_draft("TCS", refresh=True)
    assert again.id == first.id and "already" in note
    render, note = mgr.start_render("TCS.NS", "{}", None)  # a render must not run beside the draft either
    assert render.id == first.id and "NOT started" in note
    other, note = mgr.start_draft("RELIANCE")  # another ticker gets its own job
    assert other.id != first.id and note == ""
    assert len(mgr.jobs()) == 2
    gate.release.set()
    mgr.wait(first.id, 10)
    mgr.wait(other.id, 10)
    assert len(gate.commands) == 2


def test_jobs_run_one_at_a_time_by_default(gated):
    mgr, gate = gated
    a, _ = mgr.start_draft("TCS")
    b, _ = mgr.start_draft("RELIANCE")
    _wait_status(mgr, a.id, RUNNING)
    time.sleep(0.1)
    assert mgr.get(b.id).status == QUEUED  # max_parallel = 1: the second waits
    gate.release.set()
    assert mgr.wait(b.id, 10).status == DONE


def test_fresh_draft_is_reused_unless_refresh(gated):
    mgr, gate = gated
    gate.release.set()
    first, _ = mgr.start_draft("TCS")
    mgr.wait(first.id, 10)
    again, note = mgr.start_draft("TCS")
    assert again.id == first.id and "fresh" in note and len(gate.commands) == 1
    forced, note = mgr.start_draft("TCS", refresh=True)
    assert forced.id != first.id and note == ""
    mgr.wait(forced.id, 10)
    assert "--refresh" in gate.commands[-1] and "--refresh" not in gate.commands[0]
    # not fresh once the pack is gone, or once the draft is older than draft_ttl
    mgr.pack_path("TCS").unlink()
    third, note = mgr.start_draft("TCS")
    assert third.id != forced.id and note == ""
    mgr.wait(third.id, 10)
    mgr.get(third.id).finished_ts -= mgr.cfg.draft_ttl + 1
    fourth, note = mgr.start_draft("TCS")
    assert fourth.id != third.id and note == ""


def test_start_draft_with_filing_urls_passes_flags_and_bypasses_fresh_reuse(gated):
    mgr, gate = gated
    gate.release.set()
    first, _ = mgr.start_draft("TCS")
    mgr.wait(first.id, 10)
    url1 = "https://nsearchives.nseindia.com/corporate/xbrl/INDAS_1.xml"
    url2 = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/INDAS_2.xml"
    with_filings, note = mgr.start_draft("TCS", filing_urls=[url1, url2, url1])
    assert with_filings.id != first.id and note == ""
    assert with_filings.filing_urls == [url1, url2]
    assert with_filings.public()["filing_urls"] == [url1, url2]
    mgr.wait(with_filings.id, 10)
    assert gate.commands[-1][-4:] == ["--fetch-filing", url1, "--fetch-filing", url2]
    before_hits = len(mgr.limiter._events.get("default", ()))
    for bad in (["/etc/passwd.xml"], ["http://nsearchives.nseindia.com/a.xml"], ["--render"]):
        with pytest.raises(SecurityError) as exc:
            mgr.start_draft("TCS", filing_urls=bad)
        assert exc.value.code == "invalid_filing_url"
    assert len(mgr.limiter._events.get("default", ())) == before_hits


def test_batch_job_lifecycle_flags_and_persistence(tmp_path):
    gate = Gate()
    gate.release.set()
    out = tmp_path / "out"
    mgr = JobManager(_cfg(out), runner=gate)
    try:
        job = mgr.start_batch(["tcs.ns", "TATATECH", "TCS", "m&m.bo"],
                              refresh=True, refresh_if_new_results=True, fresh_hours=12.0, token_id="tok_batch")
        assert job.kind == BATCH and job.step == BATCH and job.ticker == BATCH_TICKER
        assert job.tickers == ["TCS", "TATATECH", "M&M"]
        pub = job.public()
        assert pub["kind"] == "batch" and pub["ticker"] == "_BATCH" and pub["tickers"] == ["TCS", "TATATECH", "M&M"]
        assert pub["refresh"] is True and pub["refresh_if_new_results"] is True and pub["fresh_hours"] == 12.0
        done = mgr.wait(job.id, 10)
        assert (done.status, done.exit_code, done.report_stage) == (DONE, 0, "draft")
        ws = mgr.workspace("tok_batch")
        cmd = gate.commands[0]
        assert cmd[-11:] == [
            "--tickers", "TCS,TATATECH,M&M",
            "--output-dir", str(ws),
            "--cache-dir", str(FIXTURES),
            "--fresh-hours", "12.0",
            "--offline",
            "--refresh",
            "--refresh-if-new-results",
        ]
    finally:
        mgr.shutdown()

    mgr2 = JobManager(_cfg(out), runner=Gate())
    try:
        reloaded = mgr2.get(job.id, token_id="tok_batch")
        assert reloaded.status == DONE and reloaded.kind == BATCH and reloaded.tickers == ["TCS", "TATATECH", "M&M"]
        assert mgr2.get(job.id, token_id="other_tok") is None
    finally:
        mgr2.shutdown()


def test_batch_and_single_ticker_collision_checks(tmp_path):
    block_events = {}
    lock = threading.Lock()

    def step_runner(job, cmd, env, manager):
        with lock:
            ev = block_events.setdefault(job.id, threading.Event())
        assert ev.wait(30)
        return 0, ""

    mgr = JobManager(_cfg(tmp_path / "out", max_parallel=1, max_queued_per_token=4, max_queued=8, rate_limit=10),
                     runner=step_runner)
    try:
        # 1. Active batch blocks a second batch for the same token and blocks single-ticker jobs for its symbols
        b1 = mgr.start_batch(["TCS", "RELIANCE"], token_id="tok_a")
        _wait_status(mgr, b1.id, RUNNING, token_id="tok_a")
        hits_before = len(mgr.limiter._events["tok_a"])
        with pytest.raises(SecurityError) as exc:
            mgr.start_batch(["MARUTI"], token_id="tok_a")
        assert exc.value.code == "job_already_running"
        with pytest.raises(SecurityError) as exc:
            mgr.start_draft("tcs.ns", token_id="tok_a")
        assert exc.value.code == "job_already_running"
        with pytest.raises(SecurityError) as exc:
            mgr.start_render("RELIANCE", "{}", token_id="tok_a")
        assert exc.value.code == "job_already_running"
        assert len(mgr.limiter._events["tok_a"]) == hits_before  # rejected collisions do not burn rate-limit hits

        # Disjoint ticker for the same token CAN queue while batch runs
        maruti, note = mgr.start_draft("MARUTI", token_id="tok_a")
        assert note == "" and maruti.status == QUEUED

        # Another token is completely independent: can start a batch with TCS and single-ticker jobs
        b2 = mgr.start_batch(["TCS"], token_id="tok_b")
        assert b2.status == QUEUED

        # 2. Active single-ticker job blocks start_batch containing that ticker for the same token
        t_single, _ = mgr.start_draft("TATATECH", token_id="tok_c")
        assert t_single.status == QUEUED
        with pytest.raises(SecurityError) as exc:
            mgr.start_batch(["ASIANPAINT", "tatatech.ns"], token_id="tok_c")
        assert exc.value.code == "job_already_running"
        # Disjoint batch for tok_c succeeds
        b_disjoint = mgr.start_batch(["ASIANPAINT"], token_id="tok_c")
        assert b_disjoint.status == QUEUED

        for jid in (b1.id, maruti.id, b2.id, t_single.id, b_disjoint.id):
            with lock:
                block_events.setdefault(jid, threading.Event()).set()
        for jid in (b1.id, maruti.id, b2.id, t_single.id, b_disjoint.id):
            assert mgr.wait(jid, 10).status == DONE
    finally:
        for ev in list(block_events.values()):
            ev.set()
        mgr.shutdown()


def test_failed_draft_is_not_reused(gated):
    mgr, gate = gated
    gate.release.set()
    gate.results = [4]
    first, _ = mgr.start_draft("TCS")
    assert mgr.wait(first.id, 10).status == FAILED
    again, note = mgr.start_draft("TCS")
    assert again.id != first.id and note == ""


@pytest.mark.parametrize("code, name", [(1, "engine_error"), (2, "symbol_not_found"),
                                        (3, "company_type_not_supported"), (4, "data_validation_failed"),
                                        (5, "network_failure"), (6, "inputs_invalid")])
def test_exit_code_becomes_structured_error(gated, code, name):
    mgr, gate = gated
    gate.release.set()
    gate.results = [code]
    job, _ = mgr.start_draft("TCS")
    done = mgr.wait(job.id, 10)
    assert done.status == FAILED and done.exit_code == code
    assert done.error["code"] == name and done.error["exit_code"] == code
    assert done.error["message"] == f"Engine exited with code {code}."
    assert done.log_tail == "log line" and "log_tail" not in done.public()


def test_failed_job_never_leaks_stderr_tracebacks_or_server_paths(tmp_path):
    secret_trace = (
        "Traceback (most recent call last):\n"
        '  File "/app/equity_agent/internal/secret_module.py", line 42, in boom\n'
        "    open('/var/secrets/private_token.txt')\n"
        "FileNotFoundError: [Errno 2] No such file or directory: '/var/secrets/private_token.txt'\n"
    )

    def trace_runner(job, cmd, env, manager):
        if job.ticker == "TCS":
            return 1, secret_trace
        if job.ticker == "RELIANCE":
            ws = manager.workspace(job.token_id)
            ws.mkdir(parents=True, exist_ok=True)
            (ws / "RELIANCE_summary.json").write_text(json.dumps({
                "status": "error",
                "exit_code": 1,
                "error_type": "FileNotFoundError",
                "message": f"[Errno 2] No such file: '{ws / 'secret_internal.json'}' or '/etc/shadow'",
            }))
            return 1, secret_trace
        raise OSError("/srv/secret/worker_crash.py: permission denied")

    mgr = JobManager(_cfg(tmp_path / "out"), runner=trace_runner)
    try:
        j1, _ = mgr.start_draft("TCS")
        d1 = mgr.wait(j1.id, 10)
        assert d1.status == FAILED and d1.error["message"] == "Engine exited with code 1."
        assert "secret_module" in d1.log_tail  # preserved server-side on Job
        pub1 = json.dumps(d1.public())
        assert "Traceback" not in pub1 and "/app/" not in pub1 and "/var/secrets" not in pub1

        j2, _ = mgr.start_draft("RELIANCE")
        d2 = mgr.wait(j2.id, 10)
        assert d2.status == FAILED
        pub2 = json.dumps(d2.public())
        assert str(tmp_path) not in pub2 and "/etc/shadow" not in pub2 and "Traceback" not in pub2

        j3, _ = mgr.start_draft("MARUTI")
        d3 = mgr.wait(j3.id, 10)
        assert d3.status == FAILED and d3.error["message"] == "Engine exited with code 1."
        assert "/srv/secret" in d3.log_tail and "/srv/secret" not in json.dumps(d3.public())
    finally:
        mgr.shutdown()


def test_timeout_is_reported(gated):
    mgr, gate = gated
    gate.release.set()
    gate.results = [TIMED_OUT]
    job, _ = mgr.start_draft("TCS")
    done = mgr.wait(job.id, 10)
    assert done.status == FAILED and done.exit_code is None and done.error["code"] == "timeout"


def test_command_line_is_built_from_validated_parts(gated):
    mgr, gate = gated
    gate.release.set()
    job, _ = mgr.start_draft("m&m.ns", refresh=True)
    mgr.wait(job.id, 10)
    cmd = gate.commands[0]
    ws = mgr.workspace()
    assert cmd[-6:] == ["--ticker=M&M", "--output-dir", str(ws), "--cache-dir", str(FIXTURES), "--offline"] \
        or cmd[-7:] == ["--ticker=M&M", "--output-dir", str(ws), "--cache-dir", str(FIXTURES), "--offline",
                        "--refresh"]
    assert "--refresh" in cmd and "--render" not in cmd and "--pptx" not in cmd
    for bad in ("../x", "--render", "A/B", ""):
        with pytest.raises(SecurityError):
            mgr.start_draft(bad)
        with pytest.raises(SecurityError):
            mgr.start_render(bad, "{}")
    assert len(mgr.jobs()) == 1
    env = mgr.environment()
    assert "EQUITY_AGENT_SERVER_TOKEN" not in env and Path(env["EQUITY_AGENT_RUN_LOG_DIR"]).parent == ws
    # the pitch deck and the sector report: fixed flags from booleans; a deck never reuses a fresh draft
    deck, _ = mgr.start_draft("TCS", pptx=True)
    mgr.wait(deck.id, 10)
    assert gate.commands[-1][-1] == "--pptx" and deck.public()["pptx"] is True
    render, _ = mgr.start_render("TCS", "{}", pptx=True)
    mgr.wait(render.id, 10)
    assert gate.commands[-1][-2:] == ["--render", "--pptx"]
    batch = mgr.start_batch(["TCS", "INFY"], sector_report=True)
    mgr.wait(batch.id, 10)
    assert gate.commands[-1][-1] == "--sector-report" and batch.public()["sector_report"] is True


def test_render_inputs_are_written_as_content_inside_the_output_dir(gated):
    mgr, gate = gated
    gate.release.set()
    ws = mgr.workspace()
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "TCS_analyst_inputs.json").write_text('{"old": true}')
    job, _ = mgr.start_render("TCS", '{"symbol": "TCS"}', '{"symbol": "TCS", "x": 1}')
    done = mgr.wait(job.id, 10)
    assert done.status == DONE and done.report_stage == "final" and "--render" in gate.commands[0]
    assert json.loads((ws / "TCS_narrative.json").read_text()) == {"symbol": "TCS"}
    assert json.loads((ws / "TCS_analyst_inputs.json").read_text()) == {"symbol": "TCS", "x": 1}
    # a render without analyst inputs applies none: the earlier file is removed
    job, _ = mgr.start_render("TCS", '{"symbol": "TCS"}')
    mgr.wait(job.id, 10)
    assert not (ws / "TCS_analyst_inputs.json").exists()
    assert sorted(p.name for p in mgr.dir.iterdir()) == sorted(f"{j.id}.json" for j in mgr.jobs())  # inputs cleaned


def test_per_token_workspace_and_job_isolation(tmp_path):
    gate = Gate()
    out = tmp_path / "out"
    mgr = JobManager(_cfg(out), runner=gate)
    try:
        # token_a starts TCS; token_b can also start TCS (scoped per token, not colliding)
        ja, note_a = mgr.start_draft("TCS", token_id="token_a")
        jb, note_b = mgr.start_draft("TCS", token_id="token_b")
        assert note_a == "" and note_b == "" and ja.id != jb.id
        # ownership checks on get() and status(): neither token sees the other's job
        assert mgr.get(ja.id, token_id="token_a") is ja
        assert mgr.get(ja.id, token_id="token_b") is None
        assert mgr.get(jb.id, token_id="token_a") is None
        assert mgr.status(ja.id, token_id="token_b") is None
        assert mgr.status(ja.id, token_id="token_a")["job_id"] == ja.id
        gate.release.set()
        mgr.wait(ja.id, 10)
        mgr.wait(jb.id, 10)
        # fresh draft reuse is scoped per token: token_c starting TCS does NOT reuse token_a's draft
        jc, note_c = mgr.start_draft("TCS", token_id="token_c")
        assert note_c == "" and jc.id not in (ja.id, jb.id)
        mgr.wait(jc.id, 10)
        reuse_a, note_ra = mgr.start_draft("TCS", token_id="token_a")
        assert reuse_a.id == ja.id and "fresh" in note_ra
        # render inputs are isolated: token_b rendering without analyst_inputs leaves token_a's intact
        ra, _ = mgr.start_render("TCS", '{"symbol": "TCS", "who": "a"}', '{"symbol": "TCS", "ai": 1}',
                                 token_id="token_a")
        mgr.wait(ra.id, 10)
        rb, _ = mgr.start_render("TCS", '{"symbol": "TCS", "who": "b"}', None, token_id="token_b")
        mgr.wait(rb.id, 10)
        assert json.loads((mgr.workspace("token_a") / "TCS_narrative.json").read_text())["who"] == "a"
        assert json.loads((mgr.workspace("token_a") / "TCS_analyst_inputs.json").read_text())["ai"] == 1
        assert json.loads((mgr.workspace("token_b") / "TCS_narrative.json").read_text())["who"] == "b"
        assert not (mgr.workspace("token_b") / "TCS_analyst_inputs.json").exists()
    finally:
        gate.release.set()
        mgr.shutdown()

    # restart reloads jobs from every output/<token_id>/.jobs/ and preserves ownership
    mgr2 = JobManager(_cfg(out), runner=Gate())
    try:
        assert mgr2.get(ja.id, token_id="token_a").status == DONE
        assert mgr2.get(ja.id, token_id="token_b") is None
        assert mgr2.get(jb.id, token_id="token_b").status == DONE
        assert mgr2.get(jb.id, token_id="token_a") is None
    finally:
        mgr2.shutdown()


def test_rate_limit_on_job_starts_per_token(tmp_path):
    gate = Gate()
    gate.release.set()
    mgr = JobManager(_cfg(tmp_path / "out", rate_limit=2, rate_window=3600), runner=gate)
    try:
        a, _ = mgr.start_draft("TCS", token_id="tok-a")
        b, _ = mgr.start_draft("RELIANCE", token_id="tok-a")
        with pytest.raises(SecurityError) as exc:
            mgr.start_draft("MARUTI", token_id="tok-a")
        assert exc.value.code == "rate_limited"
        with pytest.raises(SecurityError):
            mgr.start_render("MARUTI", "{}", token_id="tok-a")
        mgr.wait(a.id, 10)
        again, note = mgr.start_draft("TCS", token_id="tok-a")  # returning an existing job costs nothing
        assert again.id == a.id and note
        c, _ = mgr.start_draft("MARUTI", token_id="tok-b")  # another token has its own allowance
        assert c.id not in (a.id, b.id)
        assert len(mgr.jobs()) == 3
    finally:
        mgr.shutdown()


def test_queue_caps_per_token_and_global_and_queue_position(tmp_path):
    block_events = {}
    entered = {}
    lock = threading.Lock()

    def step_runner(job, cmd, env, manager):
        with lock:
            ev = block_events.setdefault(job.id, threading.Event())
            st = entered.setdefault(job.id, threading.Event())
        st.set()
        assert ev.wait(30)
        return 0, ""

    cfg = _cfg(tmp_path / "out", max_parallel=1, max_queued_per_token=2, max_queued=3, rate_limit=4)
    mgr = JobManager(cfg, runner=step_runner)
    try:
        # 1. Start running job for tok-a (max_parallel=1)
        running, _ = mgr.start_draft("TCS", token_id="tok-a")
        _wait_status(mgr, running.id, RUNNING, token_id="tok-a")
        assert running.public()["queue_position"] is None

        # 2. Queue 2 jobs for tok-a -> hits max_queued_per_token=2
        q1, _ = mgr.start_draft("RELIANCE", token_id="tok-a")
        q2, _ = mgr.start_draft("MARUTI", token_id="tok-a")
        assert q1.status == QUEUED and q1.public()["queue_position"] == 1
        assert q2.status == QUEUED and q2.public()["queue_position"] == 2

        # 3. 3rd queued job for tok-a is rejected with queue_full without consuming the 4th rate_limit slot
        assert len(mgr.limiter._events["tok-a"]) == 3
        with pytest.raises(SecurityError) as exc:
            mgr.start_draft("TATATECH", token_id="tok-a")
        assert exc.value.code == "queue_full"
        with pytest.raises(SecurityError) as exc:
            mgr.start_render("TATATECH", "{}", token_id="tok-a")
        assert exc.value.code == "queue_full"
        assert len(mgr.limiter._events["tok-a"]) == 3  # no slot burned on queue_full

        # Returning an already active job still works while the queue is full
        same, note = mgr.start_draft("TCS", token_id="tok-a")
        assert same.id == running.id and "already" in note

        # 4. tok-b queues 1 job -> queue_position=3, hitting global max_queued=3
        q3, _ = mgr.start_draft("TCS", token_id="tok-b")
        assert q3.status == QUEUED and q3.public()["queue_position"] == 3

        # 5. Global queue_full rejects tok-c WITHOUT consuming tok-c's rate_limit slot
        with pytest.raises(SecurityError) as exc:
            mgr.start_draft("TCS", token_id="tok-c")
        assert exc.value.code == "queue_full"
        assert len(mgr.limiter._events.get("tok-c", ())) == 0

        # 6. Finish `running`: `q1` becomes RUNNING (queue_position=None), `q2` shifts to 1, `q3` shifts to 2
        block_events[running.id].set()
        mgr.wait(running.id, 10)
        _wait_status(mgr, q1.id, RUNNING, token_id="tok-a")
        assert q1.public()["queue_position"] is None
        assert q2.public()["queue_position"] == 1
        assert q3.public()["queue_position"] == 2

        for j in (q1, q2, q3):
            with lock:
                block_events.setdefault(j.id, threading.Event()).set()
        for j in (q1, q2, q3):
            assert mgr.wait(j.id, 10).public()["queue_position"] is None
    finally:
        for ev in list(block_events.values()):
            ev.set()
        mgr.shutdown()


# --------------------------------------------------------------------------- #
# persistence
# --------------------------------------------------------------------------- #
def test_finished_jobs_survive_a_restart(tmp_path):
    gate = Gate()
    gate.release.set()
    gate.results = [0, 6]
    mgr = JobManager(_cfg(tmp_path / "out"), runner=gate)
    ok, _ = mgr.start_draft("TCS")
    mgr.wait(ok.id, 10)
    bad, _ = mgr.start_render("TCS", "{}")
    mgr.wait(bad.id, 10)
    mgr.shutdown()

    gate2 = Gate()
    mgr2 = JobManager(_cfg(tmp_path / "out"), runner=gate2)
    try:
        got = mgr2.get(ok.id)
        assert (got.status, got.exit_code, got.ticker, got.kind) == (DONE, 0, "TCS", DRAFT) and not got.interrupted
        got_bad = mgr2.get(bad.id)
        assert (got_bad.status, got_bad.exit_code, got_bad.error["code"]) == (FAILED, 6, "inputs_invalid")
        again, note = mgr2.start_draft("TCS")  # the finished draft is still fresh after the restart
        assert again.id == ok.id and "fresh" in note and gate2.commands == []
    finally:
        gate2.release.set()
        mgr2.shutdown()


def test_jobs_found_running_at_startup_are_marked_interrupted(tmp_path):
    out = tmp_path / "out"
    jobs = out / ".jobs"
    jobs.mkdir(parents=True)
    for status in (RUNNING, QUEUED):
        job = Job(id=f"{status}0001", kind=DRAFT, ticker="TCS", status=status)
        (jobs / f"{job.id}.json").write_text(json.dumps(job.__dict__))
    (jobs / "garbage.json").write_text("{not json")  # an unreadable state file is skipped
    (jobs / "running0001.narrative.json").write_text("{}")
    mgr = JobManager(_cfg(out), runner=Gate())
    try:
        for status in (RUNNING, QUEUED):
            job = mgr.get(f"{status}0001")
            assert job.status == FAILED and job.interrupted and job.exit_code is None
            assert job.error["code"] == "interrupted" and job.finished_at
            assert json.loads((jobs / f"{job.id}.json").read_text())["status"] == FAILED  # written back
        assert mgr.get("garbage") is None
        assert not (jobs / "running0001.narrative.json").exists()
        assert mgr.active("TCS") is None  # the ticker is free again
    finally:
        mgr.shutdown()


def test_shutdown_marks_unfinished_jobs_interrupted(tmp_path):
    gate = Gate()
    mgr = JobManager(_cfg(tmp_path / "out"), runner=gate)
    running, _ = mgr.start_draft("TCS")
    queued, _ = mgr.start_draft("RELIANCE")
    _wait_status(mgr, running.id, RUNNING)
    gate.release.set()  # the stand-in has no process to stop; let it return
    mgr.shutdown()
    for job in (running, queued):
        saved = json.loads((mgr.dir / f"{job.id}.json").read_text())
        assert saved["status"] in (FAILED, DONE)
    assert json.loads((mgr.dir / f"{queued.id}.json").read_text())["interrupted"] is True
    with pytest.raises(SecurityError):
        mgr.start_draft("MARUTI")


# --------------------------------------------------------------------------- #
# the real CLI, offline against the fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def real(tmp_path_factory):
    mgr = JobManager(_cfg(tmp_path_factory.mktemp("server_jobs") / "out", max_parallel=2))
    yield mgr
    mgr.shutdown()


def test_real_draft_then_render(real):
    job, note = real.start_draft("tatatech")
    assert note == ""
    done = real.wait(job.id, 300)
    assert (done.status, done.exit_code, done.error, done.report_stage) == (DONE, 0, None, "draft"), done.log_tail
    ws = real.workspace()
    for name in ("TATATECH_Financial_Model.xlsx", "TATATECH_Equity_Research_Report.pdf", "TATATECH_summary.json",
                 "TATATECH_research_pack.json"):
        assert (ws / name).is_file(), name
    render, note = real.start_render("TATATECH", (AGENT / "TATATECH_narrative.json").read_text(encoding="utf-8"),
                                     (AGENT / "TATATECH_analyst_inputs.json").read_text(encoding="utf-8"))
    assert note == ""
    done = real.wait(render.id, 300)
    assert (done.status, done.exit_code, done.report_stage) == (DONE, 0, "final"), done.log_tail
    summary = json.loads((ws / "TATATECH_summary.json").read_text(encoding="utf-8"))
    assert summary["report_stage"] == "final" and summary["status"] == "ok"
    assert not list(real.out.parent.glob("**/learnings.json"))  # history is off in tests


def test_real_failures_carry_the_cli_exit_code(real):
    nar = json.loads((AGENT / "TATATECH_narrative.json").read_text(encoding="utf-8"))
    nar["headline"] = ""
    bank, _ = real.start_draft(INSURER)
    missing, _ = real.start_draft("NOSUCHCO")
    bank, missing = real.wait(bank.id, 300), real.wait(missing.id, 300)
    assert (bank.status, bank.exit_code, bank.error["code"]) == (FAILED, 3, "company_type_not_supported")
    assert bank.error["type"] == "BankNotSupported" and "insurer" in bank.error["message"].lower()
    assert (missing.status, missing.exit_code, missing.error["code"]) == (FAILED, 5, "network_failure")  # offline
    bad, _ = real.start_render("TATATECH", json.dumps(nar))
    bad = real.wait(bad.id, 300)
    assert (bad.status, bad.exit_code, bad.error["code"]) == (FAILED, 6, "inputs_invalid")
    assert "headline is required" in bad.error["message"] and bad.error["type"] == "InputValidationError"
