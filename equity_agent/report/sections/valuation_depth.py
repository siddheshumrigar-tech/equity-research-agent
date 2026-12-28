"""Valuation depth exhibits for the valuation section: model vs consensus and the Monte Carlo distribution.

Both are shown for context only. Consensus never changes a model number; the Monte Carlo result is a stored
simulation around the base case and is not part of the target or the rating.
"""
from __future__ import annotations

from reportlab.platypus import Spacer

from ..common import R, pair
from ..styles import CONTENT_W, HALF_W, RS, data_table, fmt_num, fmt_pct, fmt_rs


def _value(row: dict, x) -> str:
    if x is None:
        return "n/a"
    return fmt_num(x) if row["unit"] == "Rs Cr" else fmt_num(x, 2 if abs(x) < 1000 else 0)


def consensus_block(r: R) -> list:
    cmp = getattr(r.res, "consensus", None)
    if not cmp:
        return []
    w = CONTENT_W
    rows = [[r.P("", "thl"), r.P("Model", "th"), r.P("Consensus", "th"), r.P("Model vs consensus", "th"),
             r.P("Consensus source", "thl"), r.P("Detail", "thl")]]
    for row in cmp["rows"]:
        unit = f" ({RS} Cr)" if row["unit"] == "Rs Cr" else f" ({RS})"
        bold = row["key"] == "target"
        rows.append([r.P(row["item"] + unit, "tdl"), r.P(_value(row, row["model"]), "tdb" if bold else "td"),
                     r.P(_value(row, row["consensus"]), "tdb" if bold else "td"),
                     r.P(fmt_pct(row["difference"], 1, True), "tdb" if bold else "td"),
                     r.P(row["source"], "tdl"), r.P(row.get("detail", ""), "small")])
    if cmp.get("consensus_upside") is not None:
        rows.append([r.P("Upside to target at the current price", "tdl"), r.P(fmt_pct(cmp["model_upside"], 1, True), "td"),
                     r.P(fmt_pct(cmp["consensus_upside"], 1, True), "td"), r.P("", "td"),
                     r.P(cmp.get("target_source") or "", "tdl"),
                     r.P(f"Model rating {cmp['model_rating']}"
                         + (f"; consensus recommendation {cmp['recommendation']}" if cmp.get("recommendation") else ""),
                         "small")])
    t = data_table(r.theme, rows, [w * 0.24, w * 0.11, w * 0.11, w * 0.12, w * 0.12, w * 0.30])
    src = "; ".join(f"{k}: {v}" for k, v in cmp["sources"].items())
    note = " ".join([cmp["statement"]] + list(cmp.get("notes", [])))
    return [r.ex.make("Model vs consensus (comparison only)", [t, Spacer(1, 2), r.P(note, "small")],
                      f"Model; consensus from {src}")]


DDM_TITLE = "Dividend discount model (cross-check, not in the target)"


