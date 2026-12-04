"""Shared pieces of the lender report: per-year metrics on one set of definitions and the lender charts.

A lender has no revenue, EBITDA, working capital or free cash flow, so the industrial ``report.metrics`` does not
apply. Every number here is on ``LenderResult`` (reported Screener figures and the model's forecast); definitions
follow ``docs/upgrade/bank-model.md``: ratios to average total assets, ROE on average net worth.
"""
from __future__ import annotations

from typing import Dict, List, Optional

from ...bank.checks import gross_npa_series, leverage_bound
from ...bank.drivers import history_ratios
from ...valuation import pe_share_count
from ..common import R
from ..styles import RS
from .quarterly import short_quarter

N_ACT = 5  # reported years shown in tables next to the five forecast years
N_ACT_CHART = 6  # reported years in the charts
# The largest lenders have seven- and eight-digit figures in Rs Cr, which need wider columns: from these levels of
# total assets (reported or forecast) the tables show 4 and 3 reported years and a narrower label column.
WIDE_FROM = (1_000_000.0, 5_000_000.0)
LABEL_SHARE_WIDE = (None, 0.22, 0.19)


def wide_level(m: dict) -> int:
    """0 for most lenders; 1 / 2 when the largest total-assets figure has seven digits / is above Rs 50 lakh Cr."""
    top = max(m["total_assets"])
    return sum(1 for lim in WIDE_FROM if top >= lim)


def label_share(m: dict, default: float) -> float:
    """Share of a year table's width for the label column."""
    wide = LABEL_SHARE_WIDE[wide_level(m)]
    return default if wide is None else min(default, wide)
RATIO_KEYS = ("asset_growth", "nii_ratio", "other_income_ratio", "expense_ratio")


def _avg(xs: List[float]) -> List[Optional[float]]:
    return [None] + [(a + b) / 2 for a, b in zip(xs, xs[1:])]


def _div(a, b):
    return [x / y if x is not None and y not in (None, 0) else None for x, y in zip(a, b)]


def lender_metrics(res) -> Dict[str, list]:
    """Reported years then forecast years for every series the report shows. ``n_actual`` = reported years."""
    f, fc = res.fin, res.forecast
    L, F = f.lines, fc.lines
    n, nf = f.n, len(fc.years)
    hist = history_ratios(f)
    m: Dict[str, list] = {"labels": f.year_labels + fc.year_labels, "n_actual": n}
    cat = lambda key, fkey=None: list(L[key]) + list(F[fkey or key])
    for key in ("nii", "pbt", "tax", "net_profit", "minority_share", "profit_attributable", "total_assets",
                "total_equity", "deposits", "borrowings", "other_liabilities", "total_liabilities", "investments",
                "other_assets", "operating_cost"):
        m[key] = cat(key)
    m["other_income"] = list(L["other_income"]) + list(F["other_income"])  # reported years incl. exceptional items
    m["fixed_assets"] = [a + b for a, b in zip(L["fixed_assets"], L["cwip"])] + list(F["fixed_assets"])
    m["funding"] = cat("funding")
    ta, eq = m["total_assets"], m["total_equity"]
    m["avg_assets"], m["avg_equity"] = _avg(ta), _avg(eq)
    for key, fkey in (("nii_ratio", "nii"), ("other_income_ratio", "other_income"), ("expense_ratio", "operating_cost")):
        m[key] = list(hist[key]) + [F[fkey][t] / F["avg_assets"][t] for t in range(nf)]
    m["asset_growth"] = list(hist["asset_growth"]) + [res.drivers.value("asset_growth", fc.scenario, t)
                                                      for t in range(nf)]
    m["nii_growth"] = [None] + [b / a - 1 if a and a > 0 else None for a, b in zip(m["nii"], m["nii"][1:])]
    # the tree to return on assets, as shares of average total assets (other income incl. exceptional items, so
    # the reported years add up to reported profit before tax)
    m["oi_all_ratio"] = _div(m["other_income"], m["avg_assets"])
    m["pbt_ratio"] = _div(m["pbt"], m["avg_assets"])
    m["tax_ratio"] = _div(m["tax"], m["avg_assets"])
    m["roa"] = _div(m["net_profit"], m["avg_assets"])
    m["avg_leverage"] = _div(m["avg_assets"], m["avg_equity"])
    m["roe_pat"] = _div(m["net_profit"], m["avg_equity"])
    m["roe"] = _div(m["profit_attributable"], m["avg_equity"])
    m["leverage"] = _div(ta, eq)
    shares = [pe_share_count(f, k) for k in range(n)] + [f.shares_cr] * nf
    m["shares"] = shares
    attrib = m["profit_attributable"]
    m["eps"] = [f.eps[k] if f.eps[k] is not None else attrib[k] / shares[k] for k in range(n)] + list(F["eps"])
    m["eps_growth"] = [None] + [b / a - 1 if a and a > 0 else None for a, b in zip(m["eps"], m["eps"][1:])]
    m["bvps"] = [eq[k] / shares[k] for k in range(n)] + list(F["bvps"])
    payout = list(L["dividend_payout"]) + [res.drivers.value("dividend_payout", fc.scenario, t) for t in range(nf)]
    m["payout"] = payout
    m["dps"] = [max(attrib[k], 0) * payout[k] / shares[k] for k in range(n)] + list(F["dps"])
    m["pe"] = [f.price / e if e and e > 0 else None for e in m["eps"]]
    m["pb"] = [f.price / b if b and b > 0 else None for b in m["bvps"]]
    m["div_yield"] = [d / f.price for d in m["dps"]]
    m["deposit_share"] = _div(m["deposits"], m["funding"])
    m["investment_share"] = _div(m["investments"], ta)
    m["equity_share"] = _div(eq, ta)
    return m


