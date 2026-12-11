"""The lender Excel workbook: every forecast and valuation number is a live formula that recalculates to the Python
engine's value (parity), the scenario switch re-runs forecast and valuation, and the run writes the workbook.

Each workbook is built and recalculated once per session (``lender_workbook_utils``); a recalculation with the
``formulas`` package takes about 3 seconds per lender workbook.
"""
import copy
import json

import openpyxl
import pytest
from openpyxl.utils import get_column_letter

from equity_agent.excel.bank_base import LENDER_SHEETS, S_BB, S_CAP, S_COE, S_RI
from equity_agent.excel.bank_dashboard import dash_npa_indices, dash_perf_indices
from equity_agent.excel.base import S_BS, S_CALC, S_CHK, S_COVER, S_DASH, S_DRV, S_IS, S_PEERS, S_Q, S_SCEN, S_VAL
from lender_utils import LENDERS, lender_result
from lender_workbook_utils import (SCEN_INDEX, _tmp, case_result, case_values, case_workbook, compare, expected_cells,
                                   scenario_valuation)

CASES = LENDERS + ("LIC_BUILD", "HDFC_GROUP_BUILD")


def _parity(case, scenario):
    res = case_result(case)
    _, cmap = case_workbook(case)
    cells = expected_cells(res, cmap, scenario)
    bad, n, worst = compare(case_values(case, scenario), cells)
    assert not bad, f"{case} {scenario}: {len(bad)} of {n} cells differ, e.g. {bad[:5]}"
    return n, worst


# ---- parity: every forecast line, driver, valuation leg, target and rating --- #
@pytest.mark.parametrize("sym", LENDERS)
def test_workbook_recalculates_to_the_python_engine(sym):
    n, worst = _parity(sym, "base")
    assert n >= 600 and worst < 1e-9
    res = lender_result(sym)
    vals, (_, cmap) = case_values(sym), case_workbook(sym)
    V = cmap["rows"][S_VAL]
    # the headline, at the tolerance of the snapshot (tests/fixtures/lenders_snapshot.json is in rupees and paise)
    assert vals[("VALUATION SUMMARY", f"C{V['target']}")] == pytest.approx(res.valuation.target_price, abs=0.005)
    assert vals[("VALUATION SUMMARY", f"C{V['rating']}")] == res.valuation.rating
    assert vals[("VALUATION SUMMARY", f"B{V['m_ri']}")] == pytest.approx(res.valuation.ri_value_12m, abs=0.005)
    assert vals[("VALUATION SUMMARY", f"C{V['pb_value']}")] == pytest.approx(res.valuation.pb_value, abs=0.005)
    assert vals[("VALUATION SUMMARY", f"C{V['pe_value']}")] == pytest.approx(res.valuation.pe_value, abs=0.005)


@pytest.mark.parametrize("sym", LENDERS)
def test_workbook_matches_the_snapshot_fixture(sym):
    """The recalculated workbook against ``tests/fixtures/lenders_snapshot.json`` (not through the engine)."""
    from lender_utils import ROOT

    want = json.loads((ROOT / "tests" / "fixtures" / "lenders_snapshot.json").read_text(encoding="utf-8"))[sym]
    vals, (_, cmap) = case_values(sym), case_workbook(sym)
    V, S, I = cmap["rows"][S_VAL], cmap["rows"][S_SCEN], cmap["rows"][S_IS]
    vs = lambda key, col="C": vals[("VALUATION SUMMARY", f"{col}{V[key]}")]
    assert vs("target") == pytest.approx(want["target_price"], abs=0.011)
    assert vs("m_ri", "B") == pytest.approx(want["residual_income_value_12m"], abs=0.011)
    assert vs("pb_value") == pytest.approx(want["pb_value"], abs=0.011)
    assert vs("pe_value") == pytest.approx(want["pe_value"], abs=0.011)
    assert vs("upside") == pytest.approx(want["upside"], abs=2e-4) and vs("rating") == want["rating"]
    assert vals[("COST OF EQUITY", f"C{cmap['rows'][S_COE]['ke']}")] == pytest.approx(want["cost_of_equity"], abs=2e-6)
    stored = [vals[("SCENARIOS", f"{c}{S['target']}")] for c in "DCB"]  # bear, base, bull
    assert stored == pytest.approx(want["bear_base_bull"], abs=0.011)
    n = lender_result(sym).fin.n
    eps = [vals[("INCOME STATEMENT", f"{get_column_letter(2 + n + t)}{I['eps']}")] for t in range(2)]
    assert eps == pytest.approx(want["eps_fy1_fy2"], abs=0.011)
    roe = vals[("CAPITAL & RETURNS", f"{get_column_letter(2 + n + 4)}{cmap['rows'][S_CAP]['roe']}")]
    assert roe == pytest.approx(want["roe_fy5"], abs=2e-4)


