"""Valuation of a lender: methods to target, cost of equity, the residual-income table, the price-to-book and P/E
bands, sensitivities, the football field, scenarios, the peer cross-check, the sum of the parts when supplied,
the change in estimates and the flags.

There is no DCF, no enterprise value and no EV/EBITDA for a lender: debt is its raw material, so it is valued on
equity (``docs/upgrade/bank-model.md`` section 6).
"""
from __future__ import annotations

from datetime import date

from reportlab.platypus import Paragraph, Spacer, TableStyle

from ...bank.valuation import LEG_LABELS, LEGS
from ..common import R, pair
from ..layout import section_title
from ..styles import CONTENT_W, HALF_W, RS, c, data_table, fmt_num, fmt_pct, fmt_rs, fmt_x
from .bank_common import chart_exhibit, flat
from .valuation import flags_block

X2 = lambda x: fmt_x(x, 2)


def method_table(r: R, width: float = CONTENT_W):
    res = r.res
    v = res.valuation
    rows = [[r.P("Method", "thl"), r.P("Basis", "thl"), r.P(f"Value ({RS})", "th"), r.P("Weight", "th"),
             r.P(f"Contribution ({RS})", "th")]]
    pb, pe = v.pb_band, v.pe_band

    def band_text(b, per, per_label, d):
        if b is None or b.base is None:
            return "not available"
        if b.current is not None and b.median is not None:
            return (f"{b.base:.{d}f}x = current {b.current:.{d}f}x + {b.reversion:.0%} of the gap to the "
                    f"{b.median:.{d}f}x median; {per_label} {RS}{per:,.1f}")
        return f"{b.base:.{d}f}x on {per_label} {RS}{per:,.1f}"

    basis = {"residual_income": (f"Cost of equity {v.ke:.1%}, g {v.terminal_growth:.1%}; excess return fades to "
                                 f"{v.ri.share:.0%} of its year-5 level; rolled forward at Ke - yield"),
             "pb": band_text(pb, v.bvps_12m, "book value per share in 12 months", 2),
             "pe": band_text(pe, v.ntm_eps, "NTM EPS", 1)}
    for leg in LEGS:
        val = v.method_values.get(leg)
        w = v.weights.get(leg, 0.0)
        rows.append([r.P(LEG_LABELS[leg], "tdl"), r.P(basis[leg], "tdl"), r.P(fmt_rs(val), "td"),
                     r.P(fmt_pct(w, 0) if val is not None else "-", "td"),
                     r.P(fmt_rs(val * w) if val is not None else "-", "td")])
    if res.group is not None:
        g = v.group
        rows.append([r.P("<b>The bank alone (weighted)</b>", "tdl"), r.P("standalone figures, subsidiaries removed", "tdl"),
                     r.P(fmt_rs(v.core_value), "tdb"), r.P("", "td"), r.P(fmt_rs(v.core_value), "tdb")])
        rows.append([r.P(LEG_LABELS["subsidiaries"], "tdl"),
                     r.P(f"{RS}{g['subsidiaries_value_after_discount_cr']:,.0f} Cr after a "
                         f"{g['holding_company_discount']:.0%} holding-company discount", "tdl"),
                     r.P(fmt_rs(v.subsidiaries_value), "td"), r.P("added", "td"),
                     r.P(fmt_rs(v.subsidiaries_value), "td")])
    rows.append([r.P("<b>12-month target price</b>", "tdl"), r.P("", "tdl"), r.P(f"<b>{fmt_rs(v.target_price)}</b>", "tdb"),
                 r.P("", "td"), r.P(f"<b>{fmt_rs(v.target_price)}</b>", "tdb")])
    rows.append([r.P("Expected total return / rating", "tdl"),
                 r.P(f"upside {fmt_pct(v.upside, 1, True)} + dividend yield {fmt_pct(v.dividend_yield)}", "tdl"),
                 r.P(fmt_pct(v.expected_total_return, 1, True), "tdb"), r.P("", "td"), r.P(f"<b>{v.rating}</b>", "tdb")])
    w = width
    return data_table(r.theme, rows, [w * 0.27, w * 0.39, w * 0.11, w * 0.09, w * 0.14], total_rows=(len(rows) - 2,))


