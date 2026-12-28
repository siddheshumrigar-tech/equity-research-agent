"""Sector report from coverage mode: ``sector_report.json`` and ``sector_report.pdf`` next to ``coverage.json``
(CLI ``--tickers A,B,C --sector-report``).

A view of the per-ticker summaries, like the coverage table: it computes no valuation number or score of its own.
Per company: the coverage fields (rating, target, price, upside, expected total return, flags), the summary's
``key_ratios`` (latest reported and FY1 ratios, the latest health scores and zones) and the final narrative's
headline. Aggregates over the ok non-financial companies: sums of the latest reported revenue, EBITDA and net
profit, the aggregate EBITDA margin (sum of EBITDA / sum of revenue), medians of P/E, EV/EBITDA, ROE, FY1 revenue
growth and upside, and the rating counts. Lenders (banks, NBFCs) are listed with the common fields and "n/a" ratio
and health columns and are left out of the aggregates. Failed and rejected tickers are listed and left out.

The title sector is the most common Screener sector of the listed companies; when the list mixes sectors a note
names the others (never an error).
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Dict, List, Optional

from . import batch

SCHEMA = 1
JSON_NAME = "sector_report.json"
PDF_NAME = "sector_report.pdf"
RATIO_KEYS = ("revenue_growth", "ebitda_margin", "net_margin", "roe", "roce", "roic", "net_debt_ebitda", "pe",
              "ev_ebitda", "pb", "dividend_yield", "dol", "incremental_ebitda_margin")
HEALTH_KEYS = (("alt_z", "alt_zone"), ("pio_f", "pio_zone"), ("ben_m", "ben_zone"), ("ohl_p", "ohl_zone"),
               ("slo_ratio", "slo_zone"), ("mon_c", "mon_zone"))
NOTE = ("A view of the per-company coverage-mode summaries: no valuation number or score is computed here. "
        "Coverage mode writes DRAFT reports. Educational research, not investment advice.")


def _num(x) -> Optional[float]:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _median(values) -> Optional[float]:
    xs = [x for x in (_num(v) for v in values) if x is not None]
    return median(xs) if xs else None


def is_lender(summary: Optional[dict]) -> bool:
    return bool(summary) and summary.get("company_type") == "lender"


def company_row(entry: dict, summary: Optional[dict]) -> dict:
    """One company: coverage fields, plus (non-financial) the latest-year figures, key ratios and health."""
    summ = summary or {}
    lender = is_lender(summ)
    kr = None if lender else (summ.get("key_ratios") or None)
    ly = summ.get("latest_year") or {}
    return {
        "symbol": entry.get("symbol"), "name": entry.get("name") or summ.get("name"),
        "sector": entry.get("sector") or summ.get("sector"), "industry": entry.get("industry") or summ.get("industry"),
        "company_type": "lender" if lender else "industrial",
        "report_stage": entry.get("report_stage"), "rating": entry.get("rating"), "target": entry.get("target"),
        "price": entry.get("price"), "price_date": entry.get("price_date"), "upside": entry.get("upside"),
        "expected_total_return": entry.get("expected_total_return"), "latest_quarter": entry.get("latest_quarter"),
        "market_cap_cr": summ.get("market_cap_cr"), "high_flags": list(entry.get("high_flags") or []),
        "flags": entry.get("flags") or {"model": [], "company": []},
        "headline": summ.get("headline") if entry.get("report_stage") == "final" else None,
        "latest_year": (None if lender else {"fiscal_year": ly.get("fiscal_year"), "revenue_cr": ly.get("revenue_cr"),
                                             "ebitda_cr": ly.get("ebitda_cr"),
                                             "net_profit_cr": ly.get("net_profit_cr")}),
        "key_ratios": ({"latest": (kr or {}).get("latest"), "fy1": (kr or {}).get("fy1")} if kr else None),
        "health": (kr or {}).get("health") if kr else None,
    }


def aggregates(rows: List[dict]) -> dict:
    """Sums, aggregate EBITDA margin, medians and rating counts over the non-financial companies."""
    ind = [r for r in rows if r["company_type"] == "industrial"]
    ly = lambda r, k: _num((r.get("latest_year") or {}).get(k))
    kr = lambda r, yr, k: ((r.get("key_ratios") or {}).get(yr) or {}).get(k)
    rev = sum(ly(r, "revenue_cr") or 0.0 for r in ind)
    ebitda = sum(ly(r, "ebitda_cr") or 0.0 for r in ind)
    pat = sum(ly(r, "net_profit_cr") or 0.0 for r in ind)
    ratings = Counter(str(r["rating"]) for r in ind if r.get("rating"))
    years: Dict[str, List[str]] = {}
    for r in ind:
        fy = (r.get("latest_year") or {}).get("fiscal_year")
        years.setdefault("n/a" if fy is None else str(fy), []).append(str(r["symbol"]))
    fy_note = None
    if len(years) > 1:  # different year-ends or a lagging annual column: the sums mix fiscal years
        fy_note = ("The latest reported years differ, so the sums and the aggregate margin mix fiscal years: " + "; ".join(
            f"{'FY' + y[-2:] if y.isdigit() else y} ({', '.join(s)})" for y, s in sorted(years.items())) + ".")
    return {"companies": len(ind), "fiscal_years": dict(sorted(years.items())), "fiscal_year_note": fy_note,
            "revenue_cr": round(rev, 2), "ebitda_cr": round(ebitda, 2),
            "net_profit_cr": round(pat, 2), "ebitda_margin": (round(ebitda / rev, 6) if rev > 0 else None),
            "median_pe": _median(kr(r, "latest", "pe") for r in ind),
            "median_ev_ebitda": _median(kr(r, "latest", "ev_ebitda") for r in ind),
            "median_roe": _median(kr(r, "latest", "roe") for r in ind),
            "median_fy1_revenue_growth": _median(kr(r, "fy1", "revenue_growth") for r in ind),
            "median_upside": _median(r.get("upside") for r in ind),
            "ratings": dict(sorted(ratings.items()))}


def build_from(entries: List[dict], summaries: Dict[str, Optional[dict]], report_stage: str = "draft") -> dict:
    """The sector report from coverage entries and the per-ticker summaries (symbol -> summary dict)."""
    rows, excluded = [], []
    for e in entries:
        if e.get("status") != batch.OK:
            excluded.append({"symbol": e.get("symbol"), "status": e.get("status"), "exit_code": e.get("exit_code"),
                             "error_type": e.get("error_type"), "message": e.get("message")})
            continue
        rows.append(company_row(e, summaries.get(e.get("symbol"))))
    rows.sort(key=lambda r: (-(_num(r["expected_total_return"]) if _num(r["expected_total_return"]) is not None
                               else float("-inf")), str(r["symbol"])))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    counts = Counter(r["sector"] for r in rows if r.get("sector"))
    order = [s for s in dict.fromkeys(r["sector"] for r in rows if r.get("sector"))]
    sector = max(order, key=lambda s: counts[s]) if order else None  # ties: first listed
    others = [s for s in order if s != sector]
    note = None
    if others:
        note = "The list mixes sectors. Also included: " + "; ".join(
            f"{s} ({', '.join(r['symbol'] for r in rows if r.get('sector') == s)})" for s in others) + "."
    return {"schema": SCHEMA, "generated_at": datetime.now().isoformat(timespec="seconds"),
            "report_stage": report_stage, "sector": sector, "sector_note": note, "sectors": dict(counts),
            "companies": rows, "aggregates": aggregates(rows), "excluded": excluded,
            "high_flags": {r["symbol"]: r["high_flags"] for r in rows if r["high_flags"]}, "note": NOTE}


def build_sector(output_dir, cov: Optional[dict] = None) -> dict:
    """Read ``coverage.json`` (or ``cov``) and each ok ticker's summary from ``output_dir``."""
    cov = cov if cov is not None else batch.load_coverage(output_dir)
    if cov is None:
        raise FileNotFoundError(f"No readable {batch.COVERAGE_FILE} in {output_dir}; run a batch first.")
    entries = list(cov.get("tickers") or [])
    summaries = {e.get("symbol"): batch.read_summary(output_dir, e.get("symbol"))
                 for e in entries if e.get("status") == batch.OK}
    return build_from(entries, summaries, cov.get("report_stage", "draft"))


