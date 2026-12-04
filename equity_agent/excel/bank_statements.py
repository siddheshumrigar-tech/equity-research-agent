"""Lender statement sheets: Income Statement, Balance Sheet, Quarterly, Capital & Returns and the Bank Build.

Reported years are typed-in Screener figures (blue) or exact sums of them (black formulas); forecast years are
formulas on the Drivers sheet (``docs/upgrade/bank-model.md`` section 4, with a bank build section 5).
"""
from __future__ import annotations

from functools import partial
from typing import Dict, List

from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from ..bank.build import INFO_KPIS
from ..bank.drivers import FLOW_LABELS, PATH_KEYS

from .base import (F_EPS, F_NUM, F_PCT, F_X1, GREY, S_BS, S_IS, S_Q, _fill, _label, _layout, _period_header, _put,
                   _section, _title, _write_row, mark_input, q)
from .bank_base import S_BB, S_CAP, BankCtx, idx_of

F_PCT2 = '0.00%'
F_NPA = '0.00"%"'

# ----------------------------------------------------------------------------------------------------------- #
# Income Statement
# ----------------------------------------------------------------------------------------------------------- #


def write_bank_income_statement(wb, ctx: BankCtx):
    ws = wb.create_sheet(S_IS)
    fin, pal, n = ctx.fin, ctx.palette, ctx.n_act
    built = ctx.build is not None
    _title(ws, f"{fin.name} - Income Statement",
           f"Screener.in {fin.view} figures in the reported years (blue). Forecast: net interest income, other income "
           "and " + ("operating costs and provisions (Bank Build sheet)" if built else
                     "the combined expense ratio (operating costs and provisions together)")
           + " on average total assets (Drivers sheet).", pal)
    _period_header(ws, ctx)
    L, R, c, D, dy = fin.lines, ctx.rows[S_IS], ctx.col, ctx.drv, ctx.dy
    w = partial(_write_row, ws, ctx, S_IS)
    aa = lambda i: ctx.cell(S_BS, "avg_assets", i)
    me = lambda key, i: f"{c(i)}{R[key]}"
    w("interest_earned", "Interest earned", L["interest_earned"], None)
    w("interest_expended", "Interest expended", L["interest_expended"], None)
    w("nii", "Net interest income (forecast: driver x average total assets)",
      lambda i: f"={me('interest_earned', i)}-{me('interest_expended', i)}",
      lambda i: f"={dy('nii_ratio', i)}*{aa(i)}", bold=True, top_border=True)
    w("other_income", "Other income as reported (incl. exceptional items)", L["other_income"], None)
    w("exceptional_items", "Exceptional items (Screener schedule)", L["exceptional_items"], None)
    w("other_income_normal", "Other income excl. exceptional items (forecast: driver x average total assets)",
      lambda i: f"={me('other_income', i)}-{me('exceptional_items', i)}",
      lambda i: f"={dy('other_income_ratio', i)}*{aa(i)}")
    w("expenses", "Expenses (operating costs and provisions; Screener does not separate them)", L["expenses"], None)
    w("depreciation", "Depreciation", L["depreciation"], None)
    if built:
        cost = lambda i: f"={ctx.cell(S_BB, 'opex', i)}+{ctx.cell(S_BB, 'provisions', i)}"
        cost_label = "Expenses + depreciation (forecast: operating costs + provisions, Bank Build sheet)"
    else:
        cost = lambda i: f"={dy('expense_ratio', i)}*{aa(i)}"
        cost_label = "Expenses + depreciation (forecast: combined expense ratio x average total assets)"
    w("operating_cost", cost_label, lambda i: f"={me('expenses', i)}+{me('depreciation', i)}", cost, bold=True,
      top_border=True)
    w("pbt", "Profit before tax (forecast: net interest income + other income - expenses)", L["pbt"],
      lambda i: f"={me('nii', i)}+{me('other_income_normal', i)}-{me('operating_cost', i)}", bold=True)
    w("tax", "Tax (reported: PBT - PAT; forecast: MAX(PBT, 0) x tax rate)",
      lambda i: f"={me('pbt', i)}-{me('net_profit', i)}", lambda i: f"=MAX({me('pbt', i)},0)*{dy('tax_rate', i)}")
    w("net_profit", "Profit after tax (PAT)", L["net_profit"], lambda i: f"={me('pbt', i)}-{me('tax', i)}", bold=True)
    w("minority_share", "Minority share (Screener sign: negative = deduction)", L["minority_share"],
      lambda i: f"=-{me('net_profit', i)}*{dy('minority_pct', i)}")
    w("profit_attributable", "Profit attributable to shareholders (actual: Screener 'Profit for EPS')",
      L["profit_attributable"], lambda i: f"={me('net_profit', i)}+{me('minority_share', i)}", bold=True,
      top_border=True)
    w("exceptional_items_at", "Exceptional items after tax (Screener schedule)", L["exceptional_items_at"], None)
    w("adjusted_pat", "Adjusted PAT (PAT excl. exceptional items after tax)", L["adjusted_pat"], None)
    w("profit_for_pe", "Earnings for P/E: attributable profit excl. exceptional items (Screener 'Profit for PE')",
      L["profit_for_pe"], None)
    w("eps", "Reported EPS (₹) (actual: Screener; forecast: attributable profit / current shares)",
      [fin.eps[i] if i < len(fin.eps) else None for i in range(n)],
      lambda i: f"={me('profit_attributable', i)}/{D['shares']}", fmt=F_EPS)
    w("dividend_payout", "Dividend payout (share of attributable profit)", L["dividend_payout"],
      lambda i: f"={dy('dividend_payout', i)}", fmt=F_PCT)
    div = lambda i: f"=MAX({me('profit_attributable', i)},0)*{me('dividend_payout', i)}"
    w("dividends", "Dividends (attributable profit x payout)", div, div)
    w("dps", "Dividend per share (₹), forecast", None, lambda i: f"={me('dividends', i)}/{D['shares']}", fmt=F_EPS)


