"""Valuation: method summary -> target, cost of capital, 3-stage DCF, sensitivities, football field, scenarios, flags."""
from __future__ import annotations

from datetime import date

from reportlab.platypus import Paragraph, Spacer

from ..common import R, pair
from ..layout import section_title
from ..styles import CONTENT_W, HALF_W, RS, data_table, fmt_num, fmt_pct, fmt_rs, fmt_x, fmt_signed
from ...checks import CATEGORY_TITLES, COMPANY, company_flags, flag_title, model_flags
from ...model_engine import forecast_revenue_cagr
from ...valuation import METHOD_LABELS


def method_table(r: R, width: float = CONTENT_W):
    v = r.res.valuation
    rows = [[r.P("Method", "thl"), r.P("Basis", "thl"), r.P(f"Value ({RS})", "th"), r.P("Weight", "th"),
             r.P(f"Contribution ({RS})", "th")]]
    basis = {"dcf": f"WACC {v.wacc:.1%}, g {v.terminal_growth:.1%}, RONIC {v.ronic:.0%}; rolled forward at Ke - yield",
             "pe": (f"{v.pe_base:.1f}x = current {v.pe_current:.1f}x + {v.pe_band.reversion:.0%} of the gap to the "
                    f"{v.pe_median:.1f}x median; NTM EPS {RS}{v.ntm_eps:,.1f}"
                    if v.pe_current is not None and v.pe_median is not None else
                    f"{v.pe_base:.1f}x on NTM EPS {RS}{v.ntm_eps:,.1f}") if v.pe_base else "n/a",
             "ev_ebitda": (f"{v.peer_ev_ebitda:.1f}x trimmed peer median ({v.peer_count} peers) on NTM EBITDA "
                           f"{RS}{v.ntm_ebitda:,.0f} Cr" + ("; weight 0 (multi-segment, no SOTP)"
                                                            if v.ev_weight_zeroed else ""))
             if v.peer_ev_ebitda else "no peer data"}
    if v.target_method == "sotp":
        for s in v.sotp:
            if v.sotp_linked:
                basis_s = (f"{s['multiple']:.1f}x NTM EBITDA {RS}{s['ntm_ebitda_cr']:,.0f} Cr; stake {s['stake']:.0%}")
                val_s = f"{s['attributable_ev_cr']:,.0f} Cr"
            else:
                basis_s, val_s = s.get("method", ""), f"{s['ev_cr']:,.0f} Cr"
            rows.append([r.P(f"SOTP: {s['segment']}", "tdl"), r.P(basis_s, "tdl"), r.P(val_s, "td"), r.P("", "td"),
                         r.P("", "td")])
        rows.append([r.P("<b>Sum of the parts (analyst input)</b>", "tdl"),
                     r.P("attributable EV ((1 - stake) x EV to minorities) + net cash" if v.sotp_linked
                         else "EV + net cash - minority", "tdl"),
                     r.P(fmt_rs(v.sotp_value), "tdb"), r.P("100%", "tdb"), r.P(fmt_rs(v.sotp_value), "tdb")])
    else:
        for m in ("dcf", "pe", "ev_ebitda"):
            val = v.method_values.get(m)
            w = v.weights.get(m, 0.0)
            rows.append([r.P(METHOD_LABELS[m], "tdl"), r.P(basis[m], "tdl"), r.P(fmt_rs(val), "td"),
                         r.P(fmt_pct(w, 0) if val is not None else "-", "td"),
                         r.P(fmt_rs(val * w) if val is not None else "-", "td")])
    rows.append([r.P("<b>12-month target price</b>", "tdl"), r.P("", "tdl"), r.P(f"<b>{fmt_rs(v.target_price)}</b>", "tdb"),
                 r.P("", "td"), r.P(f"<b>{fmt_rs(v.target_price)}</b>", "tdb")])
    rows.append([r.P("Expected total return / rating", "tdl"),
                 r.P(f"upside {fmt_pct(v.upside, 1, True)} + dividend yield {fmt_pct(v.dividend_yield)}", "tdl"),
                 r.P(fmt_pct(v.expected_total_return, 1, True), "tdb"), r.P("", "td"), r.P(f"<b>{v.rating}</b>", "tdb")])
    w = width
    return data_table(r.theme, rows, [w * 0.27, w * 0.39, w * 0.11, w * 0.09, w * 0.14], total_rows=(len(rows) - 2,))


