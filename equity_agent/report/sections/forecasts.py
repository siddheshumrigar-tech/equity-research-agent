"""Forecasts vs history: the model's five-year path set against the company's own record.

No consensus estimates are used (there is no free source); the comparison is with reported history.
"""
from __future__ import annotations

from typing import List, Optional

from reportlab.platypus import Spacer

from ..common import R, pair, row_cells
from ..layout import section_title
from ..metrics import key_metrics
from ..styles import CONTENT_W, HALF_W, data_table, fmt_num, fmt_pct, fmt_signed

CH_H = 150


def _cagr(a: Optional[float], b: Optional[float], n: int) -> Optional[float]:
    if a is None or b is None or a <= 0 or b <= 0 or n <= 0:
        return None
    return (b / a) ** (1 / n) - 1


def _avg(vals: List[Optional[float]]) -> Optional[float]:
    v = [x for x in vals if x is not None]
    return sum(v) / len(v) if v else None


def revenue_build_block(r: R) -> list:
    """Segment revenue build (when the analyst supplied one), else the top-down fallback note."""
    from ...revenue_build import FALLBACK_WARNING, REGISTRY

    res = r.res
    rb = res.drivers.revenue_build
    if rb is None or not rb.provided:
        detected = REGISTRY[rb.detected if rb is not None else "generic"]
        tail = (f" The {detected.label.lower()} template applies to this company ({detected.description.lower()})."
                if detected.builds else "")
        return [r.P(f"<b>{FALLBACK_WARNING}.</b> Revenue growth follows the model's path from FY1 to the long-run "
                    f"anchor.{tail}", "small"), Spacer(1, 4)]
    fin, fc = res.fin, res.forecast
    hist = rb.hist_years[-3:]
    heads = [f"FY{y % 100:02d}" for y in hist] + list(fc.year_labels)
    tpl = rb.tpl
    rows = [[r.P("₹ Cr", "thl")] + [r.P(h, "th") for h in heads]]

    def growth_hist(series: dict, y: int):
        a, b = series.get(y - 1), series.get(y)
        return b / a - 1 if a and b is not None else None

    def kpi_fmt(kpi):
        if kpi.unit == "pct":
            return fmt_pct
        if kpi.unit in ("mt", "x"):
            return lambda v: fmt_num(v, 2)
        return (lambda v: fmt_num(v, 1)) if kpi.unit in ("inr", "lakh") else fmt_num

    def kpi_rows(sb, specs, indent="  "):
        for kpi in specs:
            if kpi.key != "revenue_cr":
                rows.append(row_cells(r, f"{indent}{kpi.label}", [sb.history[kpi.key].get(y) for y in hist]
                                      + sb.forecast.get(kpi.key, []), kpi_fmt(kpi)))

    if rb.company is not None:
        kpi_rows(rb.company, tpl.company_kpis, indent="")
    for s in rb.segments:
        rev = s.history["revenue_cr"]
        rows.append(row_cells(r, s.name, [rev.get(y) for y in hist] + s.revenue, fmt_num, bold=True))
        rows.append(row_cells(r, "  Revenue growth", [growth_hist(rev, y) for y in hist] + s.growth, fmt_pct))
        kpi_rows(s, tpl.segment(s.kind).kpis)
        for chk in tpl.segment(s.kind).segment_checks:
            rows.append(row_cells(r, f"  {chk.label}", [None] * len(hist) + s.checks.get(chk.key, []), kpi_fmt(chk)))
        if rb.has_ebitda:
            m = s.history[tpl.margin_kpi]
            rows.append(row_cells(r, "  EBITDA", [rev[y] * m[y] if y in rev and y in m else None for y in hist]
                                  + s.ebitda, fmt_num))
    seg_total = [rb.segment_total(y) for y in hist] + [sum(s.revenue[t] for s in rb.segments)
                                                       for t in range(len(fc.years))]
    sales = dict(zip(fin.years, fin.lines["sales"]))
    recon = [sales[y] - st for y, st in zip(hist, seg_total)] + [x - st for x, st in
                                                                  zip(rb.revenue, seg_total[len(hist):])]
    cons = [sales[y] for y in hist] + rb.revenue
    rows.append(row_cells(r, "Segment total", seg_total, fmt_num, bold=True))
    rows.append(row_cells(r, "Reconciling item", recon, fmt_num))
    rows.append(row_cells(r, "Revenue, base case", cons, fmt_num, bold=True))
    rows.append(row_cells(r, "  Revenue growth", [growth_hist(sales, y) for y in hist] + rb.growth, fmt_pct))
    if rb.has_ebitda:
        ebitda = dict(zip(fin.years, fin.lines["ebitda"]))
        seg_e = [rb.segment_ebitda(y) for y in hist]
        seg_f = [sum(s.ebitda[t] for s in rb.segments) for t in range(len(fc.years))]
        rows.append(row_cells(r, "Segment EBITDA", seg_e + seg_f, fmt_num, bold=True))
        rows.append(row_cells(r, "Eliminations / unallocated", [ebitda[y] - e if e is not None else None
                                                               for y, e in zip(hist, seg_e)]
                              + [x - e for x, e in zip(rb.ebitda, seg_f)], fmt_num))
        rows.append(row_cells(r, "EBITDA, base case", [ebitda[y] for y in hist] + rb.ebitda, fmt_num, bold=True))
        rows.append(row_cells(r, "  EBITDA margin", [ebitda[y] / sales[y] if sales[y] else None for y in hist]
                              + rb.margin, fmt_pct))
    xc = tpl.cross_check
    if xc is not None and rb.cross_implied:
        co = rb.company.history
        imp_h = [xc.implied({k: h[y] for k, h in co.items()}) if all(y in h for h in co.values()) else None
                 for y in hist]
        rows.append(row_cells(r, xc.label, imp_h + rb.cross_implied, fmt_num))
        rows.append(row_cells(r, "  vs build revenue", [x / sales[y] - 1 if x is not None else None
                                                        for x, y in zip(imp_h, hist)] + rb.cross_gap, fmt_pct))
    for chk in tpl.company_checks:
        if chk.key in rb.checks:
            rows.append(row_cells(r, chk.label.strip(), [None] * len(hist) + rb.checks[chk.key], kpi_fmt(chk)))
    w = CONTENT_W
    lw = w * 0.28
    t = data_table(r.theme, rows, [lw] + [(w - lw) / len(heads)] * len(heads),
                   estimate_cols=tuple(range(len(hist) + 1, len(heads) + 1)))
    scen = (f"Bull / bear move the price deck by {fmt_pct(rb.stress, 0)} up / down in every forecast year (no growth "
            "offset)." if rb.scenario_growth else "Bull / bear add the scenario growth offset to the base-case growth.")
    note = (f"analyst_inputs.json (segment KPIs, each sourced), Screener.in (reported revenue). {tpl.formula_text}. "
            f"The reconciling item ({fmt_pct(rb.base_gap, 1, True)} of FY{rb.base_year % 100:02d} revenue) keeps its base-year share "
            f"of the segments. {scen}")
    if rb.has_ebitda:
        note += (f" Eliminations / unallocated EBITDA keep their FY{rb.base_year % 100:02d} share of segment EBITDA "
                 f"({fmt_pct(rb.elim_ratio, 1, True)}); the build sets the EBITDA margin.")
    if any(s.kind == "other" for s in rb.segments):
        note += " Segments outside the template's KPIs carry sourced revenue growth."
    if xc is not None and rb.cross_implied:
        note += f" Cross-check: {xc.text}."
    if rb.lint:
        note += " " + " ".join(rb.lint)
    return [r.ex.make(f"Revenue build by segment ({tpl.label.lower()} template)", t, note)]


