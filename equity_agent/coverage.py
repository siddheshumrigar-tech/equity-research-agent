"""The coverage table: ``coverage.xlsx`` and a one-page ``coverage.pdf`` built from ``coverage.json``.

The list is ranked by expected total return (12-month target upside plus dividend yield). Each row shows the
rating, target, price, upside, the high-severity flags of both families (model and company), what changed since
the ticker's previous report (target, rating, FY1 EPS, from ``history/<SYMBOL>.jsonl``), the management guidance
track record and the track record of past reports. Rejected and failed tickers are listed separately with the
reason. The same per-ticker facts are written back into coverage.json.

This is a view of the per-ticker summaries; it computes no valuation number of its own. It is not part of the
per-company workbook or report.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import List, Optional

from . import batch, guidance_score, history, track_record

XLSX_NAME = "coverage.xlsx"
PDF_NAME = "coverage.pdf"
MAX_FLAGS_PDF = 4


# --------------------------------------------------------------------------- #
# rows
# --------------------------------------------------------------------------- #
def change_since_last_report(output_dir, symbol: str, summary: dict) -> Optional[dict]:
    """Target, rating and FY1 EPS now against the ticker's previous report in the history file (final renders).
    For a draft that is the last report; for a final report, the last one of an earlier valuation date."""
    if not history.enabled():
        return None
    records = history.per_date(history.load(history.history_path(output_dir, symbol)))
    v = summary.get("valuation") or {}
    if summary.get("report_stage") == "final":
        prev = history.previous(records, v.get("valuation_date") or "")
    else:
        prev = records[-1] if records else None
    if prev is None:
        return None
    est = summary.get("estimates") or {}
    fy1 = next(iter(est), None)
    cur = {"estimates": {fy1: est[fy1]} if fy1 else {}, "target": v.get("target_price"), "rating": v.get("rating")}
    rows = {(r["key"], r["year"]): r for r in history.changes(prev, cur)}
    t, r = rows[("target", None)], rows[("rating", None)]
    e = rows.get(("eps", fy1), {})
    out = {"previous_date": prev.get("date"), "target_old": t["old"], "target_new": t["new"],
           "target_change": t["change"], "rating_old": r["old"], "rating_new": r["new"], "rating_change": r["change"],
           "fy1": fy1, "fy1_eps_old": e.get("old"), "fy1_eps_new": e.get("new"), "fy1_eps_change": e.get("change")}
    out["text"] = change_text(out)
    return out


def change_text(ch: Optional[dict]) -> str:
    if not ch:
        return "no earlier report"
    parts = []
    if isinstance(ch.get("target_change"), (int, float)):
        parts.append(f"target {ch['target_change']:+.1%}")
    if ch.get("rating_change") and ch["rating_change"] != "unchanged":
        parts.append(f"{ch['rating_change']} from {ch['rating_old']}")
    else:
        parts.append("rating unchanged")
    if isinstance(ch.get("fy1_eps_change"), (int, float)):
        parts.append(f"{ch['fy1']} EPS {ch['fy1_eps_change']:+.1%}")
    elif ch.get("fy1"):
        parts.append(f"{ch['fy1']} EPS n/a (no earlier estimate)")
    return f"vs {ch['previous_date']}: " + ", ".join(parts)


def _flag_lists(summary: dict):
    """(model codes, company codes, high codes), high-severity first inside each family."""
    flags = [f for f in (summary.get("flags") or []) if isinstance(f, dict)]
    high = [f["code"] for f in flags if f.get("severity") == "high"]

    def fam(name):
        codes = [f["code"] for f in flags if (f.get("category") or "model") == name]
        return [c for c in codes if c in high] + [c for c in codes if c not in high]

    return fam("model"), fam("company"), high


def build_table(output_dir, cov: dict, cache_dir=None) -> dict:
    """``{"ranked": [...], "rejected": [...], "failed": [...], "hit_rates": {...}}`` for the two files."""
    ranked, rejected, failed, records = [], [], [], {}
    for e in cov.get("tickers", []):
        sym = e.get("symbol")
        if e.get("status") == batch.REJECTED:
            rejected.append(e)
            continue
        if e.get("status") != batch.OK:
            failed.append(e)
            continue
        summ = batch.read_summary(output_dir, sym) or {}
        model, company, high = _flag_lists(summ)
        gs = (summ.get("guidance_scoring") or {}).get("track_record")
        tr = track_record.for_ticker(output_dir, cache_dir, sym)
        records[sym] = tr
        ranked.append({
            "symbol": sym, "name": e.get("name"), "sector": e.get("sector"), "rating": e.get("rating"),
            "target": e.get("target"), "price": e.get("price"), "price_date": e.get("price_date"),
            "upside": e.get("upside"), "expected_total_return": e.get("expected_total_return"),
            "report_stage": e.get("report_stage"), "latest_quarter": e.get("latest_quarter"),
            "flags_model": model, "flags_company": company, "high_flags": high,
            "change": change_since_last_report(output_dir, sym, summ),
            "guidance": gs, "guidance_text": guidance_score.one_line(gs),
            "track_record": tr, "track_text": track_record.one_line(tr),
            "what_changed": e.get("what_changed"), "reused": bool(e.get("reused")),
        })
    ranked.sort(key=lambda r: (-(r["expected_total_return"] if isinstance(r["expected_total_return"], (int, float))
                                 else float("-inf")), r["symbol"]))
    for i, r in enumerate(ranked, 1):
        r["rank"] = i
    return {"ranked": ranked, "rejected": rejected, "failed": failed, "hit_rates": track_record.combine(records),
            "generated_at": datetime.now().isoformat(timespec="seconds"), "counts": cov.get("counts") or {},
            "report_stage": cov.get("report_stage", "draft"), "note": cov.get("note") or batch.DRAFT_NOTE}


def _flags_text(codes: List[str], high: List[str], limit: Optional[int] = None) -> str:
    """High-severity codes marked with '!'; with ``limit`` only that many are shown, then '+n'."""
    marked = [f"{c}!" if c in high else c for c in codes]
    if limit is not None and len(marked) > limit:
        return ", ".join(marked[:limit]) + f" +{len(marked) - limit}"
    return ", ".join(marked)


def _reason(e: dict) -> str:
    return f"exit {e.get('exit_code')} ({e.get('error_type') or e.get('exit_name')}): {e.get('message') or ''}".strip()


# --------------------------------------------------------------------------- #
# Excel
# --------------------------------------------------------------------------- #
XLSX_COLUMNS = (
    ("Rank", 6, "0"), ("Symbol", 13, None), ("Company", 30, None), ("Rating", 9, None),
    ("Target (₹)", 12, "#,##0.00"), ("Price (₹)", 12, "#,##0.00"), ("Upside", 9, "0.0%"),
    ("Expected total return", 12, "0.0%"), ("Stage", 8, None), ("Latest quarter", 12, None),
    ("Model flags (! = high)", 34, None), ("Company flags (! = high)", 34, None),
    ("Previous report", 13, None), ("Previous target (₹)", 12, "#,##0.00"), ("Target change", 10, "0.0%"),
    ("Previous rating", 10, None), ("Rating change", 11, None), ("FY1", 8, None), ("Previous FY1 EPS", 11, "#,##0.00"),
    ("FY1 EPS", 10, "#,##0.00"), ("FY1 EPS change", 10, "0.0%"),
    ("Guidance scored", 9, "0"), ("Met", 6, "0"), ("Beaten", 7, "0"), ("Missed", 7, "0"), ("Not scored", 8, "0"),
    ("Avg miss (pp)", 9, "0.0"), ("Avg miss (₹ Cr metrics)", 10, "0.0%"),
    ("Past reports", 8, "0"), ("Direction right", 9, "0"), ("Hit rate", 8, "0%"), ("Last report return", 10, "0.0%"),
)


def _xlsx_row(r: dict) -> list:
    ch, gs, tr = r.get("change") or {}, r.get("guidance") or {}, r.get("track_record") or {}
    done = [x for x in tr.get("reports", []) if x.get("return_since") is not None]
    return [r["rank"], r["symbol"], r.get("name"), r.get("rating"), r.get("target"), r.get("price"), r.get("upside"),
            r.get("expected_total_return"), (r.get("report_stage") or "").upper(), r.get("latest_quarter"),
            _flags_text(r["flags_model"], r["high_flags"]), _flags_text(r["flags_company"], r["high_flags"]),
            ch.get("previous_date"), ch.get("target_old"), ch.get("target_change"), ch.get("rating_old"),
            ch.get("rating_change"), ch.get("fy1"), ch.get("fy1_eps_old"), ch.get("fy1_eps_new"),
            ch.get("fy1_eps_change"),
            gs.get("scored"), gs.get("met"), gs.get("beaten"), gs.get("missed"), gs.get("not_scored"),
            (gs["average_miss_pp"] * 100 if gs.get("average_miss_pp") is not None else None),
            gs.get("average_miss_pct"),
            len(tr.get("reports", [])) or None, tr.get("matched") if tr.get("evaluated") else None,
            tr.get("hit_rate"), done[-1]["return_since"] if done else None]


def write_xlsx(path, table: dict) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    from .report.styles import INK, RATING_COLOURS, SHADE

    wb = Workbook()
    ws = wb.active
    ws.title = "Coverage"
    bold, muted = Font(bold=True, color=INK), Font(italic=True, color="6B7280")
    head_fill = PatternFill("solid", fgColor=SHADE)
    rule = Border(bottom=Side(style="thin", color="6B7280"))
    c = table["counts"]
    ws["A1"] = "Coverage table: ranked by expected total return"
    ws["A1"].font = Font(bold=True, size=14, color=INK)
    ws["A2"] = (f"Generated {table['generated_at']}. {c.get('total', 0)} ticker(s): {c.get('ok', 0)} ok, "
                f"{c.get('rejected', 0)} rejected, {c.get('failed', 0)} failed. Report stage: "
                f"{str(table['report_stage']).upper()}.")
    ws["A3"] = table["note"]
    ws["A3"].font = muted
    head = 5
    for j, (title, width, _) in enumerate(XLSX_COLUMNS, 1):
        cell = ws.cell(row=head, column=j, value=title)
        cell.font, cell.fill, cell.border = bold, head_fill, rule
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="left" if j in (2, 3) else "center")
        ws.column_dimensions[get_column_letter(j)].width = width
    ws.row_dimensions[head].height = 32
    row = head
    for r in table["ranked"]:
        row += 1
        for j, value in enumerate(_xlsx_row(r), 1):
            cell = ws.cell(row=row, column=j, value=value)
            fmt = XLSX_COLUMNS[j - 1][2]
            if fmt and isinstance(value, (int, float)):
                cell.number_format = fmt
            if XLSX_COLUMNS[j - 1][0].endswith("flags (! = high)"):
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        rating = ws.cell(row=row, column=4)
        rating.font = Font(bold=True, color=RATING_COLOURS.get(str(r.get("rating")), INK))
    last = row
    ws.freeze_panes = ws.cell(row=head + 1, column=3)
    if last > head:
        ws.auto_filter.ref = f"A{head}:{get_column_letter(len(XLSX_COLUMNS))}{last}"
    row += 2
    for title, items in (("Rejected (a clean answer: not covered)", table["rejected"]),
                         ("Failed (run again)", table["failed"])):
        ws.cell(row=row, column=1, value=title).font = bold
        row += 1
        for j, h in enumerate(("Symbol", "Exit code", "Error", "Reason"), 1):
            cell = ws.cell(row=row, column=j + 1 if j > 1 else 1, value=h)
            cell.font, cell.fill = bold, head_fill
        for e in items or [None]:
            row += 1
            if e is None:
                ws.cell(row=row, column=1, value="none").font = muted
                continue
            ws.cell(row=row, column=1, value=e.get("symbol"))
            ws.cell(row=row, column=3, value=e.get("exit_code"))
            ws.cell(row=row, column=4, value=e.get("error_type") or e.get("exit_name"))
            ws.cell(row=row, column=5, value=e.get("message"))
        row += 2
    hr = table.get("hit_rates") or {}
    ws.cell(row=row, column=1, value="Track record of past reports: hit rate by rating").font = bold
    row += 1
    for j, h in enumerate(("Rating", "Reports", "Direction right", "Hit rate", "Average return since")):
        cell = ws.cell(row=row, column=(1, 3, 4, 5, 6)[j], value=h)
        cell.font, cell.fill = bold, head_fill
    for rating, b in list((hr.get("by_rating") or {}).items()) + (
            [("All", {"reports": hr["evaluated"], "matched": hr["matched"], "hit_rate": hr["hit_rate"],
                      "average_return": None})] if hr.get("evaluated") else []):
        row += 1
        ws.cell(row=row, column=1, value=rating)
        ws.cell(row=row, column=3, value=b["reports"])
        ws.cell(row=row, column=4, value=b["matched"])
        ws.cell(row=row, column=5, value=b["hit_rate"]).number_format = "0%"
        if b.get("average_return") is not None:
            ws.cell(row=row, column=6, value=b["average_return"]).number_format = "0.0%"
    if not hr.get("evaluated"):
        row += 1
        ws.cell(row=row, column=1, value="no past reports old enough to evaluate").font = muted
    row += 2
    ws.cell(row=row, column=1, value=(
        "Expected total return = upside to the 12-month target + dividend yield. Changes compare with the previous "
        "final report in history/<SYMBOL>.jsonl. Guidance is scored against reported Screener figures only. Track "
        "record: price return from each report's price to the latest cached close; direction right = BUY / ADD "
        "followed by a rise, REDUCE / SELL by a fall. Educational research, not investment advice.")).font = muted
    ws.sheet_view.showGridLines = False
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    path = Path(path)
    wb.save(path)
    return path


# --------------------------------------------------------------------------- #
# PDF (one page, landscape A4)
# --------------------------------------------------------------------------- #
def write_pdf(path, table: dict) -> Path:
    from xml.sax.saxutils import escape

    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.platypus import KeepInFrame, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from .brand import Palette
    from .report.styles import MARGIN, RATING_COLOURS, Theme, data_table, fmt_num, fmt_pct

    theme = Theme(Palette(primary="1F3A5F", dark="14263F", light="E8EEF5", card_bg="F3F4F6", source="coverage"))
    st = theme.st
    page_w, page_h = landscape(A4)
    width, height = page_w - 2 * MARGIN, page_h - 2 * MARGIN
    inner = width - 12  # the frame's own padding

    def P(text, style="tdl"):
        return Paragraph(escape(str(text if text not in (None, "") else "-")), st[style])

    c = table["counts"]
    story = [Paragraph("Coverage table", st["headline"]),
             Paragraph(escape(f"Ranked by expected total return. {c.get('total', 0)} ticker(s): {c.get('ok', 0)} ok, "
                              f"{c.get('rejected', 0)} rejected, {c.get('failed', 0)} failed. Generated "
                              f"{table['generated_at'][:16].replace('T', ' ')}. Report stage: "
                              f"{str(table['report_stage']).upper()}: these are unattended drafts; a final report "
                              f"needs a narrative and --render."), st["bodyl"]),
             Spacer(1, 4)]
    heads = [("#", "th"), ("Symbol", "thl"), ("Rating", "thl"), ("Target", "th"), ("Price", "th"), ("Upside", "th"),
             ("Exp. return", "th"), ("Model flags", "thl"), ("Company flags", "thl"), ("Since previous report", "thl"),
             ("Guidance record", "thl"), ("Past reports", "thl")]
    shares = (0.025, 0.08, 0.055, 0.06, 0.06, 0.055, 0.06, 0.14, 0.125, 0.14, 0.11, 0.09)
    rows = [[Paragraph(h, st[s]) for h, s in heads]]
    for r in table["ranked"]:
        colour = RATING_COLOURS.get(str(r.get("rating")), "1F2937")
        rows.append([
            P(r["rank"], "td"), P(r["symbol"], "tdlb"),
            Paragraph(f'<font color="#{colour}"><b>{escape(str(r.get("rating") or "-"))}</b></font>', st["tdl"]),
            P(fmt_num(r.get("target"), 0), "td"), P(fmt_num(r.get("price"), 0), "td"),
            P(fmt_pct(r.get("upside"), 1, signed=True), "td"),
            P(fmt_pct(r.get("expected_total_return"), 1, signed=True), "tdb"),
            P(_key_flags(r["flags_model"], r["high_flags"])), P(_key_flags(r["flags_company"], r["high_flags"])),
            P((r.get("change") or {}).get("text") or "no earlier report"),
            P(r.get("guidance_text") or "none recorded"), P(r.get("track_text") or "none"),
        ])
    if len(rows) > 1:
        story.append(data_table(theme, rows, [inner * s for s in shares], zebra=True))
    else:
        story.append(Paragraph("No ticker produced a result.", st["bodyl"]))
    for title, items in (("Rejected (a clean answer: not covered)", table["rejected"]),
                         ("Failed (run again)", table["failed"])):
        if not items:
            continue
        story += [Spacer(1, 6), Paragraph(title, st["h2"])]
        body = [[Paragraph("Symbol", st["thl"]), Paragraph("Reason", st["thl"])]]
        body += [[P(e.get("symbol"), "tdlb"), P(_reason(e)[:400])] for e in items]
        story.append(data_table(theme, body, [inner * 0.12, inner * 0.88]))
    hr = table.get("hit_rates") or {}
    if hr.get("evaluated"):
        parts = [f"{rating}: {b['matched']} of {b['reports']} right (average return {b['average_return']:+.1%})"
                 for rating, b in hr["by_rating"].items()]
        story += [Spacer(1, 6), Paragraph(escape(
            f"Track record of past reports, direction right by rating: {'; '.join(parts)}. Overall "
            f"{hr['matched']} of {hr['evaluated']} ({hr['hit_rate']:.0%})."), st["bodyl"])]
    story += [Spacer(1, 5), Paragraph(escape(
        "Flags: high-severity codes (marked !); '+n' = more of them; a count alone = lower-severity flags only. "
        "Expected return = upside to the 12-month target + dividend yield. 'Since previous report' compares with "
        "the last final report in the history file. Guidance is scored against reported Screener figures only. "
        "Past reports: price return since each report; right = BUY / ADD followed by a rise, REDUCE / SELL by a "
        "fall. Data: Screener.in and yfinance. Educational research, not investment advice."), st["small"])]
    # fixed-width blocks, left-aligned, so the text and the tables scale together when the page is shrunk to fit
    fixed = []
    for item in story:
        if isinstance(item, Paragraph):
            item = Table([[item]], colWidths=[inner],
                         style=TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                                           ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
        if isinstance(item, Table):
            item.hAlign = "LEFT"
        fixed.append(item)
    story = fixed
    doc = SimpleDocTemplate(str(path), pagesize=landscape(A4), leftMargin=MARGIN, rightMargin=MARGIN,
                            topMargin=MARGIN, bottomMargin=MARGIN, title="Coverage table",
                            author="Equity Research Agent")
    # one page whatever the length of the list: the whole table is scaled down to fit when it is too tall
    doc.build([KeepInFrame(width - 12, height - 12, story, mode="shrink")])
    return Path(path)


def _key_flags(codes: List[str], high: List[str]) -> str:
    """The PDF cell of one flag family: its high-severity codes, or how many lower-severity flags it has."""
    key = [c for c in codes if c in high]
    if key:
        return _flags_text(key, high, MAX_FLAGS_PDF)
    return f"{len(codes)} lower" if codes else "none"


# --------------------------------------------------------------------------- #
def write_coverage_tables(output_dir, cov: Optional[dict] = None, cache_dir=None, make_pdf: bool = True) -> dict:
    """Write coverage.xlsx (and coverage.pdf), add the per-ticker change, guidance and track-record facts to
    coverage.json, and return the updated coverage dict."""
    out = Path(output_dir)
    cov = cov if cov is not None else batch.load_coverage(out)
    if cov is None:
        raise FileNotFoundError(f"No readable {batch.COVERAGE_FILE} in {out}; run a batch first.")
    table = build_table(out, cov, cache_dir)
    by = {r["symbol"]: r for r in table["ranked"]}
    for e in cov["tickers"]:
        r = by.get(e.get("symbol"))
        if r is None:
            continue
        e["rank"] = r["rank"]
        e["change_since_last_report"] = r["change"]
        e["guidance_track_record"] = r["guidance"]
        tr = r["track_record"]
        e["track_record"] = ({k: tr[k] for k in ("evaluated", "matched", "hit_rate", "by_rating", "as_of",
                                                 "price_basis", "reports")} if tr else None)
    cov["ranking"] = [r["symbol"] for r in table["ranked"]]
    cov["hit_rates"] = table["hit_rates"]
    files = dict(cov.get("files") or {}, coverage=batch.COVERAGE_FILE)
    write_xlsx(out / XLSX_NAME, table)
    files["coverage_xlsx"] = XLSX_NAME
    if make_pdf:
        write_pdf(out / PDF_NAME, table)
        files["coverage_pdf"] = PDF_NAME
    else:
        files.pop("coverage_pdf", None)
    cov["files"] = files
    batch.save_coverage(out, cov)
    return cov
