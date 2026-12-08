"""Step 5: segment table from results filings (XBRL), multi-segment detection, filing store.

The samples under tests/fixtures/filings/ are real NSE filings (consolidated fourth-quarter results for FY24,
FY25 and FY26 of the five fixture tickers), cut down by scripts/trim_filing_sample.py; values are unchanged."""
import copy
import json
import shutil
from pathlib import Path

import pytest

from equity_agent.config import load_market_config
from equity_agent.errors import DataValidationError, NetworkError
from equity_agent.filings import (FilingStore, detect_multi_segment, parse_results_xbrl, segment_history)
from equity_agent.pipeline import analyse
from equity_agent.research_pack import build_research_pack
from equity_agent.valuation import is_multi_segment

ROOT = Path(__file__).resolve().parents[1]
FILINGS = ROOT / "tests" / "fixtures" / "filings"
SCREENER = ROOT / "tests" / "fixtures" / "screener"
FIVE = ["TATATECH", "ASIANPAINT", "TCS", "RELIANCE", "MARUTI"]


def _history(sym, consolidated=True):
    filings, notes = FilingStore(FILINGS / sym, sym).load()
    assert notes == [] and len(filings) == 3
    return segment_history(filings, consolidated=consolidated)


def test_parse_old_taxonomy_takes_the_year_from_the_reporting_period_facts():
    # in-bse-fin files give every context the quarter's dates; the year is in DateOfStart/EndOfReportingPeriod
    f = parse_results_xbrl((FILINGS / "RELIANCE" / "INDAS_104634_1106038_22042024074704.xml").read_bytes(),
                           file="x.xml", url="https://nsearchives.nseindia.com/corporate/xbrl/x.xml")
    assert (f.symbol, f.consolidated, f.taxonomy, f.reported_multi_segment) == ("RELIANCE", True, "in-bse-fin", True)
    assert f.approved_on == "2024-04-22"
    assert [(p.kind, p.start, p.end) for p in f.periods] == [("annual", "2023-04-01", "2024-03-31"),
                                                             ("quarter", "2024-01-01", "2024-03-31")]
    year = f.annual
    assert year.fiscal_year == 2024 and year.label == "FY24"
    seg = {s.name: s for s in year.segments}
    assert list(seg) == ["Digital Services", "Oil and Gas", "Oil to Chemicals (O2C)", "Others", "Retail"]
    assert seg["Retail"].revenue_cr == 306848.0 and seg["Retail"].result_cr == 17498.0
    assert seg["Oil to Chemicals (O2C)"].revenue_cr == 564749.0
    assert year.segment_revenue_total_cr == 1109490.0 == sum(s.revenue_cr for s in year.segments)
    assert year.inter_segment_revenue_cr == 109368.0 and year.segment_revenue_net_cr == 1000122.0
    assert year.revenue_from_operations_cr == 914472.0
    quarter = f.periods[1]
    assert {s.name: s.revenue_cr for s in quarter.segments}["Retail"] == 76683.0
    assert f.reference["url"].endswith("/x.xml")


def test_parse_new_taxonomy_with_assets_and_liabilities():
    f = parse_results_xbrl((FILINGS / "TATATECH" / "INTEGRATED_FILING_INDAS_1663345_04052026060334_WEB.xml")
                           .read_bytes())
    assert f.taxonomy == "in-capmkt" and f.symbol == "TATATECH" and f.approved_on == "2026-05-04"
    year = f.annual
    assert (year.start, year.end, year.fiscal_year) == ("2025-04-01", "2026-03-31", 2026)
    seg = {s.name: s for s in year.segments}
    assert seg["Services segment"].revenue_cr == 4256.3 and seg["Services segment"].result_cr == 1231.81
    assert seg["Technology solutions segment"].revenue_cr == 1249.27
    assert year.revenue_from_operations_cr == 5505.57
    assert all(s.assets_cr is not None and s.liabilities_cr is not None for s in f.periods[1].segments)


def test_single_segment_filer_has_no_segment_table():
    f = parse_results_xbrl((FILINGS / "ASIANPAINT" / "INTEGRATED_FILING_INDAS_1693690_15072026083521_WEB.xml")
                           .read_bytes())
    assert f.reported_multi_segment is False and f.single_segment == "Paints and Home Décor"
    assert f.annual is not None and f.annual.segments == []
    hist = _history("ASIANPAINT")
    assert not hist and sorted(hist.single_segment) == [2024, 2025, 2026]
    assert detect_multi_segment(hist) is None


