"""Task 6: capex = maintenance + growth, depreciation capped at the opening net block with retirements, CWIP as a
ratio to capex, right-of-use (lease) additions and lease liabilities forecast, fade-stage reinvestment from the
year-5 rate to g / RONIC (plan decision 7)."""
import copy
from datetime import date

import openpyxl
import pytest
from openpyxl.utils import get_column_letter

from equity_agent.checks import run_checks
from equity_agent.excel_writer import DCF_ROWS
from equity_agent.model_engine import run_forecast

FIXTURES = ["res_tcs", "res_tata", "res_asian", "res_reliance"]


def _growth(res, t):
    s = [res.fin.lines["sales"][-1]] + list(res.forecast.lines["sales"])
    return s[t + 1] / s[t] - 1


def test_tcs_net_block_does_not_shrink(res_tcs):
    assert res_tcs.forecast.lines["fixed_assets"][-1] >= res_tcs.fin.lines["fixed_assets"][-1]


def test_tcs_fcff_continuous_into_fade(res_tcs):
    f, n = res_tcs.valuation.fcff, len(res_tcs.forecast.years)
    assert abs(f[n] / f[n - 1] - 1) <= 0.10, (f[n - 1], f[n])


@pytest.mark.parametrize("name", FIXTURES)
def test_reinvestment_non_negative_when_growing(name, request):
    res = request.getfixturevalue(name)
    F, v = res.forecast.lines, res.valuation
    for t in range(len(res.forecast.years)):
        if _growth(res, t) > 0:
            assert F["capex"][t] >= F["non_lease_depreciation"][t] - 1e-9, (name, t)
            assert F["reinvestment"][t] >= 0, (name, t, F["reinvestment"][t])
    for g, re in zip(v.growth_fade, v.reinvestment_fade):
        if g > 0:
            assert re >= 0, (name, v.reinvestment_fade)


def test_capex_is_maintenance_plus_growth(res_tcs):
    d, F = res_tcs.drivers, res_tcs.forecast.lines
    s_prev = res_tcs.fin.lines["sales"][-1]
    for t in range(len(res_tcs.forecast.years)):
        s = F["sales"][t]
        assert F["lease_depreciation"][t] == pytest.approx(min(F["depreciation"][t], F["lease_repaid"][t]))
        nld = F["depreciation"][t] - F["lease_depreciation"][t]
        assert F["non_lease_depreciation"][t] == pytest.approx(nld)
        assert F["capex_maintenance"][t] == pytest.approx(nld * (s / s_prev))
        assert F["capex_growth"][t] == pytest.approx(max(0.0, s - s_prev) / d.value("sales_to_capital", "base", t))
        assert F["capex"][t] == pytest.approx((F["capex_maintenance"][t] + F["capex_growth"][t])
                                              * d.value("capex_mult", "base", t))
        s_prev = s


def test_scenario_capex_multiple(res_tcs):
    base = res_tcs.forecast.lines
    bear = run_forecast(res_tcs.fin, res_tcs.drivers, "bear").lines
    m = res_tcs.drivers.value("capex_mult", "bear", 0)
    assert m == pytest.approx(res_tcs.cfg["scenarios"]["capex_mult"]["bear"])
    assert bear["capex"][0] == pytest.approx((bear["capex_maintenance"][0] + bear["capex_growth"][0]) * m)
    assert bear["capex"][0] > base["capex"][0]


def test_depreciation_capped_at_opening_net_block(res_tcs):
    d = copy.deepcopy(res_tcs.drivers)
    it = d.items["dep_rate"]
    it.base = it.bull = it.bear = 0.60  # 60% of the opening gross block is more than the opening net block
    F = run_forecast(res_tcs.fin, d, "base").lines
    opening = [res_tcs.fin.lines["fixed_assets"][-1]] + list(F["fixed_assets"][:-1])
    gross = [res_tcs.fin.gross_block[-1]] + list(F["gross_block"][:-1])
    assert F["depreciation"][0] == pytest.approx(opening[0])
    for t, (dep, nb, gb) in enumerate(zip(F["depreciation"], opening, gross)):
        assert dep == pytest.approx(min(0.60 * gb, nb)), t
        assert F["fixed_assets"][t] >= -1e-6


