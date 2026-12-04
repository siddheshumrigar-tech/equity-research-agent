"""Step 6: the coverage table (coverage.xlsx and the one-page coverage.pdf) built from coverage.json, the
per-ticker summaries and the history files. Offline."""
import json

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from equity_agent import batch, history
from equity_agent.coverage import (XLSX_COLUMNS, build_table, change_since_last_report, write_coverage_tables)

from test_batch import BANK, NET, Runner, run, write_summary

SCORING = {"track_record": {"entries": 4, "scored": 3, "met": 1, "beaten": 1, "missed": 1, "not_scored": 1,
                            "hit_rate": 0.6667, "average_miss_pp": 0.012, "average_miss_pct": None},
           "entries": []}


@pytest.fixture()
def covered(tmp_path, monkeypatch):
    """Four results, one rejection, one failure; AAA has a previous report, guidance scores and price history."""
    monkeypatch.delenv(history.HISTORY_ENV, raising=False)
    out, cache = tmp_path / "out", tmp_path / "cache"
    out.mkdir()
    plan = {"AAA": [(0, 0.10)], "BBB": [(0, 0.25)], "CCC": [(0, -0.08)], "DDD": [(0, 0.10)], "BANK": [BANK],
            "DOWN": [NET]}
    cov = run(out, ["AAA", "BANK", "BBB", "DOWN", "CCC", "DDD"], Runner(out, plan))
    write_summary(out, "AAA", etr=0.10, rating="ADD", guidance_scoring=SCORING)
    history.append(history.history_path(out, "AAA"), {
        "date": "2026-08-03", "price_date": "2026-08-03", "symbol": "AAA", "price": 80.0, "target": 100.0,
        "rating": "REDUCE", "estimates": {"FY27E": {"revenue_cr": 950.0, "ebitda_cr": 180.0, "eps": 9.0}}})
    history.append(history.history_path(out, "AAA"), {
        "date": "2026-05-04", "price_date": "2026-05-04", "symbol": "AAA", "price": 125.0, "target": 150.0,
        "rating": "BUY", "estimates": {}})
    market = cache / "AAA" / "market"
    market.mkdir(parents=True)
    (market / "yfinance.json").write_text(json.dumps({
        "price_dates": ["2026-05-04", "2026-08-03", "2026-11-09"], "price_close": [125.0, 80.0, 100.0]}), encoding="utf-8")
    return out, cache, cov


def test_rows_are_ranked_and_carry_changes_guidance_and_track_record(covered):
    out, cache, cov = covered
    table = build_table(out, cov, cache)
    assert [(r["rank"], r["symbol"]) for r in table["ranked"]] == [(1, "BBB"), (2, "AAA"), (3, "DDD"), (4, "CCC")]
    assert [e["symbol"] for e in table["rejected"]] == ["BANK"] and [e["symbol"] for e in table["failed"]] == ["DOWN"]
    a = table["ranked"][1]
    assert a["flags_model"] == ["TV_SHARE_HIGH"] and a["flags_company"] == ["PROMOTER_STAKE_FALLING"]
    assert a["high_flags"] == ["TV_SHARE_HIGH"]
    ch = a["change"]
    assert ch["previous_date"] == "2026-08-03" and (ch["target_old"], ch["target_new"]) == (100.0, 110.0)
    assert ch["target_change"] == pytest.approx(0.10) and (ch["rating_old"], ch["rating_change"]) == ("REDUCE", "upgrade")
    assert (ch["fy1"], ch["fy1_eps_old"], ch["fy1_eps_new"]) == ("FY27E", 9.0, 10.0)
    assert ch["text"] == "vs 2026-08-03: target +10.0%, upgrade from REDUCE, FY27E EPS +11.1%"
    assert a["guidance_text"] == "3 scored: 1 met, 1 beaten, 1 missed (avg miss 1.2 pp); 1 not scored"
    tr = a["track_record"]  # BUY at 125 then 100 now: wrong; REDUCE at 80 then 100: wrong
    assert [r["return_since"] for r in tr["reports"]] == [-0.2, 0.25] and tr["matched"] == 0 and tr["evaluated"] == 2
    assert a["track_text"] == "2 report(s): 0 of 2 right; last REDUCE 2026-08-03: +25.0%"
    b = table["ranked"][0]
    assert b["change"] is None and b["guidance_text"] == "" and b["track_record"] is None
    assert table["hit_rates"]["by_rating"] == {
        "REDUCE": {"reports": 1, "matched": 0, "hit_rate": 0.0, "average_return": 0.25},
        "BUY": {"reports": 1, "matched": 0, "hit_rate": 0.0, "average_return": -0.2}}


def test_change_for_a_final_report_compares_with_an_earlier_date(covered):
    out, _, _ = covered
    summ = json.loads((out / "AAA_summary.json").read_text(encoding="utf-8"))
    summ["report_stage"] = "final"
    summ["valuation"]["valuation_date"] = "2026-08-03"  # the final report IS the 3 August record
    ch = change_since_last_report(out, "AAA", summ)
    assert ch["previous_date"] == "2026-05-04" and ch["rating_old"] == "BUY" and ch["rating_change"] == "downgrade"
    assert ch["fy1_eps_old"] is None and "EPS n/a" in ch["text"]


