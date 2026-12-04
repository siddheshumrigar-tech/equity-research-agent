"""DCF Valuation sheet (3-stage) and its WACC x g sensitivity grid."""
from __future__ import annotations

from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from ..valuation import G_STEPS, WACC_STEPS

from .base import (F_DATE, F_NUM, F_PCT, F_RS, F_X1, GREY, LABEL_MAX, S_BS, S_DCF, S_IS, S_PPE, S_SCH, S_WACC, S_WC,
                   Ctx, _fill, _label, _put, _title, mark_input, q)
from .wacc import WACC_ROWS

DCF_LINE_KEYS = ["revenue", "growth", "ebitda", "dep", "ebit", "ebit_margin", "tax_rate", "nopat", "add_dep", "capex",
                 "lease_add", "dnwc", "reinvestment", "reinv_rate", "fcff", "frac", "period", "df", "pv"]
DCF_ROWS = {k: 5 + i for i, k in enumerate(DCF_LINE_KEYS)}
_SUM_KEYS = ["wacc", "g", "vdate", "stub", "ic_prev", "ic_last", "roic_raw", "roic_cap", "roic", "ronic_share",
             "ronic_ovr", "ronic_cap", "ronic", "sum_pv_explicit", "sum_pv_fade", "sum_pv", "tv", "pv_tv", "ev",
             "tv_share", "bs_date", "cash", "inv", "debt", "minority", "equity", "shares", "value_bs", "gap",
             "dcf_value", "ke",
             "div_yield", "dcf_12m", "tv_nopat_mult", None, "exit_mult", "exit_value"]
DCF_ROWS.update({k: 6 + len(DCF_LINE_KEYS) + i for i, k in enumerate(_SUM_KEYS) if k})
DCF_ROWS["sens_head"] = DCF_ROWS["exit_value"] + 4
HELPER_COL0 = 14  # column N: sensitivity helper area


