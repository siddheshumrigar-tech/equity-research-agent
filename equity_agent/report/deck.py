"""PowerPoint pitch deck (``<SYMBOL>_Pitch_Deck.pptx``, CLI ``--pptx``): a 16:9 summary of the run for a pitch.

Every number comes from the same ``RunResult`` and is formatted with the same helpers as the PDF (``fmt_rs``,
``fmt_pct``, ``fmt_num``, ``fmt_x``; the method values, weights and target of the valuation table; the football
rows of ``sections.valuation.football_rows``; the page-1 key financials of ``report.metrics``; the capital
allocation of ``capital_allocation.capital_allocation``; the shipped scorecard line and rows of
``sections.scorecard``). Nothing is recomputed here. Charts are drawn by ``report.charts.Charts`` and inserted as
PNG. Non-financial companies only (a lender run writes no deck). ``python-pptx`` is imported lazily.

Slides: 1 title, 2 investment summary, 3 financial summary, 4 valuation (with the DDM cross-check line),
5 scenarios, 6 operating leverage and capital allocation, 7 financial health (only when ``res.scores`` is set),
8 risks and catalysts (narrative) or the high-severity flags, 9 disclosures.
"""
from __future__ import annotations

import re
import shutil
import tempfile
from datetime import date
from pathlib import Path
from typing import List, Optional, Sequence

from .styles import INK, MUTED, RATING_COLOURS, RS, fmt_num, fmt_pct, fmt_rs, fmt_x

SLIDE_W, SLIDE_H = 13.333, 7.5  # inches, 16:9
MARGIN = 0.5
DISCLAIMER = ("Model-generated research for education. It is not investment advice and is not a research report "
              "under the SEBI (Research Analysts) Regulations, 2014.")


class _Deck:
    """Thin layout helpers over python-pptx (blank layout, text boxes, tables and pictures)."""

    def __init__(self, res):
        from pptx import Presentation
        from pptx.util import Inches

        self.res = res
        self.prs = Presentation()
        self.prs.slide_width, self.prs.slide_height = Inches(SLIDE_W), Inches(SLIDE_H)
        self.brand = (res.palette.primary or "1F3A5F").lstrip("#")[:6]

    def rgb(self, hex6: str):
        from pptx.dml.color import RGBColor

        return RGBColor.from_string(hex6)

    def slide(self, title: Optional[str] = None, subtitle: Optional[str] = None):
        from pptx.enum.shapes import MSO_SHAPE
        from pptx.util import Inches

        s = self.prs.slides.add_slide(self.prs.slide_layouts[6])
        band = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, self.prs.slide_width, Inches(0.12))
        band.fill.solid()
        band.fill.fore_color.rgb = self.rgb(self.brand)
        band.line.fill.background()
        if title:
            self.text(s, title, MARGIN, 0.3, SLIDE_W - 2 * MARGIN, 0.6, size=26, bold=True, colour=self.brand)
        if subtitle:
            self.text(s, subtitle, MARGIN, 0.92, SLIDE_W - 2 * MARGIN, 0.6, size=12, colour=MUTED)
        f = self.res.fin
        self.text(s, f"{f.name} ({f.symbol}) | {'Final' if self.res.is_final else 'DRAFT'} | "
                     f"Educational research, not investment advice", MARGIN, SLIDE_H - 0.4, SLIDE_W - 2 * MARGIN,
                  0.3, size=9, colour=MUTED)
        return s

    def text(self, s, text, x, y, w, h, size=14, bold=False, colour=INK, lines: Optional[Sequence[str]] = None,
             bullet: bool = False):
        from pptx.util import Inches, Pt

        box = s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tf = box.text_frame
        tf.word_wrap = True
        items = list(lines) if lines is not None else [text]
        for k, item in enumerate(items):
            p = tf.paragraphs[0] if k == 0 else tf.add_paragraph()
            run = p.add_run()
            run.text = (("\u2022 " if bullet else "") + str(item)) if item is not None else ""
            run.font.size, run.font.bold = Pt(size), bold
            run.font.color.rgb = self.rgb(colour)
            if bullet:
                p.space_after = Pt(6)
        return box

    def table(self, s, rows: List[List[str]], x, y, w, widths: Optional[Sequence[float]] = None, size=12,
              bold_rows: Sequence[int] = (), row_h: float = 0.36):
        from pptx.util import Inches, Pt

        n, m = len(rows), max(len(r) for r in rows)
        shape = s.shapes.add_table(n, m, Inches(x), Inches(y), Inches(w), Inches(row_h * n))
        tbl = shape.table
        shares = list(widths) if widths else [1.0 / m] * m
        for j, share in enumerate(shares):
            tbl.columns[j].width = Inches(w * share)
        for i, row in enumerate(rows):
            for j in range(m):
                cell = tbl.cell(i, j)
                cell.text = str(row[j]) if j < len(row) and row[j] is not None else ""
                cell.fill.solid()
                cell.fill.fore_color.rgb = self.rgb(self.brand if i == 0 else ("F3F4F6" if i % 2 == 0 else "FFFFFF"))
                for p in cell.text_frame.paragraphs:
                    for run in p.runs:
                        run.font.size = Pt(size)
                        run.font.bold = i == 0 or i in bold_rows
                        run.font.color.rgb = self.rgb("FFFFFF" if i == 0 else INK)
        return shape

    def picture(self, s, path: Optional[str], x, y, w, h=None):
        from pptx.util import Inches

        if not path:
            return None
        return s.shapes.add_picture(path, Inches(x), Inches(y), width=Inches(w),
                                    height=Inches(h) if h is not None else None)


