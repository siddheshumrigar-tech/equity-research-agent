"""Ratios sheet: DuPont, returns and valuation multiples."""
from __future__ import annotations

from .base import (F_EPS, F_NUM, F_PCT, F_X, F_X1, S_BS, S_CF, S_IS, S_RAT, S_SCH, Ctx, _layout, _period_header,
                   _section, _title, _write_row, q)

RAT_KEYS = [("h_dupont",), "net_margin", "asset_turnover", "equity_multiplier", "roe_dupont", "roe_bs", None,
            ("h_roic",), "ebit_operating", "tax_rate", "nopat", "invested_capital", "roic", "roce", None,
            ("h_lev",), "net_debt_ebitda", "dscr", None,
            ("h_ps",), "shares", "eps", "bvps", "dps", "fcf", "fcfps", None,
            ("h_cmp",), "price_cmp", "pe_cmp", "pb_cmp", "ev_cmp", "ev_ebitda_cmp", "fcf_yield_cmp", "div_yield_cmp",
            "ev_sales_cmp", "ps_cmp", "ev_ebit_cmp", "earnings_yield_cmp", "peg_cmp", None,
            ("h_tgt",), "price_tgt", "pe_tgt", "pb_tgt", "ev_tgt", "ev_ebitda_tgt", "fcf_yield_tgt", "div_yield_tgt",
            "ev_sales_tgt", "ps_tgt", "ev_ebit_tgt", "earnings_yield_tgt", "peg_tgt"]


