"""Assumptions, analyst inputs, data notes, sources and disclosures."""
from __future__ import annotations

import re
from typing import List, Optional
from urllib.parse import urlparse
from xml.sax.saxutils import escape

from reportlab.platypus import Paragraph, Spacer

from ..common import R
from ..layout import section_title
from ..styles import CONTENT_W, RS, data_table, fmt_num, fmt_pct, fmt_pp, fmt_rs
from ...analyst_inputs import PRIMARY_RESEARCH_TYPES, source_type
from ...drivers import DRIVER_ORDER

_OUTCOME_LABELS = {
    "met": "Met",
    "beaten": "Beaten",
    "missed": "Missed",
    "not_scored": "Not scored",
}


def _cr_text(v: float) -> str:
    d = 2 if 0 < abs(v) < 10 and round(v, 2) != round(v, 0) else 0
    v = 0.0 if round(v, d) == 0 else v
    s = f"{abs(v):,.{d}f}"
    return f"-{RS}{s}" if v < 0 else f"{RS}{s}"


def _other_val(v: float) -> str:
    v = 0.0 if abs(v) < 1e-12 else v
    return f"{v:,.0f}" if v == round(v) else f"{v:,.2f}".rstrip("0").rstrip(".")


def _gval(v, unit: str, unit_label: str) -> str:
    if v is None:
        return "n/a"
    fv = float(v)
    if unit == "pct":
        return fmt_pct(fv, 1)
    if unit == "pct_of_revenue":
        return f"{fmt_pct(fv, 1)} of rev."
    if unit == "cr":
        return f"{_cr_text(fv)} Cr"
    s = _other_val(fv)
    return f"{s} {escape(unit_label)}".strip() if unit_label else s


def _guided_text(e: dict) -> str:
    unit = str(e.get("unit") or "").strip()
    unit_label = str(e.get("unit_label") or unit).strip()
    if e.get("value") is not None:
        return _gval(e["value"], unit, unit_label)
    if e.get("low") is not None and e.get("high") is not None:
        lo, hi = float(e["low"]), float(e["high"])
        if unit == "pct":
            return f"{fmt_pct(lo, 1)} to {fmt_pct(hi, 1)}"
        if unit == "pct_of_revenue":
            return f"{fmt_pct(lo, 1)} to {fmt_pct(hi, 1)} of rev."
        if unit == "cr":
            return f"{_cr_text(lo)} to {_cr_text(hi)} Cr"
        base = f"{_other_val(lo)} to {_other_val(hi)}"
        return f"{base} {escape(unit_label)}".strip() if unit_label else base
    return "n/a"


def _variance_text(e: dict) -> str:
    status = e.get("status") or "not_scored"
    if status == "not_scored":
        return escape(str(e.get("reason") or "Not yet scored."))
    unit = str(e.get("unit") or "").strip()
    diff = e.get("difference")
    dpct = e.get("difference_pct")
    direction = e.get("direction")
    two_sided = e.get("metric") in ("capex", "tax_rate")
    if unit in ("pct", "pct_of_revenue"):
        d_str = fmt_pp(diff, 1, signed=True)
        if status == "met" and e.get("value") is None:
            txt = "Within guided range"
        elif status == "met":
            txt = f"{d_str} (within tolerance)"
        elif two_sided and direction in ("above", "below"):
            txt = f"{d_str} ({direction} guidance)"
        else:
            txt = d_str
    elif unit == "cr":
        if status == "met" and e.get("value") is None:
            txt = "Within guided range"
        else:
            dv = 0.0 if diff is None or round(float(diff), 0) == 0 else float(diff)
            sgn = "+" if dv > 0 else ("-" if dv < 0 else "")
            cr_s = f"{sgn}{RS}{abs(dv):,.0f} Cr"
            pct_s = f" ({fmt_pct(dpct, 1, signed=True)})" if dpct is not None else ""
            if status == "met":
                txt = f"{cr_s}{pct_s} (within tolerance)"
            elif two_sided and direction in ("above", "below"):
                txt = f"{cr_s}{pct_s} ({direction} guidance)"
            else:
                txt = f"{cr_s}{pct_s}"
    else:
        txt = escape(str(direction or ""))
    if e.get("actual_period"):
        txt += f" ({escape(str(e['actual_period']))})"
    return txt