def _coe_table(r: R, width: float):
    v, cfg = r.res.valuation, r.res.cfg
    rows = [[r.P("Cost of equity", "thl"), r.P("Value", "th"), r.P("Source / basis", "thl")],
            [r.P("Risk-free rate", "tdl"), r.P(fmt_pct(v.rf, 2), "td"), r.P(cfg.get("risk_free_source", ""), "small")],
            [r.P("Equity risk premium", "tdl"), r.P(fmt_pct(v.erp, 2), "td"),
             r.P(cfg.get("equity_risk_premium_source", ""), "small")],
            [r.P("Beta", "tdl"), r.P(f"{v.beta:.2f}", "td"), r.P(v.beta_source, "small")],
            [r.P("<b>Cost of equity (Ke)</b>", "tdl"), r.P(f"<b>{fmt_pct(v.ke_base, 2)}</b>", "tdb"), r.P("CAPM", "small")],
            [r.P("Terminal growth (g)", "tdl"), r.P(fmt_pct(v.terminal_growth, 2), "td"),
             r.P(cfg.get("terminal_growth_source", ""), "small")],
            [r.P("Dividend yield", "tdl"), r.P(fmt_pct(v.dividend_yield, 2), "td"), r.P("Screener.in", "small")],
            [r.P("Roll-forward rate (Ke - yield)", "tdl"), r.P(fmt_pct(v.roll_rate, 2), "td"),
             r.P("value today -> value in 12 months", "small")],
            [r.P("Share of FY1 after the valuation date", "tdl"), r.P(f"{v.ntm_weight:.2f}", "td"),
             r.P(f"valuation date {date.fromisoformat(v.valuation_date):%d %b %Y}", "small")]]
    return data_table(r.theme, rows, [width * 0.4, width * 0.16, width * 0.44], total_rows=(4,))


def _ri_table(r: R):
    v, fc = r.res.valuation, r.res.forecast
    ri = v.ri
    n_e = len(fc.years)
    heads = fc.year_labels + [f"FY{y % 100:02d}F" for y in v.years[n_e:]]
    pad = lambda xs, n_before=0: [None] * n_before + list(xs) + [None] * (len(heads) - n_before - len(xs))
    rows = [[r.P(f"{RS} Cr", "thl")] + [r.P(h, "th") for h in heads]]
    spec = [("Opening net worth", pad(ri.book_open), fmt_num, False),
            ("Attributable profit", pad(ri.profit), fmt_num, False),
            ("Capital charge (Ke x opening net worth)", pad(ri.capital_charge), fmt_num, False),
            ("Residual income", ri.ri, fmt_num, True),
            ("Growth of residual income (fade)", pad(ri.growth_fade, n_e), fmt_pct, False),
            ("Share of year-5 excess return kept", pad(ri.factor_fade, n_e), lambda x: fmt_pct(x, 0), False),
            ("Discount factor", ri.dfs, lambda x: f"{x:.3f}", False),
            ("PV of residual income", ri.pvs, fmt_num, False)]
    tot = []
    for k, (lab, vals, fmt, bold) in enumerate(spec, 1):
        if bold:
            tot.append(k)
        rows.append([r.P(f"<b>{lab}</b>" if bold else lab, "tdl")] +
                    [r.P(fmt(x) if x is not None else "", "tdb" if bold else "td") for x in vals])
    lw = CONTENT_W * 0.24
    cw = (CONTENT_W - lw) / len(heads)
    return data_table(r.theme, rows, [lw] + [cw] * len(heads), estimate_cols=range(n_e + 1, len(heads) + 1),
                      total_rows=tot)


