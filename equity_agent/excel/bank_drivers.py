"""Lender Drivers sheet: scenario switch, driver table with one cell per forecast year, valuation inputs, scenario
valuation inputs and the long-run anchor block (``docs/upgrade/bank-model.md`` section 3)."""
from __future__ import annotations

from datetime import date
from typing import List

from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from ..bank.drivers import CLAMPS
from ..valuation import SHARE_BAND, fy1_end_date, min_spread

from .base import (BLACK, BLUE, BUILD_FILL, F_DATE, F_EPS, F_NUM, F_PCT, F_X, F_X1, GREY, LABEL_MAX, READONLY_INPUTS,
                   S_BS, S_DRV, S_IS, S_VAL, YEAR_COL0, _fill, _head_row, _label, _put, _section, _title, mark_input, q)
from .bank_base import S_BB, S_CAP, BankCtx, window
from .bank_statements import F_PCT2, q_ref

SC_KEYS = ["sc_head", "sc_ke", "sc_pb", "sc_pe"]
RATIO_KEYS = ("nii_ratio", "other_income_ratio", "expense_ratio")
RATIO_NAMES = {"nii_ratio": "Net interest income / average total assets",
               "other_income_ratio": "Other income / average total assets",
               "expense_ratio": "Combined expense ratio"}
BUILD_ROWS = {"asset_growth": "loan_growth", "nii_ratio": "nii_ratio", "cost_to_income": "cost_to_income"}


def _fmt(ctx: BankCtx, key: str) -> str:
    if key in RATIO_KEYS or key in ("minority_pct", "other_liab_share", "investment_share", "fixed_asset_share"):
        return F_PCT2
    return {"pct": F_PCT, "x": F_X}.get(ctx.drivers.items[key].unit, '0.0')


