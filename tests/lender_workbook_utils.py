"""Parity helper for the lender workbook: the cells of a recalculated workbook next to the Python engine's value.

``expected_cells(res, cmap, scenario)`` lists (sheet, cell, Python value, description) for every forecast line,
driver, residual-income row, multiple band, valuation leg, the target and the rating of one scenario; the tests
recalculate the workbook (``tests/recalc.py``) and compare each cell.
"""
from openpyxl.utils import get_column_letter

from equity_agent.bank.drivers import history_ratios
from equity_agent.bank.valuation import compute_bank_valuation
from equity_agent.excel.bank_base import S_BB, S_CAP, S_COE, S_RI
from equity_agent.excel.bank_dashboard import dash_npa_indices, dash_perf_indices
from equity_agent.excel.base import S_BS, S_DASH, S_DRV, S_IS, S_SCEN, S_VAL, YEAR_COL0

SCEN_INDEX = {"base": 1, "bull": 2, "bear": 3}
IS_LINES = {"nii": "nii", "other_income_normal": "other_income", "operating_cost": "operating_cost", "pbt": "pbt",
            "tax": "tax", "net_profit": "net_profit", "minority_share": "minority_share",
            "profit_attributable": "profit_attributable", "dividends": "dividends", "eps": "eps", "dps": "dps"}
BS_LINES = ("total_equity", "deposits", "borrowings", "funding", "other_liabilities", "total_liabilities",
            "fixed_assets", "investments", "other_assets", "total_assets", "avg_assets")
CAP_LINES = ("roe", "roe_opening", "roa", "leverage", "bvps", "eps", "dps")
BB_LINES = ("advances", "avg_advances", "operating_income", "opex", "ppop", "provisions")
ACTUAL_IS = ("nii", "other_income_normal", "operating_cost", "tax")
ACTUAL_BS = ("total_equity", "funding")


def scenario_valuation(res, scenario):
    """The full ``BankValuation`` of a scenario (``res.valuation`` holds every row of the base case only)."""
    if scenario == res.forecast.scenario:
        return res.valuation
    return compute_bank_valuation(res.fin, res.drivers, res.scenario_forecasts[scenario], res.market, res.cfg,
                                  peers=res.peers, group=res.group,
                                  terminal_growth=res.analyst.terminal_growth if res.analyst else None,
                                  compute_extras=False)


