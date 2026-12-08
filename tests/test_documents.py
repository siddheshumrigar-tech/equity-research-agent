"""Step 5: document links from the Screener page, listed in the research pack."""
from collections import Counter

import pytest

from equity_agent.documents import DOC_TYPES, documents_summary, parse_documents
from equity_agent.research_pack import build_research_pack

SYMBOLS = ["TATATECH", "ASIANPAINT", "TCS", "RELIANCE", "MARUTI", "HDFCBANK"]


def _html(fixtures_dir, sym):
    return (fixtures_dir / sym / "consolidated" / "page.html").read_text(encoding="utf-8")


@pytest.mark.parametrize("sym", SYMBOLS)
def test_every_fixture_page_has_the_documents_section(fixtures_dir, sym):
    docs = parse_documents(_html(fixtures_dir, sym))
    kinds = documents_summary(docs)
    assert set(kinds) <= set(DOC_TYPES)
    for kind in ("announcement", "annual_report", "credit_rating", "concall_transcript", "investor_presentation"):
        assert kinds.get(kind, 0) >= 1, (sym, kind)
    for d in docs:
        assert d["url"].startswith("http") and d["title"] and d["host"]
        assert d["scripted_download"] in ("ok", "blocked", "untested")


def test_tcs_documents_in_detail(fixtures_dir):
    docs = parse_documents(_html(fixtures_dir, "TCS"))
    assert Counter(d["type"] for d in docs) == {"announcement": 5, "announcements_index": 1, "annual_report": 15,
                                               "credit_rating": 6, "concall_transcript": 41,
                                               "investor_presentation": 16, "concall_recording": 12}
    ann = next(d for d in docs if d["type"] == "announcement")
    assert ann["date"] == "2026-11-09" and ann["provider"] == "bse"
    assert ann["title"].startswith("Announcement under Regulation 30 (LODR)-Analyst / Investor Meet")
    assert "9 Nov" not in ann["title"] and ann["summary"].startswith("TCS schedules analyst")
    ar = next(d for d in docs if d["type"] == "annual_report")
    assert ar["title"] == "Annual Report 2026" and ar["period"] == "FY26" and ar["date"] is None
    assert ar["url"].startswith("https://www.bseindia.com/xml-data/corpfiling/AttachHis/")
    assert ar["provider"] == "bse" and ar["scripted_download"] == "ok"
    call = next(d for d in docs if d["type"] == "concall_transcript")
    assert call["period"] == "Oct 2026" and call["date"] == "2026-10"
    ppt = next(d for d in docs if d["type"] == "investor_presentation")
    assert ppt["host"] == "www.tcs.com" and ppt["scripted_download"] == "blocked"  # the spike's 403


def test_credit_rating_dates_use_the_page_as_reference(fixtures_dir):
    html = _html(fixtures_dir, "TCS")
    ratings = [d for d in parse_documents(html) if d["type"] == "credit_rating"]
    # "20 Aug" has no year: completed from the newest announcement on the page (9 Nov 2026)
    assert ratings[0]["date_text"] == "20 Aug from icra" and ratings[0]["date"] == "2026-08-20"
    assert ratings[1]["date"] == "2025-08-25" and ratings[0]["provider"] == "icra"
    # a reference date before 20 August puts it in the previous year
    early = [d for d in parse_documents(html, as_of="2026-03-01") if d["type"] == "credit_rating"]
    assert early[0]["date"] == "2025-08-20"


def test_year_less_date_stays_empty_without_a_reference():
    html = ('<section id="documents"><div class="documents credit-ratings"><h3>Credit ratings</h3><ul>'
            '<li><a href="https://www.icra.in/x">Rating update<div>20 Aug from icra</div></a></li></ul></div>'
            "</section>")
    docs = parse_documents(html)
    assert len(docs) == 1 and docs[0]["date"] is None and docs[0]["date_text"] == "20 Aug from icra"


def test_page_without_documents_section_gives_an_empty_list():
    assert parse_documents("<html><body><section id='peers'></section></body></html>") == []


def test_concall_chip_without_a_link_is_not_listed(fixtures_dir):
    # the second TCS call shows "PPT" as plain text (no file): only real links are listed
    docs = parse_documents(_html(fixtures_dir, "TCS"))
    jul = [d for d in docs if d.get("period") == "Jul 2026"]
    assert all(d["url"].startswith("http") for d in jul)
    assert sum(d["type"] == "investor_presentation" for d in jul) == 1


def test_raw_company_and_research_pack_carry_the_documents(raw_tcs, res_tcs):
    assert len(raw_tcs.documents) == 96
    pack = build_research_pack(res_tcs)
    block = pack["documents"]
    assert block["count"] == 96 and block["by_type"]["annual_report"] == 15
    assert block["items"][0]["type"] == "announcement" and "how_to_use" in block
    assert any("documents" in line for line in pack["how_to_use"])


