"""Quarterly results of a lender: last 8 quarters with gross and net NPA, the asset-quality exhibit and the
year-to-date build of the first forecast year."""
from __future__ import annotations

from typing import Dict, List, Optional

from reportlab.platypus import Spacer

from ...bank.drivers import FLOW_LABELS
from ..common import R, pair
from ..layout import section_title
from ..styles import CONTENT_W, HALF_W, RS, data_table, fmt_num, fmt_pct
from .bank_common import chart_exhibit
from .quarterly import _prior_year, short_quarter

KEYS = ("interest_earned", "interest_expended", "expenses", "other_income", "depreciation", "pbt", "net_profit",
        "eps", "gross_npa", "net_npa")


def last_quarters(fin, n: int = 8) -> Optional[Dict[str, List]]:
    """The last ``n`` quarters with interest earned, net interest income and its growth looked up across the
    full quarterly history."""
    q, labs = fin.quarters, fin.quarter_labels
    if not q or not labs or "interest_earned" not in q:
        return None
    full = {lab: i for i, lab in enumerate(labs)}
    get = lambda key, i: (q[key][i] if key in q and i is not None and 0 <= i < len(q[key]) else None)
    keep = [i for i in range(len(labs)) if get("interest_earned", i) is not None][-n:]
    if not keep:
        return None

    def nii(i):
        a, b = get("interest_earned", i), get("interest_expended", i)
        return a - b if a is not None and b is not None else None

    def chg(fn, i, j):
        a, b = (fn(j) if j is not None else None), fn(i)
        return b / a - 1 if a and a > 0 and b is not None else None

    out: Dict[str, List] = {"labels": [labs[i] for i in keep]}
    for key in KEYS:
        out[key] = [get(key, i) for i in keep]
    out["nii"] = [nii(i) for i in keep]
    pat = lambda i: get("net_profit", i)
    out["nii_yoy"] = [chg(nii, i, full.get(_prior_year(labs[i]))) for i in keep]
    out["net_profit_yoy"] = [chg(pat, i, full.get(_prior_year(labs[i]))) for i in keep]
    out["net_profit_qoq"] = [chg(pat, i, i - 1 if i > 0 else None) for i in keep]
    return out


def _fy1_table(r: R, width: float) -> list:
    """Year to date + remaining quarters = FY1E for each anchored flow (``BankDrivers.flows``)."""
    res = r.res
    fy1 = res.forecast.year_labels[0]
    flows = res.drivers.flows
    if not flows:
        return [r.P(f"{fy1} is not anchored on reported quarters (a quarter is missing, or year-to-date growth is "
                    "outside the range used); the 3-year average ratios are used.", "small")]
    rows = [[r.P(f"{RS} Cr", "thl"), r.P("Year to date", "th"), r.P("YoY", "th"), r.P("Remaining", "th"),
             r.P(fy1, "th")]]
    first = None
    for key, a in flows.items():
        d = a.to_dict()
        first = first or d
        rows.append([r.P(FLOW_LABELS[key][0].upper() + FLOW_LABELS[key][1:], "tdl"), r.P(fmt_num(d["ytd_cr"]), "td"),
                     r.P(fmt_pct(d["ytd_growth"], 1, True), "td"), r.P(fmt_num(d["remaining_fy1e_cr"]), "td"),
                     r.P(fmt_num(d["fy1e_cr"]), "tdb")])
    note = (f"Year to date = {', '.join(short_quarter(x) for x in first['quarters_reported'])}. Remaining = the "
            f"same quarters of the last reported year ({', '.join(short_quarter(x) for x in first['quarters_remaining'])}) "
            "x (1 + year-to-date growth). Each flow divided by the year's average total assets is the FY1 value "
            "of its driver.")
    if res.build is not None:
        note += " With a bank build, net interest income and costs follow the build; other income keeps this anchor."
    return [data_table(r.theme, rows, [width * 0.28, width * 0.19, width * 0.15, width * 0.19, width * 0.19]),
            Spacer(1, 2), r.P(note, "small")]