def expected_cells(res, cmap, scenario="base"):
    rows, drow = cmap["rows"], cmap["drow"]
    fin, d = res.fin, res.drivers
    fc = res.scenario_forecasts[scenario]
    v = scenario_valuation(res, scenario)
    n, nf = fin.n, len(fc.years)
    col = lambda i: get_column_letter(2 + i)
    out = []
    add = lambda sheet, cell, want, what: out.append((sheet, cell, want, what))
    F = fc.lines
    # ---- statements: forecast lines ---- #
    for t in range(nf):
        c = col(n + t)
        for key, line in IS_LINES.items():
            add(S_IS, f"{c}{rows[S_IS][key]}", F[line][t], f"forecast {line} {fc.year_labels[t]}")
        for key in BS_LINES:
            add(S_BS, f"{c}{rows[S_BS][key]}", F[key][t], f"forecast {key} {fc.year_labels[t]}")
        add(S_BS, f"{c}{rows[S_BS]['balance_check']}", 0.0, f"balance check {fc.year_labels[t]}")
        for key in CAP_LINES:
            add(S_CAP, f"{c}{rows[S_CAP][key]}", F[key][t], f"forecast {key} {fc.year_labels[t]}")
        if res.build is not None:
            for key in BB_LINES:
                add(S_BB, f"{c}{rows[S_BB][key]}", F[key][t], f"bank build {key} {fc.year_labels[t]}")
    # ---- reported years: derived rows and the history of the driver ratios ---- #
    L = fin.lines
    hist = history_ratios(fin)
    for i in range(n):
        for key in ACTUAL_IS:
            add(S_IS, f"{col(i)}{rows[S_IS][key]}", L[key][i], f"reported {key} {fin.year_labels[i]}")
        for key in ACTUAL_BS:
            add(S_BS, f"{col(i)}{rows[S_BS][key]}", L[key][i], f"reported {key} {fin.year_labels[i]}")
        for key, vals in hist.items():
            if vals[i] is not None:
                add(S_CAP, f"{col(i)}{rows[S_CAP][key]}", vals[i], f"history {key} {fin.year_labels[i]}")
    # ---- drivers ---- #
    for key in d.order:
        if key not in d.items:
            continue
        r, item = drow[key], d.items[key]
        for c, want in (("C", item.base), ("D", item.bull), ("E", item.bear), ("F", item.value(scenario))):
            add(S_DRV, f"{c}{r}", want, f"driver {key} column {c}")
        if item.historical is not None:
            add(S_DRV, f"B{r}", item.historical, f"driver {key} historical")
        if key != "excess_return_share":
            for t in range(nf):
                add(S_DRV, f"{get_column_letter(YEAR_COL0 + t)}{r}", d.value(key, scenario, t),
                    f"driver {key} {fc.year_labels[t]}")
    A, an = rows[S_DRV], d.bank_anchors
    add(S_DRV, f"C{A['a_g_med']}", an.median["asset_growth"], "anchor: median asset growth")
    add(S_DRV, f"C{A['a_g_rec']}", an.recent["asset_growth"], "anchor: 3-year asset growth")
    add(S_DRV, f"C{A['a_g_start']}", d.paths["asset_growth"].start, "FY1 asset growth")
    for key in ("nii_ratio", "other_income_ratio", "expense_ratio"):
        add(S_DRV, f"C{A[f'a_{key}_med']}", an.median[key], f"anchor: median {key}")
        add(S_DRV, f"C{A[f'a_{key}_rec']}", an.recent[key], f"anchor: 3-year {key}")
        add(S_DRV, f"C{A[f'a_{key}_start']}", d.paths[key].start, f"FY1 {key}")
        add(S_DRV, f"C{A[f'a_{key}_scale']}", d.paths[key].scale, f"FY1 offset share {key}")
    add(S_DRV, f"C{A['a_expense_ratio_p25']}", an.p25["expense_ratio"], "anchor: 25th percentile expense ratio")
    add(S_DRV, f"C{A['a_expense_ratio_p75']}", an.p75["expense_ratio"], "anchor: 75th percentile expense ratio")
    add(S_DRV, cmap["drv"]["shares"].split("!")[1].replace("$", ""), fin.shares_cr, "shares")
    add(S_DRV, cmap["drv"]["mcap"].split("!")[1].replace("$", ""), fin.market_cap, "market cap")
    add(S_DRV, cmap["drv"]["ntm_w"].split("!")[1].replace("$", ""), v.ntm_weight, "NTM weight")
    # ---- cost of equity and residual income ---- #
    coe, ri, r_ = rows[S_COE], rows[S_RI], v.ri
    add(S_COE, f"C{coe['ke_base']}", v.ke_base, "cost of equity, base")
    add(S_COE, f"C{coe['ke']}", v.ke, "cost of equity used")
    add(S_COE, f"C{coe['g']}", v.terminal_growth, "terminal growth used")
    add(S_COE, f"C{coe['roll']}", 1 + v.roll_rate, "roll-forward factor")
    N = len(r_.ri)
    for j in range(N):
        c = col(j)
        if j < nf:
            add(S_RI, f"{c}{ri['book_open']}", r_.book_open[j], f"RI opening net worth year {j + 1}")
            add(S_RI, f"{c}{ri['profit']}", r_.profit[j], f"RI profit year {j + 1}")
            add(S_RI, f"{c}{ri['capital_charge']}", r_.capital_charge[j], f"RI capital charge year {j + 1}")
        else:
            add(S_RI, f"{c}{ri['growth_fade']}", r_.growth_fade[j - nf], f"RI fade growth year {j + 1}")
            add(S_RI, f"{c}{ri['factor_fade']}", r_.factor_fade[j - nf], f"RI fade factor year {j + 1}")
        add(S_RI, f"{c}{ri['ri']}", r_.ri[j], f"residual income year {j + 1}")
        add(S_RI, f"{c}{ri['df']}", r_.dfs[j], f"discount factor year {j + 1}")
        add(S_RI, f"{c}{ri['pv']}", r_.pvs[j], f"PV of residual income year {j + 1}")
    for key, want in (("share", r_.share), ("sum_e", r_.sum_pv_explicit), ("sum_f", r_.sum_pv_fade), ("tv", r_.tv),
                      ("pv_tv", r_.pv_tv), ("book0", r_.book0), ("equity", r_.equity_value),
                      ("v_fy0", v.ri_value_fy0), ("v_now", v.ri_value), ("v_12m", v.ri_value_12m),
                      ("tv_share", r_.tv_share), ("book_share", r_.book_share)):
        add(S_RI, f"B{ri[key]}", want, f"residual income: {key}")
    if v.group is not None:
        for j in range(nf):
            add(S_RI, f"{col(j)}{ri['g_removed']}", v.group["profit_removed_cr"][j], f"SOTP profit removed year {j + 1}")
    # ---- valuation summary ---- #
    V = rows[S_VAL]
    for pfx, band, hist_, value, low, high in (("pb", v.pb_band, v.pb_history, v.pb_value, v.pb_low, v.pb_high),
                                               ("pe", v.pe_band, v.pe_history, v.pe_value, v.pe_low, v.pe_high)):
        factor = (v.group or {}).get(f"{pfx}_multiple_factor") or 1.0
        for j, (lab, x) in enumerate(hist_.items()):  # the history rows are before any sum-of-the-parts scaling
            add(S_VAL, f"{get_column_letter(2 + j)}{V[f'{pfx}_mult']}", x, f"{pfx} history {lab}")
        for key in ("median", "mean", "sd", "current", "base", "bear", "bull"):
            x = getattr(band, key)
            add(S_VAL, f"C{V[f'{pfx}_{key}']}", None if x is None else x / factor, f"{pfx} band {key}")
        for key in ("base", "bear", "bull"):
            add(S_VAL, f"C{V[f'{pfx}_{key}_used']}", getattr(band, key), f"{pfx} band {key} used")
        mult = {"base": band.base, "bull": band.bull, "bear": band.bear}[scenario]
        add(S_VAL, f"C{V[f'{pfx}_active']}", mult, f"{pfx} multiple, active")
        add(S_VAL, f"C{V[f'{pfx}_value']}", value, f"{pfx} value")
        add(S_VAL, f"C{V[f'{pfx}_low']}", low, f"{pfx} value, bear multiple")
        add(S_VAL, f"C{V[f'{pfx}_high']}", high, f"{pfx} value, bull multiple")
    add(S_VAL, f"C{V['bvps_12m']}", v.bvps_12m, "book value per share in 12 months")
    add(S_VAL, f"C{V['ntm_eps']}", v.ntm_eps, "NTM EPS")
    for key, leg in (("ri", "residual_income"), ("pb", "pb"), ("pe", "pe")):
        add(S_VAL, f"B{V[f'm_{key}']}", v.method_values[leg], f"leg value {leg}")
        add(S_VAL, f"D{V[f'm_{key}']}", v.weights.get(leg, 0.0), f"weight used {leg}")
    add(S_VAL, f"E{V['blend']}", v.core_value, "weighted legs")
    add(S_VAL, f"E{V['subs']}", v.subsidiaries_value, "subsidiaries per share")
    add(S_VAL, f"C{V['target']}", v.target_price, "TARGET")
    add(S_VAL, f"C{V['upside']}", v.upside, "upside")
    add(S_VAL, f"C{V['etr']}", v.expected_total_return, "expected total return")
    add(S_VAL, f"C{V['rating']}", v.rating, "RATING")
    pc = res.valuation.peer_check
    if pc is not None and "pc_pb" in V:
        for key, k2 in (("pc_count", "peer_count"), ("pc_pb", "peer_median_pb"), ("pc_roe", "peer_median_roe"),
                        ("pc_co_roe", "company_roe"), ("pc_implied", "roe_adjusted_peer_pb"),
                        ("pc_own", "company_pb_base"), ("pc_ratio", "ratio")):
            add(S_VAL, f"C{V[key]}", pc[k2], f"peer cross-check {k2}")
    if v.group is not None:
        g = v.group
        for key, k2 in (("grp_gross", "subsidiaries_value_gross_cr"), ("grp_value", "subsidiaries_value_after_discount_cr"),
                        ("grp_ps", "subsidiaries_value_per_share"),
                        ("grp_ps_today", "subsidiaries_value_per_share_today"), ("grp_ratio", "dividend_share_of_average_assets"),
                        ("grp_sigma", "share_of_market_value"), ("grp_pb_factor", "pb_multiple_factor"),
                        ("grp_pe_factor", "pe_multiple_factor")):
            add(S_VAL, f"C{V[key]}", g[k2], f"sum of the parts {k2}")
    # ---- scenarios: the live column and (base workbook) the stored snapshot ---- #
    S = rows[S_SCEN]
    sv = res.valuation.scenarios[scenario]
    for key in ("asset_growth", "nii_ratio", "expense_ratio", "ke", "terminal_growth", "excess_return_share",
                "ri_value", "ri_value_12m", "pb_multiple", "pb_value", "pe_multiple", "pe_value",
                "subsidiaries_value", "target", "expected_total_return", "eps_ntm", "bvps_12m", "roe_final",
                "leverage_final", "profit_final"):
        add(S_SCEN, f"E{S[key]}", getattr(sv, key), f"scenario live {key}")
        for c, s in (("B", "bull"), ("C", "base"), ("D", "bear")):
            add(S_SCEN, f"{c}{S[key]}", getattr(res.valuation.scenarios[s], key), f"scenario stored {s} {key}")
    add(S_SCEN, f"C{S['weighted']}", res.valuation.prob_weighted_value, "probability-weighted value")
    add(S_SCEN, f"C{S['check']}", 0.0, "scenario stale check")
    # ---- dashboard: every KPI, performance cell and quarterly NPA cell ---- #
    if S_DASH in rows:
        D_ = rows[S_DASH]
        pb_active = {"base": v.pb_band.base, "bull": v.pb_band.bull, "bear": v.pb_band.bear}[scenario]
        add(S_DASH, f"C{D_['kpi_price']}", v.price, "dashboard price")
        add(S_DASH, f"C{D_['kpi_target']}", v.target_price, "dashboard target")
        add(S_DASH, f"C{D_['kpi_ri']}", v.ri_value_12m, "dashboard RI 12m")
        add(S_DASH, f"C{D_['kpi_pb']}", v.pb_value, "dashboard P/B value")
        add(S_DASH, f"C{D_['kpi_pe']}", v.pe_value, "dashboard P/E value")
        if v.target_price > 0 and v.weights:
            add(S_DASH, f"C{D_['kpi_etr']}", v.expected_total_return, "dashboard ETR")
            add(S_DASH, f"C{D_['kpi_rating']}", v.rating, "dashboard rating")
        add(S_DASH, f"C{D_['kpi_scenario']}", scenario.title(), "dashboard scenario")
        add(S_DASH, f"C{D_['kpi_ke']}", v.ke, "dashboard Ke")
        add(S_DASH, f"C{D_['kpi_cur_pb']}", v.pb_current, "dashboard current P/B")
        add(S_DASH, f"C{D_['kpi_tgt_pb']}", pb_active, "dashboard target P/B")
        perf_idx = dash_perf_indices(n, nf)
        eq_h, ta_h = L["total_equity"], L["total_assets"]
        for j, i in enumerate(perf_idx):
            dc = get_column_letter(2 + j)
            if i < n:
                avg_a = (ta_h[i] + ta_h[i - 1]) / 2
                avg_e = (eq_h[i] + eq_h[i - 1]) / 2
                fy_lab = f"FY{fin.years[i] % 100:02d}"
                bvps_i = eq_h[i] / fin.shares_cr
                pb_i = v.pb_history[fy_lab] if fy_lab in v.pb_history else (fin.price / bvps_i if bvps_i > 0 else None)
                add(S_DASH, f"{dc}{D_['perf_nii_aa']}", hist["nii_ratio"][i], f"dash nii/aa {fin.year_labels[i]}")
                add(S_DASH, f"{dc}{D_['perf_cost_aa']}", hist["expense_ratio"][i], f"dash cost/aa {fin.year_labels[i]}")
                add(S_DASH, f"{dc}{D_['perf_roa']}", L["net_profit"][i] / avg_a, f"dash roa {fin.year_labels[i]}")
                add(S_DASH, f"{dc}{D_['perf_roe']}", L["profit_attributable"][i] / avg_e,
                    f"dash roe {fin.year_labels[i]}")
                add(S_DASH, f"{dc}{D_['perf_pb']}", pb_i, f"dash pb {fin.year_labels[i]}")
                add(S_DASH, f"{dc}{D_['perf_assets']}", ta_h[i], f"dash assets {fin.year_labels[i]}")
                add(S_DASH, f"{dc}{D_['perf_nii']}", L["nii"][i], f"dash nii {fin.year_labels[i]}")
                add(S_DASH, f"{dc}{D_['perf_profit']}", L["profit_attributable"][i],
                    f"dash profit {fin.year_labels[i]}")
                add(S_DASH, f"{dc}{D_['perf_bvps']}", bvps_i, f"dash bvps {fin.year_labels[i]}")
            else:
                t = i - n
                bvps_t = F["bvps"][t]
                pb_t = fin.price / bvps_t if bvps_t > 0 else None
                add(S_DASH, f"{dc}{D_['perf_nii_aa']}", F["nii"][t] / F["avg_assets"][t],
                    f"dash nii/aa {fc.year_labels[t]}")
                add(S_DASH, f"{dc}{D_['perf_cost_aa']}", F["operating_cost"][t] / F["avg_assets"][t],
                    f"dash cost/aa {fc.year_labels[t]}")
                add(S_DASH, f"{dc}{D_['perf_roa']}", F["roa"][t], f"dash roa {fc.year_labels[t]}")
                add(S_DASH, f"{dc}{D_['perf_roe']}", F["roe"][t], f"dash roe {fc.year_labels[t]}")
                add(S_DASH, f"{dc}{D_['perf_pb']}", pb_t, f"dash pb {fc.year_labels[t]}")
                add(S_DASH, f"{dc}{D_['perf_assets']}", F["total_assets"][t], f"dash assets {fc.year_labels[t]}")
                add(S_DASH, f"{dc}{D_['perf_nii']}", F["nii"][t], f"dash nii {fc.year_labels[t]}")
                add(S_DASH, f"{dc}{D_['perf_profit']}", F["profit_attributable"][t],
                    f"dash profit {fc.year_labels[t]}")
                add(S_DASH, f"{dc}{D_['perf_bvps']}", bvps_t, f"dash bvps {fc.year_labels[t]}")
        q_show = dash_npa_indices(fin)
        qd = fin.quarters or {}
        for j, q_idx in enumerate(q_show):
            dc = get_column_letter(2 + j)
            qlab = fin.quarter_labels[q_idx]
            for key in ("gross_npa", "net_npa"):
                arr = qd.get(key) or []
                want_q = arr[q_idx] if q_idx < len(arr) else None
                add(S_DASH, f"{dc}{D_[key]}", want_q, f"dash {key} {qlab}")
    return out