def _inputs(ctx: BankCtx) -> list:
    """(key, label, value or a function returning a formula, number format, note) of the input block."""
    cfg, val, fin = ctx.cfg, ctx.val, ctx.fin
    bk = cfg["bank"]
    sc, an, lv = bk["scenarios"], bk["anchors"], bk["leverage"]
    w = val.weights_config
    ai = ctx.res.analyst if ctx.res is not None else None
    g_sourced = ai is not None and ai.terminal_growth is not None
    g_input = ai.terminal_growth if g_sourced else cfg["terminal_growth"]
    g_note = ("Analyst input (analyst_inputs.json terminal.growth)" if g_sourced
              else cfg.get("terminal_growth_source", ""))
    beta_note = val.beta_source + (f" (raw regression beta {val.beta_raw:.2f})" if val.beta_raw is not None else "")
    D = ctx.drv
    fy1 = ctx.forecast.year_labels[0]
    pct = sc["expense_percentiles"]
    rows = [
        ("rf", "Risk-free rate (INR)", cfg["risk_free_rate"], F_PCT, cfg.get("risk_free_source", "")),
        ("erp", "Equity risk premium (India)", cfg["equity_risk_premium"], F_PCT,
         cfg.get("equity_risk_premium_source", "")),
        ("beta", "Beta (Blume-adjusted regression vs Nifty 50)", val.beta, '0.00', beta_note),
        ("g", "Terminal growth", g_input, F_PCT, g_note),
        ("w_ri", "Target weight: residual income", w.get("residual_income", 0.0), '0%',
         f"config bank.target_weights.{fin.kind}; renormalised over the methods with a value"),
        ("w_pb", "Target weight: price to book vs own history", w.get("pb", 0.0), '0%', ""),
        ("w_pe", "Target weight: P/E vs own history", w.get("pe", 0.0), '0%', ""),
        ("ntm_w", f"Share of {fy1} after the valuation date (weight of {fy1} in next-12-month figures)",
         lambda: f"=MIN(1,IF({D['vdate']}>={D['fy1_end']},0,YEARFRAC({D['vdate']},{D['fy1_end']},3)))", '0.0000',
         "YEARFRAC(valuation date, FY1 end, actual/365); also the stub of the roll-forward of the residual-income value"),
        ("div_yield", "Dividend yield", val.dividend_yield, '0.00%',
         "Screener.in; used for the roll-forward and the expected total return"),
        ("fade_years", "Fade years (structural, read-only)", int(cfg.get("fade_years", 5)), '0',
         "Sets the number of fade columns on the Residual Income sheet: change fade_years in config/market.json and "
         "rebuild"),
        ("price", "Current share price (₹)", fin.price, F_EPS,
         (f"{ctx.snapshot.price_source}; price date {ctx.snapshot.price_date}" if ctx.snapshot is not None
          else f"Screener.in price, fetched {fin.fetched_at}")),
        ("mcap", "Market capitalisation (₹ Cr)", fin.market_cap, F_NUM, "Screener.in"),
        ("glide_to", "Path drivers reach the long-run anchor in forecast year", int(an["glide_to_year"]), '0',
         "Straight line from FY1; config bank.anchors.glide_to_year"),
        ("growth_cap", "Cap on the long-run growth in total assets", float(an["growth_cap"]), F_PCT,
         "config bank.anchors.growth_cap; the floor is terminal growth"),
        ("growth_off", "Scenario offset: growth in total assets (bull +, bear -)", float(sc["asset_growth_offset"]),
         F_PCT, "config bank.scenarios"),
        ("spread_share", "Scenario offset: NII ratio, share of its median (+ / -)",
         float(sc["spread_offset_share"]), F_PCT, "config bank.scenarios.spread_offset_share"),
        ("pct_bull", "Expense ratio, bull: percentile of the anchor window", float(pct["bull"]), '0%',
         "config bank.scenarios.expense_percentiles (Excel PERCENTILE, inclusive)"),
        ("pct_bear", "Expense ratio, bear: percentile of the anchor window", float(pct["bear"]), '0%', ""),
    ]
    if ctx.build is not None:
        rows.append(("ci_off", "Scenario offset: cost to income (bull -, bear +)", float(sc["cost_to_income_offset"]),
                     F_PCT, "config bank.scenarios.cost_to_income_offset (bank build)"))
    rows += [
        ("lev_headroom", "Leverage bound: headroom on the own highest leverage", float(lv["headroom"]), F_PCT,
         "config bank.leverage (Capital & Returns sheet)"),
        ("lev_ceiling", "Leverage bound: absolute ceiling (x)", float(lv["ceiling"][fin.kind]), F_X1,
         f"config bank.leverage.ceiling.{fin.kind}"),
        ("vdate", "Valuation date", date.fromisoformat(val.valuation_date), F_DATE,
         "Run date unless config valuation_date is set"),
        ("fy1_end", f"End of {fy1} (first forecast year; read-only)", fy1_end_date(fin), F_DATE,
         f"Fiscal year ends in {fin.period_labels[-1][:3]}"),
        ("min_spread", "Minimum cost of equity - terminal growth spread", min_spread(cfg), F_PCT,
         "Terminal growth <= cost of equity - spread; config min_wacc_g_spread"),
    ] + [(f"rating_{j}", f"Rating threshold: {label} when expected total return >=", float(t), F_PCT,
          "config/market.json rating_thresholds" + (f"; below the last threshold: {cfg.get('rating_floor', 'SELL')}"
                                                    if j == len(cfg["rating_thresholds"]) - 1 else ""))
         for j, (t, label) in enumerate(cfg["rating_thresholds"])] + [
        ("share_lo", "History share count: profit / EPS used above (x today's)", SHARE_BAND[0],
         F_X, "P/B and P/E history: else today's count (Valuation Summary sections 1 and 2)"),
        ("share_hi", "History share count: profit / EPS used below (x today's)", SHARE_BAND[1],
         F_X, ""),
        ("stale_tol", "Snapshot check tolerance (₹ per share)", 0.01, '0.00',
         "Scenarios sheet: a live value further than this from its stored value is STALE"),
    ]
    return rows


def _anchor_keys(ctx: BankCtx) -> List:
    keys: List = [("h_anchor",), "a_g_med", "a_g_rec", "a_floor", "a_cap", "a_growth", "a_hy_ta", "a_g_start",
                  "a_g_scale", "a_aa1"]
    for key in RATIO_KEYS:
        keys += [None, (f"h_{key}",), f"a_{key}_med"]
        if key == "expense_ratio":
            keys += [f"a_{key}_p25", f"a_{key}_p75"]
        keys += [f"a_{key}_rec", f"a_{key}_lr", f"a_{key}_start", f"a_{key}_scale"]
    return keys + [None, "method"]


