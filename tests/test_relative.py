"""Task 9: partial P/E reversion, Tukey-trimmed peer EV/EBITDA with percentiles, multi-segment guard."""
import statistics

import openpyxl
import pytest

from equity_agent.config import load_market_config
from equity_agent.peers import Peer, PeerSet
from equity_agent.valuation import current_pe, pe_band


def _labels(ws):
    return {ws.cell(r, 1).value: r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value}


def test_pe_band_rule():
    hist = {"FY22": 30.0, "FY23": 20.0, "FY24": 25.0, "FY25": 70.0, "FY26": 22.0}
    b = pe_band(hist, current=16.0, reversion=0.5, outlier_multiple=2.0)
    assert b.excluded == ["FY25"]  # 70 > 2 x median 25
    kept = [30.0, 20.0, 25.0, 22.0]
    assert b.median == pytest.approx(statistics.median(kept))
    assert b.sd == pytest.approx(statistics.stdev(kept))
    assert b.base == pytest.approx(16 + 0.5 * (b.median - 16))
    assert b.bear == pytest.approx(min(16, b.base - b.sd))
    assert b.bull == pytest.approx(max(16, b.base + b.sd))
    one = pe_band({"FY26": 20.0}, current=18.0)
    assert one.base == one.bear == one.bull == pytest.approx(18.0)


def test_tcs_base_pe_per_formula(res_tcs):
    v, f = res_tcs.valuation, res_tcs.fin
    cur, _ = current_pe(f)
    assert cur == pytest.approx(f.market_cap / f.ttm["profit_for_pe"])  # Screener TTM 'Profit for PE'
    assert cur == pytest.approx(f.pe, abs=0.1)  # Screener's own P/E is on the same earnings
    kept = list(v.pe_band.kept.values())
    assert v.pe_base == pytest.approx(cur + 0.5 * (statistics.median(kept) - cur))
    assert v.pe_value == pytest.approx(v.pe_base * v.ntm_eps)
    assert v.pe_low == pytest.approx(v.pe_band.bear * v.ntm_eps)
    assert v.pe_high == pytest.approx(v.pe_band.bull * v.ntm_eps)
    # history on EPS excluding exceptional items: FY26 'Profit for PE' 52,326 vs attributable 49,210
    assert f.lines["profit_for_pe"][-1] == pytest.approx(52326)
    s = v.scenarios
    assert s["bull"].pe_value == pytest.approx(v.pe_band.bull * s["bull"].eps_ntm)
    assert s["bear"].pe_value == pytest.approx(v.pe_band.bear * s["bear"].eps_ntm)


def _ps(vals, dates=None):
    peers = [Peer(symbol=f"P{i}", name=f"P{i}", consolidated=True, ev_ebitda=x,
                  bs_date=(dates or {}).get(i, "")) for i, x in enumerate(vals)]
    return PeerSet(subject="X", peers=peers, source="Screener.in peer table", fetched_at="")


def test_peer_trim_excludes_outliers_and_stale_dates():
    pm = _ps([9.6, 12.7, 9.2, 16.2, 13.9, 34.1, -3.0, None], {1: "Mar 2026"}).trimmed(
        "ev_ebitda", 1.5, "Sep 2026", 3)
    assert pm.status["P6"].startswith("outside") and pm.status["P7"] == "not available"
    assert pm.status["P1"].startswith("balance sheet")  # 6 months older than the subject's
    assert pm.status["P5"] == "Tukey outlier"  # 34.1 above Q3 + 1.5 x IQR of [9.6, 9.2, 16.2, 13.9, 34.1]
    kept = sorted(pm.kept.values())
    assert kept == [9.2, 9.6, 13.9, 16.2]
    q1, _, q3 = statistics.quantiles(kept, n=4, method="inclusive")
    assert (pm.median, pm.q1, pm.q3) == pytest.approx((statistics.median(kept), q1, q3))


def test_ev_ebitda_scenarios_use_percentiles(res_tcs):
    v = res_tcs.valuation
    pm = v.peer_multiple
    assert v.peer_ev_ebitda == pytest.approx(pm.median)
    assert "PERSISTENT" not in pm.kept  # 34.1x, Tukey outlier among TCS's peers
    bridge = v.cash + v.investments - v.borrowings - v.minority_interest
    assert pm.q1 < pm.median < pm.q3
    from equity_agent.model_engine import run_forecast
    from equity_agent.valuation import ntm
    for s, m in (("bull", pm.q3), ("bear", pm.q1)):
        F = run_forecast(res_tcs.fin, res_tcs.drivers, s, len(res_tcs.forecast.years)).lines
        e = ntm(F["ebitda"][0], F["ebitda"][1], v.ntm_weight)
        assert v.scenarios[s].ev_ebitda_value == pytest.approx((m * e + bridge) / v.shares_cr)
    assert v.scenarios["bear"].ev_ebitda_value < v.scenarios["base"].ev_ebitda_value < v.scenarios["bull"].ev_ebitda_value
    assert v.ev_ebitda_value == pytest.approx((pm.median * v.ntm_ebitda + bridge) / v.shares_cr)


def test_reliance_multi_segment_guard(res_reliance):
    v = res_reliance.valuation
    assert v.multi_segment and v.multi_segment_open and v.ev_weight_zeroed
    assert "ev_ebitda" not in v.weights
    assert v.weights["dcf"] == pytest.approx(2 / 3) and v.weights["pe"] == pytest.approx(1 / 3)
    flag = [f for f in res_reliance.flags if f.code == "MULTI_SEGMENT_NO_SOTP"]
    assert flag and flag[0].severity == "high"