def compare(vals, cells):
    """(mismatches, compared, largest relative difference) of recalculated values against ``expected_cells``."""
    bad, worst = [], 0.0
    for sheet, cell, want, what in cells:
        got = vals.get((sheet.upper(), cell))
        if want is None:
            if got not in (None, "n/a"):
                bad.append((sheet, cell, what, got, want))
            continue
        if isinstance(want, str):
            if got != want:
                bad.append((sheet, cell, what, got, want))
            continue
        if not isinstance(got, (int, float)) or isinstance(got, bool):
            bad.append((sheet, cell, what, got, want))
            continue
        diff = abs(got - want)
        tol = max(1e-9 * abs(want), 1e-6)  # the tolerance of the industrial parity tests (rel 1e-9, abs 1e-6)
        if diff > tol:
            bad.append((sheet, cell, what, got, want))
        if abs(want) > 1e-9:
            worst = max(worst, diff / abs(want))
    return bad, len(cells), worst


# --------------------------------------------------------------------------- #
# shared, cached workbooks (each lender workbook is built and recalculated once per test session)
# --------------------------------------------------------------------------- #
import functools  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

_TMP = None


def _tmp() -> Path:
    global _TMP
    if _TMP is None:
        _TMP = Path(tempfile.mkdtemp(prefix="lender_wb_"))
    return _TMP