def _wacc_table(r: R, width: float):
    v, cfg = r.res.valuation, r.res.cfg
    rows = [[r.P("Cost of capital", "thl"), r.P("Value", "th"), r.P("Source / basis", "thl")],
            [r.P("Risk-free rate", "tdl"), r.P(fmt_pct(v.rf, 2), "td"), r.P(cfg.get("risk_free_source", ""), "small")],
            [r.P("Equity risk premium", "tdl"), r.P(fmt_pct(v.erp, 2), "td"), r.P(cfg.get("equity_risk_premium_source", ""), "small")],
            [r.P("Beta", "tdl"), r.P(f"{v.beta:.2f}", "td"), r.P(v.beta_source, "small")],
            [r.P("Cost of equity", "tdl"), r.P(fmt_pct(v.ke, 1), "td"), r.P("CAPM", "small")],
            [r.P("Post-tax cost of debt", "tdl"), r.P(fmt_pct(v.kd_post, 2), "td"), r.P("Historical interest / borrowings x (1 - t)", "small")],
            [r.P("Weights E / D", "tdl"), r.P(f"{v.weight_equity:.0%} / {v.weight_debt:.0%}", "td"), r.P("Market cap; book borrowings", "small")],
            [r.P("<b>WACC</b>", "tdl"), r.P(f"<b>{fmt_pct(v.wacc, 1)}</b>", "tdb"), r.P("", "small")],
            [r.P("Terminal growth", "tdl"), r.P(fmt_pct(v.terminal_growth, 2), "td"), r.P(cfg.get("terminal_growth_source", ""), "small")],
            [r.P("Current ROIC / terminal RONIC", "tdl"), r.P(f"{v.roic:.0%} / {v.ronic:.0%}", "td"), r.P(v.ronic_source, "small")]]
    return data_table(r.theme, rows, [width * 0.33, width * 0.16, width * 0.51], total_rows=(7,))


def _dcf_table(r: R):
    v, fc = r.res.valuation, r.res.forecast
    F = fc.lines
    n_e = len(fc.years)
    heads = fc.year_labels + [f"FY{y % 100:02d}F" for y in v.years[n_e:]]
    rev = list(F["sales"]) + v.revenue_fade
    nopat = list(F["nopat"]) + v.nopat_fade
    rows = [[r.P(f"{RS} Cr", "thl")] + [r.P(h, "th") for h in heads]]
    spec = [("Revenue", rev, fmt_num), ("NOPAT", nopat, fmt_num), ("Net reinvestment", v.reinvestment, fmt_num),
            ("Reinvestment rate", v.reinvestment_rate, fmt_pct),
            ("FCFF", v.fcff, fmt_num),
            ("Share of year after the balance sheet", v.year_fraction or [1.0] * len(v.fcff), lambda x: f"{x:.2f}"),
            ("Discount factor", v.discount_factors, lambda x: f"{x:.3f}"),
            ("PV of FCFF", v.pv_fcff, fmt_num)]
    for lab, vals, fmt in spec:
        rows.append([r.P(lab, "tdl")] + [r.P(fmt(x), "tdb" if lab == "FCFF" else "td") for x in vals])
    lw = CONTENT_W * 0.15
    cw = (CONTENT_W - lw) / len(heads)
    return data_table(r.theme, rows, [lw] + [cw] * len(heads), estimate_cols=range(n_e + 1, len(heads) + 1),
                      total_rows=(5,))


