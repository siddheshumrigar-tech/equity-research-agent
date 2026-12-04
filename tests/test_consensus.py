"""Model vs consensus (step 7): Yahoo analyst data fetched with the market data, or a sourced host-agent block.
Consensus never changes a model number. Offline, on samples saved by the spike
(docs/upgrade/step7-consensus-spike.md, tests/fixtures/consensus/)."""
import copy
import json
from pathlib import Path

import openpyxl
import pytest

import recalc
from equity_agent import consensus as cons
from equity_agent import market_data, pipeline
from equity_agent.analyst_inputs import validate_analyst_inputs

SAMPLES = Path(__file__).resolve().parent / "fixtures" / "consensus"
SRC = {"type": "other", "title": "SAMPLE consensus page (test data, not research)", "url": "https://example.com/c",
       "date": "2026-11-30"}


def _yahoo(sym):
    return cons.parse_yahoo(json.loads((SAMPLES / f"{sym}.json").read_text(encoding="utf-8")), f"{sym}.NS",
                            "2026-12-04 21:05")


def _analyse(monkeypatch, fixtures_dir, sym, market=True, block=None, tmp_path=None):
    """The fixture run with the saved Yahoo sample put into the market data (as a fresh download would)."""
    orig = market_data.fetch_market_data

    def fetch(symbol, *a, **k):
        md = orig(symbol, *a, **k)
        if market:
            md.consensus = _yahoo(symbol)
        return md

    monkeypatch.setattr(pipeline, "fetch_market_data", fetch)
    path = None
    if block is not None:
        path = tmp_path / f"{sym}_analyst_inputs.json"
        path.write_text(json.dumps({"symbol": sym, "consensus": block}), encoding="utf-8")
    return pipeline.analyse(sym, cache_dir=fixtures_dir, offline=True, analyst_inputs_path=path)


def test_parse_yahoo_sample():
    c = _yahoo("TCS")
    assert c["target_mean"] == pytest.approx(2415.3901) and c["target_median"] == 2400.0
    assert (c["target_low"], c["target_high"], c["analysts"], c["recommendation"]) == (1920.0, 3266.0, 41, "buy")
    cur, nxt = c["years"]["current"], c["years"]["next"]
    assert cur["eps"] == pytest.approx(153.98813) and nxt["eps"] == pytest.approx(160.6557)
    assert cur["revenue_cr"] == pytest.approx(293138.446664) and cur["revenue_analysts"] == 42
    assert cur["year_ago_revenue_cr"] == pytest.approx(267021.0)
    assert "TCS.NS" in c["source"] and c["fetched_at"] == "2026-12-04 21:05"


def test_parse_yahoo_incomplete_or_foreign_currency():
    assert cons.parse_yahoo({"info": {}, "earnings_estimate": [], "revenue_estimate": []}) == {}
    raw = json.loads((SAMPLES / "TCS.json").read_text(encoding="utf-8"))
    raw["info"]["currency"] = "USD"
    for t in ("earnings_estimate", "revenue_estimate"):
        for rec in raw[t]:
            rec["currency"] = "USD"
    assert cons.parse_yahoo(raw) == {}
    only_target = {"info": {"targetMeanPrice": 100.0, "numberOfAnalystOpinions": 3, "currency": "INR"}}
    c = cons.parse_yahoo(only_target, "X.NS")
    assert c["target_mean"] == 100.0 and "years" not in c


def test_raw_from_ticker_reads_the_tables():
    import pandas as pd

    raw = json.loads((SAMPLES / "TATATECH.json").read_text(encoding="utf-8"))

    class Ticker:
        info = dict(raw["info"], somethingElse=1)
        earnings_estimate = pd.DataFrame(raw["earnings_estimate"]).set_index("period")
        revenue_estimate = pd.DataFrame(raw["revenue_estimate"]).set_index("period")

    class YF:
        Ticker = staticmethod(lambda tick: Ticker())

    got = cons.raw_from_ticker(Ticker())
    assert got["info"] == raw["info"]
    assert cons.parse_yahoo(got, "TATATECH.NS", "x") == cons.parse_yahoo(raw, "TATATECH.NS", "x")
    assert cons.download(YF, "TATATECH.NS")["target_mean"] == pytest.approx(757.7857)


