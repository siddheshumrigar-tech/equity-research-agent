"""One definition per ratio for the subject company, used by the PDF report, the Excel model and the agent files.

Series cover every reported year followed by every forecast year.

* Gross margin = (revenue - cost of revenue) / revenue. Cost of revenue follows ``fin.cost_basis``.
* Returns use average balances (prior and current year-end), so the first reported year has none:
  ROE = net profit / average equity (equity capital + reserves); ROA = net profit / average total assets;
  ROCE (pre-tax) = (PBT + interest) / average (equity + borrowings). The peer tables use the same ROE and ROCE.
* Working-capital days use year-end balances: DSO = receivables / revenue x 365; DIO = inventory / cost of
  revenue x 365; DPO = trade payables / payables base x 365, where the base is cost of revenue, or total expenses
  when ``drivers.dpo_basis`` is "expenses"; cash conversion cycle = DSO + DIO - DPO.
* Enterprise value = market cap + borrowings (incl. lease liabilities) + minority interest - cash - investments, on
  the latest reported balance sheet, for the company and every peer (``enterprise_value``).
* Leverage (``extended``): net debt / EBITDA = (borrowings - cash - investments) / EBITDA (EBITDA > 0); DSCR =
  (PAT + depreciation + interest) / (interest + lease principal repaid + Screener's gross "Repayment of
  borrowings"), reported years only (the forecast has no gross repayment).
* Multiples by year (``multiples``, at the current price and at the target) add EV/Sales, P/S = price x shares /
  revenue, EV/EBIT and earnings yield = operating EBIT / EV (operating EBIT = EBITDA - depreciation), and PEG =
  P/E / (EPS growth x 100), growth > 0, none in the first year.
* Operating leverage (``operating_leverage``, the Capital Allocation sheet): degree of operating leverage DOL =
  (EBIT_t / EBIT_t-1 - 1) / (revenue_t / revenue_t-1 - 1) on operating EBIT, none when EBIT_t-1 <= 0, revenue_t-1
  <= 0 or revenue growth = 0; incremental EBITDA margin = delta EBITDA / delta revenue, none when delta revenue = 0;
  3-year return on incremental invested capital ROIIC = (NOPAT_t - NOPAT_t-3) / (IC_t - IC_t-3) on NOPAT and
  operating invested capital, none when either NOPAT is missing or delta IC <= 0 (``roiic``). The first year (ROIIC:
  the first three years) has none.

The Excel model writes these as live formulas. ``tests/test_parity.py`` checks that the recalculated workbook
equals these series in every year.
"""
from __future__ import annotations

from typing import Dict, List, Optional

Series = List[Optional[float]]


def _div(a: Optional[float], b: Optional[float]) -> Optional[float]:
    return a / b if a is not None and b else None


def _pos_div(a: Optional[float], b: Optional[float]) -> Optional[float]:
    return a / b if a is not None and b is not None and b > 0 else None


def enterprise_value(market_cap: float, borrowings: float, minority_interest: float, cash: float,
                     investments: float) -> float:
    """The one EV definition (company, current EV, peers): market cap + borrowings incl. leases + minority interest
    - cash - investments, on the latest reported balance sheet."""
    return market_cap + borrowings + minority_interest - cash - investments


def on_average(num: Series, bal: Series) -> Series:
    """num[i] / average(bal[i - 1], bal[i]); None in the first year or when the average is not positive."""
    out: Series = [None]
    for i in range(1, len(num)):
        a, b = bal[i - 1], bal[i]
        out.append(_pos_div(num[i], (a + b) / 2) if a is not None and b is not None else None)
    return out


def days(bal: Series, base: Series) -> Series:
    """bal / base x 365; None when the base is not positive."""
    return [None if (r := _pos_div(x, b)) is None else r * 365 for x, b in zip(bal, base)]


def annual(res) -> Dict[str, Series]:
    """Ratio series for reported + forecast years of a pipeline result (``fin``, ``forecast``, ``drivers``)."""
    f, fc = res.fin, res.forecast
    L, F = f.lines, fc.lines
    cat = lambda k: list(L[k]) + list(F[k])
    sales, cogs, gp = cat("sales"), cat("cogs"), cat("gross_profit")
    npf, pbt, interest = cat("net_profit"), cat("pbt"), cat("interest")
    equity, assets, debt = cat("total_equity"), cat("total_assets"), cat("borrowings")
    expenses = list(L["expenses"]) + [c + o for c, o in zip(F["cogs"], F["opex"])]
    pay_base = cogs if res.drivers.dpo_basis == "cogs" else expenses
    out: Dict[str, Series] = {"labels": f.year_labels + fc.year_labels}
    out["gross_margin"] = [_div(g, s) for g, s in zip(gp, sales)]
    out["roe"] = on_average(npf, equity)
    out["roa"] = on_average(npf, assets)
    out["roce"] = on_average([p + (i or 0) for p, i in zip(pbt, interest)], [q + (d or 0) for q, d in zip(equity, debt)])
    out["dso"] = days(cat("receivables"), sales)
    out["dio"] = days(cat("inventory"), cogs)
    out["dpo"] = days(cat("trade_payables"), pay_base)
    out["ccc"] = [None if a is None or p is None else a + (i or 0.0) - p
                  for a, i, p in zip(out["dso"], out["dio"], out["dpo"])]
    return out


