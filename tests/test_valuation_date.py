"""Task 8: DCF from the valuation date (stub FY1, periods from the valuation date, bridge on the latest balance sheet)."""
from datetime import date

import pytest
from openpyxl.utils import get_column_letter

from equity_agent.excel_writer import DCF_ROWS
from equity_agent.valuation import (DCFInputs, bridge_date, compute_valuation, ntm_weight, three_stage,
                                    valuation_bridge)


def _inp(**kw):
    base = dict(fcff=[100.0] * 5, sales_last=1000.0, growth_last=0.0, margin_last=0.1, tax_last=0.0, nopat_last=100.0,
                ebitda_margin_last=0.12, roic_raw=0.12, roic_cap=1.0, n_fade=5)
    base.update(kw)
    return DCFInputs(**base)


def test_full_year_stub_keeps_mid_year_periods():
    r = three_stage(_inp(), 0.10, 0.0, 0.5, ronic_override=0.10)
    assert r.year_fraction == [1.0] * 10
    assert r.periods == pytest.approx([t - 0.5 for t in range(1, 11)])


def test_stub_counts_only_the_remaining_part_of_fy1():
    w, s = 0.10, 0.25
    r = three_stage(_inp(stub=s), w, 0.0, 0.5, ronic_override=w)
    assert r.year_fraction == [s] + [1.0] * 9
    # FY1 cash flow mid-way through the stub, later years mid-year after the stub
    assert r.periods == pytest.approx([s / 2] + [s + t - 1.5 for t in range(2, 11)])
    assert r.pvs[0] == pytest.approx(100 * s / (1 + w) ** (s / 2))
    assert r.pvs[1] == pytest.approx(100 / (1 + w) ** (s + 0.5))
    assert r.pv_tv == pytest.approx(r.tv / (1 + w) ** r.periods[-1])
    assert r.ev == pytest.approx(sum(r.pvs) + r.pv_tv)


def test_bridge_date_rule(res_tcs):
    fin = res_tcs.fin
    assert fin.latest_bs["label"] == "Sep 2026"
    # the half-year balance sheet is used once it is dated on or before the valuation date
    assert bridge_date(fin, date(2026, 11, 16)) == "Sep 2026"
    assert bridge_date(fin, date(2026, 3, 31)) == fin.period_labels[-1] == "Mar 2026"
    b = valuation_bridge(fin, date(2026, 11, 16))
    for key in ("cash", "investments", "borrowings", "minority_interest"):
        assert b[key] == pytest.approx(fin.latest_bs[key])
        assert valuation_bridge(fin, date(2026, 3, 31))[key] == pytest.approx(fin.lines[key][-1])


def _value_at(res, d):
    return compute_valuation(res.fin, res.drivers, res.forecast, res.market, res.cfg, peers=res.peers,
                             analyst=res.analyst, valuation_date=d, compute_extras=False, compute_reverse=False)


def test_fiscal_year_end_reproduces_the_old_dcf(res_tcs):
    """Valuation date = FY0 year-end: full FY1, periods 0.5 .. 9.5, bridge on the annual balance sheet."""
    v = _value_at(res_tcs, date(2026, 3, 31))
    L, w = res_tcs.fin.lines, v.wacc
    assert v.ntm_weight == pytest.approx(1.0)
    assert (v.dcf_stub, v.bridge_gap_years, v.bridge_roll) == (1.0, 0.0, 1.0)
    assert v.periods == pytest.approx([t - 0.5 for t in range(1, 11)])
    old_pv = [f / (1 + w) ** (t - 0.5) for t, f in enumerate(v.fcff, 1)]
    old_ev = sum(old_pv) + v.terminal_value / (1 + w) ** 9.5
    assert v.enterprise_value == pytest.approx(old_ev, rel=1e-12)
    assert v.bridge_date == "Mar 2026"
    old_bridge = L["cash"][-1] + L["investments"][-1] - L["borrowings"][-1] - L["minority_interest"][-1]
    assert v.dcf_value == pytest.approx((old_ev + old_bridge) / v.shares_cr, rel=1e-12)
    assert v.exit_value == pytest.approx(
        (v.sum_pv_explicit + res_tcs.forecast.lines["ebitda"][-1] * v.exit_multiple / (1 + w) ** 5 + old_bridge)
        / v.shares_cr, rel=1e-12)


