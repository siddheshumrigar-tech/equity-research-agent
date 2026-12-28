"""Statement sheets: Income Statement, Cost Breakdown, PP&E Schedule, Working Capital, Cash Flow and Balance Sheet."""
from __future__ import annotations

from ..financials import cost_of_revenue_label, opex_label

from .base import (F_DAYS, F_EPS, F_PCT, F_X, S_BS, S_CB, S_CF, S_IS, S_PPE, S_RB, S_SCH, S_WC, Ctx, _period_header,
                   _section, _title, _write_row, q)
from .layout import rb_provided


def write_income_statement(wb, ctx: Ctx):
    ws = wb.create_sheet(S_IS)
    fin, L, n = ctx.fin, ctx.fin.lines, ctx.n_act
    view = "consolidated" if fin.consolidated else "standalone"
    _title(ws, f"{fin.name} - Income Statement",
           f"Actuals: Screener.in {view} figures (reported). Forecast: formulas on the Drivers sheet.", ctx.palette)
    _period_header(ws, ctx)
    R = ctx.rows[S_IS]
    c = ctx.col
    D, dy = ctx.drv, ctx.dy

    def prev(key, i):
        return f"{c(i - 1)}{R[key]}"

    w = lambda *a, **k: _write_row(ws, ctx, S_IS, *a, **k)
    if rb_provided(ctx):  # revenue build, active scenario (base-case build growth + scenario offset)
        sales_f = lambda i: f"={q(S_RB)}!{c(i)}{ctx.r(S_RB, 'scen_rev')}"
    else:
        sales_f = lambda i: f"={prev('sales', i)}*(1+{dy('sales_growth', i)})"
    w("sales", "Revenue (Sales)", L["sales"], sales_f, bold=True)
    w("growth", "  Revenue growth %", lambda i: None if i == 0 else f"=IFERROR({c(i)}{R['sales']}/{prev('sales', i)}-1,NA())",
      lambda i: f"=IFERROR({c(i)}{R['sales']}/{prev('sales', i)}-1,NA())", fmt=F_PCT)
    w("cogs", cost_of_revenue_label(fin), L["cogs"], lambda i: f"={c(i)}{R['sales']}*{dy('cogs_pct', i)}")
    w("gross_profit", "Gross profit", lambda i: f"={c(i)}{R['sales']}-{c(i)}{R['cogs']}",
      lambda i: f"={c(i)}{R['sales']}-{c(i)}{R['cogs']}", bold=True, top_border=True)
    pct = lambda key: (lambda i: f"=IFERROR({c(i)}{R[key]}/{c(i)}{R['sales']},NA())")
    w("gross_margin", "  Gross margin %", pct("gross_profit"), pct("gross_profit"), fmt=F_PCT)
    w("opex", opex_label(fin), L["opex"], lambda i: f"={c(i)}{R['gross_profit']}-{c(i)}{R['ebitda']}")
    w("ebitda", "EBITDA (Operating profit)", L["ebitda"], lambda i: f"={c(i)}{R['sales']}*{dy('ebitda_margin', i)}",
      bold=True, top_border=True)
    w("ebitda_margin", "  EBITDA margin %", pct("ebitda"), pct("ebitda"), fmt=F_PCT)
    w("other_income", "Other income (incl. exceptional items in actuals)", L["other_income"],
      lambda i: f"={c(i)}{R['sales']}*{dy('other_income_pct', i)}")
    w("exceptional_items", "  of which exceptional items, pre-tax (none forecast)", L["exceptional_items"],
      lambda i: 0, indent=1)
    if ctx.drivers.dep_basis == "gross":
        # capped at the opening net block
        dep_f = lambda i: (f"=MIN({q(S_PPE)}!{c(i - 1)}{ctx.r(S_PPE, 'gross_block')}*{dy('dep_rate', i)},"
                           f"{q(S_PPE)}!{c(i - 1)}{ctx.r(S_PPE, 'closing_net')})")
    else:
        dep_f = lambda i: f"={q(S_PPE)}!{c(i - 1)}{ctx.r(S_PPE, 'closing_net')}*{dy('dep_rate', i)}"
    w("depreciation", "Depreciation & amortisation", L["depreciation"], dep_f)
    ebit = lambda i: f"={c(i)}{R['ebitda']}+{c(i)}{R['other_income']}-{c(i)}{R['depreciation']}"
    w("ebit", "EBIT (after other income)", ebit, ebit, bold=True, top_border=True)
    w("interest", "Interest (finance cost)", L["interest"],
      lambda i: f"={q(S_BS)}!{c(i - 1)}{ctx.r(S_BS, 'borrowings')}*{dy('interest_rate', i)}")
    w("pbt", "Profit before tax", L["pbt"], lambda i: f"={c(i)}{R['ebit']}-{c(i)}{R['interest']}", bold=True, top_border=True)
    w("pbt_margin", "  PBT margin %", pct("pbt"), pct("pbt"), fmt=F_PCT)
    w("tax", "Tax (reported: PBT - PAT; forecast: tax rate x PBT)", lambda i: f"={c(i)}{R['pbt']}-{c(i)}{R['net_profit']}",
      lambda i: f"=MAX({c(i)}{R['pbt']},0)*{dy('tax_rate', i)}")
    w("tax_rate", "  Effective tax rate %", lambda i: f"=IFERROR({c(i)}{R['tax']}/{c(i)}{R['pbt']},NA())",
      lambda i: f"=IFERROR({c(i)}{R['tax']}/{c(i)}{R['pbt']},NA())", fmt=F_PCT)
    w("net_profit", "Profit after tax (PAT)", L["net_profit"],
      lambda i: f"={c(i)}{R['pbt']}-{c(i)}{R['tax']}", bold=True, top_border=True)
    w("net_margin", "  Net margin %", pct("net_profit"), pct("net_profit"), fmt=F_PCT)
    w("minority_share", "Minority share (Screener sign: negative = deduction)", L["minority_share"],
      lambda i: f"=-{c(i)}{R['net_profit']}*{dy('minority_pct', i)}")
    w("profit_attributable", "Profit attributable to shareholders (actual: Screener 'Profit for EPS')",
      L["profit_attributable"], lambda i: f"={c(i)}{R['net_profit']}+{c(i)}{R['minority_share']}", bold=True)
    w("exceptional_items_at", "Exceptional items, after tax (none forecast)", L["exceptional_items_at"], lambda i: 0)
    w("adjusted_pat", "Adjusted PAT (excl. exceptional items; actual: Screener 'Profit excl Excep')", L["adjusted_pat"],
      lambda i: f"={c(i)}{R['net_profit']}-{c(i)}{R['exceptional_items_at']}")
    w("profit_for_pe", "Earnings for P/E: attributable profit excl. exceptional items (actual: Screener 'Profit for "
      "PE')", L["profit_for_pe"], lambda i: f"={c(i)}{R['profit_attributable']}-{c(i)}{R['exceptional_items_at']}")
    eps_act = [fin.eps[i] if fin.eps[i] is not None else f"={c(i)}{R['profit_attributable']}/{D['shares']}"
               for i in range(n)]
    w("eps", "Reported EPS (₹) (actual: Screener; forecast: attributable profit / current shares)", eps_act,
      lambda i: f"={c(i)}{R['profit_attributable']}/{D['shares']}", fmt=F_EPS)
    adj_attr = lambda i: f"({c(i)}{R['profit_attributable']}+{c(i)}{R['adjusted_pat']}-{c(i)}{R['net_profit']})"
    w("eps_adj", "Adjusted EPS (₹) (excl. exceptional items)",
      lambda i: (f"=IF({c(i)}{R['profit_attributable']}=0,{c(i)}{R['eps']},"
                 f"{c(i)}{R['eps']}*{adj_attr(i)}/{c(i)}{R['profit_attributable']})"),
      lambda i: f"={adj_attr(i)}/{D['shares']}", fmt=F_EPS)
    w("dividend_payout", "Dividend payout %", L["dividend_payout"], lambda i: f"={dy('dividend_payout', i)}", fmt=F_PCT)
    div = lambda i: f"=MAX({c(i)}{R['profit_attributable']},0)*{c(i)}{R['dividend_payout']}"
    w("dividends", "Dividends (attributable profit x payout)", div, div)