# Ratios sheet rows (Excel labels; tests/test_ratios_sheet.py checks every row against these series)
EXTENDED_LABELS = {
    "net_margin": "Net margin (PAT / revenue)",
    "asset_turnover": "Asset turnover (revenue / average total assets, x)",
    "equity_multiplier": "Equity multiplier (average total assets / average equity, x)",
    "roe_dupont": "ROE = net margin x asset turnover x equity multiplier",
    "ebit_operating": "Operating EBIT (EBITDA - depreciation, ₹ Cr)",
    "tax_rate": "Tax rate (tax / PBT)",
    "nopat": "NOPAT = operating EBIT x (1 - tax rate) (₹ Cr)",
    "invested_capital": "Operating invested capital (₹ Cr, Balance Sheet)",
    "roic": "ROIC (NOPAT / average operating invested capital)",
    "shares": "Shares (Cr, Schedules)",
    "eps": "EPS (₹, Income Statement)",
    "bvps": "Book value per share (₹) = equity / shares",
    "dps": "Dividend per share (₹) = dividends / shares",
    "fcf": "Free cash flow = CFO - capex (₹ Cr)",
    "fcfps": "Free cash flow per share (₹)",
    "net_debt_ebitda": "Net debt / EBITDA, x (net debt = borrowings - cash - investments)",
    "dscr": ("Debt service coverage, DSCR, x ((PAT + depreciation + interest) / (interest + lease principal + "
             "repayment of borrowings, gross incl. rolled-over short-term debt); reported years)"),
}
# Capital Allocation sheet rows (not Ratios rows; tests/test_capital_allocation_sheet.py checks them), with the
# definition for the cell comment
OPERATING_LEVERAGE_LABELS = {
    "sales_growth": "Revenue growth (y/y)",
    "ebit_growth": "Operating EBIT growth (y/y)",
    "dol": "Degree of operating leverage, DOL (x)",
    "incremental_ebitda_margin": "Incremental EBITDA margin (delta EBITDA / delta revenue)",
    "roiic_3y": "Return on incremental invested capital, 3-year (ROIIC)",
}
OPERATING_LEVERAGE_NOTES = {
    "sales_growth": "Revenue_t / revenue_t-1 - 1; n/a when revenue_t-1 <= 0.",
    "ebit_growth": "Operating EBIT (EBITDA - depreciation) growth; n/a when EBIT_t-1 <= 0.",
    "dol": "EBIT growth / revenue growth; n/a when EBIT_t-1 <= 0, revenue_t-1 <= 0 or revenue growth = 0.",
    "incremental_ebitda_margin": "(EBITDA_t - EBITDA_t-1) / (revenue_t - revenue_t-1); n/a when revenue is "
                                 "unchanged.",
    "roiic_3y": "(NOPAT_t - NOPAT_t-3) / (invested capital_t - invested capital_t-3), operating invested capital as "
                "on the Ratios sheet; n/a when either NOPAT is n/a or invested capital did not grow.",
}
MULTIPLE_LABELS = {"pe": "P/E (x)", "pb": "P/B (x)", "ev": "EV (₹ Cr)", "ev_ebitda": "EV/EBITDA (x)",
                   "fcf_yield": "FCF yield", "div_yield": "Dividend yield", "ev_sales": "EV/Sales (x)",
                   "ps": "P/S (x)", "ev_ebit": "EV/EBIT (x)", "earnings_yield": "Earnings yield (EBIT / EV)",
                   "peg": "PEG (P/E / EPS growth %)"}
IMPLIED_LABELS = {"mcap": "Market cap (₹ Cr) = price x shares", "ev": "EV (₹ Cr) = market cap - net cash bridge",
                  "pe": "P/E on NTM EPS (x)", "ev_ebitda": "EV/EBITDA on NTM EBITDA (x)",
                  "fcf_yield": "FCF yield on NTM CFO - capex", "pb": "P/B on NTM book equity (x)"}


def _avg(s: Series) -> Series:
    return [None] + [None if s[i - 1] is None or s[i] is None else (s[i - 1] + s[i]) / 2 for i in range(1, len(s))]


