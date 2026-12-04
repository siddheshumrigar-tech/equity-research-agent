"""A negative or meaningless target is never published (step 7, valuation depth).

A leg whose value per share is not positive (negative DCF equity value, P/E on negative NTM EPS, EV/EBITDA on
negative NTM EBITDA or below net debt) is left out of the blend, its weight goes to the other legs and a
METHOD_NOT_MEANINGFUL flag is raised. With no usable leg, or a target that is still not positive, the run stops with
DataValidationError (exit 4). The workbook mirrors the rule (n/a legs, target guard, NOT RATED, Checks row).

The cases are the TATATECH fixture with modified financials (no new fixture is captured).
"""
import json

import openpyxl
import pytest

import recalc
from equity_agent import pipeline
from equity_agent.errors import DataValidationError
from equity_agent.financials import build_financials
from equity_agent.valuation import blend, usable_values


def loss_making(share):
    """Operating costs up by ``share`` of revenue in every reported year and quarter."""
    def mutate(fin):
        L, q = fin.lines, fin.quarters
        for i in range(fin.n):
            d = share * L["sales"][i]
            for k in ("expenses", "opex"):
                L[k][i] += d
            for k in ("ebitda", "pbt", "net_profit", "profit_attributable", "adjusted_pat", "profit_for_pe", "cfo"):
                L[k][i] -= d
            L["tax"][i] = 0.0
        for i in range(len(q["sales"])):
            d = share * q["sales"][i]
            q["expenses"][i] += d
            for k in ("ebitda", "pbt", "net_profit"):
                q[k][i] -= d
        for k in ("ebitda", "net_profit", "profit_for_pe"):
            fin.ttm[k] -= share * fin.ttm["sales"]
        return fin
    return mutate


def indebted(multiple):
    """Borrowings up by ``multiple`` x market cap on the annual and the latest balance sheet."""
    def mutate(fin):
        add = multiple * fin.market_cap
        fin.lines["borrowings"][-1] += add
        fin.lines["lt_borrowings"][-1] += add
        fin.latest_bs["borrowings"] += add
        return fin
    return mutate


def minority_heavy(multiple, no_earnings=False):
    """Minority interest up by ``multiple`` x market cap on the latest balance sheet (the equity bridge): the DCF and
    the EV/EBITDA equity values turn negative, the P/E value does not. ``no_earnings``: earnings for the P/E are not
    positive in any year either, so no leg is usable. (Both are consistent in the workbook, which recomputes the
    statements from the reported rows.)"""
    def mutate(fin):
        fin.latest_bs["minority_interest"] += multiple * fin.market_cap
        if no_earnings:
            fin.lines["profit_for_pe"] = [-1.0] * fin.n
            fin.ttm["profit_for_pe"] = -1.0
        return fin
    return mutate


def _analyse(monkeypatch, fixtures_dir, mutate, guard=True):
    monkeypatch.setattr(pipeline, "build_financials", lambda raw: mutate(build_financials(raw)))
    if not guard:  # build the outputs of a company without a value, to check the workbook's own guard
        import equity_agent.valuation as valuation

        monkeypatch.setattr(valuation, "not_meaningful_message", lambda fin, val: None)
    return pipeline.analyse("TATATECH", cache_dir=fixtures_dir, offline=True)


def test_usable_values_and_blend():
    w = {"dcf": 0.5, "pe": 0.25, "ev_ebitda": 0.25}
    assert usable_values({"dcf": -5.0, "pe": 0.0, "ev_ebitda": 10.0}) == {"dcf": None, "pe": None, "ev_ebitda": 10.0}
    assert blend(usable_values({"dcf": -100.0, "pe": 80.0, "ev_ebitda": 40.0}), w) == (60.0, {"pe": 0.5, "ev_ebitda": 0.5})
    assert blend(usable_values({"dcf": -100.0, "pe": None, "ev_ebitda": -1.0}), w) == (0.0, {})


def test_fixture_has_no_excluded_leg(res_tata, res_tcs):
    for res in (res_tata, res_tcs):
        assert res.valuation.excluded_methods == {}
        assert "METHOD_NOT_MEANINGFUL" not in [f.code for f in res.flags]


def test_negative_dcf_is_left_out_and_flagged_high(monkeypatch, fixtures_dir):
    res = _analyse(monkeypatch, fixtures_dir, loss_making(0.10))
    v = res.valuation
    assert v.dcf_value_12m < 0 and list(v.excluded_methods) == ["dcf"]
    assert v.method_values["dcf"] is None
    assert v.weights == {"pe": 0.5, "ev_ebitda": 0.5}
    assert v.target_price == pytest.approx(0.5 * v.pe_value + 0.5 * v.ev_ebitda_value)
    assert v.target_price > 0
    fl = [f for f in res.flags if f.code == "METHOD_NOT_MEANINGFUL"]
    assert [f.severity for f in fl] == ["high"] and "DCF" in fl[0].message
    assert any("left out of the target" in w for w in res.warnings)
    # the WACC x g target grid keeps the weights used: the DCF has none, so every cell is the target
    assert all(x == pytest.approx(v.target_price) for row in v.target_grid_wacc_g for x in row if x is not None)


