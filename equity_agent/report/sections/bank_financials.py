"""Financial analysis of a lender: the return-on-equity tree (return on assets x leverage), the balance sheet and
its funding, and leverage against the model's bound."""
from __future__ import annotations

from reportlab.platypus import Paragraph, Spacer

from ...bank.checks import leverage_bound
from ..common import R, pair
from ..layout import section_title
from ..styles import CONTENT_W, HALF_W, RS, data_table, fmt_num, fmt_pct
from .bank_common import chart_exhibit, label_share as label_share_for, lender_metrics, pick, window


def year_table(r: R, m: dict, idx, spec, label_share: float = 0.3, corner: str = "", width: float = CONTENT_W):
    """Rows of (label, key or list, formatter, bold) over the year columns ``idx``; forecast columns shaded."""
    heads = pick(m, "labels", idx)
    n = m["n_actual"]
    rows = [[r.P(corner, "thl")] + [r.P(h, "th") for h in heads]]
    totals, sections = [], []
    for k, (lab, key, fmt, bold) in enumerate(spec, 1):
        if key is None:
            sections.append(k)
            rows.append([r.P(f"<b>{lab}</b>", "tdl")] + [r.P("", "td") for _ in heads])
            continue
        vals = pick(m, key, idx) if isinstance(key, str) else [key[i] for i in idx]
        if bold:
            totals.append(k)
        rows.append([r.P(f"<b>{lab}</b>" if bold else lab, "tdl")] +
                    [r.P(fmt(x) if x is not None else "n/a", "tdb" if bold else "td") for x in vals])
    lw = width * label_share_for(m, label_share)
    est = [k + 1 for k, i in enumerate(idx) if i >= n]
    return data_table(r.theme, rows, [lw] + [(width - lw) / len(heads)] * len(heads), estimate_cols=est,
                      total_rows=totals, section_rows=sections)


def dupont_table(r: R, m: dict, idx):
    p2 = lambda x: fmt_pct(x, 2)
    neg = lambda xs: [None if x is None else -x for x in xs]
    spec = [("Net interest income", "nii_ratio", p2, False),
            ("+ Other income", "oi_all_ratio", p2, False),
            ("- Expenses incl. provisions", neg(m["expense_ratio"]), p2, False),
            ("= Profit before tax", "pbt_ratio", p2, True),
            ("- Tax", neg(m["tax_ratio"]), p2, False),
            ("= Return on assets (ROA)", "roa", p2, True),
            ("x Leverage: average assets / average net worth", "avg_leverage", lambda x: f"{x:.1f}x", False),
            ("= Return on equity, profit after tax", "roe_pat", fmt_pct, True),
            ("Return on equity, attributable profit", "roe", fmt_pct, False)]
    return year_table(r, m, idx, spec, 0.32, "% of average total assets")


def performance(r: R, num: int) -> list:
    res = r.res
    f, v = res.fin, res.valuation
    m = lender_metrics(res)
    idx = window(m)
    n = m["n_actual"]
    out = section_title(r.theme, "Financial analysis: return on assets x leverage", num)
    last = n - 1
    out.append(Paragraph(
        f"A lender's return on equity is its return on assets multiplied by leverage. In "
        f"FY{f.years[-1] % 100:02d} the {'bank' if f.kind == 'bank' else 'NBFC'} "
        f"earned {fmt_pct(m['roa'][last], 2)} on average total assets at {m['avg_leverage'][last]:.1f}x average "
        f"leverage: a return on equity of {fmt_pct(m['roe_pat'][last])} before the minority share "
        f"({fmt_pct(m['roe'][last])} on attributable profit), against a cost of equity of {v.ke_base:.1%}. "
        f"The forecast has {fmt_pct(m['roa'][-1], 2)} and {fmt_pct(m['roe'][-1])} in "
        f"{res.forecast.year_labels[-1]} at {m['avg_leverage'][-1]:.1f}x.", r.st["body"]))
    out.append(r.ex.make("Return-on-equity tree (DuPont for a lender): income and costs as a share of average "
                         "total assets, then leverage", dupont_table(r, m, idx),
                         "Screener.in, model estimates. Expenses = operating costs, provisions and depreciation "
                         "(Screener does not separate provisions). Other income in reported years includes "
                         "exceptional items, so the tree adds up to reported profit before tax."))
    drawn = [k for k in ("roe", "roa_tree") if r.ex.number(k)]
    if len(drawn) < 2:  # normally both are in the story in charts; drawn here only when they are not
        left = chart_exhibit(r, "roe", HALF_W, 150, "fin_roe")
        right = chart_exhibit(r, "roa_tree", HALF_W, 150, "fin_roa")
        if left is not None and right is not None:
            out.append(pair(left, right))
    return out


