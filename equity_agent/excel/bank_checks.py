"""Lender Checks sheet and Cover Page (written last, so their values link to the model)."""
from __future__ import annotations

from datetime import date
from typing import Dict

from openpyxl.styles import Font

from ..checks import flag_title
from ..bank.data import KIND_LABELS

from .base import (F_EPS, F_NUM, F_PCT, F_RS, F_X1, GREY, S_BS, S_CALC, S_CHK, S_COVER, S_DRV, S_SCEN, S_VAL, _head_row,
                   _put, _title, mark_input, q)
from .bank_base import LENDER_NAMED_RANGES, S_BB, S_CAP, S_RI, BankCtx
from .checks import write_check_table, write_flag_blocks
from .cover import cover_contents, cover_flags_and_warnings, cover_frame, cover_lines, cover_rows


def write_bank_checks(wb, ctx: BankCtx):
    """Integrity checks (live) with the MODEL CHECKS master cell, credibility items, then the flags by family with
    their response status. Only the integrity checks set the master status."""
    ws = wb.create_sheet(S_CHK)
    pal, fin, n, D, cfg = ctx.palette, ctx.fin, ctx.n_act, ctx.drv, ctx.cfg
    _title(ws, f"{fin.name} - Model checks",
           "Integrity checks recalculate with the model; MODEL CHECKS is OK only when every one passes (it is shown on "
           "the Cover). Amounts in ₹ Cr. Credibility items below need the analyst's judgement and do not change it.",
           pal)
    for col, w in zip("ABCDE", (66, 14, 14, 16, 90)):
        ws.column_dimensions[col].width = w
    R: Dict[str, int] = {}
    absmax = lambda x: f"MAX(MAX({x}),-MIN({x}))"
    scen, vs, A, ri = ctx.rows[S_SCEN], ctx.rows[S_VAL], ctx.rows[S_DRV], ctx.rows[S_RI]
    last = ctx.n_all - 1
    items = [
        ("bal", "Forecast balance sheet balances (largest |total assets - liabilities and net worth|, ₹ Cr)",
         "=" + absmax(ctx.rng(S_BS, "balance_check", n, last)), 0.01, "<=", '#,##0.00',
         "Every forecast year. Funding (deposits + borrowings) is the balancing item, so this guards the wiring"),
        ("bal_rep", "Reported balance sheets add up (largest gap: assets vs liabilities, and vs the asset lines, ₹ Cr)",
         f"=MAX({absmax(ctx.rng(S_BS, 'balance_check', 0, n - 1))},{absmax(ctx.rng(S_BS, 'asset_check', 0, n - 1))})",
         2.0, "<=", '#,##0.0', "Every reported year. Limit: Screener rounds each line to 1 Cr (input cell)"),
        ("weights", "Target weights used sum to 1", f"=SUM({q(S_VAL)}!$D${vs['m_ri']}:$D${vs['m_pe']})", 1.0, "=",
         '0.000', "Weights renormalise over the methods with a value"),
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
        ("leverage", "Forecast leverage inside the bound (highest total assets / net worth of the forecast, x)",
         f"=MAX({ctx.rng(S_CAP, 'leverage', n, last)})", f"={ctx.refs['lev_limit']}", "<=", F_X1,
         "Capital & Returns sheet. Above the bound the growth assumed needs equity the forecast does not issue "
         f"(flag {flag_title('FORECAST_LEVERAGE')}); the active scenario is tested"),
        ("ke_g", "Cost of equity above terminal growth (Ke - g, active scenario)",
         f"={ctx.refs['ke']}-{ctx.refs['g']}", f"={D['min_spread']}", ">=", F_PCT,
         "Terminal growth is capped at the cost of equity - the minimum spread (Drivers input block)"),
        ("a_growth", "Long-run growth in total assets between its floor (terminal growth) and cap",
         f"=Drivers!$C${A['a_growth']}", f"=Drivers!$C${A['a_cap']}", "anchor", F_PCT,
         "Drivers anchor block; the limit column shows the cap"),
    ]
    tests = {"anchor": lambda r: (f"AND(ROUND(B{r},9)>=ROUND(Drivers!$C${A['a_floor']},9),"
                                  f"ROUND(B{r},9)<=ROUND(C{r},9))")}
    if ctx.build is not None:
        bb = ctx.rows[S_BB]
        cell = lambda key: f"{q(S_BB)}!$B${bb[key]}"
        items += [
            ("bb_calib", f"Bank build: NIM calibration inside its band ({ctx.build.base_year})",
             f"={cell('calibration')}", f"={cell('calib_hi')}", "calib", '0.000',
             "Reported net interest income / (NIM x average total assets); the limit column shows the upper limit"),
            ("bb_ppop", f"Bank build: pre-provision profit ties to the reported figures ({ctx.build.base_year}, gap)",
             f"={cell('ppop_gap')}", f"={cell('ppop_tol')}", "abs<=", '0.00%', "Bank Build sheet, reconciliation"),
            ("bb_share", "Bank build: advances / total assets inside its band",
             f"={ctx.cell(S_BB, 'adv_share', n - 1)}", f"={cell('share_hi')}", "share", '0.0%',
             "The limit column shows the upper limit"),
        ]
        tests["calib"] = lambda r: f"AND(B{r}>={cell('calib_lo')},B{r}<=C{r})"
        tests["share"] = lambda r: f"AND(B{r}>={cell('share_lo')},B{r}<=C{r})"
    R, _first, r = write_check_table(ws, pal, items, R, tests=tests)

    # credibility items (need judgement; not part of MODEL CHECKS)
    r += 2
    _head_row(ws, r, ["Credibility item", "Value", "Limit", "Status", "Note"], pal)
    rib = lambda key: f"{q(S_RI)}!$B${ri[key]}"
    r += 1
    R["tv"] = r
    ws.cell(r, 1, "Terminal value share of the residual-income equity value")
    _put(ws, r, 2, f"={rib('tv_share')}", '0%')
    ws.cell(r, 5, "Residual Income sheet; the rest is net worth and ten years of residual income").font = \
        Font(size=9, color=GREY)
    r += 1
    R["ri_mult"] = r
    pb, pe, ri12 = ctx.refs["pb_value"], ctx.refs["pe_value"], rib("v_12m")
    ws.cell(r, 1, "Residual income value vs the average of the price to book and P/E values (larger / smaller, x)")
    _put(ws, r, 2, f'=IF(COUNT({pb},{pe})=0,"n/a",IF({ri12}<=0,"not positive",MAX({ri12},AVERAGE({pb},{pe}))'
                   f'/MIN({ri12},AVERAGE({pb},{pe}))))', '0.00"x"')
    mark_input(_put(ws, r, 3, float(cfg["bank"]["checks"]["ri_multiples_ratio_max"]), '0.00"x"'))
    _put(ws, r, 4, f'=IF(ISNUMBER(B{r}),IF(B{r}<=C{r},"within limit","above limit"),B{r})', None, bold=True)
    ws.cell(r, 5, f"Flag {flag_title('RI_MULTIPLES_DIVERGENCE')} (RI_MULTIPLES_DIVERGENCE) above the limit or when "
                  "the residual-income value is not positive").font = Font(size=9, color=GREY)
    if "pc_status" in vs:
        r += 1
        R["peer"] = r
        ws.cell(r, 1, "Company base P/B / ROE-adjusted peer P/B (Valuation Summary section 4)")
        _put(ws, r, 2, f"={q(S_VAL)}!$C${vs['pc_ratio']}", '0.00"x"')
        _put(ws, r, 3, f"={q(S_VAL)}!$C${vs['pc_max']}", '0.00"x"')
        _put(ws, r, 4, f"={q(S_VAL)}!$C${vs['pc_status']}", None, bold=True)
        ws.cell(r, 5, f"Flag {flag_title('PB_PEER_DIVERGENCE')} (PB_PEER_DIVERGENCE) outside the band").font = \
            Font(size=9, color=GREY)
    r += 1
    R["sens"] = r
    ws.cell(r, 1, "Sensitivity snapshot (valid for the build scenario)")
    _put(ws, r, 4, f"={q(S_SCEN)}!$C${scen['sens_status']}", None, bold=True)
    ws.cell(r, 5, "Scenarios sheet; switching Drivers!C4 makes it stale by design").font = Font(size=9, color=GREY)
    if ctx.monte_carlo is not None and "mc_status" in ctx.refs:
        r += 1
        R["mc"] = r
        ws.cell(r, 1, "Monte Carlo snapshot (valid for the build scenario and price)")
        _put(ws, r, 4, f"={ctx.refs['mc_status']}", None, bold=True)
        ws.cell(r, 5, "Monte Carlo sheet; changing an input or Drivers!C4 makes it stale by design").font = \
            Font(size=9, color=GREY)
    r += 2
    write_flag_blocks(ws, ctx, r, R, "Returns, asset quality and governance of the lender (ROE below the cost of "
                                     "equity at a premium to book, gross NPA rising, promoter stake, promoter pledge "
                                     "when supplied); not part of MODEL CHECKS")
    ctx.rows[S_CHK] = R
    ctx.refs["model_checks"] = f"{q(S_CHK)}!$D${R['master']}"
    ctx.refs["flag_status"] = f"{q(S_CHK)}!$D${R['flags']}"
    ctx.refs["company_flag_status"] = f"{q(S_CHK)}!$D${R['company_flags']}"
    ws.freeze_panes = "A5"
    ws.sheet_view.showGridLines = False


