"""Step 6: results-day refresh. Two saved states of a fixture (see tests/coverage_helpers.py): the earlier one is
the fixture without its newest quarter column. Offline; the 'new results' check reads the cached page."""
import json
import os
from datetime import datetime

import pytest

from equity_agent import cli, config, history, results_day
from equity_agent.errors import NetworkError

from conftest import FIXTURES
from coverage_helpers import INSURER, add_insurer, copy_fixture

SRC = {"type": "concall", "title": "SAMPLE earnings call (test data, not a real document)",
       "document": "SAMPLE transcript", "date": "2026-07-10"}
GUIDANCE = {"symbol": "TCS", "guidance": [
    {"id": "q2rev", "metric": "revenue", "period": "Q2 FY27", "low": 72000.0, "high": 74000.0, "unit": "cr",
     "date_given": "2026-07-10", "source": SRC},
    {"id": "fy27", "metric": "revenue_growth", "period": "FY27", "low": 0.04, "high": 0.06, "unit": "pct",
     "date_given": "2026-07-10", "source": SRC}]}


def run(*argv):
    return cli.main(list(argv))


def summary(out, sym="TCS"):
    return json.loads((out / f"{sym}_summary.json").read_text(encoding="utf-8"))


def test_quarter_comparison():
    assert results_day.quarter_key("Sep 2026") == (2026, 9) and results_day.quarter_key("TTM") is None
    assert results_day.is_newer("Sep 2026", "Jun 2026") and results_day.is_newer("Mar 2027", "Dec 2026")
    assert not results_day.is_newer("Jun 2026", "Jun 2026") and not results_day.is_newer("Jun 2026", None)


def test_cached_latest_quarter_of_the_two_states(tmp_path):
    copy_fixture("TCS", tmp_path, earlier=True)
    assert results_day.cached_latest_quarter(tmp_path, "TCS") == "Jun 2026"
    assert results_day.cached_latest_quarter(FIXTURES, "TCS") == "Sep 2026"
    assert results_day.cached_latest_quarter(FIXTURES, "NOPE") is None


VALUATION_DATE = "2026-12-19"  # EXTREME_UPSIDE on the earlier state depends on the valuation date