def forecasts_vs_history(r: R, num: int) -> list:
    res = r.res
    f, fc = res.fin, res.forecast
    m = key_metrics(res)
    n, nf = f.n, len(fc.years)
    out = section_title(r.theme, "Forecasts vs history", num)
    h10, h5, h3 = min(10, n - 1), min(5, n - 1), min(3, n - 1)
    spans = ([h10] if h10 > h5 else []) + [h5, h3]  # the long-run anchors use up to 10 years
    last = n - 1
    end = n + nf - 1

    def growth_row(label, series):
        return (label, *[_cagr(series[last - h], series[last], h) for h in spans], _cagr(series[last], series[end], nf))

    def avg_row(label, series):
        return (label, *[_avg(series[last - h + 1:last + 1]) for h in spans], _avg(series[n:end + 1]))

    sales = m["sales"]
    capex = list(f.lines["capex"]) + list(fc.lines["capex"])
    cfo = list(f.lines["cfo"]) + list(fc.lines["cfo"])
    payout = [x / p if p and p > 0 else None for x, p in
              zip(list(f.lines["dividends_paid"]) + list(fc.lines["dividends"]), m["net_profit"])]
    spec = [growth_row("Revenue, CAGR", sales), growth_row("EBITDA, CAGR", m["ebitda"]),
            growth_row("Net profit, CAGR", m["net_profit"]), growth_row("EPS, CAGR", m["eps"]),
            avg_row("EBITDA margin, average", m["ebitda_margin"]), avg_row("Net margin, average", m["net_margin"]),
            avg_row("ROE, average", m["roe"]), avg_row("ROCE (pre-tax), average", m["roce"]),
            avg_row("Capex / revenue, average", [c / s if s else None for c, s in zip(capex, sales)]),
            avg_row("CFO / EBITDA, average", [c / e if e and e > 0 else None for c, e in zip(cfo, m["ebitda"])]),
            avg_row("Dividends / net profit, average", payout)]
    y = f.year_labels
    heads = ([f"Last {h} years ({y[last - h][:4]}-{y[last][:4]})" for h in spans]
             + [f"Forecast ({y[last][:4]}-{fc.year_labels[-1][:4]})", "Forecast vs 3-yr (pp)"])
    rows = [[r.P("", "thl")] + [r.P(h, "th") for h in heads]]
    for lab, *hist, fv in spec:
        a3 = hist[-1]
        gap = (fv - a3) * 100 if fv is not None and a3 is not None else None
        gap_s = fmt_signed(gap)
        rows.append([r.P(lab, "tdl")] + [r.P(fmt_pct(x), "td") for x in hist] + [r.P(fmt_pct(fv), "tdb"),
                                                                                r.P(gap_s, "td")])
    w = CONTENT_W
    k = len(spans)
    lw = w * 0.26
    cw = (w - lw) / (k + 2)
    t = data_table(r.theme, rows, [lw] + [cw] * (k + 2), estimate_cols=(k + 1,))
    d = res.drivers
    lr = ""
    if "sales_growth" in d.paths:
        lr = (f" Revenue growth and EBITDA margin glide from {fc.year_labels[0]} to long-run anchors of "
              f"{d.value('sales_growth'):.1%} and {d.value('ebitda_margin'):.1%} in "
              f"FY{(f.years[-1] + d.anchors.glide_to) % 100:02d}E.")
    out.append(r.ex.make("Model forecast against the company's own record", t,
                         "Screener.in (reported), model estimates (base case). CAGRs from the last reported year; "
                         "averages of yearly ratios. No consensus estimates are used." + lr))
    out += revenue_build_block(r)
    labels = m["labels"]
    p1 = r.charts.bars("fvh_growth", labels[1:], [x or 0 for x in m["sales_growth"][1:]], HALF_W, CH_H, n_actual=n - 1,
                       pct=True)
    p2 = r.charts.lines("fvh_margin", labels, [("EBITDA margin", m["ebitda_margin"]), ("ROE", m["roe"])], HALF_W, CH_H,
                        split=n, legend_cols=2)
    out.append(pair(r.ex.make("Revenue growth, reported | forecast", r.img(p1, HALF_W, CH_H),
                              "Screener.in, model estimates. Dark = reported, light = forecast."),
                    r.ex.make("EBITDA margin and ROE, reported | forecast", r.img(p2, HALF_W, CH_H))))
    out.append(Spacer(1, 2))
    return out