def window(m: dict, n_act: Optional[int] = None, n_fc: Optional[int] = None) -> List[int]:
    """Column indices: the last ``n_act`` reported years (default 5; 4 for the largest lenders, whose figures need
    wider columns), then the forecast years (all, or the first ``n_fc``)."""
    n, tot = m["n_actual"], len(m["labels"])
    if n_act is None:
        n_act = N_ACT - wide_level(m)
    last = tot if n_fc is None else min(tot, n + n_fc)
    return list(range(max(0, n - n_act), n)) + list(range(n, last))


def pick(m: dict, key: str, idx: List[int]) -> list:
    return [m[key][i] for i in idx]


def npa_quarters(fin, n: int = 12):
    """(labels, gross NPA, net NPA) as fractions for the latest unbroken run of quarters, at most ``n``."""
    labels, gross = gross_npa_series(fin)
    net = fin.quarters.get("net_npa") or []
    pos = {lab: i for i, lab in enumerate(fin.quarter_labels)}
    net_v = [net[pos[lab]] if pos[lab] < len(net) else None for lab in labels]
    frac = lambda xs: [None if x is None else x / 100 for x in xs]
    return labels[-n:], frac(gross[-n:]), frac(net_v[-n:])


def lender_chart(r: R, key: str, w: float, h: float, name: str):
    """(png path, exhibit title, source) for a lender chart key (``bank.narrative.LENDER_THESIS_EXHIBITS``);
    (None, "", "") when the data is missing. One function draws a chart wherever it appears first (the story in
    charts, a thesis point or its own section), so the title is the same and later uses point back to it."""
    res = r.res
    f, v, ch = res.fin, res.valuation, r.charts
    m = lender_metrics(res)
    idx = window(m, N_ACT_CHART)
    labels = pick(m, "labels", idx)
    n = sum(1 for i in idx if i < m["n_actual"])
    src = "Screener.in, model estimates"
    if key == "nii_profit":
        return (ch.grouped_bars(name, labels, [("Net interest income", pick(m, "nii", idx)),
                                               ("Attributable profit", pick(m, "profit_attributable", idx))],
                                w, h, n_actual=n),
                f"Net interest income and attributable profit ({RS} Cr)",
                src + ". Dark = reported, light = forecast.")
    if key == "roe":
        return (ch.lines(name, labels, [("Return on equity", pick(m, "roe", idx))], w, h, split=n, legend_cols=1,
                         hlines=[(v.ke_base, f"Cost of equity {v.ke_base:.1%}")]),
                "Return on equity vs the cost of equity",
                src + "; attributable profit / average net worth")
    if key == "asset_growth":
        return (ch.bars_line(name, labels, pick(m, "total_assets", idx), pick(m, "asset_growth", idx), n, w, h,
                             f"Total assets ({RS} Cr)", "Growth (YoY)"),
                "Total assets and year-on-year growth", src + ". Dark = reported, light = forecast.")
    if key == "roa_tree":
        series = [("Net interest income", pick(m, "nii_ratio", idx)), ("Expenses incl. provisions",
                                                                       pick(m, "expense_ratio", idx)),
                  ("Other income", pick(m, "other_income_ratio", idx)), ("Return on assets", pick(m, "roa", idx))]
        return (ch.lines(name, labels, series, w, h, split=n, legend_cols=2),
                "Margin on assets: income, expenses and return as a share of average total assets",
                src + ". Expenses = operating costs, provisions and depreciation; other income excl. exceptional "
                      "items.")
    if key == "asset_quality":
        labs, gross, net = npa_quarters(f)
        if len(labs) < 2:
            return None, "", ""
        return (ch.lines(name, [short_quarter(x) for x in labs], [("Gross NPA", gross), ("Net NPA", net)], w, h,
                         legend_cols=2),
                f"Asset quality: gross and net NPA, last {len(labs)} quarters (% of advances)",
                f"Screener.in quarterly results ({f.npa_view or f.view} page)")
    if key == "pb_band":
        b = v.pb_band
        if b is None or not b.history or b.median is None:
            return None, "", ""
        excl = b.excluded
        return (ch.pe_band(name, list(b.history), list(b.history.values()), b.median, b.current, w, h, base=b.base,
                           decimals=1),
                "Price to book at each fiscal year-end vs its median, today and the target multiple",
                "yfinance month-end prices, Screener.in net worth; 'Now' = market cap / latest reported net worth"
                + (f"; {', '.join(excl)} left out of the median (above 2x)" if excl else "")
                + ("; scaled to the bank alone (sum of the parts)" if res.group is not None else ""))
    if key == "leverage":
        bound = leverage_bound(f, res.cfg)["bound"]
        return (ch.lines(name, labels, [("Total assets / net worth (x)", pick(m, "leverage", idx))], w, h,
                         pct=False, split=n, legend_cols=1, hlines=[(bound, f"Bound {bound:.1f}x")]),
                "Leverage (year-end total assets / net worth) against the model's bound",
                src + ". Bound = the lower of the highest year-end leverage of the last 10 years x 1.10 and the "
                      "ceiling in config/market.json.")
    if key == "peers_pb_roe" and res.peers is not None:
        short = lambda s: s.replace(" Ltd", "").replace(" Limited", "")[:26]
        pc = v.peer_check or {}
        own_pb = v.pb_current
        pts = [(short(f.name), pc.get("company_roe"), own_pb, "subject")]
        usable = {p.symbol for p in res.peers.usable()}
        for p in res.peers.peers:
            if p.pb is None or p.roe is None:
                continue
            pts.append((short(p.name), p.roe, p.pb, "peer" if p.symbol in usable else "excluded"))
        return (ch.scatter(name, pts, w, h, "Return on equity, last fiscal year", "Price to book"),
                "Peer valuation: price to book against return on equity",
                "Screener.in peer pages; ROE = net profit / average net worth; hollow = outside the range used "
                "for the peer median")
    if key == "price" and res.market and res.market.price_close:
        d, cl, ix = res.market.last_year()
        return (ch.price_vs_index(name, d, cl, ix, w, h, label=f.symbol), "12-month price vs the Nifty 50 (rebased)",
                "yfinance")
    return None, "", ""


def chart_exhibit(r: R, key: str, w: float, h: float, name: str, keep: bool = True):
    """The exhibit for a lender chart key; a 'See Exhibit N' reference when it is already drawn; None when the
    data is missing."""
    if r.ex.number(key):
        return r.ex.make("", None, key=key, keep=keep)
    p, title, src = lender_chart(r, key, w, h, name)
    if not p:
        return None
    return r.ex.make(title, r.img(p, w, h), src, key=key, keep=keep, width=w)


def flat(*items) -> list:
    """Exhibits as one list of plain flowables for a table cell (a kept-together block cannot sit inside a list in
    a cell); None entries are dropped."""
    from reportlab.platypus import KeepTogether

    out = []
    for x in items:
        if x is None:
            continue
        if isinstance(x, KeepTogether):
            out += list(x._content)
        elif isinstance(x, list):
            out += flat(*x)
        else:
            out.append(x)
    return out