def write_dcf(wb, ctx: Ctx):
    ws = wb.create_sheet(S_DCF)
    pal, fin, n = ctx.palette, ctx.fin, ctx.n_act
    R, D = DCF_ROWS, ctx.drv
    nf = len(ctx.forecast.years)
    nfade = int(ctx.cfg.get("fade_years", 5))
    ntot = nf + nfade
    _title(ws, f"{fin.name} - DCF Valuation (3-stage FCFF, mid-year discounting)",
           "Cash flows run from the balance sheet of the equity bridge (so cash generated since then is counted); the "
           "value is then rolled to the valuation date at Ke - dividend yield. Explicit years: FCFF = EBIT x (1 - t) - (capex + new leases - D&A + change in NWC); EBIT excludes other "
           "income (cash and investments are added in the bridge) and lease liabilities are debt. Fade years: growth "
           "falls linearly to g; the reinvestment rate moves from the year-5 rate to g / RONIC. Terminal value = "
           "NOPAT x (1 + g) x (1 - g / RONIC) / (WACC - g).", pal)
    ws.column_dimensions["A"].width = LABEL_MAX
    for j in range(ntot + 1):
        ws.column_dimensions[get_column_letter(2 + j)].width = 12
    ws.cell(3, 1, "₹ Cr").font = Font(size=9, italic=True, color=GREY)
    is_r, ppe_r, wc_r, bs_r = ctx.rows[S_IS], ctx.rows[S_PPE], ctx.rows[S_WC], ctx.rows[S_BS]
    first, lastx = "B", get_column_letter(1 + nf)
    lastf = get_column_letter(1 + ntot)
    g_ref, w_ref = f"$C${R['g']}", f"$C${R['wacc']}"
    for j in range(ntot):
        c = get_column_letter(2 + j)
        explicit = j < nf
        h = ws[f"{c}3"]
        h.value = ctx.forecast.year_labels[j] if explicit else f"FY{ctx.val.years[j] % 100:02d}F"
        h.font = Font(bold=True, color=pal.text_on_light if explicit else "FFFFFF")
        h.fill = _fill(pal.light if explicit else "7F7F7F")
        h.alignment = Alignment(horizontal="center")
        ws[f"{c}4"] = "Explicit" if explicit else "Fade"
        ws[f"{c}4"].font = Font(size=8, color=GREY)
        ws[f"{c}4"].alignment = Alignment(horizontal="center")
        p = get_column_letter(1 + j)
        if explicit:
            src = ctx.col(n + j)
            cells = {
                "revenue": f"={q(S_IS)}!{src}{is_r['sales']}",
                "growth": f"={q(S_IS)}!{src}{is_r['growth']}",
                "ebitda": f"={q(S_IS)}!{src}{is_r['ebitda']}",
                "dep": f"={q(S_IS)}!{src}{is_r['depreciation']}",
                "ebit": f"={c}{R['ebitda']}-{c}{R['dep']}",
                "ebit_margin": f"=IFERROR({c}{R['ebit']}/{c}{R['revenue']},NA())",
                "tax_rate": f"={ctx.dy('tax_rate', n + j)}",
                "nopat": f"={c}{R['ebit']}*(1-{c}{R['tax_rate']})",
                "add_dep": f"={c}{R['dep']}",
                "capex": f"={q(S_PPE)}!{src}{ppe_r['capex']}",
                "lease_add": f"={q(S_SCH)}!{src}{ctx.r(S_SCH, 'lease_add')}",
                "dnwc": f"={q(S_WC)}!{src}{wc_r['delta_nwc']}",
                "reinvestment": f"={c}{R['capex']}+{c}{R['lease_add']}-{c}{R['dep']}+{c}{R['dnwc']}",
                "reinv_rate": f"=IF({c}{R['nopat']}>0,{c}{R['reinvestment']}/{c}{R['nopat']},0)",
                "fcff": f"={c}{R['nopat']}-{c}{R['reinvestment']}",
            }
        else:
            k = j - nf + 1
            r5 = f"${lastx}${R['reinv_rate']}"
            cells = {
                "growth": f"=${lastx}${R['growth']}+({g_ref}-${lastx}${R['growth']})*{k}/{nfade}",
                "revenue": f"={p}{R['revenue']}*(1+{c}{R['growth']})",
                "ebit_margin": f"=${lastx}${R['ebit_margin']}",
                "ebit": f"={c}{R['revenue']}*{c}{R['ebit_margin']}",
                "tax_rate": f"=${lastx}${R['tax_rate']}",
                "nopat": f"={c}{R['ebit']}*(1-{c}{R['tax_rate']})",
                "reinv_rate": f"={r5}+({g_ref}/$C${R['ronic']}-{r5})*{k}/{nfade}",
                "reinvestment": f"={c}{R['nopat']}*{c}{R['reinv_rate']}",
                "fcff": f"={c}{R['nopat']}-{c}{R['reinvestment']}",
            }
        # periods from the bridge balance sheet: only the stub of FY1 counts; each year's cash flow at its midpoint
        cells["frac"] = f"=$C${R['stub']}" if j == 0 else 1
        cells["period"] = (f"={c}{R['frac']}/2" if j == 0 else
                           f"=SUM($B${R['frac']}:{p}{R['frac']})+{c}{R['frac']}/2")
        cells["df"] = f"=1/(1+{w_ref})^{c}{R['period']}"
        cells["pv"] = f"={c}{R['fcff']}*{c}{R['frac']}*{c}{R['df']}"
        for key, v in cells.items():
            cell = ws.cell(R[key], 2 + j, v)
            fmt = {"tax_rate": F_PCT, "growth": F_PCT, "ebit_margin": F_PCT, "reinv_rate": F_PCT, "df": '0.0000',
                   "period": '0.00', "frac": '0.00'}.get(key, F_NUM)
            cell.number_format = fmt
            if key in ("fcff", "pv"):
                cell.font = Font(bold=True)
    labels = {"revenue": "Revenue", "growth": "  Revenue growth", "ebitda": "EBITDA", "dep": "Depreciation & amortisation",
              "ebit": "EBIT (operating, excl. other income)", "ebit_margin": "  EBIT margin", "tax_rate": "Tax rate",
              "nopat": "NOPAT = EBIT x (1 - t)", "add_dep": "D&A (memo)", "capex": "Capex",
              "lease_add": "New leases (right-of-use additions)", "dnwc": "Increase in net working capital",
              "reinvestment": "Net reinvestment = capex + new leases - D&A + change in NWC (fade: NOPAT x rate)",
              "reinv_rate": "Reinvestment rate = net reinvestment / NOPAT (fade: year-5 rate -> g / RONIC)",
              "fcff": "Free cash flow to firm (FCFF)",
              "frac": "Share of the year after the bridge balance sheet (FY1: stub)",
              "period": "Discount period from the bridge balance sheet (years, mid-period)", "df": "Discount factor",
              "pv": "Present value of FCFF = FCFF x share x discount factor"}
    for key, lab in labels.items():
        _label(ws, R[key], 1, lab).font = Font(bold=key in ("fcff", "pv"))
    last = ctx.col(n - 1)
    lastx_ic = ctx.col(n + nf - 1)
    prevx_ic = ctx.col(n + nf - 2)
    bic = ctx.r(S_BS, "invested_capital")
    avg_ic = f"AVERAGE(C{R['ic_prev']},C{R['ic_last']})"
    lb = fin.latest_bs or {}
    on_latest = bool(lb) and ctx.val.bridge_date == lb.get("label") and lb.get("label") != fin.period_labels[-1]

    def bridge_ref(bs_key, sch_key):
        """Half-year balance sheet (Schedules current-EV block) when it is the bridge date, else the annual one."""
        if on_latest:
            return f"={q(S_SCH)}!$B${ctx.r(S_SCH, sch_key)}"
        return f"={q(S_BS)}!${last}${bs_r[bs_key]}"

    roll = f"(1+$C${R['ke']}-$C${R['div_yield']})^$C${R['gap']}"  # balance-sheet date -> valuation date
    summary = [
        ("wacc", "WACC", f"={q(S_WACC)}!$C${WACC_ROWS['wacc']}", F_PCT),
        ("g", "Terminal growth", f"={q(S_WACC)}!$C${WACC_ROWS['g']}", F_PCT),
        ("vdate", "Valuation date (Drivers)", f"={D['vdate']}", F_DATE),
        ("stub", f"Share of {ctx.forecast.year_labels[0]} after the bridge balance sheet (Drivers, YEARFRAC)",
         f"={D['dcf_stub']}", '0.0000'),
        ("ic_prev", f"Operating invested capital {ctx.forecast.year_labels[-2]}", f"={q(S_BS)}!${prevx_ic}${bic}", F_NUM),
        ("ic_last", f"Operating invested capital {ctx.forecast.year_labels[-1]}", f"={q(S_BS)}!${lastx_ic}${bic}", F_NUM),
        ("roic_raw", "Current ROIC (final explicit NOPAT / average invested capital)",
         f'=IF({avg_ic}>0,{lastx}{R["nopat"]}/{avg_ic},"n/a")', F_PCT),
        ("roic_cap", "ROIC cap", f"={D['roic_cap']}", '0%'),
        ("roic", "ROIC used (capped; floored at g + 1%)",
         f"=IF({avg_ic}>0,MIN(C{R['roic_cap']},MAX(C{R['roic_raw']},C{R['g']}+{ctx.drv['min_spread']})),C{R['roic_cap']})", F_PCT),
        ("ronic_share", "Share of ROIC premium kept (active scenario)", f"={D['ronic_share']}", '0%'),
        ("ronic_ovr", "Terminal RONIC override (Drivers)", f'=IF(ISNUMBER({D["ronic_ovr"]}),{D["ronic_ovr"]},"none")', F_PCT),
        ("ronic_cap", "Cap on the RONIC rule", f"={D['ronic_cap']}", '0%'),
        ("ronic", "Terminal RONIC = MIN(cap, MAX(WACC, MIN(ROIC, WACC + share x (ROIC - WACC)))), floored at g + 1%",
         f"=MAX(C{R['g']}+{ctx.drv['min_spread']},IF(ISNUMBER(C{R['ronic_ovr']}),C{R['ronic_ovr']},MIN(C{R['ronic_cap']},"
         f"MAX(C{R['wacc']},MIN(C{R['roic']},C{R['wacc']}+C{R['ronic_share']}*(C{R['roic']}-C{R['wacc']}))))))", F_PCT),
        ("sum_pv_explicit", "PV of FCFF, explicit years", f"=SUM({first}{R['pv']}:{lastx}{R['pv']})", F_NUM),
        ("sum_pv_fade", "PV of FCFF, fade years", f"=SUM({get_column_letter(2 + nf)}{R['pv']}:{lastf}{R['pv']})", F_NUM),
        ("sum_pv", "Sum of PV of FCFF", f"=C{R['sum_pv_explicit']}+C{R['sum_pv_fade']}", F_NUM),
        ("tv", "Terminal value = NOPAT x (1+g) x (1 - g/RONIC) / (WACC - g)",
         f"={lastf}{R['nopat']}*(1+C{R['g']})*(1-C{R['g']}/C{R['ronic']})/(C{R['wacc']}-C{R['g']})", F_NUM),
        ("pv_tv", "PV of terminal value (final-year mid-year factor)", f"=C{R['tv']}*{lastf}{R['df']}", F_NUM),
        ("ev", "Enterprise value", f"=C{R['sum_pv']}+C{R['pv_tv']}", F_NUM),
        ("tv_share", "Terminal value share of EV", f"=C{R['pv_tv']}/C{R['ev']}", '0%'),
        ("bs_date", "Equity bridge: latest balance sheet on or before the valuation date", ctx.val.bridge_date
         or fin.period_labels[-1], None),
        ("cash", "Add: cash & equivalents", bridge_ref("cash", "ev_cash"), F_NUM),
        ("inv", "Add: investments", bridge_ref("investments", "ev_inv"), F_NUM),
        ("debt", "Less: borrowings (incl. leases)", bridge_ref("borrowings", "ev_debt"), F_NUM),
        ("minority", "Less: minority interest", bridge_ref("minority_interest", "ev_mi"), F_NUM),
        ("equity", "Equity value", f"=C{R['ev']}+C{R['cash']}+C{R['inv']}-C{R['debt']}-C{R['minority']}", F_NUM),
        ("shares", "Shares outstanding (Cr)", f"={D['shares']}", '#,##0.00'),
        ("value_bs", "Equity value per share at the balance-sheet date (₹)", f"=C{R['equity']}/C{R['shares']}", F_RS),
        ("gap", "Years from the balance sheet to the valuation date (Drivers)", f"={D['bs_gap']}", '0.0000'),
        ("dcf_value", "DCF value per share today (₹) = value at the balance-sheet date x (1 + Ke - dividend yield) ^ "
                      "years to the valuation date", f"=C{R['value_bs']}*{roll}", F_RS),
        ("ke", "Cost of equity", f"={q(S_WACC)}!$C${WACC_ROWS['ke']}", F_PCT),
        ("div_yield", "Dividend yield", f"={D['div_yield']}", '0.00%'),
        ("dcf_12m", "DCF value in 12 months (₹) = value x (1 + Ke - dividend yield)",
         f"=C{R['dcf_value']}*(1+C{R['ke']}-C{R['div_yield']})", F_RS),
        ("tv_nopat_mult", "Implied terminal multiple of NOPAT (x)",
         f"=C{R['tv']}/({lastf}{R['nopat']}*(1+C{R['g']}))", F_X1),
        ("exit_mult", "Cross-check: current EV / EBITDA (x) (Schedules)",
         f"={q(S_SCH)}!$B${ctx.r(S_SCH, 'ev_ebitda')}", F_X1),
        ("exit_value", "Cross-check: exit-multiple value per share (₹)",
         f"=IFERROR((C{R['sum_pv_explicit']}+{lastx}{R['ebitda']}*C{R['exit_mult']}/(1+C{R['wacc']})"
         f"^SUM(B{R['frac']}:{lastx}{R['frac']})+C{R['cash']}"
         f"+C{R['inv']}-C{R['debt']}-C{R['minority']})/C{R['shares']}*{roll},\"n/a\")", F_RS),
    ]
    for key, lab, f, fmt in summary:
        r = R[key]
        bold = key in ("ev", "equity", "dcf_value", "dcf_12m")
        _label(ws, r, 1, lab).font = Font(bold=bold)
        cell = ws.cell(r, 3, f)
        if fmt:
            cell.number_format = fmt
        cell.font = Font(bold=bold)
        if key in ("dcf_value", "dcf_12m"):
            cell.fill = _fill(pal.light)
            ws.cell(r, 1).fill = _fill(pal.light)
    _write_sensitivity(ws, ctx, nf, nfade)
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = "B5"