def _nar_text(res, value) -> str:
    """Narrative text with its tokens filled and its ``[n]`` citation markers removed: the deck has no sources
    slide, and the PDF report lists the cited sources."""
    from ..narrative import CITE_RE

    nar = res.narrative
    text = nar.text(str(value)) if nar is not None and value is not None else ("" if value is None else str(value))
    return re.sub(r"\s*" + CITE_RE.pattern, "", text).strip()


def _valuation_rows(res) -> List[List[str]]:
    """Method, value, weight and contribution: the values of the PDF valuation table (``method_table``)."""
    from ..valuation import METHOD_LABELS

    v = res.valuation
    rows = [["Method", f"Value ({RS})", "Weight", f"Contribution ({RS})"]]
    if v.target_method == "sotp":
        rows.append([METHOD_LABELS["sotp"], fmt_rs(v.sotp_value), "100%", fmt_rs(v.sotp_value)])
    else:
        for m in ("dcf", "pe", "ev_ebitda"):
            val = v.method_values.get(m)
            w = v.weights.get(m, 0.0)
            rows.append([METHOD_LABELS[m], fmt_rs(val), fmt_pct(w, 0) if val is not None else "-",
                         fmt_rs(val * w) if val is not None else "-"])
    rows.append(["12-month target price", fmt_rs(v.target_price), "", fmt_rs(v.target_price)])
    rows.append(["Expected total return / rating", fmt_pct(v.expected_total_return, 1, True), "", v.rating])
    return rows


def ddm_line(res) -> str:
    """The DDM cross-check in one line (``res.valuation.ddm``; never part of the target or the rating)."""
    d = getattr(res.valuation, "ddm", None)
    if d is None:
        return "Dividend discount cross-check: not computed."
    if d.value_12m is None:
        return f"Dividend discount cross-check: n/a ({d.reason})."
    return (f"Dividend discount cross-check (not part of the target): {fmt_rs(d.value_12m)} in 12 months, "
            f"{fmt_pct(d.vs_price, 1, True)} vs the price and {fmt_pct(d.vs_target, 1, True)} vs the target; "
            f"terminal payout {fmt_pct(d.payout_terminal, 0)}.")


def health_rows(res) -> List[List[str]]:
    """The shipped scorecard rows (``scorecard.table_spec``): label, latest value in its own format, latest zone."""
    from .sections.scorecard import table_spec

    sc = res.scores
    rows = [["Score", sc.labels[-1] if sc.labels else "Latest", "Zone (latest)"]]
    for key, label, zkey, fmt in table_spec(sc):
        val = sc.latest(key) if key in sc.series else None
        zone = sc.latest(zkey) if zkey and zkey in sc.zones else None
        rows.append([label, "n/a" if val is None else fmt(val), zone if zone else ("n/a" if zkey else "")])
    return rows


