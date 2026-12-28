"""Sections written from the host agent's ``narrative.json`` (and sourced ``analyst_inputs.json`` items).

Every function returns ``[]`` when its content is missing, before creating any exhibit, so the
builder can skip the section without using a section number. Drafts (no narrative) show none of these.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import List, Optional
from xml.sax.saxutils import escape

from reportlab.platypus import KeepTogether, Paragraph, Spacer, Table, TableStyle

from ..common import R, pair
from ..layout import section_title
from ..metrics import key_metrics
from ..styles import CONTENT_W, HALF_W, MUTED, RS, c, data_table, fmt_num, fmt_pct, tint
from ...analyst_inputs import source_text
from ...ratios import annual
from ...narrative import ESG, PESTLE, PORTER_FORCES, PORTER_LABELS, SWOT, THESIS_EXHIBITS, _filled, market_cagr

RATING_COL = {"low": "15803D", "moderate": "B45309", "high": "B91C1C"}
SWOT_LABELS = {"strengths": "Strengths", "weaknesses": "Weaknesses", "opportunities": "Opportunities",
               "threats": "Threats"}
IMPACT_COL = {"positive": "15803D", "negative": "B91C1C", "neutral": MUTED}


def _has(r: R, key: str) -> bool:
    return r.nar is not None and r.nar.has(key)


def _cites(r: R, ids) -> str:
    ids = [int(i) for i in (ids or []) if str(i).isdigit()]
    return r.N(f" [{', '.join(str(i) for i in ids)}]") if ids else ""


def _paras(r: R, text, style: str = "body") -> list:
    """Narrative text split on blank lines into paragraphs."""
    return [Paragraph(r.N(p.strip()), r.st[style]) for p in re.split(r"\n\s*\n", str(text)) if p.strip()]


def _src_names(r: R, texts: List[str]) -> str:
    """'Narrative sources [1], [2]' for the source line of an exhibit, from the markers used in its text."""
    ids = sorted({int(n) for t in texts for m in re.finditer(r"\[(\d+(?:\s*,\s*\d+)*)\]", str(t or ""))
                  for n in re.split(r"\s*,\s*", m.group(1))})
    if not ids:
        return "Analyst narrative"
    titles = {s["id"]: s.get("title", "") for s in r.nar.sources}
    return "; ".join(f"[{i}] {titles.get(i, '')}".strip() for i in ids)


# --------------------------------------------------------------------------- #
# investment thesis
# --------------------------------------------------------------------------- #
def _build(res):
    """The analyst's revenue build, or None when there is none (top-down fallback)."""
    rb = getattr(res.drivers, "revenue_build", None)
    return rb if rb is not None and rb.provided else None


def cc_vs_reported(res):
    """(labels, constant-currency growth, reported growth) for an IT services revenue build, else None.

    Constant-currency growth = segment cc growth weighted by each segment's previous-year revenue (segments without
    a cc KPI left out); reported growth = consolidated rupee revenue growth (reported years: Screener.in; forecast:
    the build's base case)."""
    rb = _build(res)
    if rb is None or rb.template != "it_services":
        return None
    segs = [s for s in rb.segments if "cc_growth" in s.history or "cc_growth" in s.forecast]
    if not segs:
        return None
    sales = dict(zip(res.fin.years, res.fin.lines["sales"]))

    def weighted(prev: dict, cc: dict):
        tot = sum(prev.values())
        return sum(prev[k] / tot * cc[k] for k in prev) if tot else None

    labels, cc, rep = [], [], []
    for y in rb.hist_years[1:]:
        prev = {s.name: s.history["revenue_cr"].get(y - 1) for s in segs}
        ccs = {s.name: s.history.get("cc_growth", {}).get(y) for s in segs}
        if any(v is None for v in list(prev.values()) + list(ccs.values())) or not sales.get(y - 1):
            continue
        labels.append(f"FY{y % 100:02d}")
        cc.append(weighted(prev, ccs))
        rep.append(sales[y] / sales[y - 1] - 1)
    for t, lab in enumerate(res.forecast.year_labels):
        prev = {s.name: (s.history["revenue_cr"][rb.base_year] if t == 0 else s.revenue[t - 1]) for s in segs}
        labels.append(lab)
        cc.append(weighted(prev, {s.name: s.forecast["cc_growth"][t] for s in segs}))
        rep.append(rb.growth[t])
    return labels, cc, rep


