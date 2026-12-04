"""Forecasts of a lender against its record, the driver paths, the sourced bank build and the analyst inputs."""
from __future__ import annotations

import statistics

from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, Spacer

from ...analyst_inputs import short_source_text
from ..common import R
from ..layout import section_title
from ..styles import CONTENT_W, RS, data_table, fmt_num, fmt_pct
from .bank_common import RATIO_KEYS, lender_metrics, window
from .bank_financials import year_table

RATIO_LABELS = {"asset_growth": "Growth in total assets", "nii_ratio": "Net interest income / average assets",
                "other_income_ratio": "Other income / average assets",
                "expense_ratio": "Expenses incl. provisions / average assets", "roa": "Return on assets",
                "roe": "Return on equity"}


def _vs_history(r: R, m: dict):
    """Each ratio: anchor-window median, 3-year average and last year of the record against the forecast years."""
    res = r.res
    n = m["n_actual"]
    fc = res.forecast
    an = res.drivers.bank_anchors
    span = len(an.years) if an is not None else 10
    med_head = f"{span}-yr median"
    heads = [med_head, "3-yr average", m["labels"][n - 1]] + list(fc.year_labels) + ["Forecast average"]
    rows = [[r.P("", "thl")] + [r.P(h, "th") for h in heads]]
    for key in RATIO_KEYS + ("roa", "roe"):
        d = 1 if key in ("asset_growth", "roe") else 2
        hist = [x for x in m[key][:n] if x is not None]
        fcv = m[key][n:]
        vals = [statistics.median(hist[-span:]), sum(hist[-3:]) / len(hist[-3:]), hist[-1]] + fcv + [sum(fcv) / len(fcv)]
        rows.append([r.P(RATIO_LABELS[key], "tdl")] + [r.P(fmt_pct(x, d), "td") for x in vals])
    w = CONTENT_W
    lw = w * 0.28
    cw = (w - lw) / len(heads)
    return data_table(r.theme, rows, [lw] + [cw] * len(heads), estimate_cols=range(4, len(heads) + 1))


def _drivers_table(r: R):
    res = r.res
    drv, fc = res.drivers, res.forecast
    nf = len(fc.years)
    rows = [[r.P("Driver", "thl"), r.P("History", "th"), r.P("Base", "th"), r.P("Bull", "th"), r.P("Bear", "th")]
            + [r.P(y, "th") for y in fc.year_labels]]
    notes = []
    note_style = ParagraphStyle("small_bul", parent=r.st["small"], leftIndent=8, bulletIndent=0, spaceAfter=1)
    for d in drv:
        f = {"pct": (lambda v: fmt_pct(v, 2)), "x": (lambda v: f"{v:.2f}x")}.get(d.unit, lambda v: f"{v:.2f}")
        flat = d.key == "excess_return_share"
        per_year = [d.base if flat else drv.value(d.key, "base", t) for t in range(nf)]
        ovs = drv.overrides.get(d.key, {})
        basis = d.basis + (" (clamped)" if d.clamped else "")
        if d.key in drv.paths and not ovs:
            basis += f"; {drv.paths[d.key].basis}, then a straight line to the anchor"
        rows.append([r.P(d.label + (" *" if ovs else ""), "tdl"),
                     r.P(f(d.historical) if d.historical is not None else "n/a", "td"),
                     r.P(f(d.base), "td"), r.P(f(d.bull), "td"), r.P(f(d.bear), "td")]
                    + [r.P(f(v), "tdb" if t in ovs else "td") for t, v in enumerate(per_year)])
        notes.append(Paragraph(f"<b>{d.label}.</b> {basis}.", note_style, bulletText="-"))
    w = CONTENT_W
    lw = w * 0.31
    cw = (w - lw) / (4 + nf)
    return [data_table(r.theme, rows, [lw] + [cw] * (4 + nf), estimate_cols=range(5, 5 + nf)), Spacer(1, 3),
            r.P("Basis of each driver:", "small")] + notes


