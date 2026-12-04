"""Page 1 of a lender report: headline, thesis (or the automatic summary), key financials and the data sidebar.

The layout, rating box and sidebar are the industrial front page's (``sections.front``); the content that differs
for a bank or an NBFC is here: net interest income, return on equity and assets, book value and price to book
instead of revenue, EBITDA and EV/EBITDA, and the three lender valuation legs.
"""
from __future__ import annotations

from typing import List

from reportlab.platypus import KeepInFrame, Paragraph, Spacer, Table, TableStyle

from ...bank.data import KIND_LABELS
from ...bank.valuation import LEG_LABELS, LEGS
from ...checks import flag_title
from ..common import R, pair
from ..layout import height_of
from ..styles import CONTENT_W, RS, data_table, fmt_num, fmt_pct, fmt_x
from .bank_common import lender_metrics, npa_quarters, pick, window
from .front import FRONT_CHART_H, GAP, MAIN_SHARE, _key_risks, _sidebar, auto_headline


def lender_points(r: R) -> List[str]:
    """Number-only summary used before the host agent writes the narrative (labelled as automatic)."""
    res = r.res
    f, v, d, fc = res.fin, res.valuation, res.drivers, res.forecast
    m = lender_metrics(res)
    n = m["n_actual"]
    fy = fc.year_labels
    kind = KIND_LABELS[f.kind]
    pts = []
    ta, nii = m["total_assets"], m["nii"]
    if n > 3 and ta[n - 4] > 0 and nii[n - 4] > 0:
        g_ta = (ta[n - 1] / ta[n - 4]) ** (1 / 3) - 1
        g_nii = (nii[n - 1] / nii[n - 4]) ** (1 / 3) - 1
        pts.append(f"<b>Growth.</b> {kind}; total assets {RS}{ta[n - 1]:,.0f} Cr in FY{f.years[-1] % 100:02d}, "
                   f"{fmt_pct(g_ta, 1, True)} a year over three years (net interest income {fmt_pct(g_nii, 1, True)}); "
                   f"the base case takes {fy[0]} asset growth of {d.value('asset_growth', 'base', 0):.1%}, moving to "
                   f"a long-run {d.value('asset_growth'):.1%} by {fy[-1]}.")
    pts.append(f"<b>Profitability.</b> Return on equity {fmt_pct(m['roe'][n - 1])} and return on assets "
               f"{fmt_pct(m['roa'][n - 1], 2)} in FY{f.years[-1] % 100:02d} at {m['leverage'][n - 1]:.1f}x leverage, "
               f"against a cost of equity of {v.ke_base:.1%}; forecast ROE {fmt_pct(fc.lines['roe'][0])} in {fy[0]} "
               f"and {fmt_pct(fc.lines['roe'][-1])} in {fy[-1]}.")
    legs = [f"residual income {RS}{v.ri_value_12m:,.0f}"]
    if v.pb_value is not None:
        legs.append(f"price to book {RS}{v.pb_value:,.0f} ({v.pb_base:.2f}x)")
    if v.pe_value is not None:
        legs.append(f"P/E {RS}{v.pe_value:,.0f} ({v.pe_base:.1f}x)")
    if res.group is not None:
        legs.append(f"subsidiaries {RS}{v.subsidiaries_value:,.0f} a share")
    pts.append("<b>Valuation.</b> " + ", ".join(legs)[0].upper() + ", ".join(legs)[1:]
               + f"; target {RS}{v.target_price:,.0f} vs CMP {RS}{f.price:,.0f}.")
    labs, gross, net = npa_quarters(f, 5)
    if labs:
        txt = f"<b>Asset quality.</b> Gross NPA {fmt_pct(gross[-1], 2)}"
        if net[-1] is not None:
            txt += f" and net NPA {fmt_pct(net[-1], 2)}"
        txt += f" in {labs[-1]}"
        if len(labs) >= 5 and gross[0] is not None:
            txt += f" ({fmt_pct(gross[0], 2)} in {labs[0]})"
        pts.append(txt + ".")
    if res.build is None:
        pts.append("<b>Forecast basis.</b> Automatic core: operating costs and provisions are one combined expense "
                   "ratio, which understates a credit shock. A sourced bank build (advances, margin, cost to "
                   "income, credit cost) replaces it.")
    else:
        pts.append("<b>Forecast basis.</b> Sourced bank build: loan growth, net interest margin, cost to income "
                   "and credit cost replace the automatic core drivers.")
    for fam, lab, tail in (("model", "Model flags", "These need the analyst's response before publication."),
                           ("company", "Company flags", "These question the lender's returns, asset quality or "
                                                        "governance and need the analyst's response before "
                                                        "publication.")):
        hi = [fl for fl in res.flags if fl.severity == "high" and getattr(fl, "category", "model") == fam]
        if hi:
            pts.append(f"<b>{lab}.</b> " + "; ".join(flag_title(fl.code) for fl in hi) + f". {tail}")
    return pts