@pytest.mark.parametrize("case", CASES)
def test_no_error_values_and_checks_pass(case):
    vals, (_, cmap) = case_values(case), case_workbook(case)
    errors = [(k, v) for k, v in vals.items() if isinstance(v, str) and v.startswith("#")]
    # the pure-Python engine has no HYPERLINK (Cover contents); LibreOffice and Excel evaluate it
    assert all(sheet == "COVER PAGE" and str(v) == "#NAME?" for (sheet, _), v in errors), errors[:5]
    C = cmap["rows"][S_CHK]
    assert vals[("CHECKS", f"D{C['master']}")] == "OK"
    for key in ("bal", "bal_rep", "weights", "target_pos", "order", "snapshot", "leverage", "ke_g", "a_growth"):
        assert vals[("CHECKS", f"D{C[key]}")] == "OK", key
    assert vals[("CHECKS", f"B{C['bal']}")] == pytest.approx(0, abs=1e-6)  # balance sheet balances every year
    assert vals[("CHECKS", f"B{C['weights']}")] == pytest.approx(1.0)
    S = cmap["rows"][S_SCEN]
    assert vals[("SCENARIOS", f"C{S['status']}")] == "OK" and vals[("SCENARIOS", f"C{S['sens_status']}")] == "OK"
    # the Cover links to the model
    cover = {vals.get(("COVER PAGE", f"B{r}")): vals.get(("COVER PAGE", f"C{r}")) for r in range(6, 40)}
    v = case_result(case).valuation
    assert cover["12-month target price (₹)"] == pytest.approx(v.target_price, abs=0.005)
    assert cover["Rating"] == v.rating and cover["Model checks (Checks sheet)"] == "OK"
    assert cover["Current price (₹)"] == pytest.approx(v.price) and cover["Scenario (Drivers!C4)"] == "Base"
    assert cover["Upside / (downside)"] == pytest.approx(v.upside, abs=1e-9)


# ---- the scenario switch re-runs forecast and valuation ---------------------- #
@pytest.mark.parametrize("sym", ["AUBANK", "LICHSGFIN"])
@pytest.mark.parametrize("scenario", ["bull", "bear"])
def test_scenario_switch_matches_the_python_scenario(sym, scenario):
    n, worst = _parity(sym, scenario)
    assert n >= 600 and worst < 1e-9
    res = lender_result(sym)
    _, cmap = case_workbook(sym)
    base, vals = case_values(sym), case_values(sym, scenario)
    R = cmap["rows"]
    sv, sb = res.valuation.scenarios[scenario], res.valuation.scenarios["base"]
    tgt = ("VALUATION SUMMARY", f"C{R[S_VAL]['target']}")
    assert vals[tgt] == pytest.approx(sv.target, abs=0.005) and base[tgt] == pytest.approx(sb.target, abs=0.005)
    assert (vals[tgt] > base[tgt]) == (scenario == "bull") and abs(vals[tgt] - base[tgt]) > 1
    assert vals[("DRIVERS", "D4")] == scenario.title()
    last = get_column_letter(2 + res.fin.n + 4)
    for sheet, key, line in ((S_IS, "profit_attributable", "profit_attributable"), (S_BS, "total_assets", "total_assets"),
                             (S_BS, "total_equity", "total_equity"), (S_CAP, "roe", "roe")):
        cell = (sheet.upper(), f"{last}{R[sheet][key]}")
        want = res.scenario_forecasts[scenario].lines[line][-1]
        assert vals[cell] == pytest.approx(want, rel=1e-9) and vals[cell] != pytest.approx(base[cell], rel=1e-6)
    assert vals[("COST OF EQUITY", f"C{R[S_COE]['ke']}")] == pytest.approx(sv.ke, abs=1e-12)
    assert vals[("COST OF EQUITY", f"C{R[S_COE]['ke']}")] == pytest.approx(
        res.valuation.ke_base + (-0.01 if scenario == "bull" else 0.01), abs=1e-12)
    assert vals[("VALUATION SUMMARY", f"C{R[S_VAL]['rating']}")] == scenario_valuation(res, scenario).rating
    # the live scenario still equals its stored value; the sensitivity snapshot belongs to the build scenario
    S = R[S_SCEN]
    assert vals[("SCENARIOS", f"C{S['check']}")] == pytest.approx(0, abs=0.01)
    assert vals[("SCENARIOS", f"C{S['status']}")] == "OK"
    assert vals[("SCENARIOS", f"C{S['sens_status']}")] == "STALE: rebuild the model"
    assert vals[("CHECKS", f"D{R[S_CHK]['snapshot']}")] == "OK" and vals[("CHECKS", f"D{R[S_CHK]['order']}")] == "OK"


