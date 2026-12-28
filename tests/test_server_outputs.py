"""Tool server exposure of the pitch deck and the sector report: the pptx / sector_report booleans become the
fixed CLI flags, a deck never reuses a fresh draft, the new output files are on the allow-lists and the MCP tools
advertise the parameters. Uses a stand-in runner (no engine run) and the plain fixtures as the cache."""
import asyncio
import json
import threading
from pathlib import Path

import pytest

from equity_agent.server.config import ServerConfig
from equity_agent.server.jobs import BATCH, DONE, RENDER, JobManager
from equity_agent.server.service import BATCH_FILES, OUTPUT_FILES, ToolService

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "screener"
TOKEN = "test-token-0123456789abcdef"


class Runner:
    """Stand-in runner: records the command and writes the files a finished job leaves (as test_server_jobs.Gate,
    without blocking)."""

    def __init__(self):
        self.commands = []
        self.lock = threading.Lock()

    def __call__(self, job, cmd, env, manager):
        with self.lock:
            self.commands.append(cmd)
        ws = manager.workspace(job.token_id)
        ws.mkdir(parents=True, exist_ok=True)
        if job.kind == BATCH:
            (ws / "coverage.json").write_text(json.dumps({"schema": 1, "report_stage": "draft", "tickers": []}))
        else:
            (ws / f"{job.ticker}_research_pack.json").write_text("{}")
            (ws / f"{job.ticker}_summary.json").write_text(json.dumps(
                {"status": "ok", "report_stage": "final" if job.kind == RENDER else "draft"}))
        return 0, "log line"


def _cfg(tmp_path):
    return ServerConfig(tokens=(TOKEN,), output_dir=tmp_path / "out", cache_dir=FIXTURES, offline=True,
                        rate_limit=100).validate()


@pytest.fixture()
def manager(tmp_path):
    runner = Runner()
    mgr = JobManager(_cfg(tmp_path), runner=runner)
    yield mgr, runner
    mgr.shutdown()


def test_draft_with_pptx_has_the_flag_and_skips_the_fresh_draft(manager):
    mgr, runner = manager
    first, note = mgr.start_draft("TCS")
    assert note == "" and mgr.wait(first.id, 10).status == DONE
    assert "--pptx" not in runner.commands[-1]
    again, note = mgr.start_draft("TCS")  # a fresh draft is reused without pptx
    assert again.id == first.id and "fresh" in note and len(runner.commands) == 1
    deck, note = mgr.start_draft("TCS", pptx=True)
    assert note == "" and deck.id != first.id
    assert mgr.wait(deck.id, 10).status == DONE
    assert runner.commands[-1][-1] == "--pptx" and deck.public()["pptx"] is True


def test_render_with_pptx_and_batch_with_sector_report(manager):
    mgr, runner = manager
    render, _ = mgr.start_render("TCS", '{"symbol": "TCS"}', pptx=True)
    mgr.wait(render.id, 10)
    assert runner.commands[-1][-2:] == ["--render", "--pptx"] and render.public()["pptx"] is True
    batch = mgr.start_batch(["TCS", "TATATECH"], sector_report=True)
    mgr.wait(batch.id, 10)
    cmd = runner.commands[-1]
    assert "--tickers" in cmd and cmd[-1] == "--sector-report" and batch.public()["sector_report"] is True
    plain = mgr.start_batch(["TCS"])
    mgr.wait(plain.id, 10)
    assert "--sector-report" not in runner.commands[-1] and plain.public()["sector_report"] is False


def test_new_output_files_are_on_the_allow_lists():
    files = {k: (name, media) for k, name, media in OUTPUT_FILES}
    assert files["pptx"] == ("{sym}_Pitch_Deck.pptx",
                             "application/vnd.openxmlformats-officedocument.presentationml.presentation")
    batch = {k: (name, media) for k, name, media in BATCH_FILES}
    assert batch["sector_report_json"] == ("sector_report.json", "application/json")
    assert batch["sector_report_pdf"] == ("sector_report.pdf", "application/pdf")


def test_service_lists_the_deck_and_the_sector_report(tmp_path, manager):
    mgr, _ = manager
    svc = ToolService(mgr.cfg, jobs=mgr)
    ws = svc.workspace()
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "TCS_summary.json").write_text(json.dumps({"status": "ok", "files": {"pptx": str(ws / "TCS_Pitch_Deck.pptx")}}))
    (ws / "TCS_Pitch_Deck.pptx").write_bytes(b"PK\x03\x04deck")
    res = svc.get_summary_and_files("TCS")
    assert "pptx" in {f["key"] for f in res["files"]} and res["summary"]["files"]["pptx"] == "TCS_Pitch_Deck.pptx"
    (ws / "coverage.json").write_text(json.dumps({"schema": 1, "tickers": [], "files": {
        "coverage": "coverage.json", "sector_report_json": "sector_report.json", "sector_report_pdf": "sector_report.pdf"}}))
    (ws / "sector_report.json").write_text("{}")
    (ws / "sector_report.pdf").write_bytes(b"%PDF-1.4")
    cov = svc.get_batch_coverage()
    assert {"sector_report_json", "sector_report_pdf"} <= {f["key"] for f in cov["files"]}


def test_stale_deck_and_sector_report_are_not_served(tmp_path, manager):
    """A later run without --pptx / --sector-report leaves the old files on disk; the server lists them only when the
    latest summary / coverage.json records them."""
    from equity_agent.server.service import batch_file, batch_files, output_file, output_files

    mgr, _ = manager
    ws = ToolService(mgr.cfg, jobs=mgr).workspace()
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "TCS_summary.json").write_text(json.dumps({"status": "ok", "files": {"pptx": None}}))
    (ws / "TCS_Pitch_Deck.pptx").write_bytes(b"PK\x03\x04old deck")
    (ws / "coverage.json").write_text(json.dumps({"schema": 1, "tickers": [], "files": {"coverage": "coverage.json"}}))
    (ws / "sector_report.json").write_text("{}")
    (ws / "sector_report.pdf").write_bytes(b"%PDF-1.4")
    assert "pptx" not in {f["key"] for f in output_files(ws, "TCS")}
    assert "summary" in {f["key"] for f in output_files(ws, "TCS")}
    assert output_file(ws, "TCS", "pptx") is None
    keys = {f["key"] for f in batch_files(ws)}
    assert "coverage_json" in keys and not keys & {"sector_report_json", "sector_report_pdf"}
    assert batch_file(ws, "sector_report_pdf") is None


def test_mcp_tools_advertise_the_new_parameters(tmp_path, manager):
    pytest.importorskip("mcp")
    from equity_agent.server.app import build_mcp

    mgr, _ = manager
    cfg = mgr.cfg
    tools = {t.name: t for t in asyncio.run(build_mcp(ToolService(cfg, jobs=mgr), cfg).list_tools())}
    for name in ("start_draft", "start_render"):
        props = tools[name].inputSchema["properties"]
        assert "pptx" in props and props["pptx"].get("default") is False
    props = tools["start_batch"].inputSchema["properties"]
    assert "sector_report" in props and props["sector_report"].get("default") is False
    assert "pptx" not in tools["start_draft"].inputSchema.get("required", [])