def _bridge(r: R, width: float):
    v = r.res.valuation
    rows = [[r.P("Equity bridge", "thl"), r.P(f"{RS} Cr", "th")],
            [r.P("PV of FCFF, explicit years", "tdl"), r.P(fmt_num(v.sum_pv_explicit), "td")],
            [r.P("PV of FCFF, fade years", "tdl"), r.P(fmt_num(v.sum_pv_fade), "td")],
            [r.P("PV of terminal value", "tdl"), r.P(fmt_num(v.pv_terminal_value), "td")],
            [r.P("<b>Enterprise value</b>", "tdl"), r.P(f"<b>{fmt_num(v.enterprise_value)}</b>", "tdb")],
            [r.P("  terminal value share of EV", "tdl"), r.P(fmt_pct(v.tv_share, 0), "td")],
            [r.P("  implied terminal multiple of NOPAT", "tdl"), r.P(fmt_x(v.tv_nopat_multiple), "td")],
            [r.P(f"+ cash + investments ({v.bridge_date or 'latest balance sheet'})", "tdl"),
             r.P(fmt_num(v.cash + v.investments), "td")],
            [r.P("- borrowings - minority interest", "tdl"), r.P(fmt_num(-(v.borrowings + v.minority_interest)), "td")],
            [r.P("<b>Equity value</b> (at the balance-sheet date)", "tdl"),
             r.P(f"<b>{fmt_num(v.equity_value)}</b>", "tdb")],
            [r.P(f"  rolled {v.bridge_gap_years * 365:.0f} days to the valuation date at Ke - dividend yield (x)", "tdl"),
             r.P(f"{v.bridge_roll:.4f}", "td")],
            [r.P(f"DCF per share today ({RS})", "tdl"), r.P(f"{v.dcf_value:,.2f}", "td")],
            [r.P(f"<b>DCF per share in 12 months ({RS})</b>", "tdl"), r.P(f"<b>{v.dcf_value_12m:,.2f}</b>", "tdb")]]
    return data_table(r.theme, rows, [width * 0.7, width * 0.3], total_rows=(4, 9, 12))


def _grid(r: R, rows_lab, cols_lab, grid, width, corner, center=(2, 2)):
    rows = [[r.P(corner, "thl")] + [r.P(h, "th") for h in cols_lab]]
    for lab, row in zip(rows_lab, grid):
        rows.append([r.P(lab, "tdlb")] + [r.P(fmt_num(x) if x is not None else "n/a", "td") for x in row])
    t = data_table(r.theme, rows, [width * 0.2] + [width * 0.16] * len(cols_lab))
    from reportlab.platypus import TableStyle
    from ..styles import c
    t.setStyle(TableStyle([("BACKGROUND", (center[1] + 1, center[0] + 1), (center[1] + 1, center[0] + 1), c(r.theme.light))]))
    return t


def valuation(r: R, num: int) -> list:
    res = r.res
    v, f = res.valuation, res.fin
    out = section_title(r.theme, "Valuation", num)
    out.append(r.ex.make("From methods to the 12-month target", method_table(r),
                         "Model; P/E history from yfinance month-end prices and Screener.in EPS; peers from Screener.in"))
    out.append(pair(r.ex.make("Cost of capital and long-run returns", _wacc_table(r, HALF_W), "config/market.json, yfinance, model"),
                    r.ex.make("Enterprise value to equity value", _bridge(r, HALF_W), "Model; Screener.in balance sheet")))
    out.append(r.ex.make("Three-stage DCF: explicit years (E), fade years (F), then terminal value", _dcf_table(r),
                         "Model. Net reinvestment = capex + new leases - D&A + change in NWC; reinvestment rate = net "
                         "reinvestment / NOPAT. Fade: growth falls linearly to g and the reinvestment rate moves from "
                         "the final explicit year's rate to g / RONIC."))
    g1 = _grid(r, [f"{w:.1%}" for w in v.sensitivity_wacc], [f"{g:.1%}" for g in v.sensitivity_g], v.sensitivity_grid,
               HALF_W, "WACC \\ g")
    left = r.ex.make(f"DCF value today ({RS}/share): WACC vs terminal growth", g1, "Model")
    if v.sens_gm_grid:
        d = res.drivers
        g2 = _grid(r, [f"{d.value('sales_growth') + s:.1%}" for s in v.sens_growth],
                   [f"{d.value('ebitda_margin') + s:.1%}" for s in v.sens_margin], v.sens_gm_grid, HALF_W, "Growth \\ margin")
        right = r.ex.make(f"DCF value today ({RS}/share): revenue growth vs EBITDA margin", g2,
                          "Model. Long-run anchors shown; each step shifts the whole path (FY1 only on its unreported "
                          "part).")
    else:
        right = Spacer(1, 1)
    out.append(pair(left, right))
    if v.target_grid_sotp:  # the target is a sum of the parts: its own sensitivity, not WACC x g
        from ...valuation import SOTP_EBITDA_STEPS, SOTP_MULT_STEPS

        g3 = _grid(r, [fmt_pct(s, 0, True) for s in SOTP_MULT_STEPS], [fmt_pct(s, 0, True) for s in SOTP_EBITDA_STEPS],
                   v.target_grid_sotp, HALF_W, "Multiple \\ EBITDA")
        out.append(pair(r.ex.make(f"Sum-of-the-parts target ({RS}/share): segment multiples vs NTM EBITDA", g3,
                                  "Model; every segment multiple (rows) and NTM segment EBITDA (columns) moved "
                                  "together by the step shown", width=HALF_W), Spacer(1, 1)))
    rows = football_rows(res)
    p = r.charts.football("football", rows, f.price, v.target_price, CONTENT_W, 40 + 24 * len(rows))
    if p:
        out.append(r.ex.make(f"Valuation football field ({RS} per share)", r.img(p, CONTENT_W, 40 + 24 * len(rows))))
    out += scenarios(r)
    from .valuation_depth import consensus_block, ddm_block, monte_carlo_block

    out += monte_carlo_block(r)  # only when the simulation ran (stored result; not part of the target)
    out += consensus_block(r)  # only when there is a consensus (comparison only)
    out += ddm_block(r)  # dividend discount cross-check (not part of the target)
    out += estimate_changes(r)
    out += flags_block(r)
    return out


