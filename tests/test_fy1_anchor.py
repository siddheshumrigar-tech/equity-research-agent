"""FY1 anchored on reported quarters (Task 4): year to date + last year's remaining quarters x (1 + YTD growth),
EBITDA on the year-to-date margin; analyst overrides win; Excel Quarterly sheet and Drivers link."""
import copy
from datetime import date

import openpyxl
import pytest
from openpyxl.utils import get_column_letter

from equity_agent.drivers import DRIVER_ORDER, GROWTH_OFFSET, MARGIN_OFFSET, Override, build_drivers
from equity_agent.model_engine import run_forecast
from equity_agent.quarterly import fy1_anchor


def _drop_fy1_quarters(fin):
    f = copy.deepcopy(fin)
    fy1 = f.years[-1] + 1
    keep = [i for i, lab in enumerate(f.quarter_labels) if f.quarter_fy(lab) != fy1]
    f.quarter_labels = [f.quarter_labels[i] for i in keep]
    f.quarters = {k: [v[i] for i in keep] for k, v in f.quarters.items()}
    return f


def test_tcs_fy1_from_reported_quarters(fin_tcs):
    a, _ = fy1_anchor(fin_tcs)
    assert a.reported == ["Jun 2026", "Sep 2026"]
    assert a.prior == ["Jun 2025", "Sep 2025"]
    assert a.remaining == ["Dec 2025", "Mar 2026"]
    assert a.ytd_sales == 145463
    g = 145463 / (63437 + 65799) - 1
    assert a.ytd_growth == pytest.approx(g)
    assert round(1 + g, 3) == 1.126
    h2 = 67087 + 70698
    assert a.remaining_ly_sales == h2
    assert a.sales == pytest.approx(145463 + h2 * (1 + g))
    assert a.sales >= fin_tcs.ttm["sales"]
    ytd_e = 18556 + 18815
    assert a.ebitda == pytest.approx(ytd_e + h2 * (1 + g) * ytd_e / 145463)
    d = build_drivers(fin_tcs)
    fc = run_forecast(fin_tcs, d, "base")
    assert d.value("sales_growth", "base", 0) == pytest.approx(a.sales / fin_tcs.lines["sales"][-1] - 1)
    assert fc.lines["sales"][0] == pytest.approx(a.sales)
    assert fc.lines["ebitda"][0] == pytest.approx(a.ebitda)
    # later years glide to the long-run anchor (Task 5)
    g0, lr = d.value("sales_growth", "base", 0), d.items["sales_growth"].base
    assert d.value("sales_growth", "base", 1) == pytest.approx(g0 + (lr - g0) / 4)
    assert d.value("sales_growth", "base", 4) == pytest.approx(lr)


def test_maruti_seasonality_kept(fin_maruti):
    a, _ = fy1_anchor(fin_maruti)
    q = dict(zip(fin_maruti.quarter_labels, fin_maruti.quarters["sales"]))
    h1_ly, h2_ly = q["Jun 2025"] + q["Sep 2025"], q["Dec 2025"] + q["Mar 2026"]
    assert h2_ly / h1_ly > 1.2  # the second half is the bigger one
    assert a.remaining_sales / a.ytd_sales == pytest.approx(h2_ly / h1_ly)
    assert a.sales > 2 * a.ytd_sales  # not the year to date annualised


def test_no_reported_quarter_keeps_driver(fin_tcs):
    f = _drop_fy1_quarters(fin_tcs)
    a, _ = fy1_anchor(f)
    assert a is None
    d = build_drivers(f)
    assert d.fy1 is None
    # FY1 starts from the 3-year figure (clamped), a full scenario offset applies, and the path ends on the anchor
    for key in ("sales_growth", "ebitda_margin"):
        it = d.items[key]
        assert d.value(key, "base", 0) == pytest.approx(it.clamp_value)
        assert d.paths[key].scale == 1.0
        assert d.value(key, "base", 4) == pytest.approx(it.base)
    assert d.items["sales_growth"].clamp_value == pytest.approx(d.items["sales_growth"].historical)


def test_override_wins_over_anchor(fin_tcs):
    d = build_drivers(fin_tcs)
    d.overrides["sales_growth"] = {0: Override(0.05, "test")}
    assert d.value("sales_growth", "base", 0) == pytest.approx(0.05)
    assert d.value("sales_growth", "bull", 0) == pytest.approx(0.05 + GROWTH_OFFSET)