@pytest.fixture(scope="module")
def refreshed(tmp_path_factory):
    """Draft on the earlier state, a check that finds nothing new, then the refresh on the newer state."""
    tmp = tmp_path_factory.mktemp("results_day")
    raw = json.loads(config.CONFIG_PATH.read_text(encoding="utf-8"))
    pinned = tmp / "market.json"
    pinned.write_text(json.dumps({**raw, "valuation_date": VALUATION_DATE}), encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(config, "CONFIG_PATH", pinned)
        return _refresh(tmp)


def _dated(folder):
    """The price date is the cached page's file time: set it to the valuation date, whatever the checkout's is."""
    ts = datetime.fromisoformat(f"{VALUATION_DATE}T12:00:00").timestamp()
    for path in folder.rglob("*"):
        if path.is_file():
            os.utime(path, (ts, ts))


def _refresh(tmp):
    out, cache = tmp / "out", tmp / "cache"
    out.mkdir()
    _dated(copy_fixture("TCS", cache, earlier=True))
    (out / "TCS_analyst_inputs.json").write_text(json.dumps(GUIDANCE), encoding="utf-8")
    base = ["--ticker", "TCS", "--offline", "--cache-dir", str(cache), "--output-dir", str(out), "--no-pdf"]
    assert run(*base) == 0
    first = summary(out)
    assert run(*base, "--refresh-if-new-results") == 0  # same quarter: nothing is re-run
    unchanged = summary(out)
    _dated(copy_fixture("TCS", cache))  # Screener now shows the next quarter
    code = run(*base, "--refresh-if-new-results")
    plain = tmp / "plain"  # the newer state without the guidance file, at the same valuation date
    assert run("--ticker", "TCS", "--offline", "--cache-dir", str(cache), "--output-dir", str(plain), "--no-pdf") == 0
    return {"out": out, "first": first, "unchanged": unchanged, "code": code, "second": summary(out),
            "plain": summary(plain)}


def test_no_new_quarter_means_no_rerun(refreshed):
    assert refreshed["first"]["latest_quarter"] == "Jun 2026"
    assert refreshed["unchanged"] == refreshed["first"]  # generated_at included: the file was not rewritten


def test_new_quarter_reruns_and_writes_the_what_changed_note(refreshed):
    out, first, second = refreshed["out"], refreshed["first"], refreshed["second"]
    assert refreshed["code"] == 0 and second["latest_quarter"] == "Sep 2026" and second["report_stage"] == "draft"
    note = json.loads((out / "TCS_what_changed.json").read_text(encoding="utf-8"))
    assert note["symbol"] == "TCS" and note["trigger"] == "new_results" and note["report_stage"] == "draft"
    assert note["latest_quarter"] == {"old": "Jun 2026", "new": "Sep 2026"}
    assert note["compared_with"]["source"] == "summary" and note["compared_with"]["as_of"] == first["generated_at"]
    rows = {(r["key"], r["year"]): r for r in note["estimates"]}
    assert set(rows) == {(k, y) for k in ("revenue_cr", "ebitda_cr", "eps") for y in ("FY27E", "FY28E")}
    for (key, year), r in rows.items():
        assert r["old"] == first["estimates"][year][key] and r["new"] == second["estimates"][year][key]
        assert r["change"] == pytest.approx(r["new"] / r["old"] - 1)
    assert rows[("revenue_cr", "FY27E")]["old"] != rows[("revenue_cr", "FY27E")]["new"]
    assert note["target"]["old"] == first["valuation"]["target_price"]
    assert note["target"]["new"] == second["valuation"]["target_price"] != note["target"]["old"]
    assert note["rating"] == {"item": "Rating", "key": "rating", "year": None, "old": first["valuation"]["rating"],
                              "new": second["valuation"]["rating"], "change": "unchanged"}
    old_flags, new_flags = first["flags_by_category"], second["flags_by_category"]
    assert note["flags"]["cleared"] == {k: [c for c in old_flags[k] if c not in new_flags[k]] for k in old_flags}
    assert note["flags"]["cleared"]["model"] == ["EXTREME_UPSIDE"] and note["flags"]["new"] == {"model": [], "company": []}


def test_guidance_is_scored_once_the_new_quarter_is_loaded(refreshed):
    before = {e["id"]: e for e in refreshed["first"]["guidance_scoring"]["entries"]}
    after = {e["id"]: e for e in refreshed["second"]["guidance_scoring"]["entries"]}
    assert before["q2rev"]["status"] == "not_scored" and "not reported yet" in before["q2rev"]["reason"]
    assert after["q2rev"]["status"] == "met" and after["q2rev"]["actual"] == 73188.0
    assert after["fy27"]["status"] == "not_scored"  # the year is not reported: listed, not dropped
    note = json.loads((refreshed["out"] / "TCS_what_changed.json").read_text(encoding="utf-8"))
    assert [e["id"] for e in note["guidance_scored"]] == ["q2rev"]
    # guidance never moves the model: the same data without the guidance file gives the same target
    assert refreshed["second"]["valuation"]["target_price"] == refreshed["plain"]["valuation"]["target_price"]


def test_note_is_readable(refreshed):
    md = (refreshed["out"] / "TCS_what_changed.md").read_text(encoding="utf-8")
    assert md.startswith("# Tata Consultancy Services Ltd (TCS): what changed after new results")
    assert "DRAFT refresh" in md
    for text in ("- Latest quarter: Jun 2026 -> Sep 2026", "- Revenue FY27E: Rs ", "- EPS FY28E: Rs ",
                 "- 12-month target: Rs ", "- Rating: BUY -> BUY (unchanged)", "- New flags: none",
                 "- Cleared flags: EXTREME_UPSIDE (model)", "- Guidance scored: Revenue Q2 FY27 guided 72000 to 74000, "
                 "reported 73188 (Sep 2026): met"):
        assert text in md, text


def test_check_with_injected_probe(tmp_path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    probe = lambda s: "Sep 2026"  # noqa: E731
    none = results_day.check("TCS", out, tmp_path / "cache", probe=probe)
    assert none["run"] and not none["new"] and "No earlier result" in none["reason"]
    (out / "TCS_summary.json").write_text(json.dumps({"status": "ok", "latest_quarter": "Jun 2026"}), encoding="utf-8")
    new = results_day.check("TCS", out, tmp_path / "cache", probe=probe)
    assert new["new"] and new["run"] and (new["known_quarter"], new["screener_quarter"]) == ("Jun 2026", "Sep 2026")
    same = results_day.check("TCS", out, tmp_path / "cache", probe=lambda s: "Jun 2026")
    assert not same["new"] and not same["run"] and same["reason"].startswith("No new results")

    def down(sym):
        raise NetworkError("Could not reach Screener.in (injected)")

    failed = results_day.check("TCS", out, tmp_path / "cache", probe=down)
    assert failed["error"] and failed["exit_code"] == 5 and not failed["new"] and not failed["run"]
    # an error summary is not a result; the last history record (final renders) is used instead
    (out / "TCS_summary.json").write_text(json.dumps({"status": "error", "exit_code": 5}), encoding="utf-8")
    monkeypatch.delenv(history.HISTORY_ENV, raising=False)
    history.append(history.history_path(out, "TCS"), {"date": "2026-08-01", "target": 3000.0, "rating": "ADD",
                                                       "price": 2800.0, "latest_quarter": "Jun 2026", "estimates": {}})
    hist = results_day.check("TCS", out, tmp_path / "cache", probe=probe)
    assert hist["new"] and hist["known_source"] == "history"
    # an older history record without the quarter: the cached page says what the last result was built on
    history.append(history.history_path(out, "TCS"), {"date": "2026-08-02", "target": 3000.0, "rating": "ADD"})
    cached = results_day.check("TCS", out, FIXTURES, probe=lambda s: "Dec 2026")
    assert cached["new"] and (cached["known_quarter"], cached["known_source"]) == ("Sep 2026", "history+cache")


def test_single_run_exits_5_when_the_check_cannot_reach_screener(tmp_path, monkeypatch, capsys):
    (tmp_path / "TCS_summary.json").write_text(json.dumps({"status": "ok", "latest_quarter": "Jun 2026"}), encoding="utf-8")

    def down(*a, **k):
        raise NetworkError("Could not reach Screener.in (injected)")

    monkeypatch.setattr(results_day, "screener_latest_quarter", down)
    assert run("--ticker", "TCS", "--cache-dir", str(tmp_path / "c"), "--output-dir", str(tmp_path),
               "--refresh-if-new-results") == 5
    assert "could not be checked" in capsys.readouterr().err
    assert json.loads((tmp_path / "TCS_summary.json").read_text())["latest_quarter"] == "Jun 2026"  # kept


def test_online_probe_fetches_into_a_temporary_folder_not_the_cache(tmp_path):
    made = []

    class Fake:
        def __init__(self, cache_dir, refresh):
            made.append((str(cache_dir), refresh))

        def fetch_page(self, symbol, consolidated):
            return (FIXTURES / symbol / "consolidated" / "page.html").read_text(encoding="utf-8") if consolidated else None

    assert results_day.screener_latest_quarter("TCS", tmp_path, client_factory=Fake) == "Sep 2026"
    assert made[0][1] is True and made[0][0] != str(tmp_path) and list(tmp_path.iterdir()) == []


def test_batch_refreshes_only_tickers_with_new_results(tmp_path):
    out, cache = tmp_path / "out", tmp_path / "cache"
    copy_fixture("TCS", cache, earlier=True)
    copy_fixture("TATATECH", cache)
    base = ["--tickers", f"TCS,TATATECH,{INSURER}", "--offline", "--cache-dir", str(cache), "--output-dir", str(out),
            "--no-pdf"]
    add_insurer(cache)  # a company type that is still rejected (banks run through the lender model)
    assert run(*base) == 0
    tata_before = summary(out, "TATATECH")
    copy_fixture("TCS", cache)
    assert run(*base, "--refresh-if-new-results") == 0
    cov = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    e = {x["symbol"]: x for x in cov["tickers"]}
    assert e["TCS"]["new_results"]["new"] and not e["TCS"]["reused"] and e["TCS"]["latest_quarter"] == "Sep 2026"
    assert e["TCS"]["what_changed"] == {"json": "TCS_what_changed.json", "markdown": "TCS_what_changed.md"}
    assert (out / "TCS_what_changed.md").exists()
    assert e["TATATECH"]["reused"] and e["TATATECH"]["skip_reason"].startswith("No new results")
    assert summary(out, "TATATECH") == tata_before and not (out / "TATATECH_what_changed.json").exists()
    assert e[INSURER]["status"] == "rejected" and e[INSURER]["reused"]
    assert cov["options"]["refresh_if_new_results"] is True