def write_ratios(wb, ctx: Ctx):
    """Ratios sheet (after Schedules): DuPont, ROIC, per-share data and multiples by year at the current price and at
    the target, as live formulas on the statements; definitions in ``equity_agent.ratios`` (``extended``,
    ``multiples``), checked cell by cell in tests/test_ratios_sheet.py."""
    from ..ratios import EXTENDED_LABELS, MULTIPLE_LABELS

    ws = wb.create_sheet(S_RAT, index=wb.sheetnames.index(S_SCH) + 1)
    fin = ctx.fin
    _title(ws, f"{fin.name} - Ratios",
           "DuPont, return on invested capital, per-share data and valuation multiples by year (reported and "
           "forecast), at the current price and at the 12-month target. Returns use average balances, so the first "
           "reported year has none.", ctx.palette)
    _period_header(ws, ctx)
    ctx.rows[S_RAT] = R = _layout(RAT_KEYS)
    c = ctx.col
    w = lambda key, label, f, fmt=F_PCT, bold=False: _write_row(ws, ctx, S_RAT, key, label, f, f, fmt=fmt, bold=bold)
    x = lambda sheet, key, i: f"{q(sheet)}!{c(i)}{ctx.r(sheet, key)}"
    me = lambda key, i: f"{c(i)}{R[key]}"
    num = lambda key, i: f"ISNUMBER({me(key, i)})"

    def avg(sheet, key, i):
        return f"({x(sheet, key, i - 1)}+{x(sheet, key, i)})/2"

    pal = ctx.palette
    _section(ws, R["h_dupont"], "DuPont: ROE = net margin x asset turnover x equity multiplier", pal, ctx.n_all)
    w("net_margin", EXTENDED_LABELS["net_margin"],
      lambda i: f'=IF({x(S_IS, "sales", i)}>0,{x(S_IS, "net_profit", i)}/{x(S_IS, "sales", i)},"n/a")')
    w("asset_turnover", EXTENDED_LABELS["asset_turnover"],
      lambda i: "n/a" if i == 0 else (f'=IF({avg(S_BS, "total_assets", i)}>0,{x(S_IS, "sales", i)}/'
                                      f'({avg(S_BS, "total_assets", i)}),"n/a")'), fmt=F_X)
    w("equity_multiplier", EXTENDED_LABELS["equity_multiplier"],
      lambda i: "n/a" if i == 0 else (f'=IF({avg(S_BS, "total_equity", i)}>0,({avg(S_BS, "total_assets", i)})/'
                                      f'({avg(S_BS, "total_equity", i)}),"n/a")'), fmt=F_X)
    w("roe_dupont", EXTENDED_LABELS["roe_dupont"],
      lambda i: (f'=IF(AND({num("net_margin", i)},{num("asset_turnover", i)},{num("equity_multiplier", i)}),'
                 f'{me("net_margin", i)}*{me("asset_turnover", i)}*{me("equity_multiplier", i)},"n/a")'), bold=True)
    w("roe_bs", "ROE on the Balance Sheet (check: same)", lambda i: f"={x(S_BS, 'roe', i)}")

    _section(ws, R["h_roic"], "Return on invested capital", pal, ctx.n_all)
    w("ebit_operating", EXTENDED_LABELS["ebit_operating"],
      lambda i: f"={x(S_IS, 'ebitda', i)}-{x(S_IS, 'depreciation', i)}", fmt=F_NUM)
    w("tax_rate", EXTENDED_LABELS["tax_rate"],
      lambda i: f'=IF({x(S_IS, "pbt", i)}>0,{x(S_IS, "tax", i)}/{x(S_IS, "pbt", i)},"n/a")')
    w("nopat", EXTENDED_LABELS["nopat"],
      lambda i: f'=IF({num("tax_rate", i)},{me("ebit_operating", i)}*(1-{me("tax_rate", i)}),"n/a")', fmt=F_NUM)
    w("invested_capital", EXTENDED_LABELS["invested_capital"], lambda i: f"={x(S_BS, 'invested_capital', i)}",
      fmt=F_NUM)
    w("roic", EXTENDED_LABELS["roic"],
      lambda i: "n/a" if i == 0 else (f'=IF(AND({num("nopat", i)},({c(i - 1)}{R["invested_capital"]}+'
                                      f'{me("invested_capital", i)})/2>0),{me("nopat", i)}/(({c(i - 1)}'
                                      f'{R["invested_capital"]}+{me("invested_capital", i)})/2),"n/a")'), bold=True)
    w("roce", "ROCE, pre-tax (Balance Sheet)", lambda i: f"={x(S_BS, 'roce', i)}")

    _section(ws, R["h_lev"], "Leverage and debt service", pal, ctx.n_all)
    w("net_debt_ebitda", EXTENDED_LABELS["net_debt_ebitda"],
      lambda i: (f'=IF({x(S_IS, "ebitda", i)}>0,({x(S_BS, "borrowings", i)}-{x(S_BS, "cash", i)}'
                 f'-{x(S_BS, "investments", i)})/{x(S_IS, "ebitda", i)},"n/a")'), fmt=F_X1)
    # DSCR: reported years only (the forecast has no gross repayment); Schedules lease_repaid is the positive repayment
    ds_den = lambda i: f"{x(S_IS, 'interest', i)}+{x(S_SCH, 'lease_repaid', i)}+{x(S_CF, 'memo_repayment', i)}"
    _write_row(ws, ctx, S_RAT, "dscr", EXTENDED_LABELS["dscr"],
               lambda i: (f'=IF(({ds_den(i)})>0,({x(S_IS, "net_profit", i)}+{x(S_IS, "depreciation", i)}'
                          f'+{x(S_IS, "interest", i)})/({ds_den(i)}),"n/a")'),
               lambda i: "n/a", fmt=F_X1)

    _section(ws, R["h_ps"], "Per share (that year's share count; forecast at the valuation count)", pal, ctx.n_all)
    per = lambda f: (lambda i: f'=IF(AND({num("shares", i)},N({me("shares", i)})>0),({f(i)})/{me("shares", i)},"n/a")')
    w("shares", EXTENDED_LABELS["shares"], lambda i: f"={x(S_SCH, 'shares', i)}", fmt='#,##0.00')
    w("eps", EXTENDED_LABELS["eps"], lambda i: f"={x(S_IS, 'eps', i)}", fmt=F_EPS)
    w("bvps", EXTENDED_LABELS["bvps"], per(lambda i: x(S_BS, "total_equity", i)), fmt=F_EPS)
    w("dps", EXTENDED_LABELS["dps"], per(lambda i: x(S_IS, "dividends", i)), fmt=F_EPS)
    w("fcf", EXTENDED_LABELS["fcf"], lambda i: f"={x(S_CF, 'cfo', i)}+{x(S_CF, 'capex', i)}", fmt=F_NUM)
    w("fcfps", EXTENDED_LABELS["fcfps"], per(lambda i: me("fcf", i)), fmt=F_EPS)

    for tag, sfx, ref, title in (("CMP", "cmp", ctx.drv["price"], "Multiples at the current price"),
                                 ("target", "tgt", ctx.refs["target"], "Multiples at the 12-month target")):
        _section(ws, R[f"h_{sfx}"], f"{title} (EV on each year-end balance sheet: price x shares + borrowings "
                                    f"incl. leases + minority - cash - investments)", pal, ctx.n_all)
        P = lambda i, sfx=sfx: me(f"price_{sfx}", i)
        k = lambda key, sfx=sfx: f"{key}_{sfx}"
        w(k("price"), f"Price (₹) at {tag}", lambda i, ref=ref: f"={ref}", fmt=F_EPS)
        w(k("pe"), f"{MULTIPLE_LABELS['pe']} at {tag}",
          lambda i, P=P: f'=IF(AND({num("eps", i)},N({me("eps", i)})>0),{P(i)}/{me("eps", i)},"n/a")', fmt=F_X1)
        w(k("pb"), f"{MULTIPLE_LABELS['pb']} at {tag}",
          lambda i, P=P: f'=IF(AND({num("bvps", i)},N({me("bvps", i)})>0),{P(i)}/{me("bvps", i)},"n/a")', fmt=F_X1)
        w(k("ev"), f"{MULTIPLE_LABELS['ev']} at {tag}",
          lambda i, P=P: (f'=IF({num("shares", i)},{P(i)}*{me("shares", i)}+{x(S_BS, "borrowings", i)}'
                          f'+{x(S_BS, "minority_interest", i)}-{x(S_BS, "cash", i)}-{x(S_BS, "investments", i)},"n/a")'),
          fmt=F_NUM)
        w(k("ev_ebitda"), f"{MULTIPLE_LABELS['ev_ebitda']} at {tag}",
          lambda i, k=k: (f'=IF(AND({num(k("ev"), i)},{x(S_IS, "ebitda", i)}>0),{me(k("ev"), i)}/'
                          f'{x(S_IS, "ebitda", i)},"n/a")'), fmt=F_X1, bold=True)
        w(k("fcf_yield"), f"{MULTIPLE_LABELS['fcf_yield']} at {tag}",
          lambda i, P=P: f'=IF({num("fcfps", i)},{me("fcfps", i)}/{P(i)},"n/a")')
        w(k("div_yield"), f"{MULTIPLE_LABELS['div_yield']} at {tag}",
          lambda i, P=P: f'=IF({num("dps", i)},{me("dps", i)}/{P(i)},"n/a")')
        w(k("ev_sales"), f"{MULTIPLE_LABELS['ev_sales']} at {tag}",
          lambda i, k=k: (f'=IF(AND({num(k("ev"), i)},{x(S_IS, "sales", i)}>0),{me(k("ev"), i)}/'
                          f'{x(S_IS, "sales", i)},"n/a")'), fmt=F_X1)
        w(k("ps"), f"{MULTIPLE_LABELS['ps']} at {tag}",
          lambda i, P=P: (f'=IF(AND({num("shares", i)},N({me("shares", i)})>0,{x(S_IS, "sales", i)}>0),'
                          f'{P(i)}*{me("shares", i)}/{x(S_IS, "sales", i)},"n/a")'), fmt=F_X1)
        w(k("ev_ebit"), f"{MULTIPLE_LABELS['ev_ebit']} at {tag}",
          lambda i, k=k: (f'=IF(AND({num(k("ev"), i)},{num("ebit_operating", i)},N({me("ebit_operating", i)})>0),'
                          f'{me(k("ev"), i)}/{me("ebit_operating", i)},"n/a")'), fmt=F_X1)
        w(k("earnings_yield"), f"{MULTIPLE_LABELS['earnings_yield']} at {tag}",
          lambda i, k=k: (f'=IF(AND({num(k("ev"), i)},N({me(k("ev"), i)})>0,{num("ebit_operating", i)}),'
                          f'{me("ebit_operating", i)}/{me(k("ev"), i)},"n/a")'))

        def peg(i, k=k):
            if i == 0:
                return "n/a"
            e0, e1 = f"{c(i - 1)}{R['eps']}", me("eps", i)
            g = f"({e1}/{e0}-1)"
            return (f'=IF(AND({num(k("pe"), i)},ISNUMBER({e0}),N({e0})>0,{num("eps", i)}),'
                    f'IF({g}>0,{me(k("pe"), i)}/({g}*100),"n/a"),"n/a")')
        w(k("peg"), f"{MULTIPLE_LABELS['peg']} at {tag}", peg, fmt=F_X1)
    ws.sheet_view.showGridLines = False
