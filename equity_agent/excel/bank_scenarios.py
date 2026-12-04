"""Lender Scenarios sheet: the bull / base / bear snapshot with its live column and stale checks, and the
sensitivity grids (``docs/upgrade/bank-model.md`` section 6.4)."""
from __future__ import annotations

from openpyxl.styles import Alignment, Font

from .base import (F_EPS, F_NUM, F_PCT, F_RS, F_X, F_X1, GREY, S_IS, S_SCEN, S_VAL, _head_row, _label,
                   _put, _section, _title, q)
from .bank_base import S_CAP, S_RI, SCEN_ROWS, BankCtx
from .scenarios import SCEN_INDEX

F_PCT2 = '0.00%'


# ----------------------------------------------------------------------------------------------------------- #
# Scenarios
# ----------------------------------------------------------------------------------------------------------- #


def write_bank_scenarios(wb, ctx: BankCtx):
    """Bull / base / bear as a snapshot at build (the Python engine runs each scenario through forecast and
    valuation) with a live column and stale checks, as the industrial Scenarios sheet; then the residual-income
    and target sensitivity to the cost of equity and terminal growth, also a snapshot."""
    ws = wb.create_sheet(S_SCEN)
    pal, v, D = ctx.palette, ctx.val, ctx.drv
    R, V, ri = dict(SCEN_ROWS), ctx.rows[S_VAL], ctx.rows[S_RI]
    n_all = ctx.n_all
    build_idx = SCEN_INDEX.get(ctx.forecast.scenario, 1)
    _title(ws, f"{ctx.fin.name} - Bull / Base / Bear",
           "Columns B-D: snapshot at build (each scenario through forecast, residual income and multiples, computed "
           "by the Python engine; grey values). Column E is live and follows Drivers!C4. If an input changes, the "
           "stale checks below say so: rebuild the model to refresh the snapshot.", pal)
    ws["A3"] = "₹ per share unless stated; amounts in ₹ Cr"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws.column_dimensions["A"].width = 60
    for col in "BCDEFG":
        ws.column_dimensions[col].width = 14
    _head_row(ws, 4, ["Snapshot at build", "Bull", "Base", "Bear", "Live (Drivers!C4)"], pal)
    vs = lambda key: f"={q(S_VAL)}!$C${V[key]}"
    rib = lambda key: f"={q(S_RI)}!$B${ri[key]}"
    last = lambda sheet, key: f"={ctx.cell(sheet, key, n_all - 1)}"
    tgt = ctx.refs["target"]
    rows = {
        "asset_growth": ("Growth in total assets, long run (driver)", F_PCT, f"={D['asset_growth']}"),
        "nii_ratio": ("Net interest income / average total assets, long run (driver)", F_PCT2, f"={D['nii_ratio']}"),
        "expense_ratio": ("Combined expense ratio, long run (driver)" + (" (not used: bank build)" if ctx.build else ""),
                          F_PCT2, f"={D['expense_ratio']}"),
        "ke": ("Cost of equity (base + scenario offset)", F_PCT, f"={ctx.refs['ke']}"),
        "terminal_growth": ("Terminal growth", F_PCT, f"={ctx.refs['g']}"),
        "excess_return_share": ("Residual income kept after the fade (0 when not positive)", F_PCT, rib("share")),
        "ri_value": ("Residual income value today (₹)", F_RS, rib("v_now")),
        "ri_value_12m": ("Residual income value, 12 months (₹)", F_RS, rib("v_12m")),
        "pb_multiple": ("Price to book multiple (x)", F_X, vs("pb_active")),
        "pb_value": ("Price to book value (₹)", F_RS, vs("pb_value")),
        "pe_multiple": ("P/E multiple (x)", F_X1, vs("pe_active")),
        "pe_value": ("P/E value (₹)", F_RS, vs("pe_value")),
        "subsidiaries_value": ("Subsidiaries per share, sum of the parts (₹)", F_RS, f"={q(S_VAL)}!$E${V['subs']}"),
        "target": ("Scenario value = weighted legs + subsidiaries (₹)", F_RS, f"={tgt}"),
        "expected_total_return": ("Expected total return", '+0.0%;-0.0%', f"={tgt}/{D['price']}-1+{D['div_yield']}"),
        "probability": ("Probability", '0%', None),
        "eps_ntm": ("NTM EPS (₹)", F_EPS, vs("ntm_eps")),
        "bvps_12m": ("Book value per share in 12 months (₹)", F_EPS, vs("bvps_12m")),
        "roe_final": (f"ROE, {ctx.forecast.year_labels[-1]}", F_PCT, last(S_CAP, "roe")),
        "leverage_final": (f"Leverage, {ctx.forecast.year_labels[-1]} (x)", F_X1, last(S_CAP, "leverage")),
        "profit_final": (f"Attributable profit, {ctx.forecast.year_labels[-1]} (₹ Cr)", F_NUM,
                         last(S_IS, "profit_attributable")),
    }
    for key, (lab, fmt, live) in rows.items():
        r = R[key]
        _label(ws, r, 1, lab)
        for j, s in enumerate(("bull", "base", "bear"), 2):
            sv = v.scenarios.get(s)
            val = getattr(sv, key) if sv is not None else None
            if val is None:
                ws.cell(r, j, "n/a")
                continue
            _put(ws, r, j, val, fmt, color=GREY)
        if live is not None:
            _put(ws, r, 5, live, fmt, bold=key == "target")
    r = R["weighted"]
    ws.cell(r, 1, "Probability-weighted value (₹)").font = Font(bold=True)
    _put(ws, r, 3, f"=SUMPRODUCT(B{R['probability']}:D{R['probability']},B{R['target']}:D{R['target']})", F_RS, bold=True)
    r = R["check"]
    _label(ws, r, 1, "Check: live - stored value of the live scenario (must be 0)").font = Font(bold=True)
    _put(ws, r, 3, f"=ROUND(E{R['target']}-CHOOSE(Drivers!$C$4,C{R['target']},B{R['target']},D{R['target']}),2)",
         '0.00', bold=True)
    r = R["status"]
    ws.cell(r, 1, "Scenario snapshot status").font = Font(bold=True)
    _put(ws, r, 3, f'=IF(ABS(C{R["check"]})<{D["stale_tol"]},"OK","STALE: rebuild the model")', None, bold=True)

    # sensitivity (snapshot at build, build scenario)
    r += 2
    R["sens_head"] = r
    _section(ws, r, f"Sensitivity (snapshot at build, {ctx.forecast.scenario} scenario): cost of equity (rows) x "
                    "terminal growth (columns), other inputs unchanged", pal, 6)
    r += 1
    R["sens_status"] = r
    _label(ws, r, 1, "Sensitivity snapshot status (build scenario active and scenario check 0)").font = Font(bold=True)
    _put(ws, r, 3, f'=IF(AND(Drivers!$C$4={build_idx},C{R["status"]}="OK"),"OK","STALE: rebuild the model")', None,
         bold=True)
    for key, title, grid in (("sens_ri", "Residual income value today (₹): Ke \\ g", v.sensitivity_grid),
                             ("sens_target", "Target price (₹): Ke \\ g", v.target_grid)):
        r += 2
        R[key] = r
        ws.cell(r, 1, title).font = Font(bold=True)
        for j, g in enumerate(v.sensitivity_g):
            _put(ws, r, 2 + j, g, F_PCT2, bold=True, color=GREY)
        for i, ke in enumerate(v.sensitivity_ke):
            r += 1
            c = _put(ws, r, 1, ke, F_PCT2, bold=True, color=GREY)
            c.alignment = Alignment(horizontal="left")
            for j, val in enumerate(grid[i] if i < len(grid) else []):
                if val is None:
                    ws.cell(r, 2 + j, "n/a")
                else:
                    _put(ws, r, 2 + j, val, F_RS, color=GREY)
    ctx.rows[S_SCEN] = R
    ws.freeze_panes = "B5"
    ws.sheet_view.showGridLines = False