def _ri_bridge(r: R, width: float):
    v, f = r.res.valuation, r.res.fin
    ri = v.ri
    fy0 = f"FY{f.years[-1] % 100:02d}"
    core = " (the bank alone: investment in subsidiaries at cost removed)" if r.res.group is not None else ""
    rows = [[r.P("Residual income to value", "thl"), r.P(f"{RS} Cr", "th")],
            [r.P(f"Net worth, {fy0}{core}", "tdl"), r.P(fmt_num(ri.book0), "td")],
            [r.P("PV of residual income, explicit years", "tdl"), r.P(fmt_num(ri.sum_pv_explicit), "td")],
            [r.P("PV of residual income, fade years", "tdl"), r.P(fmt_num(ri.sum_pv_fade), "td")],
            [r.P("PV of terminal value", "tdl"), r.P(fmt_num(ri.pv_tv), "td")],
            [r.P(f"<b>Equity value at the {fy0} year end</b>", "tdl"), r.P(f"<b>{fmt_num(ri.equity_value)}</b>", "tdb")],
            [r.P("  net worth share of the value", "tdl"), r.P(fmt_pct(ri.book_share, 0), "td")],
            [r.P("  terminal value share of the value", "tdl"), r.P(fmt_pct(ri.tv_share, 0), "td")],
            [r.P(f"Per share at the {fy0} year end ({RS})", "tdl"), r.P(f"{v.ri_value_fy0:,.2f}", "td")],
            [r.P(f"Per share today ({RS})", "tdl"), r.P(f"{v.ri_value:,.2f}", "td")],
            [r.P(f"<b>Per share in 12 months ({RS})</b>", "tdl"), r.P(f"<b>{v.ri_value_12m:,.2f}</b>", "tdb")]]
    return data_table(r.theme, rows, [width * 0.72, width * 0.28], total_rows=(5, 10))


def _band_table(r: R, width: float):
    """Own-history price to book and P/E: yearly multiples, median, current, base / bear / bull and the values."""
    v = r.res.valuation
    rows = [[r.P("Own multiple history", "thl"), r.P("Price to book", "th"), r.P("P/E", "th")]]
    years = list(dict.fromkeys(list(v.pb_band.history if v.pb_band else {}) + list(v.pe_band.history if v.pe_band else {})))
    get = lambda b, y, d: (f"{b.history[y]:.{d}f}x" + ("*" if y in b.excluded else "")) if b and y in b.history else "n/a"
    for y in years:
        rows.append([r.P(f"{y} year end", "tdl"), r.P(get(v.pb_band, y, 2), "td"), r.P(get(v.pe_band, y, 1), "td")])
    n_hist = len(rows)
    val = lambda b, attr, d: fmt_x(getattr(b, attr), d) if b is not None else "n/a"
    for lab, attr in (("Median", "median"), ("Standard deviation", "sd"), ("Current", "current"),
                      ("Base (target multiple)", "base"), ("Bear", "bear"), ("Bull", "bull")):
        bold = attr == "base"
        rows.append([r.P(f"<b>{lab}</b>" if bold else lab, "tdl"), r.P(val(v.pb_band, attr, 2), "tdb" if bold else "td"),
                     r.P(val(v.pe_band, attr, 1), "tdb" if bold else "td")])
    rows.append([r.P(f"Per share 12 months ahead ({RS})", "tdl"), r.P(f"{v.bvps_12m:,.1f} (book)", "td"),
                 r.P(f"{v.ntm_eps:,.1f} (EPS)", "td")])
    rows.append([r.P(f"<b>Value ({RS})</b>", "tdl"), r.P(f"<b>{fmt_rs(v.pb_value)}</b>", "tdb"),
                 r.P(f"<b>{fmt_rs(v.pe_value)}</b>", "tdb")])
    rows.append([r.P(f"Bear - bull value ({RS})", "tdl"),
                 r.P(f"{fmt_num(v.pb_low)} - {fmt_num(v.pb_high)}" if v.pb_low is not None else "n/a", "td"),
                 r.P(f"{fmt_num(v.pe_low)} - {fmt_num(v.pe_high)}" if v.pe_low is not None else "n/a", "td")])
    return data_table(r.theme, rows, [width * 0.44, width * 0.28, width * 0.28], total_rows=(n_hist, len(rows) - 2))


def _grid(r: R, rows_lab, cols_lab, grid, width, corner, center=(2, 2)):
    rows = [[r.P(corner, "thl")] + [r.P(h, "th") for h in cols_lab]]
    for lab, row in zip(rows_lab, grid):
        rows.append([r.P(lab, "tdlb")] + [r.P(fmt_num(x) if x is not None else "n/a", "td") for x in row])
    t = data_table(r.theme, rows, [width * 0.2] + [width * 0.16] * len(cols_lab))
    t.setStyle(TableStyle([("BACKGROUND", (center[1] + 1, center[0] + 1), (center[1] + 1, center[0] + 1),
                            c(r.theme.light))]))
    return t