def drivers_layout(ctx: BankCtx) -> None:
    """Row numbers and cell references of the Drivers sheet (``ctx.drow``, ``ctx.drv``, ``ctx.rows[S_DRV]``); runs
    before any sheet is written, so every sheet can link to the drivers."""
    from .base import _layout

    r = 7
    for key in ctx.drivers.order:
        if key in ctx.drivers.items:
            ctx.drow[key] = r
            ctx.drv[key] = f"Drivers!$F${r}"
            r += 1
    r_inputs0 = r + 2
    inputs = _inputs(ctx)
    for j, (key, *_rest) in enumerate(inputs):
        ctx.drv[key] = f"Drivers!$C${r_inputs0 + j}"
    r_shares = r_inputs0 + len(inputs)
    ctx.drv["shares"] = f"Drivers!$C${r_shares}"
    r_sc0 = r_shares + 3
    for j, key in enumerate(SC_KEYS, r_sc0 + 1):
        ctx.drow[key] = j
    for key, ref in (("ke_off", "sc_ke"), ("pb_mult", "sc_pb"), ("pe_mult", "sc_pe")):
        ctx.drv[key] = f"Drivers!$F${ctx.drow[ref]}"
    rows = _layout(_anchor_keys(ctx), start=r_sc0 + len(SC_KEYS) + 3)
    rows.update({"inputs0": r_inputs0, "shares": r_shares, "sc0": r_sc0})
    ctx.rows[S_DRV] = rows