# ----------------------------------------------------------------------------------------------------------- #
# Balance Sheet
# ----------------------------------------------------------------------------------------------------------- #


def write_bank_balance_sheet(wb, ctx: BankCtx):
    ws = wb.create_sheet(S_BS)
    fin, pal = ctx.fin, ctx.palette
    _title(ws, f"{fin.name} - Balance Sheet",
           "Total assets grow with the growth driver; net worth = opening + attributable profit - dividends (no new "
           "equity); deposits and borrowings fund the rest, so the forecast balances by construction and leverage is "
           "an output (Capital & Returns sheet).", pal)
    _period_header(ws, ctx)
    L, R, c, dy = fin.lines, ctx.rows[S_BS], ctx.col, ctx.dy
    w = partial(_write_row, ws, ctx, S_BS)
    me = lambda key, i: f"{c(i)}{R[key]}"
    is_ = lambda key, i: ctx.cell(S_IS, key, i)
    _section(ws, R["h_le"], "Liabilities and net worth", pal, ctx.n_all)
    w("equity_capital", "Equity capital", L["equity_capital"], None)
    w("reserves", "Reserves", L["reserves"], None)
    w("total_equity", "Net worth (forecast: opening + attributable profit - dividends)",
      lambda i: f"={me('equity_capital', i)}+{me('reserves', i)}",
      lambda i: f"={me('total_equity', i - 1)}+{is_('profit_attributable', i)}-{is_('dividends', i)}", bold=True)
    dep_label = "Deposits" + ("" if fin.deposits_reported else " (no Deposits row on Screener: 0)")
    w("deposits", dep_label + " (forecast: share of funding)", L["deposits"],
      lambda i: f"={dy('deposit_share', i)}*{me('funding', i)}")
    w("borrowings", "Borrowings (forecast: funding - deposits)", L["borrowings"],
      lambda i: f"={me('funding', i)}-{me('deposits', i)}")
    w("funding", "Funding = deposits + borrowings (forecast: the balancing item)",
      lambda i: f"={me('deposits', i)}+{me('borrowings', i)}",
      lambda i: f"={me('total_assets', i)}-{me('total_equity', i)}-{me('other_liabilities', i)}", bold=True)
    w("other_liabilities", "Other liabilities (forecast: share of total assets)", L["other_liabilities"],
      lambda i: f"={dy('other_liab_share', i)}*{me('total_assets', i)}")
    w("total_liabilities", "Total liabilities and net worth", L["total_liabilities"],
      lambda i: f"={me('total_equity', i)}+{me('other_liabilities', i)}+{me('funding', i)}", bold=True,
      top_border=True)
    _section(ws, R["h_a"], "Assets", pal, ctx.n_all)
    w("fixed_assets", "Fixed assets (forecast: incl. CWIP, share of total assets)", L["fixed_assets"],
      lambda i: f"={dy('fixed_asset_share', i)}*{me('total_assets', i)}")
    w("cwip", "Capital work in progress (forecast: inside fixed assets)", L["cwip"], None)
    w("investments", "Investments (forecast: share of total assets)", L["investments"],
      lambda i: f"={dy('investment_share', i)}*{me('total_assets', i)}")
    w("other_assets", "Other assets: loans, cash and the rest (forecast: the remainder)", L["other_assets"],
      lambda i: f"={me('total_assets', i)}-{me('investments', i)}-{me('fixed_assets', i)}")
    w("total_assets", "Total assets (forecast: opening x (1 + growth driver))", L["total_assets"],
      lambda i: f"={me('total_assets', i - 1)}*(1+{dy('asset_growth', i)})", bold=True, top_border=True)
    avg = lambda i: f"=({me('total_assets', i)}+{me('total_assets', i - 1)})/2" if i > 0 else None
    w("avg_assets", "Average total assets (opening and closing)", avg, avg)
    bal = lambda i: f"={me('total_assets', i)}-{me('total_liabilities', i)}"
    w("balance_check", "Check: total assets - total liabilities and net worth", bal, bal, fmt='#,##0.00')
    ast = lambda i: (f"={me('total_assets', i)}-SUM({me('fixed_assets', i)}:{me('other_assets', i)})")
    w("asset_check", "Check: total assets - sum of the asset lines", ast, ast, fmt='#,##0.00')


