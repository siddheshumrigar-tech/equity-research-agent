"""Checks sheet: integrity checks, master status, model flags and company flags."""
from __future__ import annotations

from typing import Dict, List

from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Font

from ..checks import CATEGORY_TITLES, COMPANY, company_flags, flag_title, model_flags

from .analyst_inputs import write_company_documents
from .base import (BLACK, F_NUM, F_PCT, F_RS, GREY, S_AI, S_BS, S_CF, S_CHK, S_DCF, S_DRV, S_PPE, S_RB, S_SCEN, S_VAL,
                   Ctx, _fill, _head_row, _put, _title, mark_input, q)
from .dcf import DCF_ROWS
from .layout import rb_provided
from .quarterly import q_anchored, q_cell

CHECK_STATUS_OK = "OK"


def write_checks(wb, ctx: Ctx):
    """Model-integrity checks (live) with a master status cell, then the credibility items: TV share, the
    reverse-DCF snapshot and the model flags (with the analyst's response status). Only the integrity checks set the
    master status; the flags need the analyst's answer, not a model fix."""
    ws = wb.create_sheet(S_CHK)
    pal, fin, n, D, cfg = ctx.palette, ctx.fin, ctx.n_act, ctx.drv, ctx.cfg
    _title(ws, f"{fin.name} - Model checks",
           "Integrity checks recalculate with the model; MODEL CHECKS is OK only when every one passes (it is shown on "
           "the Cover and the Dashboard). Credibility items below need the analyst's judgement and do not change it.",
           pal)
    for col, w in zip("ABCDE", (66, 14, 14, 16, 90)):
        ws.column_dimensions[col].width = w
    R: Dict[str, int] = {}
    c, last = ctx.col, ctx.last_col
    rng = lambda sheet, key, i0, i1: f"{q(sheet)}!{c(i0)}{ctx.r(sheet, key)}:{c(i1)}{ctx.r(sheet, key)}"
    absmax = lambda x: f"=MAX(MAX({x}),-MIN({x}))"
    dcf, scen, vs = DCF_ROWS, ctx.rows[S_SCEN], ctx.rows[S_VAL]
    A = ctx.rows[S_DRV]
    items = [
        ("bal", "Balance sheet balances (largest |assets - liabilities|, every year, ₹ Cr)",
         absmax(rng(S_BS, "balance_check", 0, ctx.n_all - 1)), 0.01, "<=", '#,##0.00',
         "Forecast cash comes from the Cash Flow sheet, so this is a real check (no plug)"),
        ("cash", "Cash flow adds up in the reported years (largest |CFO + CFI + CFF - net cash flow|, ₹ Cr)",
         absmax(rng(S_CF, "cash_check", 0, n - 1)), 2.0, "<=", '#,##0.0',
         "Limit: Screener rounds each line to 1 Cr (input cell). Balance-sheet cash is not compared: Screener's "
         "'Cash Equivalents' excludes some bank balances"),
        ("netblock", "Net block stays >= 0 in the forecast (smallest closing net block, ₹ Cr)",
         f"=MIN({rng(S_PPE, 'closing_net', n, ctx.n_all - 1)})", 0.0, ">=", F_NUM,
         "Depreciation is capped at the opening net block"),
        ("wacc_g", "WACC above terminal growth (WACC - g, active scenario)",
         f"={q(S_DCF)}!$C${dcf['wacc']}-{q(S_DCF)}!$C${dcf['g']}", f"={D['min_spread']}", ">=", F_PCT,
         "Terminal growth is capped at WACC - the minimum spread (Drivers input block)"),
        ("weights", "Target weights used sum to 1",
         f"=SUM({q(S_VAL)}!$D${vs['m_dcf']}:$D${vs['m_ev']})", 1.0, "=", '0.000',
         "Weights renormalise over the methods with a value"),
        ("target_pos", "Target price is positive (Valuation Summary target guard; 1 = no usable method)",
         f"={q(S_VAL)}!$C${vs['target_guard']}", 0.0, "=", '0',
         "A method with a non-positive value is left out; with none left there is no target and no rating"),
        ("order", "Scenario order: bear <= base <= bull (smallest step between scenario values, ₹; snapshot)",
         (f"=MIN({q(S_SCEN)}!$C${scen['target']}-{q(S_SCEN)}!$D${scen['target']},"
          f"{q(S_SCEN)}!$B${scen['target']}-{q(S_SCEN)}!$C${scen['target']})"), 0.0, ">=", F_RS,
         "Scenarios sheet, columns B-D"),
        ("snapshot", "Scenario snapshot matches the live model (Scenarios check cell, ₹)",
         f"={q(S_SCEN)}!$C${scen['check']}", f"={D['stale_tol']}", "abs<", '0.00',
         "Rebuild the model after changing inputs; the stored bull / base / bear values are from the build"),
    ]
    if q_anchored(ctx):
        items.append(("q_fy0", f"Quarterly: four {fin.year_labels[-1]} quarters vs reported annual revenue (gap, %)",
                      f"={q_cell('fy0_check')}/{q_cell('fy0_sales')}", 0.01, "abs<=", '0.00%',
                      "The FY1 anchor adds last year's remaining quarters, so they must add up to the year"))
    if rb_provided(ctx):
        from ..revenue_build import BASE_YEAR_TOLERANCE

        bi = ctx.fin.years.index(ctx.drivers.revenue_build.base_year)
        items.append(("rb_gap", f"Revenue build: segments vs reported revenue in {fin.year_labels[bi]} (reconciling "
                                "item / reported revenue)",
                      f"={q(S_RB)}!{c(bi)}{ctx.r(S_RB, 'gap')}", BASE_YEAR_TOLERANCE, "abs<=", '0.00%',
                      "A smaller gap is carried as a reconciling line at its base-year share of the segments"))
    cogs = f"Drivers!$C${ctx.drow['cogs_pct']}"
    items += [
        ("a_growth", "Long-run revenue growth anchor between its floor (terminal growth) and cap",
         f"=Drivers!$C${A['a_growth']}", f"=Drivers!$C${A['a_cap']}", "anchor", F_PCT,
         "Drivers anchor block; the limit column shows the cap"),
        ("a_margin", "Long-run EBITDA margin anchor at most the gross margin (1 - COGS driver)",
         f"=Drivers!$C${A['a_margin']}", f"=1-{cogs}", "<=", F_PCT, "Drivers anchor block"),
    ]
    R, _first, r = write_check_table(
        ws, pal, items, R, tests={"anchor": lambda r: (f"AND(ROUND(B{r},9)>=ROUND(Drivers!$C${A['a_floor']},9),"
                                                         f"ROUND(B{r},9)<=ROUND(C{r},9))")})

    # credibility items
    r += 2
    _head_row(ws, r, ["Credibility item", "Value", "Limit", "Status", "Note"], pal)
    r += 1
    R["tv"] = r
    ws.cell(r, 1, "Terminal value share of DCF enterprise value")
    _put(ws, r, 2, f"={q(S_DCF)}!$C${dcf['tv_share']}", '0%')
    mark_input(_put(ws, r, 3, float(cfg["checks"]["tv_share_max"]), '0%'))
    _put(ws, r, 4, f'=IF(B{r}<=C{r},"within limit","above limit")', None, bold=True)
    ws.cell(r, 5, f"Flag {flag_title('TV_SHARE_HIGH')} (TV_SHARE_HIGH) above the limit").font = Font(size=9, color=GREY)
    r += 1
    R["rev"] = r
    ws.cell(r, 1, "Reverse-DCF snapshot (valid for the build scenario)")
    _put(ws, r, 4, f"={q(S_SCEN)}!$C${scen['rev_status']}", None, bold=True)
    ws.cell(r, 5, "Scenarios sheet; switching Drivers!C4 makes it stale by design").font = Font(size=9, color=GREY)
    r += 2
    r = write_flag_blocks(
        ws, ctx, r, R, "Earnings quality and governance of the company (cash conversion, receivable days, promoter "
                       "stake, other income, promoter pledge when supplied); not part of MODEL CHECKS")
    if rb_provided(ctx):
        from ..revenue_build import reconciliation_lints

        rb = ctx.drivers.revenue_build
        recon_lints = list(reconciliation_lints(rb))
        for msg in rb.lint:
            if msg.startswith(("Revenue build history:", "Revenue build currency check:",
                               "Revenue build level check:")) and msg not in recon_lints:
                recon_lints.append(msg)
        if recon_lints:
            r = _write_reconciliation_lints(ws, ctx, r, R, recon_lints)
    if getattr(ctx, "consensus", None) and S_AI in wb.sheetnames:
        write_company_documents(wb[S_AI], ctx)
    ctx.rows[S_CHK] = R
    ctx.refs["model_checks"] = f"{q(S_CHK)}!$D${R['master']}"
    ctx.refs["flag_status"] = f"{q(S_CHK)}!$D${R['flags']}"
    ctx.refs["company_flag_status"] = f"{q(S_CHK)}!$D${R['company_flags']}"
    ws.freeze_panes = "A5"
    ws.sheet_view.showGridLines = False