def write_cost_breakdown(wb, ctx: Ctx):
    ws = wb.create_sheet(S_CB)
    fin, n = ctx.fin, ctx.n_act
    _title(ws, f"{fin.name} - Cost Breakdown",
           "Actuals: Screener.in expense schedule (₹ Cr). Forecast: each item keeps its last reported share of COGS / "
           "operating expenses.", ctx.palette)
    _period_header(ws, ctx)
    R = ctx.rows[S_CB]
    c = ctx.col
    last = n - 1
    _section(ws, R["h_items"], "Expense items (₹ Cr)", ctx.palette, ctx.n_all)
    cogs_r, opex_r = ctx.r(S_IS, "cogs"), ctx.r(S_IS, "opex")
    for k, it in enumerate(fin.expense_items):
        key = f"item_{k}"
        base_row = cogs_r if it.kind == "COGS" else opex_r
        rr = R[key]
        fc = lambda i, rr=rr, base_row=base_row: (
            f"=IF({q(S_IS)}!${c(last)}${base_row}=0,0,${c(last)}{rr}/{q(S_IS)}!${c(last)}${base_row}*{q(S_IS)}!{c(i)}{base_row})")
        _write_row(ws, ctx, S_CB, key, f"{it.name} [{it.kind}]", it.values, fc)
    cogs_keys = [R[f"item_{k}"] for k, it in enumerate(fin.expense_items) if it.kind == "COGS"]
    item_rows = [R[f"item_{k}"] for k in range(len(fin.expense_items))]

    def sum_of(rows):
        return lambda i: "=" + ("+".join(f"{c(i)}{r}" for r in rows) if rows else "0")

    _write_row(ws, ctx, S_CB, "total_cogs", "Total COGS items", sum_of(cogs_keys), sum_of(cogs_keys), bold=True, top_border=True)
    _write_row(ws, ctx, S_CB, "total_opex", "Operating expenses (Income Statement)",
               lambda i: f"={q(S_IS)}!{c(i)}{opex_r}", lambda i: f"={q(S_IS)}!{c(i)}{opex_r}")
    _write_row(ws, ctx, S_CB, "total_items", "Sum of expense items", sum_of(item_rows), sum_of(item_rows), bold=True)
    _write_row(ws, ctx, S_CB, "reported_expenses", "Reported total expenses (Screener)", fin.lines["expenses"], None)
    _write_row(ws, ctx, S_CB, "rounding", "Rounding difference (reported - items)",
               lambda i: f"={c(i)}{R['reported_expenses']}-{c(i)}{R['total_items']}", None)
    _section(ws, R["h_pct"], "Share of revenue", ctx.palette, ctx.n_all)
    for k, it in enumerate(fin.expense_items):
        f = lambda i, k=k: f"=IFERROR({c(i)}{R[f'item_{k}']}/{q(S_IS)}!{c(i)}{ctx.r(S_IS, 'sales')},NA())"
        _write_row(ws, ctx, S_CB, f"pct_{k}", f"{it.name} % of revenue", f, f, fmt=F_PCT)