def test_not_a_results_filing_is_refused():
    with pytest.raises(DataValidationError, match="not well-formed"):
        parse_results_xbrl(b"<html><body>Access Denied")
    with pytest.raises(DataValidationError, match="not an XBRL instance"):
        parse_results_xbrl(b"<rss><channel/></rss>")
    with pytest.raises(DataValidationError, match="not a financial-results filing"):
        parse_results_xbrl(b'<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"></xbrli:xbrl>')


@pytest.mark.parametrize("sym, n_segments", [("TCS", 6), ("TATATECH", 2), ("RELIANCE", 5)])
def test_history_covers_three_reported_years(sym, n_segments):
    hist = _history(sym)
    assert sorted(hist.years) == [2024, 2025, 2026]
    assert all(len(p.segments) == n_segments and p.kind == "annual" for p in hist.years.values())
    assert len(hist.names) == n_segments
    assert hist.sources[2026].file.startswith("INTEGRATED_FILING_INDAS_")
    assert hist.sources[2026].url.startswith("https://nsearchives.nseindia.com/corporate/xbrl/")


@pytest.mark.parametrize("sym, tolerance", [("TCS", 0.0), ("TATATECH", 0.0002)])
def test_segments_add_up_to_screener_revenue(sym, tolerance, client):
    """Roadmap 'done when': base-year segments reconcile to reported revenue within 2%. They do for the two IT
    fixtures, to the rupee crore (TCS) or to rounding (TATATECH)."""
    from equity_agent.financials import build_financials

    fin = build_financials(client.fetch_company(sym))
    sales = dict(zip(fin.years, fin.lines["sales"]))
    hist = _history(sym)
    for y, p in hist.years.items():
        total = sum(s.revenue_cr for s in p.segments)
        assert abs(total / sales[y] - 1) <= tolerance, (sym, y, total, sales[y])


def test_reliance_segments_are_gross_and_do_not_reconcile(fin_reliance):
    """RELIANCE reports segment revenue gross of inter-segment sales and of GST: 24% above reported revenue. The
    parser reports it as filed; nothing is netted off."""
    p = _history("RELIANCE").years[2026]
    total = sum(s.revenue_cr for s in p.segments)
    assert total == 1314033.0 and p.inter_segment_revenue_cr == 138114.0
    assert total / fin_reliance.lines["sales"][-1] - 1 == pytest.approx(0.2446, abs=1e-4)


def test_other_basis_and_revisions():
    filings, _ = FilingStore(FILINGS / "TCS", "TCS").load()
    hist = segment_history(filings, consolidated=False)  # the samples are consolidated
    assert not hist and "left out" in hist.notes[0]
    assert sorted(segment_history(filings, consolidated=None).years) == [2024, 2025, 2026]
    # a year filed twice: the file approved last wins
    later = copy.deepcopy(filings[-1])
    later.approved_on, later.file = "2026-07-01", "revision.xml"
    later.annual.segments[0].revenue_cr = 1.0
    hist = segment_history(filings + [later], consolidated=True)
    assert hist.sources[2026].file == "revision.xml" and hist.years[2026].segments[0].revenue_cr == 1.0


def test_detection_reports_material_segments():
    det = detect_multi_segment(_history("RELIANCE"), 0.10)
    assert det["multi"] and det["fiscal_year"] == "FY26"
    assert det["material_segments"] == ["Oil to Chemicals (O2C)", "Retail", "Digital Services"]  # each >= 10%
    assert "Oil and Gas" in det["segments"] and "Oil and Gas" not in det["material_segments"]
    assert det["source"]["file"].endswith("_WEB.xml")
    assert detect_multi_segment(None) is None
    assert detect_multi_segment(_history("RELIANCE"), 0.60)["multi"] is False  # nothing is 60% of the total


# --------------------------------------------------------------------------- #
# the store
# --------------------------------------------------------------------------- #
class _Resp:
    def __init__(self, content=b"", status=200):
        self.content, self.status_code = content, status


class _Session:
    def __init__(self, resp):
        self.resp, self.calls = resp, []

    def get(self, url, **kw):
        self.calls.append(url)
        if isinstance(self.resp, Exception):
            raise self.resp
        return self.resp