def football_rows(res) -> list:
    """(label, low, high) per bar; the 52-week range is the market snapshot's, as on page 1."""
    f, v = res.fin, res.valuation
    rows = []
    snap = res.snapshot
    lo52, hi52 = (snap.low_52, snap.high_52) if snap else (f.low_52, f.high_52)
    if lo52 and hi52:
        rows.append(("52-week range", lo52, hi52))
    grid = [x for row in v.sensitivity_grid for x in row if x is not None]
    if grid:
        k = 1 + v.roll_rate
        add = v.subsidiaries_value
        rows.append(("Residual income, 12m (Ke, g +/-1pp)" + (" + subsidiaries" if add else ""),
                     min(grid) * k + add, max(grid) * k + add))
    if v.pb_low is not None:
        rows.append((f"P/B {v.pb_band.bear:.1f}x-{v.pb_band.bull:.1f}x book in 12m (bear-bull)"
                     + (" + subsidiaries" if v.subsidiaries_value else ""),
                     v.pb_low + v.subsidiaries_value, v.pb_high + v.subsidiaries_value))
    if v.pe_low is not None:
        rows.append((f"P/E {v.pe_band.bear:.0f}x-{v.pe_band.bull:.0f}x NTM EPS (bear-bull)"
                     + (" + subsidiaries" if v.subsidiaries_value else ""),
                     v.pe_low + v.subsidiaries_value, v.pe_high + v.subsidiaries_value))
    if v.scenarios:
        rows.append(("Bear - bull scenarios", v.scenarios["bear"].target, v.scenarios["bull"].target))
    return rows


def scenarios(r: R) -> list:
    res = r.res
    v = res.valuation
    if not v.scenarios:
        return []
    order = ("bear", "base", "bull")
    sc = v.scenarios
    last = res.forecast.year_labels[-1]
    build = res.build is not None
    rows = [[r.P("", "thl")] + [r.P(s.title(), "th") for s in order]]
    spec = [("Loan growth, long run (driver)" if build else "Growth in total assets, long run (driver)",
             lambda s: fmt_pct(s.asset_growth)),
            ("Net interest income / average assets, long run", lambda s: fmt_pct(s.nii_ratio, 2))]
    if build:
        d = res.drivers
        spec += [("Cost to income, final year", lambda s: fmt_pct(d.value("cost_to_income", s.scenario))),
                 ("Credit cost multiple (x the build's credit cost)",
                  lambda s: f"{d.value('credit_cost_mult', s.scenario):.2f}x")]
    else:
        spec.append(("Expenses incl. provisions / average assets, long run", lambda s: fmt_pct(s.expense_ratio, 2)))
    spec += [("Cost of equity", lambda s: fmt_pct(s.ke, 2)), ("Terminal growth", lambda s: fmt_pct(s.terminal_growth)),
             ("Share of year-5 excess return kept", lambda s: fmt_pct(s.excess_return_share, 0)),
             (f"Attributable profit {last} ({RS} Cr)", lambda s: fmt_num(s.profit_final)),
             (f"Return on equity {last}", lambda s: fmt_pct(s.roe_final)),
             (f"Leverage {last}", lambda s: f"{s.leverage_final:.1f}x"),
             (f"Residual income value, 12m ({RS})", lambda s: fmt_rs(s.ri_value_12m)),
             (f"Price-to-book value ({RS})", lambda s: (fmt_rs(s.pb_value) + f" ({s.pb_multiple:.2f}x)")
              if s.pb_value is not None else "n/a"),
             (f"P/E value ({RS})", lambda s: (fmt_rs(s.pe_value) + f" ({s.pe_multiple:.1f}x)")
              if s.pe_value is not None else "n/a")]
    if res.group is not None:
        spec.append((f"Subsidiaries ({RS} per share)", lambda s: fmt_rs(s.subsidiaries_value)))
    spec += [(f"Scenario value ({RS})", lambda s: fmt_rs(s.target)),
             ("Expected total return", lambda s: fmt_pct(s.expected_total_return, 1, True)),
             ("Probability", lambda s: fmt_pct(s.probability, 0))]
    for lab, fn in spec:
        bold = lab.startswith("Scenario value")
        rows.append([r.P(lab, "tdl")] + [r.P(fn(sc[s]), "tdb" if bold else "td") for s in order])
    t = data_table(r.theme, rows, [CONTENT_W * 0.4] + [CONTENT_W * 0.2] * 3,
                   total_rows=(1 + [lab for lab, _ in spec].index(f"Scenario value ({RS})"),))
    note = (f"Probability-weighted value {RS}{v.prob_weighted_value:,.0f}; the target is the base case. Each "
            "scenario runs through the forecast and the three methods.")
    if not build:
        span = len(res.drivers.bank_anchors.years) if res.drivers.bank_anchors is not None else 10
        note += (f" The combined expense ratio uses the lender's own {span}-year anchor range (25th / 75th "
                 "percentile); it understates a credit shock, because provisions are not separated from operating "
                 "costs.")
    return [r.ex.make("Bull / base / bear (each through forecast, residual income and multiples)",
                      [t, Spacer(1, 2), r.P(note, "small")],
                      "Model; scenario rules in config/market.json (bank.scenarios)")]