def ddm_block(r: R) -> list:
    """Two-stage DDM on the model's forecast (``valuation.dividend_discount``): DPS by forecast year, the terminal
    payout and ROE, PV of dividends and of the terminal value, value today and in 12 months, vs price and target."""
    d = getattr(r.res.valuation, "ddm", None)
    if d is None:
        return []
    w = CONTENT_W
    nf = len(d.years)
    head = [r.P(f"{RS} / share", "thl")] + [r.P(y, "th") for y in d.years] + [r.P("Terminal", "th")]
    rows = [head,
            [r.P("EPS", "tdl")] + [r.P(fmt_num(x, 2), "td") for x in d.eps] + [r.P("", "td")],
            [r.P("Dividend per share (DPS)", "tdl")] + [r.P(fmt_num(x, 2), "td") for x in d.dps]
            + [r.P(fmt_num(d.dps_terminal, 2), "td")],
            [r.P("Payout (terminal: 1 - g / ROE)", "tdl")] + [r.P(fmt_pct(x, 0), "td") for x in d.payout]
            + [r.P(fmt_pct(d.payout_terminal, 0), "td")],
            [r.P(f"PV of DPS at Ke {fmt_pct(d.ke, 1)}", "tdl")] + [r.P(fmt_num(x, 2), "td") for x in d.pv]
            + [r.P(fmt_num(d.pv_tv, 2), "td")]]
    t1 = data_table(r.theme, rows, [w * 0.30] + [w * 0.70 / (nf + 1)] * (nf + 1))
    pairs = [("Terminal growth / ROE final year", f"{fmt_pct(d.g, 1)} / {fmt_pct(d.roe_last, 1)}"),
             ("Terminal value (TV)", fmt_num(d.tv, 2)),
             ("PV of dividends / PV of TV", f"{fmt_num(d.sum_pv, 2)} / {fmt_num(d.pv_tv, 2)}"),
             ("DDM value today", fmt_rs(d.value)),
             ("DDM value in 12 months", fmt_rs(d.value_12m)),
             ("vs price / vs 12-month target", f"{fmt_pct(d.vs_price, 1, True)} / {fmt_pct(d.vs_target, 1, True)}")]
    body = []
    for k in range(0, len(pairs), 2):
        row = []
        for lab, val in pairs[k:k + 2]:
            row += [r.P(lab, "tdl"), r.P(val, "tdb" if "value" in lab else "td")]
        body.append(row)
    t2 = data_table(r.theme, body, [w * 0.30, w * 0.20, w * 0.30, w * 0.20])
    note = (f"Not meaningful: {d.reason}." if d.reason else
            "A cross-check only: the DDM is not part of the blend, the target or the rating. The terminal stage is "
            f"{fmt_pct(d.pv_tv / d.value_bs if d.value_bs else None, 0)} of the DDM value at the balance-sheet date.")
    return [r.ex.make(DDM_TITLE, [t1, Spacer(1, 3), t2, Spacer(1, 2), r.P(note, "small")],
                      "Model; DPS from the forecast payout, discounted at the cost of equity with the DCF timing and "
                      "rolled at Ke - dividend yield")]


def monte_carlo_block(r: R) -> list:
    mc = getattr(r.res, "monte_carlo", None)
    if mc is None:
        return []
    w, h = HALF_W, 150
    marks = [(k.upper(), v) for k, v in mc.percentiles.items() if k != "p50"]
    p = r.charts.histogram("monte_carlo", mc.hist_edges, mc.hist_counts, mc.price, mc.base_target, marks, w, h)
    rows = [[r.P("12-month target", "thl"), r.P(f"{RS} / share", "th")]]
    stats = [("Base case (the target)", mc.base_target), ("Mean of the draws", mc.mean), ("Median", mc.median),
             ("5th percentile", mc.percentiles["p5"]), ("25th percentile", mc.percentiles["p25"]),
             ("75th percentile", mc.percentiles["p75"]), ("95th percentile", mc.percentiles["p95"])]
    for lab, x in stats:
        rows.append([r.P(lab, "tdl"), r.P(fmt_num(x), "tdb" if lab.startswith("Base") else "td")])
    rows.append([r.P("Probability", "thl"), r.P("", "th")])
    rows.append([r.P(f"Target above the share price ({RS}{mc.price:,.0f})", "tdl"),
                 r.P(fmt_pct(mc.prob_above_price, 0), "tdb")])
    for lab, prob in mc.prob_rating.items():
        rows.append([r.P(f"Rating band {lab}" if lab.isupper() and " " not in lab else lab.capitalize(), "tdl"),
                     r.P(fmt_pct(prob, 0), "td")])
    t = data_table(r.theme, rows, [w * 0.68, w * 0.32])
    left = r.ex.make(f"Monte Carlo: distribution of the 12-month target ({mc.draws:,} draws)", r.img(p, w, h),
                     "Model simulation (stored result). Dashed line: share price; solid line: base-case target; "
                     "dotted lines: 5th, 25th, 75th and 95th percentile", width=w)
    right = r.ex.make("Monte Carlo: target percentiles and rating probabilities", t,
                      f"Model simulation, seed {mc.seed}. Revenue growth, EBITDA margin, capex, WACC and terminal "
                      f"growth sampled around the base case (a bull / bear offset = {mc.z_at_offset:.1f} standard "
                      f"deviations; growth and margin correlated {mc.correlation:.1f}); multiples held at the base "
                      "case. Not part of the target or the rating", width=w)
    return [pair(left, right)]