def quarterly_results(r: R, num: int) -> list:
    res = r.res
    f = res.fin
    out = section_title(r.theme, "Quarterly results and asset quality", num)
    q = last_quarters(f, 8)
    if q is None:
        out.append(r.P("Screener.in shows no quarterly results for this company.", "small"))
        return out
    pg = lambda x: fmt_pct(x, 1, True)
    npa = lambda x: f"{x:.2f}%"
    tax = [p - n if p is not None and n is not None else None for p, n in zip(q["pbt"], q["net_profit"])]
    spec = [("Interest earned", q["interest_earned"], fmt_num), ("Interest expended", q["interest_expended"], fmt_num),
            ("Net interest income", q["nii"], fmt_num), ("  YoY", q["nii_yoy"], pg),
            ("Other income", q["other_income"], fmt_num),
            ("Expenses incl. provisions", q["expenses"], fmt_num)]
    if any(x for x in q["depreciation"]):  # banks report depreciation inside expenses; NBFCs show it
        spec.append(("Depreciation", q["depreciation"], fmt_num))
    spec += [("Profit before tax", q["pbt"], fmt_num), ("Tax (PBT - PAT)", tax, fmt_num),
             ("PAT", q["net_profit"], fmt_num), ("  YoY", q["net_profit_yoy"], pg), ("  QoQ", q["net_profit_qoq"], pg),
             (f"EPS ({RS})", q["eps"], lambda x: fmt_num(x, 2))]
    has_npa = any(x is not None for x in q["gross_npa"])
    if has_npa:
        spec += [("Gross NPA (% of advances)", q["gross_npa"], npa), ("Net NPA (% of advances)", q["net_npa"], npa)]
    heads = [short_quarter(x) for x in q["labels"]]
    rows = [[r.P(f"{RS} Cr", "thl")] + [r.P(h, "th") for h in heads]]
    tot = []
    for k, (lab, vals, fmt) in enumerate(spec, 1):
        bold = lab in ("Net interest income", "PAT")
        if bold:
            tot.append(k)
        rows.append([r.P(f"<b>{lab}</b>" if bold else lab, "tdl")] +
                    [r.P(fmt(x) if x is not None else "n/a", "tdb" if bold else "td") for x in vals])
    lw = CONTENT_W * 0.22
    t = data_table(r.theme, rows, [lw] + [(CONTENT_W - lw) / len(heads)] * len(heads), total_rows=tot)
    src = (f"Screener.in quarterly results ({f.view}). Expenses include provisions (Screener does not separate "
           "them). PAT is before the minority share; EPS is on profit attributable to shareholders. YoY = same "
           "quarter a year earlier.")
    if has_npa and f.npa_view and f.npa_view != f.view:
        src += f" Gross and net NPA are from the {f.npa_view} page (the only one that reports them)."
    elif not has_npa:
        src += " Screener reports no gross or net NPA series for this company."
    if has_npa and r.ex.number("asset_quality"):
        src += f" The NPA series is charted in Exhibit {r.ex.number('asset_quality')}."
    out.append(r.ex.make(f"Last {len(heads)} quarters ({RS} Cr)", t, src))
    # the asset-quality chart is drawn once: here, unless the story in charts or a thesis point already shows it
    left = None if r.ex.number("asset_quality") else chart_exhibit(r, "asset_quality", HALF_W, 150, "q_npa")
    if left is None:
        q12 = last_quarters(f, 12)
        p = r.charts.lines("q_growth", [short_quarter(x) for x in q12["labels"]],
                           [("Net interest income YoY", q12["nii_yoy"]), ("Net profit YoY", q12["net_profit_yoy"])],
                           HALF_W, 150, legend_cols=2)
        left = r.ex.make("Year-on-year growth by quarter", r.img(p, HALF_W, 150), "Screener.in quarterly results")
    fy1 = res.forecast.year_labels[0]
    right = r.ex.make(f"{fy1}: year to date + remaining quarters = full year", _fy1_table(r, HALF_W),
                      "Screener.in quarterly results, model estimates", width=HALF_W)
    out.append(pair(left, right))
    return out