def write_ppe(wb, ctx: Ctx):
    ws = wb.create_sheet(S_PPE)
    fin, L, n = ctx.fin, ctx.fin.lines, ctx.n_act
    _title(ws, f"{fin.name} - PP&E Schedule",
           "Net block roll-forward. Capex passes through CWIP; new leases (right-of-use additions, Schedules sheet) "
           "add to the block without cash. 'Other movements' in actual years = acquisitions, disposals and "
           "revaluations implied by the reported balances. Forecast capex = (maintenance + growth) x the scenario "
           "multiple (rows below).", ctx.palette)
    _period_header(ws, ctx)
    R = ctx.rows[S_PPE]
    c, dy = ctx.col, ctx.dy
    is_r, bs_r, sch_r = ctx.rows[S_IS], ctx.rows[S_BS], ctx.rows[S_SCH]
    x = lambda key, i: f"{c(i)}{R[key]}"  # this sheet
    sales = lambda i: f"{q(S_IS)}!{c(i)}{is_r['sales']}"
    sch = lambda key, i: f"{q(S_SCH)}!{c(i)}{sch_r[key]}"
    gross = fin.gross_block is not None
    both = lambda f, first=None: (lambda i: first if i == 0 else f(i))  # actual years: nothing before the first
    w = lambda *a, **k: _write_row(ws, ctx, S_PPE, *a, **k)
    w("opening_net", "Opening net block", both(lambda i: f"={x('closing_net', i - 1)}"),
      lambda i: f"={x('closing_net', i - 1)}")
    w("capex", "Add: capex (fixed assets purchased)", L["capex"],
      lambda i: f"=({x('capex_maint', i)}+{x('capex_growth', i)})*{dy('capex_mult', i)}")
    cwip_inc = lambda i: f"={x('cwip', i)}-{x('cwip', i - 1)}"
    w("cwip_increase", "Less: increase in capital work in progress", both(cwip_inc), cwip_inc)
    lease_add = lambda i: f"={sch('lease_add', i)}"
    w("lease_additions", "Add: right-of-use additions (new leases)", both(lease_add), lease_add)
    dep = lambda i: f"={q(S_IS)}!{c(i)}{is_r['depreciation']}"
    w("depreciation", "Less: depreciation", dep, dep)
    w("other_movements", "Other movements (balancing, actuals only)",
      both(lambda i: (f"={x('closing_net', i)}-{x('opening_net', i)}-{x('capex', i)}+{x('cwip_increase', i)}"
                      f"-{x('lease_additions', i)}+{x('depreciation', i)}")), lambda i: 0)
    w("closing_net", "Closing net block (Fixed assets)", L["fixed_assets"],
      lambda i: (f"={x('opening_net', i)}+{x('capex', i)}-{x('cwip_increase', i)}+{x('lease_additions', i)}"
                 f"-{x('depreciation', i)}+{x('other_movements', i)}"),
      bold=True, top_border=True)
    if gross:
        w("gross_block", "Gross block", fin.gross_block,
          lambda i: (f"={x('gross_block', i - 1)}+{x('capex', i)}-{x('cwip_increase', i)}+{x('lease_additions', i)}"
                     f"-{x('retirements', i)}"))
        w("retirements", "Retirements (fully depreciated; leave gross block and accumulated depreciation)",
          both(lambda i: f"={x('acc_dep', i - 1)}+{x('depreciation', i)}-{x('acc_dep', i)}"),
          lambda i: f"=MIN({x('gross_block', i - 1)}*{dy('retire_rate', i)},{x('acc_dep', i - 1)})")
        w("acc_dep", "Accumulated depreciation", fin.acc_dep,
          lambda i: f"={x('acc_dep', i - 1)}+{x('depreciation', i)}-{x('retirements', i)}")
    else:
        ws.cell(R["gross_block"], 1, "Gross block (not reported by Screener)")
        ws.cell(R["retirements"], 1, "Retirements (no gross block: none)")
        ws.cell(R["acc_dep"], 1, "Accumulated depreciation (not reported by Screener)")
    w("cwip", "Capital work in progress", L["cwip"],
      lambda i: f"=MIN({x('capex', i)}*{dy('cwip_ratio', i)},{x('cwip', i - 1)}+{x('capex', i)})")
    _section(ws, R["h_build"], "Capex build (forecast): capex = (maintenance + growth) x scenario multiple", ctx.palette,
             ctx.n_all)
    w("growth", "Revenue growth", both(lambda i: f"={q(S_IS)}!{c(i)}{is_r['growth']}"),
      lambda i: f"={q(S_IS)}!{c(i)}{is_r['growth']}", fmt=F_PCT)
    lease_dep = lambda i: f"=MIN({x('depreciation', i)},{sch('lease_repaid', i)})"
    w("lease_dep", "Lease depreciation (proxy: lease principal repaid)", lease_dep, lease_dep)
    nld = lambda i: f"={x('depreciation', i)}-{x('lease_dep', i)}"
    w("non_lease_dep", "Non-lease depreciation", nld, nld)
    w("capex_maint", "Maintenance capex = non-lease depreciation x (1 + revenue growth)", None,
      lambda i: f"={x('non_lease_dep', i)}*(1+{x('growth', i)})")
    d_sales = lambda i: f"={sales(i)}-{sales(i - 1)}"
    w("delta_sales", "Increase in revenue", both(d_sales), d_sales)
    w("capex_growth", "Growth capex = max(0, increase in revenue - growth needing no capex x opening revenue) / "
                      "sales-to-capital", None,
      lambda i: f"=MAX(0,{x('delta_sales', i)}-{dy('non_capex_growth', i)}*{sales(i - 1)})/{dy('sales_to_capital', i)}")
    _section(ws, R["h_ratios"], "Ratios", ctx.palette, ctx.n_all)
    cpct = lambda i: f'=IF({sales(i)}>0,{x("capex", i)}/{sales(i)},"n/a")'
    w("capex_pct", "Capex % of revenue", cpct, cpct, fmt=F_PCT)
    base_key = "gross_block" if gross else "closing_net"
    dr = lambda i: f'=IF({x(base_key, i - 1)}>0,{x("depreciation", i)}/{x(base_key, i - 1)},"n/a")'
    w("dep_rate_hist", f"Depreciation % of opening {'gross' if gross else 'net'} block", both(dr), dr, fmt=F_PCT)
    if gross:
        rr = lambda i: f'=IF({x("gross_block", i - 1)}>0,{x("retirements", i)}/{x("gross_block", i - 1)},"n/a")'
        w("retire_rate_hist", "Retirements % of opening gross block", both(rr), rr, fmt=F_PCT)
    cap = lambda i: f"({x('closing_net', i)}+{x('cwip', i)}-{q(S_BS)}!{c(i)}{bs_r['lease_liabilities']})"
    s2c = lambda i: f'=IF({cap(i)}>0,{sales(i)}/{cap(i)},"n/a")'
    w("s2c_hist", "Sales-to-capital: revenue / (net block + CWIP - lease liabilities)", s2c, s2c, fmt=F_X)
    cr = lambda i: f'=IF({x("capex", i)}>0,{x("cwip", i)}/{x("capex", i)},"n/a")'
    w("cwip_ratio_hist", "CWIP / capex", cr, cr, fmt=F_X)