def _build_block(r: R) -> list:
    """The sourced bank build: KPI history and forecast, the lines it adds and the base-year reconciliation."""
    res = r.res
    b, fc = res.build, res.forecast
    F = fc.lines
    hist_years = list(b.advances_history)
    heads = hist_years + list(fc.year_labels)
    nh = len(hist_years)
    p2 = lambda x: fmt_pct(x, 2)
    adv_h = [b.advances_history[y] for y in hist_years]
    growth_h = [None] + [y1 / y0 - 1 if y0 else None for y0, y1 in zip(adv_h, adv_h[1:])]
    blank = [None] * nh
    spec = [(f"Advances, year end ({RS} Cr)", adv_h + list(F["advances"]), fmt_num, True),
            ("  loan growth", growth_h + list(b.loan_growth), lambda x: fmt_pct(x, 1, True), False),
            ("Net interest margin (sourced)", [b.nim_history[y] for y in hist_years] + list(b.nim), p2, False),
            ("Cost to income", [b.cost_to_income_history[y] for y in hist_years] + list(b.cost_to_income), fmt_pct,
             False),
            ("Credit cost (provisions / average advances)",
             [b.credit_cost_history[y] for y in hist_years] + list(b.credit_cost), p2, False),
            (f"Operating income: NII + other income ({RS} Cr)", blank + list(F["operating_income"]), fmt_num, False),
            (f"Operating costs ({RS} Cr)", blank + list(F["opex"]), fmt_num, False),
            (f"Pre-provision operating profit ({RS} Cr)", blank + list(F["ppop"]), fmt_num, True),
            (f"Provisions ({RS} Cr)", blank + list(F["provisions"]), fmt_num, False)]
    rows = [[r.P("", "thl")] + [r.P(h, "th") for h in heads]]
    tot = []
    for k, (lab, vals, fmt, bold) in enumerate(spec, 1):
        if bold:
            tot.append(k)
        rows.append([r.P(f"<b>{lab}</b>" if bold else lab, "tdl")] +
                    [r.P(fmt(x) if x is not None else "", "tdb" if bold else "td") for x in vals])
    lw = CONTENT_W * 0.3
    t = data_table(r.theme, rows, [lw] + [(CONTENT_W - lw) / len(heads)] * len(heads),
                   estimate_cols=range(nh + 1, len(heads) + 1), total_rows=tot)
    rc = b.reconciliation
    note = (f"Base year {rc['base_year']}: advances are {b.advances_share:.0%} of total assets (held in the forecast). "
            f"Sourced margin x average total assets = {RS}{rc['nim_x_average_assets_cr']:,.0f} Cr against "
            f"{RS}{rc['net_interest_income_reported_cr']:,.0f} Cr reported net interest income (calibration "
            f"{rc['nim_calibration']:.2f}, allowed {rc['nim_calibration_band'][0]:.2f}-"
            f"{rc['nim_calibration_band'][1]:.2f}; the margin is quoted on interest-earning assets). Pre-provision "
            f"profit from the build {RS}{rc['ppop_build_cr']:,.0f} Cr against {RS}{rc['ppop_reported_basis_cr']:,.0f} "
            f"Cr on the reported basis: gap {fmt_pct(rc['ppop_gap'], 1, True)} (limit {rc['ppop_tolerance']:.0%}).")
    if b.rationale:
        note += f" Rationale: {b.rationale}"
    parts = [t, Spacer(1, 2), r.P(note, "small")]
    info = [(v["label"], v["history"]) for v in b.info.values()]
    if info:
        years = sorted({y for _, h in info for y in h})
        rows = [[r.P("Information only (changes no number)", "thl")] + [r.P(y, "th") for y in years]]
        for lab, h in info:
            rows.append([r.P(lab, "tdl")] + [r.P(fmt_pct(h[y], 1) if y in h else "n/a", "td") for y in years])
        lw2 = CONTENT_W * 0.4
        parts += [Spacer(1, 4), data_table(r.theme, rows, [lw2] + [(CONTENT_W - lw2) / len(years)] * len(years))]
    srcs = "; ".join(dict.fromkeys(short_source_text(s) for s in b.sources.values()))
    return [r.ex.make("Bank build (analyst input): sourced KPIs replace the automatic core drivers", parts,
                      f"analyst_inputs.json bank_build ({srcs}); full references on the Sources page. Model lines "
                      "from the forecast.")]