def test_store_downloads_from_allowed_hosts_only(tmp_path):
    sample = (FILINGS / "TCS" / "INDAS_104549_1090527_12042024090154.xml").read_bytes()
    url = "https://nsearchives.nseindia.com/corporate/xbrl/INDAS_104549_1090527_12042024090154.xml"
    store = FilingStore.in_cache(tmp_path, "tcs")
    session = _Session(_Resp(sample))
    filing = store.add(url, session=session)
    assert session.calls == [url] and filing.symbol == "TCS" and filing.url == url
    assert (tmp_path / "TCS" / "filings" / "INDAS_104549_1090527_12042024090154.xml").read_bytes() == sample
    index = json.loads((tmp_path / "TCS" / "filings" / "index.json").read_text())
    assert index["INDAS_104549_1090527_12042024090154.xml"]["url"] == url
    loaded, notes = store.load()
    assert notes == [] and loaded[0].url == url and loaded[0].annual.fiscal_year == 2024

    for bad in ("https://example.com/a.xml", "http://nsearchives.nseindia.com/corporate/xbrl/a.xml",
                "https://nsearchives.nseindia.com/corporate/a.pdf"):
        with pytest.raises(DataValidationError):
            store.add(bad, session=session)
    assert session.calls == [url]  # refused before any request


def test_store_reports_refusals_and_wrong_company(tmp_path):
    url = "https://nsearchives.nseindia.com/corporate/xbrl/a.xml"
    store = FilingStore.in_cache(tmp_path, "TCS")
    with pytest.raises(NetworkError, match="HTTP 403"):
        store.add(url, session=_Session(_Resp(b"Access Denied", 403)))
    with pytest.raises(NetworkError, match="Could not download"):
        store.add(url, session=_Session(OSError("timed out")))
    with pytest.raises(DataValidationError):  # an error page saved as .xml is not stored
        store.add(url, session=_Session(_Resp(b"<HTML><BODY>Access Denied</BODY></HTML>")))
    reliance = FILINGS / "RELIANCE" / "INDAS_104634_1106038_22042024074704.xml"
    with pytest.raises(DataValidationError, match="filing of RELIANCE, not TCS"):
        store.add(str(reliance))
    with pytest.raises(DataValidationError, match="neither a URL nor an existing file"):
        store.add(str(tmp_path / "missing.xml"))
    assert not (tmp_path / "TCS" / "filings").exists() or not list((tmp_path / "TCS" / "filings").glob("*.xml"))


def test_store_load_skips_what_it_cannot_use(tmp_path):
    d = tmp_path / "TCS" / "filings"
    shutil.copytree(FILINGS / "TCS", d)
    (d / "junk.xml").write_text("<html>Access Denied</html>", encoding="utf-8")
    shutil.copy(FILINGS / "RELIANCE" / "INDAS_104634_1106038_22042024074704.xml", d / "other.xml")
    filings, notes = FilingStore.in_cache(tmp_path, "TCS").load()
    assert len(filings) == 3 and len(notes) == 2
    assert any("junk.xml" in n for n in notes) and any("belongs to RELIANCE" in n for n in notes)
    assert FilingStore.in_cache(tmp_path, "NOFILES").load() == ([], [])


# --------------------------------------------------------------------------- #
# detection never changes a fixture; the config list still decides
# --------------------------------------------------------------------------- #
def _numbers(res):
    v = res.valuation
    return (round(v.target_price, 6), round(v.dcf_value, 6), v.rating, dict(v.weights), v.target_method,
            [round(x, 4) for x in res.forecast.lines["sales"]], [round(x, 4) for x in res.forecast.lines["ebitda"]],
            res.drivers.revenue_build.detected, [f.code for f in res.flags])


@pytest.mark.parametrize("sym", FIVE)
def test_filings_change_no_fixture_number(sym):
    """The five fixture tickers give exactly the same numbers with their filings supplied as without."""
    plain = analyse(sym, cache_dir=SCREENER, offline=True)
    with_filings = analyse(sym, cache_dir=SCREENER, offline=True, filings_dir=FILINGS / sym)
    assert _numbers(with_filings) == _numbers(plain)
    assert plain.segment_history is None and plain.draft_inputs is None and plain.fin.segments_detected is None
    assert with_filings.warnings == plain.warnings


def test_fixture_cache_holds_no_filings():
    # the default store is <cache>/<SYMBOL>/filings: it must stay empty for the fixtures
    assert not list(SCREENER.glob("*/filings"))