def lender_monte_carlo_block(r: R) -> list:
    mc = getattr(r.res, "monte_carlo", None)
    if mc is None:
        return []
    w, h = HALF_W, 138
    marks = [("P10", mc.p10), ("P25", mc.p25), ("P75", mc.p75), ("P90", mc.p90)]
    p = r.charts.histogram("monte_carlo", mc.hist_edges, mc.hist_counts, mc.price, mc.base_target, marks, w, h)
    rows = [
        [r.P("12-month target", "thl"), r.P(f"{RS} / share", "th")],
        [r.P("Base case (the target)", "tdl"), r.P(fmt_num(mc.base_target), "tdb")],
        [r.P("Mean / median (P50)", "tdl"), r.P(f"{fmt_num(mc.mean)} / {fmt_num(mc.median)}", "td")],
        [r.P("10th / 90th percentile", "tdl"), r.P(f"{fmt_num(mc.p10)} - {fmt_num(mc.p90)}", "td")],
        [r.P("25th / 75th percentile", "tdl"), r.P(f"{fmt_num(mc.p25)} - {fmt_num(mc.p75)}", "td")],
        [r.P(f"Target above the share price ({RS}{mc.price:,.0f})", "tdl"),
         r.P(fmt_pct(mc.prob_above_price, 0), "tdb")],
    ]
    for lab, prob in mc.prob_rating.items():
        rows.append([r.P(f"Rating band {lab}" if lab.isupper() and " " not in lab else lab.capitalize(), "tdl"),
                     r.P(fmt_pct(prob, 0), "td")])
    t = data_table(r.theme, rows, [w * 0.66, w * 0.34])
    left = r.ex.make(
        f"Monte Carlo: distribution of the 12-month target ({mc.draws:,} draws)",
        r.img(p, w, h),
        "Model simulation (stored result). Dashed line: share price; solid line: base-case target; "
        "dotted lines: 10th, 25th, 75th and 90th percentile",
        width=w,
    )
    right = r.ex.make(
        "Monte Carlo: target percentiles and rating probabilities",
        t,
        f"Model simulation, seed {mc.seed} ({mc.valid_trials:,} of {mc.draws:,} draws valued). Asset growth, "
        "net interest income / average assets, other income / average assets, expense ratio and cost of equity "
        "sampled around the base case; P/B and P/E multiples held at the base case. Not part of the target or "
        "the rating",
        width=w,
    )
    return [pair(left, right)]


def _cons_val(row: dict, x) -> str:
    if x is None:
        return "n/a"
    return fmt_num(x) if row["unit"] == "Rs Cr" else fmt_num(x, 2 if abs(x) < 1000 else 0)


