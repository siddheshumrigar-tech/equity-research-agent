"""Quarterly sheet: reported quarters and the FY1 anchor block."""
from __future__ import annotations

from typing import List

from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from .base import F_EPS, F_NUM, F_PCT, GREY, S_IS, S_Q, Ctx, _fill, _layout, _put, _section, _title, q

Q_DATA = [("sales", "Revenue", F_NUM), ("expenses", "Operating expenses", F_NUM), ("ebitda", "EBITDA", F_NUM),
          ("other_income", "Other income", F_NUM), ("depreciation", "Depreciation", F_NUM),
          ("interest", "Interest", F_NUM), ("pbt", "Profit before tax", F_NUM), ("tax", "Tax (PBT - PAT)", F_NUM),
          ("net_profit", "PAT (before minority share)", F_NUM), ("eps", "EPS (₹, on attributable profit)", F_EPS)]
Q_KEYS = [k for k, _, _ in Q_DATA] + [None, "sales_yoy", "sales_qoq", "ebitda_margin", "ebitda_yoy", "net_profit_yoy"]
Q_ROWS = _layout(Q_KEYS)
Q_BLOCK0 = Q_ROWS["net_profit_yoy"] + 3  # first row of the FY1 block (section title one row above)
Q_BLOCK = ["n_reported", "ytd_sales", "prior_sales", "ytd_growth", "ytd_ebitda", "ytd_margin", "remaining_ly",
           "remaining_sales", "remaining_ebitda", "fy1_sales", "fy1_ebitda", "fy0_sales", "fy0_check", "fy1_growth",
           "fy1_margin", "growth_scale", "margin_scale", "ttm_sales", "fy1_vs_ttm"]
Q_BROWS = {k: Q_BLOCK0 + j for j, k in enumerate(Q_BLOCK)}  # Drivers FY1 path starts link to fy1_growth / fy1_margin


def q_cell(key: str) -> str:
    return f"{S_Q}!$B${Q_BROWS[key]}"


def _q_shown(fin) -> List[str]:
    """The latest quarters with a revenue figure (Quarterly sheet columns)."""
    from ..quarterly import QUARTERS_SHOWN

    qd, labs = fin.quarters, fin.quarter_labels
    return [lab for i, lab in enumerate(labs) if qd.get("sales") and i < len(qd["sales"])
            and qd["sales"][i] is not None][-QUARTERS_SHOWN:]


def q_anchored(ctx: Ctx) -> bool:
    """True when the Quarterly sheet carries the FY1 calculation (Drivers FY1 links to it)."""
    a = ctx.drivers.fy1
    shown = set(_q_shown(ctx.fin))
    return a is not None and all(lab in shown for lab in a.reported + a.prior + a.remaining)