def test_config_list_decides_and_auto_detect_is_opt_in(fin_reliance, fin_tcs):
    cfg = load_market_config()
    assert cfg["multi_segment"]["auto_detect"] is False
    assert cfg["multi_segment"]["symbols"] == ["RELIANCE", "ITC", "GRASIM", "ADANIENT", "LT"]
    rel, tcs = copy.copy(fin_reliance), copy.copy(fin_tcs)
    rel.segments_detected = detect_multi_segment(_history("RELIANCE"))
    tcs.segments_detected = detect_multi_segment(_history("TCS"))
    assert tcs.segments_detected["multi"] is True  # TCS files six verticals as segments
    # default: the list alone
    assert is_multi_segment(rel, cfg) and not is_multi_segment(tcs, cfg)
    off_list = {**cfg, "multi_segment": {**cfg["multi_segment"], "symbols": []}}
    assert not is_multi_segment(rel, off_list)  # detection alone changes nothing
    # opted in: detection supplements the list, but a sector with its own template keeps it
    auto = {**off_list, "multi_segment": {**off_list["multi_segment"], "auto_detect": True}}
    assert is_multi_segment(rel, auto) and not is_multi_segment(tcs, auto)
    excluded = {**auto, "multi_segment": {**auto["multi_segment"], "exclude": ["reliance"]}}
    assert not is_multi_segment(rel, excluded)
    bare = copy.copy(fin_reliance)
    bare.segments_detected = None
    assert not is_multi_segment(bare, auto)  # no filings, no detection
    # the list overrides an exclusion
    assert is_multi_segment(rel, {**cfg, "multi_segment": {**cfg["multi_segment"], "exclude": ["RELIANCE"]}})


def test_research_pack_reports_segments_and_detection():
    res = analyse("TCS", cache_dir=SCREENER, offline=True, filings_dir=FILINGS / "TCS")
    block = build_research_pack(res)["segments_reported"]
    assert block["available"] is True and sorted(block["history"]["years"]) == ["FY24", "FY25", "FY26"]
    det = block["detection"]
    assert det["multi"] is True and det["in_config_list"] is False and det["treated_as_multi_segment"] is False
    assert block["history"]["sources"]["FY26"]["url"].startswith("https://nsearchives.nseindia.com/")
    plain = build_research_pack(analyse("TCS", cache_dir=SCREENER, offline=True))["segments_reported"]
    assert plain["available"] is False and plain["detection"] is None and "--fetch-filing" in plain["how_to_add"]


# --------------------------------------------------------------------------- #
# shareholding pattern: promoter pledge wired into store & latest_pledge
# --------------------------------------------------------------------------- #
def _shp_bytes_for(symbol: str, as_of: str, pledged: int | None, promoter: int = 100000) -> bytes:
    text = (FILINGS / "shareholding" / "SHP_1763386_04122026051332_WEB.xml").read_text(encoding="utf-8")
    text = text.replace(">SIMPLEXINF<", f">{symbol}<")
    text = text.replace("2026-11-30", as_of)
    text = text.replace(">30200267<", f">{promoter}<")
    if pledged is None:
        text = text.replace(
            "<in-bse-shp:WhetherAnySharesHeldByPromotersAreEncumberedUnderPledged contextRef=\"MainI\">true",
            "<in-bse-shp:WhetherAnySharesHeldByPromotersAreEncumberedUnderPledged contextRef=\"MainI\">false",
        )
        import re as _re

        text = _re.sub(r"<in-bse-shp:NumberOfSharesEncumbered[^>]*>[^<]*</[^>]+>", "", text)
    else:
        text = text.replace(">9421636<", f">{pledged}<")
    return text.encode("utf-8")


def test_pledge_from_shareholding_pattern():
    from equity_agent.filings import parse_shareholding_xbrl

    shp = FILINGS / "shareholding"
    pledged = parse_shareholding_xbrl((shp / "SHP_1763386_04122026051332_WEB.xml").read_bytes(), file="a.xml")
    assert pledged["symbol"] == "SIMPLEXINF" and pledged["as_of"] == "2026-11-30" and pledged["any_pledge"] is True
    assert (pledged["pledged_shares"], pledged["promoter_shares"]) == (9421636.0, 30200267.0)
    assert pledged["pledged_share"] == pytest.approx(0.312, abs=5e-4)  # the filing's own figure: 31.2%
    assert pledged.kind == "shareholding" and pledged.symbol == "SIMPLEXINF"
    clean = parse_shareholding_xbrl((shp / "SHP_1763113_03122026040247_WEB.xml").read_bytes())
    assert clean["symbol"] == "ALLCARGO" and clean["any_pledge"] is False and clean["as_of"] == "2026-09-30"
    assert clean["pledged_share"] == 0.0 and clean["promoter_shares"] == 603369203.0
    # "yes" without a count is not turned into a number
    text = (shp / "SHP_1763386_04122026051332_WEB.xml").read_text(encoding="utf-8")
    import re

    no_count = re.sub(r"<in-bse-shp:NumberOfSharesEncumberedUnderPledged[^>]*>[^<]*</[^>]+>", "", text)
    assert parse_shareholding_xbrl(no_count)["pledged_share"] is None
    with pytest.raises(DataValidationError, match="not a shareholding-pattern filing"):
        parse_shareholding_xbrl((FILINGS / "TCS" / "INDAS_104549_1090527_12042024090154.xml").read_bytes())