def _segment_shares(res):
    """(labels, revenue shares, period) from the analyst segments, else the revenue build's base year; None if neither."""
    ai = res.analyst
    segs = [s for s in (ai.segments if ai is not None else []) if s.get("revenue_share")]
    if segs:
        return [s["name"] for s in segs], [s["revenue_share"] for s in segs], segs[0].get("period", "")
    rb = _build(res)
    if rb is None:
        return None
    vals = [s.history["revenue_cr"].get(rb.base_year) or 0 for s in rb.segments]
    tot = sum(vals)
    return ([s.name for s in rb.segments], [v / tot for v in vals], f"FY{rb.base_year % 100:02d}") if tot else None


def _thesis_chart(r: R, key: str, w: float, h: float, name: str):
    """(png path, exhibit title, source) for a thesis exhibit key (``narrative.THESIS_EXHIBITS``); (None, ..) when
    the data is missing. Titles match the section that draws the same chart, which then points back to it."""
    res = r.res
    m = key_metrics(res)
    labels, n = m["labels"], m["n_actual"]
    ch, v, f = r.charts, res.valuation, res.fin
    if key == "rev_ebitda":
        return (ch.bars_line(name, labels, m["sales"], m["ebitda_margin"], n, w, h, f"Revenue ({RS} Cr)", "EBITDA margin"),
                "Revenue and EBITDA margin (dark = reported, light = forecast)", "Screener.in, model estimates")
    if key == "margins":
        return (ch.lines(name, labels, [("EBITDA margin", m["ebitda_margin"]), ("Net margin", m["net_margin"])], w, h,
                         split=n, legend_cols=2), "Margin trends, reported | forecast", "Screener.in, model estimates")
    if key == "quarterly_margin":
        from .quarterly import last_quarters, short_quarter

        q = last_quarters(f, 12)
        if not q:
            return None, "", ""
        labs = [short_quarter(x) for x in q["labels"]]
        marg = [e / s if s and e is not None else None for e, s in zip(q["ebitda"], q["sales"])]
        return (ch.bars_line(name, labs, [s or 0 for s in q["sales"]], marg, len(labs), w, h,
                             f"Quarterly revenue ({RS} Cr)", "EBITDA margin"),
                f"Last {len(labs)} quarters: revenue and EBITDA margin", "Screener.in quarterly results")
    if key == "revenue_build":
        rb = _build(res)
        if rb is None:
            return None, "", ""
        labs = [f"FY{y % 100:02d}" for y in rb.hist_years] + list(res.forecast.year_labels)
        series = [(s.name, [s.history["revenue_cr"].get(y) or 0 for y in rb.hist_years] + list(s.revenue))
                  for s in rb.segments]
        return (ch.stacked(name, labs, series, w, h, pct=False), f"Revenue by segment ({RS} Cr), reported | forecast",
                "analyst_inputs.json revenue build (sourced segment KPIs), model")
    if key == "segment_mix":
        sh = _segment_shares(res)
        if sh is None:
            return None, "", ""
        labs, vals, period = sh
        return (ch.donut(name, labs, vals, w, h, "Revenue"),
                f"Segment share of revenue{' (' + period + ')' if period else ''} - analyst input",
                "analyst_inputs.json")
    if key == "cc_growth":
        s = cc_vs_reported(res)
        if s is None:
            return None, "", ""
        labs, cc, rep = s
        n_hist = len(labs) - len(res.forecast.year_labels)
        return (ch.lines(name, labs, [("Constant-currency growth", cc), (f"Reported growth ({RS})", rep)], w, h,
                         split=n_hist, legend_cols=2),
                "Constant-currency vs reported revenue growth",
                "analyst_inputs.json revenue build (segment cc growth weighted by last year's revenue), Screener.in")
    if key == "peer_scatter" and res.peers is not None:
        from ...peers import subject_snapshot

        pm = v.peer_multiple
        short = lambda s: s.replace(" Ltd", "").replace(" Limited", "")[:26]
        subj = subject_snapshot(f)
        pts = [(short(subj.name), subj.sales_growth_3y, subj.ev_ebitda, "subject")]
        for p in res.peers.peers:
            if p.ev_ebitda is None or not 0 < p.ev_ebitda < 100:
                continue
            kind = "peer" if pm is None or p.symbol in pm.kept else "excluded"
            pts.append((short(p.name), p.sales_growth_3y, p.ev_ebitda, kind))
        path = ch.scatter(name, pts, w, h, "Revenue growth, 3-year CAGR", "EV/EBITDA")
        return (path, "Peer valuation: EV/EBITDA vs 3-year revenue growth",
                "Screener.in peer pages; hollow = left out of the trimmed peer median")
    if key == "fcf":
        fc = res.forecast
        cfo = list(f.lines["cfo"]) + list(fc.lines["cfo"])
        capex = list(f.lines["capex"]) + list(fc.lines["capex"])
        return (ch.grouped_bars(name, labels, [("Cash from operations", cfo),
                                               ("CFO - capex", [a - b for a, b in zip(cfo, capex)])], w, h, n_actual=n),
                f"Cash generation ({RS} Cr)", "Screener.in cash flow, model estimates")  # drawn in the story first
    if key == "roe":
        return (ch.lines(name, labels, [("ROE", m["roe"]), ("ROCE (pre-tax)", m["roce"])], w, h, split=n, legend_cols=2,
                         hlines=[(v.wacc, f"WACC {v.wacc:.1%}")]), "Return on equity and capital vs WACC",
                "Screener.in, model")
    if key == "wc_days":
        rt = annual(res)
        dso, dio, dpo = (rt[k][:f.n] for k in ("dso", "dio", "dpo"))
        return (ch.lines(name, f.year_labels, [("Receivable days", dso), ("Inventory days", dio), ("Payable days", dpo)],
                         w, h, pct=False, legend_cols=3), "Working-capital days (reported balances)", "Screener.in")
    if key == "peers_pe" and res.peers is not None:
        from ...peers import subject_snapshot

        rows = [subject_snapshot(f)] + list(res.peers.peers)
        names = [p.name.replace(" Ltd", "").replace(" Limited", "")[:26] for p in rows]
        return (ch.peer_bars(name, names, [p.pe for p in rows], 0, res.peers.median("pe"), w, h, unit="x"),
                "Trailing P/E vs peers", "Screener.in peer pages")
    if key == "price" and res.market and res.market.price_close:
        d, cl, ix = res.market.last_year()
        return (ch.price_vs_index(name, d, cl, ix, w, h, label=f.symbol), "12-month price vs the Nifty 50 (rebased)",
                "yfinance")
    return None, "", ""


