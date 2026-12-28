"""Capital allocation and operating leverage (equity_agent/capital_allocation.py, ratios.operating_leverage): the uses
of cash from operations sum to CFO in every reported year, rows come from the reported lines, and DOL, incremental
EBITDA margin and ROIIC equal their hand formulas."""
from types import SimpleNamespace

import pytest

from equity_agent.capital_allocation import USE_KEYS, WINDOW_YEARS, capital_allocation
from equity_agent.ratios import extended, operating_leverage, roiic


@pytest.mark.parametrize("which", ["tcs", "asian", "reliance"])
def test_uses_sum_to_cfo_every_reported_year(which, request):
    res = request.getfixturevalue(f"res_{which}")
    ca = capital_allocation(res)
    L = res.fin.lines
    assert ca["years"] == res.fin.year_labels
    for i in range(res.fin.n):
        assert sum(ca["rows"][k][i] for k in USE_KEYS) == pytest.approx(L["cfo"][i], abs=1e-6), (which, i)
        assert ca["identity_gap"][i] == pytest.approx(0, abs=1e-6)
    assert ca["rows"]["capex"] == L["capex"]
    assert ca["rows"]["net_debt_repaid"] == [r - p for r, p in zip(L["repayment_of_borrowings"],
                                                                     L["proceeds_from_borrowings"])]
    assert ca["rows"]["equity_raised"] == [-p for p in L["proceeds_from_shares"]]
    assert ca["rows"]["dividends"] == L["dividends_paid"]
    assert ca["rows"]["net_change_in_cash"] == [o + i + c for o, i, c in zip(L["cfo"], L["cfi"], L["cff"])]


def test_named_rows_match_the_raw_screener_schedules(res_tcs):
    """Each named use against the TCS cash-flow schedules as Screener prints them (outflows negative there, uses
    positive here), and both residuals against the schedule items they collect. A sign error in a named line would
    otherwise move silently into a residual (the CFO identity holds for any named values)."""
    import json

    from conftest import FIXTURES

    def sched(name):
        raw = json.loads((FIXTURES / "TCS" / "consolidated" / f"schedule_cash-flow_{name}.json").read_text(
            encoding="utf-8"))
        return {k: {m: float(str(v).replace(",", "")) for m, v in row.items()} for k, row in raw.items()}

    cfi, cff = sched("cash_from_investing_activity"), sched("cash_from_financing_activity")
    rows = capital_allocation(res_tcs)["rows"]
    for i, y in enumerate(res_tcs.fin.years):
        m = f"Mar {y}"
        assert rows["capex"][i] == -cfi["Fixed assets purchased"][m], m
        assert rows["investments_purchased"][i] == -cfi["Investments purchased"][m], m
        assert rows["investments_sold"][i] == cfi["Investments sold"][m], m
        assert rows["acquisitions"][i] == -cfi["Acquisition of companies"][m], m
        assert rows["dividends"][i] == -cff["Dividends paid"][m], m
        assert rows["lease_principal"][i] == -cff["Financial liabilities"][m], m
        assert rows["repayment"][i] == -cff["Repayment of borrowings"][m], m
        assert rows["proceeds_from_borrowings"][i] == cff["Proceeds from borrowings"][m], m
        assert rows["interest_paid"][i] == -cff["Interest paid fin"][m], m
        assert rows["equity_raised"][i] == -cff["Proceeds from shares"][m], m
        rest_cfi = sum(cfi[k][m] for k in ("Fixed assets sold", "Interest received", "Dividends received",
                                           "Inter corporate deposits", "Other investing items"))
        assert rows["other_investing"][i] == pytest.approx(-rest_cfi, abs=1.0), m
        assert rows["other_financing"][i] == pytest.approx(-cff["Other financing items"][m], abs=1.0), m
    fy26 = res_tcs.fin.years.index(2026)
    assert (rows["acquisitions"][fy26], rows["interest_paid"][fy26], rows["investments_sold"][fy26]) == (
        6768.0, 901.0, 148023.0)


