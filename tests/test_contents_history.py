"""Task 22: contents page, PDF bookmarks, change in estimates and target-price history."""
import json
import re

import pytest
from pypdf import PdfReader

from conftest import FIXTURES, ROOT

AGENT = ROOT / "tests" / "fixtures" / "agent"


def _rec(date, target, rating, rev=(100.0, 110.0), ebitda=(20.0, 22.0), eps=(5.0, 5.5), years=("FY27E", "FY28E")):
    est = {y: {"revenue_cr": r, "ebitda_cr": e, "eps": p} for y, r, e, p in zip(years, rev, ebitda, eps)}
    return {"date": date, "target": target, "rating": rating, "price": 90.0, "estimates": est}


# ---------------------------------------------------------------------------------------------- history unit tests
def test_previous_is_last_record_of_an_earlier_date():
    from equity_agent.history import previous, per_date

    recs = [_rec("2026-10-01", 100, "ADD"), _rec("2026-11-01", 110, "BUY"), _rec("2026-11-01", 120, "BUY"),
            _rec("2026-11-16", 130, "BUY")]
    assert [r["target"] for r in per_date(recs)] == [100, 120, 130]  # same-day re-renders: the latest counts
    assert previous(recs, "2026-11-16")["target"] == 120
    assert previous(recs, "2026-11-01")["target"] == 100
    assert previous(recs, "2026-10-01") is None


def test_changes_rows():
    from equity_agent.history import changes

    old = _rec("2026-11-01", 100.0, "ADD")
    new = _rec("2026-11-16", 90.0, "BUY", rev=(105.0, 121.0), years=("FY27E", "FY28E"))
    rows = {r["item"]: r for r in changes(old, new)}
    assert rows["Revenue FY27E"]["old"] == 100.0 and rows["Revenue FY27E"]["new"] == 105.0
    assert rows["Revenue FY27E"]["change"] == pytest.approx(0.05)
    assert rows["Revenue FY28E"]["change"] == pytest.approx(0.10)
    assert rows["EBITDA FY27E"]["change"] == pytest.approx(0.0)
    assert rows["12-month target"]["change"] == pytest.approx(-0.10)
    assert rows["Rating"]["old"] == "ADD" and rows["Rating"]["new"] == "BUY" and rows["Rating"]["change"] == "upgrade"
    # a year the old record does not have (fiscal-year roll) has no old value and no change
    rolled = _rec("2026-11-16", 90.0, "ADD", years=("FY28E", "FY29E"))
    r2 = {r["item"]: r for r in changes(old, rolled)}
    assert r2["Revenue FY29E"]["old"] is None and r2["Revenue FY29E"]["change"] is None
    assert r2["Revenue FY28E"]["old"] == 110.0
    assert r2["Rating"]["change"] == "unchanged"


def test_load_skips_bad_lines(tmp_path):
    from equity_agent.history import append, load

    p = tmp_path / "history" / "X.jsonl"
    append(p, _rec("2026-11-01", 100, "ADD"))
    with p.open("a", encoding="utf-8") as fh:
        fh.write("not json\n\n")
    append(p, _rec("2026-11-02", 101, "ADD"))
    assert [r["target"] for r in load(p)] == [100, 101]
    assert load(tmp_path / "missing.jsonl") == []


# ---------------------------------------------------------------------------------------------- env var
def test_nothing_written_with_env_var(built_tata_final):
    from pathlib import Path

    out = Path(built_tata_final.pdf_path).parent
    assert not (out / "history").exists()
    assert built_tata_final.history == []
    text = "".join(p.extract_text() for p in PdfReader(built_tata_final.pdf_path).pages)
    assert "No earlier report on record" in text


def test_draft_writes_no_history(tmp_path, monkeypatch, res_tata):
    from equity_agent.pipeline import write_outputs

    monkeypatch.delenv("EQUITY_AGENT_NO_HISTORY", raising=False)
    write_outputs(res_tata, tmp_path, make_pdf=False)  # a draft is not a published estimate
    assert not (tmp_path / "history").exists()