def balance_sheet(r: R, num: int) -> list:
    res = r.res
    f = res.fin
    m = lender_metrics(res)
    idx = window(m)
    out = section_title(r.theme, "Balance sheet, funding and leverage", num)
    pg = lambda x: fmt_pct(x, 1, True)
    spec = [("Total assets", "total_assets", fmt_num, True), ("  growth", "asset_growth", pg, False),
            ("Net worth", "total_equity", fmt_num, False)]
    if f.deposits_reported:
        spec += [("Deposits", "deposits", fmt_num, False), ("Borrowings", "borrowings", fmt_num, False),
                 ("  deposit share of funding", "deposit_share", fmt_pct, False)]
    else:
        spec += [("Borrowings (no Deposits row)", "funding", fmt_num, False)]
    spec += [("Other liabilities", "other_liabilities", fmt_num, False),
             ("Investments", "investments", fmt_num, False), ("  share of total assets", "investment_share", fmt_pct, False),
             ("Other assets incl. loans", "other_assets", fmt_num, False),
             ("Net worth / total assets", "equity_share", fmt_pct, False),
             ("Leverage (assets / net worth)", "leverage", lambda x: f"{x:.1f}x", True)]
    out.append(r.ex.make(f"Balance sheet structure ({RS} Cr)", year_table(r, m, idx, spec, 0.24, f"{RS} Cr"),
                         "Screener.in, model estimates. Forecast: total assets grow with the growth driver, net "
                         "worth with retained profit, and funding is the balancing item, split by the last "
                         "reported deposit share. Screener has no usable history of advances (loans are inside "
                         "'Other assets')."))
    b = leverage_bound(f, res.cfg)
    fc = res.forecast
    lev = fc.lines["leverage"]
    worst = max(range(len(lev)), key=lambda t: lev[t])
    short = fc.lines["total_assets"][worst] / b["bound"] - fc.lines["total_equity"][worst]
    rows = [[r.P("Leverage and the model's bound", "thl"), r.P("Value", "th")],
            [r.P(f"Latest reported (FY{f.years[-1] % 100:02d})", "tdl"), r.P(f"{b['latest']:.1f}x", "td")],
            [r.P(f"Highest year end of the last {b['years']} years", "tdl"), r.P(f"{b['own_max']:.1f}x", "td")],
            [r.P("Own bound (highest x headroom)", "tdl"), r.P(f"{b['own_bound']:.1f}x", "td")],
            [r.P(f"Ceiling for a {'bank' if f.kind == 'bank' else 'NBFC'} (config)", "tdl"),
             r.P(f"{b['ceiling']:.1f}x", "td")],
            [r.P("<b>Bound used (the lower)</b>", "tdl"), r.P(f"<b>{b['bound']:.1f}x</b>", "tdb")],
            [r.P(f"Highest forecast leverage ({fc.year_labels[worst]})", "tdl"), r.P(f"{lev[worst]:.1f}x", "td")],
            [r.P(f"Net worth short of the bound in that year ({RS} Cr)", "tdl"),
             r.P(fmt_num(short) if short > 0 else "none", "td")]]
    # the leverage chart is drawn once: here, unless a thesis point already shows it
    chart = None if r.ex.number("leverage") else chart_exhibit(r, "leverage", HALF_W, 150, "fin_leverage")
    table = r.ex.make("Leverage the forecast needs against the bound",
                      [data_table(r.theme, rows, [HALF_W * 0.72, HALF_W * 0.28], total_rows=(5,)), Spacer(1, 2),
                       r.P("The model issues no new equity and does not cap growth: leverage is an output. Above "
                           "the bound the flag FORECAST_LEVERAGE states the shortfall.", "small")],
                      "Screener.in, config/market.json (bank.leverage), model", width=HALF_W)
    out.append(pair(chart, table) if chart is not None else table)
    return out