def test_download_failure_never_blocks(monkeypatch):
    """The fetch is optional: a failing Yahoo call adds a warning, the rest of the market data is kept."""
    import sys
    import types

    import pandas as pd

    idx = pd.date_range("2025-01-03", periods=120, freq="W-FRI")
    series = pd.Series([100.0 + i for i in range(120)], index=idx)

    class Boom:
        def __init__(self, tick):
            pass

        @property
        def info(self):
            raise RuntimeError("Yahoo changed its page")

        def history(self, **kw):
            raise RuntimeError("no history")

    fake = types.SimpleNamespace(Ticker=Boom)
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    monkeypatch.setattr(market_data, "_series", lambda *a, **k: series)
    md = market_data.download_market_data("TCS", {"benchmark_index": "^NSEI"})
    assert md.consensus == {} and md.beta_raw is not None
    assert any("Analyst consensus not downloaded" in w for w in md.warnings)
    monkeypatch.setenv("EQUITY_AGENT_CONSENSUS", "0")  # switched off: not even tried
    md = market_data.download_market_data("TCS", {"benchmark_index": "^NSEI"})
    assert not any("consensus" in w.lower() for w in md.warnings)


def test_cache_round_trip_keeps_the_consensus():
    md = market_data.MarketData(consensus=_yahoo("TCS"))
    again = market_data.MarketData.from_dict(json.loads(json.dumps(md.to_dict())))
    assert again.consensus == md.consensus
    assert market_data.MarketData.from_dict({"beta": 1.0}).consensus == {}  # caches written before step 7


def test_fixture_run_has_no_consensus(res_tcs):
    assert res_tcs.consensus is None and res_tcs.market.consensus == {}
    assert pipeline.summary_dict(res_tcs)["valuation"]["consensus"] is None
    assert "CONSENSUS_GAP" not in [f.code for f in res_tcs.flags]


def test_market_data_comparison(monkeypatch, fixtures_dir, res_tcs):
    res = _analyse(monkeypatch, fixtures_dir, "TCS")
    c, v, F = res.consensus, res.valuation, res.forecast.lines
    rows = {r["key"]: r for r in c["rows"]}
    assert list(rows) == ["target", "revenue_cr_fy1", "eps_fy1", "revenue_cr_fy2", "eps_fy2"]  # Yahoo has no EBITDA
    assert all(r["source"] == cons.MARKET for r in c["rows"])
    assert rows["target"]["model"] == v.target_price and rows["target"]["consensus"] == pytest.approx(2415.3901)
    assert rows["target"]["difference"] == pytest.approx(v.target_price / 2415.3901 - 1)
    assert rows["revenue_cr_fy1"]["model"] == F["sales"][0]
    assert rows["revenue_cr_fy1"]["consensus"] == pytest.approx(293138.446664)
    assert rows["eps_fy2"]["model"] == pytest.approx(F["profit_attributable"][1] / res.fin.shares_cr)
    assert c["consensus_upside"] == pytest.approx(2415.3901 / v.price - 1) and c["model_upside"] == v.upside
    assert c["analysts"] == 41 and c["recommendation"] == "buy" and c["notes"] == []
    assert "fetched 2026-12-04 21:05" in c["sources"][cons.MARKET]
    # consensus never changes the model
    b = res_tcs.valuation
    assert (v.target_price, v.rating, v.dcf_value) == (b.target_price, b.rating, b.dcf_value)
    assert res.forecast.lines["sales"] == res_tcs.forecast.lines["sales"]
    assert [f.code for f in res.flags if f.code != "CONSENSUS_GAP"] == [f.code for f in res_tcs.flags]


def test_gap_flag_levels(monkeypatch, fixtures_dir):
    tcs = _analyse(monkeypatch, fixtures_dir, "TCS")  # model 42% above the street
    fl = [f for f in tcs.flags if f.code == "CONSENSUS_GAP"]
    assert [f.severity for f in fl] == ["medium"] and fl[0].category == "model"
    assert "above the consensus target" in fl[0].message and fl[0].metric == pytest.approx(tcs.consensus["target_gap"])
    assert tcs.flags.index(fl[0]) < min(i for i, f in enumerate(tcs.flags) if f.category == "company") \
        if any(f.category == "company" for f in tcs.flags) else True
    cmp = dict(tcs.consensus)
    for gap, want in ((0.10, None), (-0.15, None), (0.20, "low"), (-0.29, "low"), (-0.31, "medium")):
        cmp["target_gap"] = gap
        f = cons.gap_flag(cmp, tcs.cfg)
        assert (f.severity if f else None) == want, gap
    cfg = copy.deepcopy(tcs.cfg)
    cfg["checks"]["consensus_gap_low"], cfg["checks"]["consensus_gap_medium"] = 0.05, 0.08
    cmp["target_gap"] = 0.06
    assert cons.gap_flag(cmp, cfg).severity == "low"
    assert cons.gap_flag(None) is None