def guidance_scorecard(r: R) -> list:
    """Exhibit table scoring recorded management guidance against reported Screener actuals."""
    gs = getattr(r.res, "guidance_scoring", None)
    entries = list((gs or {}).get("entries") or [])
    if not entries:
        return []
    w = CONTENT_W
    rows = [[r.P("Period", "thl"), r.P("Metric", "thl"), r.P("Guided", "th"), r.P("Reported Actual", "th"),
             r.P("Outcome", "thl"), r.P("Variance / Reason", "thl")]]
    for e in entries:
        unit = str(e.get("unit") or "").strip()
        unit_label = str(e.get("unit_label") or unit).strip()
        status = e.get("status") or "not_scored"
        metric_lbl = escape(str(e.get("label") or (e.get("metric") or "").replace("_", " ").capitalize()))
        period_lbl = escape(str(e.get("period") or "n/a"))
        actual_lbl = _gval(e.get("actual"), unit, unit_label) if e.get("actual") is not None else "n/a"
        outcome_lbl = _OUTCOME_LABELS.get(status, "Not scored")
        outcome_style = "tdlb" if status in ("met", "beaten", "missed") else "tdl"
        rows.append([
            r.P(period_lbl, "tdl"),
            r.P(metric_lbl, "tdl"),
            r.P(_guided_text(e), "td"),
            r.P(actual_lbl, "td"),
            r.P(outcome_lbl, outcome_style),
            r.P(_variance_text(e), "small"),
        ])
    tr = (gs or {}).get("track_record") or {}
    met_n = tr.get("met", sum(1 for x in entries if x.get("status") == "met"))
    beat_n = tr.get("beaten", sum(1 for x in entries if x.get("status") == "beaten"))
    miss_n = tr.get("missed", sum(1 for x in entries if x.get("status") == "missed"))
    unscored_n = tr.get("not_scored", sum(1 for x in entries if x.get("status") == "not_scored"))
    caption = f"Scorecard: {met_n} met, {beat_n} beaten, {miss_n} missed, {unscored_n} not yet scored"
    extras = []
    if tr.get("hit_rate") is not None:
        extras.append(f"hit rate {fmt_pct(tr['hit_rate'], 0)}")
    if tr.get("average_miss_pp") is not None:
        extras.append(f"avg miss {fmt_pp(tr['average_miss_pp'], 1, signed=False)}")
    if tr.get("average_miss_pct") is not None:
        extras.append(f"avg miss {fmt_pct(tr['average_miss_pct'], 1)}")
    caption += f" ({'; '.join(extras)})." if extras else "."
    widths = [w * 0.10, w * 0.20, w * 0.16, w * 0.14, w * 0.11]
    widths.append(w - sum(widths))
    t = data_table(r.theme, rows, widths)
    keep = len(entries) <= 8
    ex = r.ex.make(
        "Management guidance scorecard: guided vs reported actuals",
        [t, Spacer(1, 2), r.P(caption, "small")],
        "Screener.in reported figures, analyst_inputs.json and report history (no effect on the model)",
        keep=keep,
    )
    return [ex] if keep else ex


def _market_series_for_track_record(res):
    md = getattr(res, "market", None)
    if md is None:
        return [], [], "no cached market data"
    dates = list(getattr(md, "price_dates", None) or [])
    unadj = list(getattr(md, "price_close_unadj", None) or [])
    if dates and len(unadj) == len(dates):
        return dates, unadj, "traded closes"
    closes = list(getattr(md, "price_close", None) or [])
    if dates and len(closes) == len(dates):
        return dates, closes, "dividend-adjusted closes"
    return [], [], "no cached price history"


def _fmt_rev_val(key: str, val) -> str:
    if val is None:
        return "n/a"
    if key == "rating" or isinstance(val, str):
        return escape(str(val))
    if key in ("eps", "bvps"):
        return fmt_rs(float(val), 2)
    if key == "target":
        return fmt_rs(float(val), 0)
    return f"{_cr_text(float(val))} Cr"