def _inputs(sym, **blocks):
    return {"symbol": sym, "prepared_by": "test", "as_of": "2026-12-04", **blocks}


@functools.lru_cache(maxsize=None)
def case_result(case):
    """A lender result by case name: a fixture symbol (automatic core), 'LIC_BUILD' (LICHSGFIN with a synthetic
    bank build), 'HDFC_GROUP_BUILD' (HDFCBANK with a synthetic sum of the parts, a bank build on the standalone
    figures and a sourced terminal growth) or 'SBIN_REAL_SOTP' (SBIN with the real sourced sum of the parts)."""
    from lender_utils import SRC, analyse_with, lender_result, standalone_fin, synthetic_build, synthetic_group

    if case == "LIC_BUILD":
        fin = lender_result("LICHSGFIN").fin
        return analyse_with("LICHSGFIN", _inputs("LICHSGFIN", bank_build=synthetic_build(
            fin, advances_share=0.95, credit_cost=0.002)), _tmp())
    if case == "HDFC_GROUP_BUILD":
        fin = standalone_fin("HDFCBANK")
        return analyse_with("HDFCBANK", _inputs(
            "HDFCBANK", bank_group=synthetic_group(), bank_build=synthetic_build(fin),
            terminal={"growth": 0.045, "rationale": "synthetic test input", "source": SRC}), _tmp())
    if case == "SBIN_REAL_SOTP":  # real sourced sum of the parts (tests/fixtures/lenders_real), review M3
        from lender_utils import analyse_real

        return analyse_real("SBIN", "SBIN_sotp_inputs.json")
    return lender_result(case)


@functools.lru_cache(maxsize=None)
def case_workbook(case):
    """(path of the saved workbook, its row / cell maps) for a case of ``case_result``."""
    from equity_agent.excel.bank_workbook import build_lender_workbook

    wb = build_lender_workbook(case_result(case))
    path = _tmp() / f"{case}_Financial_Model.xlsx"
    wb.save(path)
    return path, wb.lender_map


@functools.lru_cache(maxsize=None)
def case_values(case, scenario="base"):
    """Recalculated values of a case's workbook with the scenario switch (Drivers!C4) set to ``scenario``."""
    import openpyxl
    import pytest

    import recalc

    if not recalc.available():
        pytest.skip("No recalculation engine installed")
    path, _ = case_workbook(case)
    if scenario != "base":
        wb = openpyxl.load_workbook(path)
        wb["Drivers"]["C4"] = SCEN_INDEX[scenario]
        path = _tmp() / f"{case}_{scenario}.xlsx"
        wb.save(path)
    return recalc.recalc(path)