def write_bank_drivers(wb, ctx: BankCtx):
    ws = wb.create_sheet(S_DRV)
    pal, fin, n, d = ctx.palette, ctx.fin, ctx.n_act, ctx.drivers
    an = d.bank_anchors
    A, drow, D = ctx.rows[S_DRV], ctx.drow, ctx.drv
    nf = ctx.n_fc
    _title(ws, f"{fin.name} - Forecast Drivers & Valuation Inputs",
           f"History = {len(d.window_years)}-year figures; long-run anchors from {an.years[0]}-{an.years[-1]} (rows "
           "below the inputs). Growth in total assets and the three ratios to average total assets run from FY1 to "
           "their anchors. Yellow cells are inputs you can edit; orange cells are sourced analyst inputs; other "
           "cells are protected (no password).", pal)
    ws.column_dimensions["A"].width = LABEL_MAX
    ws["A5"] = "₹ Cr unless stated; rates as % (decimals)"
    ws["A5"].font = Font(size=9, italic=True, color=GREY)
    for c, w in zip("BCDEF", (12, 11, 11, 11, 11)):
        ws.column_dimensions[c].width = w
    for t in range(nf):
        ws.column_dimensions[get_column_letter(YEAR_COL0 + t)].width = 10
    basis_col = YEAR_COL0 + nf
    ws.column_dimensions[get_column_letter(basis_col)].width = 80
    ws["A4"] = "Scenario (1 = Base, 2 = Bull, 3 = Bear)"
    ws["A4"].font = Font(bold=True)
    ws["C4"] = 1
    mark_input(ws["C4"], bold=True)
    ws["C4"].alignment = Alignment(horizontal="center")
    ws["D4"] = '=CHOOSE($C$4,"Base","Bull","Bear")'
    ws["D4"].font = Font(bold=True)
    dv = DataValidation(type="list", formula1='"1,2,3"', allow_blank=False)
    ws.add_data_validation(dv)
    dv.add("C4")
    _head_row(ws, 6, ["Driver", "Historical", "Base", "Bull", "Bear", "Active"] + ctx.forecast.year_labels + ["Basis"],
              pal)
    note = lambda r, text: setattr(ws.cell(r, basis_col, text), "font", Font(size=9, color=GREY))
    C = lambda k: f"$C${A[k]}"
    last = n - 1
    bs = lambda key, i: ctx.cell(S_BS, key, i)
    is_ = lambda key, i: ctx.cell(S_IS, key, i)
    cap = lambda key, i: ctx.cell(S_CAP, key, i)
    win = window(ctx)
    L = fin.lines

    def history(key: str):
        """The 'Historical' cell as a formula over the statement sheets, as in ``build_bank_drivers``."""
        idx = win["recent"]
        if key == "asset_growth":
            return f"={C('a_g_rec')}"
        if key in RATIO_KEYS:
            return f"={C(f'a_{key}_rec')}"
        if key == "tax_rate":
            terms = [cap("tax_rate_adj", k) for k in idx if L["pbt"][k] - L["exceptional_items"][k] > 0]
            return f"=MEDIAN({','.join(terms)})" if terms else None
        if key == "minority_pct":
            terms = [cap("minority_pct", k) for k in idx if L["net_profit"][k] > 0]
            return f"=AVERAGE({','.join(terms)})" if terms else None
        if key == "dividend_payout":
            return f"=AVERAGE({ctx.rng(S_IS, 'dividend_payout', idx[0], idx[-1])})"
        if key == "other_liab_share":
            return f"={bs('other_liabilities', last)}/{bs('total_assets', last)}"
        if key == "deposit_share":
            return f"=IF({bs('funding', last)}>0,{bs('deposits', last)}/{bs('funding', last)},0)"
        if key == "investment_share":
            return f"={bs('investments', last)}/{bs('total_assets', last)}"
        if key == "fixed_asset_share":
            return f"=({bs('fixed_assets', last)}+{bs('cwip', last)})/{bs('total_assets', last)}"
        if key == "cost_to_income":
            return f"={ctx.cell(S_BB, 'cost_to_income', last)}"
        return None

    for key in d.order:
        if key not in d.items:
            continue
        item = d.items[key]
        r = drow[key]
        fmt = _fmt(ctx, key)
        cell = _label(ws, r, 1, item.label)
        if isinstance(cell.value, str) and cell.value.endswith(":"):  # a label cut at its definition
            cell.value = cell.value[:-1]
        hist = history(key)
        if hist is not None:
            h = ws.cell(r, 2, hist)
            h.number_format = fmt
            h.font = Font(color=GREY)
        # base / bull / bear
        if key == "asset_growth":
            base, bull, bear = f"={C('a_growth')}", f"=C{r}+{D['growth_off']}", f"=C{r}-{D['growth_off']}"
        elif key == "nii_ratio":
            off = f"{D['spread_share']}*{C('a_nii_ratio_med')}"
            base, bull, bear = f"={C('a_nii_ratio_lr')}", f"=C{r}+{off}", f"=C{r}-{off}"
        elif key == "other_income_ratio":
            base, bull, bear = f"={C('a_other_income_ratio_lr')}", f"=C{r}", f"=C{r}"
        elif key == "expense_ratio":
            med = C("a_expense_ratio_med")
            base = f"={C('a_expense_ratio_lr')}"
            bull, bear = f"=C{r}+({C('a_expense_ratio_p25')}-{med})", f"=C{r}+({C('a_expense_ratio_p75')}-{med})"
        elif key == "cost_to_income":
            base = f"={ctx.cell(S_BB, 'cost_to_income', ctx.n_all - 1)}"
            bull, bear = f"=C{r}-{D['ci_off']}", f"=C{r}+{D['ci_off']}"
        elif key in ("excess_return_share", "credit_cost_mult"):
            base, bull, bear = item.base, item.bull, item.bear
        else:
            base, bull, bear = item.base, f"=C{r}", f"=C{r}"
        for col, v in ((3, base), (4, bull), (5, bear)):
            cell = _put(ws, r, col, v, fmt)
            if not (isinstance(v, str) and v.startswith("=")):
                mark_input(cell)
        a = ws.cell(r, 6, f"=CHOOSE($C$4,C{r},D{r},E{r})")
        a.number_format = fmt
        a.font = Font(bold=True)
        # per-year cells
        if key != "excess_return_share":
            p = d.paths.get(key)
            for t in range(nf):
                ov = d.overrides.get(key, {}).get(t)
                if ov is not None:  # bank build: the sourced value of the year + the scenario offset
                    f = f"={ctx.cell(S_BB, BUILD_ROWS[key], n + t)}+($F${r}-$C${r})"
                elif p is not None and t == 0:
                    start, scale = ("a_g_start", "a_g_scale") if key == "asset_growth" else (f"a_{key}_start",
                                                                                            f"a_{key}_scale")
                    f = f"={C(start)}+($F${r}-$C${r})*{C(scale)}"
                elif p is not None:
                    pin = f"${get_column_letter(YEAR_COL0)}${r}"
                    span = f"({D['glide_to']}-1)"
                    f = f"={pin}+($F${r}-{pin})*IF({span}<=0,1,MIN(1,{t}/{span}))"
                else:
                    f = f"=$F${r}"
                cell = ws.cell(r, YEAR_COL0 + t, f)
                cell.number_format = fmt
                if ov is not None:
                    cell.fill = _fill(BUILD_FILL)
                    cell.comment = Comment(f"{ov.source}: Bank Build sheet + scenario offset", "equity-research-agent")
        basis = item.basis + (" (clamped)" if item.clamped else "")
        if key in d.paths and key not in d.overrides:
            basis += f"; {d.paths[key].basis}; straight line to the anchor (rows below)"
        if key in d.overrides:
            basis += f"; every forecast year from the {S_BB} sheet (green cells)"
        if key == "expense_ratio" and ctx.build is not None:
            for t in range(nf):
                ws.cell(r, YEAR_COL0 + t).font = Font(color=GREY)
        note(r, basis)

    # ---- valuation and market inputs ----------------------------------------------------------------------- #
    r = A["inputs0"] - 1
    _section(ws, r, "Valuation & market inputs", pal, 6)
    r = A["inputs0"]
    attributable = fin.shares_basis.startswith("attributable")
    readonly = set(READONLY_INPUTS) | ({"mcap"} if attributable else set())
    ai = ctx.res.analyst if ctx.res is not None else None
    for key, label, value, fmt, text in _inputs(ctx):
        _label(ws, r, 1, label)
        formula = callable(value)
        cell = ws.cell(r, 3, value() if formula else value)
        cell.number_format = fmt
        cell.font = Font(color=BLACK if formula else (GREY if key in readonly else BLUE))
        if not formula and key not in readonly:
            mark_input(cell, sourced=key == "g" and ai is not None and ai.terminal_growth is not None)
        note(r, text)
        assert D[key] == f"Drivers!$C${r}", f"{key} cell moved"
        r += 1
    assert r == A["shares"]
    if attributable:
        _label(ws, r, 1, f"Shares outstanding (Cr) = {fin.shares_basis}")
        cell = ws.cell(r, 3, f"={is_('profit_attributable', last)}/{is_('eps', last)}")
        r_mcap = int(D["mcap"].rsplit("$", 1)[1])
        ws.cell(r_mcap, 1, "Market capitalisation (₹ Cr) = shares x price")
        m = ws.cell(r_mcap, 3, f"={D['shares']}*{D['price']}")
        m.font = Font(color=BLACK)
        if fin.market_cap_reported:
            note(r_mcap, f"Screener.in market cap {fin.market_cap_reported:,.0f} Cr (rounded)")
    else:
        ws.cell(r, 1, "Shares outstanding (Cr) = market cap / price")
        cell = ws.cell(r, 3, f"={D['mcap']}/{D['price']}")
    cell.number_format = '#,##0.00'

    # ---- scenario valuation inputs ------------------------------------------------------------------------- #
    sc = ctx.cfg["bank"]["scenarios"]
    _section(ws, A["sc0"], "Scenario valuation inputs (Active = CHOOSE($C$4, base, bull, bear))", pal, 6)
    _head_row(ws, drow["sc_head"], ["Input", "", "Base", "Bull", "Bear", "Active"], pal)
    ko = sc["cost_of_equity_offset"]
    rows = [("sc_ke", "Cost of equity offset (added to the CAPM cost of equity)", 0.0, float(ko.get("bull", 0.0)),
             float(ko.get("bear", 0.0)), F_PCT, "config bank.scenarios.cost_of_equity_offset; the roll-forward rate "
                                               "keeps the base cost of equity"),
            ("sc_pb", "Price to book multiple (x): base / bull / bear (Valuation Summary)", None, None, None, F_X,
             "Base = current + reversion share x (median - current); bear = MIN(current, base - 1 SD); "
             "bull = MAX(current, base + 1 SD)"),
            ("sc_pe", "P/E multiple (x): base / bull / bear (Valuation Summary)", None, None, None, F_X1,
             "As the price to book band, on earnings excl. exceptional items")]
    for key, lab, b, u, e, fmt, text in rows:
        r = drow[key]
        _label(ws, r, 1, lab)
        for col, v in ((3, b), (4, u), (5, e)):
            if v is not None:
                cell = _put(ws, r, col, v, fmt, color=BLUE if col > 3 else BLACK)
                if col > 3:
                    mark_input(cell)
        a = ws.cell(r, 6, f"=CHOOSE($C$4,C{r},D{r},E{r})")
        a.number_format = fmt
        a.font = Font(bold=True)
        note(r, text)

    _write_anchors(ws, ctx, basis_col)
    r = A["method"] + 2
    if d.notes:
        ws.cell(r, 1, "Notes").font = Font(bold=True)
        for text in d.notes:
            r += 1
            ws.cell(r, 1, text).font = Font(size=9, color=GREY)
    ws.freeze_panes = "B7"
    ws.sheet_view.showGridLines = False


