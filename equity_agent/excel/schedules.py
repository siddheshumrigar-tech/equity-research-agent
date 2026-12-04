"""Schedules sheet: leases, debt, minority interest, share count and enterprise value."""
from __future__ import annotations

from openpyxl.styles import Font

from .base import (F_NUM, F_PCT, F_X1, S_BS, S_IS, S_SCH, Ctx, _label, _period_header, _put, _section, _title,
                   _write_row, mark_input, q)


def write_schedules(wb, ctx: Ctx):
    ws = wb.create_sheet(S_SCH)
    fin, L = ctx.fin, ctx.fin.lines
    _title(ws, f"{fin.name} - Schedules",
           "Roll-forwards behind the Balance Sheet. Leases: new leases add to the net block and to lease liabilities "
           "without cash; the principal repaid (Screener 'Financial liabilities' in financing cash flow) is a "
           "financing outflow.", ctx.palette)
    _period_header(ws, ctx)
    R = ctx.rows[S_SCH]
    c, dy = ctx.col, ctx.dy
    is_r, bs_r = ctx.rows[S_IS], ctx.rows[S_BS]
    x = lambda key, i: f"{c(i)}{R[key]}"
    sales = lambda i: f"{q(S_IS)}!{c(i)}{is_r['sales']}"
    both = lambda f: (lambda i: None if i == 0 else f(i))
    w = lambda *a, **k: _write_row(ws, ctx, S_SCH, *a, **k)
    _section(ws, R["h_lease"], "Lease liabilities (Ind AS 116)", ctx.palette, ctx.n_all)
    w("lease_open", "Opening lease liabilities", both(lambda i: f"={x('lease_close', i - 1)}"),
      lambda i: f"={x('lease_close', i - 1)}")
    if ctx.drivers.lease_basis == "revenue":
        add_f = lambda i: f"=MAX(0,{x('lease_open', i)}*{q(S_IS)}!{c(i)}{is_r['growth']}+{x('lease_repaid', i)})"
        add_lab = "Add: new leases (liabilities grow with revenue; principal repaid not reported)"
    else:
        add_f = lambda i: f"={sales(i)}*{dy('lease_add_pct', i)}"
        add_lab = "Add: new leases (right-of-use additions)"
    w("lease_add", add_lab, both(lambda i: f"={x('lease_close', i)}-{x('lease_open', i)}+{x('lease_repaid', i)}"),
      add_f)
    w("lease_repaid", "Less: lease principal repaid", L["lease_repaid"],
      lambda i: f"={x('lease_open', i)}*{dy('lease_repay_rate', i)}")
    w("lease_close", "Closing lease liabilities (Balance Sheet)",
      lambda i: f"={q(S_BS)}!{c(i)}{bs_r['lease_liabilities']}",
      lambda i: f"={x('lease_open', i)}+{x('lease_add', i)}-{x('lease_repaid', i)}", bold=True, top_border=True)
    rr = lambda i: f'=IF({x("lease_open", i)}>0,{x("lease_repaid", i)}/{x("lease_open", i)},"n/a")'
    w("lease_repay_rate", "Principal repaid % of opening lease liabilities", both(rr), rr, fmt=F_PCT)
    ap = lambda i: f'=IF({sales(i)}>0,{x("lease_add", i)}/{sales(i)},"n/a")'
    w("lease_add_pct", "New leases % of revenue", both(ap), ap, fmt=F_PCT)

    # debt other than leases: held flat unless a net new borrowing is typed in (yellow input cells)
    bs = lambda key, i: f"{q(S_BS)}!{c(i)}{bs_r[key]}"
    _section(ws, R["h_debt"], "Borrowings (excl. leases): held flat; type net new borrowing in the yellow cells",
             ctx.palette, ctx.n_all)
    w("debt_open", "Opening borrowings excl. leases", both(lambda i: f"={x('debt_close', i - 1)}"),
      lambda i: f"={x('debt_close', i - 1)}")
    w("debt_net", "Net new borrowing (forecast input; 0 = held flat)",
      both(lambda i: f"={x('debt_close', i)}-{x('debt_open', i)}"), lambda i: 0)
    for i in range(ctx.n_act, ctx.n_all):
        mark_input(ws.cell(R["debt_net"], 2 + i))
    dc = lambda i: f"={bs('lt_borrowings', i)}+{bs('st_borrowings', i)}+{bs('other_borrowings', i)}"
    w("debt_close", "Closing borrowings excl. leases (long-term + short-term + other)", dc, dc, bold=True,
      top_border=True)
    tb = lambda i: f"={bs('borrowings', i)}"
    w("total_borrowings", "Total borrowings incl. leases (Balance Sheet)", tb, tb, bold=True)
    it = lambda i: f"={q(S_IS)}!{c(i)}{is_r['interest']}"
    w("interest", "Interest (Income Statement; forecast = rate x opening total borrowings)", it, it)
    ir = lambda i: f'=IF({x("total_borrowings", i - 1)}>0,{x("interest", i)}/{x("total_borrowings", i - 1)},"n/a")'
    w("interest_rate", "Interest / opening total borrowings", both(ir), ir, fmt=F_PCT)

    # minority interest: opening + share of profit - dividends to minorities
    _section(ws, R["h_mi"], "Minority interest: opening + share of profit - dividends to minorities", ctx.palette,
             ctx.n_all)
    w("mi_open", "Opening minority interest", both(lambda i: f"={x('mi_close', i - 1)}"),
      lambda i: f"={x('mi_close', i - 1)}")
    share = lambda i: f"=-{q(S_IS)}!{c(i)}{is_r['minority_share']}"
    w("mi_share", "Add: minority share of profit", share, share)
    w("mi_div", "Less: dividends to minorities (forecast: share of profit x dividend payout)", None,
      lambda i: f"=MAX(0,{x('mi_share', i)})*{dy('dividend_payout', i)}")
    w("mi_other", "Other changes (actuals: balancing - dividends, stake sales, acquisitions)",
      both(lambda i: f"={x('mi_close', i)}-{x('mi_open', i)}-{x('mi_share', i)}"), lambda i: 0)
    w("mi_close", "Closing minority interest (Balance Sheet)", lambda i: f"={bs('minority_interest', i)}",
      lambda i: f"={x('mi_open', i)}+{x('mi_share', i)}-{x('mi_div', i)}+{x('mi_other', i)}", bold=True,
      top_border=True)

    # share count
    D = ctx.drv
    _section(ws, R["h_shares"], "Share count", ctx.palette, ctx.n_all)
    eps = lambda i: f"{q(S_IS)}!{c(i)}{is_r['eps']}"
    w("shares", "Shares (Cr) = attributable profit / reported EPS (forecast: held at the valuation count)",
      lambda i: f'=IF({eps(i)}>0,{q(S_IS)}!{c(i)}{is_r["profit_attributable"]}/{eps(i)},"n/a")',
      lambda i: f"={D['shares']}", fmt='#,##0.00')

    # current enterprise value: one definition, latest reported balance sheet (the peers use the same date)
    b = fin.latest_bs or {k: L[k][-1] for k in ("borrowings", "minority_interest", "cash", "investments")}
    label = b.get("label", fin.period_labels[-1])
    on_annual = label == fin.period_labels[-1]
    _section(ws, R["h_ev"], f"Current enterprise value on the latest reported balance sheet ({label}), column B",
             ctx.palette, ctx.n_all)
    last = ctx.n_act - 1
    comp = lambda key: f"={bs(key, last)}" if on_annual else b[key]
    ttm = ctx.fin.ttm.get("ebitda")
    rows = [("ev_date", "Balance-sheet date", label, None),
            ("ev_mcap", "Market capitalisation (Drivers)", f"={D['mcap']}", F_NUM),
            ("ev_debt", "Add: borrowings incl. leases", comp("borrowings"), F_NUM),
            ("ev_mi", "Add: minority interest", comp("minority_interest"), F_NUM),
            ("ev_cash", "Less: cash & equivalents", comp("cash"), F_NUM),
            ("ev_inv", "Less: investments", comp("investments"), F_NUM),
            ("ev", "Enterprise value = market cap + borrowings + minority interest - cash - investments",
             f"=B{R['ev_mcap']}+B{R['ev_debt']}+B{R['ev_mi']}-B{R['ev_cash']}-B{R['ev_inv']}", F_NUM),
            ("ev_ebitda_ttm", "EBITDA, trailing twelve months" if ttm else "EBITDA, latest year (no TTM reported)",
             ttm if ttm else f"={q(S_IS)}!{c(last)}{is_r['ebitda']}", F_NUM),
            ("ev_ebitda", "EV / EBITDA (x)", f'=IF(B{R["ev_ebitda_ttm"]}>0,B{R["ev"]}/B{R["ev_ebitda_ttm"]},"n/a")',
             F_X1)]
    for key, lab, v, fmt in rows:
        _label(ws, R[key], 1, lab).font = Font(bold=key in ("ev", "ev_ebitda"))
        _put(ws, R[key], 2, v, fmt, bold=key in ("ev", "ev_ebitda"))
    ws.sheet_view.showGridLines = False