def test_leverage_check_follows_the_active_scenario():
    """AU Small Finance Bank: growth outruns retained profit in the bear case, so leverage leaves the bound and
    MODEL CHECKS says so (the Python flag FORECAST_LEVERAGE looks at the base case only)."""
    from equity_agent.bank.checks import leverage_bound

    res = lender_result("AUBANK")
    _, cmap = case_workbook("AUBANK")
    C, K = cmap["rows"][S_CHK], cmap["rows"][S_CAP]
    bound = leverage_bound(res.fin, res.cfg)
    for scenario in ("base", "bull", "bear"):
        vals = case_values("AUBANK", scenario)
        top = max(res.scenario_forecasts[scenario].lines["leverage"])
        assert vals[("CAPITAL & RETURNS", f"B{K['lev_limit']}")] == pytest.approx(bound["bound"])
        assert vals[("CHECKS", f"B{C['leverage']}")] == pytest.approx(top)
        assert vals[("CHECKS", f"D{C['leverage']}")] == ("OK" if top <= bound["bound"] else "FAIL")
        assert vals[("CHECKS", f"D{C['master']}")] == ("OK" if top <= bound["bound"] else "FAIL: 1 check")
    assert max(res.scenario_forecasts["bear"].lines["leverage"]) > bound["bound"]
    assert "FORECAST_LEVERAGE" not in {f.code for f in res.flags}


def test_changing_an_input_makes_the_snapshot_stale(tmp_path):
    import recalc

    if not recalc.available():
        pytest.skip("No recalculation engine installed")
    path, cmap = case_workbook("SBIN")
    wb = openpyxl.load_workbook(path)
    ws = wb[S_DRV]
    r = int(cmap["drv"]["rf"].rsplit("$", 1)[1])
    assert ws.cell(r, 1).value == "Risk-free rate (INR)"
    ws.cell(r, 3).value = ws.cell(r, 3).value + 0.01
    out = tmp_path / "rf.xlsx"
    wb.save(out)
    vals = recalc.recalc(out)
    R = cmap["rows"]
    res = lender_result("SBIN")
    assert vals[("COST OF EQUITY", f"C{R[S_COE]['ke']}")] == pytest.approx(res.valuation.ke + 0.01)
    assert vals[("VALUATION SUMMARY", f"C{R[S_VAL]['target']}")] < res.valuation.target_price - 1
    assert vals[("SCENARIOS", f"C{R[S_SCEN]['status']}")] == "STALE: rebuild the model"
    assert vals[("CHECKS", f"D{R[S_CHK]['snapshot']}")] == "FAIL"
    assert vals[("CHECKS", f"D{R[S_CHK]['master']}")].startswith("FAIL")


# ---- bank build and sum of the parts ---------------------------------------- #
@pytest.mark.parametrize("case,scenario", [("LIC_BUILD", "base"), ("LIC_BUILD", "bull"), ("HDFC_GROUP_BUILD", "base"),
                                           ("HDFC_GROUP_BUILD", "bear")])
def test_bank_build_and_sum_of_the_parts_recalculate(case, scenario):
    n, worst = _parity(case, scenario)
    assert n >= 650 and worst < 1e-9
    res = case_result(case)
    path, cmap = case_workbook(case)
    wb = openpyxl.load_workbook(path)
    assert S_BB in wb.sheetnames and res.build is not None
    vals = case_values(case, scenario)
    C = cmap["rows"][S_CHK]
    for key in ("bb_calib", "bb_ppop", "bb_share"):
        assert vals[("CHECKS", f"D{C[key]}")] == "OK", key
    bb = cmap["rows"][S_BB]
    rec = res.build.reconciliation
    assert vals[("BANK BUILD", f"B{bb['calibration']}")] == pytest.approx(rec["nim_calibration"])
    assert vals[("BANK BUILD", f"B{bb['ppop_gap']}")] == pytest.approx(rec["ppop_gap"], abs=1e-9)
    if res.group is not None:
        V = cmap["rows"][S_VAL]
        v = scenario_valuation(res, scenario)
        assert v.subsidiaries_value > 0 and v.target_method == "sotp"
        assert vals[("VALUATION SUMMARY", f"C{V['target']}")] == pytest.approx(v.core_value + v.subsidiaries_value)
        assert vals[("DRIVERS", cmap["drv"]["g"].split("!")[1].replace("$", ""))] == pytest.approx(0.045)
        ai = wb["Analyst Inputs"]
        items = [ai.cell(r, 1).value for r in range(5, ai.max_row + 1) if ai.cell(r, 1).value]
        assert any(str(x).startswith("Bank group:") for x in items) and any(str(x).startswith("Bank build:") for x in items)


