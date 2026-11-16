"""Driver paths to long-run anchors (Task 5): revenue growth and EBITDA margin move in a straight line from FY1 to
the anchor by forecast year 5; overrides win; the Drivers sheet writes history, anchors, offsets and paths as
formulas that match Python every year."""
import shutil
import statistics

import openpyxl
import pytest
from openpyxl.utils import get_column_letter

import recalc
from equity_agent.drivers import DRIVER_ORDER, YEAR_DRIVERS, Override, build_drivers
from equity_agent.peers import revenue_cagr

PATH_KEYS = ("sales_growth", "ebitda_margin")


def test_anchors_tcs(res_tcs):
    d, fin = res_tcs.drivers, res_tcs.fin
    a = d.anchors
    s, L = fin.lines["sales"], fin.lines
    assert a.company_span == 10
    assert a.company_cagr == pytest.approx((s[-1] / s[-11]) ** 0.1 - 1)
    vals = sorted(v for v in (revenue_cagr(p, 5) for p in res_tcs.peers.peers) if v is not None)
    q1, _, q3 = statistics.quantiles(vals, n=4, method="inclusive")
    lo, hi = q1 - 1.5 * (q3 - q1), q3 + 1.5 * (q3 - q1)
    assert a.peer_median == pytest.approx(statistics.median([v for v in vals if lo <= v <= hi]))
    want = min(max((a.company_cagr + a.peer_median) / 2, res_tcs.valuation.terminal_growth), 0.20)
    assert d.items["sales_growth"].base == pytest.approx(want)
    m = [L["ebitda"][k] / L["sales"][k] for k in range(fin.n - 10, fin.n)]
    assert d.items["ebitda_margin"].base == pytest.approx(min(statistics.median(m), 1 - d.items["cogs_pct"].base))
    assert d.items["sales_growth"].historical == pytest.approx((s[-1] / s[-4]) ** (1 / 3) - 1)


def test_trimmed_peer_median_and_cap(res_asian, res_tata):
    a = res_asian.drivers.anchors
    assert "SIRCA" in a.peer_cagrs and "SIRCA" not in a.peer_kept  # Tukey outlier (28% vs 8-13%)
    t = res_tata.drivers.anchors
    assert (t.company_cagr + t.peer_median) / 2 > 0.20
    assert res_tata.drivers.items["sales_growth"].base == pytest.approx(0.20)  # capped


@pytest.mark.parametrize("name", ["res_tcs", "res_asian", "res_tata", "res_reliance"])
def test_paths_are_straight_lines_to_the_anchor(name, request):
    r = request.getfixturevalue(name)
    d, n = r.drivers, len(r.forecast.years)
    for key in PATH_KEYS:
        p = d.paths[key]
        for s in ("base", "bull", "bear"):
            path = [d.value(key, s, t) for t in range(n)]
            steps = [b - a for a, b in zip(path, path[1:])]
            assert all(x >= -1e-12 for x in steps) or all(x <= 1e-12 for x in steps), (key, s, path)
            assert path[0] == pytest.approx(p.start + (d.value(key, s) - p.ref) * p.scale)
            assert path[-1] == pytest.approx(d.value(key, s))
            assert steps[0] == pytest.approx(steps[-1], abs=1e-12)


def test_overrides_win_and_the_glide_resumes(fin_tcs):
    d = build_drivers(fin_tcs)
    a = d.items["sales_growth"].base
    d.overrides["sales_growth"] = {1: Override(0.30, "test")}
    assert d.value("sales_growth", "base", 0) == pytest.approx(d.paths["sales_growth"].start)
    assert d.value("sales_growth", "base", 1) == pytest.approx(0.30)
    assert d.value("sales_growth", "base", 2) == pytest.approx(0.30 + (a - 0.30) / 3)
    assert d.value("sales_growth", "base", 4) == pytest.approx(a)


def test_anchor_config(res_tcs):
    an = res_tcs.cfg["anchors"]
    assert an["glide_to_year"] == 5 and an["growth_cap"] == 0.20 and an["company_years"] == 10
    assert an["method"]
    assert res_tcs.drivers.paths["sales_growth"].years == an["glide_to_year"] - 1


def _check_drivers(wb, vals, d, scenario, nf):
    ws = wb["Drivers"]
    for key in DRIVER_ORDER:
        r = 7 + DRIVER_ORDER.index(key)
        it = d.items[key]
        if it.historical is not None:
            f = ws.cell(r, 2).value
            assert isinstance(f, str) and f.startswith("="), key
            assert vals[("DRIVERS", f"B{r}")] == pytest.approx(it.historical, rel=1e-9, abs=1e-12), key
        for col, want in zip("CDE", (it.base, it.bull, it.bear)):
            assert vals[("DRIVERS", f"{col}{r}")] == pytest.approx(want, rel=1e-9, abs=1e-12), (key, col)
        if key in YEAR_DRIVERS:
            for t in range(nf):
                c = get_column_letter(7 + t)
                got = vals[("DRIVERS", f"{c}{r}")]
                assert got == pytest.approx(d.value(key, scenario, t), rel=1e-9, abs=1e-12), (key, scenario, t)


def test_drivers_sheet_formulas_match_python(built_tcs, recalc_tcs):
    wb = openpyxl.load_workbook(built_tcs.xlsx_path)
    ws = wb["Drivers"]
    for key in ("sales_growth", "ebitda_margin", "capex_mult"):
        r = 7 + DRIVER_ORDER.index(key)
        assert all(str(ws.cell(r, c).value).startswith("=") for c in (4, 5)), key
    for key in PATH_KEYS:
        assert str(ws.cell(7 + DRIVER_ORDER.index(key), 3).value).startswith("="), key
    _check_drivers(wb, recalc_tcs, built_tcs.drivers, "base", len(built_tcs.forecast.years))


def test_bear_paths_and_revenue_match_python(built_tcs, tmp_path):
    from equity_agent.model_engine import run_forecast

    if not recalc.available():
        pytest.skip("No recalculation engine installed")
    dst = tmp_path / "bear.xlsx"
    shutil.copy(built_tcs.xlsx_path, dst)
    wb = openpyxl.load_workbook(dst)
    wb["Drivers"]["C4"] = 3
    wb.save(dst)
    vals = recalc.recalc(dst)
    f, d = built_tcs.fin, built_tcs.drivers
    nf = len(built_tcs.forecast.years)
    _check_drivers(openpyxl.load_workbook(built_tcs.xlsx_path), vals, d, "bear", nf)
    bear = run_forecast(f, d, "bear", nf)
    for t in range(nf):
        got = vals[("INCOME STATEMENT", f"{get_column_letter(2 + f.n + t)}5")]
        assert got == pytest.approx(bear.lines["sales"][t], rel=1e-9)
