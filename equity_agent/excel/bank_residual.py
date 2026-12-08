"""Lender valuation sheets: Cost of Equity (CAPM) and Residual Income (``docs/upgrade/bank-model.md`` sections 6
and 6.1; with a sum of the parts the rows of section 7)."""
from __future__ import annotations

from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from .base import (F_NUM, F_PCT, F_RS, GREY, S_BS, S_IS, S_VAL, YEAR_COL0, _fill, _label, _put, _section, _title, q)
from .bank_base import COE_ROWS, S_COE, S_RI, BankCtx

F_PCT2 = '0.00%'


# ----------------------------------------------------------------------------------------------------------- #
# Cost of Equity
# ----------------------------------------------------------------------------------------------------------- #


def write_cost_of_equity(wb, ctx: BankCtx):
    ws = wb.create_sheet(S_COE)
    D, R, v = ctx.drv, COE_ROWS, ctx.val
    _title(ws, f"{ctx.fin.name} - Cost of Equity (CAPM)",
           "Ke = risk-free rate + beta x equity risk premium, the CAPM inputs of the industrial model. A lender has no "
           "WACC: deposits and borrowings are its raw material, so equity is valued directly.", ctx.palette)
    ws["A3"] = "Rates as %; no ₹ Cr amounts on this sheet"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws.column_dimensions["A"].width = 60
    ws.column_dimensions["C"].width = 14
    ws.column_dimensions["D"].width = 90
    ms = D["min_spread"]
    rows = [
        ("rf", "Risk-free rate", f"={D['rf']}", F_PCT, "Drivers sheet"),
        ("beta", "Beta (Blume-adjusted)", f"={D['beta']}", '0.00',
         v.beta_source + (f"; raw {v.beta_raw:.2f}" if v.beta_raw is not None else "")),
        ("erp", "Equity risk premium", f"={D['erp']}", F_PCT, "Drivers sheet"),
        ("ke_base", "Cost of equity, base case (Ke = Rf + Beta x ERP)", "=C5+C6*C7", F_PCT, ""),
        ("g_in", "Terminal growth (Drivers input)", f"={D['g']}", F_PCT, ""),
        ("g_base", "Terminal growth, base case (at most Ke - minimum spread)", f"=MIN(C9,C8-{ms})", F_PCT,
         "Minimum spread: Drivers input block"),
        ("ke_off", "Scenario offset: cost of equity (Drivers, active scenario)", f"={D['ke_off']}", F_PCT, ""),
        ("ke", "Cost of equity used (active scenario)", "=C8+C11", F_PCT,
         "Discounts residual income and sets the capital charge"),
        ("g", "Terminal growth used (at most Ke used - minimum spread)", f"=MIN(C10,C12-{ms})", F_PCT,
         "Not changed by the scenario unless it would come closer to Ke than the minimum spread"),
        ("dy", "Dividend yield", f"={D['div_yield']}", F_PCT2, "Drivers sheet"),
        ("roll", "Roll-forward factor for 12 months = 1 + Ke (base) - dividend yield", "=1+C8-C14", '0.0000',
         "Not changed by the scenario"),
        ("s", f"Share of {ctx.forecast.year_labels[0]} after the valuation date", f"={D['ntm_w']}", '0.0000',
         "Drivers sheet (YEARFRAC, actual/365)"),
        ("roll_stub", f"Roll-forward factor from the {ctx.fin.year_labels[-1].rstrip('A')} year end to the valuation "
                      "date = factor ^ (1 - share)", "=C15^(1-C16)", '0.0000', ""),
    ]
    for key, label, f, fmt, text in rows:
        r = R[key]
        bold = key in ("ke_base", "ke", "g")
        _label(ws, r, 1, label).font = Font(bold=bold)
        cell = ws.cell(r, 3, f)
        cell.number_format = fmt
        cell.font = Font(bold=bold)
        ws.cell(r, 4, text).font = Font(size=9, color=GREY)
    ws.sheet_view.showGridLines = False
    ctx.refs.update({"ke": f"{q(S_COE)}!$C${R['ke']}", "g": f"{q(S_COE)}!$C${R['g']}"})


# ----------------------------------------------------------------------------------------------------------- #
# Residual Income
# ----------------------------------------------------------------------------------------------------------- #