# ---- real sourced sum of the parts (review M3): SBIN in base, bull and bear --- #
@pytest.mark.parametrize("scenario", ["base", "bull", "bear"])
def test_real_sbin_sum_of_the_parts_recalculates_in_every_scenario(scenario):
    """Drivers!C4 = 1 / 2 / 3: the workbook of the real SBI group recalculates to the Python scenario, including
    the 12-month subsidiary roll-forward (L1), the current-denominator factors (L2) and the capped dividend removal
    (L3)."""
    n, worst = _parity("SBIN_REAL_SOTP", scenario)
    assert n >= 650 and worst < 1e-9
    res = case_result("SBIN_REAL_SOTP")
    _, cmap = case_workbook("SBIN_REAL_SOTP")
    vals = case_values("SBIN_REAL_SOTP", scenario)
    V, S = cmap["rows"][S_VAL], cmap["rows"][S_SCEN]
    v = scenario_valuation(res, scenario)
    assert vals[("VALUATION SUMMARY", f"C{V['target']}")] == pytest.approx(v.target_price, abs=0.01)
    assert vals[("VALUATION SUMMARY", f"C{V['grp_ps']}")] == pytest.approx(v.subsidiaries_value, abs=0.01)
    assert vals[("VALUATION SUMMARY", f"C{V['grp_ps_today']}")] == pytest.approx(
        v.group["subsidiaries_value_per_share_today"], abs=0.01)
    for col, s in (("B", "bull"), ("C", "base"), ("D", "bear")):
        assert vals[("SCENARIOS", f"{col}{S['target']}")] == pytest.approx(res.valuation.scenarios[s].target, abs=0.01)
    assert vals[("SCENARIOS", f"E{S['target']}")] == pytest.approx(res.valuation.scenarios[scenario].target, abs=0.01)
    assert vals[("CHECKS", f"D{cmap['rows'][S_CHK]['master']}")] == "OK"


# ---- structure --------------------------------------------------------------- #
@pytest.mark.parametrize("case", ["HDFCBANK", "LICHSGFIN", "HDFC_GROUP_BUILD"])
def test_sheets_and_what_is_a_formula(case):
    res = case_result(case)
    path, cmap = case_workbook(case)
    wb = openpyxl.load_workbook(path)
    want = [s for s in LENDER_SHEETS if s != S_BB or res.build is not None]
    assert wb.sheetnames == want and wb.sheetnames[0] == S_COVER and wb.sheetnames[1] == S_DASH
    assert "DCF Valuation" not in wb.sheetnames
    R, n, nf = cmap["rows"], res.fin.n, len(res.forecast.years)
    is_formula = lambda c: isinstance(c.value, str) and c.value.startswith("=")
    blue = lambda c: c.font.color is not None and (c.font.color.rgb or "")[-6:] == "0000FF"
    forecast_rows = {S_IS: ("nii", "other_income_normal", "operating_cost", "pbt", "tax", "net_profit", "minority_share",
                            "profit_attributable", "eps", "dividend_payout", "dividends", "dps"),
                     S_BS: ("total_equity", "deposits", "borrowings", "funding", "other_liabilities", "total_liabilities",
                            "fixed_assets", "investments", "other_assets", "total_assets", "avg_assets", "balance_check"),
                     S_CAP: ("asset_growth", "nii_ratio", "other_income_ratio", "expense_ratio", "roe", "roe_opening",
                             "roa", "leverage", "bvps", "eps", "dps")}
    for sheet, keys in forecast_rows.items():
        for key in keys:
            for t in range(nf):
                c = wb[sheet].cell(R[sheet][key], 2 + n + t)
                assert is_formula(c), (sheet, key, c.coordinate, c.value)
    # reported years: Screener figures typed in, in the reported colour
    for sheet, keys in ((S_IS, ("interest_earned", "interest_expended", "expenses", "pbt", "net_profit")),
                        (S_BS, ("equity_capital", "reserves", "borrowings", "total_assets", "investments"))):
        for key in keys:
            for i in range(n):
                c = wb[sheet].cell(R[sheet][key], 2 + i)
                assert isinstance(c.value, (int, float)) and blue(c), (sheet, key, c.coordinate)
            assert wb[sheet].cell(R[sheet][key], 2 + i).value == res.fin.lines[key][i]
    # every per-year driver, every residual-income cell and the valuation legs are formulas
    for key, r in cmap["drow"].items():
        if key.startswith("sc_") or key == "excess_return_share":
            continue
        for t in range(nf):
            assert is_formula(wb[S_DRV].cell(r, 7 + t)), (key, t)
        assert wb[S_DRV].cell(r, 6).value == f"=CHOOSE($C$4,C{r},D{r},E{r})"
    ri = wb[S_RI]
    for key in ("ri", "df", "pv"):
        assert all(is_formula(ri.cell(R[S_RI][key], 2 + j)) for j in range(10)), key
    for key in ("ke", "g", "share", "tv", "equity", "v_now", "v_12m"):
        assert is_formula(ri.cell(R[S_RI][key], 2)), key
    vs = wb[S_VAL]
    for key in ("pb_base", "pb_bear", "pb_bull", "pe_base", "bvps_12m", "ntm_eps", "pb_value", "pe_value", "target",
                "upside", "etr", "rating"):
        assert is_formula(vs.cell(R[S_VAL][key], 3)), key
    # stored values: only the Scenarios snapshot (columns B-D) and the sensitivity grids, in grey
    sc = wb[S_SCEN]
    S = R[S_SCEN]
    assert isinstance(sc.cell(S["target"], 3).value, float) and is_formula(sc.cell(S["target"], 5))
    assert sc.cell(S["target"], 3).value == pytest.approx(res.valuation.scenarios["base"].target)
    v = res.valuation
    for i in range(5):
        for j in range(5):
            assert sc.cell(S["sens_ri"] + 1 + i, 2 + j).value == pytest.approx(v.sensitivity_grid[i][j])
            assert sc.cell(S["sens_target"] + 1 + i, 2 + j).value == pytest.approx(v.target_grid[i][j])
    assert sc.cell(S["sens_target"] + 3, 4).value == pytest.approx(v.target_price)  # the centre of the grid