def write_check_table(ws, pal, items, R: Dict[str, int], tests=None, start: int = 4):
    """The integrity-check table (head row on ``start``) and the MODEL CHECKS master cell below it. ``items``:
    (key, label, value formula, limit, operator, number format, note); a numeric limit is an input cell. ``tests``
    adds operators: name -> function(row) returning the Excel test. Returns (R, first check row, master row)."""
    ok = f'"{CHECK_STATUS_OK}","FAIL"'
    _head_row(ws, start, ["Integrity check", "Value", "Limit", "Status", "Note"], pal)
    r = start + 1
    for key, lab, val, lim, op, fmt, note in items:
        R[key] = r
        ws.cell(r, 1, lab)
        _put(ws, r, 2, val, fmt)
        lc = _put(ws, r, 3, lim, fmt)
        if not isinstance(lim, str):
            mark_input(lc)
        std = {"<=": f"B{r}<=C{r}", ">=": f"ROUND(B{r},9)>=C{r}", "=": f"ABS(B{r}-C{r})<0.000001",
               "abs<": f"ABS(B{r})<C{r}", "abs<=": f"ABS(B{r})<=C{r}"}
        test = tests[op](r) if tests and op in tests else std[op]
        _put(ws, r, 4, f"=IF(ISNUMBER(B{r}),IF({test},{ok}),\"FAIL\")", None, bold=True)
        ws.cell(r, 5, note).font = Font(size=9, color=GREY)
        r += 1
    first, lastr = start + 1, r - 1
    r += 1
    R["master"] = r
    ws.cell(r, 1, "MODEL CHECKS").font = Font(bold=True, size=12)
    nfail = f'COUNTIF(D{first}:D{lastr},"FAIL")'
    _put(ws, r, 4, f'=IF({nfail}=0,"{CHECK_STATUS_OK}","FAIL: "&{nfail}&IF({nfail}=1," check"," checks"))', None,
         bold=True)
    for col in range(1, 5):
        ws.cell(r, col).fill = _fill(pal.light)
    ws.conditional_formatting.add(f"D{first}:D{r}", FormulaRule(formula=[f'LEFT(D{first},4)="FAIL"'],
                                                                font=Font(color="9C0006", bold=True),
                                                                fill=_fill("FFC7CE")))
    ws.conditional_formatting.add(f"D{first}:D{r}", FormulaRule(formula=[f'D{first}="{CHECK_STATUS_OK}"'],
                                                                font=Font(color="006100", bold=True),
                                                                fill=_fill("C6EFCE")))
    return R, first, r