def thesis(r: R, num: int, chart_fn=None, exhibits=None) -> list:
    """``chart_fn`` / ``exhibits``: the chart builder and the valid chart keys (default: the industrial ones; a
    lender report passes its own, see ``sections.bank_common.lender_chart``)."""
    chart_fn = chart_fn or _thesis_chart
    exhibits = THESIS_EXHIBITS if exhibits is None else exhibits
    if not _has(r, "thesis_points"):
        return []
    out = section_title(r.theme, "Investment thesis", num)
    out.append(Paragraph(r.N(r.nar.get("headline")), r.st["h2"]))
    for k, tp in enumerate(r.nar.get("thesis_points")):
        title = Paragraph(f"{k + 1}. {r.N(tp['title'])}", r.st["h3"])
        body = _paras(r, tp["text"])
        key = str(tp.get("exhibit") or "").strip()
        p = None
        if r.ex.number(key):  # already drawn (story in charts): point to it instead of a second copy
            body.append(r.ex.reference(key))
        elif key in exhibits:
            wc, hc = HALF_W * 0.92, 140
            p, ex_title, src = chart_fn(r, key, wc, hc, f"thesis_{k}")
        if p and len(str(tp["text"])) <= 900:
            chart = r.ex.make(ex_title, r.img(p, wc, hc), src, key=key)
            out.append(KeepTogether([title, pair(body, chart, w_left=0.52)]))
        elif p:  # long text: full width, chart below (a table cell cannot split across pages)
            out += [title] + body + [r.ex.make(ex_title, r.img(p, wc, hc), src, key=key)]
        else:
            out.append(KeepTogether([title] + body))
        out.append(Spacer(1, 3))
    return out