def shares_by_year(res) -> Series:
    """Reported years: attributable profit / reported EPS (the year's own count; today's count when EPS is missing);
    forecast years: the valuation share count (as the Schedules sheet)."""
    f, n_fc, sh = res.fin, len(res.forecast.years), res.valuation.shares_cr
    out: Series = []
    for a, e in zip(f.lines["profit_attributable"], f.eps):
        e = e if e is not None else a / sh
        out.append(a / e if e > 0 else None)
    return out + [sh] * n_fc


def extended(res) -> Dict[str, Series]:
    """DuPont, ROIC and per-share series for reported + forecast years (the Ratios sheet).

    DuPont uses the averages of ``annual``: net margin (PAT / revenue) x asset turnover (revenue / average total
    assets) x equity multiplier (average total assets / average equity) = ROE. ROIC = NOPAT / average operating
    invested capital (net block + CWIP + operating working capital, as the DCF), NOPAT = (EBITDA - depreciation) x
    (1 - tax / PBT). Free cash flow = CFO - capex (the one chart definition; the DCF uses FCFF). Net debt / EBITDA
    and DSCR (reported years only) as in the module docstring."""
    f, fc, v = res.fin, res.forecast, res.valuation
    L, F = f.lines, fc.lines
    cat = lambda k: list(L[k]) + list(F[k])
    sales, npf, assets, equity = cat("sales"), cat("net_profit"), cat("total_assets"), cat("total_equity")
    out: Dict[str, Series] = {}
    out["net_margin"] = [_pos_div(p, s) for p, s in zip(npf, sales)]
    out["asset_turnover"] = on_average(sales, assets)
    out["equity_multiplier"] = [None if a is None else _pos_div(a, e) for a, e in zip(_avg(assets), _avg(equity))]
    out["roe_dupont"] = [None if None in (m, t, e) else m * t * e
                         for m, t, e in zip(out["net_margin"], out["asset_turnover"], out["equity_multiplier"])]
    ebit = [e - d for e, d in zip(cat("ebitda"), cat("depreciation"))]
    out["ebit_operating"] = ebit
    out["tax_rate"] = [_pos_div(t, p) for t, p in zip(cat("tax"), cat("pbt"))]
    out["nopat"] = [None if r is None else e * (1 - r) for e, r in zip(ebit, out["tax_rate"])]
    nwc = [L["receivables"][i] + L["inventory"][i] + L["other_asset_items"][i] - L["trade_payables"][i]
           - L["other_liability_items"][i] - L["advance_from_customers"][i] for i in range(f.n)]
    ic = [L["fixed_assets"][i] + L["cwip"][i] + nwc[i] for i in range(f.n)] + list(F["invested_capital"])
    out["invested_capital"] = ic
    out["roic"] = on_average(out["nopat"], ic)
    shares = shares_by_year(res)
    out["shares"] = shares
    sh = v.shares_cr
    attrib = cat("profit_attributable")
    out["eps"] = [(f.eps[i] if i < f.n and f.eps[i] is not None else attrib[i] / sh) for i in range(len(attrib))]
    div = [max(a, 0.0) * p for a, p in zip(L["profit_attributable"], L["dividend_payout"])] + list(F["dividends"])
    per = lambda xs: [_div(x, s) if s is not None and s > 0 else None for x, s in zip(xs, shares)]
    out["bvps"] = per(equity)
    out["dps"] = per(div)
    out["fcf"] = [o - c for o, c in zip(cat("cfo"), cat("capex"))]
    out["fcfps"] = per(out["fcf"])
    out["net_debt_ebitda"] = [_pos_div(d - c - i, e) for d, c, i, e in
                              zip(cat("borrowings"), cat("cash"), cat("investments"), cat("ebitda"))]
    dscr: Series = []
    for k in range(f.n):
        den = L["interest"][k] + L["lease_repaid"][k] + L["repayment_of_borrowings"][k]
        dscr.append(_pos_div(L["net_profit"][k] + L["depreciation"][k] + L["interest"][k], den))
    out["dscr"] = dscr + [None] * len(fc.years)
    return out


def growth(s: Series) -> Series:
    """s_t / s_t-1 - 1; None in the first year or when s_t-1 is missing or not positive."""
    return [None] + [None if s[t] is None or s[t - 1] is None or s[t - 1] <= 0 else s[t] / s[t - 1] - 1
                     for t in range(1, len(s))]


def roiic(nopat: Series, ic: Series, span: int) -> Series:
    """Return on incremental invested capital over ``span`` years: (NOPAT_t - NOPAT_t-span) / (IC_t - IC_t-span);
    None for the first ``span`` years, when either NOPAT or IC is missing or when IC did not grow."""
    out: Series = []
    for t in range(len(nopat)):
        if t < span or None in (nopat[t], nopat[t - span], ic[t], ic[t - span]) or ic[t] - ic[t - span] <= 0:
            out.append(None)
        else:
            out.append((nopat[t] - nopat[t - span]) / (ic[t] - ic[t - span]))
    return out