def prior_report_track_record(r: R) -> list:
    """Compact Prior Report Revision & Track Record summary/table in the appendix when prior reports exist."""
    from ... import track_record as tr_mod
    from ...history import per_date

    res = r.res
    est_changes = list(getattr(res, "estimate_changes", None) or [])
    alt_changes = getattr(res, "changes", None)
    if not est_changes and isinstance(alt_changes, list):
        est_changes = list(alt_changes)
    cur = getattr(res, "history_record", None)
    prev = getattr(res, "history_previous", None)
    cur_date = cur.get("date") if isinstance(cur, dict) else None
    hist_records = list(getattr(res, "history", None) or [])
    prior_recs = [rec for rec in per_date(hist_records) if not cur_date or rec.get("date", "") < cur_date]

    tr = getattr(res, "track_record", None)
    if tr is None and prior_recs:
        dates, closes, basis = _market_series_for_track_record(res)
        tr = tr_mod.evaluate(prior_recs, dates, closes, basis)

    tr_rows = list((tr or {}).get("reports") or [])
    has_dict_changes = isinstance(alt_changes, dict) and bool(alt_changes)
    if not est_changes and not has_dict_changes and not tr_rows:
        return []

    w = CONTENT_W
    notes: List[str] = []
    if est_changes:
        prev_date = prev.get("date") if isinstance(prev, dict) else None
        by_key = {row.get("key"): row for row in est_changes}
        parts = []
        r_row = by_key.get("rating")
        if r_row and r_row.get("old") is not None:
            parts.append(f"rating {escape(str(r_row['old']))} to {escape(str(r_row['new']))} ({r_row.get('change')})")
        t_row = by_key.get("target")
        if t_row and t_row.get("old") is not None:
            ch = f" ({fmt_pct(t_row['change'], 1, signed=True)})" if isinstance(t_row.get("change"), (int, float)) else ""
            parts.append(f"12m target {_fmt_rev_val('target', t_row['old'])} to {_fmt_rev_val('target', t_row['new'])}{ch}")
        head = f"Revision vs {escape(str(prev_date))}" if prev_date else "Revision vs prior report"
        if parts:
            notes.append(f"{head}: {'; '.join(parts)}.")
    elif has_dict_changes and alt_changes.get("text"):
        notes.append(f"Revision vs {escape(str(alt_changes.get('previous_date') or 'prior report'))}: "
                     f"{escape(str(alt_changes['text']))}.")

    if tr_rows:
        line = tr_mod.one_line(tr)
        hit = (f" (directional hit rate {fmt_pct(tr['hit_rate'], 0)}"
               + (f", closes as of {escape(str(tr['as_of']))}" if tr.get("as_of") else "") + ")"
               if tr.get("hit_rate") is not None else "")
        if line:
            notes.append(f"Track record: {escape(line)}{hit}.")
        rows = [[r.P("Report Date", "thl"), r.P("Rating", "thl"), r.P("Report Price", "th"),
                 r.P("12m Target", "th"), r.P("Latest Close", "th"), r.P("Return Since", "th"),
                 r.P("Outcome", "thl")]]
        for row in tr_rows:
            ret = fmt_pct(row["return_since"], 1, signed=True) if row.get("return_since") is not None else "n/a"
            dm = row.get("direction_matched")
            tr_hit = row.get("target_reached")
            if dm is True:
                outcome = "Direction matched" + ("; target reached" if tr_hit is True
                                                 else "; target not reached" if tr_hit is False else "")
            elif dm is False:
                outcome = "Direction missed" + ("; target reached" if tr_hit is True else "")
            else:
                outcome = escape(str(row.get("note") or "Pending"))
            rows.append([
                r.P(escape(str(row.get("date") or "n/a")), "tdl"),
                r.P(escape(str(row.get("rating") or "n/a")), "tdlb"),
                r.P(fmt_rs(row.get("price"), 0), "td"),
                r.P(fmt_rs(row.get("target"), 0), "td"),
                r.P(fmt_rs(row.get("price_now"), 0), "td"),
                r.P(ret, "td"),
                r.P(outcome, "small"),
            ])
        widths = [w * 0.13, w * 0.10, w * 0.12, w * 0.12, w * 0.12, w * 0.12]
        widths.append(w - sum(widths))
        t = data_table(r.theme, rows, widths)
        n_rows = len(tr_rows)
    else:
        rows = [[r.P("Item", "thl"), r.P("Prior", "th"), r.P("Current", "th"), r.P("Revision", "th")]]
        for row in est_changes:
            k = str(row.get("key") or "")
            ch = row.get("change")
            ch_txt = escape(ch) if isinstance(ch, str) else (fmt_pct(ch, 1, signed=True) if ch is not None else "n/a")
            bold = k in ("target", "rating")
            rows.append([
                r.P(escape(str(row.get("item") or "")), "tdlb" if bold else "tdl"),
                r.P(_fmt_rev_val(k, row.get("old")), "td"),
                r.P(_fmt_rev_val(k, row.get("new")), "tdb" if bold else "td"),
                r.P(ch_txt, "tdb" if bold else "td"),
            ])
        widths = [w * 0.40, w * 0.20, w * 0.20, w * 0.20]
        t = data_table(r.theme, rows, widths)
        n_rows = len(est_changes)

    sym = res.fin.symbol
    body = [t] + ([Spacer(1, 2), r.P(" ".join(notes), "small")] if notes else [])
    keep = n_rows <= 8
    ex = r.ex.make(
        "Prior report revision and track record",
        body,
        f"Report history (output/history/{sym}.jsonl) and cached market closes ({sym}.NS); dividends excluded",
        keep=keep,
    )
    return [Paragraph("Prior Report Revision &amp; Track Record", r.st["h2"])] + ([ex] if keep else ex)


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
    out += guidance_scorecard(r)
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