def lender_consensus_block(r: R) -> list:
    cmp = getattr(r.res, "consensus", None)
    if not cmp:
        return []
    w = CONTENT_W
    rows = [[r.P("", "thl"), r.P("Model", "th"), r.P("Consensus", "th"), r.P("Model vs consensus", "th"),
             r.P("Consensus source", "thl"), r.P("Detail", "thl")]]
    for row in cmp["rows"]:
        unit = f" ({RS} Cr)" if row["unit"] == "Rs Cr" else f" ({RS})"
        bold = row["key"] == "target"
        rows.append([
            r.P(row["item"] + unit, "tdl"),
            r.P(_cons_val(row, row["model"]), "tdb" if bold else "td"),
            r.P(_cons_val(row, row["consensus"]), "tdb" if bold else "td"),
            r.P(fmt_pct(row["difference"], 1, True), "tdb" if bold else "td"),
            r.P(row["source"], "tdl"),
            r.P(row.get("detail", ""), "small"),
        ])
    if cmp.get("consensus_upside") is not None:
        rows.append([
            r.P("Upside to target at the current price", "tdl"),
            r.P(fmt_pct(cmp["model_upside"], 1, True), "td"),
            r.P(fmt_pct(cmp["consensus_upside"], 1, True), "td"),
            r.P("", "td"),
            r.P(cmp.get("target_source") or "", "tdl"),
            r.P(
                f"Model rating {cmp['model_rating']}"
                + (f"; consensus recommendation {cmp['recommendation']}" if cmp.get("recommendation") else ""),
                "small",
            ),
        ])
    t = data_table(r.theme, rows, [w * 0.25, w * 0.11, w * 0.11, w * 0.12, w * 0.12, w * 0.29])
    src = "; ".join(f"{k}: {v}" for k, v in cmp["sources"].items())
    note = " ".join([cmp["statement"]] + list(cmp.get("notes", [])))
    return [r.ex.make("Model vs consensus (comparison only)", [t, Spacer(1, 2), r.P(note, "small")],
                      f"Model; consensus from {src}")]


def _peer_check(r: R, width: float):
    pc = r.res.valuation.peer_check
    if not pc:
        return None
    rows = [[r.P("Peer cross-check of the price-to-book leg", "thl"), r.P("Value", "th")],
            [r.P(f"Peer median price to book ({pc['peer_count']} peers)", "tdl"), r.P(X2(pc["peer_median_pb"]), "td")],
            [r.P("Peer median return on equity", "tdl"), r.P(fmt_pct(pc["peer_median_roe"]), "td")],
            [r.P("Company return on equity (same definition)", "tdl"), r.P(fmt_pct(pc["company_roe"]), "td")],
            [r.P("<b>ROE-adjusted peer price to book</b>", "tdl"), r.P(f"<b>{X2(pc['roe_adjusted_peer_pb'])}</b>", "tdb")],
            [r.P("Own-history base multiple (the leg)", "tdl"), r.P(X2(pc["company_pb_base"]), "td")],
            [r.P(f"Ratio (flag above {pc['ratio_max']:.1f}x or below {1 / pc['ratio_max']:.2f}x)", "tdl"),
             r.P(X2(pc["ratio"]), "td")]]
    return r.ex.make("Peers' price to book and return on equity: a cross-check, not a method",
                     data_table(r.theme, rows, [width * 0.72, width * 0.28], total_rows=(4,)),
                     "Screener.in peer pages, model. ROE-adjusted = peer median P/B x (company ROE / peer median "
                     "ROE); ROE = last fiscal year's net profit / average net worth.", width=width)


