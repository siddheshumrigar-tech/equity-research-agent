"""CAPM & WACC sheet."""
from __future__ import annotations

from openpyxl.styles import Font

from .base import F_NUM, F_PCT, GREY, S_BS, S_SCH, S_WACC, Ctx, _title, q

WACC_ROWS = {"rf": 5, "beta": 6, "erp": 7, "ke": 8, "kd_pre": 9, "tax": 10, "kd_post": 11, "e": 12, "d": 13,
             "we": 14, "wd": 15, "wacc_base": 16, "g_base": 17, "wacc_off": 18, "wacc": 19, "g_off": 20, "g": 21}


def write_wacc(wb, ctx: Ctx):
    ws = wb.create_sheet(S_WACC)
    pal = ctx.palette
    _title(ws, f"{ctx.fin.name} - CAPM & WACC", "Market-value weights: market cap and latest reported borrowings.", pal)
    ws["A3"] = "Rates as %; amounts in ₹ Cr"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws.column_dimensions["A"].width = 40
    ws.column_dimensions["C"].width = 14
    ws.column_dimensions["D"].width = 90
    D, R, n = ctx.drv, WACC_ROWS, ctx.n_act
    last = ctx.col(n - 1)
    bs_b = ctx.r(S_BS, "borrowings")
    v = ctx.val
    lb = ctx.fin.latest_bs or {}
    on_latest = bool(lb) and v.bridge_date == lb.get("label") and lb.get("label") != ctx.fin.period_labels[-1]
    debt_ref = (f"={q(S_SCH)}!$B${ctx.r(S_SCH, 'ev_debt')}" if on_latest else f"={q(S_BS)}!${last}${bs_b}")
    rows = [
        ("rf", "Risk-free rate", f"={D['rf']}", F_PCT, "Drivers sheet"),
        ("beta", "Beta (Blume-adjusted)", f"={D['beta']}", '0.00',
         v.beta_source + (f"; raw {v.beta_raw:.2f}" if v.beta_raw is not None else "")),
        ("erp", "Equity risk premium", f"={D['erp']}", F_PCT, "Drivers sheet"),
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
