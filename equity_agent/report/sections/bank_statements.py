"""Financial statements of a lender: income statement, balance sheet, per-share data and ratios (5 reported + 5
forecast years). A lender's statements have no cost of goods, working capital or capex, and Screener's cash-flow
statement is not used for lenders."""
from __future__ import annotations

from ..common import R
from ..layout import section_title
from ..styles import RS, fmt_num, fmt_pct, fmt_x
from .bank_common import lender_metrics, window


def financial_statements(r: R, num: int) -> list:
    res = r.res
    f, fc = res.fin, res.forecast
    L, F = f.lines, fc.lines
    m = lender_metrics(res)
    idx = window(m)
    n, nf = f.n, len(fc.years)
    none = [None] * nf
    pg = lambda x: fmt_pct(x, 1, True)
    two = lambda x: fmt_num(x, 2)
    out = section_title(r.theme, "Financial statements", num)
    tax_rate = [t / p if p else None for t, p in zip(m["tax"], m["pbt"])]
    inc = [("Interest earned", list(L["interest_earned"]) + none, fmt_num, False),
           ("Interest expended", list(L["interest_expended"]) + none, fmt_num, False),
           ("Net interest income", "nii", fmt_num, True), ("  growth", "nii_growth", pg, False),
           ("Other income", "other_income", fmt_num, False),
           ("  of which exceptional items", list(L["exceptional_items"]) + [0.0] * nf, fmt_num, False),
           ("Expenses incl. provisions", "operating_cost", fmt_num, False),
           ("  of which employee cost", list(L["employee_cost"]) + none, fmt_num, False),
           ("Profit before tax", "pbt", fmt_num, True), ("Tax", "tax", fmt_num, False),
           ("  effective tax rate", tax_rate, fmt_pct, False),
           ("Profit after tax", "net_profit", fmt_num, True),
           ("Minority share", "minority_share", fmt_num, False),
           ("Attributable profit", "profit_attributable", fmt_num, True),
           (f"EPS ({RS})", "eps", two, False), ("  growth", "eps_growth", pg, False),
           (f"Dividend per share ({RS})", "dps", two, False), ("  payout", "payout", fmt_pct, False)]
    out.append(r.ex.make(f"Income statement ({RS} Cr)", _table(r, m, idx, inc),
                         f"Screener.in ({f.view}), model estimates. Interest earned and expended, and employee "
                         "cost, are reported figures only: the model forecasts net interest income and one "
                         "combined expense line" + (" (with the bank build: operating costs and provisions, shown "
                                                    "in the forecasts section)." if res.build is not None else ".")))
    bs = [("Liabilities and net worth", None, None, False),
          ("Equity capital", list(L["equity_capital"]) + none, fmt_num, False),
          ("Reserves", list(L["reserves"]) + none, fmt_num, False),
          ("Net worth", "total_equity", fmt_num, True)]
    if f.deposits_reported:
        bs += [("Deposits", "deposits", fmt_num, False), ("Borrowings", "borrowings", fmt_num, False)]
    else:
        bs += [("Borrowings", "funding", fmt_num, False)]
    bs += [("Other liabilities", "other_liabilities", fmt_num, False),
           ("Total liabilities", "total_liabilities", fmt_num, True),
           ("Assets", None, None, False),
           ("Fixed assets incl. WIP", "fixed_assets", fmt_num, False),
           ("Investments", "investments", fmt_num, False),
           ("Other assets incl. loans", "other_assets", fmt_num, False),
           ("Total assets", "total_assets", fmt_num, True), ("  growth", "asset_growth", pg, False)]
    out.append(r.ex.make(f"Balance sheet ({RS} Cr)", _table(r, m, idx, bs),
                         f"Screener.in ({f.view}), model estimates. Forecast: net worth = opening net worth + "
                         "attributable profit - dividends (no new equity); funding (deposits and borrowings) is "
                         "the balancing item. Screener shows loans inside 'Other assets' in annual years."))
    p2 = lambda x: fmt_pct(x, 2)
    ratios = [("Per share", None, None, False),
              (f"EPS ({RS})", "eps", two, False), (f"Book value per share ({RS})", "bvps", two, False),
              (f"Dividend per share ({RS})", "dps", two, False),
              ("Returns and leverage", None, None, False),
              ("Return on equity", "roe", fmt_pct, False),
              ("Return on assets", "roa", p2, False),
              ("Leverage (assets / net worth, year end)", "leverage", lambda x: f"{x:.1f}x", False),
              ("Share of average total assets", None, None, False),
              ("Net interest income", "nii_ratio", p2, False),
              ("Other income (excl. exceptional items)", "other_income_ratio", p2, False),
              ("Expenses incl. provisions", "expense_ratio", p2, False),
              ("Valuation at the current price", None, None, False),
              ("P/E (x)", "pe", fmt_x, False), ("Price to book (x)", "pb", lambda x: fmt_x(x, 2), False),
              ("Dividend yield", "div_yield", fmt_pct, False)]
    out.append(r.ex.make("Per-share data, returns and ratios", _table(r, m, idx, ratios, 0.3),
                         "Screener.in, model estimates. ROE = attributable profit / average net worth; ROA = "
                         "profit after tax / average total assets. Multiples for every year at the current price."))
    return out


def _table(r: R, m: dict, idx, spec, label_share: float = 0.24):
    """``year_table`` with reported-only rows left blank in the forecast columns."""
    from ..styles import CONTENT_W, data_table
    from .bank_common import label_share as label_share_for, pick

    heads = pick(m, "labels", idx)
    n = m["n_actual"]
    rows = [[r.P(f"{RS} Cr", "thl")] + [r.P(h, "th") for h in heads]]
    totals, sections = [], []
    for k, (lab, key, fmt, bold) in enumerate(spec, 1):
        if key is None:
            sections.append(k)
            rows.append([r.P(f"<b>{lab}</b>", "tdl")] + [r.P("", "td") for _ in heads])
            continue
        vals = pick(m, key, idx) if isinstance(key, str) else [key[i] for i in idx]
        if bold:
            totals.append(k)
        cells = []
        for i, x in zip(idx, vals):
            txt = fmt(x) if x is not None else ("" if i >= n else "n/a")
            cells.append(r.P(txt, "tdb" if bold else "td"))
        rows.append([r.P(f"<b>{lab}</b>" if bold else lab, "tdl")] + cells)
    lw = CONTENT_W * label_share_for(m, label_share)
    est = [k + 1 for k, i in enumerate(idx) if i >= n]
    return data_table(r.theme, rows, [lw] + [(CONTENT_W - lw) / len(heads)] * len(heads), estimate_cols=est,
                      total_rows=totals, section_rows=sections)