def test_quarterly_and_peers_sheets():
    res = lender_result("HDFCBANK")
    path, cmap = case_workbook("HDFCBANK")
    wb = openpyxl.load_workbook(path)
    q, Q = wb[S_Q], cmap["rows"][S_Q]
    labels = [q.cell(3, 2 + j).value for j in range(len(res.fin.quarter_labels))]
    assert labels == res.fin.quarter_labels and labels[-1] == "Sep 2026"
    last = 1 + len(labels)
    assert q.cell(Q["gross_npa"], last).value == 1.11 and q.cell(Q["net_npa"], last).value == 0.37
    assert q.cell(Q["gross_npa"], 1).value.startswith("Gross NPA") and q.cell(Q["net_npa"], 1).value.startswith("Net NPA")
    vals = case_values("HDFCBANK")
    for key, a in res.drivers.flows.items():
        for item, want in (("ytd", a.ytd), ("prior", a.prior), ("remaining_ly", a.remaining_ly), ("fy1", a.fy1),
                           ("scale", a.scale), ("fy0_quarters", a.fy0_quarters), ("fy0_annual", a.base)):
            assert vals[("QUARTERLY", f"B{Q[f'{key}_{item}']}")] == pytest.approx(want), (key, item)
    # an NBFC whose other income is not anchored on quarters has no block for it and a whole-year offset share
    lic, (_, lmap) = lender_result("LICHSGFIN"), case_workbook("LICHSGFIN")
    assert "other_income_ratio" not in lic.drivers.flows and "other_income_ratio_fy1" not in lmap["rows"][S_Q]
    p, P = wb[S_PEERS], cmap["rows"][S_PEERS]
    syms = [p.cell(r, 1).value for r in range(5, 5 + len(res.peers.peers))]
    assert syms == [x.symbol for x in res.peers.peers]
    assert vals[("PEERS", f"C{P['count']}")] == len(res.peers.usable())
    assert vals[("PEERS", f"C{P['pb']}")] == pytest.approx(res.peers.median("pb"))
    assert vals[("PEERS", f"C{P['roe']}")] == pytest.approx(res.peers.median("roe"))


def test_checks_sheet_lists_the_flags_by_family():
    res = lender_result("BAJFINANCE")
    path, cmap = case_workbook("BAJFINANCE")
    ws = openpyxl.load_workbook(path)[S_CHK]
    C = cmap["rows"][S_CHK]
    hi = [f for f in res.flags if f.severity == "high" and f.category == "model"]
    assert len(hi) == 2 and ws.cell(C["flags"], 4).value == "2 high, 2 awaiting response"
    assert ws.cell(C["flags"], 1).value == "Model credibility flags (at build)"
    assert ws.cell(C["company_flags"], 4).value == "no high flags"
    codes = [ws.cell(r, 3).value for r in range(C["flags"] + 2, C["company_flags"] - 1) if ws.cell(r, 3).value]
    assert codes == [f.code for f in res.flags if f.category == "model" and f.severity in ("high", "medium")]
    status = {ws.cell(r, 3).value: ws.cell(r, 4).value for r in range(C["flags"] + 2, C["company_flags"])}
    assert status["RI_MULTIPLES_DIVERGENCE"] == "awaiting response" and status["LENDER_CORE_FORECAST"] == "note"
    # an answered flag (a later final render passes the narrative's flag responses)
    from equity_agent.excel.bank_workbook import build_lender_workbook

    wb2 = build_lender_workbook(res, flag_responses={"RI_MULTIPLES_DIVERGENCE": "answered in the narrative"})
    ws2, C2 = wb2[S_CHK], wb2.lender_map["rows"][S_CHK]
    assert ws2.cell(C2["flags"], 4).value == "2 high, 1 awaiting response"
    vals = case_values("BAJFINANCE")
    assert vals[("CHECKS", f"D{C['ri_mult']}")] == "above limit"  # the flag RI_MULTIPLES_DIVERGENCE, live