def write_bank_cover(wb, ctx: BankCtx):
    """Summary with live links: price, target, upside, rating, model checks, flag status; then the data sources,
    the contents, how to read the model, the flags and the warnings."""
    ws = wb[S_COVER]
    pal, fin, val, D = ctx.palette, ctx.fin, ctx.val, ctx.drv
    cover_frame(ws, ctx)
    res = ctx.res
    npa = f"; quarterly NPA percentages from the {fin.npa_view} page" if fin.npa_view else ""
    info = [
        ("Model date", date.today().isoformat()),
        ("Company type", f"{KIND_LABELS[fin.kind]} ({res.classification.basis})" if res is not None
         else KIND_LABELS[fin.kind]),
        ("Data source", f"Screener.in ({fin.view}{npa}), fetched {fin.fetched_at} - {fin.source_url}"),
        ("Price data", "yfinance (beta, price history) - " + (val.beta_source or "")),
        ("Forecast basis", "Bank build: sourced loan growth, net interest margin, cost to income and credit cost"
         if ctx.build is not None else "Automatic core: growth in total assets and three ratios to average total "
                                       "assets (operating costs and provisions are one combined expense ratio)"),
        ("Valued on", "Standalone figures + subsidiaries (sourced sum of the parts)" if ctx.group is not None
         else f"{fin.view.capitalize()} figures"),
        ("Units", "₹ crore unless stated; per-share values in ₹"),
        ("Fiscal years", f"FY{fin.years[0] % 100:02d}A - FY{fin.years[-1] % 100:02d}A reported, "
                         f"{ctx.forecast.year_labels[0]} - {ctx.forecast.year_labels[-1]} forecast, then "
                         f"{len(val.years) - ctx.n_fc} fade years"),
        ("Current price (₹)", f"={D['price']}", F_EPS),
        ("Price date", ctx.snapshot.price_date if ctx.snapshot is not None else "n/a"),
        ("52-week high / low (₹)", (f"{ctx.snapshot.high_52:,.0f} / {ctx.snapshot.low_52:,.0f}"
                                    if ctx.snapshot is not None and ctx.snapshot.high_52 else "n/a")),
        ("Market cap (₹ Cr)", f"={D['mcap']}", F_NUM),
        ("Scenario (Drivers!C4)", "=Drivers!$D$4"),
        ("Cost of equity", f"={ctx.refs['ke']}", '0.0%'),
        ("Residual income value, 12 months (₹)", f"={ctx.refs['ri_12m']}", F_EPS),
        ("Price to book value (₹)", f"={ctx.refs['pb_value']}", F_EPS),
        ("P/E value (₹)", f"={ctx.refs['pe_value']}", F_EPS),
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
    r = cover_contents(ws, r + 1, [name for name in wb.sheetnames if name not in (S_COVER, S_CALC)], pal)
    r += 2
    ws.cell(r, 2, "How to read this model").font = Font(size=13, bold=True, color=pal.dark)
    notes = [
        "Yellow cells are inputs you can edit; orange cells are sourced analyst inputs; blue numbers are reported "
        "figures; black numbers are formulas.",
        "Sheets are protected without a password so formulas are not overwritten by accident (Review > Unprotect "
        "Sheet to edit them). Long row definitions are in cell comments.",
        "Named cells: " + ", ".join(LENDER_NAMED_RANGES) + " (Formulas > Name Manager).",
        "Change the scenario in Drivers!C4 (1 Base, 2 Bull, 3 Bear). Only forecast years and the valuation change.",
        "A lender is valued on equity: residual income (profit above the cost of equity on net worth), price to "
        "book and P/E. There is no enterprise value, WACC or free cash flow: deposits and borrowings are the raw "
        "material of the business.",
        "Stored values (grey, Scenarios sheet): the bull / base / bear snapshot and the sensitivity grids; their "
        "status cells say when they are stale.",
        "This is an educational model, not investment advice.",
    ]
    r = cover_lines(ws, r, notes)
    warnings = list(ctx.warnings) if ctx.warnings is not None else (
        list(fin.warnings) + list(ctx.drivers.notes) + list(val.warnings))
    cover_flags_and_warnings(ws, r, ctx.flags, warnings)