def test_fiscal_years_matched_on_eps_when_revenue_differs(monkeypatch, fixtures_dir):
    """RELIANCE: Yahoo's year-ago revenue is not the reported one, its year-ago EPS is. EPS rows only, with a note."""
    res = _analyse(monkeypatch, fixtures_dir, "RELIANCE")
    keys = [r["key"] for r in res.consensus["rows"]]
    assert keys == ["target", "eps_fy1", "eps_fy2"]
    assert any("revenue estimates are not shown" in n for n in res.consensus["notes"])


def test_years_not_matched_drops_the_estimates(res_tcs):
    y = _yahoo("TCS")
    y["years"]["current"]["year_ago_revenue_cr"] *= 1.2
    y["years"]["current"]["year_ago_eps"] *= 1.2
    c = cons.compare(res_tcs.fin, res_tcs.forecast, res_tcs.valuation, y)
    assert [r["key"] for r in c["rows"]] == ["target"]
    assert any("cannot be matched" in n for n in c["notes"])


def test_analyst_block_validation():
    ok = {"as_of": "2026-11-30", "target": 3400, "target_low": 2900, "target_high": 4100, "analysts": 38,
          "estimates": {"FY27": {"revenue_cr": 293000, "ebitda_cr": 78000, "eps": 154.0}}, "source": SRC}
    assert cons.block_errors(ok) == []
    assert validate_analyst_inputs({"symbol": "TCS", "consensus": ok}, "TCS") == []
    for change, text in (({"source": None}, "consensus"), ({"target": -5}, "consensus.target"),
                         ({"target": 5000}, "between target_low and target_high"),
                         ({"as_of": "30 Nov"}, "consensus.as_of"), ({"analysts": 0}, "consensus.analysts"),
                         ({"estimates": {"2027": {"eps": 1}}}, "fiscal year like"),
                         ({"estimates": {"FY27": {"pat": 1}}}, "unknown figure"),
                         ({"estimates": {"FY27": {"revenue_cr": 0}}}, "above 0")):
        errs = cons.block_errors({**ok, **change})
        assert any(text in e for e in errs), (change, errs)
    assert any("give a target or at least one estimate" in e for e in cons.block_errors({"source": SRC}))
    assert validate_analyst_inputs({"symbol": "TCS", "consensus": {"target": 3400}}, "TCS")  # unsourced: rejected


def test_analyst_block_overrides_market_data_row_by_row(monkeypatch, fixtures_dir, tmp_path):
    block = {"as_of": "2026-11-30", "target": 3300.0, "target_low": 2800.0, "target_high": 3900.0, "analysts": 30,
             "rating": "buy", "estimates": {"FY27": {"ebitda_cr": 80000.0, "eps": 150.0}}, "source": SRC}
    res = _analyse(monkeypatch, fixtures_dir, "TCS", block=block, tmp_path=tmp_path)
    rows = {r["key"]: r for r in res.consensus["rows"]}
    assert rows["target"]["consensus"] == 3300.0 and rows["target"]["source"] == cons.ANALYST
    assert rows["eps_fy1"]["consensus"] == 150.0 and rows["eps_fy1"]["source"] == cons.ANALYST
    assert rows["ebitda_cr_fy1"]["source"] == cons.ANALYST  # EBITDA comes only from the sourced block
    assert rows["ebitda_cr_fy1"]["model"] == res.forecast.lines["ebitda"][0]
    assert rows["revenue_cr_fy1"]["source"] == cons.MARKET  # not in the block: the market-data figure stays
    assert rows["eps_fy2"]["source"] == cons.MARKET
    assert set(res.consensus["sources"]) == {cons.ANALYST, cons.MARKET}
    assert "as of 2026-11-30" in res.consensus["sources"][cons.ANALYST]
    assert res.consensus["analysts"] == 30 and res.consensus["recommendation"] == "buy"
    assert res.analyst.consensus == block


def test_analyst_block_alone(monkeypatch, fixtures_dir, tmp_path, res_tata):
    block = {"target": 700.0, "source": SRC}
    res = _analyse(monkeypatch, fixtures_dir, "TATATECH", market=False, block=block, tmp_path=tmp_path)
    assert [r["key"] for r in res.consensus["rows"]] == ["target"]
    assert res.valuation.target_price == res_tata.valuation.target_price  # the block changes no number
    assert "CONSENSUS_GAP" not in [f.code for f in res.flags]  # 687 vs 700: inside 15%


