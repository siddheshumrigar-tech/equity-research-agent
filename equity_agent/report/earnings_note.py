"""One-page PDF of an earnings preview / recap note (``earnings_note.build_preview`` / ``build_recap``).

Every figure comes from the note: model estimates, reported Screener quarters and the sourced quarterly consensus.
The page has a header, the quarter table, a chart of the last eight quarters (revenue bars, EBITDA margin line; a
preview adds the model's estimate as a lighter last bar), the notes and the disclaimer. No health scores: the
scorecard belongs to the full report.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

from ..earnings_note import fmt_change, fmt_value
from .charts import Charts
from .styles import CONTENT_W, MARGIN, PAGE_H, RS, Theme, data_table, fmt_rs

QUARTERS_SHOWN = 8
CHART_H = 150
INNER = CONTENT_W - 12  # the frame's own padding
DISCLAIMER = ("Model-generated research for education; not investment advice and not a SEBI-registered research "
              "report. Every figure is a model output or a reported Screener.in figure; quarterly consensus comes "
              "only from a sourced analyst input and changes no model number.")


def _short(label: str) -> str:
    return f"{label[:3]} {label[-2:]}"


def _chart(charts: Charts, note: dict, res):
    fin = res.fin
    q = fin.quarters or {}
    sales, ebitda = q.get("sales") or [], q.get("ebitda") or []
    pts = [(lab, sales[i], ebitda[i] if i < len(ebitda) else None)
           for i, lab in enumerate(fin.quarter_labels or []) if i < len(sales) and sales[i] is not None]
    pts = pts[-QUARTERS_SHOWN:]
    n_actual = len(pts)
    if note["kind"] == "preview":
        model = {r["key"]: r["model"] for r in note.get("rows") or []}
        if model.get("revenue_cr") is not None and note.get("quarter"):
            pts.append((f"{note['quarter']}", model["revenue_cr"], model.get("ebitda_cr")))
    if len(pts) < 2:
        return None
    labels = [_short(p[0]) + ("E" if i >= n_actual else "") for i, p in enumerate(pts)]
    bars = [p[1] for p in pts]
    line = [p[2] / p[1] if p[2] is not None and p[1] else None for p in pts]
    return charts.bars_line("earnings_quarters", labels, bars, line, n_actual, INNER, CHART_H,
                            f"Revenue ({RS} Cr)", "EBITDA margin")


def _table(theme: Theme, note: dict):
    st = theme.st
    from reportlab.platypus import Paragraph

    P = lambda text, s="td": Paragraph(escape(str(text)), st[s])  # noqa: E731
    recap = note["kind"] == "recap"
    if recap:
        heads = ["Item", "Year ago", "Actual", "Model", "vs model", "Verdict", "Consensus", "vs consensus", "Verdict",
                 "YoY"]
        shares = (0.16, 0.09, 0.09, 0.09, 0.09, 0.08, 0.1, 0.1, 0.08, 0.12)
    else:
        heads = ["Item", "Year ago", "Model estimate", "Consensus", "Model vs consensus", "Model YoY"]
        shares = (0.22, 0.15, 0.16, 0.15, 0.17, 0.15)
    rows = [[P(h, "thl" if i == 0 else "th") for i, h in enumerate(heads)]]
    for r in note.get("rows") or []:
        k = r["key"]
        unit = {"Rs Cr": f" ({RS} Cr)", "Rs": f" ({RS})"}.get(r["unit"], "")
        v = lambda x: fmt_value(x, k)
        ch = lambda x: fmt_change(x, k)
        if recap:
            body = [v(r["year_ago"]), v(r["actual"]), v(r["model"]), ch(r["vs_model"]), r["verdict_model"],
                    v(r["consensus"]), ch(r["vs_consensus"]), r["verdict_consensus"], ch(r["yoy"])]
        else:
            body = [v(r["year_ago"]), v(r["model"]), v(r["consensus"]), ch(r["vs_consensus"]), ch(r["yoy"])]
        rows.append([P(r["item"] + unit, "tdl")] + [P(x) for x in body])
    est_cols = (2, 3) if recap else (2,)
    return data_table(theme, rows, [INNER * s for s in shares], estimate_cols=est_cols)


def write_note_pdf(path, note: dict, res) -> Path:
    from reportlab.platypus import Image, KeepInFrame, Paragraph, SimpleDocTemplate, Spacer

    theme = Theme(res.palette)
    st = theme.st
    v = res.valuation
    title = "Earnings preview" if note["kind"] == "preview" else "Earnings recap (first look)"
    when = (f"{note.get('quarter') or 'n/a'}"
            + (f" ({note['quarter_of_year']} {note['fiscal_year']})" if note.get("quarter_of_year") else ""))
    story = [Paragraph(escape(f"{title}: {note.get('name') or note['symbol']} ({note['symbol']})"), st["headline"]),
             Paragraph(escape(f"Quarter {when}. Generated {str(note.get('generated_at'))[:16].replace('T', ' ')}. "
                              f"Model: {v.rating}, 12-month target {fmt_rs(v.target_price, 0)}, price "
                              f"{fmt_rs(v.price, 0)}."), st["bodyl"])]
    if note.get("report_stage") != "final":
        story.append(Paragraph("<b>DRAFT model</b>: the full report has no narrative yet (write it, then run "
                               "--render).", st["bodyl"]))
    story += [Spacer(1, 4), Paragraph("Quarter: model, consensus and reported figures", st["h2"]),
              _table(theme, note), Spacer(1, 3)]
    story.append(Paragraph(escape(note.get("consensus_note") or f"Quarterly consensus: {note.get('consensus_source')}"),
                           st["small"]))
    mb = note.get("model_basis") or {}
    if mb.get("fy_estimates"):
        story.append(Paragraph(escape(f"Model estimate: {mb.get('fiscal_year_estimate')} ({mb.get('source')}). "
                                      f"{mb.get('method')}"), st["small"]))
    annual = note.get("annual_consensus") or []
    if annual:
        story += [Spacer(1, 3), Paragraph("Annual model vs consensus (comparison only)", st["h3"])]
        for r in annual:
            k = "eps" if str(r["key"]).startswith(("eps", "target")) else ""
            story.append(Paragraph(escape(f"{r['item']}: model {fmt_value(r.get('model'), k)} vs consensus "
                                          f"{fmt_value(r.get('consensus'), k)} ({fmt_change(r.get('difference'), '')}; "
                                          f"{r.get('source')})"), st["small"]))
    with tempfile.TemporaryDirectory(prefix="equity-agent-note-") as tmp:
        png = _chart(Charts(theme, Path(tmp)), note, res)
        if png:
            story += [Spacer(1, 4), Paragraph("Last quarters: revenue and EBITDA margin"
                                              + (" (E = model estimate)" if note["kind"] == "preview" else ""),
                                              st["exhibit"]),
                      Image(png, width=INNER, height=CHART_H), Paragraph("Source: Screener.in quarterly results; "
                                                                             "model estimate.", st["source"])]
        notes = list(note.get("notes") or [])
        wc = (note.get("what_changed") or {}).get("text") or []
        if wc:
            story += [Spacer(1, 4), Paragraph("What changed in the model", st["h3"])]
            story += [Paragraph(escape(line), st["small"]) for line in wc]
        if notes:
            story += [Spacer(1, 4), Paragraph("Notes", st["h3"])]
            story += [Paragraph(escape(n), st["small"]) for n in notes]
        story += [Spacer(1, 6), Paragraph(escape(DISCLAIMER), st["small"])]
        doc = SimpleDocTemplate(str(path), leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN,
                                bottomMargin=MARGIN, title=f"{title}: {note['symbol']} {note.get('quarter') or ''}",
                                author="Equity Research Agent")
        # one page whatever the length of the notes: the content is scaled down to fit when it is too tall
        doc.build([KeepInFrame(INNER, PAGE_H - 2 * MARGIN - 12, story, mode="shrink")])
    return Path(path)