PRIMARY_RESEARCH_NOTE = ("Some facts come from channel checks or expert calls (primary research recorded by the "
                         "analyst); they cannot be checked against public documents, and no material non-public "
                         "information is used.")


def primary_research_note(res) -> Optional[str]:
    """The primary-research disclosure when a narrative or analyst-input source is a channel check or expert call."""
    nar = getattr(res, "narrative", None)
    types = [s.get("type") for s in ((nar.get("sources") if nar is not None else None) or []) if isinstance(s, dict)]
    types += [source_type(t) for t in analyst_sources(res)]
    return PRIMARY_RESEARCH_NOTE if any(t in PRIMARY_RESEARCH_TYPES for t in types) else None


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
    out += prior_report_track_record(r)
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


INTERESTS_TEXT = ("The software and its authors hold no position in the securities discussed, provide no services to "
                  "and receive no compensation from the companies covered.")


def preparation_text(res, markup: bool = True,
                     sources_where: str = "listed above") -> str:
    """The disclosures' preparation sentence (who prepared the run, who wrote the narrative, review status, primary
    research), shared by the PDF (``markup``: reviewer names XML-escaped) and the pitch deck (plain text)."""
    from datetime import date

    v, f = res.valuation, res.fin
    esc = escape if markup else str
    nar = res.narrative
    prep = (f"Prepared on {date.fromisoformat(v.valuation_date):%d %B %Y} by equity-research-agent, an open-source model, "
            f"from public data (Screener.in, yfinance). The price used is {f.price:,.2f} (Screener.in, fetched "
            f"{f.fetched_at}).")
    if nar is not None:
        who = nar.get("prepared_by") or "the host AI agent"
        prep += (f" Qualitative sections, flag responses and analyst inputs were written by {who}, an AI agent, from the "
                 f"numbered sources {sources_where}.")
        rv = getattr(nar, "review", None)
        if rv:
            prep += (f" Reviewed by {esc(str(rv['reviewed_by']))} ({esc(str(rv['role']))}) on "
                     f"{date.fromisoformat(rv['date']):%d %B %Y}.")
        else:
            prep += " Not reviewed by a human analyst."
    else:
        prep += " This is a draft: the qualitative sections have not been written and no analyst has reviewed it."
    if primary_research_note(res):
        prep += " " + PRIMARY_RESEARCH_NOTE
    return prep


def disclosures(r: R) -> list:
    from reportlab.platypus import KeepTogether

    st = r.st
    res = r.res
    v = res.valuation
    out = [Spacer(1, 6), Paragraph("Disclosures", st["h2"])]
    rows = [[r.P("Rating", "thl"), r.P("12-month expected total return (price upside + dividend yield)", "thl")]]
    for lab, band in _rating_rows(r):
        rows.append([r.P(f"<b>{lab}</b>" + (" (this report)" if lab == v.rating else ""), "tdl"), r.P(band, "tdl")])
    table = data_table(r.theme, rows, [CONTENT_W * 0.25, CONTENT_W * 0.75])
    out.append(KeepTogether([Paragraph("Rating definitions", st["h3"]), table]))
    items = [
        ("Status", "Model-generated research for education. It is not investment advice and is not a research report "
                   "under the SEBI (Research Analysts) Regulations, 2014."),
        ("Preparation", preparation_text(res)),
        ("Interests", INTERESTS_TEXT),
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