def link_scenario_multiples(wb, ctx: BankCtx):
    """Base / bull / bear multiples from the Valuation Summary (written after the Drivers sheet). A leg without a
    multiple (no price history) shows n/a and takes no weight."""
    ws, V = wb[S_DRV], ctx.rows[S_VAL]
    for row, pfx, fmt in (("sc_pb", "pb", F_X), ("sc_pe", "pe", F_X1)):
        for col, key in ((3, "base"), (4, "bull"), (5, "bear")):
            _put(ws, ctx.drow[row], col, f"={q(S_VAL)}!$C${V[f'{pfx}_{key}_used']}", fmt)


def _write_anchors(ws, ctx: BankCtx, basis_col: int):
    fin, d, pal, D = ctx.fin, ctx.drivers, ctx.palette, ctx.drv
    an = d.bank_anchors
    A = ctx.rows[S_DRV]
    n = ctx.n_act
    win = window(ctx)
    C = lambda k: f"$C${A[k]}"
    fy1 = ctx.forecast.year_labels[0]
    fy_lr = f"FY{(fin.years[-1] + an.glide_to) % 100:02d}E"
    span, w = len(win["anchor"]), len(win["recent"])
    rng = lambda key, idx: ctx.rng(S_CAP, key, idx[0], idx[-1])
    note = lambda r, text: setattr(ws.cell(r, basis_col, text), "font", Font(size=9, color=GREY))

    def put(key, label, v, fmt, bold=False, text=""):
        _label(ws, A[key], 1, label).font = Font(bold=bold)
        cell = _put(ws, A[key], 3, v, fmt, bold=bold)
        if text:
            note(A[key], text)
        return cell

    _section(ws, A["h_anchor"], f"Long-run anchors (reached in {fy_lr}) and the {fy1} start of each path: growth in "
                                "total assets", pal, 6)
    put("a_g_med", f"Median yearly growth in total assets, {an.years[0]}-{an.years[-1]} ({span} years)",
        f"=MEDIAN({rng('asset_growth', win['anchor'])})", F_PCT, text="Capital & Returns sheet")
    put("a_g_rec", f"Median yearly growth in total assets, last {w} years", f"=MEDIAN({rng('asset_growth', win['recent'])})",
        F_PCT)
    put("a_floor", "Floor: terminal growth", f"={D['g']}", F_PCT)
    put("a_cap", "Cap", f"={D['growth_cap']}", F_PCT)
    put("a_growth", f"Growth anchor ({fy_lr}) = MIN(MAX(MIN(the two medians), floor), cap) -> Base",
        f"=MIN(MAX(MIN({C('a_g_med')},{C('a_g_rec')}),{C('a_floor')}),{C('a_cap')})", F_PCT, bold=True,
        text="The lower of the two medians: a balance sheet is not assumed to re-accelerate")
    lo, hi = CLAMPS["asset_growth"]
    hy = an.half_year
    ta0 = f"{q(S_BS)}!${ctx.col(n - 1)}${ctx.r(S_BS, 'total_assets')}"
    if hy is not None:
        put("a_hy_ta", f"Total assets at {hy['label']} (half-year balance sheet, Screener, ₹ Cr)",
            float(hy["total_assets_cr"]), F_NUM, text="Reported figure")
        put("a_g_start", f"{fy1} growth, path start (base): half-year, annualised",
            f"=MIN(MAX(({C('a_hy_ta')}/{ta0})^2-1,{lo}),{hi})", F_PCT,
            text=f"(half-year total assets / {fin.year_labels[-1]} total assets)^2 - 1; clamp {lo:.0%} to {hi:.0%}")
    else:
        put("a_hy_ta", "Half-year balance sheet", "not reported", None)
        put("a_g_start", f"{fy1} growth, path start (base): {w}-year median",
            f"=MIN(MAX({C('a_g_rec')},{lo}),{hi})", F_PCT, text=f"Clamp {lo:.0%} to {hi:.0%}")
    put("a_g_scale", f"Share of the bull / bear growth offset applied in {fy1}", d.paths["asset_growth"].scale,
        '0.000', text="Half of the year is reported" if hy is not None else "Whole year")
    put("a_aa1", f"{fy1} average total assets, base case (₹ Cr) = {fin.year_labels[-1]} x (1 + {fy1} growth / 2)",
        f"={ta0}*(1+{C('a_g_start')}/2)", F_NUM, text=f"Denominator of the {fy1} ratios below")
    for key in RATIO_KEYS:
        name = RATIO_NAMES[key]
        lo, hi = CLAMPS[key]
        k = lambda item: f"a_{key}_{item}"
        _section(ws, A[f"h_{key}"], f"{name}: anchor and {fy1} start", pal, 6)
        put(k("med"), f"Median, {an.years[0]}-{an.years[-1]} ({span} years)", f"=MEDIAN({rng(key, win['anchor'])})",
            F_PCT2, text="Capital & Returns sheet")
        if key == "expense_ratio":
            put(k("p25"), "Bull: percentile of the same years (Drivers input, 25%)",
                f"=PERCENTILE({rng(key, win['anchor'])},{D['pct_bull']})", F_PCT2,
                text="Excel PERCENTILE = PERCENTILE.INC (linear interpolation)")
            put(k("p75"), "Bear: percentile of the same years (Drivers input, 75%)",
                f"=PERCENTILE({rng(key, win['anchor'])},{D['pct_bear']})", F_PCT2)
        put(k("rec"), f"Average of the last {w} years", f"=AVERAGE({rng(key, win['recent'])})", F_PCT2)
        put(k("lr"), f"Anchor ({fy_lr}) = the median, clamped -> Base", f"=MIN(MAX({C(k('med'))},{lo}),{hi})", F_PCT2,
            bold=True, text=f"Clamp {lo:.0%} to {hi:.0%}")
        if key in d.flows:
            put(k("start"), f"{fy1} path start (base) = Quarterly {fy1} / average assets",
                f"=MIN(MAX({q_ref(ctx, key, 'fy1')}/{C('a_aa1')},{lo}),{hi})", F_PCT2,
                text=f"{fy1} flow of the Quarterly sheet / {fy1} average total assets above; clamp {lo:.0%} to "
                     f"{hi:.0%}")
            put(k("scale"), f"Share of the bull / bear offset applied in {fy1}", f"={q_ref(ctx, key, 'scale')}",
                '0.000', text="Unreported part of the year")
        else:
            put(k("start"), f"{fy1} path start (base) = last {w}-year average, clamped",
                f"=MIN(MAX({C(k('rec'))},{lo}),{hi})", F_PCT2,
                text="Not anchored on reported quarters (see the notes below)")
            put(k("scale"), f"Share of the bull / bear offset applied in {fy1}", 1, '0.000', text="Whole year")
    m = ws.cell(A["method"], 1, ctx.cfg["bank"]["anchors"].get("method", ""))
    m.font = Font(size=9, color=GREY)