# --------------------------------------------------------------------------- #
# company overview, segments
# --------------------------------------------------------------------------- #
def _segment_sources(segs) -> str:
    """Unique source titles with their dates; URLs are listed on the sources page of analyst_inputs.json."""
    seen = {}
    for s in segs:
        src = s["source"]
        seen.setdefault(src.get("title", ""), src.get("date", ""))
    return "; ".join(f"{t} ({d})" for t, d in seen.items())


def company_overview(r: R, num: int) -> list:
    keys = [k for k in ("company_overview", "business_model", "management") if _has(r, k)]
    ai = r.res.analyst
    segs = list(ai.segments) if ai is not None else []
    if not keys and not segs:
        return []
    out = section_title(r.theme, "Company overview", num)
    heads = {"company_overview": "What the company does", "business_model": "Business model",
             "management": "Management and governance"}
    text = []
    for k in keys:
        text.append(Paragraph(heads[k], r.st["h3"]))
        text += _paras(r, r.nar.get(k))
    if not segs:
        out += text
        return out
    out += text
    side = []
    for key, lab in (("revenue_share", "Revenue"), ("ebit_share", "EBIT")):
        vals = [s.get(key) for s in segs]
        if not any(vals):
            continue
        period = segs[0].get("period", "")
        p = r.charts.donut(f"seg_{key}", [s["name"] for s in segs], [x or 0 for x in vals], HALF_W, 112, lab)
        if p:
            side.append(r.ex.make(f"Segment share of {lab if lab == 'EBIT' else lab.lower()}"
                                  f"{' (' + period + ')' if period else ''} - analyst input",
                                  r.img(p, HALF_W, 112), _segment_sources(segs),
                                  key="segment_mix" if key == "revenue_share" else "segment_ebit_mix"))
    if len(side) == 2:
        out.append(pair(side[0], side[1]))
    else:
        out += side
    return out


