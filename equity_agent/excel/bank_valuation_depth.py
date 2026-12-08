"""Lender valuation depth sheets and blocks: Model vs Consensus and the Monte Carlo snapshot sheet.

Neither feeds a model cell. Consensus figures are typed values labelled by source (market data / analyst input)
with live links to the lender forecast and target; the comparison block appears on ``Valuation Summary`` whenever
consensus data is present, and also on ``Analyst Inputs`` when a sourced consensus block is supplied. The Monte
Carlo sheet is a stored snapshot of the Python simulation around the base case (written only when
``ctx.monte_carlo`` is present), with live target and price checks that flag when any input has moved.
"""
from __future__ import annotations

from typing import Dict

from openpyxl.styles import Alignment, Font

from .bank_base import BankCtx
from .base import F_EPS, F_NUM, F_PCT, F_RS, GREY, S_AI, S_IS, S_MC, S_VAL, _head_row, _label, _put, _section, _title, q

F_DIFF = '+0.0%;-0.0%;0.0%'


def write_bank_valuation_depth(wb, ctx: BankCtx):
    if ctx.consensus:
        _write_bank_consensus_val(wb[S_VAL], ctx)
        raw_ai = getattr(ctx.res, "analyst", None) if ctx.res is not None else None
        if raw_ai is not None and getattr(raw_ai, "consensus", None) is not None:
            _write_bank_consensus_ai(wb[S_AI], ctx)
    if ctx.monte_carlo is not None:
        _write_bank_monte_carlo(wb, ctx)


def _live_model_refs(ctx: BankCtx) -> Dict[str, str]:
    n = ctx.n_act
    live = {"target": f"={ctx.refs['target']}"}
    for t in (0, 1):
        if t < ctx.n_fc:
            live[f"nii_cr_fy{t + 1}"] = f"={ctx.cell(S_IS, 'nii', n + t)}"
            live[f"net_profit_cr_fy{t + 1}"] = f"={ctx.cell(S_IS, 'profit_attributable', n + t)}"
            live[f"eps_fy{t + 1}"] = f"={ctx.cell(S_IS, 'eps', n + t)}"
    return live


def _write_bank_consensus_val(ws, ctx: BankCtx):
    """Model vs consensus on Valuation Summary below peer cross-check; keeps all existing row keys intact."""
    cmp, pal = ctx.consensus, ctx.palette
    R = ctx.rows[S_VAL]
    sec_num = 5 if "pc_status" in R else 4
    r = ws.max_row + 2
    _section(ws, r, f"{sec_num}. Model vs consensus: comparison only, consensus changes no model number", pal, 8)
    r += 1
    _head_row(ws, r, ["Item", "Consensus (value)", "Unit", "Model (live)", "Model vs consensus", "Source", "", "",
                      "Detail"], pal)
    live = _live_model_refs(ctx)
    for row in cmp["rows"]:
        r += 1
        R[f"cons_{row['key']}"] = r
        fmt = F_NUM if row["unit"] == "Rs Cr" else F_EPS
        _label(ws, r, 1, row["item"])
        _put(ws, r, 2, float(row["consensus"]), fmt, color=GREY)
        ws.cell(r, 3, "₹ Cr" if row["unit"] == "Rs Cr" else "₹ per share")
        _put(ws, r, 4, live.get(row["key"], row["model"]), fmt)
        _put(ws, r, 5, f"=D{r}/B{r}-1", F_DIFF, bold=row["key"] == "target")
        ws.cell(r, 6, row["source"]).font = Font(bold=True)
        ws.cell(r, 9, row.get("detail", "")).font = Font(size=9, color=GREY)
    if "cons_target" in R:
        t = R["cons_target"]
        r += 1
        R["cons_upside"] = r
        _label(ws, r, 1, "Upside to consensus target at current price")
        _put(ws, r, 2, f"=B{t}/{ctx.drv['price']}-1", F_DIFF, color=GREY)
        _put(ws, r, 4, f"={ctx.refs['upside']}", F_DIFF)
        ws.cell(r, 9, "Model: upside to the model target").font = Font(size=9, color=GREY)
    if cmp.get("recommendation") or cmp.get("analysts"):
        r += 1
        R["cons_rec"] = r
        _label(ws, r, 1, "Consensus recommendation")
        ws.cell(r, 2, str(cmp.get("recommendation") or "n/a")).font = Font(color=GREY)
        _put(ws, r, 4, f"={ctx.refs['rating']}", None)
        ws.cell(r, 6, str(cmp.get("target_source") or ""))
        ws.cell(
            r, 9,
            (f"{cmp['analysts']} analysts; " if cmp.get("analysts") else "")
            + "model: rating on expected total return",
        ).font = Font(size=9, color=GREY)
    for label, text in cmp["sources"].items():
        r += 1
        _label(ws, r, 1, f"Source, {label}").font = Font(size=9, color=GREY)
        ws.cell(r, 9, text).font = Font(size=9, color=GREY)
    for note in [cmp["statement"]] + list(cmp.get("notes", [])):
        r += 1
        _label(ws, r, 1, "Note").font = Font(size=9, color=GREY)
        ws.cell(r, 9, note).font = Font(size=9, color=GREY)


