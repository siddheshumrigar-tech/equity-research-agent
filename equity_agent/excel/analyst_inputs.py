"""Analyst Inputs sheet: the sourced inputs used in this run and primary-source document links."""
from __future__ import annotations

from typing import List

from openpyxl.styles import Alignment, Font

from .base import F_NUM, GREY, OVERRIDE_FILL, S_AI, Ctx, _fill, _head_row, _section, _title

MAX_DOCUMENTS = 25
_DOC_LABELS = {
    "annual_report": "Annual report",
    "concall_transcript": "Earnings call transcript",
    "investor_presentation": "Investor presentation",
    "credit_rating": "Credit rating",
    "announcement": "Exchange announcement",
    "concall_recording": "Concall recording",
    "concall_notes": "Concall notes",
    "announcements_index": "Announcements index",
}


def _select_primary_documents(docs: List[dict], limit: int = MAX_DOCUMENTS) -> List[dict]:
    """Select up to ``limit`` primary-source documents, balancing recent items across key research categories."""
    if len(docs) <= limit:
        return list(docs)
    quotas = (
        ("annual_report", 5),
        ("concall_transcript", 6),
        ("investor_presentation", 5),
        ("credit_rating", 4),
        ("announcement", 5),
    )
    picked_idx = set()
    for kind, quota in quotas:
        matches = [idx for idx, d in enumerate(docs) if d.get("type") == kind]
        for idx in matches[:quota]:
            if len(picked_idx) < limit:
                picked_idx.add(idx)
    if len(picked_idx) < limit:
        for idx in range(len(docs)):
            if idx not in picked_idx:
                picked_idx.add(idx)
                if len(picked_idx) >= limit:
                    break
    return [docs[idx] for idx in sorted(picked_idx)]


def write_company_documents(ws, ctx: Ctx, max_docs: int = MAX_DOCUMENTS) -> None:
    """Append up to ``max_docs`` primary-source Screener documents at the bottom of ``Analyst Inputs``."""
    docs = (getattr(getattr(ctx, "res", None), "documents", None)
            or getattr(ctx, "documents", None)
            or getattr(ctx.fin, "documents", None)
            or [])
    if not docs or "docs_head" in ctx.rows.get(S_AI, {}):
        return
    shown = _select_primary_documents(list(docs), limit=max_docs)
    pal = ctx.palette
    r = ws.max_row + 2
    _section(ws, r, "Primary Source Documents (Screener)", pal, 5)
    r += 1
    ctx.rows.setdefault(S_AI, {})["docs_head"] = r
    _head_row(ws, r, ["Type", "Period / Date", "Title", "Host / Download", "URL"], pal)
    for d in shown:
        r += 1
        kind = str(d.get("type") or "")
        ws.cell(r, 1, _DOC_LABELS.get(kind, kind.replace("_", " ").capitalize()))
        ws.cell(r, 2, str(d.get("period") or d.get("date") or "n/a"))
        ws.cell(r, 3, str(d.get("title") or "")).alignment = Alignment(wrap_text=True)
        host = str(d.get("host") or "")
        access = str(d.get("scripted_download") or "untested")
        ws.cell(r, 4, f"{host} ({access})" if host else access).font = Font(size=9, color=GREY)
        ws.cell(r, 5, str(d.get("url") or "")).font = Font(size=9, color=GREY)
    if len(docs) > len(shown):
        r += 1
        ws.cell(r, 1, f"Showing {len(shown)} of {len(docs)} documents from Screener.in (full list in research_pack.json)").font = Font(
            size=9, italic=True, color=GREY
        )


def write_analyst_inputs(wb, ctx: Ctx):
    ws = wb.create_sheet(S_AI)
    pal, ai = ctx.palette, ctx.analyst
    _title(ws, f"{ctx.fin.name} - Analyst Inputs",
           "Sourced inputs from <SYMBOL>_analyst_inputs.json written by the host agent. Each changes the model only where "
           "shown (orange cells on the Drivers / Valuation Summary sheets).", pal)
    for col, w in zip("ABCDEF", (34, 18, 36, 26, 56, 90)):
        ws.column_dimensions[col].width = w
    ws.column_dimensions["G"].width = 16
    _head_row(ws, 4, ["Item", "Analyst value", "Unit", "Model value", "Rationale", "Source", "Changes the model"], pal)
    if ai is None:
        ws.cell(5, 1, "None: the model uses only reported data and config/market.json.").font = Font(color=GREY)
    else:
        if ai.prepared_by or ai.as_of:
            ws.cell(3, 1, f"Prepared by {ai.prepared_by or 'n/a'} on {ai.as_of or 'n/a'} ({ai.path})").font = Font(
                size=9, color=GREY)
        for i, e in enumerate(ai.entries()):
            r = 5 + i
            ws.cell(r, 1, e["item"])
            c = ws.cell(r, 2, e["value"])
            if isinstance(e["value"], float) and abs(e["value"]) < 5:
                c.number_format = '0.0%'
            elif isinstance(e["value"], float):
                c.number_format = F_NUM
            if e.get("kind", "input") == "input":  # guidance and the pledge are records, not inputs to the model
                c.fill = _fill(OVERRIDE_FILL)
            ws.cell(r, 3, e.get("unit", ""))
            if e["model"] is not None:
                m = ws.cell(r, 4, e["model"])
                m.number_format = '0.0%' if abs(e["model"]) < 5 else '0.0'
            ws.cell(r, 5, e["rationale"]).alignment = Alignment(wrap_text=True)
            ws.cell(r, 6, e["source"]).alignment = Alignment(wrap_text=True)
            ws.cell(r, 7, "yes" if e["changes_model"] else "no (record only)")
    if not getattr(ctx, "consensus", None):
        write_company_documents(ws, ctx)
    ws.sheet_view.showGridLines = False
