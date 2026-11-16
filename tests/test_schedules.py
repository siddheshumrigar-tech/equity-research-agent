"""Task 7: minority-interest, debt and share-count schedules (the lease schedule came with Task 6), and one
enterprise-value definition (market cap + borrowings incl. leases + minority interest - cash - investments) for the
company, its current EV and its peers, all on the latest reported balance sheet."""
import openpyxl
import pytest
from openpyxl.utils import get_column_letter

from equity_agent.model_engine import run_forecast
from equity_agent.peers import fetch_peer_snapshot, subject_snapshot
from equity_agent.ratios import enterprise_value

FIXTURES = ["res_tcs", "res_tata", "res_asian", "res_reliance"]


def test_minority_roll_forward(res_reliance):
    d, L = res_reliance.drivers, res_reliance.fin.lines
    for s in ("base", "bear"):
        F = run_forecast(res_reliance.fin, d, s).lines
        prev = L["minority_interest"][-1]
        for t in range(len(F["sales"])):
            share = -F["minority_share"][t]
            div = max(share, 0.0) * d.value("dividend_payout", s, t)
            assert F["minority_dividends"][t] == pytest.approx(div)
            assert F["minority_interest"][t] == pytest.approx(prev + share - div)
            assert F["cff"][t] == pytest.approx(-F["dividends"][t] - div - F["lease_repaid"][t])
            prev = F["minority_interest"][t]
        assert F["minority_dividends"][0] > 0  # RELIANCE minorities take ~15% of PAT


def test_debt_held_flat_and_interest_on_opening_borrowings(res_tcs, res_reliance):
    for res in (res_tcs, res_reliance):
        F, L, d = res.forecast.lines, res.fin.lines, res.drivers
        for k in ("lt_borrowings", "st_borrowings", "other_borrowings"):
            assert all(x == pytest.approx(L[k][-1]) for x in F[k]), k
        prev = L["borrowings"][-1]
        for t in range(len(F["sales"])):
            assert F["borrowings"][t] == pytest.approx(F["lt_borrowings"][t] + F["st_borrowings"][t]
                                                       + F["lease_liabilities"][t] + F["other_borrowings"][t])
            assert F["interest"][t] == pytest.approx(prev * d.value("interest_rate", "base", t))
            prev = F["borrowings"][t]


@pytest.mark.parametrize("name", FIXTURES)
def test_shares_from_attributable_profit_and_reported_eps(name, request):
    f = request.getfixturevalue(name).fin
    implied = f.lines["profit_attributable"][-1] / f.eps[-1]
    assert f.shares_cr == pytest.approx(implied, rel=1e-12)
    assert f.shares_basis.startswith("attributable profit / reported EPS")
    assert f.market_cap == pytest.approx(f.shares_cr * f.price, rel=1e-12)
    assert abs(f.market_cap / f.market_cap_reported - 1) < 0.05  # Screener's rounded market cap


def test_latest_balance_sheet(res_tcs):
    b = res_tcs.fin.latest_bs
    assert b["label"] == "Sep 2026"
    assert b["lease_liabilities"] == pytest.approx(11808)
    assert b["minority_interest"] == pytest.approx(1008)  # Mar-26: 1,238
    assert b["borrowings"] == pytest.approx(11808)  # TCS borrowings are all lease liabilities
    assert b["cash"] == pytest.approx(14058) and b["investments"] == pytest.approx(40840)


@pytest.mark.parametrize("name", ["res_tcs", "res_reliance"])
def test_one_enterprise_value_definition(name, request):
    res = request.getfixturevalue(name)
    f, v, b = res.fin, res.valuation, res.fin.latest_bs
    ev = enterprise_value(f.market_cap, b["borrowings"], b["minority_interest"], b["cash"], b["investments"])
    assert v.current_ev == pytest.approx(ev)
    assert b["minority_interest"] > 0
    assert subject_snapshot(f).ev == pytest.approx(ev)
    assert v.exit_multiple == pytest.approx(v.current_ev_ebitda)


def test_peer_ev_uses_the_same_definition_and_date(client, res_tcs):
    """TCS read as if it were a peer: same balance-sheet date and components as the subject's current EV."""
    p = fetch_peer_snapshot(client, "TCS", True)
    b = res_tcs.fin.latest_bs
    assert p.bs_date == b["label"] == "Sep 2026"
    for key in ("borrowings", "minority_interest", "cash", "investments"):
        assert getattr(p, key) == pytest.approx(b[key]), key
    assert p.ev == pytest.approx(enterprise_value(p.market_cap, p.borrowings, p.minority_interest, p.cash,
                                                  p.investments))


# ---------------------------------------------------------------- Excel parity
def _row(ws, prefix):
    full = lambda c: c.comment.text if c.comment is not None else c.value  # long labels: full text in the comment
    rows = [r for r in range(1, ws.max_row + 1)
            if isinstance(ws.cell(r, 1).value, str) and full(ws.cell(r, 1)).strip().startswith(prefix)]
    assert len(rows) == 1, f"{ws.title}: expected one row starting '{prefix}', found {rows}"
    return rows[0]


def test_excel_schedules_equal_python(built_tcs, recalc_tcs):
    wb = openpyxl.load_workbook(built_tcs.xlsx_path)
    f, F, v = built_tcs.fin, built_tcs.forecast.lines, built_tcs.valuation
    n, nf = f.n, len(built_tcs.forecast.years)
    ws = wb["Schedules"]
    get = lambda r, i: recalc_tcs.get(("SCHEDULES", f"{get_column_letter(2 + i)}{r}"))
    rows = {"Less: dividends to minorities": "minority_dividends", "Closing minority interest": "minority_interest",
            "Closing borrowings excl. leases": None, "Total borrowings incl. leases": "borrowings"}
    for prefix, key in rows.items():
        r = _row(ws, prefix)
        for t in range(nf):
            want = (F["lt_borrowings"][t] + F["st_borrowings"][t] + F["other_borrowings"][t]) if key is None \
                else F[key][t]
            assert get(r, n + t) == pytest.approx(want, rel=1e-9, abs=1e-6), (prefix, t)
    r = _row(ws, "Shares (Cr)")
    for i in range(n):
        if f.eps[i] and f.eps[i] > 0:
            assert get(r, i) == pytest.approx(f.lines["profit_attributable"][i] / f.eps[i], rel=1e-9)
    assert get(r, n - 1) == pytest.approx(f.shares_cr, rel=1e-12)
    drv = wb["Drivers"]
    assert recalc_tcs[("DRIVERS", f"C{_row(drv, 'Shares outstanding')}")] == pytest.approx(f.shares_cr, rel=1e-12)
    assert recalc_tcs[("DRIVERS", f"C{_row(drv, 'Market capitalisation')}")] == pytest.approx(f.market_cap, rel=1e-12)
    assert get(_row(ws, "Enterprise value ="), 0) == pytest.approx(v.current_ev, rel=1e-9)
    assert get(_row(ws, "EV / EBITDA"), 0) == pytest.approx(v.current_ev_ebitda, rel=1e-9)
    cf = wb["Cash Flow"]
    r = _row(cf, "Dividends paid to minorities")
    for t in range(nf):
        got = recalc_tcs[("CASH FLOW", f"{get_column_letter(2 + n + t)}{r}")]
        assert got == pytest.approx(-F["minority_dividends"][t], rel=1e-9)
