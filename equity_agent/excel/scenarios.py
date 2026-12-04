"""Scenarios sheet: bull / base / bear snapshot, live check and the reverse-DCF grid."""
from __future__ import annotations

from openpyxl.styles import Font

from .base import F_PCT, F_RS, GREY, S_DCF, S_PPE, S_SCEN, Ctx, _head_row, _put, _section, _title, q
from .dcf import DCF_ROWS

SCEN_ROWS = ["sales_growth", "ebitda_margin", "capex_pct", "ronic", "wacc", "terminal_growth", "dcf_value",
             "dcf_value_12m", "pe_value", "ev_ebitda_value", "target", "expected_total_return", "probability"]
SCEN_INDEX = {"base": 1, "bull": 2, "bear": 3}  # Drivers!C4


def write_scenarios(wb, ctx: Ctx):
    """Bull / base / bear and the reverse-DCF grid as a snapshot at build, with live stale checks. Excel data tables
    would recompute them, but LibreOffice (the only engine available to verify the workbook) evaluates data tables
    only one dependency level deep, so stored values are kept, per the plan."""
    ws = wb.create_sheet(S_SCEN)
    pal, v, D = ctx.palette, ctx.val, ctx.drv
    build_idx = SCEN_INDEX.get(ctx.forecast.scenario, 1)
    _title(ws, f"{ctx.fin.name} - Bull / Base / Bear",
           "Columns B-D: snapshot at build (each scenario through forecast, DCF and multiples, computed by the Python "
           "engine; grey values). Column E is live and follows Drivers!C4. If an input changes, the stale checks below "
           "say so: rebuild the model to refresh the snapshot.", pal)
    ws["A3"] = "₹ per share unless stated; amounts in ₹ Cr"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws.column_dimensions["A"].width = 52
    for col in "BCDEF":
        ws.column_dimensions[col].width = 14
    _head_row(ws, 4, ["Snapshot at build", "Bull", "Base", "Bear", "Live (Drivers!C4)"], pal)
    labels = {"sales_growth": ("Revenue growth, long run (driver)", F_PCT),
              "ebitda_margin": ("EBITDA margin, long run (driver)", F_PCT),
              "capex_pct": ("Capex % of revenue, forecast average", F_PCT), "ronic": ("Terminal RONIC", F_PCT),
              "wacc": ("WACC (base + scenario offset)", F_PCT),
              "terminal_growth": ("Terminal growth (base + scenario offset)", F_PCT),
              "dcf_value": ("DCF value today (₹)", F_RS), "dcf_value_12m": ("DCF value, 12 months (₹)", F_RS),
              "pe_value": ("P/E value (₹)", F_RS), "ev_ebitda_value": ("EV/EBITDA value (₹)", F_RS),
              "target": ("Scenario value, model blend (₹)", F_RS),
              "expected_total_return": ("Expected total return", '+0.0%;-0.0%'), "probability": ("Probability", '0%')}
    dcf = DCF_ROWS
    live = {"sales_growth": f"={D['sales_growth']}", "ebitda_margin": f"={D['ebitda_margin']}",
            "capex_pct": (f"=AVERAGE({q(S_PPE)}!{ctx.col(ctx.n_act)}{ctx.r(S_PPE, 'capex_pct')}:"
                          f"{ctx.last_col}{ctx.r(S_PPE, 'capex_pct')})"),
            "ronic": f"={q(S_DCF)}!$C${dcf['ronic']}",
            "wacc": f"={q(S_DCF)}!$C${dcf['wacc']}", "terminal_growth": f"={q(S_DCF)}!$C${dcf['g']}",
            "dcf_value": f"={q(S_DCF)}!$C${dcf['dcf_value']}", "dcf_value_12m": f"={q(S_DCF)}!$C${dcf['dcf_12m']}",
            "pe_value": f"={ctx.refs['pe_value']}", "ev_ebitda_value": f"={ctx.refs['ev_value']}"}
    # the SOTP on the revenue build values every scenario; otherwise the scenario value is the model blend
    tgt_ref = ctx.refs["target"] if v.sotp_linked else ctx.refs["blend"]
    if v.sotp_linked:
        labels["target"] = ("Scenario value, sum of the parts (₹)", F_RS)
    live["target"] = f"={tgt_ref}"
    live["expected_total_return"] = f"={tgt_ref}/{D['price']}-1+{D['div_yield']}"
    R = {}
    for i, key in enumerate(SCEN_ROWS):
        r = 5 + i
        R[key] = r
        lab, fmt = labels[key]
        ws.cell(r, 1, lab)
        for j, s in enumerate(("bull", "base", "bear"), 2):
            sv = v.scenarios.get(s)
            val = getattr(sv, key) if sv is not None else None
            if val is None:
                ws.cell(r, j, "n/a")
                continue
            _put(ws, r, j, val, fmt, color=GREY)
        if key in live:
            _put(ws, r, 5, live[key], fmt, bold=key == "target")
    r = 5 + len(SCEN_ROWS) + 1
    ws.cell(r, 1, "Probability-weighted value (₹)").font = Font(bold=True)
    _put(ws, r, 3, f"=SUMPRODUCT(B{R['probability']}:D{R['probability']},B{R['target']}:D{R['target']})", F_RS, bold=True)
    R["weighted"] = r
    r += 1
    ws.cell(r, 1, "Check: live value - stored value of the live scenario (must be 0)").font = Font(bold=True)
    _put(ws, r, 3, f"=ROUND(E{R['target']}-CHOOSE(Drivers!$C$4,C{R['target']},B{R['target']},D{R['target']}),2)",
         '0.00', bold=True)
    R["check"] = r
    r += 1
    ws.cell(r, 1, "Scenario snapshot status").font = Font(bold=True)
    _put(ws, r, 3, f'=IF(ABS(C{R["check"]})<{D["stale_tol"]},"OK","STALE: rebuild the model")', None, bold=True)
    R["status"] = r

    # reverse DCF: DCF value today at one flat 5-year growth rate, snapshot; implied growth live at the live price
    r += 2
    R["rev_head"] = r
    _section(ws, r, f"Reverse DCF (snapshot at build, {ctx.forecast.scenario} scenario): DCF value today at one flat "
                    "revenue growth rate for the 5 explicit years, all other drivers unchanged", pal, 6)
    r += 1
    price = D["price"]
    grid = v.reverse_dcf_grid
    R["rev_price"] = r
    ws.cell(r, 1, "Current price (₹, live)")
    _put(ws, r, 3, f"={price}", F_RS)
    r += 1
    R["rev_growth"] = r
    R["rev_status"] = r + 1
    R["rev_grid0"] = g0 = r + 3
    g1 = g0 + max(len(grid), 1) - 1
    ws.cell(r, 1, "Implied revenue growth a year (linear interpolation in the first bracketing interval)").font = \
        Font(bold=True)
    if grid:
        k = f"MATCH(TRUE,$C${g0}:$C${g1 - 1},0)"
        at = lambda col, off: f"INDEX(${col}${g0}:${col}${g1},{k}+{off})"
        f = (f'=IF(ISNA({k}),"not reached",{at("A", 0)}+(C{R["rev_price"]}-{at("B", 0)})/({at("B", 1)}-{at("B", 0)})'
             f'*({at("A", 1)}-{at("A", 0)}))')
        _put(ws, r, 3, f, F_PCT, bold=True)
    else:
        ws.cell(r, 3, "not computed")
    ws.cell(R["rev_status"], 1, "Reverse-DCF snapshot status (build scenario active and scenario check 0)").font = \
        Font(bold=True)
    _put(ws, R["rev_status"], 3, f'=IF(AND(Drivers!$C$4={build_idx},C{R["status"]}="OK"),"OK",'
                                 f'"STALE: rebuild the model")', None, bold=True)
    _head_row(ws, g0 - 1, ["Flat growth, 5 years", "DCF value today (₹)", "Brackets the price"], pal)
    for j, (gr, val) in enumerate(grid):
        rr = g0 + j
        _put(ws, rr, 1, gr, '0%', color=GREY)
        if val is None:
            ws.cell(rr, 2, "n/a")
        else:
            _put(ws, rr, 2, val, F_RS, color=GREY)
        if j < len(grid) - 1:
            _put(ws, rr, 3, f"=AND(ISNUMBER(B{rr}),ISNUMBER(B{rr + 1}),"
                            f"(N(B{rr})-$C${R['rev_price']})*(N(B{rr + 1})-$C${R['rev_price']})<=0)", None)
    ctx.rows[S_SCEN] = R
    ws.freeze_panes = "B5"
    ws.sheet_view.showGridLines = False