# --------------------------------------------------------------------------- #
# PDF (A4 portrait, several pages)
# --------------------------------------------------------------------------- #
def write_sector_pdf(path, data: dict) -> Path:
    import shutil
    import tempfile
    from xml.sax.saxutils import escape

    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer

    from .brand import Palette
    from .report.charts import Charts
    from .report.styles import CONTENT_W, MARGIN, RATING_COLOURS, Theme, data_table, fmt_num, fmt_pct, fmt_x

    theme = Theme(Palette(primary="1F3A5F", dark="14263F", light="E8EEF5", card_bg="F3F4F6", source="sector"))
    st = theme.st
    rows_all = data["companies"]
    agg = data["aggregates"]
    title = f"Sector report: {data.get('sector') or 'mixed sectors'}"

    def P(text, style="tdl"):
        return Paragraph(escape(str(text if text not in (None, "") else "-")), st[style])

    def ratio(r, yr, k):
        return ((r.get("key_ratios") or {}).get(yr) or {}).get(k)

    def table(heads, body, shares):
        rows = [[Paragraph(escape(h), st["thl" if j < 2 else "th"]) for j, h in enumerate(heads)]] + body
        return data_table(theme, rows, [CONTENT_W * s for s in shares], zebra=True)

    def page(head, flowables, note=None):
        out = [Paragraph(escape(head), st["h2"]), Spacer(1, 4)] + flowables
        if note:
            out += [Spacer(1, 4), Paragraph(escape(note), st["small"])]
        return out

    fmt_m = lambda r, yr, k, fn: fn(ratio(r, yr, k)) if r["company_type"] == "industrial" else "n/a"
    tmp = Path(tempfile.mkdtemp(prefix="eq_sector_"))
    try:
        charts = Charts(theme, tmp)
        story = [Paragraph(escape(title), st["headline"]),
                 Paragraph(escape(f"{len(rows_all)} compan{'y' if len(rows_all) == 1 else 'ies'} from coverage mode; "
                                  f"generated {data['generated_at'][:16].replace('T', ' ')}; report stage "
                                  f"{str(data.get('report_stage')).upper()}."), st["bodyl"]), Spacer(1, 4)]
        if data.get("sector_note"):
            story.append(Paragraph(escape(data["sector_note"]), st["bodyl"]))
        summ = [["Companies (non-financial, in the sums)", str(agg["companies"])],
                ["Revenue, latest reported year (₹ Cr)", fmt_num(agg["revenue_cr"])],
                ["EBITDA (₹ Cr)", fmt_num(agg["ebitda_cr"])], ["Net profit (₹ Cr)", fmt_num(agg["net_profit_cr"])],
                ["Aggregate EBITDA margin", fmt_pct(agg["ebitda_margin"])],
                ["Median P/E (trailing, current price)", fmt_x(agg["median_pe"])],
                ["Median EV/EBITDA", fmt_x(agg["median_ev_ebitda"])], ["Median ROE", fmt_pct(agg["median_roe"])],
                ["Median FY1 revenue growth", fmt_pct(agg["median_fy1_revenue_growth"], 1, True)],
                ["Median upside to target", fmt_pct(agg["median_upside"], 1, True)],
                ["Ratings", ", ".join(f"{k} {v}" for k, v in agg["ratings"].items()) or "none"]]
        story += page("Summary", [table(["Aggregate", "Value"], [[P(a), P(b, "td")] for a, b in summ], (0.6, 0.4))],
                      "Sums and medians over the non-financial companies; lenders are listed but left out."
                      + (" " + agg["fiscal_year_note"] if agg.get("fiscal_year_note") else ""))
        story.append(PageBreak())

        body = []
        for r in rows_all:
            col = RATING_COLOURS.get(str(r.get("rating")), "1F2937")
            body.append([P(r["rank"], "td"), P(r["symbol"], "tdlb"), P(r.get("name")),
                         Paragraph(f'<font color="#{col}"><b>{escape(str(r.get("rating") or "-"))}</b></font>',
                                   st["td"]),
                         P(fmt_num(r.get("target"), 0), "td"), P(fmt_num(r.get("price"), 0), "td"),
                         P(fmt_pct(r.get("upside"), 1, True), "td"),
                         P(fmt_pct(r.get("expected_total_return"), 1, True), "tdb")])
        story += page("Ranking by expected total return",
                      [table(["#", "Symbol", "Company", "Rating", "Target (₹)", "Price (₹)", "Upside", "Exp. return"],
                             body, (0.05, 0.13, 0.30, 0.09, 0.11, 0.11, 0.1, 0.11))],
                      "Expected total return = upside to the 12-month target + dividend yield.")
        for r in rows_all:
            if r.get("headline"):
                story.append(Paragraph(escape(f"{r['symbol']}: {r['headline']}"), st["small"]))
        story.append(PageBreak())

        heads = ["Symbol", "Company", "Revenue growth (latest)", "FY1 growth", "EBITDA margin", "FY1 margin",
                 "Net margin", "DOL (x)", "Incr. EBITDA margin"]
        body = [[P(r["symbol"], "tdlb"), P(r.get("name")),
                 P(fmt_m(r, "latest", "revenue_growth", lambda x: fmt_pct(x, 1, True)), "td"),
                 P(fmt_m(r, "fy1", "revenue_growth", lambda x: fmt_pct(x, 1, True)), "td"),
                 P(fmt_m(r, "latest", "ebitda_margin", fmt_pct), "td"), P(fmt_m(r, "fy1", "ebitda_margin", fmt_pct), "td"),
                 P(fmt_m(r, "latest", "net_margin", fmt_pct), "td"), P(fmt_m(r, "latest", "dol", fmt_x), "td"),
                 P(fmt_m(r, "latest", "incremental_ebitda_margin", fmt_pct), "td")] for r in rows_all]
        story += page("Growth and profitability", [table(heads, body, (0.1, 0.22, 0.1, 0.09, 0.1, 0.09, 0.1, 0.09,
                                                                       0.11))])
        heads = ["Symbol", "Company", "ROE", "ROCE", "ROIC", "Net debt / EBITDA (x)", "Revenue (₹ Cr)",
                 "Net profit (₹ Cr)"]
        ly = lambda r, k: fmt_num((r.get("latest_year") or {}).get(k)) if r["company_type"] == "industrial" else "n/a"
        body = [[P(r["symbol"], "tdlb"), P(r.get("name")), P(fmt_m(r, "latest", "roe", fmt_pct), "td"),
                 P(fmt_m(r, "latest", "roce", fmt_pct), "td"), P(fmt_m(r, "latest", "roic", fmt_pct), "td"),
                 P(fmt_m(r, "latest", "net_debt_ebitda", fmt_x), "td"), P(ly(r, "revenue_cr"), "td"),
                 P(ly(r, "net_profit_cr"), "td")] for r in rows_all]
        story += [Spacer(1, 10)] + page("Returns and balance sheet",
                                        [table(heads, body, (0.1, 0.24, 0.09, 0.09, 0.09, 0.13, 0.13, 0.13))])
        story.append(PageBreak())

        heads = ["Symbol", "Company", "P/E (x)", "FY1 P/E (x)", "EV/EBITDA (x)", "P/B (x)", "Dividend yield",
                 "Market cap (₹ Cr)"]
        body = [[P(r["symbol"], "tdlb"), P(r.get("name")), P(fmt_m(r, "latest", "pe", fmt_x), "td"),
                 P(fmt_m(r, "fy1", "pe", fmt_x), "td"), P(fmt_m(r, "latest", "ev_ebitda", fmt_x), "td"),
                 P(fmt_m(r, "latest", "pb", fmt_x), "td"), P(fmt_m(r, "latest", "dividend_yield", fmt_pct), "td"),
                 P(fmt_num(r.get("market_cap_cr")), "td")] for r in rows_all]
        story += page("Valuation (multiples at the current price)",
                      [table(heads, body, (0.1, 0.25, 0.1, 0.1, 0.11, 0.1, 0.11, 0.13))])
        hdr = next((r["health"]["variant_label"] for r in rows_all if r.get("health")), "Altman")
        heads = ["Symbol", "Company", "Altman (version)", "Piotroski F", "Beneish M", "Ohlson P", "Sloan", "Montier C"]
        cell = lambda h, k, z, fn: "n/a" if not h or h.get(k) is None else f"{fn(h[k])} {h.get(z) or ''}".strip()
        body = []
        for r in rows_all:
            h = r.get("health")
            body.append([P(r["symbol"], "tdlb"), P(r.get("name")),
                         P(cell(h, "alt_z", "alt_zone", lambda x: f"{x:.2f}") + (f" ({h['variant_label']})" if h else ""),
                           "td"),
                         P(cell(h, "pio_f", "pio_zone", lambda x: f"{x:.0f}/9"), "td"),
                         P(cell(h, "ben_m", "ben_zone", lambda x: f"{x:.2f}"), "td"),
                         P(cell(h, "ohl_p", "ohl_zone", lambda x: fmt_pct(x, 1)), "td"),
                         P(cell(h, "slo_ratio", "slo_zone", lambda x: fmt_pct(x, 1)), "td"),
                         P(cell(h, "mon_c", "mon_zone", lambda x: f"{x:.0f}/6"), "td")])
        story += [Spacer(1, 10)] + page("Financial health (latest reported year, score and zone)",
                                        [table(heads, body, (0.09, 0.17, 0.2, 0.1, 0.11, 0.11, 0.11, 0.11))],
                                        f"Scores from each company's run (equity_agent/scores.py); e.g. {hdr}. "
                                        "Lenders have no scores.")
        story.append(PageBreak())

        ind = [r for r in rows_all if r["company_type"] == "industrial"]
        charts_out = []
        pts = [(r["symbol"], ratio(r, "fy1", "revenue_growth"),
                None if ratio(r, "fy1", "ebitda_margin") is None else ratio(r, "fy1", "ebitda_margin") * 100, "peer")
               for r in ind]
        p = charts.scatter("sector_scatter", pts, CONTENT_W, 230, "FY1 revenue growth", "FY1 EBITDA margin (%)",
                           x_pct=True, y_unit="%")
        if p:
            charts_out += [Paragraph("FY1 revenue growth vs FY1 EBITDA margin", st["h3"]),
                           Image(p, width=CONTENT_W, height=230), Spacer(1, 8)]
        up = [(r["symbol"], _num(r.get("upside"))) for r in rows_all if _num(r.get("upside")) is not None]
        if up:
            p = charts.bars("sector_upside", [a for a, _ in up], [b for _, b in up], CONTENT_W, 200, pct=True)
            charts_out += [Paragraph("Upside to the 12-month target", st["h3"]), Image(p, width=CONTENT_W, height=200)]
        story += page("Charts", charts_out or [P("Not enough data for the charts.", "bodyl")])
        story.append(PageBreak())

        flag_rows = [[P(s, "tdlb"), P(", ".join(codes))] for s, codes in data.get("high_flags", {}).items()]
        flow = ([table(["Symbol", "High-severity flags"], flag_rows, (0.18, 0.82))] if flag_rows
                else [P("No high-severity flags.", "bodyl")])
        story += page("High-severity flags", flow, "Each needs the analyst's response in that company's narrative "
                                                     "before a final report.")
        if data.get("excluded"):
            body = [[P(e.get("symbol"), "tdlb"),
                     P(f"{e.get('status')}: exit {e.get('exit_code')} ({e.get('error_type') or ''}) "
                       f"{str(e.get('message') or '')[:300]}")] for e in data["excluded"]]
            story += [Spacer(1, 8)] + page("Not included (failed or rejected)",
                                           [table(["Symbol", "Reason"], body, (0.18, 0.82))])
        story += [Spacer(1, 10), Paragraph("Disclaimer", st["h2"]), Paragraph(escape(data.get("note") or NOTE),
                                                                              st["small"])]
        doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN,
                                bottomMargin=MARGIN, title=title, author="Equity Research Agent")
        doc.build(story)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return Path(path)


def write_sector_report(output_dir, cov: Optional[dict] = None, make_pdf: bool = True) -> Dict[str, str]:
    """Write sector_report.json (and sector_report.pdf); return the file names keyed like coverage.json files."""
    import json

    out = Path(output_dir)
    data = build_sector(out, cov)
    (out / JSON_NAME).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    files = {"sector_report_json": JSON_NAME}
    if make_pdf:
        write_sector_pdf(out / PDF_NAME, data)
        files["sector_report_pdf"] = PDF_NAME
    return files
