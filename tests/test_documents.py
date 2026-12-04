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