def test_today_uses_stub_and_latest_balance_sheet(res_tcs):
    """The DCF starts at the bridge balance sheet (Sep 2026), so the cash generated between it and the valuation
    date is counted; the value is then rolled to the valuation date at Ke - dividend yield."""
    v, fin = res_tcs.valuation, res_tcs.fin
    vd = date.fromisoformat(v.valuation_date)
    assert v.ntm_weight == pytest.approx(ntm_weight(fin, vd))  # the NTM weight still runs from the valuation date
    s = (date(2027, 3, 31) - date(2026, 9, 30)).days / 365
    gap = (vd - date(2026, 9, 30)).days / 365
    assert v.dcf_stub == pytest.approx(s) and v.year_fraction[0] == pytest.approx(s)
    assert v.bridge_gap_years == pytest.approx(gap)
    assert s == pytest.approx(v.ntm_weight + gap)  # the stub is longer by exactly the gap
    assert v.bridge_roll == pytest.approx((1 + v.ke - v.dividend_yield) ** gap)
    assert v.dcf_value == pytest.approx(v.equity_value / v.shares_cr * v.bridge_roll, rel=1e-12)
    assert v.debt == pytest.approx(fin.latest_bs["borrowings"])  # WACC debt weight on the same balance sheet
    assert v.weight_debt == pytest.approx(v.debt / (v.debt + v.market_cap))
    assert v.periods[0] == pytest.approx(s / 2)
    assert v.periods[1] == pytest.approx(s + 0.5)
    assert v.pv_fcff[0] == pytest.approx(v.fcff[0] * s * v.discount_factors[0])
    assert v.bridge_date == "Sep 2026"
    assert v.cash == pytest.approx(fin.latest_bs["cash"])
    assert v.borrowings == pytest.approx(fin.latest_bs["borrowings"])
    n = len(res_tcs.forecast.years)
    assert v.exit_value == pytest.approx(
        (v.sum_pv_explicit + res_tcs.forecast.lines["ebitda"][-1] * v.exit_multiple / (1 + v.wacc) ** (s + n - 1)
         + v.cash + v.investments - v.borrowings - v.minority_interest) / v.shares_cr * v.bridge_roll, rel=1e-12)


def test_stub_cash_is_counted_once(res_tcs):
    """Moving the valuation date within the half-year changes neither the cash flows counted nor the bridge: the
    value moves only by the roll-forward (before the fix, FCFF between the balance sheet and the date was lost)."""
    a, b = _value_at(res_tcs, date(2026, 10, 1)), _value_at(res_tcs, date(2026, 12, 15))
    assert a.bridge_date == b.bridge_date == "Sep 2026"
    assert a.enterprise_value == pytest.approx(b.enterprise_value, rel=1e-12)
    assert a.equity_value == pytest.approx(b.equity_value, rel=1e-12)
    assert b.dcf_value / a.dcf_value == pytest.approx((1 + a.ke - a.dividend_yield) ** (75 / 365), rel=1e-12)
    assert b.dcf_value > a.dcf_value


def test_excel_valuation_date_parity(recalc_tcs, res_tcs):
    v = res_tcs.valuation
    get = lambda key: recalc_tcs[("DCF VALUATION", f"C{DCF_ROWS[key]}")]
    assert get("stub") == pytest.approx(v.dcf_stub, abs=1e-12)
    assert get("gap") == pytest.approx(v.bridge_gap_years, abs=1e-12)
    assert get("value_bs") == pytest.approx(v.equity_value / v.shares_cr, abs=0.01)
    assert get("dcf_value") == pytest.approx(v.dcf_value, abs=0.01)
    assert get("exit_value") == pytest.approx(v.exit_value, abs=0.01)
    assert recalc_tcs[("CAPM & WACC", "C13")] == pytest.approx(v.debt, abs=0.01)
    assert get("wacc") == pytest.approx(v.wacc, abs=1e-12)
    for j in range(len(v.fcff)):
        col = get_column_letter(2 + j)
        cell = lambda key: recalc_tcs[("DCF VALUATION", f"{col}{DCF_ROWS[key]}")]
        assert cell("frac") == pytest.approx(v.year_fraction[j], abs=1e-12), j
        assert cell("period") == pytest.approx(v.periods[j], abs=1e-12), j
        assert cell("df") == pytest.approx(v.discount_factors[j], abs=1e-12), j
        assert cell("pv") == pytest.approx(v.pv_fcff[j], abs=0.01), j
    for key, attr in (("cash", "cash"), ("inv", "investments"), ("debt", "borrowings"),
                      ("minority", "minority_interest")):
        assert get(key) == pytest.approx(getattr(v, attr), abs=0.01), key
    assert get("ev") == pytest.approx(v.enterprise_value, rel=1e-9)
    assert get("dcf_value") == pytest.approx(v.dcf_value, rel=1e-9)
    assert get("exit_value") == pytest.approx(v.exit_value, rel=1e-9)
    h = DCF_ROWS["sens_head"]
    for i in range(5):
        for j in range(5):
            x = recalc_tcs[("DCF VALUATION", f"{get_column_letter(2 + j)}{h + 1 + i}")]
            assert x == pytest.approx(v.sensitivity_grid[i][j], rel=1e-9), (i, j)