@pytest.mark.parametrize("which", ["tcs", "asian", "reliance"])
def test_window_totals_and_shares(which, request):
    res = request.getfixturevalue(f"res_{which}")
    ca = capital_allocation(res)
    w, n = ca["window"], res.fin.n
    k0 = n - WINDOW_YEARS
    assert (w["first"], w["last"], w["years"]) == (res.fin.year_labels[k0], res.fin.year_labels[-1], WINDOW_YEARS)
    assert w["totals"]["cfo"] == pytest.approx(sum(res.fin.lines["cfo"][k0:]))
    assert w["totals"]["cfo"] > 0
    assert sum(w["shares_of_cfo"].values()) == pytest.approx(1.0, abs=1e-9)
    for i in range(n):
        if ca["rows"]["cfo"][i] > 0:
            assert sum(ca["shares_of_cfo"][k][i] for k in USE_KEYS) == pytest.approx(1.0, abs=1e-9)
        else:
            assert all(ca["shares_of_cfo"][k][i] is None for k in USE_KEYS)
    ext = extended(res)
    nop, ic = ext["nopat"], ext["invested_capital"]
    assert w["roiic"] == pytest.approx((nop[n - 1] - nop[k0]) / (ic[n - 1] - ic[k0]))
    assert len(ca["text"]) == 4 and all(isinstance(s, str) and s for s in ca["text"])
    assert w["first"] in ca["text"][0]


def test_operating_leverage_hand_formulas(res_tcs):
    ol = operating_leverage(res_tcs)
    ext = extended(res_tcs)
    L, F = res_tcs.fin.lines, res_tcs.forecast.lines
    sales, ebitda = L["sales"] + F["sales"], L["ebitda"] + F["ebitda"]
    ebit, nop, ic = ext["ebit_operating"], ext["nopat"], ext["invested_capital"]
    n_all = len(sales)
    for key in ol:
        assert len(ol[key]) == n_all
        assert ol[key][0] is None
    assert all(v is None for v in ol["roiic_3y"][:3])
    for t in range(1, n_all):
        sg, eg = sales[t] / sales[t - 1] - 1, ebit[t] / ebit[t - 1] - 1
        assert ol["sales_growth"][t] == pytest.approx(sg)
        assert ol["ebit_growth"][t] == pytest.approx(eg)
        assert ol["dol"][t] == pytest.approx(eg / sg)
        assert ol["incremental_ebitda_margin"][t] == pytest.approx(
            (ebitda[t] - ebitda[t - 1]) / (sales[t] - sales[t - 1]))
    for t in range(3, n_all):
        if ic[t] - ic[t - 3] > 0:
            assert ol["roiic_3y"][t] == pytest.approx((nop[t] - nop[t - 3]) / (ic[t] - ic[t - 3]))
        else:
            assert ol["roiic_3y"][t] is None
    ca = capital_allocation(res_tcs)
    assert ca["latest"]["dol"] == ol["dol"][res_tcs.fin.n - 1]


def test_roiic_and_dol_none_rules():
    assert roiic([10.0, 12.0, 14.0, 20.0], [100.0, 110.0, 120.0, 100.0], 3) == [None, None, None, None]  # IC fell
    assert roiic([10.0, 12.0, 14.0, 20.0], [100.0, 110.0, 120.0, 100.0], 1) == [None, pytest.approx(0.2),
                                                                              pytest.approx(0.2), None]
    assert roiic([None, 12.0, 14.0, 20.0], [100.0, 110.0, 120.0, 150.0], 3) == [None, None, None, None]
    assert roiic([10.0, 12.0, 14.0, 20.0], [100.0, 110.0, 120.0, 150.0], 3)[3] == pytest.approx(0.2)
    stub = SimpleNamespace(fin=SimpleNamespace(lines={"sales": [100.0, 100.0, 120.0, 0.0],
                                                      "ebitda": [20.0, 25.0, 30.0, 5.0]}),
                           forecast=SimpleNamespace(lines={"sales": [10.0], "ebitda": [1.0]}))
    ext = {"ebit_operating": [10.0, -5.0, 12.0, 6.0, 1.0], "nopat": [None] * 5, "invested_capital": [1.0] * 5}
    ol = operating_leverage(stub, ext)
    assert ol["dol"][1] is None  # revenue growth 0
    assert ol["dol"][2] is None  # EBIT_t-1 <= 0
    assert ol["dol"][3] == pytest.approx((6 / 12 - 1) / (0 / 120 - 1))
    assert ol["dol"][4] is None  # revenue_t-1 = 0
    assert ol["incremental_ebitda_margin"][1] is None  # delta revenue 0
    assert ol["incremental_ebitda_margin"][2] == pytest.approx(5 / 20)
    assert ol["roiic_3y"] == [None] * 5