# ---- wiring ------------------------------------------------------------------ #
def test_write_outputs_writes_the_workbook_next_to_the_summary(tmp_path):
    from equity_agent.pipeline import write_outputs

    res = copy.copy(lender_result("SBIN"))
    write_outputs(res, tmp_path, make_pdf=False)
    xlsx = tmp_path / "SBIN_Financial_Model.xlsx"
    assert xlsx.exists() and res.xlsx_path == str(xlsx)
    s = json.loads((tmp_path / "SBIN_summary.json").read_text(encoding="utf-8"))
    assert s["files"]["excel"] == str(xlsx) and s["files"]["pdf"] is None
    wb = openpyxl.load_workbook(xlsx)
    assert wb.sheetnames[0] == S_COVER and wb.calculation.fullCalcOnLoad
    assert wb["Cover Page"]["B2"].value == res.fin.name
    assert openpyxl.load_workbook(xlsx, data_only=True)[S_DRV]["D4"].value is None  # tests switch cached values off


def test_cached_values_step_is_the_industrial_one(tmp_path, monkeypatch):
    """``write_lender_model`` ends with the cached-values step of ``write_model`` (a no-op without LibreOffice)."""
    from equity_agent import recalc as engine
    from equity_agent.excel import bank_workbook, workbook

    called = []
    monkeypatch.setattr(engine, "soffice_path", lambda: "/usr/bin/soffice")
    monkeypatch.setattr(engine, "cache_values", lambda path: called.append(str(path)))
    p = bank_workbook.write_lender_model(tmp_path / "a.xlsx", lender_result("AUBANK"), cache_values=True)
    assert called == [p]
    bank_workbook.write_lender_model(tmp_path / "b.xlsx", lender_result("AUBANK"), cache_values=False)
    assert called == [p]
    monkeypatch.setattr(engine, "soffice_path", lambda: None)
    assert workbook.store_cached_values(tmp_path / "a.xlsx", True) is False and called == [p]


def test_guidance_scoring_for_a_lender(tmp_path):
    """Only net profit and the tax rate are scored for a lender; revenue / EBITDA guidance is kept, not scored."""
    from equity_agent.bank.pipeline import lender_guidance_scoring, lender_summary_dict, write_lender_outputs
    from lender_utils import SRC, analyse_with

    fin = lender_result("SBIN").fin
    g = lambda metric, period, value, unit: {"metric": metric, "period": period, "value": value, "unit": unit,
                                             "date_given": "2025-05-01", "source": SRC}
    res = analyse_with("SBIN", {"symbol": "SBIN", "prepared_by": "test", "as_of": "2026-12-04", "guidance": [
        g("net_profit", "FY26", fin.lines["net_profit"][-1] * 0.9, "cr"),
        g("tax_rate", "FY26", fin.lines["tax_rate"][-1], "pct"),
        g("revenue_growth", "FY26", 0.10, "pct"),
        g("net_profit", "FY27", 90000.0, "cr")]}, tmp_path)
    out = lender_guidance_scoring(res)
    by = {(e["metric"], e["period"]): e for e in out["entries"]}
    assert by[("net_profit", "FY26")]["status"] == "beaten"
    assert by[("net_profit", "FY26")]["actual"] == pytest.approx(fin.lines["net_profit"][-1])
    assert by[("tax_rate", "FY26")]["status"] == "met"
    assert by[("revenue_growth", "FY26")]["status"] == "not_scored" and "lender" in by[("revenue_growth", "FY26")]["reason"]
    assert by[("net_profit", "FY27")]["status"] == "not_scored" and "not reported yet" in by[("net_profit", "FY27")]["reason"]
    assert out["track_record"] == {**out["track_record"], "entries": 4, "scored": 2, "met": 1, "beaten": 1, "not_scored": 2}
    write_lender_outputs(res, tmp_path / "out", make_pdf=False)
    s = lender_summary_dict(res)
    assert s["guidance_scoring"]["track_record"]["scored"] == 2 and len(s["guidance"]) == 4
    assert (tmp_path / "out" / "SBIN_Financial_Model.xlsx").exists()