# --------------------------------------------------------------------------- #
# industry: text, market share, Porter, SWOT
# --------------------------------------------------------------------------- #
def _porter_table(r: R, porter: dict):
    rows = [[r.P("Force", "thl"), r.P("Threat", "thl"), r.P("Evidence", "thl")]]
    styles = []
    for i, k in enumerate([k for k in PORTER_FORCES if k in porter], 1):
        v = porter[k]
        col = RATING_COL[v["rating"]]
        rows.append([r.P(PORTER_LABELS[k], "tdlb"), r.P(f"<font color='#{col}'><b>{v['rating'].title()}</b></font>", "tdl"),
                     r.P(r.N(v["evidence"]), "tdl")])
        styles.append(("BACKGROUND", (1, i), (1, i), c(tint(col, 0.88))))
    t = data_table(r.theme, rows, [CONTENT_W * 0.24, CONTENT_W * 0.1, CONTENT_W * 0.66])
    t.setStyle(TableStyle(styles + [("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return t


def _swot_grid(r: R, swot: dict):
    cols = {"strengths": "15803D", "weaknesses": "B45309", "opportunities": r.theme.accent, "threats": "B91C1C"}
    w = (CONTENT_W - 8) / 2

    def cell(k):
        items = swot.get(k) or []
        parts = [Paragraph(f"<font color='#{cols[k]}'><b>{SWOT_LABELS[k]}</b></font>", r.st["h3"])]
        parts += [Paragraph(r.N(x), r.st["bul"], bulletText="•") for x in items] or [r.P("Not provided.", "small")]
        return parts

    t = Table([[cell("strengths"), cell("weaknesses")], [cell("opportunities"), cell("threats")]], colWidths=[w, w])
    st = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
          ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]
    for (rr, cc), k in {(0, 0): "strengths", (1, 0): "weaknesses", (0, 1): "opportunities", (1, 1): "threats"}.items():
        st += [("BACKGROUND", (rr, cc), (rr, cc), c(tint(cols[k], 0.93))),
               ("LINEABOVE", (rr, cc), (rr, cc), 1.4, c(cols[k]))]
    t.setStyle(TableStyle(st))
    return t


def _market_share(r: R):
    ms = [x for x in (r.nar.get("market_share") or []) if isinstance(x, dict) and x.get("share") is not None]
    if not ms:
        return None
    """One exhibit: the metric (common to every row, checked by the validator) in the title, each company's share
    with its citation, the company in bold and the rest of the market as the last row."""
    f = r.res.fin
    first = f.name.split()[0].lower()
    is_self = lambda x: (str(x.get("company", "")).lower().startswith(first)
                         or str(x.get("company", "")).upper() == f.symbol)
    metric = str(ms[0].get("metric", "")).strip()
    rows = [[r.P("Company", "thl"), r.P("Share", "th"), r.P("Source", "thl")]]
    for x in ms:
        b = is_self(x)
        name = r.N(str(x["company"]))
        rows.append([r.P(f"<b>{name}</b>" if b else name, "tdl"), r.P(fmt_pct(x["share"], 1), "tdb" if b else "td"),
                     r.P(_cites(r, x.get("source_ids")).strip() or "n/a", "small")])
    rest = 1 - sum(float(x["share"]) for x in ms)
    if rest > 0.0005:
        rows.append([r.P("Rest of market", "tdl"), r.P(fmt_pct(rest, 1), "td"), r.P("1 - listed shares", "small")])
    t = data_table(r.theme, rows, [CONTENT_W * 0.45, CONTENT_W * 0.15, CONTENT_W * 0.40])
    ids = sorted({int(i) for x in ms for i in (x.get("source_ids") or []) if str(i).isdigit()})
    titles = {s["id"]: s.get("title", "") for s in r.nar.sources}
    src = "; ".join(f"[{i}] {titles.get(i, '')}" for i in ids) or "Analyst narrative"
    return r.ex.make(f"Market share: {r.N(metric)}", t, src)


def _size(v) -> str:
    return fmt_num(v, 0 if abs(float(v)) >= 100 or float(v).is_integer() else 1)


def _market_sizing(r: R):
    """Sourced market sizes (TAM / SAM / SOM) as reported by the cited research; the engine adds only the CAGR."""
    ms = r.nar.get("market_sizing") if r.nar is not None else None
    rows_in = [x for x in ((ms or {}).get("markets") or []) if isinstance(x, dict)] if isinstance(ms, dict) else []
    if not rows_in:
        return None
    rows = [[r.P(h, "thl" if i in (0, 2, 6) else "th") for i, h in
             enumerate(("Market", "Level", "Metric", "Base (year)", "Target (year)", "CAGR", "Source"))]]
    for x in rows_in:
        tgt = (f"{_size(x['target_value'])} ({escape(str(x.get('target_year')))})"
               if x.get("target_value") is not None and x.get("target_year") is not None else "n/a")
        rows.append([r.P(r.N(str(x.get("market", ""))), "tdl"), r.P(escape(str(x.get("level", ""))), "td"),
                     r.P(r.N(str(x.get("metric", ""))), "tdl"),
                     r.P(f"{_size(x['base_value'])} ({escape(str(x.get('base_year')))})", "td"),
                     r.P(tgt, "td"), r.P(fmt_pct(market_cagr(x), 1), "td"),
                     r.P(_cites(r, x.get("source_ids")).strip() or "n/a", "small")])
    t = data_table(r.theme, rows, [CONTENT_W * w for w in (0.20, 0.07, 0.21, 0.13, 0.13, 0.08, 0.18)])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    content = (_paras(r, ms["text"], "small") + [Spacer(1, 3)] if _filled(ms.get("text")) else []) + [t]
    ids = sorted({int(i) for x in rows_in for i in (x.get("source_ids") or []) if str(i).isdigit()})
    titles = {s["id"]: s.get("title", "") for s in r.nar.sources}
    src = ("; ".join(f"[{i}] {titles.get(i, '')}" for i in ids) or "Analyst narrative") + \
        ". CAGR = (target / base)^(1 / years) - 1, computed by the model from the cited values."
    metric = str(rows_in[0].get("metric", "")).strip()
    return r.ex.make(f"Market size: {r.N(metric)}", content, src)


def _value_chain(r: R):
    """One row per value-chain stage with the company's role shaded (present / partial / absent)."""
    vc = r.nar.get("value_chain") if r.nar is not None else None
    stages = [s for s in ((vc or {}).get("stages") or []) if isinstance(s, dict)] if isinstance(vc, dict) else []
    if not stages:
        return None
    shade = {"present": tint(r.theme.accent, 0.75), "partial": tint(r.theme.accent, 0.9), "absent": "E5E7EB"}
    rows = [[r.P("Stage", "thl"), r.P("Company role", "th"), r.P("What happens", "thl"), r.P("Key players", "thl")]]
    styles = [("VALIGN", (0, 0), (-1, -1), "TOP")]
    for i, s in enumerate(stages, 1):
        role = str(s.get("company_role", ""))
        kp = s.get("key_players")
        kp = ", ".join(str(k) for k in kp) if isinstance(kp, list) else str(kp or "")
        rows.append([r.P(r.N(str(s.get("stage", ""))), "tdlb"), r.P(f"<b>{escape(role.title())}</b>", "td"),
                     r.P(r.N(str(s.get("description", ""))), "tdl"), r.P(r.N(kp) if kp else "n/a", "tdl")])
        if role in shade:
            styles.append(("BACKGROUND", (1, i), (1, i), c(shade[role])))
    t = data_table(r.theme, rows, [CONTENT_W * w for w in (0.18, 0.12, 0.45, 0.25)])
    t.setStyle(TableStyle(styles))
    content = (_paras(r, vc["text"], "small") + [Spacer(1, 3)] if _filled(vc.get("text")) else []) + [t]
    texts = [vc.get("text")] + [s.get("description") for s in stages]
    return r.ex.make("Value chain and the company's position", content, _src_names(r, texts))


def industry(r: R, num: int) -> list:
    if not any(_has(r, k) for k in ("industry", "market_share", "market_sizing", "value_chain", "porter", "swot")):
        return []
    nar = r.nar
    out = section_title(r.theme, "Industry and competitive position", num)
    if _has(r, "industry"):
        out += _paras(r, nar.get("industry"))
    ms = _market_share(r)
    if ms is not None:
        out.append(ms)
    for ex in (_market_sizing(r), _value_chain(r)):
        if ex is not None:
            out.append(ex)
    porter = {k: v for k, v in (nar.get("porter") or {}).items() if k in PORTER_FORCES}
    if porter:
        n_hi = sum(1 for v in porter.values() if v["rating"] == "high")
        out.append(r.ex.make("Porter's five forces: threat to profitability", _porter_table(r, porter),
                             _src_names(r, [v["evidence"] for v in porter.values()]) +
                             f". {n_hi} of {len(porter)} forces rated high."))
    swot = {k: v for k, v in (nar.get("swot") or {}).items() if k in SWOT}
    if swot:
        out.append(r.ex.make("SWOT analysis", _swot_grid(r, swot),
                             _src_names(r, [x for v in swot.values() for x in v])))
    return out


# --------------------------------------------------------------------------- #
# PESTLE and ESG
# --------------------------------------------------------------------------- #
def pestle_esg(r: R, num: int) -> list:
    pe = {k: v for k, v in ((r.nar.get("pestle") if r.nar else None) or {}).items() if k in PESTLE and str(v).strip()}
    if not pe and not _has(r, "esg"):
        return []
    out = section_title(r.theme, "PESTLE and ESG", num)
    if pe:
        rows = [[r.P("Factor", "thl"), r.P("What it means for the company", "thl")]]
        for k in PESTLE:
            if k in pe:
                rows.append([r.P(k.title(), "tdlb"), r.P(r.N(pe[k]), "tdl")])
        t = data_table(r.theme, rows, [CONTENT_W * 0.16, CONTENT_W * 0.84])
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
        out.append(r.ex.make("PESTLE analysis", t, _src_names(r, list(pe.values()))))
    esg = r.nar.get("esg") if _has(r, "esg") else None
    if isinstance(esg, dict):  # validated: environmental, social and governance, each its own text
        rows = [[r.P("Pillar", "thl"), r.P("Material issues and evidence", "thl")]]
        for k in ESG:
            rows.append([r.P(k.title(), "tdlb"), r.P(r.N(esg[k]), "tdl")])
        t = data_table(r.theme, rows, [CONTENT_W * 0.16, CONTENT_W * 0.84])
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
        out.append(r.ex.make("Environmental, social and governance", t, _src_names(r, [esg[k] for k in ESG])))
    return out


# --------------------------------------------------------------------------- #
# risks and catalysts
# --------------------------------------------------------------------------- #
def catalyst_date(s: str) -> Optional[datetime]:
    """YYYY-MM-DD, YYYY-MM, FYxx (31 Mar) or 'Qn FYxx' (Indian fiscal quarters: Q1 ends 30 Jun of FYxx-1)."""
    s = str(s).strip()
    for fmt in ("%Y-%m-%d", "%Y-%m"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    m = re.match(r"^(?:Q([1-4]) )?FY(\d{2})$", s)
    if not m:
        return None
    fy = 2000 + int(m.group(2))
    if not m.group(1):
        return datetime(fy, 3, 31)
    q = int(m.group(1))
    return {1: datetime(fy - 1, 6, 30), 2: datetime(fy - 1, 9, 30), 3: datetime(fy - 1, 12, 31),
            4: datetime(fy, 3, 31)}[q]


def risks_catalysts(r: R, num: int) -> list:
    risks = [x for x in ((r.nar.get("risks") if r.nar else None) or []) if isinstance(x, dict)]
    ai = r.res.analyst
    cats = list(ai.catalysts) if ai is not None else []
    if r.nar is None or (not risks and not cats):
        return []
    v = r.res.valuation
    out = section_title(r.theme, "Risks and catalysts", num)
    if risks:
        pos = {id(x): i for i, x in enumerate(r.nar.get("risks") or [])}
        impacts = [r.nar.risk_impact(pos[id(x)]) if hasattr(r.nar, "risk_impact") else None for x in risks]
        rows = [[r.P("Risk", "thl"), r.P("What happens", "thl"), r.P("Impact on target", "th"),
                 r.P(f"Target if it happens ({RS})", "th"), r.P("Mitigant", "thl")]]
        for x, imp in zip(risks, impacts):
            if imp is None:
                size = "n/a"
            else:
                basis = f"model: {escape(imp.description)}" if imp.basis == "model" else "analyst estimate"
                size = f"{fmt_pct(imp.pct, 1 if imp.basis == 'model' else 0, True)}<br/><font size='6'>{basis}</font>"
            rows.append([r.P(r.N(x["risk"]), "tdlb"), r.P(r.N(x["impact"]), "tdl"), r.P(size, "td"),
                         r.P(f"{imp.target:,.0f}" if imp is not None else "n/a", "td"),
                         r.P(r.N(x.get("mitigant", "")) or "-", "tdl")])
        w = CONTENT_W
        t = data_table(r.theme, rows, [w * 0.17, w * 0.33, w * 0.14, w * 0.11, w * 0.25])
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
        bear = v.scenarios.get("bear")
        out.append(r.ex.make("Key risks: what happens, effect on the target, mitigants", t,
                             _src_names(r, [x.get("impact", "") for x in risks] + [x.get("mitigant", "") for x in risks]) +
                             f". Model: the forecast and valuation re-run with the stated driver change (other years "
                             f"and drivers unchanged) against the {RS}{v.target_price:,.0f} target; analyst estimate: "
                             "the narrative's figure, not checked by the model."
                             + (f" Bear case {RS}{bear.target:,.0f}." if bear is not None else "")))
        sized = [(str(x["risk"])[:34] + (" *" if imp.basis != "model" else ""), imp.pct)
                 for x, imp in zip(risks, impacts) if imp is not None]
        if len(sized) >= 2:
            h = 30 + 16 * len(sized)
            p = r.charts.impact_bars("risk_impact", [a for a, _ in sized], [b for _, b in sized], CONTENT_W * 0.6, h)
            out.append(r.ex.make("Impact of each risk on the 12-month target", r.img(p, CONTENT_W * 0.6, h),
                                 "Model re-run for risks with a driver shock; * analyst estimate"))
    if cats:
        rows = [[r.P("Date", "thl"), r.P("Event", "thl"), r.P("Expected impact", "thl"), r.P("Source", "thl")]]
        items = []
        for x in sorted(cats, key=lambda x: catalyst_date(x.get("date")) or datetime.max):
            imp = str(x.get("impact", "neutral")).lower()
            col = IMPACT_COL.get(imp, MUTED)
            rows.append([r.P(str(x["date"]), "tdl"), r.P(r.N(x["event"]), "tdl"),
                         r.P(f"<font color='#{col}'>{imp.title()}</font>", "tdl"),
                         r.P(f"{x['source'].get('title', '')} ({x['source'].get('date', '')})", "small")])
            d = catalyst_date(x.get("date"))
            if d is not None:
                lab = str(x["event"])
                items.append((d, lab if len(lab) <= 40 else lab[:38].rstrip() + "...", imp))
        w = CONTENT_W
        parts = []
        if len(items) >= 2:
            p = r.charts.timeline("catalysts", items, CONTENT_W, 92)
            if p:
                parts.append(r.img(p, CONTENT_W, 92))
        parts.append(data_table(r.theme, rows, [w * 0.12, w * 0.38, w * 0.12, w * 0.38]))
        out.append(r.ex.make("Catalyst timeline (analyst input)", parts, "analyst_inputs.json, each item sourced"))
    return out


# --------------------------------------------------------------------------- #
# corporate actions
# --------------------------------------------------------------------------- #
def corporate_actions(r: R, num: int) -> list:
    acts = [x for x in ((r.nar.get("corporate_actions") if r.nar else None) or []) if isinstance(x, dict)
            and str(x.get("event", "")).strip()]
    if not acts:
        return []
    out = section_title(r.theme, "Corporate actions, M&amp;A and capital allocation", num)
    rows = [[r.P("Date", "thl"), r.P("Event", "thl")]]
    for x in sorted(acts, key=lambda x: str(x.get("date", ""))):
        rows.append([r.P(str(x.get("date", "")), "tdl"), r.P(r.N(x["event"]), "tdl")])
    t = data_table(r.theme, rows, [CONTENT_W * 0.14, CONTENT_W * 0.86])
    out.append(r.ex.make("Corporate actions", t, _src_names(r, [x["event"] for x in acts])))
    return out


__all__ = ["thesis", "company_overview", "industry", "pestle_esg", "risks_catalysts", "corporate_actions",
           "catalyst_date", "THESIS_EXHIBITS", "cc_vs_reported"]