def write_working_capital(wb, ctx: Ctx):
    ws = wb.create_sheet(S_WC)
    fin, L, n = ctx.fin, ctx.fin.lines, ctx.n_act
    _title(ws, f"{fin.name} - Working Capital",
           "Days on year-end balances: DSO = receivables / revenue x 365; DIO = inventories / COGS x 365; DPO = "
           "trade payables / " + ("COGS" if ctx.drivers.dpo_basis == "cogs" else "total expenses") + " x 365 "
           "(the same definitions as the PDF report). Loans & advances are non-operating (held flat, outside working "
           "capital).", ctx.palette)
    _period_header(ws, ctx)
    R = ctx.rows[S_WC]
    c, dy = ctx.col, ctx.dy
    is_r = ctx.rows[S_IS]
    sales = lambda i: f"{q(S_IS)}!{c(i)}{is_r['sales']}"
    cogs = lambda i: f"{q(S_IS)}!{c(i)}{is_r['cogs']}"
    if ctx.drivers.dpo_basis == "cogs":
        pay_base = cogs
    else:
        pay_base = lambda i: f"({q(S_IS)}!{c(i)}{is_r['cogs']}+{q(S_IS)}!{c(i)}{is_r['opex']})"
    w = lambda *a, **k: _write_row(ws, ctx, S_WC, *a, **k)
    w("receivables", "Trade receivables", L["receivables"], lambda i: f"={sales(i)}*{dy('dso', i)}/365")
    w("inventory", "Inventories", L["inventory"], lambda i: f"={cogs(i)}*{dy('dio', i)}/365")
    w("trade_payables", "Trade payables", L["trade_payables"], lambda i: f"={pay_base(i)}*{dy('dpo', i)}/365")
    ol = [a + b for a, b in zip(L["other_liability_items"], L["advance_from_customers"])]
    w("other_ca", "Other operating assets (other asset items)", L["other_asset_items"],
      lambda i: f"={sales(i)}*{dy('other_ca_pct', i)}")
    w("other_liab", "Other liabilities (other items + customer advances)", ol,
      lambda i: f"={sales(i)}*{dy('other_liab_pct', i)}")
    nwc = lambda i: (f"={c(i)}{R['receivables']}+{c(i)}{R['inventory']}+{c(i)}{R['other_ca']}"
                     f"-{c(i)}{R['trade_payables']}-{c(i)}{R['other_liab']}")
    w("nwc", "Operating net working capital", nwc, nwc, bold=True, top_border=True)
    w("delta_nwc", "Change in net working capital", lambda i: None if i == 0 else f"={c(i)}{R['nwc']}-{c(i - 1)}{R['nwc']}",
      lambda i: f"={c(i)}{R['nwc']}-{c(i - 1)}{R['nwc']}")
    w("loans_advances", "Loans & advances (non-operating, held flat)", L["loans_advances"],
      lambda i: f"={c(i - 1)}{R['loans_advances']}")
    # n/a when the base is not positive (equity_agent.ratios.days returns None there)
    day = lambda bal, base: (lambda i: f'=IF({base(i)}>0,{c(i)}{R[bal]}/{base(i)}*365,"n/a")')
    ccc = lambda i: (f'=IF(OR(ISTEXT({c(i)}{R["dso"]}),ISTEXT({c(i)}{R["dpo"]})),"n/a",'
                     f'{c(i)}{R["dso"]}+N({c(i)}{R["dio"]})-{c(i)}{R["dpo"]})')
    dso, dio, dpo = day("receivables", sales), day("inventory", cogs), day("trade_payables", pay_base)
    w("dso", "Receivable days (DSO)", dso, dso, fmt=F_DAYS)
    w("dio", "Inventory days (DIO)", dio, dio, fmt=F_DAYS)
    w("dpo", "Payable days (DPO)" + ("" if ctx.drivers.dpo_basis == "cogs" else " on total expenses"), dpo, dpo, fmt=F_DAYS)
    w("ccc", "Cash conversion cycle (days)", ccc, ccc, fmt=F_DAYS, bold=True)