def _write_bank_consensus_ai(ws, ctx: BankCtx):
    """Model vs consensus on Analyst Inputs when a sourced consensus block is supplied."""
    cmp, pal = ctx.consensus, ctx.palette
    r = ws.max_row + 2
    _section(ws, r, "Model vs consensus: comparison only, consensus changes no model number", pal, 7)
    r += 1
    _head_row(ws, r, ["Item", "Consensus (value)", "Unit", "Model (live)", "Detail", "Source", "Model vs consensus"],
              pal)
    live = _live_model_refs(ctx)
    rows = {}
    for row in cmp["rows"]:
        r += 1
        rows[row["key"]] = r
        fmt = F_NUM if row["unit"] == "Rs Cr" else F_EPS
        _label(ws, r, 1, row["item"])
        _put(ws, r, 2, float(row["consensus"]), fmt, color=GREY)
        ws.cell(r, 3, "₹ Cr" if row["unit"] == "Rs Cr" else "₹ per share")
        _put(ws, r, 4, live.get(row["key"], row["model"]), fmt)
        ws.cell(r, 5, row.get("detail", "")).alignment = Alignment(wrap_text=True)
        ws.cell(r, 6, row["source"]).font = Font(bold=True)
        _put(ws, r, 7, f"=D{r}/B{r}-1", F_DIFF, bold=row["key"] == "target")
    if "target" in rows:
        t = rows["target"]
        r += 1
        _label(ws, r, 1, "Upside to the consensus target at the current price")
        _put(ws, r, 2, f"=B{t}/{ctx.drv['price']}-1", F_DIFF, color=GREY)
        _put(ws, r, 4, f"={ctx.refs['upside']}", F_DIFF)
        ws.cell(r, 5, "Model: upside to the model target")
    if cmp.get("recommendation") or cmp.get("analysts"):
        r += 1
        _label(ws, r, 1, "Consensus recommendation")
        ws.cell(r, 2, str(cmp.get("recommendation") or "n/a"))
        ws.cell(r, 4, f"={ctx.refs['rating']}")
        ws.cell(
            r, 5,
            (f"{cmp['analysts']} analysts; " if cmp.get("analysts") else "")
            + "model: rating on expected total return",
        )
        ws.cell(r, 6, str(cmp.get("target_source") or ""))
    for label, text in cmp["sources"].items():
        r += 1
        _label(ws, r, 1, f"Source, {label}").font = Font(size=9, color=GREY)
        ws.cell(r, 2, text).font = Font(size=9, color=GREY)
    for note in [cmp["statement"]] + list(cmp.get("notes", [])):
        r += 1
        _label(ws, r, 1, "Note").font = Font(size=9, color=GREY)
        ws.cell(r, 2, note).font = Font(size=9, color=GREY)
    ctx.rows.setdefault(S_AI, {}).update({f"cons_{k}": v for k, v in rows.items()})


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