def write_quarterly(wb, ctx: Ctx):
    from ..quarterly import prior_label

    ws = wb.create_sheet(S_Q)
    pal, fin = ctx.palette, ctx.fin
    view = "consolidated" if fin.consolidated else "standalone"
    fy1 = f"FY{(fin.years[-1] + 1) % 100:02d}"
    fy0 = f"FY{fin.years[-1] % 100:02d}"
    _title(ws, f"{fin.name} - Quarterly results and {fy1}E",
           f"Screener.in {view} quarterly results (₹ Cr). {fy1}E revenue = year to date + {fy0}'s remaining quarters "
           f"x (1 + year-to-date YoY growth); EBITDA on the year-to-date margin. Drivers!G links to this sheet.", pal)
    ws.column_dimensions["A"].width = 64
    ws.freeze_panes = "B5"
    ws.sheet_view.showGridLines = False
    qd, labs = fin.quarters, fin.quarter_labels
    shown = _q_shown(fin)
    if not shown:
        ws.cell(4, 1, "Screener.in shows no quarterly results for this company.").font = Font(italic=True, color=GREY)
        return
    pos = {lab: labs.index(lab) for lab in shown}
    col = {lab: get_column_letter(2 + j) for j, lab in enumerate(shown)}
    ttm_c = get_column_letter(2 + len(shown))
    ws["A3"] = "₹ Cr (unless stated)"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws["A4"] = "Fiscal year"
    ws["A4"].font = Font(size=8, color=GREY)
    for j, lab in enumerate(shown + ["TTM"]):
        c = get_column_letter(2 + j)
        ws.column_dimensions[c].width = 11.5
        h = ws[f"{c}3"]
        h.value = lab
        h.font = Font(bold=True, color=pal.text_on_dark)
        h.fill = _fill(pal.dark)
        h.alignment = Alignment(horizontal="center")
        y = ws[f"{c}4"]
        y.value = f"FY{fin.quarter_fy(lab) % 100:02d}" if lab != "TTM" else "Last 4Q"
        y.font = Font(size=8, color=GREY)
        y.alignment = Alignment(horizontal="center")
    get = lambda key, lab: (qd[key][pos[lab]] if key in qd and pos[lab] < len(qd[key]) else None)
    R = Q_ROWS
    last4 = shown[-4:] if len(shown) >= 4 else []
    for key, label, fmt in Q_DATA:
        r = R[key]
        ws.cell(r, 1, label).font = Font(bold=key in ("sales", "ebitda", "net_profit"))
        for lab in shown:
            if key == "tax":
                v = (f"={col[lab]}{R['pbt']}-{col[lab]}{R['net_profit']}"
                     if get("pbt", lab) is not None and get("net_profit", lab) is not None else None)
            else:
                v = get(key, lab)
            if v is not None:
                _put(ws, r, 2 + shown.index(lab), v, fmt)
        if last4 and all((get(key, lab) is not None) if key != "tax" else
                         (get("pbt", lab) is not None and get("net_profit", lab) is not None) for lab in last4):
            _put(ws, r, 2 + len(shown), f"=SUM({col[last4[0]]}{r}:{col[last4[-1]]}{r})", fmt, bold=True)

    def growth_row(key, label, src, lag):
        r = R[key]
        ws.cell(r, 1, label)
        for j, lab in enumerate(shown):
            prev = (prior_label(lab) if lag == 4 else (shown[j - 1] if j > 0 else None))
            if prev not in col:
                continue
            a, b = get(src, prev), get(src, lab)
            if a is not None and a > 0 and b is not None:
                _put(ws, r, 2 + j, f"={col[lab]}{R[src]}/{col[prev]}{R[src]}-1", F_PCT)

    growth_row("sales_yoy", "  Revenue YoY", "sales", 4)
    growth_row("sales_qoq", "  Revenue QoQ", "sales", 1)
    r = R["ebitda_margin"]
    ws.cell(r, 1, "  EBITDA margin")
    for j, lab in enumerate(shown + (["TTM"] if last4 else [])):
        c = get_column_letter(2 + j)
        if lab == "TTM" or (get("sales", lab) and get("ebitda", lab) is not None):
            _put(ws, r, 2 + j, f"={c}{R['ebitda']}/{c}{R['sales']}", F_PCT)
    growth_row("ebitda_yoy", "  EBITDA YoY", "ebitda", 4)
    growth_row("net_profit_yoy", "  PAT YoY", "net_profit", 4)

    a = ctx.drivers.fy1
    _section(ws, Q_BLOCK0 - 1, f"{fy1}E from the quarters reported", pal, len(shown) + 1)
    if not q_anchored(ctx):
        reported = any(fin.quarter_fy(x) == fin.years[-1] + 1 for x in shown)
        why = (f"{fy1} is not anchored on reported quarters (see the Drivers notes)" if reported
               else f"No quarter of {fy1} is reported yet")
        ws.cell(Q_BLOCK0, 1, f"{why}: {fy1}E uses the driver value on the Drivers sheet.").font = Font(italic=True,
                                                                                                      color=GREY)
        if last4:
            ws.cell(Q_BLOCK0 + 1, 1, "Trailing twelve months revenue")
            _put(ws, Q_BLOCK0 + 1, 2, f"={ttm_c}{R['sales']}", F_NUM)
        return
    B = Q_BROWS
    s = "Income Statement"
    fy0_col = ctx.col(ctx.n_act - 1)
    cells = lambda labels, key="sales": "+".join(f"{col[x]}{R[key]}" for x in labels) or "0"
    rem_text = ", ".join(a.remaining) if a.remaining else "none"
    fy0_cells = cells(sorted(a.prior + a.remaining, key=shown.index))
    rows = [
        ("n_reported", f"Quarters of {fy1} reported ({', '.join(a.reported)})", a.n, '0'),
        ("ytd_sales", f"Revenue, {fy1} year to date", f"={cells(a.reported)}", F_NUM),
        ("prior_sales", f"Revenue, same quarters of {fy0} ({', '.join(a.prior)})", f"={cells(a.prior)}", F_NUM),
        ("ytd_growth", "Year-to-date revenue growth (YoY)", f"=B{B['ytd_sales']}/B{B['prior_sales']}-1", F_PCT),
        ("ytd_ebitda", f"EBITDA, {fy1} year to date", f"={cells(a.reported, 'ebitda')}", F_NUM),
        ("ytd_margin", "Year-to-date EBITDA margin", f"=B{B['ytd_ebitda']}/B{B['ytd_sales']}", F_PCT),
        ("remaining_ly", f"Revenue, remaining quarters of {fy0} ({rem_text})", f"={cells(a.remaining)}", F_NUM),
        ("remaining_sales", f"{fy1}E revenue, remaining quarters = {fy0} same quarters x (1 + YTD growth)",
         f"=B{B['remaining_ly']}*(1+B{B['ytd_growth']})", F_NUM),
        ("remaining_ebitda", f"{fy1}E EBITDA, remaining quarters = revenue x YTD margin",
         f"=B{B['remaining_sales']}*B{B['ytd_margin']}", F_NUM),
        ("fy1_sales", f"{fy1}E revenue = year to date + remaining quarters",
         f"=B{B['ytd_sales']}+B{B['remaining_sales']}", F_NUM),
        ("fy1_ebitda", f"{fy1}E EBITDA = year to date + remaining quarters",
         f"=B{B['ytd_ebitda']}+B{B['remaining_ebitda']}", F_NUM),
        ("fy0_sales", f"{fy0}A revenue (Income Statement)", f"={q(s)}!${fy0_col}${ctx.r(S_IS, 'sales')}", F_NUM),
        ("fy0_check", f"Check: {fy0} four quarters - {fy0}A revenue", f"={fy0_cells}-B{B['fy0_sales']}", F_NUM),
        ("fy1_growth", f"{fy1}E revenue growth (Drivers!G, base case)", f"=B{B['fy1_sales']}/B{B['fy0_sales']}-1",
         F_PCT),
        ("fy1_margin", f"{fy1}E EBITDA margin (Drivers!G, base case)", f"=B{B['fy1_ebitda']}/B{B['fy1_sales']}", F_PCT),
        ("growth_scale", f"Share of a bull / bear growth offset applied in {fy1}E ({fy0} remaining quarters / "
                         f"{fy0}A revenue)", f"=B{B['remaining_ly']}/B{B['fy0_sales']}", '0.000'),
        ("margin_scale", f"Share of a bull / bear margin offset applied in {fy1}E (remaining / {fy1}E revenue)",
         f"=B{B['remaining_sales']}/B{B['fy1_sales']}", '0.000'),
        ("ttm_sales", "Trailing twelve months revenue", f"={ttm_c}{R['sales']}" if last4 else None, F_NUM),
        ("fy1_vs_ttm", f"{fy1}E revenue vs trailing twelve months",
         f"=B{B['fy1_sales']}/B{B['ttm_sales']}-1" if last4 else None, F_PCT),
    ]
    for key, label, v, fmt in rows:
        ws.cell(B[key], 1, label).font = Font(bold=key in ("fy1_sales", "fy1_ebitda", "fy1_growth", "fy1_margin"))
        if v is not None:
            _put(ws, B[key], 2, v, fmt, bold=key in ("fy1_sales", "fy1_ebitda", "fy1_growth", "fy1_margin"))