# ----------------------------------------------------------------------------------------------------------- #
# Capital & Returns
# ----------------------------------------------------------------------------------------------------------- #


def write_capital_returns(wb, ctx: BankCtx):
    """History of the four path drivers (the Drivers anchors take their medians and percentiles from these rows),
    returns, leverage against its bound and per-share figures."""
    ws = wb.create_sheet(S_CAP)
    fin, pal, n, D = ctx.fin, ctx.palette, ctx.n_act, ctx.drv
    _title(ws, f"{fin.name} - Capital & Returns",
           "Driver ratios, returns and leverage for every year. ₹ Cr unless stated. Leverage is an output of the "
           "forecast: above the bound the growth assumed needs equity the company does not have (flag "
           "FORECAST_LEVERAGE; the model issues no equity).", pal)
    _period_header(ws, ctx)
    L, R, c = fin.lines, ctx.rows[S_CAP], ctx.col
    w = partial(_write_row, ws, ctx, S_CAP)
    is_ = lambda key, i: ctx.cell(S_IS, key, i)
    bs = lambda key, i: ctx.cell(S_BS, key, i)
    me = lambda key, i: f"{c(i)}{R[key]}"
    from1 = lambda f: (lambda i: f(i) if i > 0 else None)
    _section(ws, R["h_drv"], "Driver ratios (history feeds the Drivers anchors; forecast = the driver paths)", pal,
             ctx.n_all)
    g = from1(lambda i: f"={bs('total_assets', i)}/{bs('total_assets', i - 1)}-1")
    w("asset_growth", "Growth in total assets (YoY)", g, g, fmt=F_PCT)
    for key, line, label in (("nii_ratio", "nii", "Net interest income / average total assets"),
                             ("other_income_ratio", "other_income_normal",
                              "Other income excl. exceptional items / average total assets"),
                             ("expense_ratio", "operating_cost", "(Expenses + depreciation) / average total assets")):
        f = from1(lambda i, line=line: f"={is_(line, i)}/{bs('avg_assets', i)}")
        w(key, label, f, f, fmt=F_PCT2)

    def tax(i):
        if L["pbt"][i] - L["exceptional_items"][i] <= 0:
            return None
        adj = f"({is_('pbt', i)}-{is_('exceptional_items', i)})"
        return f"=({adj}-{is_('adjusted_pat', i)})/{adj}"

    w("tax_rate_adj", "Effective tax rate excl. exceptional items = (adjusted PBT - adjusted PAT) / adjusted PBT",
      tax, lambda i: f"=IF({is_('pbt', i)}>0,{is_('tax', i)}/{is_('pbt', i)},0)", fmt=F_PCT)
    w("minority_pct", "Minority share % of PAT",
      lambda i: f"=-{is_('minority_share', i)}/{is_('net_profit', i)}" if L["net_profit"][i] > 0 else None,
      lambda i: f"=IF({is_('net_profit', i)}>0,-{is_('minority_share', i)}/{is_('net_profit', i)},0)", fmt=F_PCT2)
    _section(ws, R["h_ret"], "Returns", pal, ctx.n_all)
    roe = from1(lambda i: f"={is_('profit_attributable', i)}/(({bs('total_equity', i)}+{bs('total_equity', i - 1)})/2)")
    w("roe", "Return on equity = attributable profit / average net worth", roe, roe, fmt=F_PCT, bold=True)
    roe_o = from1(lambda i: f"={is_('profit_attributable', i)}/{bs('total_equity', i - 1)}")
    w("roe_opening", "Return on opening net worth", roe_o, roe_o, fmt=F_PCT)
    roa = from1(lambda i: f"={is_('net_profit', i)}/{bs('avg_assets', i)}")
    w("roa", "Return on assets = PAT / average total assets", roa, roa, fmt=F_PCT2)
    _section(ws, R["h_lev"], "Leverage", pal, ctx.n_all)
    lev = lambda i: f"={bs('total_assets', i)}/{bs('total_equity', i)}"
    w("leverage", "Leverage = total assets / net worth (x)",
      lambda i: lev(i) if L["total_equity"][i] > 0 else None, lev, fmt=F_X1, bold=True)
    limit = f"$B${R['lev_limit']}"
    w("lev_bound", "Upper bound on forecast leverage (x) (block below)", None, lambda i: f"={limit}", fmt=F_X1)
    w("equity_shortfall", "Net worth needed to stay at the bound, less forecast net worth (₹ Cr; 0 = inside)", None,
      lambda i: f"=MAX({bs('total_assets', i)}/{limit}-{bs('total_equity', i)},0)")
    _section(ws, R["h_ps"], "Per share (₹)", pal, ctx.n_all)
    eps = lambda i: f"={is_('eps', i)}"
    w("eps", "EPS (₹)", lambda i: eps(i) if i < len(fin.eps) and fin.eps[i] is not None else None, eps, fmt=F_EPS)
    w("dps", "Dividend per share (₹), forecast", None, lambda i: f"={is_('dps', i)}", fmt=F_EPS)
    bv = lambda i: f"={bs('total_equity', i)}/{D['shares']}"
    w("bvps", "Book value per share (₹) (net worth / today's share count in every year)", bv, bv, fmt=F_EPS)
    pay = lambda i: f"={is_('dividend_payout', i)}"
    w("dividend_payout", "Dividend payout", pay, pay, fmt=F_PCT)
    # leverage bound (scalars in column B)
    lv = ctx.cfg["bank"]["leverage"]
    years = min(int(lv["years"]), n)
    _section(ws, R["h_bound"], "Leverage bound = MIN(own highest year-end leverage x (1 + headroom), ceiling)", pal, 4)
    rows = [("lev_years", "Reported years in the own maximum (config bank.leverage.years; read-only)", years, '0'),
            ("lev_own_max", f"Own highest year-end leverage, last {years} reported years (x)",
             f"=MAX({c(n - years)}{R['leverage']}:{c(n - 1)}{R['leverage']})", F_X1),
            ("lev_headroom", "Headroom on the own maximum (Drivers input)", f"={D['lev_headroom']}", F_PCT),
            ("lev_own_bound", "Own maximum x (1 + headroom) (x)", f"=B{R['lev_own_max']}*(1+B{R['lev_headroom']})",
             F_X1),
            ("lev_ceiling", f"Absolute ceiling for a {'bank' if fin.kind == 'bank' else 'non-bank lender'} (x) "
                            "(Drivers input)", f"={D['lev_ceiling']}", F_X1),
            ("lev_limit", "Upper bound on forecast leverage (x)", f"=MIN(B{R['lev_own_bound']},B{R['lev_ceiling']})",
             F_X1)]
    for key, label, v, fmt in rows:
        _label(ws, R[key], 1, label).font = Font(bold=key == "lev_limit")
        cell = _put(ws, R[key], 2, v, fmt, bold=key == "lev_limit")
        if key == "lev_years":
            cell.font = Font(color=GREY)
    ctx.refs["lev_limit"] = f"{q(S_CAP)}!$B${R['lev_limit']}"


