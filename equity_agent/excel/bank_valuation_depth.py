"""Lender valuation depth sheets and blocks: Monte Carlo snapshot sheet (and Model vs Consensus in step 7).

Neither feeds a model cell. The Monte Carlo sheet is a stored snapshot of the Python simulation around the base
case (written only when ``ctx.monte_carlo`` is present), with live target and price checks that flag when any
driver, scenario or price input has moved since the build.
"""
from __future__ import annotations

from openpyxl.styles import Font

from .bank_base import BankCtx
from .base import F_PCT, F_RS, GREY, S_MC, _head_row, _label, _put, _title, q


def write_bank_valuation_depth(wb, ctx: BankCtx):
    if ctx.monte_carlo is not None:
        _write_bank_monte_carlo(wb, ctx)


def _write_bank_monte_carlo(wb, ctx: BankCtx):
    ws = wb.create_sheet(S_MC)
    mc, pal, cfg = ctx.monte_carlo, ctx.palette, ctx.cfg
    _title(
        ws,
        f"{ctx.fin.name} - Monte Carlo on the drivers (STORED SNAPSHOT, not live)",
        f"Stored values from a Python simulation at build ({mc.draws:,} draws, {mc.valid_trials:,} valued, "
        f"seed {mc.seed}; grey values). It is not recalculated by the workbook and is not part of the target or "
        "the rating. If an input changes, the status below says so: rebuild the model to refresh the snapshot.",
        pal,
    )
    ws["A3"] = "₹ per share unless stated (no ₹ Cr amounts on this sheet)"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws.column_dimensions["A"].width = 60
    for col in "BCDE":
        ws.column_dimensions[col].width = 16
    ws.column_dimensions["F"].width = 84

    r = 4
    _head_row(ws, r, ["Distribution of the 12-month target (snapshot)", "Value"], pal)
    stats = [
        ("Draws", mc.draws, '#,##0'),
        ("Valid draws (target > 0)", mc.valid_trials, '#,##0'),
        ("Random seed", mc.seed, '0'),
        ("Base-case target at build (₹)", mc.base_target, F_RS),
        ("Share price at build (₹)", mc.price, F_RS),
        ("Mean (₹)", mc.mean, F_RS),
        ("Median (₹)", mc.median, F_RS),
        ("Standard deviation (₹)", mc.sd, F_RS),
    ]
    for k, v in mc.percentiles.items():
        if k != "p50":
            stats.append((f"{k[1:]}th percentile (₹)", v, F_RS))
    stats += [
        ("Probability the target is above the share price", mc.prob_above_price, F_PCT),
        ("Probability the target is above the base-case target", mc.prob_above_base, F_PCT),
    ]
    R = {}
    for lab, val, fmt in stats:
        r += 1
        R[lab] = r
        _label(ws, r, 1, lab)
        _put(ws, r, 2, val, fmt, color=GREY)

    r += 2
    _label(ws, r, 1, "Check: live target - base-case target at build (must be 0)").font = Font(bold=True)
    _put(ws, r, 2, f"=ROUND({ctx.refs['target']}-B{R['Base-case target at build (₹)']},2)", '0.00', bold=True)
    R["check"] = r

    r += 1
    _label(ws, r, 1, "Check: live price - share price at build (must be 0)").font = Font(bold=True)
    _put(ws, r, 2, f"=ROUND({ctx.drv['price']}-B{R['Share price at build (₹)']},2)", '0.00', bold=True)
    R["price_check"] = r

    r += 1
    _label(ws, r, 1, "Monte Carlo snapshot status").font = Font(bold=True)
    tol = ctx.drv["stale_tol"]
    _put(
        ws, r, 2,
        f'=IF(AND(ABS(B{R["check"]})<{tol},ABS(B{R["price_check"]})<{tol}),"OK","STALE: rebuild the model")',
        None, bold=True,
    )
    R["status"] = r
    ws.cell(
        r, 6,
        "A changed driver, share price, or Drivers!C4 not on the build scenario makes the snapshot stale by design",
    ).font = Font(size=9, color=GREY)

    r += 2
    _head_row(ws, r, ["Probability of each rating (snapshot)", "Probability", "Expected total return"], pal)
    th = {lab: t for t, lab in cfg["rating_thresholds"]}
    for lab, p in mc.prob_rating.items():
        r += 1
        _label(ws, r, 1, lab)
        _put(ws, r, 2, p, F_PCT, color=GREY)
        rule = (
            f">= {th[lab]:+.0%}" if lab in th else
            f"below {min(th.values()):+.0%}" if lab == cfg.get("rating_floor", "SELL") else
            "no positive target"
        )
        ws.cell(r, 3, rule).font = Font(size=9, color=GREY)

    r += 2
    _head_row(ws, r, ["What is sampled (normal shocks around the base path)", "1 SD, up", "1 SD, down", "Unit", "",
                      "Basis"], pal)
    for it in mc.inputs:
        r += 1
        _label(ws, r, 1, it["label"])
        _put(ws, r, 2, it["sd_up"], '0.00%', color=GREY)
        _put(ws, r, 3, it["sd_down"], '0.00%', color=GREY)
        ws.cell(r, 4, it["unit"])
        ws.cell(r, 6, it["basis"]).font = Font(size=9, color=GREY)
    r += 1
    _label(ws, r, 1, "Multiples, fade share and roll-forward rate")
    ws.cell(r, 2, "held at base").font = Font(color=GREY)
    ws.cell(
        r, 6,
        "Price-to-book and P/E multiples, excess-return fade share and roll-forward rate stay at the base case",
    ).font = Font(size=9, color=GREY)

    r += 2
    _head_row(ws, r, ["Histogram of the target (snapshot)", "From (₹)", "To (₹)", "Draws", "Share"], pal)
    R["hist0"] = r + 1
    denom = mc.valid_trials if mc.valid_trials else mc.draws
    for k, cnt in enumerate(mc.hist_counts):
        r += 1
        _label(ws, r, 1, f"Bin {k + 1}")
        _put(ws, r, 2, mc.hist_edges[k], '#,##0', color=GREY)
        _put(ws, r, 3, mc.hist_edges[k + 1], '#,##0', color=GREY)
        _put(ws, r, 4, cnt, '#,##0', color=GREY)
        _put(ws, r, 5, cnt / denom if denom else 0.0, F_PCT, color=GREY)
    ctx.rows[S_MC] = R
    ctx.refs["mc_status"] = f"{q(S_MC)}!$B${R['status']}"
    ws.freeze_panes = "B5"
    ws.sheet_view.showGridLines = False