@pytest.mark.parametrize("name", FIXTURES)
def test_gross_block_less_accumulated_depreciation_is_net_block(name, request):
    res = request.getfixturevalue(name)
    F, d = res.forecast.lines, res.drivers
    if res.fin.gross_block is None:
        pytest.skip("net-block basis")
    gross = [res.fin.gross_block[-1]] + list(F["gross_block"])
    acc = [res.fin.acc_dep[-1]] + list(F["acc_dep"])
    for t in range(len(res.forecast.years)):
        assert F["gross_block"][t] - F["acc_dep"][t] == pytest.approx(F["fixed_assets"][t], rel=1e-9, abs=1e-6)
        assert F["retirements"][t] == pytest.approx(min(gross[t] * d.value("retire_rate", "base", t), acc[t]))
        assert F["retirements"][t] >= 0 and F["acc_dep"][t] >= 0


@pytest.mark.parametrize("name", ["res_tcs", "res_reliance"])
def test_cwip_is_a_ratio_of_capex(name, request):
    res = request.getfixturevalue(name)
    F, d = res.forecast.lines, res.drivers
    prev = res.fin.lines["cwip"][-1]
    for t in range(len(res.forecast.years)):
        cap = F["capex"][t]
        assert F["cwip"][t] == pytest.approx(min(cap * d.value("cwip_ratio", "base", t), prev + cap))
        assert prev + cap - F["cwip"][t] >= -1e-9  # amount capitalised from capex and CWIP is never negative
        prev = F["cwip"][t]


def test_lease_roll_forward(res_tcs):
    F, d = res_tcs.forecast.lines, res_tcs.drivers
    assert d.lease_basis == "payments"
    prev = res_tcs.fin.lines["lease_liabilities"][-1]
    for t in range(len(res_tcs.forecast.years)):
        assert F["lease_repaid"][t] == pytest.approx(prev * d.value("lease_repay_rate", "base", t))
        assert F["lease_additions"][t] == pytest.approx(F["sales"][t] * d.value("lease_add_pct", "base", t))
        assert F["lease_liabilities"][t] == pytest.approx(prev + F["lease_additions"][t] - F["lease_repaid"][t])
        prev = F["lease_liabilities"][t]
    assert F["lease_liabilities"][-1] > res_tcs.fin.lines["lease_liabilities"][-1]  # leases grow with the business
    # TCS reports lease principal repaid (Screener "Financial liabilities"): FY26 1,861 Cr
    assert res_tcs.fin.lines["lease_repaid"][-1] == pytest.approx(1861)


@pytest.mark.parametrize("name", FIXTURES)
def test_balance_sheet_balances_every_year_every_scenario(name, request):
    res = request.getfixturevalue(name)
    for s in ("base", "bull", "bear"):
        F = run_forecast(res.fin, res.drivers, s).lines
        assert all(abs(x) < 1e-6 for x in F["balance_check"]), (name, s, F["balance_check"])


def test_ronic_capped_by_config(res_tcs):
    v, cap = res_tcs.valuation, res_tcs.cfg["ronic_cap"]
    assert 0 < cap < 1
    assert v.ronic <= cap + 1e-12


def test_roic_capped_flag(res_tcs):
    r = res_tcs
    kw = dict(valuation_date=date(2026, 11, 12), peers=r.peers, snapshot=r.snapshot)
    v = copy.copy(r.valuation)
    v.roic_raw, v.roic_capped, v.ronic_capped = 1.5, True, False
    codes = {f.code: f for f in run_checks(r.fin, r.drivers, v, r.market, r.cfg, **kw)}
    assert "ROIC_CAPPED" in codes and codes["ROIC_CAPPED"].severity == "medium"
    v.roic_raw, v.roic_capped, v.ronic_capped = 0.30, False, False
    assert "ROIC_CAPPED" not in {f.code for f in run_checks(r.fin, r.drivers, v, r.market, r.cfg, **kw)}
    v.ronic_capped = True
    assert "ROIC_CAPPED" in {f.code for f in run_checks(r.fin, r.drivers, v, r.market, r.cfg, **kw)}