# ----------------------------------------------------------------------------------------------------------- #
# Quarterly
# ----------------------------------------------------------------------------------------------------------- #

Q_DATA = [("interest_earned", "Interest earned", F_NUM), ("interest_expended", "Interest expended", F_NUM),
          ("nii", "Net interest income", F_NUM), ("other_income", "Other income (incl. exceptional items)", F_NUM),
          ("expenses", "Expenses (operating costs and provisions)", F_NUM),
          ("depreciation", "Depreciation (banks: inside expenses)", F_NUM),
          ("operating_cost", "Expenses + depreciation", F_NUM), ("pbt", "Profit before tax", F_NUM),
          ("net_profit", "PAT (before minority share)", F_NUM), ("eps", "EPS (₹)", F_EPS)]
Q_NPA = [("gross_npa", "Gross NPA (% of gross advances)"), ("net_npa", "Net NPA (% of net advances)")]
Q_ROWS = _layout([k for k, _, _ in Q_DATA] + [None] + [k for k, _ in Q_NPA])
# the Quarterly row a flow sums, which is also the Income Statement row of its annual figure
Q_FLOW_ROW = {"nii_ratio": "nii", "other_income_ratio": "other_income", "expense_ratio": "operating_cost"}
Q_BLOCK = ["ytd", "prior", "growth", "remaining_ly", "remaining_fy1", "fy1", "scale", "fy0_quarters", "fy0_annual",
           "fy0_gap"]


