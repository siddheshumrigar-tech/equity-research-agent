"""Assumptions, analyst inputs, data notes, sources and disclosures."""
from __future__ import annotations

import re
from typing import List
from urllib.parse import urlparse
from xml.sax.saxutils import escape

from reportlab.platypus import Paragraph, Spacer

from ..common import R
from ..layout import section_title
from ..styles import CONTENT_W, data_table, fmt_pct
from ...drivers import DRIVER_ORDER


def assumptions(r: R, num: int) -> list:
    res = r.res
    drv, fc = res.drivers, res.forecast
    out = section_title(r.theme, "Forecast assumptions", num)
    nf = len(fc.years)
    rows = [[r.P("Driver", "thl"), r.P("History", "th"), r.P("Base", "th"), r.P("Bull", "th"), r.P("Bear", "th")]
            + [r.P(y, "th") for y in fc.year_labels] + [r.P("Basis", "thl")]]
    for key in DRIVER_ORDER:
        d = drv.items[key]
        f = {"pct": (lambda v: fmt_pct(v)), "x": (lambda v: f"{v:.2f}x")}.get(d.unit, lambda v: f"{v:.0f}")
        per_year = [drv.value(key, "base", t) if key != "ronic_share" else d.base for t in range(nf)]
        ovs = drv.overrides.get(key, {})
        lab = d.label + (" *" if ovs else "")
        basis = d.basis + (" (clamped)" if d.clamped else "")
        if key in drv.paths:
            basis += f"; {drv.paths[key].basis}, then a straight line to the anchor"
        rows.append([r.P(lab, "tdl"), r.P(f(d.historical) if d.historical is not None else "n/a", "td"),
                     r.P(f(d.base), "td"), r.P(f(d.bull), "td"), r.P(f(d.bear), "td")]
                    + [r.P(f(v) + ("*" if t in ovs else ""), "tdb" if t in ovs else "td")
                       for t, v in enumerate(per_year)]
                    + [r.P(basis, "small")])
    w = CONTENT_W
    widths = [w * 0.2, w * 0.065, w * 0.06, w * 0.06, w * 0.06] + [w * 0.06] * nf
    widths.append(w - sum(widths))
    out.append(r.ex.make("Forecast drivers (base case per year; * = analyst input)", data_table(r.theme, rows, widths),
                         "Screener.in history (3-year figures), config/market.json (scenario offsets, long-run "
                         "anchors), analyst_inputs.json. Base / bull / bear of revenue growth and EBITDA margin are "
                         "the long-run anchors."))
    ai = res.analyst
    ents = [e for e in (ai.entries() if ai is not None else []) if e["changes_model"]]
    if ents:
        # only inputs that change a number (segment shares and catalysts are shown where they are used); short
        # sources here, the full references with URLs on the Sources page
        rows = [[r.P("Analyst input", "thl"), r.P("Value", "th"), r.P("Model value", "th"), r.P("Unit", "thl"),
                 r.P("Rationale", "thl"), r.P("Source", "thl")]]
        for e in ents:
            val = e["value"]
            vs = fmt_pct(val) if isinstance(val, float) and abs(val) < 5 else (f"{val:,.0f}" if isinstance(val, float) else str(val))
            mv = fmt_pct(e["model"]) if isinstance(e["model"], float) and abs(e["model"]) < 5 else (
                f"{e['model']:,.1f}" if isinstance(e["model"], float) else "")
            rows.append([r.P(e["item"], "tdl"), r.P(vs, "td"), r.P(mv, "td"), r.P(e.get("unit", ""), "small"),
                         r.P(e["rationale"], "small"), r.P(e["source_short"], "small")])
        out.append(r.ex.make("Analyst inputs that change the model",
                             data_table(r.theme, rows, [w * 0.22, w * 0.15, w * 0.09, w * 0.1, w * 0.24, w * 0.2]),
                             "analyst_inputs.json; full references on the Sources page. Model value = the model's "
                             "own figure before the input."))
    recs = [e for e in (ai.entries() if ai is not None else []) if e.get("kind") in ("guidance", "pledge")]
    if recs:
        # the guidance record and the promoter pledge change no number: listed apart from the model inputs
        rows = [[r.P("Record (not a model input)", "thl"), r.P("Value", "th"), r.P("Unit", "thl"), r.P("Note", "thl"),
                 r.P("Source", "thl")]]
        for e in recs:
            val = e["value"]
            vs = fmt_pct(val) if isinstance(val, float) else str(val)
            rows.append([r.P(e["item"], "tdl"), r.P(vs, "td"), r.P(e.get("unit", ""), "small"),
                         r.P(e["rationale"], "small"), r.P(e["source_short"], "small")])
        out.append(r.ex.make("Management guidance and promoter pledge on record (no effect on the model)",
                             data_table(r.theme, rows, [w * 0.26, w * 0.14, w * 0.12, w * 0.28, w * 0.2]),
                             "analyst_inputs.json; full references on the Sources page. Guidance is stored with each "
                             "final report and scored against reported figures once they are published."))
    return out