def _sotp_block(r: R) -> list:
    """Bank group: subsidiaries at value, the adjustments to the bank's book and profit, the multiple factors."""
    res = r.res
    v, g = res.valuation, res.valuation.group
    if res.group is None or not g:
        return []
    rows = [[r.P("Subsidiary", "thl"), r.P("Stake", "th"), r.P(f"Value of 100% ({RS} Cr)", "th"),
             r.P(f"Attributable ({RS} Cr)", "th"), r.P("Basis", "thl")]]
    for s in g["subsidiaries"]:
        rows.append([r.P(s["name"], "tdl"), r.P(fmt_pct(s["stake"], 1), "td"), r.P(fmt_num(s["value_cr"]), "td"),
                     r.P(fmt_num(s["attributable_cr"]), "td"), r.P(s.get("method", ""), "small")])
    rows.append([r.P("Sum", "tdl"), r.P("", "td"), r.P("", "td"), r.P(fmt_num(g["subsidiaries_value_gross_cr"]), "td"),
                 r.P("", "small")])
    rows.append([r.P(f"Holding-company discount {g['holding_company_discount']:.0%}", "tdl"), r.P("", "td"),
                 r.P("", "td"), r.P(fmt_num(g["subsidiaries_value_after_discount_cr"] - g["subsidiaries_value_gross_cr"]),
                                    "td"), r.P("sourced input", "small")])
    rows.append([r.P("<b>Subsidiaries, after the discount</b>", "tdl"), r.P("", "td"), r.P("", "td"),
                 r.P(f"<b>{fmt_num(g['subsidiaries_value_after_discount_cr'])}</b>", "tdb"),
                 r.P(f"{RS}{v.subsidiaries_value:,.0f} per share", "small")])
    w = CONTENT_W
    t = data_table(r.theme, rows, [w * 0.3, w * 0.1, w * 0.17, w * 0.17, w * 0.26], total_rows=(len(rows) - 1,))
    fac = lambda x: f"{x:.3f}" if x is not None else "n/a"
    note = (f"The bank is valued on Screener's standalone figures. Investment in subsidiaries at cost "
            f"{RS}{g['investment_in_subsidiaries_cost_cr']:,.0f} Cr is removed from net worth in every year and "
            f"their dividends ({RS}{g['subsidiary_dividends_cr']:,.0f} Cr in the last reported year, after tax, "
            f"scaled with average assets) from profit, so the subsidiaries are not counted twice. The bank's own "
            f"price-to-book and P/E history is on a price that includes the subsidiaries "
            f"({fmt_pct(g['share_of_market_value'], 0)} of today's market value): the multiples are scaled by "
            f"{fac(g['pb_multiple_factor'])} (P/B) and {fac(g['pe_multiple_factor'])} (P/E). Listed subsidiaries' "
            "market values are sourced inputs, not fetched. The subsidiaries are added at today's value, not "
            "rolled forward.")
    return [r.ex.make("Sum of the parts (analyst input): the bank alone plus its subsidiaries at value",
                      [t, Spacer(1, 2), r.P(note, "small")],
                      "analyst_inputs.json bank_group (each figure sourced; full references on the Sources page), "
                      "model")]