def quarterly_layout(ctx: BankCtx) -> None:
    """Rows of the Quarterly sheet: the data rows, then one FY1 block per flow that is anchored on quarters."""
    rows: Dict[str, int] = dict(Q_ROWS)
    r = Q_ROWS["net_npa"] + 2
    for key in PATH_KEYS:
        if key not in ctx.drivers.flows:
            continue
        rows[f"h_{key}"] = r
        for j, item in enumerate(Q_BLOCK, 1):
            rows[f"{key}_{item}"] = r + j
        r += len(Q_BLOCK) + 2
    ctx.rows[S_Q] = rows


def q_ref(ctx: BankCtx, key: str, item: str) -> str:
    return f"{S_Q}!$B${ctx.rows[S_Q][f'{key}_{item}']}"


def write_bank_quarterly(wb, ctx: BankCtx):
    ws = wb.create_sheet(S_Q)
    fin, pal, R = ctx.fin, ctx.palette, ctx.rows[S_Q]
    fy1, fy0 = ctx.forecast.year_labels[0], fin.year_labels[-1].rstrip("A")
    npa = f" Gross and net NPA: Screener's {fin.npa_view} page." if fin.npa_view else ""
    _title(ws, f"{fin.name} - Quarterly results and {fy1}",
           f"Screener.in {fin.view} quarterly results (₹ Cr). {fy1} of a flow = year to date + {fy0}'s remaining "
           f"quarters x (1 + year-to-date YoY growth); the Drivers anchor block divides it by {fy1} average total "
           f"assets.{npa}", pal)
    ws.column_dimensions["A"].width = 64
    ws["A3"] = "₹ Cr (unless stated)"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws.freeze_panes = "B5"
    ws.sheet_view.showGridLines = False
    qd, labs = fin.quarters, fin.quarter_labels
    if not labs:
        ws["A5"] = "Screener shows no quarterly results for this company."
        return
    col = {lab: get_column_letter(2 + j) for j, lab in enumerate(labs)}
    for j, lab in enumerate(labs):
        cl = col[lab]
        ws.column_dimensions[cl].width = 11.5
        h = ws[f"{cl}3"]
        h.value = lab
        h.font = Font(bold=True, color=pal.text_on_dark)
        h.fill = _fill(pal.dark)
        h.alignment = Alignment(horizontal="center")
        fy = fin.quarter_fy(lab)
        y = ws[f"{cl}4"]
        y.value = f"FY{fy % 100:02d}" if fy else ""
        y.font = Font(size=8, color=GREY)
        y.alignment = Alignment(horizontal="center")
    val = lambda key, j: (qd[key][j] if key in qd and j < len(qd[key]) else None)
    for key, label, fmt in Q_DATA:
        r = R[key]
        ws.cell(r, 1, label).font = Font(bold=key in ("nii", "operating_cost"))
        for j, lab in enumerate(labs):
            cl = col[lab]
            if key == "nii":
                v = (f"={cl}{R['interest_earned']}-{cl}{R['interest_expended']}"
                     if val("interest_earned", j) is not None and val("interest_expended", j) is not None else None)
            elif key == "operating_cost":
                v = (f"=SUM({cl}{R['expenses']}:{cl}{R['depreciation']})" if val("expenses", j) is not None else None)
            else:
                v = val(key, j)
            if v is not None:
                _put(ws, r, 2 + j, v, fmt, bold=key in ("nii", "operating_cost"))
    for key, label in Q_NPA:
        ws.cell(R[key], 1, label)
        for j in range(len(labs)):
            if val(key, j) is not None:
                _put(ws, R[key], 2 + j, val(key, j), F_NPA)
    for key in PATH_KEYS:
        a = ctx.drivers.flows.get(key)
        if a is None:
            continue
        name = FLOW_LABELS[key]
        row = R[Q_FLOW_ROW[key]]
        cells = lambda ls: ",".join(f"{col[x]}{row}" for x in ls)
        from ..quarterly import prior_label

        prior = [prior_label(x) for x in a.reported]
        fy0_q = [x for x in labs if fin.quarter_fy(x) == fin.years[-1]]
        B = lambda item: f"B{R[f'{key}_{item}']}"
        _section(ws, R[f"h_{key}"], f"{fy1} {name}: anchored on the reported quarters ("
                                    + ", ".join(a.reported) + ")", pal, 6)
        rows = [("ytd", f"Year to date ({', '.join(a.reported)})", f"=SUM({cells(a.reported)})", F_NUM),
                ("prior", f"Same quarters a year earlier ({', '.join(prior)})", f"=SUM({cells(prior)})", F_NUM),
                ("growth", "Year-to-date growth (YoY)", f"={B('ytd')}/{B('prior')}-1", F_PCT),
                ("remaining_ly", f"{fy0} quarters not yet reported for {fy1} ({', '.join(a.remaining) or 'none'})",
                 f"=SUM({cells(a.remaining)})" if a.remaining else 0, F_NUM),
                ("remaining_fy1", f"Remaining quarters of {fy1} = last year's x (1 + year-to-date growth)",
                 f"={B('remaining_ly')}*(1+{B('growth')})", F_NUM),
                ("fy1", f"{fy1} {name} (₹ Cr) -> Drivers", f"={B('ytd')}+{B('remaining_fy1')}", F_NUM),
                ("scale", f"Share of {fy1} not yet reported (bull / bear offsets apply to this part only)",
                 f"=IF({B('fy1')}=0,1,{B('remaining_fy1')}/{B('fy1')})", '0.0000'),
                ("fy0_quarters", f"Four {fy0} quarters (₹ Cr)", f"=SUM({cells(fy0_q)})", F_NUM),
                ("fy0_annual", f"{fy0} annual figure (Income Statement, ₹ Cr)",
                 f"={ctx.cell(S_IS, Q_FLOW_ROW[key], ctx.n_act - 1)}",
                 F_NUM),
                ("fy0_gap", f"Quarters vs annual figure ({fy0}); information, a gap is reported in the notes",
                 f"={B('fy0_quarters')}/{B('fy0_annual')}-1", F_PCT)]
        for item, label, f, fmt in rows:
            _label(ws, R[f"{key}_{item}"], 1, label).font = Font(bold=item == "fy1")
            _put(ws, R[f"{key}_{item}"], 2, f, fmt, bold=item == "fy1")


