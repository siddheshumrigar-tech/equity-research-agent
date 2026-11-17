"""One market snapshot: one price, one price date and one 52-week range across the report and the workbook."""
from datetime import date
from types import SimpleNamespace

import pytest

from equity_agent.market_data import MarketData, build_snapshot, trading_date, trading_days_between


def _fin(price=100.0, fetched="2026-11-11 23:41", hi=120.0, lo=80.0):
    return SimpleNamespace(price=price, fetched_at=fetched, high_52=hi, low_52=lo)


def _md(last_date="2026-11-11", n=300, close=None, unadj=False):
    from datetime import timedelta

    d0 = date.fromisoformat(last_date)
    days, d = [], d0
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d.isoformat())
        d -= timedelta(days=1)
    days.reverse()
    closes = [90.0 + (k % 20) for k in range(n)]
    if close is not None:
        closes[-1] = close
    md = MarketData(price_dates=days, price_close=[c * 0.97 for c in closes[:-1]] + [closes[-1]],
                    index_close=[1000.0] * n, fetched_at="2026-11-12 00:48")
    if unadj:
        md.price_close_unadj = list(closes)
        md.price_high_unadj = [c + 2 for c in closes]
        md.price_low_unadj = [c - 3 for c in closes]
    return md


def test_trading_date_of_a_fetch_time():
    assert trading_date("2026-11-11 23:41") == date(2026, 11, 11)  # after the close: that day's close
    assert trading_date("2026-11-12 08:00") == date(2026, 11, 11)  # before the open: previous session
    assert trading_date("2026-11-14 10:00") == date(2026, 11, 13)  # Saturday: Friday's close
    assert trading_days_between(date(2026, 11, 11), date(2026, 11, 16)) == 3
    assert trading_days_between(date(2026, 11, 11), date(2026, 11, 17)) == 4


def test_screener_price_kept_when_newer_or_same_session():
    s = build_snapshot(_fin(), _md("2026-11-11", close=101.0))
    assert s.price == 100.0 and s.price_date == "2026-11-11" and s.price_source.startswith("Screener.in")


def test_newer_yfinance_close_wins():
    s = build_snapshot(_fin(), _md("2026-11-13", close=105.0, unadj=True))
    assert s.price == 105.0 and s.price_date == "2026-11-13" and "yfinance" in s.price_source


def test_52_week_range_from_unadjusted_highs_and_lows():
    md = _md("2026-11-13", close=105.0, unadj=True)
    s = build_snapshot(_fin(), md)
    assert s.high_52 == max(md.price_high_unadj[-252:])
    assert s.low_52 == min(md.price_low_unadj[-252:])
    assert s.closes == md.price_close_unadj and not s.closes_adjusted


def test_fallback_to_screener_range_and_adjusted_closes():
    md = _md("2026-11-11", close=101.0)
    s = build_snapshot(_fin(hi=99.0), md)  # range widened to include the price
    assert (s.low_52, s.high_52) == (80.0, 100.0)
    assert "Screener.in" in s.range_source
    assert s.closes == md.price_close and s.closes_adjusted
    assert any("dividend-adjusted" in w for w in s.warnings)


def test_price_date_lag_flag(res_tata):
    from equity_agent.checks import run_checks

    r = res_tata
    snap = r.snapshot
    pd_ = date.fromisoformat(snap.price_date)
    from datetime import timedelta

    def codes(vdate):
        return {f.code: f.severity for f in run_checks(r.fin, r.drivers, r.valuation, r.market, r.cfg,
                                                       valuation_date=vdate, snapshot=snap)}

    d, n = pd_, 0
    while n < 3:
        d += timedelta(days=1)
        n += d.weekday() < 5
    assert "PRICE_DATE_LAG" not in codes(d)
    d += timedelta(days=1 if d.weekday() < 4 else 7 - d.weekday())
    assert codes(d)["PRICE_DATE_LAG"] == "medium"


def test_one_52_week_range_in_pdf_and_football(built_tcs):
    from pypdf import PdfReader

    from equity_agent.report.sections.valuation import football_rows
    from equity_agent.report.styles import fmt_num

    s = built_tcs.snapshot
    assert built_tcs.fin.price == s.price
    assert built_tcs.technicals.high_52w == s.high_52 and built_tcs.technicals.low_52w == s.low_52
    hi, lo = fmt_num(s.high_52), fmt_num(s.low_52)
    pages = [p.extract_text() or "" for p in PdfReader(built_tcs.pdf_path).pages]
    assert f"{hi} / {lo}" in pages[0]
    tech = [p for p in pages if "52-week high" in p and "Indicator" in p]
    assert len(tech) == 1 and hi in tech[0] and lo in tech[0]
    rows = football_rows(built_tcs)
    assert ("52-week range", s.low_52, s.high_52) in rows


def test_tokens_equal_table_values(built_tcs):
    from equity_agent.narrative import build_tokens
    from equity_agent.ratios import annual
    from equity_agent.report.styles import fmt_pct

    r = built_tcs
    tok = build_tokens(r)
    v, s = r.valuation, r.snapshot
    assert tok["wacc"] == f"{v.wacc * 100:.1f}%"
    assert tok["cost_of_equity"] == f"{v.ke * 100:.1f}%"
    assert tok["price"] == f"₹{s.price:,.0f}"
    assert tok["high_52w"] == f"₹{s.high_52:,.0f}" and tok["low_52w"] == f"₹{s.low_52:,.0f}"
    assert tok["price_date"] == date.fromisoformat(s.price_date).strftime("%d %b %Y")
    k = r.fin.n - 1
    assert tok["roe"] == fmt_pct(annual(r)["roe"][k])
    # median_pe is now a real median (Task 9: partial P/E reversion), not the mean under another name
    import statistics
    assert tok["median_pe"] == f"{statistics.median(r.valuation.pe_band.kept.values()):.1f}x"
    from pypdf import PdfReader

    text = "\n".join(p.extract_text() or "" for p in PdfReader(r.pdf_path).pages)
    for key in ("wacc", "cost_of_equity", "price_date"):
        assert tok[key] in text, key


def test_excel_shows_the_snapshot_price_and_date(built_tcs):
    import openpyxl

    s = built_tcs.snapshot
    wb = openpyxl.load_workbook(built_tcs.xlsx_path)
    ws = wb["Cover Page"]
    cover = {ws.cell(r, 2).value: ws.cell(r, 3).value for r in range(1, 40)}
    assert cover["Current price (₹)"] == "=" + "Drivers!$C$" + str(  # live link to the Drivers price input
        next(r for r in range(1, 200) if wb["Drivers"].cell(r, 1).value == "Current share price (₹)"))
    assert wb["Drivers"][cover["Current price (₹)"].split("!")[1].replace("$", "")].value == s.price
    assert cover["Price date"] == s.price_date
    assert cover["52-week high / low (₹)"] == f"{s.high_52:,.0f} / {s.low_52:,.0f}"
    dash = wb["Dashboard"]
    labels = [dash.cell(r, 21).value for r in range(1, 8)]
    assert any(isinstance(x, str) and s.price_date_text in x for x in labels)