def test_workbook_excludes_negative_leg_and_guards_non_positive_target(tmp_path):
    import recalc
    from equity_agent.bank.checks import run_bank_checks
    from equity_agent.bank.drivers import build_bank_drivers
    from equity_agent.bank.forecast import run_bank_forecast
    from equity_agent.bank.valuation import compute_bank_valuation
    from equity_agent.excel.bank_workbook import build_lender_workbook

    if not recalc.available():
        pytest.skip("No recalculation engine installed")

    # (a) One negative leg (RI <= 0) while P/B and P/E stay positive -> Excel excludes RI and matches Python parity
    base_res = lender_result("LICHSGFIN")
    fin_neg = copy.deepcopy(base_res.fin)
    # Push anchor window expense_ratio up while keeping recent quarters normal -> FY1/FY2 positive, FY5 deep loss
    for k in range(fin_neg.n - 10, fin_neg.n - 3):
        fin_neg.lines["expenses"][k] = fin_neg.lines["interest_earned"][k] * 0.90
        fin_neg.lines["operating_cost"][k] = fin_neg.lines["expenses"][k] + fin_neg.lines["depreciation"][k]
    cfg = copy.deepcopy(base_res.cfg)
    cfg["bank"]["anchors"]["regime_shift"]["enabled"] = False
    d = build_bank_drivers(fin_neg, cfg)
    fc = run_bank_forecast(fin_neg, d, "base", 5)
    val = compute_bank_valuation(fin_neg, d, fc, base_res.market, cfg, peers=base_res.peers)
    assert val.ri_value_12m < 0 and val.pb_value > 0 and val.pe_value > 0
    assert list(val.excluded_methods) == ["residual_income"]
    assert val.weights == pytest.approx({"pb": 0.25 / 0.60, "pe": 0.35 / 0.60})
    res_a = copy.copy(base_res)
    res_a.fin, res_a.drivers, res_a.forecast, res_a.valuation, res_a.cfg = fin_neg, d, fc, val, cfg
    res_a.scenario_forecasts = {s: (fc if s == "base" else run_bank_forecast(fin_neg, d, s, 5))
                                for s in ("base", "bull", "bear")}
    res_a.flags = run_bank_checks(fin_neg, d, fc, val, base_res.market, cfg, peers=base_res.peers,
                                  snapshot=base_res.snapshot, detection=base_res.detection)
    wb_a = build_lender_workbook(res_a)
    p_a = tmp_path / "one_neg_leg.xlsx"
    wb_a.save(p_a)
    vals_a = recalc.recalc(p_a)
    bad_a, _, _ = compare(vals_a, expected_cells(res_a, wb_a.lender_map, "base"))
    assert not bad_a, bad_a[:5]
    V_a, C_a = wb_a.lender_map["rows"][S_VAL], wb_a.lender_map["rows"][S_CHK]
    assert vals_a[("VALUATION SUMMARY", f"B{V_a['m_ri']}")] == "n/a"
    assert vals_a[("VALUATION SUMMARY", f"D{V_a['m_ri']}")] == 0
    assert vals_a[("VALUATION SUMMARY", f"C{V_a['target_guard']}")] == 0
    assert vals_a[("VALUATION SUMMARY", f"C{V_a['target']}")] == pytest.approx(val.target_price, abs=0.005)
    assert vals_a[("CHECKS", f"D{C_a['target_pos']}")] == "OK"

    # (b) All legs <= 0 -> Excel target is 0, target_guard = 1, Rating = NOT RATED, Checks fails
    fin_zero = copy.deepcopy(base_res.fin)
    for j in range(len(fin_zero.quarter_labels)):
        if fin_zero.quarters.get("expenses") and fin_zero.quarters["expenses"][j] is not None:
            fin_zero.quarters["expenses"][j] = fin_zero.quarters["interest_earned"][j] * 4.0
    for k in range(fin_zero.n):
        fin_zero.lines["expenses"][k] = fin_zero.lines["interest_earned"][k] * 4.0
        fin_zero.lines["operating_cost"][k] = fin_zero.lines["expenses"][k] + fin_zero.lines["depreciation"][k]
    d_z = build_bank_drivers(fin_zero, base_res.cfg)
    fc_z = run_bank_forecast(fin_zero, d_z, "base", 5)
    val_z = compute_bank_valuation(fin_zero, d_z, fc_z, base_res.market, base_res.cfg, peers=base_res.peers)
    assert val_z.target_price == 0.0 and val_z.weights == {}
    res_b = copy.copy(base_res)
    res_b.fin, res_b.drivers, res_b.forecast, res_b.valuation = fin_zero, d_z, fc_z, val_z
    res_b.scenario_forecasts = {s: (fc_z if s == "base" else run_bank_forecast(fin_zero, d_z, s, 5))
                                for s in ("base", "bull", "bear")}
    wb_b = build_lender_workbook(res_b)
    p_b = tmp_path / "all_neg_legs.xlsx"
    wb_b.save(p_b)
    vals_b = recalc.recalc(p_b)
    V_b, C_b = wb_b.lender_map["rows"][S_VAL], wb_b.lender_map["rows"][S_CHK]
    assert vals_b[("VALUATION SUMMARY", f"C{V_b['target']}")] == pytest.approx(0.0, abs=1e-6)
    assert vals_b[("VALUATION SUMMARY", f"C{V_b['target_guard']}")] == 1
    assert vals_b[("VALUATION SUMMARY", f"C{V_b['rating']}")] == "NOT RATED"
    assert vals_b[("CHECKS", f"D{C_b['target_pos']}")] == "FAIL"
    assert str(vals_b[("CHECKS", f"D{C_b['master']}")]).startswith("FAIL")