# ---------------------------------------------------------------------------------------------- second render
def _final(date, out, make_pdf):
    from equity_agent.checks import high_flags
    from equity_agent.narrative import load_narrative
    from equity_agent.pipeline import analyse, write_outputs

    from equity_agent.config import load_market_config

    res = analyse("TATATECH", cache_dir=FIXTURES, offline=True, cfg=dict(load_market_config(), valuation_date=date),
                  analyst_inputs_path=AGENT / "TATATECH_analyst_inputs.json")
    res.narrative = load_narrative(AGENT / "TATATECH_narrative.json", res, [f.code for f in high_flags(res.flags)])
    return write_outputs(res, out, make_pdf=make_pdf)


def test_second_render_shows_changes(tmp_path, monkeypatch):
    monkeypatch.delenv("EQUITY_AGENT_NO_HISTORY", raising=False)
    first = _final("2026-11-12", tmp_path, make_pdf=False)
    second = _final("2026-11-16", tmp_path, make_pdf=True)
    lines = (tmp_path / "history" / "TATATECH.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    old, new = json.loads(lines[0]), json.loads(lines[1])
    assert old["date"] == "2026-11-12" and new["date"] == "2026-11-16"
    assert old["target"] == pytest.approx(round(first.valuation.target_price, 2))
    assert new["target"] == pytest.approx(round(second.valuation.target_price, 2))
    y1 = second.forecast.year_labels[0]
    assert new["estimates"][y1]["revenue_cr"] == pytest.approx(second.forecast.lines["sales"][0], abs=0.01)
    assert new["estimates"][y1]["eps"] == pytest.approx(second.forecast.lines["eps"][0], abs=0.01)
    rows = {r["item"]: r for r in second.estimate_changes}
    t = rows["12-month target"]
    assert t["old"] == old["target"] and t["new"] == new["target"]
    assert t["change"] == pytest.approx(new["target"] / old["target"] - 1)
    text = "".join(p.extract_text() for p in PdfReader(second.pdf_path).pages)
    assert "Change in estimates" in text and "12-Nov-2026" in text
    assert any(e.startswith("Target price and rating history") for e in second.report_exhibits)
    s = json.loads((tmp_path / "TATATECH_summary.json").read_text(encoding="utf-8"))
    assert s["change_in_estimates"]["previous_date"] == "2026-11-12"
    assert s["files"]["history"].endswith("TATATECH.jsonl")


# ---------------------------------------------------------------------------------------------- contents, bookmarks
def test_bookmarks_are_the_sections(built_tata_final):
    b = built_tata_final
    reader = PdfReader(b.pdf_path)
    secs = b.report_sections
    assert len(secs) >= 15
    assert [s["title"] for s in secs] == [o.title for o in reader.outline]
    assert all(re.match(r"\d+\. ", s["title"]) for s in secs)  # every numbered section, in order
    assert [int(s["title"].split(".")[0]) for s in secs] == list(range(1, len(secs) + 1))
    for s, o in zip(secs, reader.outline):
        page = reader.get_destination_page_number(o) + 1
        assert page == s["page"]
        assert s["title"].split(". ", 1)[1].split(",")[0] in reader.pages[page - 1].extract_text()


def test_contents_page_lists_sections_with_pages(built_tata_final):
    b = built_tata_final
    lay = b.report_layout
    assert lay[1]["template"] == "contents"
    text = PdfReader(b.pdf_path).pages[1].extract_text()
    assert "Contents" in text
    flat = re.sub(r"\s+", " ", text)
    for s in b.report_sections:
        assert s["title"].split(",")[0] in flat
    # each entry's dot leader ends in its page number. pypdf versions differ in the order they return the three
    # parts of an entry: "title . . . page" or ". . . page" followed directly by the title ("31. Story in charts"
    # is page 3 of "1. Story in charts"), so both are accepted.
    leader = r"(?:\.\s+){3,}"
    for s in b.report_sections:
        head, page = re.escape(s["title"].split(",")[0]), str(s["page"])
        title_first = head + r"[^\n]*\n?[^\n]*?" + leader + page + r"(?!\d)"
        page_first = leader + page + r"\s*" + head
        assert re.search(title_first, text) or re.search(page_first, text), (s["title"], page)
    assert len(re.findall(leader, text)) == len(b.report_sections)


def test_draft_has_contents_too(built_tcs):
    reader = PdfReader(built_tcs.pdf_path)
    assert built_tcs.report_layout[1]["template"] == "contents"
    assert [o.title for o in reader.outline] == [s["title"] for s in built_tcs.report_sections]
