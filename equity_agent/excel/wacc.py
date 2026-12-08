"""CAPM & WACC sheet."""
from __future__ import annotations

import re

from openpyxl.styles import Font

from .base import F_NUM, F_PCT, GREY, S_BS, S_DRV, S_SCH, S_WACC, YEAR_COL0, Ctx, _title, q

WACC_ROWS = {"rf": 5, "beta": 6, "erp": 7, "ke": 8, "kd_pre": 9, "tax": 10, "kd_post": 11, "e": 12, "d": 13,
             "we": 14, "wd": 15, "wacc_base": 16, "g_base": 17, "wacc_off": 18, "wacc": 19, "g_off": 20, "g": 21}


def _extract_date(text: str) -> str:
    m = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", text or "")
    if m:
        return m.group(1)
    m = re.search(r"\b(\d{1,2}[-\s][A-Za-z]{3}[a-z]*[-\s]20\d{2})\b", text or "")
    return m.group(1) if m else ""


def _rf_date(cfg: dict) -> str:
    if cfg.get("risk_free_rate_date"):
        return str(cfg["risk_free_rate_date"]).strip()
    sources = cfg.get("sources") if isinstance(cfg.get("sources"), dict) else {}
    for candidate in (sources.get("risk_free_rate", ""), cfg.get("risk_free_source", "")):
        found = _extract_date(str(candidate))
        if found:
            return found
    if cfg.get("as_of"):
        return str(cfg["as_of"]).strip()
    return _extract_date(str(cfg.get("gsec_10y_source") or ""))


def _rf_and_erp_notes(cfg: dict):
    sources = cfg.get("sources") if isinstance(cfg.get("sources"), dict) else {}
    rf_src = str(cfg.get("risk_free_source") or sources.get("risk_free_rate") or "").strip()
    gsec_src = str(cfg.get("gsec_10y_source") or "").strip()
    rf_dt = _rf_date(cfg)
    rf_parts = ["Drivers sheet"]
    if rf_src:
        rf_parts.append(rf_src)
    elif gsec_src:
        rf_parts.append(gsec_src)
    if rf_dt and rf_dt not in " ".join(rf_parts):
        rf_parts.append(f"G-sec quote date {rf_dt}")

    erp_src = str(cfg.get("equity_risk_premium_source") or sources.get("equity_risk_premium") or "").strip()
    erp_year = str(cfg.get("erp_year") or "").strip()
    if not erp_year:
        ym = re.search(r"\b((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+20\d{2}|20\d{2})\b",
                       erp_src, re.I)
        erp_year = ym.group(1) if ym else ""
    erp_parts = ["Drivers sheet"]
    if erp_src:
        erp_parts.append(erp_src)
    if erp_year and erp_year not in " ".join(erp_parts):
        erp_parts.append(f"Damodaran ERP ({erp_year})")
    return "; ".join(rf_parts), "; ".join(erp_parts), rf_dt


def write_wacc(wb, ctx: Ctx):
    ws = wb.create_sheet(S_WACC)
    pal = ctx.palette
    _title(ws, f"{ctx.fin.name} - CAPM & WACC", "Market-value weights: market cap and latest reported borrowings.", pal)
    ws["A3"] = "Rates as %; amounts in ₹ Cr"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws["D3"] = "Notes / Source"
    ws["D3"].font = Font(size=9, italic=True, color=GREY)
    ws.column_dimensions["A"].width = 40
    ws.column_dimensions["C"].width = 14
    ws.column_dimensions["D"].width = 90
    D, R, n = ctx.drv, WACC_ROWS, ctx.n_act
    rf_note, erp_note, rf_dt = _rf_and_erp_notes(ctx.cfg)
    if S_DRV in wb.sheetnames and "rf" in D and rf_dt:
        drv_ws = wb[S_DRV]
        rf_row = int(D["rf"].rsplit("$", 1)[1])
        basis_col = YEAR_COL0 + len(ctx.forecast.years)
        cur_note = str(drv_ws.cell(rf_row, basis_col).value or "").strip()
        if rf_dt not in cur_note:
            drv_ws.cell(rf_row, basis_col).value = (
                f"{cur_note}; G-sec quote date {rf_dt}" if cur_note else f"G-sec quote date {rf_dt}"
            )
    last = ctx.col(n - 1)
    bs_b = ctx.r(S_BS, "borrowings")
    v = ctx.val
    lb = ctx.fin.latest_bs or {}
    on_latest = bool(lb) and v.bridge_date == lb.get("label") and lb.get("label") != ctx.fin.period_labels[-1]
    debt_ref = (f"={q(S_SCH)}!$B${ctx.r(S_SCH, 'ev_debt')}" if on_latest else f"={q(S_BS)}!${last}${bs_b}")
    rows = [
        ("rf", "Risk-free rate", f"={D['rf']}", F_PCT, rf_note),
        ("beta", "Beta (Blume-adjusted)", f"={D['beta']}", '0.00',
         v.beta_source + (f"; raw {v.beta_raw:.2f}" if v.beta_raw is not None else "")),
        ("erp", "Equity risk premium", f"={D['erp']}", F_PCT, erp_note),
        ("ke", "Cost of equity (Ke = Rf + Beta x ERP)", "=C5+C6*C7", F_PCT, ""),
        ("kd_pre", "Pre-tax cost of debt", f"={D['interest_rate']}", F_PCT, "Interest rate driver"),
        ("tax", "Tax rate", f"={D['tax_rate']}", F_PCT, "Tax rate driver"),
        ("kd_post", "Post-tax cost of debt", "=C9*(1-C10)", F_PCT, ""),
        ("e", "Equity value (market cap, ₹ Cr)", f"={D['mcap']}", F_NUM, ""),
        ("d", "Debt (borrowings incl. leases, ₹ Cr)", debt_ref, F_NUM,
         f"{v.bridge_date or ctx.fin.period_labels[-1]} balance sheet (the equity bridge's)"),
        ("we", "Weight of equity", "=C12/(C12+C13)", F_PCT, ""),
        ("wd", "Weight of debt", "=C13/(C12+C13)", F_PCT, ""),
        ("wacc_base", "WACC, base case", "=C8*C14+C11*C15", F_PCT, ""),
        ("g_base", "Terminal growth, base case (at most WACC - minimum spread)", f"=MIN({D['g']},C16-{D['min_spread']})",
         F_PCT, "Minimum spread: Drivers input block"),
        ("wacc_off", "Scenario offset: WACC (Drivers, active scenario)", f"={D['wacc_off']}", F_PCT, ""),
        ("wacc", "WACC used (active scenario)", "=C16+C18", F_PCT, "Ke for the 12-month roll-forward is unchanged"),
        ("g_off", "Scenario offset: terminal growth (Drivers, active scenario)", f"={D['g_off']}", F_PCT, ""),
        ("g", "Terminal growth used = base + offset (a higher g stays below the risk-free rate, never below base); "
              "at most WACC used - minimum spread",
         f"=MIN(IF(C20>0,MAX(C17,MIN(C17+C20,C5-{D['g_rf_margin']})),C17+C20),C19-{D['min_spread']})", F_PCT,
         "Margin below the risk-free rate: Drivers scenario inputs"),
    ]
    for key, label, f, fmt, note in rows:
        r = R[key]
        ws.cell(r, 1, label).font = Font(bold=key in ("ke", "wacc", "g"))
        cell = ws.cell(r, 3, f)
        cell.number_format = fmt
        cell.font = Font(bold=key in ("ke", "wacc", "g"))
        ws.cell(r, 4, note).font = Font(size=9, color=GREY)
    ws.sheet_view.showGridLines = False