URL_RE = re.compile(r"https?://[^\s<>\"]+")


def linked(text: str, colour: str) -> str:
    """Escaped paragraph markup in which every URL prints as its domain, hyperlinked to the full URL."""
    out, pos = [], 0
    for m in URL_RE.finditer(str(text)):
        url = m.group(0).rstrip(".,;)")
        dom = urlparse(url).netloc or url
        dom = dom[4:] if dom.startswith("www.") else dom
        out.append(escape(text[pos:m.start()]))
        out.append(f'<a href="{escape(url, {chr(34): "&quot;"})}" color="#{colour}">{escape(dom)}</a>')
        pos = m.start() + len(url)
    out.append(escape(text[pos:]))
    return "".join(out)


def analyst_sources(res) -> List[str]:
    """Unique full references (title, type, date, URL or document) of every analyst input, in order of use."""
    ai = res.analyst
    seen: List[str] = []
    for e in (ai.entries() if ai is not None else []):
        if e["source"] and e["source"] not in seen:
            seen.append(e["source"])
    return seen


def data_notes(r: R, num: int) -> list:
    res = r.res
    out = section_title(r.theme, "Data notes, sources and methodology", num)
    st = r.st
    f = res.fin
    view = "consolidated" if f.consolidated else "standalone"
    out.append(Paragraph("Data sources", st["h2"]))
    lines = [f"Fundamentals: Screener.in {view} statements and schedules ({f.source_url}), fetched {f.fetched_at}.",
             f"Prices, beta, technicals: yfinance ({f.symbol}.NS vs Nifty 50), fetched {res.market.fetched_at or 'n/a'}.",
             f"Market inputs: config/market.json as of {res.cfg.get('as_of', 'n/a')}.",
             (f"Peers: {res.peers.source}, fetched {res.peers.fetched_at}." if res.peers else "Peers: not available.")]
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.styles import ParagraphStyle

    left = ParagraphStyle("bul_left", parent=st["bul"], alignment=TA_LEFT)
    col = r.theme.brand
    for s in lines:
        out.append(Paragraph(linked(s, col), left, bulletText="-"))
    nar = res.narrative
    if nar is not None and nar.sources:
        out.append(Paragraph("Narrative sources (cited as [n])", st["h2"]))
        for s in nar.sources:
            ref = s.get("url") or s.get("document") or ""
            out.append(Paragraph(linked(f"[{s['id']}] {s.get('title', '')} ({s.get('type', '')}, {s.get('date', '')}). "
                                        f"{ref}", col), st["small"]))
    srcs = analyst_sources(res)
    if srcs:
        out.append(Paragraph("Analyst input sources (analyst_inputs.json)", st["h2"]))
        for s in srcs:
            out.append(Paragraph(linked(s, col), left))
    out.append(Paragraph("Methodology", st["h2"]))
    meth = [
        "Forecast: 3-statement model. FY1 revenue = year to date + last year's remaining quarters x (1 + year-to-date "
        "growth), EBITDA on the year-to-date margin; revenue growth and EBITDA margin then move in a straight line to "
        "long-run anchors by year 5 (growth: average of the 10-year company CAGR and the trimmed peer-median 5-year "
        "CAGR, between terminal growth and 20%; margin: 10-year median). Other drivers are 3-year historical figures. "
        "A sourced analyst input replaces any year; working-capital days glide from the last reported year; loans & "
        "advances held flat; minority share of profit at its 3-year average.",
        "Reinvestment: capex = maintenance (non-lease depreciation x (1 + growth)) + growth (increase in revenue / "
        "5-year median sales-to-capital); depreciation capped at the opening net block, with retirements; year-end "
        "CWIP held as a ratio to capex; new leases and lease principal repaid forecast from their 3-year ratios.",
        "DCF: FCFF for 5 explicit years, 5 fade years (growth to g; reinvestment rate from the year-5 rate to "
        f"g / RONIC, RONIC capped at {res.cfg.get('ronic_cap', 1.0):.0%}) and a value-driver terminal value; "
        "equity bridge on the latest balance sheet reported by the valuation date; cash flows discounted from that "
        "balance-sheet date (the part of the first forecast year after it, each year's cash flow at its midpoint), so "
        "cash generated since the balance sheet is counted; the value is rolled to the valuation date, and then "
        "forward 12 months, at cost of equity minus dividend yield. The WACC debt weight uses the same balance sheet.",
        "Relative: P/E = current P/E + "
        f"{res.cfg['relative']['pe_reversion']:.0%} of the gap to the median fiscal-year-end P/E of the last 5 years "
        "(actual traded prices, that year's share count, EPS excluding exceptional items; years above 2x the median "
        "left out); bear = lower of current and base - 1 SD, bull = higher of current and base + 1 SD. EV/EBITDA = "
        "Tukey-trimmed peer median (25th / 75th percentile in the bear / bull case); weight 0 for a multi-segment "
        "company without a sourced sum-of-the-parts. Both on next-twelve-months earnings.",
        "Rating on expected total return (upside + dividend yield): " + ", ".join(
            f"{lab} >= {t:+.0%}" for t, lab in res.cfg["rating_thresholds"]) + f", else {res.cfg.get('rating_floor', 'SELL')}.",
    ]
    for s in meth:
        out.append(Paragraph(s, st["bul"], bulletText="-"))
    if res.warnings:
        out.append(Paragraph("Data notes and warnings", st["h2"]))
        for wtxt in res.warnings:
            out.append(Paragraph(wtxt, st["small"]))
    if nar is not None and nar.lint and not getattr(nar, "review", None):
        # shown until a human analyst records a review (narrative "review" block); always in summary.json
        out.append(Paragraph("Narrative checks for the reviewer", st["h2"]))
        out.append(Paragraph("Numbers without a citation or token, and risks larger than the bear case. A reviewer "
                             "should resolve each before an investment decision.", st["small"]))
        for wtxt in nar.lint:
            out.append(Paragraph(escape(wtxt), st["small"], bulletText="-"))
    return out