def test_scenario_offset_on_unreported_quarters(fin_tcs):
    d = build_drivers(fin_tcs)
    a = d.fy1
    g0 = d.value("sales_growth", "base", 0)
    assert d.value("sales_growth", "bull", 0) == pytest.approx(g0 + GROWTH_OFFSET * a.remaining_ly_sales / a.base_sales)
    m0 = d.value("ebitda_margin", "base", 0)
    assert d.value("ebitda_margin", "bear", 0) == pytest.approx(m0 - MARGIN_OFFSET * a.remaining_sales / a.sales)
    fc = run_forecast(fin_tcs, d, "bull")
    # bull revenue for the remaining quarters = last year's x (1 + YTD growth + offset); reported quarters unchanged
    assert fc.lines["sales"][0] - a.ytd_sales == pytest.approx(
        a.remaining_ly_sales * (1 + a.ytd_growth + GROWTH_OFFSET))


def test_fy1_checks(res_tcs):
    from equity_agent.checks import run_checks

    def codes(d):
        return {f.code: f.severity for f in run_checks(res_tcs.fin, d, res_tcs.valuation, res_tcs.market, res_tcs.cfg,
                                                       valuation_date=date(2026, 11, 11))}

    c = codes(res_tcs.drivers)
    assert "FY1E_BELOW_TTM" not in c and "IMPLIED_REMAINING_DECLINE" not in c
    d = copy.deepcopy(res_tcs.drivers)
    d.overrides["sales_growth"] = {0: Override(0.02, "test")}  # FY27E 272,361 < TTM 283,248
    c = codes(d)
    assert c["FY1E_BELOW_TTM"] == "high" and c["IMPLIED_REMAINING_DECLINE"] == "high"


def _block(ws):
    return {ws.cell(r, 1).value: r for r in range(1, ws.max_row + 1) if isinstance(ws.cell(r, 1).value, str)}


def test_quarterly_sheet_and_drivers_link(built_tcs, recalc_tcs):
    wb = openpyxl.load_workbook(built_tcs.xlsx_path)
    ws = wb["Quarterly"]
    fin, d, fc = built_tcs.fin, built_tcs.drivers, built_tcs.forecast
    a = d.fy1
    labels = _block(ws)

    def val(prefix):
        rows = [r for lab, r in labels.items() if lab.startswith(prefix)]
        assert len(rows) == 1, prefix
        return recalc_tcs[("QUARTERLY", f"B{rows[0]}")]

    assert [ws.cell(3, c).value for c in range(2, 14)] == fin.quarter_labels[-12:]
    assert ws.cell(3, 14).value == "TTM"
    assert recalc_tcs[("QUARTERLY", f"N{labels['Revenue']}")] == pytest.approx(fin.ttm["sales"])
    assert val("Revenue, FY27 year to date") == pytest.approx(a.ytd_sales)
    assert val("Year-to-date revenue growth") == pytest.approx(a.ytd_growth, rel=1e-12)
    assert val("FY27E revenue = ") == pytest.approx(a.sales, rel=1e-12)
    assert val("FY27E EBITDA = ") == pytest.approx(a.ebitda, rel=1e-12)
    assert val("FY27E revenue growth") == pytest.approx(d.value("sales_growth", "base", 0), rel=1e-12)
    assert val("FY27E EBITDA margin") == pytest.approx(d.value("ebitda_margin", "base", 0), rel=1e-12)
    drv = wb["Drivers"]
    starts = {lab: r for lab, r in _block(drv).items() if "(path start" in lab}
    assert len(starts) == 2 and all("Quarterly!" in drv.cell(r, 3).value for r in starts.values())
    for key in ("sales_growth", "ebitda_margin"):
        cell = f"G{7 + DRIVER_ORDER.index(key)}"
        assert any(f"$C${r}" in drv[cell].value for r in starts.values())
        assert recalc_tcs[("DRIVERS", cell)] == pytest.approx(d.value(key, "base", 0), rel=1e-12)
    col = get_column_letter(2 + fin.n)
    assert recalc_tcs[("INCOME STATEMENT", f"{col}5")] == pytest.approx(fc.lines["sales"][0], rel=1e-12)
    assert recalc_tcs[("INCOME STATEMENT", f"{col}11")] == pytest.approx(fc.lines["ebitda"][0], rel=1e-12)


def test_pdf_shows_ytd_plus_remaining(built_tcs):
    assert any("year to date + remaining quarters" in t for t in built_tcs.report_exhibits)
