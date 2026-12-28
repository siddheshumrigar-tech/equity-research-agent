"""DDM Valuation sheet: the two-stage dividend discount cross-check (``valuation.dividend_discount``) as live
formulas on the Ratios, Balance Sheet, CAPM & WACC and DCF sheets. Not part of the target or the rating.
tests/test_ddm.py checks every cell against ``res.valuation.ddm``."""
from __future__ import annotations

from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from .base import (F_EPS, F_PCT, F_RS, GREY, LABEL_MAX, S_BS, S_DCF, S_DDM, S_RAT, S_WACC, Ctx, _fill, _label, _title,
                   q)
from .dcf import DCF_ROWS
from .wacc import WACC_ROWS

DDM_LINE_KEYS = ["eps", "dps", "payout", "frac", "period", "df", "pv"]
DDM_SUM_KEYS = ["ke", "g", "min_spread", "roe_last", "payout_terminal", "dps_terminal", "tv", "pv_tv", "sum_pv",
                "value_bs", "gap", "div_yield", "value", "value_12m", "price", "target", "vs_price", "vs_target"]
DDM_ROWS = {k: 5 + i for i, k in enumerate(DDM_LINE_KEYS)}
DDM_ROWS.update({k: 6 + len(DDM_LINE_KEYS) + i for i, k in enumerate(DDM_SUM_KEYS)})
LINE_LABELS = {"eps": "EPS (₹, Ratios)", "dps": "Dividend per share, DPS (₹, Ratios)",
               "payout": "Payout ratio (DPS / EPS)",
               "frac": "Share of the year after the bridge balance sheet (DCF)",
               "period": "Discount period (years, mid-period, DCF)", "df": "Discount factor at the cost of equity",
               "pv": "PV of DPS = DPS x share x discount factor (₹)"}