def test_store_accepts_results_and_shareholding_and_directory(tmp_path):
    from equity_agent.analyst_inputs import pledge_errors
    from equity_agent.filings import latest_pledge

    staging = tmp_path / "incoming"
    staging.mkdir()
    for p in (FILINGS / "TCS").glob("*.xml"):
        shutil.copy(p, staging / p.name)
    (staging / "SHP_TCS_Q1.xml").write_bytes(_shp_bytes_for("TCS", "2026-06-30", 8000, 100000))
    (staging / "SHP_TCS_Q2.xml").write_bytes(_shp_bytes_for("TCS", "2026-09-30", 12000, 100000))
    # unrelated symbol and junk XML in the incoming directory are skipped during directory ingest
    shutil.copy(FILINGS / "shareholding" / "SHP_1763386_04122026051332_WEB.xml", staging / "other_shp.xml")
    (staging / "broken.xml").write_text("<html>not xml", encoding="utf-8")

    store = FilingStore.in_cache(tmp_path / "cache", "TCS")
    added = store.add(staging)
    assert len(added) == 5
    index = json.loads((store.dir / "index.json").read_text(encoding="utf-8"))
    assert index["SHP_TCS_Q2.xml"]["kind"] == "shareholding"
    assert index["INDAS_104549_1090527_12042024090154.xml"]["kind"] == "results"

    # load() stays backward-compatible and does not complain about valid shareholding files
    results_only, notes = store.load()
    assert len(results_only) == 3 and notes == []
    pledges_only, p_notes = store.load_pledge()
    assert len(pledges_only) == 2 and p_notes == []
    all_res, all_shp, all_notes = store.load_all()
    assert len(all_res) == 3 and len(all_shp) == 2 and all_notes == []

    lp = latest_pledge(all_shp)
    assert lp["pledged_share"] == pytest.approx(0.12)
    assert lp["as_of"] == "2026-09-30"
    assert lp["previous_share"] == pytest.approx(0.08)
    assert lp["previous_as_of"] == "2026-06-30"
    assert lp["source"]["type"] == "exchange_filing" and lp["source"]["document"] == "SHP_TCS_Q2.xml"
    assert pledge_errors(lp) == []

    # single shareholding filing -> no previous_share
    single = latest_pledge([all_shp[0]])
    assert "previous_share" not in single and "previous_as_of" not in single and pledge_errors(single) == []
    assert latest_pledge([]) is None

    # directory with no filings for the requested symbol raises DataValidationError
    empty_dir = tmp_path / "empty_dir"
    empty_dir.mkdir()
    with pytest.raises(DataValidationError, match="no results or shareholding XBRL filings"):
        store.add(empty_dir)


def test_nse_cookie_warmup_retries_after_403(tmp_path):
    sample = (FILINGS / "TCS" / "INDAS_104549_1090527_12042024090154.xml").read_bytes()
    url = "https://nsearchives.nseindia.com/corporate/xbrl/INDAS_104549_1090527_12042024090154.xml"

    class WarmSession:
        def __init__(self):
            self.calls = []
            self.warmed = False

        def get(self, target, **kw):
            self.calls.append((target, kw.get("headers", {}).get("Referer")))
            if target == "https://www.nseindia.com/":
                self.warmed = True
                return _Resp(b"ok", 200)
            if not self.warmed:
                return _Resp(b"Access Denied", 403)
            return _Resp(sample, 200)

    sess = WarmSession()
    store = FilingStore.in_cache(tmp_path, "TCS")
    filing = store.add_url(url, session=sess)
    assert filing.symbol == "TCS"
    assert [u for u, _ in sess.calls] == [url, "https://www.nseindia.com/", url]
    assert sess.calls[-1][1] == "https://www.nseindia.com/"