def test_workbook(covered):
    out, cache, cov = covered
    cov = write_coverage_tables(out, cov, cache_dir=cache)
    ws = load_workbook(out / "coverage.xlsx")["Coverage"]
    heads = [c.value for c in ws[5]]
    assert heads == [c[0] for c in XLSX_COLUMNS]
    col = {h: i + 1 for i, h in enumerate(heads)}
    assert [ws.cell(row=r, column=col["Symbol"]).value for r in range(6, 10)] == ["BBB", "AAA", "DDD", "CCC"]
    assert [ws.cell(row=r, column=col["Rank"]).value for r in range(6, 10)] == [1, 2, 3, 4]
    row = 7  # AAA
    get = lambda h: ws.cell(row=row, column=col[h]).value  # noqa: E731
    assert (get("Rating"), get("Target (₹)"), get("Price (₹)"), get("Expected total return")) == ("ADD", 110.0, 100.0, 0.10)
    assert get("Upside") == pytest.approx(0.09) and ws.cell(row=row, column=col["Upside"]).number_format == "0.0%"
    assert get("Stage") == "DRAFT" and get("Model flags (! = high)") == "TV_SHARE_HIGH!"
    assert get("Company flags (! = high)") == "PROMOTER_STAKE_FALLING"
    assert (get("Previous report"), get("Previous target (₹)"), get("Previous rating"), get("Rating change")) == (
        "2026-08-03", 100.0, "REDUCE", "upgrade")
    assert get("Target change") == pytest.approx(0.10) and get("FY1 EPS change") == pytest.approx(10 / 9 - 1)
    assert (get("Guidance scored"), get("Met"), get("Beaten"), get("Missed"), get("Not scored")) == (3, 1, 1, 1, 1)
    assert get("Avg miss (pp)") == pytest.approx(1.2)
    assert (get("Past reports"), get("Direction right"), get("Hit rate"), get("Last report return")) == (2, 0, 0.0, 0.25)
    text = "\n".join(str(c.value) for r in ws.iter_rows() for c in r if c.value is not None)
    assert "Report stage: DRAFT" in ws["A2"].value and "narrative" in ws["A3"].value
    assert "Rejected (a clean answer: not covered)" in text and "X is an insurer" in text
    assert "Failed (run again)" in text and "Could not reach Screener.in" in text
    assert "Track record of past reports: hit rate by rating" in text
    assert ws.freeze_panes == "C6" and ws.auto_filter.ref.startswith("A5:")
    assert all(not str(c.value).startswith("=") for r in ws.iter_rows() for c in r if c.value is not None)


def test_pdf_is_one_page_and_lists_rejected_and_failed_separately(covered):
    out, cache, cov = covered
    cov = write_coverage_tables(out, cov, cache_dir=cache)
    pages = PdfReader(out / "coverage.pdf").pages
    assert len(pages) == 1
    text = " ".join(pages[0].extract_text().split())
    assert text.index("BBB") < text.index("AAA") < text.index("DDD") < text.index("CCC")
    for s in ("Coverage table", "Report stage: DRAFT", "TV_SHARE_HIGH!", "1 lower", "upgrade from REDUCE",
              "3 scored: 1 met, 1 beaten, 1 missed", "0 of 2 right", "Rejected (a clean answer: not covered)",
              "BANK", "X is an insurer", "Failed (run again)", "DOWN", "exit 5 (NetworkError)", "no earlier report",
              "not investment advice"):
        assert s in text, s
    assert text.index("Rejected (") > text.index("CCC") and text.index("Failed (") > text.index("Rejected (")


def test_coverage_json_is_enriched_and_no_pdf_is_respected(covered):
    out, cache, cov = covered
    cov = write_coverage_tables(out, cov, cache_dir=cache, make_pdf=False)
    assert cov == batch.load_coverage(out)
    assert cov["files"] == {"coverage": "coverage.json", "coverage_xlsx": "coverage.xlsx"}
    assert not (out / "coverage.pdf").exists()
    e = {x["symbol"]: x for x in cov["tickers"]}
    assert e["AAA"]["rank"] == 2 and e["AAA"]["change_since_last_report"]["rating_change"] == "upgrade"
    assert e["AAA"]["guidance_track_record"]["missed"] == 1 and e["AAA"]["track_record"]["evaluated"] == 2
    assert e["BBB"]["change_since_last_report"] is None and "rank" not in e["BANK"]
    assert cov["ranking"] == ["BBB", "AAA", "DDD", "CCC"] and cov["hit_rates"]["evaluated"] == 2


def test_empty_and_history_off(tmp_path):
    out = tmp_path
    cov = run(out, ["BANK"], Runner(out, {"BANK": [BANK]}))
    cov = write_coverage_tables(out, cov)
    assert len(PdfReader(out / "coverage.pdf").pages) == 1
    assert "No ticker produced a result" in PdfReader(out / "coverage.pdf").pages[0].extract_text()
    with pytest.raises(FileNotFoundError):
        write_coverage_tables(tmp_path / "nothing")