def analyst_input_tables(r: R) -> list:
    """Inputs that change the model, then the guidance record and the promoter pledge (no effect on the model)."""
    ai = r.res.analyst
    ents = ai.entries() if ai is not None else []
    w = CONTENT_W
    out = []
    short = lambda e: e.get("source_short") or short_source_text(e.get("source") or "")

    def val(x):
        if isinstance(x, float):
            return fmt_pct(x) if abs(x) < 5 else f"{x:,.0f}"
        return str(x)

    changing = [e for e in ents if e.get("changes_model")]
    if changing:
        rows = [[r.P("Analyst input", "thl"), r.P("Value", "th"), r.P("Unit", "thl"), r.P("Note", "thl"),
                 r.P("Source", "thl")]]
        for e in changing:
            rows.append([r.P(e["item"], "tdl"), r.P(val(e["value"]), "td"), r.P(str(e.get("unit", "")), "small"),
                         r.P(str(e.get("rationale", "")), "small"), r.P(short(e), "small")])
        out.append(r.ex.make("Analyst inputs that change the model",
                             data_table(r.theme, rows, [w * 0.3, w * 0.14, w * 0.14, w * 0.22, w * 0.2]),
                             "analyst_inputs.json; full references on the Sources page."))
    recs = [e for e in ents if e.get("kind") in ("guidance", "pledge")]
    if recs:
        rows = [[r.P("Record (not a model input)", "thl"), r.P("Value", "th"), r.P("Unit", "thl"), r.P("Note", "thl"),
                 r.P("Source", "thl")]]
        for e in recs:
            v = e["value"]
            rows.append([r.P(e["item"], "tdl"), r.P(fmt_pct(v) if isinstance(v, float) else str(v), "td"),
                         r.P(str(e.get("unit", "")), "small"), r.P(str(e.get("rationale", "")), "small"),
                         r.P(short(e), "small")])
        out.append(r.ex.make("Management guidance and promoter pledge on record (no effect on the model)",
                             data_table(r.theme, rows, [w * 0.26, w * 0.14, w * 0.12, w * 0.28, w * 0.2]),
                             "analyst_inputs.json; full references on the Sources page. For a lender only net "
                             "profit and the tax rate are scored against reported figures."))
    return out


def forecasts(r: R, num: int) -> list:
    res = r.res
    m = lender_metrics(res)
    idx = window(m)
    fc = res.forecast
    out = section_title(r.theme, "Forecasts vs history and the driver paths", num)
    basis = ("a sourced bank build (loan growth, net interest margin, cost to income, credit cost)"
             if res.build is not None else
             "the automatic core (growth in total assets, net interest income, other income and one combined "
             "expense ratio, each as a share of average total assets)")
    out.append(Paragraph(
        f"The forecast runs on {basis}. {fc.year_labels[0]} is anchored on the reported quarters and the latest "
        f"half-year balance sheet where Screener has them; each ratio then moves in a straight line to its "
        f"long-run anchor in {fc.year_labels[-1]}. Net worth grows with retained profit; funding balances the "
        "balance sheet.", r.st["body"]))
    if res.build is None:
        out.append(r.P("Without a bank build, operating costs and provisions are one ratio. Good years for "
                       "operating costs can hide bad years for provisions, so the bear case understates a credit "
                       "shock.", "small"))
    an = res.drivers.bank_anchors
    win_note = (f"{len(an.years)}-year median ({an.years[0]}-{an.years[-1]})" if an is not None
                else "10-year median")
    out.append(r.ex.make("Forecast against the record: driver ratios, return on assets and return on equity",
                         _vs_history(r, m), f"Screener.in ({win_note} and 3-year average of the yearly "
                                            "ratios), model estimates"))
    pg = lambda x: fmt_pct(x, 1, True)
    spec = [("Total assets", "total_assets", fmt_num, False), ("  growth", "asset_growth", pg, False),
            ("Net interest income", "nii", fmt_num, True), ("  growth", "nii_growth", pg, False),
            ("Other income", "other_income", fmt_num, False),
            ("Expenses incl. provisions", "operating_cost", fmt_num, False),
            ("Profit before tax", "pbt", fmt_num, False),
            ("Attributable profit", "profit_attributable", fmt_num, True),
            (f"EPS ({RS})", "eps", lambda x: fmt_num(x, 2), False), ("  growth", "eps_growth", pg, False),
            (f"Book value per share ({RS})", "bvps", lambda x: fmt_num(x, 1), False),
            ("Return on equity", "roe", fmt_pct, False)]
    out.append(r.ex.make(f"Summary forecast ({RS} Cr)", year_table(r, m, idx, spec, 0.28, f"{RS} Cr"),
                         "Screener.in, model estimates (base case)"))
    out.append(r.ex.make("Forecast drivers (base case per year; * and bold = analyst input)", _drivers_table(r),
                         "Screener.in history, config/market.json (bank.anchors, bank.scenarios), "
                         "analyst_inputs.json. Base / bull / bear are the long-run values of each driver."))
    if res.build is not None:
        out += _build_block(r)
    out += analyst_input_tables(r)
    return out