def write_flag_blocks(ws, ctx: Ctx, r: int, R: Dict[str, int], company_note: str) -> int:
    """Two blocks of flags (static text, at build): the model family, then the company family, each with its
    high / awaiting-response count. Neither feeds the MODEL CHECKS master cell; they need the analyst's answer, not
    a model fix. Returns the next free row."""
    pal = ctx.palette
    resp = ctx.flag_responses or {}
    blocks = (("flags", "Model credibility flags (at build)", model_flags(ctx.flags)),
              ("company_flags", f"{CATEGORY_TITLES[COMPANY]} (at build)", company_flags(ctx.flags)))
    for key, heading, family in blocks:
        flags = [fl for fl in family if fl.severity in ("high", "medium")]
        hi = [fl for fl in flags if fl.severity == "high"]
        waiting = [fl for fl in hi if fl.code not in resp]
        R[key] = r
        ws.cell(r, 1, heading).font = Font(bold=True)
        ws.cell(r, 4, (f"{len(hi)} high, {len(waiting)} awaiting response" if hi else "no high flags")).font = \
            Font(bold=True, color="C00000" if waiting else BLACK)
        if key == "company_flags":
            ws.cell(r, 5, company_note).font = Font(size=9, color=GREY)
        r += 1
        _head_row(ws, r, ["Flag", "Severity", "Code", "Status", "Message"], pal)
        for fl in flags:
            r += 1
            ws.cell(r, 1, flag_title(fl.code)).font = Font(bold=fl.severity == "high")
            ws.cell(r, 2, fl.severity.upper())
            ws.cell(r, 3, fl.code).font = Font(size=8, color=GREY)
            st = ("answered" if fl.code in resp else "awaiting response") if fl.severity == "high" else "note"
            ws.cell(r, 4, st).font = Font(bold=st == "awaiting response", color="C00000" if st == "awaiting response"
                                          else BLACK)
            ws.cell(r, 5, fl.message).font = Font(size=9)
        if not flags:
            r += 1
            ws.cell(r, 1, "None.").font = Font(size=9, color=GREY)
        r += 2
    return r


