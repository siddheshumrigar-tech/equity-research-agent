"""Cover Page (written last, so its values link to the model)."""
from __future__ import annotations

from datetime import date

from openpyxl.styles import Alignment, Font

from ..checks import CATEGORY_TITLES, COMPANY, company_flags, flag_title, model_flags

from .base import (BLACK, F_EPS, F_NUM, S_AI, S_BS, S_CAP, S_CB, S_CF, S_CHK, S_COVER, S_DASH, S_DCF, S_DDM, S_DRV,
                   S_IS, S_PEERS, S_PPE, S_Q, S_RAT, S_RB, S_SCEN, S_SCH, S_SCORES, S_VAL, S_WACC, S_WC, Ctx, _fill)
from .finalize import NAMED_RANGES


def write_cover(wb, ctx: Ctx):
    """Filled last, so its values can link to the model (price, market cap, target, return, rating, checks)."""
    ws = wb[S_COVER]
    pal, fin, val, D = ctx.palette, ctx.fin, ctx.val, ctx.drv
    cover_frame(ws, ctx)
    view = "consolidated" if fin.consolidated else "standalone"
    info = [
        ("Model date", date.today().isoformat()),
        ("Data source", f"Screener.in ({view}), fetched {fin.fetched_at} - {fin.source_url}"),
        ("Price data", "yfinance (beta, price history) - " + (val.beta_source or "")),
        ("Units", "₹ crore unless stated; per-share values in ₹"),
        ("Fiscal years", f"FY{fin.years[0] % 100:02d}A - FY{fin.years[-1] % 100:02d}A reported, "
                         f"{ctx.forecast.year_labels[0]} - {ctx.forecast.year_labels[-1]} forecast, then "
                         f"{int(ctx.cfg.get('fade_years', 5))} fade years"),
        ("Current price (₹)", f"={D['price']}", F_EPS),
        ("Price date", ctx.snapshot.price_date if ctx.snapshot is not None else "n/a"),
        ("52-week high / low (₹)", (f"{ctx.snapshot.high_52:,.0f} / {ctx.snapshot.low_52:,.0f}"
                                    if ctx.snapshot is not None and ctx.snapshot.high_52 else "n/a")),
        ("Market cap (₹ Cr)", f"={D['mcap']}", F_NUM),
        ("Scenario (Drivers!C4)", "=Drivers!$D$4"),
        ("12-month target price (₹)", f"={ctx.refs['target']}", F_EPS),
        ("Upside / (downside)", f"={ctx.refs['upside']}", '+0.0%;-0.0%;0.0%'),
        ("Expected total return", f"={ctx.refs['etr']}", '+0.0%;-0.0%;0.0%'),
        ("Rating", f"={ctx.refs['rating']}"),
        ("Model checks (Checks sheet)", f"={ctx.refs['model_checks']}"),
        ("Credibility flags (Checks sheet)", f"={ctx.refs['flag_status']}"),
        ("Company quality flags (Checks sheet)", f"={ctx.refs['company_flag_status']}"),
        ("Analyst inputs", ctx.analyst.path if ctx.analyst is not None else "none"),
    ]
    r = cover_rows(ws, 6, info)
    r = cover_contents(ws, r + 1, (S_DASH, S_DRV, S_AI, S_CB, S_RB, S_IS, S_Q, S_PPE, S_WC, S_CF, S_BS, S_SCH, S_RAT,
                                   S_SCORES, S_CAP, S_WACC, S_DCF, S_DDM, S_VAL, S_PEERS, S_SCEN, S_CHK), pal)
    r += 2
    ws.cell(r, 2, "How to read this model").font = Font(size=13, bold=True, color=pal.dark)
    notes = [
        "Yellow cells are inputs you can edit; orange cells are sourced analyst inputs; blue numbers are reported "
        "figures; black numbers are formulas.",
        "Sheets are protected without a password so formulas are not overwritten by accident (Review > Unprotect "
        "Sheet to edit them). Long row definitions are in cell comments.",
        "Named cells: " + ", ".join(NAMED_RANGES) + " (Formulas > Name Manager).",
        "Change the scenario in Drivers!C4 (1 Base, 2 Bull, 3 Bear). Only forecast years and the valuation change.",
        "Change the year on the Dashboard (cell E6) to update the KPI cards and charts.",
        "Liquidity ratios are approximations: Screener does not split current and non-current items.",
        "This is an educational model, not investment advice.",
    ]
    r = cover_lines(ws, r, notes)
    warnings = list(fin.warnings) + list(ctx.drivers.notes) + list(val.warnings) + (list(ctx.md.warnings) if ctx.md else [])
    cover_flags_and_warnings(ws, r, ctx.flags, warnings)


def cover_frame(ws, ctx: Ctx):
    """Column widths and the dark title band with the company name and its exchange codes."""
    pal, fin = ctx.palette, ctx.fin
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 3
    ws.column_dimensions["B"].width = 34
    ws.column_dimensions["C"].width = 60
    for r in range(1, 5):
        for col in range(1, 5):
            ws.cell(r, col).fill = _fill(pal.dark)
    ws["B2"] = fin.name
    ws["B2"].font = Font(size=22, bold=True, color=pal.text_on_dark)
    ws["B3"] = f"NSE: {fin.symbol}" + (f"   BSE: {fin.bse_code}" if fin.bse_code else "") + f"   |   {fin.sector} - {fin.industry}"
    ws["B3"].font = Font(size=11, color=pal.text_on_dark)


def cover_rows(ws, r: int, info) -> int:
    """(label, value or formula[, number format]) rows from row ``r``; returns the next row."""
    for k, v, *fmt in info:
        ws.cell(r, 2, k).font = Font(bold=True)
        cell = ws.cell(r, 3, v)
        cell.alignment = Alignment(horizontal="left")
        if fmt:
            cell.number_format = fmt[0]
        if k.startswith(("Rating", "Model checks")):
            cell.font = Font(bold=True)
        r += 1
    return r


def cover_contents(ws, r: int, names, pal) -> int:
    """'Contents' heading on row ``r`` and one hyperlink per sheet name; returns the last row written."""
    ws.cell(r, 2, "Contents").font = Font(size=13, bold=True, color=pal.dark)
    for name in names:
        r += 1
        c = ws.cell(r, 2, f'=HYPERLINK("#\'{name}\'!A1","{name}")')
        c.font = Font(color="0563C1", underline="single")
    return r


def cover_lines(ws, r: int, notes) -> int:
    for t in notes:
        r += 1
        ws.cell(r, 2, "- " + t)
    return r


def cover_flags_and_warnings(ws, r: int, all_flags, warnings) -> int:
    """The two flag families (static text, at build), then the data notes and warnings; returns the last row."""
    for heading, family in ((CATEGORY_TITLES["model"], model_flags(all_flags)),
                            (CATEGORY_TITLES[COMPANY], company_flags(all_flags))):
        if not family:
            continue
        r += 2
        ws.cell(r, 2, heading).font = Font(size=13, bold=True, color="C00000")
        for fl in family:
            r += 1
            ws.cell(r, 2, f"[{fl.severity.upper()}] {flag_title(fl.code)}").font = Font(bold=fl.severity == "high",
                                                                            color="C00000" if fl.severity == "high" else BLACK)
            ws.cell(r, 3, fl.message)
    if warnings:
        r += 2
        ws.cell(r, 2, "Data notes & warnings").font = Font(size=13, bold=True, color="C00000")
        for t in warnings:
            r += 1
            ws.cell(r, 2, "- " + t).alignment = Alignment(wrap_text=False)
    return r