def _rating_rows(r: R) -> list:
    """Rating bands from config, highest first: [(label, 'above +15%'), ..., (floor, 'below -5%')]."""
    cfg = r.res.cfg
    bands = sorted(cfg["rating_thresholds"], key=lambda x: -x[0])
    rows, upper = [], None
    for t, lab in bands:
        rows.append((lab, f"{t:+.0%} or more" if upper is None else f"{t:+.0%} to {upper:+.0%}"))
        upper = t
    rows.append((cfg.get("rating_floor", "SELL"), f"below {upper:+.0%}"))
    return rows


def disclosures(r: R) -> list:
    from datetime import date

    from reportlab.platypus import KeepTogether

    st = r.st
    res = r.res
    v, f = res.valuation, res.fin
    out = [Spacer(1, 6), Paragraph("Disclosures", st["h2"])]
    rows = [[r.P("Rating", "thl"), r.P("12-month expected total return (price upside + dividend yield)", "thl")]]
    for lab, band in _rating_rows(r):
        rows.append([r.P(f"<b>{lab}</b>" + (" (this report)" if lab == v.rating else ""), "tdl"), r.P(band, "tdl")])
    table = data_table(r.theme, rows, [CONTENT_W * 0.25, CONTENT_W * 0.75])
    out.append(KeepTogether([Paragraph("Rating definitions", st["h3"]), table]))
    nar = res.narrative
    prep = (f"Prepared on {date.fromisoformat(v.valuation_date):%d %B %Y} by equity-research-agent, an open-source model, "
            f"from public data (Screener.in, yfinance). The price used is {f.price:,.2f} (Screener.in, fetched "
            f"{f.fetched_at}).")
    if nar is not None:
        who = nar.get("prepared_by") or "the host AI agent"
        prep += (f" Qualitative sections, flag responses and analyst inputs were written by {who}, an AI agent, from the "
                 "numbered sources listed above.")
        rv = getattr(nar, "review", None)
        if rv:
            prep += (f" Reviewed by {escape(str(rv['reviewed_by']))} ({escape(str(rv['role']))}) on "
                     f"{date.fromisoformat(rv['date']):%d %B %Y}.")
        else:
            prep += " Not reviewed by a human analyst."
    else:
        prep += " This is a draft: the qualitative sections have not been written and no analyst has reviewed it."
    items = [
        ("Status", "Model-generated research for education. It is not investment advice and is not a research report "
                   "under the SEBI (Research Analysts) Regulations, 2014."),
        ("Preparation", prep),
        ("Interests", "The software and its authors hold no position in the securities discussed, provide no services to "
                      "and receive no compensation from the companies covered."),
        ("Limits", "Forecasts are model estimates driven by reported quarters, historical figures and long-run "
                   "anchors unless an analyst input with a source "
                   "replaces them, and will differ from outcomes. The target and rating are mechanical results of the "
                   "methods in the methodology section; flags in the valuation section show where the methods disagree. "
                   "Verify figures against company filings before acting."),
    ]
    for head, txt in items:
        out.append(Paragraph(f"<b>{head}.</b> {txt}", st["small"]))
        out.append(Spacer(1, 2))
    return out