def test_negative_eps_leaves_the_pe_out_medium(monkeypatch, fixtures_dir):
    res = _analyse(monkeypatch, fixtures_dir, indebted(1.0))
    v = res.valuation
    assert v.ntm_eps < 0 and v.pe_value is None and list(v.excluded_methods) == ["pe"]
    assert v.weights == pytest.approx({"dcf": 2 / 3, "ev_ebitda": 1 / 3})
    assert v.target_price > 0
    fl = [f for f in res.flags if f.code == "METHOD_NOT_MEANINGFUL"]
    assert [f.severity for f in fl] == ["medium"]
    for sv in v.scenarios.values():  # a scenario without a usable leg has no equity value: 0, never negative
        assert sv.target >= 0


def test_ev_ebitda_below_net_debt_is_left_out(monkeypatch, fixtures_dir):
    res = _analyse(monkeypatch, fixtures_dir, indebted(2.0))
    v = res.valuation
    assert v.ntm_ebitda > 0 and v.ev_ebitda_value is None
    assert "below net debt" in v.excluded_methods["ev_ebitda"]
    assert v.weights == {"dcf": 1.0}


@pytest.mark.parametrize("share", [0.2, 0.4])
def test_no_usable_leg_stops_the_run(monkeypatch, fixtures_dir, share):
    with pytest.raises(DataValidationError) as exc:
        _analyse(monkeypatch, fixtures_dir, loss_making(share))
    assert exc.value.exit_code == 4
    assert "cannot be valued by these methods" in str(exc.value)
    assert "No target or rating is given" in str(exc.value)


def test_cli_exit_code_4_and_error_summary(monkeypatch, fixtures_dir, tmp_path):
    from equity_agent import cli

    monkeypatch.setattr(pipeline, "build_financials", lambda raw: loss_making(0.3)(build_financials(raw)))
    code = cli.main(["--ticker", "TATATECH", "--offline", "--cache-dir", str(fixtures_dir), "--output-dir", str(tmp_path)])
    assert code == 4
    data = json.loads((tmp_path / "TATATECH_summary.json").read_text(encoding="utf-8"))
    assert data["status"] == "error" and data["exit_code"] == 4 and data["error_type"] == "DataValidationError"
    assert "cannot be valued" in data["message"]
    assert not (tmp_path / "TATATECH_Equity_Research_Report.pdf").exists()


def _labels(ws):
    return {ws.cell(r, 1).value: r for r in range(1, ws.max_row + 1) if isinstance(ws.cell(r, 1).value, str)}


def _workbook(res, tmp_path):
    if not recalc.available():
        pytest.skip("No recalculation engine (LibreOffice or the 'formulas' package) installed")
    built = pipeline.write_outputs(res, tmp_path, make_pdf=False)
    wb = openpyxl.load_workbook(built.xlsx_path)
    return recalc.recalc(built.xlsx_path), _labels(wb["Valuation Summary"]), _labels(wb["Checks"])


def test_excel_leaves_the_leg_out_like_python(monkeypatch, fixtures_dir, tmp_path):
    res = _analyse(monkeypatch, fixtures_dir, minority_heavy(3.0))
    v = res.valuation
    assert sorted(v.excluded_methods) == ["dcf", "ev_ebitda"] and v.weights == {"pe": 1.0}
    assert v.target_price == pytest.approx(v.pe_value)
    vals, vs, chk = _workbook(res, tmp_path)
    cell = lambda col, lab: vals[("VALUATION SUMMARY", f"{col}{vs[lab]}")]
    dcf_row = "DCF, rolled forward 12 months"
    assert cell("B", dcf_row) == "n/a" and cell("D", dcf_row) == 0
    assert cell("B", "EV/EBITDA vs peers") == "n/a" and cell("D", "EV/EBITDA vs peers") == 0
    assert cell("D", "P/E vs own history") == pytest.approx(1.0)
    assert cell("C", "TARGET PRICE, 12 months (₹)") == pytest.approx(v.target_price, abs=0.01)
    assert cell("C", "Rating") == v.rating
    guard = [k for k in vs if k.startswith("Target guard")][0]
    assert cell("C", guard) == 0
    row = [k for k in chk if k.startswith("Target price is positive")][0]
    assert vals[("CHECKS", f"D{chk[row]}")] == "OK"
    # live WACC x g target grid: the DCF weight used is 0, so every cell is the target
    r0 = vs["Target: WACC (rows) \\ terminal growth (columns)"]
    for i in range(5):
        for j in range(5):
            assert vals[("VALUATION SUMMARY", f"{'BCDEF'[j]}{r0 + 1 + i}")] == pytest.approx(v.target_price, abs=0.01)


def test_excel_guard_not_rated_when_nothing_is_usable(monkeypatch, fixtures_dir, tmp_path):
    res = _analyse(monkeypatch, fixtures_dir, minority_heavy(3.0, no_earnings=True), guard=False)
    assert res.valuation.target_price <= 0 and res.valuation.weights == {}
    vals, vs, chk = _workbook(res, tmp_path)
    cell = lambda lab: vals[("VALUATION SUMMARY", f"C{vs[lab]}")]
    guard = [k for k in vs if k.startswith("Target guard")][0]
    assert cell(guard) == 1
    assert cell("Rating") == "NOT RATED"
    assert cell("TARGET PRICE, 12 months (₹)") == pytest.approx(0, abs=0.005)
    row = [k for k in chk if k.startswith("Target price is positive")][0]
    assert vals[("CHECKS", f"D{chk[row]}")] == "FAIL"
    assert str(vals[("CHECKS", f"D{chk['MODEL CHECKS']}")]).startswith("FAIL")