# ----------------------------------------------------------------------------------------------------------- #
# Bank Build (sourced analyst input)
# ----------------------------------------------------------------------------------------------------------- #


def write_bank_build(wb, ctx: BankCtx):
    """Sourced KPIs (orange cells) and the forecast lines they drive; Drivers!G:K link to the loan growth, NIM x
    calibration and cost-to-income rows."""
    b = ctx.build
    if b is None:
        return
    ws = wb.create_sheet(S_BB)
    fin, pal, n, R, c = ctx.fin, ctx.palette, ctx.n_act, ctx.rows[S_BB], ctx.col
    _title(ws, f"{fin.name} - Bank Build (sourced analyst input)",
           "Loan growth, net interest margin, cost to income and credit cost replace the automatic core drivers in "
           "every forecast year. ₹ Cr unless stated. Orange cells are sourced inputs (analyst_inputs.json bank_build); "
           "bull / bear offsets are on the Drivers sheet.", pal)
    _period_header(ws, ctx)
    src_col = 2 + ctx.n_all
    ws.column_dimensions[get_column_letter(src_col)].width = 80
    i0 = n - 1
    me = lambda key, i: f"{c(i)}{R[key]}"
    is_ = lambda key, i: ctx.cell(S_IS, key, i)
    bs = lambda key, i: ctx.cell(S_BS, key, i)

    def inputs(key, hist: dict, fc: List[float], fmt, source):
        for lab, v in hist.items():
            mark_input(_put(ws, R[key], 2 + idx_of(fin, lab), v, fmt), sourced=True)
        for t, v in enumerate(fc):
            mark_input(_put(ws, R[key], 2 + n + t, v, fmt), sourced=True)
        ws.cell(R[key], src_col, source).font = Font(size=9, color=GREY)

    _section(ws, R["h_kpi"], "Sourced KPIs", pal, ctx.n_all)
    w = partial(_write_row, ws, ctx, S_BB)
    hist_idx = sorted(idx_of(fin, lab) for lab in b.advances_history)
    w("advances", "Advances at the year end (forecast: share of total assets held)", None,
      lambda i: f"=${c(i0)}${R['adv_share']}*{bs('total_assets', i)}", bold=True)
    for lab, v in b.advances_history.items():
        mark_input(_put(ws, R["advances"], 2 + idx_of(fin, lab), v, F_NUM), sourced=True)
    ws.cell(R["advances"], src_col, b.sources["advances"]).font = Font(size=9, color=GREY)
    w("loan_growth", "Loan growth (forecast: sourced; total assets grow at the same rate)",
      lambda i: (f"={me('advances', i)}/{me('advances', i - 1)}-1" if i in hist_idx and i - 1 in hist_idx else None),
      None, fmt=F_PCT)
    for t, v in enumerate(b.loan_growth):
        mark_input(_put(ws, R["loan_growth"], 2 + n + t, v, F_PCT), sourced=True)
    w("adv_share", "Advances / total assets (held at the last reported year)",
      lambda i: f"={me('advances', i)}/{bs('total_assets', i)}" if i in hist_idx else None,
      lambda i: f"=${c(i0)}${R['adv_share']}", fmt=F_PCT)
    ws.cell(R["nim"], 1, "Net interest margin (on interest-earning assets, as the bank reports it)")
    inputs("nim", b.nim_history, b.nim, F_PCT2, b.sources["net_interest_margin"])
    w("nii_ratio", "Net interest income / average total assets = NIM x calibration (-> Drivers)",
      lambda i: f"={is_('nii', i)}/{bs('avg_assets', i)}" if i == i0 else None,
      lambda i: f"={me('nim', i)}*$B${R['calibration']}", fmt=F_PCT2)
    ws.cell(R["cost_to_income"], 1, "Cost to income = operating costs / (net interest income + other income)")
    inputs("cost_to_income", b.cost_to_income_history, b.cost_to_income, F_PCT, b.sources["cost_to_income"])
    ws.cell(R["credit_cost"], 1, "Credit cost = provisions / average advances")
    inputs("credit_cost", b.credit_cost_history, b.credit_cost, F_PCT2, b.sources["credit_cost"])
    _section(ws, R["h_fc"], "Forecast lines of the build", pal, ctx.n_all)
    w("avg_advances", "Average advances", lambda i: (f"=({me('advances', i)}+{me('advances', i - 1)})/2"
                                                     if i in hist_idx and i - 1 in hist_idx else None),
      lambda i: f"=({me('advances', i)}+{me('advances', i - 1)})/2")
    w("operating_income", "Operating income = net interest income + other income", None,
      lambda i: f"={is_('nii', i)}+{is_('other_income_normal', i)}")
    w("opex", "Operating costs = cost to income (Drivers, active scenario) x operating income", None,
      lambda i: f"={ctx.dy('cost_to_income', i)}*{me('operating_income', i)}")
    w("ppop", "Pre-provision operating profit", None, lambda i: f"={me('operating_income', i)}-{me('opex', i)}",
      bold=True)
    w("provisions", "Provisions = credit cost x scenario multiple (Drivers) x average advances", None,
      lambda i: f"={me('credit_cost', i)}*{ctx.dy('credit_cost_mult', i)}*{me('avg_advances', i)}")
    # base-year reconciliation (scalars in column B)
    bc = ctx.cfg["bank"]["build"]
    y0 = b.base_year
    _section(ws, R["h_rec"], f"Base-year reconciliation with the reported figures ({y0}); limits: config bank.build",
             pal, 4)
    adj_pbt = f"({is_('pbt', i0)}-{is_('exceptional_items', i0)})"
    rows = [
        ("calibration", "Calibration k = reported net interest income / (NIM x average total assets)",
         f"={is_('nii', i0)}/({me('nim', i0)}*{bs('avg_assets', i0)})", '0.0000', False),
        ("calib_lo", "Calibration: lower limit", float(bc["nim_assets_band"][0]), '0.00', True),
        ("calib_hi", "Calibration: upper limit", float(bc["nim_assets_band"][1]), '0.00', True),
        ("ppop_build", "Pre-provision profit, build = (NII + other income) x (1 - cost to income)",
         f"=({is_('nii', i0)}+{is_('other_income_normal', i0)})*(1-{me('cost_to_income', i0)})", F_NUM, False),
        ("ppop_reported", "Pre-provision profit, reported basis = PBT - exceptional items + credit cost x avg advances",
         f"={adj_pbt}+{me('credit_cost', i0)}*{me('avg_advances', i0)}", F_NUM, False),
        ("ppop_gap", "Gap = build / reported basis - 1", f"=B{R['ppop_build']}/B{R['ppop_reported']}-1", F_PCT2, False),
        ("ppop_tol", "Gap: limit (+/-)", float(bc["ppop_tolerance"]), F_PCT, True),
        ("share_lo", "Advances / total assets: lower limit", float(bc["advances_share_band"][0]), '0%', True),
        ("share_hi", "Advances / total assets: upper limit", float(bc["advances_share_band"][1]), '0%', True),
    ]
    for key, label, v, fmt, is_input in rows:
        _label(ws, R[key], 1, label)
        cell = _put(ws, R[key], 2, v, fmt)
        if is_input:
            mark_input(cell)
    if b.info:
        _section(ws, R["h_info"], "Information only (changes no number)", pal, ctx.n_all)
        for key, e in b.info.items():
            r = R[f"info_{key}"]
            ws.cell(r, 1, e.get("label") or INFO_KPIS[key][0])
            for lab, v in e["history"].items():
                mark_input(_put(ws, r, 2 + idx_of(fin, lab), v, F_PCT), sourced=True)
            ws.cell(r, src_col, e.get("source", "")).font = Font(size=9, color=GREY)
    if b.rationale:
        r = max(R.values()) + 2
        ws.cell(r, 1, "Rationale: " + b.rationale).font = Font(size=9, color=GREY)