def write_residual_income(wb, ctx: BankCtx):
    ws = wb.create_sheet(S_RI)
    pal, fin, v, n_act, D = ctx.palette, ctx.fin, ctx.val, ctx.n_act, ctx.drv
    R, coe = ctx.rows[S_RI], COE_ROWS
    n = ctx.n_fc
    n_fade = len(v.years) - n
    N = n + n_fade
    grouped = ctx.group is not None
    fy0 = fin.year_labels[-1].rstrip("A")
    _title(ws, f"{fin.name} - Residual Income Valuation",
           f"Equity value at the {fy0} year end = net worth + present value of residual income (attributable profit - "
           "cost of equity x opening net worth): explicit years, then residual income fades to a share of its last "
           "explicit level while its growth converges to terminal growth; then a Gordon terminal value.", pal)
    ws["A3"] = "₹ Cr (unless stated)"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws.column_dimensions["A"].width = 60
    col = lambda j: get_column_letter(2 + j)
    for j in range(N):
        cl = col(j)
        ws.column_dimensions[cl].width = 12.5
        h = ws[f"{cl}3"]
        h.value = f"FY{v.years[j] % 100:02d}E"
        h.font = Font(bold=True, color=pal.text_on_light if j < n else pal.text_on_dark)
        h.fill = _fill(pal.light if j < n else pal.primary)
        h2 = ws[f"{cl}4"]
        h2.value = "explicit" if j < n else "fade"
        h2.font = Font(size=8, color=GREY)
    ws["A4"] = "Stage"
    ws["A4"].font = Font(size=8, color=GREY)
    ws["A5"] = "Year"
    ws["A5"].font = Font(size=8, color=GREY)
    for j in range(N):
        _put(ws, 5, 2 + j, j + 1, '0', color=GREY)
    B = lambda key: f"$B${R[key]}"
    cell = lambda key, j: f"{col(j)}{R[key]}"
    labels = {"book_open": "Opening net worth" + (" of the bank alone (reported - subsidiaries at cost)" if grouped else ""),
              "profit": "Attributable profit" + (" of the bank alone (reported - subsidiary dividends after tax)"
                                                 if grouped else ""),
              "capital_charge": "Capital charge = cost of equity x opening net worth",
              "ri": "Residual income (fade: previous x (1 + growth) x factor / previous factor)",
              "growth_fade": "Fade: growth of residual income (year-5 asset growth -> terminal growth)",
              "factor_fade": "Fade: share of the last explicit residual income kept (1 -> the share below)",
              "df": "Discount factor = 1 / (1 + cost of equity) ^ year", "pv": "Present value of residual income"}
    for key, lab in labels.items():
        _label(ws, R[key], 1, lab).font = Font(bold=key in ("ri", "pv"))
    for j in range(N):
        t = j + 1
        if j < n:
            i = n_act + j
            if grouped:
                _put(ws, R["g_book"], 2 + j, f"={ctx.cell(S_BS, 'total_equity', i - 1)}", F_NUM)
                _put(ws, R["g_profit"], 2 + j, f"={ctx.cell(S_IS, 'profit_attributable', i)}", F_NUM)
                _put(ws, R["g_removed"], 2 + j,
                     f"=MIN({B('g_ratio')}*{ctx.cell(S_BS, 'avg_assets', i)},"
                     f"MAX(0,{ctx.cell(S_IS, 'other_income_normal', i)}))*(1-{ctx.dy('tax_rate', i)})",
                     F_NUM)
                book = f"={cell('g_book', j)}-{B('g_cost')}"
                profit = f"={cell('g_profit', j)}-{cell('g_removed', j)}"
            else:
                book = f"={ctx.cell(S_BS, 'total_equity', i - 1)}"
                profit = f"={ctx.cell(S_IS, 'profit_attributable', i)}"
            _put(ws, R["book_open"], 2 + j, book, F_NUM)
            _put(ws, R["profit"], 2 + j, profit, F_NUM)
            _put(ws, R["capital_charge"], 2 + j, f"={B('ke')}*{cell('book_open', j)}", F_NUM)
            _put(ws, R["ri"], 2 + j, f"={cell('profit', j)}-{cell('capital_charge', j)}", F_NUM, bold=True)
        else:
            k = j - n + 1
            _put(ws, R["growth_fade"], 2 + j, f"={B('g5')}+({B('g')}-{B('g5')})*{k}/{n_fade}", F_PCT)
            _put(ws, R["factor_fade"], 2 + j, f"=1+({B('share')}-1)*{k}/{n_fade}", '0.000')
            prev_f = f"/{cell('factor_fade', j - 1)}" if k > 1 else ""
            _put(ws, R["ri"], 2 + j, f"={cell('ri', j - 1)}*(1+{cell('growth_fade', j)})*{cell('factor_fade', j)}{prev_f}",
                 F_NUM, bold=True)
        _put(ws, R["df"], 2 + j, f"=1/(1+{B('ke')})^{t}", '0.0000')
        _put(ws, R["pv"], 2 + j, f"={cell('ri', j)}*{cell('df', j)}", F_NUM, bold=True)
    _section(ws, R["h_val"], "Value", pal, 6)
    g5 = f"Drivers!${get_column_letter(YEAR_COL0 + n - 1)}${ctx.drow['asset_growth']}"
    rows = [
        ("ke", "Cost of equity, active scenario (Cost of Equity sheet)", f"={q(S_COE)}!$C${coe['ke']}", F_PCT),
        ("g", "Terminal growth (Cost of Equity sheet)", f"={q(S_COE)}!$C${coe['g']}", F_PCT),
        ("g5", f"Growth in total assets in {ctx.forecast.year_labels[-1]} (Drivers): start of the fade", f"={g5}", F_PCT),
        ("share_in", "Residual income kept after the fade, active scenario (Drivers)", f"={D['excess_return_share']}",
         F_PCT),
        ("share", "Share used: 0 when the last explicit residual income is not positive (returns below the cost of "
                  "equity converge to it)", f"=IF({cell('ri', n - 1)}>0,{B('share_in')},0)", F_PCT),
        ("sum_e", "PV of residual income, explicit years", f"=SUM({cell('pv', 0)}:{cell('pv', n - 1)})", F_NUM),
        ("sum_f", "PV of residual income, fade years", f"=SUM({cell('pv', n)}:{cell('pv', N - 1)})", F_NUM),
        ("tv", "Terminal value = last residual income x (1 + g) / (cost of equity - g)",
         f"={cell('ri', N - 1)}*(1+{B('g')})/({B('ke')}-{B('g')})", F_NUM),
        ("pv_tv", "PV of the terminal value", f"={B('tv')}*{cell('df', N - 1)}", F_NUM),
        ("book0", f"Net worth, {fy0}" + (" (the bank alone)" if grouped else ""), f"={cell('book_open', 0)}", F_NUM),
        ("equity", f"Equity value at the {fy0} year end (₹ Cr)",
         f"={B('book0')}+{B('sum_e')}+{B('sum_f')}+{B('pv_tv')}", F_NUM),
        ("shares", "Shares outstanding (Cr)", f"={D['shares']}", '#,##0.00'),
        ("v_fy0", f"Value per share at the {fy0} year end (₹)", f"={B('equity')}/{B('shares')}", F_RS),
        ("roll_stub", "Roll-forward to the valuation date (Cost of Equity sheet)",
         f"={q(S_COE)}!$C${coe['roll_stub']}", '0.0000'),
        ("v_now", "Residual income value per share today (₹)", f"={B('v_fy0')}*{B('roll_stub')}", F_RS),
        ("roll", "Roll-forward for 12 months (Cost of Equity sheet)", f"={q(S_COE)}!$C${coe['roll']}", '0.0000'),
        ("v_12m", "Residual income value per share in 12 months (₹) -> target", f"={B('v_now')}*{B('roll')}", F_RS),
        ("tv_share", "Terminal value share of the equity value", f"=IF({B('equity')}=0,0,{B('pv_tv')}/{B('equity')})",
         '0%'),
        ("book_share", "Net worth share of the equity value", f"=IF({B('equity')}=0,0,{B('book0')}/{B('equity')})",
         '0%'),
    ]
    for key, lab, f, fmt in rows:
        bold = key in ("equity", "v_now", "v_12m")
        _label(ws, R[key], 1, lab).font = Font(bold=bold)
        _put(ws, R[key], 2, f, fmt, bold=bold)
    if grouped:
        V = ctx.rows[S_VAL]
        _section(ws, R["h_grp"], "Sum of the parts: what is removed from the standalone bank (Valuation Summary "
                                 "section 0)", pal, 6)
        ws.cell(R["g_cost"], 1, "Investment in subsidiaries at cost (₹ Cr)")
        _put(ws, R["g_cost"], 2, f"={q(S_VAL)}!$C${V['grp_cost']}", F_NUM)
        ws.cell(R["g_ratio"], 1, "Subsidiary dividends / average total assets")
        _put(ws, R["g_ratio"], 2, f"={q(S_VAL)}!$C${V['grp_ratio']}", '0.0000%')
        ws.cell(R["g_book"], 1, "Opening net worth, reported basis")
        ws.cell(R["g_profit"], 1, "Attributable profit, reported basis")
        _label(ws, R["g_removed"], 1, "Subsidiary dividends after tax removed = MIN(ratio x average assets, forecast other income) x "
                                         "(1 - tax rate)")
    ctx.refs.update({"ri_now": f"{q(S_RI)}!$B${R['v_now']}", "ri_12m": f"{q(S_RI)}!$B${R['v_12m']}"})
    ws.freeze_panes = "B6"
    ws.sheet_view.showGridLines = False