def write_cash_flow(wb, ctx: Ctx):
    ws = wb.create_sheet(S_CF)
    fin, L, n = ctx.fin, ctx.fin.lines, ctx.n_act
    _title(ws, f"{fin.name} - Cash Flow Statement",
           "Actual CFO/CFI/CFF are reported totals; component lines in actual years are derived from them. "
           "Forecast: indirect method from the model.", ctx.palette)
    _period_header(ws, ctx)
    R = ctx.rows[S_CF]
    c = ctx.col
    is_r, wc_r, ppe_r, bs_r = ctx.rows[S_IS], ctx.rows[S_WC], ctx.rows[S_PPE], ctx.rows[S_BS]
    w = lambda *a, **k: _write_row(ws, ctx, S_CF, *a, **k)
    np_ = lambda i: f"={q(S_IS)}!{c(i)}{is_r['net_profit']}"
    dep = lambda i: f"={q(S_IS)}!{c(i)}{is_r['depreciation']}"
    w("net_profit", "Net profit", np_, np_)
    w("depreciation", "Add: depreciation", dep, dep)
    w("wc_other", "Working capital & other items",
      lambda i: f"={c(i)}{R['cfo']}-{c(i)}{R['net_profit']}-{c(i)}{R['depreciation']}",
      lambda i: f"=-{q(S_WC)}!{c(i)}{wc_r['delta_nwc']}")
    w("cfo", "Cash from operating activities", L["cfo"],
      lambda i: f"={c(i)}{R['net_profit']}+{c(i)}{R['depreciation']}+{c(i)}{R['wc_other']}", bold=True, top_border=True)
    w("capex", "Capex", [-v for v in L["capex"]], lambda i: f"=-{q(S_PPE)}!{c(i)}{ppe_r['capex']}")
    w("other_investing", "Other investing (investments, acquisitions, interest received)",
      lambda i: f"={c(i)}{R['cfi']}-{c(i)}{R['capex']}", lambda i: 0)
    w("cfi", "Cash from investing activities", L["cfi"], lambda i: f"={c(i)}{R['capex']}+{c(i)}{R['other_investing']}",
      bold=True, top_border=True)
    w("dividends", "Dividends paid", [-v for v in L["dividends_paid"]], lambda i: f"=-{q(S_IS)}!{c(i)}{is_r['dividends']}")
    sch_r = ctx.rows[S_SCH]
    w("minority_dividends", "Dividends paid to minorities (forecast; actuals in other financing)", None,
      lambda i: f"=-{q(S_SCH)}!{c(i)}{sch_r['mi_div']}")
    lease = lambda i: f"=-{q(S_SCH)}!{c(i)}{sch_r['lease_repaid']}"
    w("lease_repaid", "Lease principal repaid", lease, lease)
    w("other_financing", "Borrowings & other financing (forecast: net new borrowing excl. leases)",
      lambda i: f"={c(i)}{R['cff']}-{c(i)}{R['dividends']}-{c(i)}{R['lease_repaid']}",
      lambda i: f"={q(S_SCH)}!{c(i)}{sch_r['debt_net']}")
    w("cff", "Cash from financing activities", L["cff"],
      lambda i: (f"={c(i)}{R['dividends']}+{c(i)}{R['minority_dividends']}+{c(i)}{R['lease_repaid']}"
                 f"+{c(i)}{R['other_financing']}"),
      bold=True, top_border=True)
    ncf = lambda i: f"={c(i)}{R['cfo']}+{c(i)}{R['cfi']}+{c(i)}{R['cff']}"
    w("net_cash_flow", "Net cash flow", L["net_cash_flow"], ncf, bold=True)
    w("opening_cash", "Opening cash & equivalents", lambda i: None if i == 0 else f"={c(i - 1)}{R['closing_cash']}",
      lambda i: f"={c(i - 1)}{R['closing_cash']}")
    w("closing_cash", "Closing cash & equivalents (actual: balance sheet)", lambda i: f"={q(S_BS)}!{c(i)}{bs_r['cash']}",
      lambda i: f"={c(i)}{R['opening_cash']}+{c(i)}{R['net_cash_flow']}", bold=True)
    fcf = lambda i: f"={c(i)}{R['cfo']}+{c(i)}{R['capex']}"  # capex is negative here; FCFF is on the DCF sheet
    w("fcf", "Free cash flow = CFO - capex (FCFF: DCF sheet)", fcf, fcf, bold=True)
    chk = lambda i: f"={c(i)}{R['cfo']}+{c(i)}{R['cfi']}+{c(i)}{R['cff']}-{c(i)}{R['net_cash_flow']}"
    w("cash_check", "Check: CFO + CFI + CFF - net cash flow (reported years: Screener's rounding; Checks sheet)", chk,
      chk, fmt='#,##0.0;-#,##0.0;0.0')
    w("memo_repayment", "Memo: repayment of borrowings (reported, Screener financing schedule)",
      L["repayment_of_borrowings"], None)
    w("memo_proceeds", "Memo: proceeds from shares issued (reported)", L["proceeds_from_shares"], None)