@pytest.fixture(scope="module")
def built_cons(fixtures_dir, tmp_path_factory):
    mp = pytest.MonkeyPatch()
    tmp = tmp_path_factory.mktemp("cons")
    try:
        block = {"as_of": "2026-11-30", "estimates": {"FY27": {"ebitda_cr": 1250.0}}, "source": SRC}
        res = _analyse(mp, fixtures_dir, "TATATECH", block=block, tmp_path=tmp)
        return pipeline.write_outputs(res, tmp / "out", make_pdf=True)
    finally:
        mp.undo()


def test_summary_and_pack(built_cons):
    s = json.loads(Path(built_cons.summary_path).read_text(encoding="utf-8"))
    c = s["valuation"]["consensus"]
    assert c["consensus_target"] == pytest.approx(757.7857) and c["target_source"] == "market data"
    assert c["model_target"] == pytest.approx(s["valuation"]["target_price"], abs=0.01)
    assert [r["key"] for r in c["rows"]] == ["target", "revenue_cr_fy1", "ebitda_cr_fy1", "eps_fy1", "revenue_cr_fy2",
                                             "eps_fy2"]
    assert "does not change any model number" in c["statement"]
    pack = json.loads(Path(built_cons.pack_path).read_text(encoding="utf-8"))
    assert pack["consensus"]["rows"][0]["key"] == "target"


def test_pdf_table(built_cons, built_tata):
    assert "Model vs consensus (comparison only)" in built_cons.report_exhibits
    assert "Model vs consensus (comparison only)" not in built_tata.report_exhibits
    from pypdf import PdfReader

    text = "\n".join(p.extract_text() or "" for p in PdfReader(built_cons.pdf_path).pages)
    for needle in ("market data", "analyst input", "mean of 14 analysts", "does not change any model number",
                   "Yahoo Finance analyst data via yfinance (TATATECH.NS)"):
        assert needle in text, needle


def test_excel_block_values_and_live_model(built_cons):
    wb = openpyxl.load_workbook(built_cons.xlsx_path)
    ws = wb["Analyst Inputs"]
    rows = {ws.cell(r, 1).value: r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value}
    assert any(k.startswith("Model vs consensus") for k in rows)
    notes = [ws.cell(r, 2).value for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == "Note"]
    assert any("does not change any model number" in str(n) for n in notes)
    t = rows["12-month target price"]
    assert ws.cell(t, 2).value == pytest.approx(757.7857) and ws.cell(t, 6).value == "market data"
    assert not str(ws.cell(t, 2).value).startswith("=")  # consensus: a value
    assert str(ws.cell(t, 4).value).startswith("=")  # model: live
    e = rows["FY27E EBITDA"]
    assert ws.cell(e, 2).value == 1250.0 and ws.cell(e, 6).value == "analyst input"
    if not recalc.available():
        pytest.skip("No recalculation engine (LibreOffice or the 'formulas' package) installed")
    vals = recalc.recalc(built_cons.xlsx_path)
    v, F = built_cons.valuation, built_cons.forecast.lines
    got = lambda r, col: vals[("ANALYST INPUTS", f"{col}{r}")]
    assert got(t, "D") == pytest.approx(v.target_price, abs=0.01)
    assert got(t, "G") == pytest.approx(v.target_price / 757.7857 - 1, abs=1e-6)
    assert got(e, "D") == pytest.approx(F["ebitda"][0], abs=0.01)
    assert got(rows["FY27E EPS"], "D") == pytest.approx(F["eps"][0], abs=0.001)
    assert got(rows["FY28E revenue"], "D") == pytest.approx(F["sales"][1], abs=0.01)
    up = rows["Upside to the consensus target at the current price"]
    assert got(up, "B") == pytest.approx(757.7857 / v.price - 1, abs=1e-6)
    # the block feeds nothing: the target on the Valuation Summary is the model's
    vs = wb["Valuation Summary"]
    tr = [r for r in range(1, vs.max_row + 1) if vs.cell(r, 1).value == "TARGET PRICE, 12 months (₹)"][0]
    assert vals[("VALUATION SUMMARY", f"C{tr}")] == pytest.approx(v.target_price, abs=0.01)


@pytest.mark.parametrize("check", ["test_no_iferror_zero", "test_protection_and_one_input_style", "test_print_setup",
                                   "test_units_in_headers", "test_number_formats_avoid_negative_zero",
                                   "test_named_ranges"])
def test_workbook_hygiene_holds(built_cons, check):
    """The workbook rules of tests/test_workbook_hygiene.py on a workbook with the extra sheet / block."""
    import test_workbook_hygiene as hygiene

    getattr(hygiene, check)(openpyxl.load_workbook(built_cons.xlsx_path))