def _key_financials(r: R, width: float):
    m = lender_metrics(r.res)
    idx = window(m, 3, 3)
    n = m["n_actual"]
    heads = pick(m, "labels", idx)
    rows = [[r.P(f"YE {r.res.fin.period_labels[-1][:3]} ({RS} Cr)", "thl")] + [r.P(h, "th") for h in heads]]
    pg = lambda x: fmt_pct(x, 1, True)
    spec = [("Net interest income", "nii", fmt_num), ("  growth", "nii_growth", pg),
            ("Other income", "other_income", fmt_num), ("Expenses incl. provisions", "operating_cost", fmt_num),
            ("Attrib. profit", "profit_attributable", fmt_num),
            (f"EPS ({RS})", "eps", lambda x: fmt_num(x, 2)), ("  growth", "eps_growth", pg),
            (f"Book value / share ({RS})", "bvps", lambda x: fmt_num(x, 1)),
            ("P/E (x)", "pe", fmt_x), ("P/B (x)", "pb", lambda x: fmt_x(x, 2)),
            ("ROE", "roe", fmt_pct), ("ROA", "roa", lambda x: fmt_pct(x, 2)), ("Dividend yield", "div_yield", fmt_pct)]
    for lab, key, fmt in spec:
        rows.append([r.P(lab, "tdl")] + [r.P(fmt(m[key][i]) if m[key][i] is not None else "n/a", "td") for i in idx])
    lw = width * 0.3
    cw = (width - lw) / len(heads)
    est = [k + 1 for k, i in enumerate(idx) if i >= n]
    t = data_table(r.theme, rows, [lw] + [cw] * len(heads), estimate_cols=est, bold_rows=(1, 5))
    t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 1.5), ("RIGHTPADDING", (0, 0), (-1, -1), 1.5)]))
    return t


def _valuation_strip(r: R, width: float):
    """Compact method -> target table for page 1."""
    v = r.res.valuation
    short = {"residual_income": "Residual income (12m)", "pb": "Price to book, own history", "pe": "P/E, own history"}
    rows = [[r.P("Method", "thl"), r.P(f"Value ({RS})", "th"), r.P("Weight", "th")]]
    for leg in LEGS:
        val = v.method_values.get(leg)
        rows.append([r.P(short[leg], "tdl"), r.P(f"{val:,.0f}" if val is not None else "n/a", "td"),
                     r.P(fmt_pct(v.weights.get(leg, 0), 0) if val is not None else "-", "td")])
    if r.res.group is not None:
        rows.append([r.P(LEG_LABELS["subsidiaries"], "tdl"), r.P(f"{v.subsidiaries_value:,.0f}", "td"),
                     r.P("added", "td")])
    rows.append([r.P("<b>12-month target</b>", "tdl"), r.P(f"<b>{v.target_price:,.0f}</b>", "tdb"), r.P("", "td")])
    return data_table(r.theme, rows, [width * 0.56, width * 0.19, width * 0.25], total_rows=(len(rows) - 1,))


def front_page(r: R) -> list:
    res = r.res
    f, v = res.fin, res.valuation
    st = r.st
    wm = (CONTENT_W - GAP) * MAIN_SHARE
    ws = CONTENT_W - GAP - wm
    nar = r.nar
    main = [Paragraph(f"{f.name}", st["h2"]),
            Paragraph(r.N(nar.get("headline")) if nar else auto_headline(r), st["headline"])]
    if nar and nar.get("thesis_points"):
        for tp in nar.get("thesis_points")[:5]:
            main.append(Paragraph(f"<b>{r.N(tp['title'])}.</b> {r.N(tp.get('summary') or tp['text'])}", st["bul"],
                                  bulletText="■"))
        main += _key_risks(r)
    else:
        main.append(Paragraph("<i>Automatic summary from the model; the analyst narrative has not been written "
                              "yet.</i>", st["small"]))
        for pt in lender_points(r):
            main.append(Paragraph(pt, st["bul"], bulletText="■"))
    main += [Spacer(1, 4), Paragraph("Key financials and valuation", st["h3"]), _key_financials(r, wm),
             Paragraph("Source: Screener.in (A = reported), model estimates (E). Multiples at the current price. "
                       "ROE = attributable profit / average net worth; ROA = profit after tax / average total "
                       "assets. EPS for reported years as reported.", st["source"])]
    m = lender_metrics(res)
    idx = window(m, 6, None)
    na = sum(1 for i in idx if i < m["n_actual"])
    ch_w = (wm - 10) * 0.52
    height = r.front_h - 4
    left_head = Paragraph("Net interest income and return on equity", st["h3"])
    left_src = Paragraph("Dark = reported, light = forecast. Source: Screener.in, model.", st["source"])
    sc = v.scenarios
    right_col = [Paragraph("Valuation: methods to target", st["h3"]), _valuation_strip(r, wm - 10 - ch_w),
                 Paragraph("Residual income rolled forward 12 months; multiples on book value and earnings 12 "
                           "months ahead." + (f" Bull / bear: {RS}{sc['bull'].target:,.0f} / "
                                              f"{RS}{sc['bear'].target:,.0f}." if sc else ""), st["source"])]
    left_room = height - height_of(main, wm) - 6 - height_of([left_head, left_src], ch_w)
    ch_h = max(FRONT_CHART_H[0], min(FRONT_CHART_H[1], left_room - 2))
    p = r.charts.bars_line("front_nii", pick(m, "labels", idx), pick(m, "nii", idx), pick(m, "roe", idx), na, ch_w,
                           ch_h, f"Net interest income ({RS} Cr)", "Return on equity")
    left_col = [left_head, r.img(p, ch_w, ch_h), left_src]
    main += [Spacer(1, 6), pair(left_col, right_col, w_left=0.52, gap=10, width=wm)]
    left = KeepInFrame(wm, height, main, mode="shrink")
    right = KeepInFrame(ws, height, _sidebar(r, ws), mode="shrink")
    t = Table([[left, "", right]], colWidths=[wm, GAP, ws])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return [t]