def _write_reconciliation_lints(ws, ctx: Ctx, r: int, R: Dict[str, int], lints: List[str]) -> int:
    """Advisory Step-5 revenue-build reconciliation lints below the flag blocks (never alters MODEL CHECKS)."""
    pal = ctx.palette
    R["rb_recon_lints"] = r
    ws.cell(r, 1, "REVENUE BUILD RECONCILIATION LINTS (advisory)").font = Font(bold=True)
    ws.cell(r, 4, f"{len(lints)} advisory").font = Font(bold=True, color=GREY)
    ws.cell(r, 5, "Historical KPI growth vs segment revenue growth and currency / level checks; advisory only, "
                  "not part of MODEL CHECKS").font = Font(size=9, color=GREY)
    r += 1
    _head_row(ws, r, ["Lint", "Severity", "Code", "Status", "Message"], pal)
    for msg in lints:
        r += 1
        if "KPIs differs from reported segment revenue growth" in msg:
            title, code = "Historical KPI growth vs segment revenue growth", "RB_HISTORY_KPI_GAP"
        elif "currency check:" in msg:
            title, code = "US$ revenue x USD/INR vs rupee revenue", "RB_FX_REVENUE_GAP"
        elif "level check:" in msg:
            title, code = "Segment volume x realisation vs revenue", "RB_LEVEL_REVENUE_GAP"
        else:
            title, code = "Historical KPI roll-forward reconciliation", "RB_HISTORY_ROLL_GAP"
        ws.cell(r, 1, title)
        ws.cell(r, 2, "ADVISORY")
        ws.cell(r, 3, code).font = Font(size=8, color=GREY)
        ws.cell(r, 4, "advisory").font = Font(color=GREY)
        c = ws.cell(r, 5, msg)
        c.font = Font(size=9)
        c.alignment = Alignment(wrap_text=True)
    return r + 2
