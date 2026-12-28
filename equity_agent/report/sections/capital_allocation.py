"""Operating leverage and capital allocation (non-financial companies): DOL, incremental EBITDA margin and 3-year
ROIIC for the last reported years and FY1E/FY2E, how cash from operations was used over the cumulative window, and
the uses of cash by year. Every number comes from ``equity_agent/capital_allocation.py`` and
``ratios.operating_leverage``; the Capital Allocation sheet of the workbook has every year as live formulas."""
from __future__ import annotations

from reportlab.platypus import Paragraph

from ...capital_allocation import SHORT_LABELS, USE_KEYS, capital_allocation
from ...ratios import operating_leverage
from ..common import R
from ..layout import section_title
from ..styles import CONTENT_W, data_table, fmt_num, fmt_pct, fmt_x

TITLE = "Operating leverage and capital allocation"
SOURCE = "Screener.in cash-flow schedules; model"
OL_TITLE = "Operating leverage and returns on incremental capital"
USES_TITLE = "Uses of cash by year (₹ Cr)"
REPORTED_YEARS = 5
CHART_H = 118

OL_ROWS = (("sales_growth", "Revenue growth", fmt_pct), ("ebit_growth", "Operating EBIT growth", fmt_pct),
           ("dol", "Degree of operating leverage (x)", lambda v: fmt_x(v, 1)),
           ("incremental_ebitda_margin", "Incremental EBITDA margin", fmt_pct),
           ("roiic_3y", "ROIIC, 3-year", fmt_pct))
CHART_LABELS = {"capex": "Capex", "acquisitions": "Acquisitions", "net_investments": "Net\ntreasury",
                "other_investing": "Other\ninvesting", "dividends": "Dividends", "lease_principal": "Lease\nprincipal",
                "net_debt_repaid": "Net debt\nrepaid", "interest_paid": "Interest\npaid", "equity_raised": "Equity\nraised",
                "other_financing": "Other fin.\n(buybacks)", "net_change_in_cash": "Change\nin cash"}


def uses_title(ca: dict) -> str:
    w = ca["window"]
    return f"How cash from operations was used, {w['first']}-{w['last']}"


def capital_allocation_section(r: R, num: int) -> list:
    res = r.res
    f, fc = res.fin, res.forecast
    ca = capital_allocation(res)
    ol = operating_leverage(res)
    w = ca["window"]
    out = section_title(r.theme, TITLE, num)
    out.append(r.P(
        "Operating leverage on operating EBIT (EBITDA - depreciation): degree of operating leverage = EBIT growth / "
        "revenue growth; incremental EBITDA margin = change in EBITDA / change in revenue; ROIIC = change in NOPAT / "
        "change in operating invested capital over 3 years. Uses of cash from operations (CFO) come from the reported "
        "cash-flow lines; every use is an outflow shown as a positive number, so the uses sum to CFO. Buybacks sit in "
        "other financing (Screener has no buyback line); equity raised is a negative use.", "small"))

    # ---- operating leverage -------------------------------------------- #
    labels = f.year_labels + fc.year_labels
    idx = list(range(max(0, f.n - REPORTED_YEARS), f.n)) + [f.n + k for k in range(min(2, len(fc.years)))]
    rows = [[r.P("Ratio", "thl")] + [r.P(labels[i], "th") for i in idx]]
    for key, label, fmt in OL_ROWS:
        rows.append([r.P(label, "tdl")] + [r.P(fmt(ol[key][i]), "td") for i in idx])
    lw = CONTENT_W * 0.30
    cw = (CONTENT_W - lw) / len(idx)
    est = [j + 1 for j, i in enumerate(idx) if i >= f.n]
    out.append(r.ex.make(OL_TITLE, data_table(r.theme, rows, [lw] + [cw] * len(idx), estimate_cols=est), SOURCE))

    # ---- window shares chart --------------------------------------------- #
    shares = w["shares_of_cfo"]
    if w["totals"]["cfo"] > 0:
        keys = [k for k in USE_KEYS if round(shares[k], 4) != 0]
        p = r.charts.bars("capital_allocation", [CHART_LABELS[k] for k in keys], [shares[k] for k in keys],
                          CONTENT_W, CHART_H, pct=True, rotation=0)
        chart = r.img(p, CONTENT_W, CHART_H)
    else:
        chart = r.P(f"Cash from operations over {w['first']}-{w['last']} was not positive "
                    f"({fmt_num(w['totals']['cfo'])} ₹ Cr), so its uses cannot be shown as shares.", "small")
    out.append(r.ex.make(uses_title(ca), chart, SOURCE + " (share of the window's total CFO)"))

    # ---- uses by year ---------------------------------------------------- #
    k0 = f.n - w["years"]
    yrs = list(range(k0, f.n))
    head = ([r.P("₹ Cr", "thl")] + [r.P(f.year_labels[i], "th") for i in yrs]
            + [r.P(f"Total {w['first']}-{w['last']}", "th"), r.P("Share of CFO", "th")])
    cfo_share = fmt_pct(1.0) if w["totals"]["cfo"] > 0 else "n/a"
    rows = [head, [r.P(f"<b>{SHORT_LABELS['cfo']}</b>", "tdl")]
            + [r.P(fmt_num(ca["rows"]["cfo"][i]), "td") for i in yrs]
            + [r.P(fmt_num(w["totals"]["cfo"]), "td"), r.P(cfo_share, "td")]]
    for k in USE_KEYS:
        rows.append([r.P(SHORT_LABELS[k], "tdl")] + [r.P(fmt_num(ca["rows"][k][i]), "td") for i in yrs]
                    + [r.P(fmt_num(w["totals"][k]), "td"), r.P(fmt_pct(shares[k]), "td")])
    lw = CONTENT_W * 0.27
    cw = (CONTENT_W - lw) / (len(yrs) + 2)
    table = data_table(r.theme, rows, [lw] + [cw] * (len(yrs) + 2), total_rows=(len(rows) - 1,))
    out.append(r.ex.make(USES_TITLE, table, SOURCE))
    out.extend(Paragraph(s, r.st["bul"], bulletText="■") for s in ca["text"])
    return out