def write_deck(path, res) -> str:
    """Write the pitch deck to ``path`` and return the path as a string."""
    from .charts import Charts
    from .metrics import key_metrics, window
    from .sections.valuation import football_rows
    from .styles import Theme

    tmp = Path(tempfile.mkdtemp(prefix="eq_deck_"))
    try:
        charts = Charts(Theme(res.palette), tmp)
        d = _Deck(res)
        f, v = res.fin, res.valuation
        snap = res.snapshot
        stage = "Final report" if res.is_final else "DRAFT (no narrative yet)"

        # 1. title
        s = d.slide()
        d.text(s, f.name, MARGIN, 1.2, SLIDE_W - 2 * MARGIN, 1.0, size=40, bold=True, colour=d.brand)
        d.text(s, f"NSE: {f.symbol} | {f.sector or 'n/a'} / {f.industry or 'n/a'}", MARGIN, 2.25,
               SLIDE_W - 2 * MARGIN, 0.5, size=18, colour=MUTED)
        d.text(s, v.rating, MARGIN, 3.0, 3.0, 1.0, size=44, bold=True, colour=RATING_COLOURS.get(v.rating, INK))
        stats = [["12-month target", "Price", "Upside", "Expected total return", "Valuation date"],
                 [fmt_rs(v.target_price), fmt_rs(f.price, 2), fmt_pct(v.upside, 1, True),
                  fmt_pct(v.expected_total_return, 1, True), date.fromisoformat(v.valuation_date).strftime("%d %b %Y")]]
        d.table(s, stats, 3.4, 3.15, SLIDE_W - 3.4 - MARGIN, size=16, row_h=0.5)
        d.text(s, stage, MARGIN, 4.6, SLIDE_W - 2 * MARGIN, 0.5, size=20, bold=True,
               colour=INK if res.is_final else "B91C1C")
        d.text(s, f"Price date {snap.price_date_text if snap else 'n/a'}; data Screener.in and yfinance. "
                  "Equity Research Agent pitch deck: the numbers are those of the PDF report and the Excel model.",
               MARGIN, 5.2, SLIDE_W - 2 * MARGIN, 0.6, size=12, colour=MUTED)

        # 2. investment summary
        nar = res.narrative
        headline = (_nar_text(res, nar.get("headline")) if nar is not None and nar.get("headline") else
                    f"{v.rating}: 12-month target {fmt_rs(v.target_price)} implies "
                    f"{fmt_pct(v.expected_total_return, 0, True)} total return")
        s = d.slide("Investment summary", headline)
        thesis = [_nar_text(res, tp.get("title")) for tp in ((nar.get("thesis_points") if nar is not None else None)
                                                             or []) if isinstance(tp, dict)][:5]
        if thesis:
            d.text(s, None, MARGIN, 1.6, 6.6, 4.8, size=15, lines=thesis, bullet=True)
        else:
            d.text(s, "Draft: the investment thesis has not been written yet (write the narrative, then run "
                      "--render).", MARGIN, 1.6, 6.6, 1.2, size=15, colour=MUTED)
        hi, lo = (snap.high_52, snap.low_52) if snap else (f.high_52, f.low_52)
        key = [["Key data", ""],
               ["Price", fmt_rs(f.price, 2)], [f"Market cap ({RS} Cr)", fmt_num(f.market_cap)],
               ["52-week high / low", f"{fmt_num(hi)} / {fmt_num(lo)}"],
               ["12-month target", fmt_rs(v.target_price)], ["Upside", fmt_pct(v.upside, 1, True)],
               ["Dividend yield", fmt_pct(v.dividend_yield, 1)],
               ["Expected total return", fmt_pct(v.expected_total_return, 1, True)],
               ["WACC / g", f"{fmt_pct(v.wacc, 1)} / {fmt_pct(v.terminal_growth, 1)}"],
               ["Beta", f"{v.beta:.2f}"], ["Trailing P/E", fmt_x(f.pe)]]
        d.table(s, key, 7.5, 1.6, SLIDE_W - 7.5 - MARGIN, widths=(0.6, 0.4), size=12)

        # 3. financial summary
        m = key_metrics(res)
        idx = window(m, 3, 2)
        n = m["n_actual"]
        s = d.slide("Financial summary", f"{RS} Cr; last 3 reported years and the first 2 forecast years (E)")
        spec = [("Revenue", "sales", fmt_num), ("  growth", "sales_growth", lambda x: fmt_pct(x, 1, True)),
                ("EBITDA", "ebitda", fmt_num), ("  margin", "ebitda_margin", fmt_pct),
                ("Attrib. profit", "profit_attributable", fmt_num), (f"EPS ({RS})", "eps", lambda x: fmt_num(x, 2)),
                ("P/E (x)", "pe", fmt_x), ("EV/EBITDA (x)", "ev_ebitda", fmt_x), ("ROE", "roe", fmt_pct)]
        rows = [[""] + [m["labels"][i] for i in idx]]
        for lab, k, fmt in spec:
            rows.append([lab] + [fmt(m[k][i]) if m[k][i] is not None else "n/a" for i in idx])
        d.table(s, rows, MARGIN, 1.5, 6.4, widths=[0.28] + [0.72 / len(idx)] * len(idx), size=12)
        p = charts.bars_line("deck_fin", [m["labels"][i] for i in idx], [m["sales"][i] for i in idx],
                             [m["ebitda_margin"][i] for i in idx], sum(1 for i in idx if i < n), 330, 210,
                             f"Revenue ({RS} Cr)", "EBITDA margin")
        d.picture(s, p, 7.2, 1.5, SLIDE_W - 7.2 - MARGIN)

        # 4. valuation
        s = d.slide("Valuation", f"Blend of methods to the 12-month target of {fmt_rs(v.target_price)} "
                                 f"(price {fmt_rs(f.price, 2)})")
        vrows = _valuation_rows(res)
        d.table(s, vrows, MARGIN, 1.5, 6.6, widths=(0.46, 0.18, 0.13, 0.23), size=12,
                bold_rows=(len(vrows) - 2, len(vrows) - 1))
        d.text(s, ddm_line(res), MARGIN, 1.6 + 0.36 * len(vrows) + 0.2, 6.6, 1.2, size=12, colour=MUTED)
        fr = football_rows(res)
        if fr:
            h = 40 + 24 * len(fr)
            p = charts.football("deck_football", fr, f.price, v.target_price, 400, h)
            d.picture(s, p, 7.4, 1.5, SLIDE_W - 7.4 - MARGIN)

        # 5. scenarios
        s = d.slide("Scenarios", "Bear / base / bull, each through the forecast, the DCF and the multiples")
        if v.scenarios:
            order = ("bear", "base", "bull")
            sc = v.scenarios
            spec = [("Revenue growth, long run", lambda x: fmt_pct(x.sales_growth)),
                    ("EBITDA margin, long run", lambda x: fmt_pct(x.ebitda_margin)),
                    ("WACC", lambda x: fmt_pct(x.wacc)), ("Terminal growth", lambda x: fmt_pct(x.terminal_growth)),
                    (f"Scenario value ({RS})", lambda x: fmt_rs(x.target)),
                    ("Expected total return", lambda x: fmt_pct(x.expected_total_return, 1, True)),
                    ("Probability", lambda x: fmt_pct(x.probability, 0))]
            rows = [[""] + [o.title() for o in order]] + [[lab] + [fn(sc[o]) for o in order] for lab, fn in spec]
            d.table(s, rows, MARGIN, 1.5, 9.0, widths=(0.4, 0.2, 0.2, 0.2), size=14, bold_rows=(5,), row_h=0.45)
            d.text(s, f"Probability-weighted value {fmt_rs(v.prob_weighted_value)}; the target is the base case.",
                   MARGIN, 1.6 + 0.45 * len(rows) + 0.2, 9.0, 0.6, size=13, colour=MUTED)
        else:
            d.text(s, "No scenarios in this run.", MARGIN, 1.6, 9.0, 0.6, size=14, colour=MUTED)

        # 6. operating leverage and capital allocation
        from ..capital_allocation import SHORT_LABELS, USE_KEYS, capital_allocation
        from ..ratios import operating_leverage

        ca = capital_allocation(res)
        ol = operating_leverage(res)
        w = ca["window"]
        s = d.slide("Operating leverage and capital allocation",
                    f"Uses of cash from operations, {w['first']}-{w['last']} (reported cash-flow lines)")
        rows = [["Use of CFO", f"{RS} Cr", "Share of CFO"],
                [SHORT_LABELS["cfo"], fmt_num(w["totals"]["cfo"]), ""]]
        rows += [[SHORT_LABELS[k], fmt_num(w["totals"][k]), fmt_pct(w["shares_of_cfo"][k])] for k in USE_KEYS]
        d.table(s, rows, MARGIN, 1.45, 6.2, widths=(0.52, 0.24, 0.24), size=11, row_h=0.36, bold_rows=(1,))
        labels = list(f.year_labels) + list(res.forecast.year_labels)
        cols = list(range(max(1, n - 3), min(len(labels), n + 2)))
        orows = [[""] + [labels[i] for i in cols],
                 ["Revenue growth"] + [fmt_pct(ol["sales_growth"][i]) for i in cols],
                 ["Operating EBIT growth"] + [fmt_pct(ol["ebit_growth"][i]) for i in cols],
                 ["Degree of operating leverage"] + [fmt_x(ol["dol"][i]) for i in cols],
                 ["Incremental EBITDA margin"] + [fmt_pct(ol["incremental_ebitda_margin"][i]) for i in cols],
                 ["ROIIC, 3-year"] + [fmt_pct(ol["roiic_3y"][i]) for i in cols]]
        d.table(s, orows, 7.0, 1.45, SLIDE_W - 7.0 - MARGIN, widths=[0.36] + [0.64 / len(cols)] * len(cols),
                size=11, row_h=0.36)
        d.text(s, None, 7.0, 1.45 + 0.36 * len(orows) + 0.2, SLIDE_W - 7.0 - MARGIN, 3.0, size=11,
               lines=ca["text"], bullet=True)

        # 7. financial health (industrial runs with scores)
        if res.scores is not None:
            from .sections.scorecard import front_score_line

            sc = res.scores
            line = front_score_line(res) or ""
            s = d.slide("Financial health", f"Altman version: {sc.variant_label}")
            d.table(s, health_rows(res), MARGIN, 1.5, 7.4, widths=(0.56, 0.2, 0.24), size=12)
            plain = line.replace("<b>", "").replace("</b>", "")
            d.text(s, plain, 8.2, 1.5, SLIDE_W - 8.2 - MARGIN, 4.5, size=12, colour=INK)

        # 8. risks and catalysts, or the high flags
        from ..checks import flag_title, high_flags

        risks = [x for x in ((nar.get("risks") if nar is not None else None) or []) if isinstance(x, dict)]
        cats = list(res.analyst.catalysts) if res.analyst is not None else []
        if nar is not None and (risks or cats):
            s = d.slide("Risks and catalysts")
            lines = [f"{_nar_text(res, x.get('risk'))}: {_nar_text(res, x.get('impact'))}" for x in risks[:5]]
            d.text(s, None, MARGIN, 1.2, 6.0, 5.4, size=13, lines=lines or ["No risks written."], bullet=True)
            clines = [f"{x.get('date')}: {_nar_text(res, x.get('event'))} ({str(x.get('impact', 'neutral')).lower()})"
                      for x in cats[:6]]
            d.text(s, None, 6.9, 1.2, SLIDE_W - 6.9 - MARGIN, 5.4, size=13,
                   lines=clines or ["No catalysts in the analyst inputs."], bullet=True)
        else:
            s = d.slide("High-severity flags", "Model and company checks that need the analyst's response")
            hi_f = high_flags(res.flags)
            lines = [f"{flag_title(fl.code)}: {fl.message}" for fl in hi_f[:6]] or ["No high-severity flags."]
            d.text(s, None, MARGIN, 1.6, SLIDE_W - 2 * MARGIN, 5.0, size=13, lines=lines, bullet=True)

        # 9. disclosures
        from .sections.appendix import INTERESTS_TEXT, preparation_text

        s = d.slide("Disclosures")
        prep = preparation_text(res, markup=False, sources_where="listed in the PDF report's data notes")
        d.text(s, None, MARGIN, 1.2, SLIDE_W - 2 * MARGIN, 5.4, size=14, lines=[
            DISCLAIMER, prep, INTERESTS_TEXT,
            "The target and rating are mechanical results of the methods in the PDF report's methodology section; "
            "forecasts are model estimates and will differ from outcomes. Verify figures against company filings "
            "before acting."], bullet=True)

        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        d.prs.save(str(out))
        return str(out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