def test_guard_lifts_with_analyst_peers_or_sotp(res_reliance):
    from equity_agent.analyst_inputs import AnalystInputs
    from equity_agent.valuation import compute_valuation

    r = res_reliance
    ps = PeerSet(subject=r.peers.subject, peers=r.peers.peers, source="Analyst-selected peers: test",
                 fetched_at="")
    v = compute_valuation(r.fin, r.drivers, r.forecast, r.market, r.cfg, peers=ps, compute_extras=False,
                          compute_reverse=False)
    assert v.multi_segment_open and not v.ev_weight_zeroed and v.weights.get("ev_ebitda", 0) > 0
    ai = AnalystInputs(symbol="RELIANCE", sotp=[{"segment": "All", "method": "EV/EBITDA", "metric_value_cr": 100000,
                                                 "multiple": 8, "source": {"type": "t", "title": "t"}}])
    v2 = compute_valuation(r.fin, r.drivers, r.forecast, r.market, r.cfg, peers=r.peers, analyst=ai,
                           compute_extras=False, compute_reverse=False)
    assert not v2.multi_segment_open
    assert "RELIANCE" in load_market_config()["multi_segment"]["symbols"]


def test_excel_pe_and_peer_trim_parity(recalc_tcs, built_tcs, res_tcs):
    v = res_tcs.valuation
    wb = openpyxl.load_workbook(built_tcs.xlsx_path)
    lab = _labels(wb["Valuation Summary"])
    get = lambda s: recalc_tcs[("VALUATION SUMMARY", f"C{lab[s]}")]
    assert get("Current P/E (x) = market cap / earnings for P/E") == pytest.approx(v.pe_current, rel=1e-9)
    assert get("Median P/E of the kept years (x)") == pytest.approx(v.pe_median, rel=1e-9)
    assert get("Base P/E (x) = current + share x (median - current)") == pytest.approx(v.pe_base, rel=1e-9)
    assert get("Bear P/E (x) = MIN(current, base - 1 SD)") == pytest.approx(v.pe_band.bear, rel=1e-9)
    assert get("Bull P/E (x) = MAX(current, base + 1 SD)") == pytest.approx(v.pe_band.bull, rel=1e-9)
    assert get("P/E value per share (₹) = P/E used x NTM EPS") == pytest.approx(v.pe_value, rel=1e-9)
    hist_row = lab["P/E (x)"]
    for j, x in enumerate(v.pe_history.values()):
        col = openpyxl.utils.get_column_letter(2 + j)
        assert recalc_tcs[("VALUATION SUMMARY", f"{col}{hist_row}")] == pytest.approx(x, rel=1e-9)
    pl = _labels(wb["Peers"])
    pget = lambda s: recalc_tcs[("PEERS", f"C{pl[s]}")]
    pm = v.peer_multiple
    assert pget("Trimmed median EV/EBITDA (base case)") == pytest.approx(pm.median, rel=1e-9)
    assert pget("Trimmed 25th percentile (bear case)") == pytest.approx(pm.q1, rel=1e-9)
    assert pget("Trimmed 75th percentile (bull case)") == pytest.approx(pm.q3, rel=1e-9)
    assert get("Peer median EV/EBITDA (x), Tukey-trimmed (Peers)") == pytest.approx(pm.median, rel=1e-9)
    assert get("TARGET PRICE, 12 months (₹)") == pytest.approx(v.target_price, abs=0.01)


def test_excel_guard_zeroes_ev_weight(recalc_reliance, built_reliance, res_reliance):
    v = res_reliance.valuation
    wb = openpyxl.load_workbook(built_reliance.xlsx_path)
    lab = _labels(wb["Valuation Summary"])
    r = lab["EV/EBITDA vs peers"]
    assert recalc_reliance[("VALUATION SUMMARY", f"D{r}")] == pytest.approx(0.0)
    assert recalc_reliance[("VALUATION SUMMARY", f"C{lab['TARGET PRICE, 12 months (₹)']}")] == pytest.approx(
        v.target_price, abs=0.01)


def test_peer_table_read_from_the_company_page():
    """Screener now renders the peer table inside the company page; the old endpoint answers 405."""
    from equity_agent.peers import embedded_peer_table, parse_peer_table

    page = ('<html><body><section id="peers"><div id="peers-table-placeholder"><table>'
            '<tr><th>S.No.</th><th>Name</th></tr>'
            '<tr data-row-company-id="1"><td>1.</td><td><a href="/company/TCS/consolidated/">TCS</a></td></tr>'
            '<tr data-row-company-id="2"><td>2.</td><td><a href="/company/INFY/consolidated/">Infosys</a></td></tr>'
            '<tr data-row-company-id="3"><td>3.</td><td><a href="/company/STARHEALTH/">Star Health</a></td></tr>'
            '</table></div></section></body></html>')
    rows = parse_peer_table(embedded_peer_table(page))
    assert [(r["symbol"], r["consolidated"]) for r in rows] == [("TCS", True), ("INFY", True), ("STARHEALTH", False)]
    assert embedded_peer_table("<html><body><section id='peers'></section></body></html>") is None
    assert embedded_peer_table('<div id="peers-table-placeholder">Loading</div>') is None