def _dmy(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d-%b-%Y")


def estimate_changes(r: R) -> list:
    """Final reports: change in estimates since the last report of an earlier date (output/history) and the target
    and rating history over the share price. Lender estimates: net interest income, attributable profit, EPS and
    book value per share for FY1 and FY2."""
    res = r.res
    if not res.is_final:
        return []
    sym = res.fin.symbol
    prev, cur = res.history_previous, res.history_record
    if not prev or cur is None:
        return [Paragraph("Change in estimates", r.st["h2"]),
                r.P(f"No earlier report on record for {sym} (output/history/{sym}.jsonl), so there are no earlier "
                    "estimates to compare; each final report is recorded there for the next one.", "small")]
    two = lambda x: fmt_num(x, 2)
    fmt = {"net_interest_income": fmt_num, "profit_attributable": fmt_num, "eps": two, "bvps": two,
           "target": fmt_num, "rating": lambda x: x or "n/a"}
    unit = {"net_interest_income": f" ({RS} Cr)", "profit_attributable": f" ({RS} Cr)", "eps": f" ({RS})",
            "bvps": f" ({RS})", "target": f" ({RS})", "rating": ""}
    w = HALF_W
    short = lambda iso: date.fromisoformat(iso).strftime("%d %b %y")
    rows = [[r.P("", "thl"), r.P(short(prev["date"]), "th"), r.P(short(cur["date"]), "th"), r.P("Change", "th")]]
    for row in res.estimate_changes:
        k = row["key"]
        ch = row["change"]
        ch_txt = ch if isinstance(ch, str) else (fmt_pct(ch, 1, True) if ch is not None else "n/a")
        bold = k in ("target", "rating")
        f_ = fmt.get(k, fmt_num)
        rows.append([r.P(row["item"] + unit.get(k, ""), "tdl"),
                     r.P(f_(row["old"]) if row["old"] is not None else "n/a", "td"),
                     r.P(f_(row["new"]), "tdb" if bold else "td"), r.P(ch_txt, "tdb" if bold else "td")])
    t = data_table(r.theme, rows, [w * 0.42, w * 0.19, w * 0.19, w * 0.20])
    left = r.ex.make(f"Change in estimates since the report of {_dmy(prev['date'])}", t,
                     f"Model; earlier estimates from output/history/{sym}.jsonl (one record per final report; the "
                     "last report of each date counts)", width=w)
    from ...history import per_date

    pts = [(h["date"], h["target"], h["rating"]) for h in per_date(res.history) if h["date"] < cur["date"]]
    pts.append((cur["date"], cur["target"], cur["rating"]))
    hh = 150
    p = r.charts.target_history("target_history", res.market.price_dates, res.market.price_close, pts, w, hh)
    right = (r.ex.make("Target price and rating history over the share price", r.img(p, w, hh),
                       f"yfinance daily closes ({sym}.NS); targets and ratings from output/history/{sym}.jsonl",
                       width=w) if p else Spacer(1, 1))
    return [Paragraph("Change in estimates", r.st["h2"]), pair(left, right)]


def valuation(r: R, num: int) -> list:
    res = r.res
    v, f = res.valuation, res.fin
    out = section_title(r.theme, "Valuation", num)
    out.append(r.P("A lender is valued on equity: residual income (net worth plus the present value of profit above "
                   "the cost of equity), its own price-to-book history and its own P/E history. Enterprise-value "
                   "methods do not apply, because deposits and borrowings are the raw material of the business, "
                   "not its financing.", "small"))
    out.append(r.ex.make("From methods to the 12-month target", method_table(r),
                         "Model; price-to-book and P/E history from yfinance month-end prices and Screener.in net "
                         f"worth and EPS. Weights for a {'bank' if f.kind == 'bank' else 'NBFC'}: "
                         + " / ".join(f"{v.weights_config[k]:.0%}" for k in LEGS)
                         + " (residual income / price to book / P/E), renormalised over the methods available."))
    out += _sotp_block(r)
    out.append(pair(r.ex.make("Cost of equity and the roll forward", _coe_table(r, HALF_W),
                              "config/market.json, yfinance, model", width=HALF_W),
                    r.ex.make("Residual income: from net worth to value per share", _ri_bridge(r, HALF_W),
                              "Model; Screener.in balance sheet", width=HALF_W)))
    out.append(r.ex.make("Residual income: explicit years (E), fade years (F), then terminal value", _ri_table(r),
                         "Model. Residual income = attributable profit - cost of equity x opening net worth. Fade: "
                         "its growth falls in a straight line from year-5 asset growth to g while the excess "
                         f"return is competed away to {v.ri.share:.0%} of its year-5 level (0% when year-5 "
                         "residual income is negative). Discounted at the cost of equity from the last reported "
                         "year end."))
    band = r.ex.make("Own five-year price to book and P/E: history, band and value", _band_table(r, HALF_W),
                     "yfinance month-end traded prices, Screener.in. Base = current + "
                     f"{v.pb_band.reversion if v.pb_band else 0.5:.0%} of the gap to the median; bear / bull = 1 "
                     "standard deviation, never inside the current multiple. * = left out of the median (above "
                     "2x)." + (" Scaled to the bank alone (sum of the parts)." if res.group is not None else ""),
                     width=HALF_W)
    # the price-to-book band is drawn once (normally in the story in charts)
    chart = None if r.ex.number("pb_band") else chart_exhibit(r, "pb_band", HALF_W, 170, "val_pb")
    check = _peer_check(r, HALF_W)
    out.append(pair(band, flat(chart, check) or Spacer(1, 1)))
    if v.sensitivity_grid:
        ke_l = [f"{k:.1%}" for k in v.sensitivity_ke]
        g_l = [f"{g:.1%}" for g in v.sensitivity_g]
        left = r.ex.make(f"Residual income value today ({RS}/share): cost of equity vs terminal growth",
                         _grid(r, ke_l, g_l, v.sensitivity_grid, HALF_W, "Ke \\ g"), "Model", width=HALF_W)
        rt = r.ex.make(f"12-month target ({RS}/share) on the same grid",
                       _grid(r, ke_l, g_l, v.target_grid, HALF_W, "Ke \\ g"),
                       "Model. Only the residual-income leg moves; the multiples are unchanged.", width=HALF_W)
        out.append(pair(left, rt))
    rows = football_rows(res)
    p = r.charts.football("football", rows, f.price, v.target_price, CONTENT_W, 40 + 24 * len(rows))
    if p:
        out.append(r.ex.make(f"Valuation football field ({RS} per share)", r.img(p, CONTENT_W, 40 + 24 * len(rows))))
    out += scenarios(r)
    out += lender_monte_carlo_block(r)
    out += lender_consensus_block(r)
    out += estimate_changes(r)
    out += flags_block(r)
    return out