@pytest.mark.parametrize("sym", LENDERS)
def test_dashboard_formulas_charts_and_parity(sym):
    """Every KPI, historical/forecast performance cell and quarterly NPA cell on Dashboard_Calc is a live formula
    recalculating to the Python engine across all five lender fixtures."""
    res = lender_result(sym)
    path, cmap = case_workbook(sym)
    wb = openpyxl.load_workbook(path)
    ws = wb[S_CALC]
    D_ = cmap["rows"][S_CALC]
    is_formula = lambda c: isinstance(c.value, str) and c.value.startswith("=")
    assert len(wb[S_DASH]._charts) == 8
    # Every KPI cell is a live formula
    for key in ("kpi_price", "kpi_target", "kpi_ri", "kpi_pb", "kpi_pe", "kpi_etr", "kpi_rating",
                "kpi_scenario", "kpi_ke", "kpi_cur_pb", "kpi_tgt_pb", "kpi_checks"):
        assert is_formula(ws.cell(D_[key], 3)), (sym, key, ws.cell(D_[key], 3).value)
    # Every cell in the 10-column performance table (5 reported + 5 forecast) is a live formula
    perf_idx = dash_perf_indices(res.fin.n, len(res.forecast.years))
    assert len(perf_idx) == 10
    for key in ("perf_nii_aa", "perf_cost_aa", "perf_roa", "perf_roe", "perf_pb",
                "perf_assets", "perf_nii", "perf_profit", "perf_bvps"):
        for j in range(len(perf_idx)):
            assert is_formula(ws.cell(D_[key], 2 + j)), (sym, key, j, ws.cell(D_[key], 2 + j).value)
    # Every quarterly Gross / Net NPA cell is a live formula linked to Quarterly
    q_show = dash_npa_indices(res.fin)
    assert len(q_show) == 8
    for key in ("gross_npa", "net_npa"):
        for j in range(len(q_show)):
            c = ws.cell(D_[key], 2 + j)
            assert is_formula(c) and "Quarterly" in c.value, (sym, key, j, c.value)
    # Recalculated values match Python engine
    vals = case_values(sym)
    assert vals[("DASHBOARD_CALC", f"C{D_['kpi_target']}")] == pytest.approx(res.valuation.target_price, abs=0.005)
    assert vals[("DASHBOARD_CALC", f"C{D_['kpi_rating']}")] == res.valuation.rating
    assert vals[("DASHBOARD_CALC", f"C{D_['kpi_scenario']}")] == "Base"
    assert vals[("DASHBOARD_CALC", f"C{D_['kpi_checks']}")] == "OK"
    # Cover Page table of contents lists Dashboard right after Cover Page
    cover = wb[S_COVER]
    cover_formulas = " ".join(str(c.value) for row in cover.iter_rows() for c in row if c.value)
    assert "Dashboard" in cover_formulas


def test_dashboard_graceful_when_npa_not_reported():
    from equity_agent.excel.bank_workbook import build_lender_workbook

    base = lender_result("BAJFINANCE")
    res = copy.copy(base)
    res.fin = copy.deepcopy(base.fin)
    res.fin.quarters.pop("gross_npa", None)
    res.fin.quarters.pop("net_npa", None)
    res.fin.npa_view = ""
    wb = build_lender_workbook(res)
    ws = wb[S_CALC]
    D_ = wb.lender_map["rows"][S_CALC]
    assert ws.cell(D_["gross_npa"], 2).value == "not reported on Screener"
    assert ws.cell(D_["net_npa"], 2).value == "not reported on Screener"
    assert len(wb[S_DASH]._charts) == 8


def test_fixture_cases_are_the_snapshot_cases():
    assert set(SCEN_INDEX) == {"base", "bull", "bear"} and _tmp().exists()