def write_balance_sheet(wb, ctx: Ctx):
    ws = wb.create_sheet(S_BS)
    fin, L, n = ctx.fin, ctx.fin.lines, ctx.n_act
    _title(ws, f"{fin.name} - Balance Sheet",
           "Actuals reported by Screener.in. Forecast cash comes from the Cash Flow sheet, so the balance check is a "
           "real check (no plug).", ctx.palette)
    _period_header(ws, ctx)
    R = ctx.rows[S_BS]
    c = ctx.col
    is_r, wc_r, ppe_r, cf_r = ctx.rows[S_IS], ctx.rows[S_WC], ctx.rows[S_PPE], ctx.rows[S_CF]
    w = lambda *a, **k: _write_row(ws, ctx, S_BS, *a, **k)
    flat = lambda key: (lambda i: f"={c(i - 1)}{R[key]}")
    _section(ws, R["h_le"], "Equity & liabilities", ctx.palette, ctx.n_all)
    w("equity_capital", "Equity share capital", L["equity_capital"], flat("equity_capital"))
    w("reserves", "Reserves", L["reserves"],
      lambda i: (f"={c(i - 1)}{R['reserves']}+{q(S_IS)}!{c(i)}{is_r['profit_attributable']}"
                 f"-{q(S_IS)}!{c(i)}{is_r['dividends']}"))
    te = lambda i: f"={c(i)}{R['equity_capital']}+{c(i)}{R['reserves']}"
    w("total_equity", "Total shareholders' equity", te, te, bold=True)
    sch = lambda key, i: f"{q(S_SCH)}!{c(i)}{ctx.r(S_SCH, key)}"
    w("minority_interest", "Minority interest (Schedules)", L["minority_interest"], lambda i: f"={sch('mi_close', i)}")
    w("lt_borrowings", "Long-term borrowings (forecast: + net new borrowing, Schedules)", L["lt_borrowings"],
      lambda i: f"={c(i - 1)}{R['lt_borrowings']}+{sch('debt_net', i)}", indent=1)
    w("st_borrowings", "Short-term borrowings", L["st_borrowings"], flat("st_borrowings"), indent=1)
    w("lease_liabilities", "Lease liabilities (Schedules)", L["lease_liabilities"],
      lambda i: f"={q(S_SCH)}!{c(i)}{ctx.r(S_SCH, 'lease_close')}", indent=1)
    w("other_borrowings", "Other borrowings", L["other_borrowings"], flat("other_borrowings"), indent=1)
    br = lambda i: (f"={c(i)}{R['lt_borrowings']}+{c(i)}{R['st_borrowings']}+{c(i)}{R['lease_liabilities']}"
                    f"+{c(i)}{R['other_borrowings']}")
    w("borrowings", "Total borrowings", br, br, bold=True)
    w("trade_payables", "Trade payables", lambda i: f"={q(S_WC)}!{c(i)}{wc_r['trade_payables']}",
      lambda i: f"={q(S_WC)}!{c(i)}{wc_r['trade_payables']}")
    w("other_liab", "Other liabilities & provisions", lambda i: f"={q(S_WC)}!{c(i)}{wc_r['other_liab']}",
      lambda i: f"={q(S_WC)}!{c(i)}{wc_r['other_liab']}")
    tl = lambda i: (f"={c(i)}{R['total_equity']}+{c(i)}{R['minority_interest']}+{c(i)}{R['borrowings']}"
                    f"+{c(i)}{R['trade_payables']}+{c(i)}{R['other_liab']}")
    w("total_liabilities", "TOTAL EQUITY & LIABILITIES", tl, tl, bold=True, top_border=True)
    _section(ws, R["h_a"], "Assets", ctx.palette, ctx.n_all)
    w("fixed_assets", "Net fixed assets", lambda i: f"={q(S_PPE)}!{c(i)}{ppe_r['closing_net']}",
      lambda i: f"={q(S_PPE)}!{c(i)}{ppe_r['closing_net']}")
    w("cwip", "Capital work in progress", lambda i: f"={q(S_PPE)}!{c(i)}{ppe_r['cwip']}",
      lambda i: f"={q(S_PPE)}!{c(i)}{ppe_r['cwip']}")
    w("investments", "Investments", L["investments"], flat("investments"))
    for key, lab in (("receivables", "Trade receivables"), ("inventory", "Inventories"),
                     ("other_ca", "Other operating assets"), ("loans_advances", "Loans & advances")):
        f = lambda i, key=key: f"={q(S_WC)}!{c(i)}{wc_r[key]}"
        w(key, lab, f, f)
    w("cash", "Cash & equivalents", L["cash"], lambda i: f"={q(S_CF)}!{c(i)}{cf_r['closing_cash']}")
    ta = lambda i: "=" + "+".join(f"{c(i)}{R[k]}" for k in ("fixed_assets", "cwip", "investments", "receivables",
                                                             "inventory", "cash", "other_ca", "loans_advances"))
    w("total_assets", "TOTAL ASSETS", ta, ta, bold=True, top_border=True)
    chk = lambda i: f"=ROUND({c(i)}{R['total_assets']}-{c(i)}{R['total_liabilities']},2)"
    w("balance_check", "Balance check (assets - liabilities) = 0", chk, chk, fmt='0.00;-0.00;0.00', bold=True)
    _section(ws, R["h_r"], "Returns & liquidity", ctx.palette, ctx.n_all)
    # Returns on average balances (prior and current year-end), as equity_agent.ratios: n/a in the first year.
    def on_avg(num, bal):
        def f(i):
            if i == 0:
                return "n/a"
            avg = f"({bal(i - 1)}+{bal(i)})/2"
            return f'=IF({avg}>0,{num(i)}/({avg}),"n/a")'
        return f

    np_ = lambda i: f"{q(S_IS)}!{c(i)}{is_r['net_profit']}"
    ebit_ = lambda i: f"({q(S_IS)}!{c(i)}{is_r['pbt']}+{q(S_IS)}!{c(i)}{is_r['interest']})"
    eq_ = lambda i: f"{c(i)}{R['total_equity']}"
    ta_ = lambda i: f"{c(i)}{R['total_assets']}"
    cap_ = lambda i: f"({c(i)}{R['total_equity']}+{c(i)}{R['borrowings']})"
    roa, roe, roce = on_avg(np_, ta_), on_avg(np_, eq_), on_avg(ebit_, cap_)
    de = lambda i: f"=IFERROR({c(i)}{R['borrowings']}/{c(i)}{R['total_equity']},NA())"
    ic = lambda i: f"={c(i)}{R['fixed_assets']}+{c(i)}{R['cwip']}+{q(S_WC)}!{c(i)}{wc_r['nwc']}"
    ca = lambda i: (f"={c(i)}{R['receivables']}+{c(i)}{R['inventory']}+{c(i)}{R['cash']}+{c(i)}{R['other_ca']}"
                    f"+{c(i)}{R['loans_advances']}")
    cl = lambda i: f"={c(i)}{R['trade_payables']}+{c(i)}{R['st_borrowings']}+{c(i)}{R['other_liab']}"
    cr = lambda i: f"=IFERROR({c(i)}{R['current_assets']}/{c(i)}{R['current_liabilities']},NA())"
    qr = lambda i: f"=IFERROR(({c(i)}{R['current_assets']}-{c(i)}{R['inventory']})/{c(i)}{R['current_liabilities']},NA())"
    cashr = lambda i: f"=IFERROR({c(i)}{R['cash']}/{c(i)}{R['current_liabilities']},NA())"
    w("roa", "Return on assets (net profit / average total assets)", roa, roa, fmt=F_PCT)
    w("roe", "Return on equity (net profit / average equity)", roe, roe, fmt=F_PCT)
    w("roce", "ROCE, pre-tax ((PBT + interest) / average (equity + borrowings))", roce, roce, fmt=F_PCT)
    w("debt_equity", "Debt / equity", de, de, fmt=F_X)
    w("invested_capital", "Operating invested capital (net block + CWIP + operating NWC)", ic, ic)
    w("current_assets", "Current assets (approx.: receivables + inventory + cash + other assets)", ca, ca)
    w("current_liabilities", "Current liabilities (approx.: payables + ST borrowings + other liabilities)", cl, cl)
    w("current_ratio", "Current ratio (approx.)", cr, cr, fmt=F_X)
    w("quick_ratio", "Quick ratio (approx.)", qr, qr, fmt=F_X)
    w("cash_ratio", "Cash ratio (approx.)", cashr, cashr, fmt=F_X)