# ---------------------------------------------------------------- Excel parity
def _row(ws, prefix):
    full = lambda c: c.comment.text if c.comment is not None else c.value  # long labels: full text in the comment
    rows = [r for r in range(1, ws.max_row + 1)
            if isinstance(ws.cell(r, 1).value, str) and full(ws.cell(r, 1)).strip().startswith(prefix)]
    assert len(rows) == 1, f"{ws.title}: expected one row starting '{prefix}', found {rows}"
    return rows[0]


PPE_ROWS = {
    "Add: capex": "capex",
    "Less: increase in capital work in progress": None,
    "Add: right-of-use additions": "lease_additions",
    "Less: depreciation": "depreciation",
    "Closing net block": "fixed_assets",
    "Gross block": "gross_block",
    "Retirements (fully": "retirements",
    "Accumulated depreciation": "acc_dep",
    "Capital work in progress": "cwip",
    "Lease depreciation": "lease_depreciation",
    "Non-lease depreciation": "non_lease_depreciation",
    "Maintenance capex": "capex_maintenance",
    "Growth capex": "capex_growth",
}
LEASE_ROWS = {"Add: new leases": "lease_additions", "Less: lease principal repaid": "lease_repaid",
              "Closing lease liabilities": "lease_liabilities"}


def test_excel_ppe_and_lease_schedule_equal_python(built_tcs, recalc_tcs):
    wb = openpyxl.load_workbook(built_tcs.xlsx_path)
    F, n = built_tcs.forecast.lines, built_tcs.fin.n
    cwip_prev = [built_tcs.fin.lines["cwip"][-1]] + list(F["cwip"][:-1])
    for sheet, rows in (("PP&E Schedule", PPE_ROWS), ("Schedules", LEASE_ROWS)):
        ws = wb[sheet]
        for prefix, key in rows.items():
            r = _row(ws, prefix)
            want = ([c - p for c, p in zip(F["cwip"], cwip_prev)] if key is None else F[key])
            for t, w in enumerate(want):
                got = recalc_tcs.get((sheet.upper(), f"{get_column_letter(2 + n + t)}{r}"))
                assert got == pytest.approx(w, rel=1e-9, abs=1e-6), (sheet, prefix, t, got, w)
    bs = wb["Balance Sheet"]
    r = _row(bs, "Lease liabilities")
    for t in range(len(built_tcs.forecast.years)):
        got = recalc_tcs[("BALANCE SHEET", f"{get_column_letter(2 + n + t)}{r}")]
        assert got == pytest.approx(F["lease_liabilities"][t], rel=1e-9)
    chk = _row(bs, "Balance check")
    assert all(abs(recalc_tcs[("BALANCE SHEET", f"{get_column_letter(2 + i)}{chk}")]) < 0.01
               for i in range(n, n + len(built_tcs.forecast.years)))


def test_excel_dcf_reinvestment_equals_python(recalc_tcs, res_tcs):
    v = res_tcs.valuation
    get = lambda key: recalc_tcs[("DCF VALUATION", f"C{DCF_ROWS[key]}")]
    assert get("ronic_cap") == pytest.approx(res_tcs.cfg["ronic_cap"])
    assert get("ronic") == pytest.approx(v.ronic, abs=1e-9)
    assert get("dcf_value") == pytest.approx(v.dcf_value, abs=0.01)
    for j in range(len(v.fcff)):
        col = get_column_letter(2 + j)
        assert recalc_tcs[("DCF VALUATION", f"{col}{DCF_ROWS['reinv_rate']}")] == pytest.approx(
            v.reinvestment_rate[j], abs=1e-9), j
        assert recalc_tcs[("DCF VALUATION", f"{col}{DCF_ROWS['reinvestment']}")] == pytest.approx(
            v.reinvestment[j], abs=0.01), j
        assert recalc_tcs[("DCF VALUATION", f"{col}{DCF_ROWS['fcff']}")] == pytest.approx(v.fcff[j], abs=0.01), j
    h = DCF_ROWS["sens_head"]
    for i in range(5):
        for j in range(5):
            col = get_column_letter(2 + j)
            assert recalc_tcs[("DCF VALUATION", f"{col}{h + 1 + i}")] == pytest.approx(
                v.sensitivity_grid[i][j], abs=0.01)