def _dmy(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d-%b-%Y")


def estimate_changes(r: R) -> list:
    """Final reports: change in estimates since the last report of an earlier date (output/history) and the target
    and rating history over the share price."""
    res = r.res
    if not res.is_final:
        return []
    sym = res.fin.symbol
    prev, cur = res.history_previous, res.history_record
    if not prev or cur is None:
        return [Paragraph("Change in estimates", r.st["h2"]),
                r.P(f"No earlier report on record for {sym} (output/history/{sym}.jsonl), so there are no earlier "
                    "estimates to compare; each final report is recorded there for the next one.", "small")]
    fmt = {"revenue_cr": lambda x: fmt_num(x), "ebitda_cr": lambda x: fmt_num(x), "eps": lambda x: fmt_num(x, 2),
           "target": lambda x: fmt_num(x), "rating": lambda x: x or "n/a"}
    unit = {"revenue_cr": f" ({RS} Cr)", "ebitda_cr": f" ({RS} Cr)", "eps": f" ({RS})", "target": f" ({RS})",
            "rating": ""}
    w = HALF_W
    short = lambda iso: date.fromisoformat(iso).strftime("%d %b %y")
    rows = [[r.P("", "thl"), r.P(short(prev["date"]), "th"), r.P(short(cur["date"]), "th"), r.P("Change", "th")]]
    for row in res.estimate_changes:
        k = row["key"]
        lab = row["item"] + unit[k]
        ch = row["change"]
        ch_txt = ch if isinstance(ch, str) else (fmt_pct(ch, 1, True) if ch is not None else "n/a")
        bold = k in ("target", "rating")
        rows.append([r.P(lab, "tdl"), r.P(fmt[k](row["old"]) if row["old"] is not None else "n/a", "td"),
                     r.P(fmt[k](row["new"]), "tdb" if bold else "td"), r.P(ch_txt, "tdb" if bold else "td")])
    t = data_table(r.theme, rows, [w * 0.37, w * 0.20, w * 0.20, w * 0.23])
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


def football_rows(res) -> list:
    """(label, low, high) per bar; the 52-week range is the market snapshot's, as on page 1 and the technical page."""
    f, v = res.fin, res.valuation
    rows = []
    snap = getattr(res, "snapshot", None)
    lo52, hi52 = (snap.low_52, snap.high_52) if snap else (f.low_52, f.high_52)
    if lo52 and hi52:
        rows.append(("52-week range", lo52, hi52))
    grid = [x for row in v.sensitivity_grid for x in row if x is not None]
    if grid:
        k = 1 + v.ke - v.dividend_yield
        rows.append(("DCF, 12m (WACC, g +/-1pp)", min(grid) * k, max(grid) * k))
    if v.pe_low is not None:
        rows.append((f"P/E {v.pe_band.bear:.0f}x-{v.pe_band.bull:.0f}x NTM EPS (bear-bull)", v.pe_low, v.pe_high))
    pm = v.peer_multiple
    if v.ev_ebitda_value is not None and pm is not None and pm.q1 is not None:
        lo_m, hi_m = pm.q1, pm.q3  # trimmed 25th-75th percentile, the bear and bull multiples
        to_ps = lambda m: (m * v.ntm_ebitda + v.cash + v.investments - v.borrowings - v.minority_interest) / v.shares_cr
        rows.append((f"Peer EV/EBITDA {lo_m:.0f}x-{hi_m:.0f}x (25th-75th pct.)", to_ps(lo_m), to_ps(hi_m)))
    if v.scenarios:
        rows.append(("Bear - bull scenarios", v.scenarios["bear"].target, v.scenarios["bull"].target))
    return rows


def scenarios(r: R) -> list:
    v, res = r.res.valuation, r.res
    if not v.scenarios:
        return []
    order = ("bear", "base", "bull")
    sc = v.scenarios
    rows = [[r.P("", "thl")] + [r.P(s.title(), "th") for s in order]]
    spec = [("Revenue growth, long run (driver)", lambda s: fmt_pct(s.sales_growth)),
            ("EBITDA margin, long run (driver)", lambda s: fmt_pct(s.ebitda_margin)),
            ("Capex % of revenue, forecast average", lambda s: fmt_pct(s.capex_pct)),
            ("Terminal RONIC", lambda s: fmt_pct(s.ronic, 0)),
            ("WACC", lambda s: fmt_pct(s.wacc)),
            ("Terminal growth", lambda s: fmt_pct(s.terminal_growth)),
            (f"Revenue {res.forecast.year_labels[-1]} ({RS} Cr)", lambda s: fmt_num(s.revenue_final)),
            (f"DCF value, 12m ({RS})", lambda s: fmt_rs(s.dcf_value_12m)), (f"P/E value ({RS})", lambda s: fmt_rs(s.pe_value)),
            (f"EV/EBITDA value ({RS})", lambda s: fmt_rs(s.ev_ebitda_value)),
            (f"Scenario value ({RS})", lambda s: fmt_rs(s.target)),
            ("Expected total return", lambda s: fmt_pct(s.expected_total_return, 1, True)),
            ("Probability", lambda s: fmt_pct(s.probability, 0))]
    for lab, fn in spec:
        bold = lab.startswith("Scenario value")
        rows.append([r.P(lab, "tdl")] + [r.P(fn(sc[s]), "tdb" if bold else "td") for s in order])
    t = data_table(r.theme, rows, [CONTENT_W * 0.34] + [CONTENT_W * 0.22] * 3,
                   total_rows=(1 + [lab for lab, _ in spec].index(f"Scenario value ({RS})"),))
    pw = v.prob_weighted_value
    note = (f"Probability-weighted value {RS}{pw:,.0f}; the target is the base case"
            + (" (sum of the parts)" if v.target_method == "sotp" else "") + ". ")
    if v.sotp_linked:
        ms = [(x["multiple_bear"], x["multiple_base"], x["multiple_bull"]) for x in v.sotp if "multiple_base" in x]
        lo, hi = (min(a / b for a, b, _ in ms) - 1, max(c_ / b for _, b, c_ in ms) - 1) if ms else (0.0, 0.0)
        note += (f"Sum of the parts in the bear / bull case: NTM segment EBITDA of the scenario at segment multiples "
                 f"{fmt_pct(lo, 0, True)} to {fmt_pct(hi, 0, True)} from the base multiples. ")
    if v.reverse_dcf_growth is not None:
        note += (f"Reverse DCF: the current price implies {v.reverse_dcf_growth:.1%} revenue growth a year for five years "
                 f"(base case {forecast_revenue_cagr(res.fin, res.forecast):.1%} a year), all else unchanged.")
    else:
        note += "Reverse DCF: no five-year growth rate between -30% and +80% reaches the current price."
    return [r.ex.make("Bull / base / bear (each through forecast, DCF and multiples)", [t, Spacer(1, 2), r.P(note, "small")],
                      "Model; scenario offsets in config/market.json")]


def flags_block(r: R) -> list:
    res = r.res
    if not res.flags:
        return []
    st = r.st
    nar = res.narrative
    out = []
    # the model family first, then the company family in its own block (earnings quality and governance)
    for heading, family in (("Model credibility checks", model_flags(res.flags)),
                            (CATEGORY_TITLES[COMPANY], company_flags(res.flags))):
        shown = [fl for fl in family if fl.severity != "low"]
        if not family:
            continue
        out.append(Paragraph(heading, st["h2"]))
        for fl in shown:
            resp = nar.flag_responses.get(fl.code) if nar else None
            txt = f"<b>[{fl.severity.upper()}] {flag_title(fl.code)}.</b> {fl.message}"
            if resp:
                txt += f" <b>Analyst response:</b> {r.N(resp)}"
            elif fl.severity == "high":
                txt += " <i>Awaiting analyst response.</i>"
            out.append(Paragraph(txt, st["bul"], bulletText="•"))
    return out