def write_ddm(wb, ctx: Ctx):
    """DDM Valuation sheet, right after DCF Valuation. Forecast columns: EPS, DPS, payout, the DCF timing and the PV of
    each year's dividend at Ke; column C: terminal stage (DPS6 = EPS5 x (1 + g) x (1 - g / ROE5), TV = DPS6 /
    (Ke - g), n/a when Ke - g is below the minimum spread, ROE5 <= g or EPS5 <= 0), the roll to the valuation date
    and 12 months, and the comparison with the price and the 12-month target."""
    ws = wb.create_sheet(S_DDM, index=wb.sheetnames.index(S_DCF) + 1)
    pal, fin, n = ctx.palette, ctx.fin, ctx.n_act
    R, D, nf = DDM_ROWS, ctx.drv, len(ctx.forecast.years)
    ctx.rows[S_DDM] = R
    _title(ws, f"{fin.name} - Dividend discount model (cross-check, not in the target)",
           "Two stages on the model's own forecast: forecast dividends per share discounted at the cost of equity "
           "with the DCF timing (FY1 stub, mid-period from the bridge balance sheet), then terminal DPS = EPS x (1 + g) "
           "x (1 - g / ROE) and TV = DPS / (Ke - g) on the final-year factor; rolled to the valuation date and 12 "
           "months at Ke - dividend yield. Not part of the blend, the target or the rating.", pal)
    ws.column_dimensions["A"].width = LABEL_MAX
    ws.cell(3, 1, "₹ per share (₹ Cr figures are on the statements)").font = Font(size=9, italic=True, color=GREY)
    wr, dr = WACC_ROWS, DCF_ROWS
    ke, g = f"$C${R['ke']}", f"$C${R['g']}"
    for j in range(nf):
        c = get_column_letter(2 + j)
        ws.column_dimensions[c].width = 12
        h = ws[f"{c}3"]
        h.value = ctx.forecast.year_labels[j]
        h.font = Font(bold=True, color=pal.text_on_light)
        h.fill = _fill(pal.light)
        h.alignment = Alignment(horizontal="center")
        ws[f"{c}4"] = ctx.forecast.years[j]
        ws[f"{c}4"].font = Font(size=8, color=GREY)
        ws[f"{c}4"].alignment = Alignment(horizontal="center")
        src = ctx.col(n + j)
        cells = {
            "eps": f"={q(S_RAT)}!{src}{ctx.r(S_RAT, 'eps')}",
            "dps": f"={q(S_RAT)}!{src}{ctx.r(S_RAT, 'dps')}",
            "payout": f'=IF(AND(ISNUMBER({c}{R["dps"]}),{c}{R["eps"]}>0),{c}{R["dps"]}/{c}{R["eps"]},"n/a")',
            "frac": f"={q(S_DCF)}!{c}{dr['frac']}",
            "period": f"={q(S_DCF)}!{c}{dr['period']}",
            "df": f"=1/(1+{ke})^{c}{R['period']}",
            "pv": f"=N({c}{R['dps']})*{c}{R['frac']}*{c}{R['df']}",
        }
        for key, v in cells.items():
            cell = ws.cell(R[key], 2 + j, v)
            cell.number_format = {"payout": F_PCT, "frac": "0.00", "period": "0.00", "df": "0.0000"}.get(key, F_EPS)
            cell.font = Font(bold=key == "pv")
    for key, lab in LINE_LABELS.items():
        _label(ws, R[key], 1, lab).font = Font(bold=key == "pv")
    last = get_column_letter(1 + nf)
    roe5 = f"$C${R['roe_last']}"
    eps5 = f"${last}${R['eps']}"
    ok = f"AND({ke}-{g}>=$C${R['min_spread']},ISNUMBER({roe5}),{roe5}>{g},{eps5}>0)"
    C = lambda key: f"$C${R[key]}"
    NA = '"n/a"'
    dcf = lambda key: f"={q(S_DCF)}!$C${dr[key]}"
    summary = [
        ("ke", "Cost of equity, Ke (CAPM & WACC)", f"={q(S_WACC)}!$C${wr['ke']}", F_PCT),
        ("g", "Terminal growth, g (CAPM & WACC)", f"={q(S_WACC)}!$C${wr['g']}", F_PCT),
        ("min_spread", "Minimum Ke - g spread (Drivers)", f"={D['min_spread']}", F_PCT),
        ("roe_last", f"ROE {ctx.forecast.year_labels[-1]} on average equity (Balance Sheet)",
         f"={q(S_BS)}!{ctx.col(n + nf - 1)}{ctx.r(S_BS, 'roe')}", F_PCT),
        ("payout_terminal", "Terminal payout = 1 - g / ROE",
         f"=IF(AND(ISNUMBER({roe5}),{roe5}>{g}),1-{g}/{roe5},{NA})", F_PCT),
        ("dps_terminal", "Terminal DPS = EPS x (1 + g) x terminal payout (₹)",
         f"=IF(AND(ISNUMBER({C('payout_terminal')}),{eps5}>0),{eps5}*(1+{g})*{C('payout_terminal')},{NA})", F_EPS),
        ("tv", "Terminal value = terminal DPS / (Ke - g) (₹)", f"=IF({ok},{C('dps_terminal')}/({ke}-{g}),{NA})", F_EPS),
        ("pv_tv", "PV of terminal value (final-year factor, ₹)",
         f"=IF(ISNUMBER({C('tv')}),{C('tv')}*${last}${R['df']},{NA})", F_EPS),
        ("sum_pv", "PV of forecast dividends (₹)", f"=SUM($B${R['pv']}:${last}${R['pv']})", F_EPS),
        ("value_bs", "DDM value at the balance-sheet date (₹)",
         f"=IF(ISNUMBER({C('pv_tv')}),{C('sum_pv')}+{C('pv_tv')},{NA})", F_RS),
        ("gap", "Years from the balance sheet to the valuation date (DCF)", dcf("gap"), "0.0000"),
        ("div_yield", "Dividend yield (DCF)", dcf("div_yield"), "0.00%"),
        ("value", "DDM value per share today (₹)",
         f"=IF(ISNUMBER({C('value_bs')}),{C('value_bs')}*(1+{ke}-{C('div_yield')})^{C('gap')},{NA})", F_RS),
        ("value_12m", "DDM value per share in 12 months (₹)",
         f"=IF(ISNUMBER({C('value')}),{C('value')}*(1+{ke}-{C('div_yield')}),{NA})", F_RS),
        ("price", "Current share price (₹, Drivers)", f"={D['price']}", F_RS),
        ("target", "12-month target price (₹, Valuation Summary)", f"={ctx.refs['target']}", F_RS),
        ("vs_price", "12-month DDM value vs current price",
         f"=IF(AND(ISNUMBER({C('value_12m')}),{C('price')}<>0),{C('value_12m')}/{C('price')}-1,{NA})", '+0.0%;-0.0%;0.0%'),
        ("vs_target", "12-month DDM value vs 12-month target",
         f"=IF(AND(ISNUMBER({C('value_12m')}),{C('target')}<>0),{C('value_12m')}/{C('target')}-1,{NA})",
         '+0.0%;-0.0%;0.0%'),
    ]
    for key, lab, f, fmt in summary:
        bold = key in ("value", "value_12m")
        _label(ws, R[key], 1, lab).font = Font(bold=bold)
        cell = ws.cell(R[key], 3, f)
        cell.number_format = fmt
        cell.font = Font(bold=bold)
        if bold:
            cell.fill = _fill(pal.light)
            ws.cell(R[key], 1).fill = _fill(pal.light)
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = "B5"