def operating_leverage(res, ext: Optional[Dict[str, Series]] = None) -> Dict[str, Series]:
    """Revenue and operating EBIT growth, DOL, incremental EBITDA margin and 3-year ROIIC for reported + forecast
    years (definitions in the module docstring)."""
    x = ext or extended(res)
    L, F = res.fin.lines, res.forecast.lines
    sales, ebitda = list(L["sales"]) + list(F["sales"]), list(L["ebitda"]) + list(F["ebitda"])
    sg, eg = growth(sales), growth(x["ebit_operating"])
    dol = [None if s is None or e is None or s == 0 else e / s for s, e in zip(sg, eg)]
    inc: Series = [None]
    for t in range(1, len(sales)):
        ds = sales[t] - sales[t - 1]
        inc.append(None if ds == 0 else (ebitda[t] - ebitda[t - 1]) / ds)
    return {"sales_growth": sg, "ebit_growth": eg, "dol": dol, "incremental_ebitda_margin": inc,
            "roiic_3y": roiic(x["nopat"], x["invested_capital"], 3)}


def multiples(res, price: float, ext: Optional[Dict[str, Series]] = None) -> Dict[str, Series]:
    """Multiples by year at ``price`` (the current price or the target): P/E = price / EPS, P/B = price / book value
    per share, EV = price x that year's shares + borrowings (incl. leases) + minority - cash - investments (the one EV
    definition, on that year-end balance sheet), EV/EBITDA, FCF yield = FCF per share / price, dividend yield = DPS /
    price, EV/Sales, P/S = price x shares / revenue, EV/EBIT and earnings yield = operating EBIT / EV, PEG = P/E /
    (100 x EPS growth) when growth > 0 (none in the first year). n/a (None) where the denominator is not positive."""
    x = ext or extended(res)
    L, F = res.fin.lines, res.forecast.lines
    cat = lambda k: list(L[k]) + list(F[k])
    debt, mi, cash, inv, ebitda = cat("borrowings"), cat("minority_interest"), cat("cash"), cat("investments"), \
        cat("ebitda")
    ev = [None if s is None else enterprise_value(price * s, d, m, c, i)
          for s, d, m, c, i in zip(x["shares"], debt, mi, cash, inv)]
    sales, ebit, eps = cat("sales"), x["ebit_operating"], x["eps"]
    pe = [_pos_div(price, e) for e in eps]
    peg: Series = [None]
    for t in range(1, len(eps)):
        g = eps[t] / eps[t - 1] - 1 if eps[t - 1] is not None and eps[t - 1] > 0 and eps[t] is not None else None
        peg.append(pe[t] / (g * 100) if pe[t] is not None and g is not None and g > 0 else None)
    return {"pe": pe, "pb": [_pos_div(price, b) for b in x["bvps"]], "ev": ev,
            "ev_ebitda": [None if e is None else _pos_div(e, d) for e, d in zip(ev, ebitda)],
            "fcf_yield": [None if p is None else p / price for p in x["fcfps"]],
            "div_yield": [None if d is None else d / price for d in x["dps"]],
            "ev_sales": [None if e is None else _pos_div(e, s) for e, s in zip(ev, sales)],
            "ps": [None if sh is None or sh <= 0 else _pos_div(price * sh, s) for sh, s in zip(x["shares"], sales)],
            "ev_ebit": [None if e is None else _pos_div(e, b) for e, b in zip(ev, ebit)],
            "earnings_yield": [None if e is None else _pos_div(b, e) for e, b in zip(ev, ebit)],
            "peg": peg}


def implied_multiples(res, price: float) -> Dict[str, Optional[float]]:
    """Multiples implied at ``price`` on next-twelve-months figures (Valuation Summary): NTM = weight x FY1 +
    (1 - weight) x FY2 with the valuation's NTM weight; EV = price x shares + borrowings + minority - cash -
    investments on the valuation bridge (the DCF's balance sheet)."""
    v, F = res.valuation, res.forecast.lines
    w = v.ntm_weight
    ntm = lambda xs: w * xs[0] + (1 - w) * xs[1]
    mcap = price * v.shares_cr
    ev = enterprise_value(mcap, v.borrowings, v.minority_interest, v.cash, v.investments)
    fcf = ntm([o - c for o, c in zip(F["cfo"], F["capex"])])
    return {"mcap": mcap, "ev": ev, "pe": _pos_div(price, v.ntm_eps), "ev_ebitda": _pos_div(ev, v.ntm_ebitda),
            "fcf_yield": fcf / mcap if mcap > 0 else None, "pb": _pos_div(mcap, ntm(F["total_equity"]))}


def latest_actual(res, key: str) -> Optional[float]:
    """The ratio for the last reported year."""
    return annual(res)[key][res.fin.n - 1]