def _write_sensitivity(ws, ctx: Ctx, nf: int, nfade: int):
    """WACC x g grid. Each cell re-runs the fade and terminal stages (explicit FCFF fixed) via a helper row."""
    R, D, pal = DCF_ROWS, ctx.drv, ctx.palette
    h = R["sens_head"]
    ws.cell(h - 1, 1, "Sensitivity: DCF value per share today (₹) - WACC (rows) vs terminal growth (columns)").font = \
        Font(bold=True, color=pal.dark)
    ws.cell(h, 1, "WACC \\ g").font = Font(bold=True)
    lastx = get_column_letter(1 + nf)
    hs, sc = h + len(WACC_STEPS) + 1, 2 + len(G_STEPS)  # step inputs: row below the grid, column right of it
    ws.cell(hs, 1, "Step from the active g (input)").font = Font(size=9, color=GREY)
    ws.cell(h, sc, "WACC step (input)").font = Font(size=9, color=GREY)
    for j, s in enumerate(G_STEPS):
        mark_input(_put(ws, hs, 2 + j, s, F_PCT))
        cell = ws.cell(h, 2 + j, f"=$C${R['g']}+{get_column_letter(2 + j)}${hs}")
        cell.number_format = F_PCT
        cell.font = Font(bold=True, color=pal.text_on_dark)
        cell.fill = _fill(pal.dark)
    bridge = f"$C${R['cash']}+$C${R['inv']}-$C${R['debt']}-$C${R['minority']}"
    roll = f"(1+$C${R['ke']}-$C${R['div_yield']})^$C${R['gap']}"  # balance-sheet date -> valuation date
    avg_ic = f"AVERAGE($C${R['ic_prev']},$C${R['ic_last']})"
    H = HELPER_COL0
    hc = lambda k: get_column_letter(H + k)
    ws.cell(h - 1, H, "Sensitivity helper (one row per grid cell): WACC, g, ROIC, RONIC, then growth / revenue / FCFF "
                      "for each fade year (reinvestment rate from the year-5 rate to g / RONIC), then value per "
                      "share").font = Font(size=8, color=GREY)
    for i, s in enumerate(WACC_STEPS):
        r = h + 1 + i
        mark_input(_put(ws, r, sc, s, F_PCT))
        wc = ws.cell(r, 1, f"=$C${R['wacc']}+${get_column_letter(sc)}{r}")
        wc.number_format = F_PCT
        wc.font = Font(bold=True)
        for j in range(len(G_STEPS)):
            hr = h + 1 + i * len(G_STEPS) + j
            w_, g_ = f"${hc(0)}{hr}", f"${hc(1)}{hr}"
            ws.cell(hr, H, f"=$A{r}")
            ws.cell(hr, H + 1, f"={get_column_letter(2 + j)}${h}")
            ws.cell(hr, H + 2, f"=IF({avg_ic}>0,MIN($C${R['roic_cap']},MAX($C${R['roic_raw']},{g_}+{ctx.drv['min_spread']})),$C${R['roic_cap']})")
            roic_ = f"${hc(2)}{hr}"
            ws.cell(hr, H + 3, f"=MAX({g_}+{ctx.drv['min_spread']},IF(ISNUMBER($C${R['ronic_ovr']}),$C${R['ronic_ovr']},"
                               f"MIN($C${R['ronic_cap']},MAX({w_},MIN({roic_},"
                               f"{w_}+$C${R['ronic_share']}*({roic_}-{w_}))))))")
            ronic_ = f"${hc(3)}{hr}"
            r5 = f"${lastx}${R['reinv_rate']}"
            pv_terms = []
            for k in range(1, nfade + 1):
                cg, crv, cf = H + 4 + 3 * (k - 1), H + 5 + 3 * (k - 1), H + 6 + 3 * (k - 1)
                ws.cell(hr, cg, f"=${lastx}${R['growth']}+({g_}-${lastx}${R['growth']})*{k}/{nfade}")
                prev_rev = f"${lastx}${R['revenue']}" if k == 1 else f"{hc(crv - H - 3)}{hr}"
                ws.cell(hr, crv, f"={prev_rev}*(1+{get_column_letter(cg)}{hr})")
                rate_k = f"({r5}+({g_}/{ronic_}-{r5})*{k}/{nfade})"
                ws.cell(hr, cf, f"={get_column_letter(crv)}{hr}*${lastx}${R['ebit_margin']}*(1-${lastx}${R['tax_rate']})"
                                f"*(1-{rate_k})")
                pv_terms.append(f"{get_column_letter(cf)}{hr}/(1+{w_})^${get_column_letter(1 + nf + k)}${R['period']}")
            rev_last = f"{get_column_letter(H + 5 + 3 * (nfade - 1))}{hr}"
            nopat_last = f"{rev_last}*${lastx}${R['ebit_margin']}*(1-${lastx}${R['tax_rate']})"
            tv = (f"{nopat_last}*(1+{g_})*(1-{g_}/{ronic_})/({w_}-{g_})"
                  f"/(1+{w_})^${get_column_letter(1 + nf + nfade)}${R['period']}")
            explicit = (f"SUMPRODUCT($B${R['fcff']}:${lastx}${R['fcff']},$B${R['frac']}:${lastx}${R['frac']},"
                        f"1/(1+{w_})^$B${R['period']}:${lastx}${R['period']})")
            vcol = H + 4 + 3 * nfade
            ws.cell(hr, vcol, f'=IF({w_}-{g_}<0.005,"n/a",({explicit}+{"+".join(pv_terms)}+{tv}+{bridge})/$C${R["shares"]}'
                              f'*{roll})')
            cell = ws.cell(r, 2 + j, f"={get_column_letter(vcol)}{hr}")
            cell.number_format = '#,##0'
            if i == 2 and j == 2:
                cell.font = Font(bold=True)
                cell.fill = _fill(pal.light)
    for k in range(4 + 3 * nfade + 1):
        ws.column_dimensions[get_column_letter(H + k)].hidden = True