def test_discover_filing_urls_filters_to_allowed_xbrl():
    from equity_agent.documents import discover_filing_urls

    u1 = "https://nsearchives.nseindia.com/corporate/xbrl/INTEGRATED_FILING_INDAS_1663345_04052026060334_WEB.xml"
    u2 = "https://www.bseindia.com/XBRLFILES/SHP_1763386_04122026051332_WEB.xml"
    docs = [
        {"type": "announcement", "title": "Q4 results", "url": u1},
        {"type": "announcement", "title": "Duplicate", "url": u1},
        {"type": "announcement", "title": "PDF notice", "url": "https://www.bseindia.com/AttachHis/a.pdf",
         "summary": f"XBRL filed at {u2} and https://evil.example.com/bad.xml"},
        {"type": "annual_report", "title": "AR 2026", "url": "https://www.bseindia.com/AttachHis/ar.pdf"},
        {"type": "announcement", "title": "Insecure", "url": "http://nsearchives.nseindia.com/corporate/xbrl/a.xml"},
        {"type": "announcement", "title": "Wrong host", "url": "https://www.tcs.com/corporate/xbrl/a.xml"},
    ]
    assert discover_filing_urls(docs) == [u1, u2]


def test_cli_discover_filings_ingests_valid_and_warns_on_403(tmp_path, monkeypatch):
    import shutil
    from pathlib import Path
    import generate_equity_report
    from equity_agent.errors import NetworkError
    from equity_agent.filings import FilingStore

    root = Path(__file__).resolve().parents[1]
    screener = root / "tests" / "fixtures" / "screener"
    filings = root / "tests" / "fixtures" / "filings"
    cache, out = tmp_path / "cache", tmp_path / "out"
    shutil.copytree(screener / "TATATECH", cache / "TATATECH")

    good_url = "https://nsearchives.nseindia.com/corporate/xbrl/INTEGRATED_FILING_INDAS_1663345_04052026060334_WEB.xml"
    bad_url = "https://www.bseindia.com/XBRLFILES/blocked.xml"
    wrong_sym_url = "https://nsearchives.nseindia.com/corporate/xbrl/INDAS_104634_1106038_22042024074704.xml"

    # Inject candidate XBRL links into the cached Screener HTML's documents section
    page_path = cache / "TATATECH" / "consolidated" / "page.html"
    html = page_path.read_text(encoding="utf-8")
    injected = (
        f'<div class="documents"><h3>Announcements</h3><ul>'
        f'<li><a href="{good_url}">Q4 XBRL</a></li>'
        f'<li><a href="{bad_url}">Blocked XBRL</a></li>'
        f'<li><a href="{wrong_sym_url}">Wrong symbol XBRL</a></li>'
        f'</ul></div>'
    )
    marker = '<section id="documents" class="card card-large">'
    assert marker in html
    html = html.replace(marker, marker + injected, 1)
    page_path.write_text(html, encoding="utf-8")

    good_bytes = (filings / "TATATECH" / "INTEGRATED_FILING_INDAS_1663345_04052026060334_WEB.xml").read_bytes()
    wrong_bytes = (filings / "RELIANCE" / "INDAS_104634_1106038_22042024074704.xml").read_bytes()

    orig_save = FilingStore._save

    def fake_add_url(self, url, session=None, timeout=30.0):
        if url == bad_url:
            raise NetworkError(f"HTTP 403 for {url}")
        if url == wrong_sym_url:
            return orig_save(self, "wrong.xml", wrong_bytes, url)
        return orig_save(self, "INTEGRATED_FILING_INDAS_1663345_04052026060334_WEB.xml", good_bytes, url)

    monkeypatch.setattr(FilingStore, "add_url", fake_add_url)
    monkeypatch.setattr("equity_agent.pipeline.time", type("T", (), {"sleep": staticmethod(lambda _s: None)}),
                        raising=False)
    import time as time_mod

    monkeypatch.setattr(time_mod, "sleep", lambda _s: None)
    from equity_agent import market_data as md_mod

    orig_fetch_md = md_mod.fetch_market_data
    monkeypatch.setattr("equity_agent.pipeline.fetch_market_data",
                        lambda sym, cfg, **kw: orig_fetch_md(sym, cfg, **{**kw, "cache_dir": screener, "offline": True}))
    from equity_agent.screener_client import ScreenerClient

    orig_sc_init = ScreenerClient.__init__

    def sc_init(self, cache_dir="cache", offline=False, refresh=False, ttl_seconds=None):
        orig_sc_init(self, cache_dir=cache_dir, offline=True, refresh=False, ttl_seconds=None)
        # Copy peer cache from fixture dir on demand
        for sym_dir in screener.iterdir():
            dst = Path(cache_dir) / sym_dir.name
            if sym_dir.is_dir() and not dst.exists():
                shutil.copytree(sym_dir, dst)

    monkeypatch.setattr(ScreenerClient, "__init__", sc_init)

    code = generate_equity_report.main([
        "--ticker", "TATATECH", "--no-pdf", "--discover-filings",
        "--cache-dir", str(cache), "--output-dir", str(out),
    ])
    assert code == 0
    import json

    summary = json.loads((out / "TATATECH_summary.json").read_text(encoding="utf-8"))
    assert any("HTTP 403" in w for w in summary["warnings"])
    assert any("RELIANCE" in w for w in summary["warnings"])
    assert summary["files"]["analyst_inputs_draft"] is not None
    assert (out / "TATATECH_analyst_inputs.draft.json").exists()
