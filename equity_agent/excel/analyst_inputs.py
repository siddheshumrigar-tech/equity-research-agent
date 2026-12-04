"""Analyst Inputs sheet: the sourced inputs used in this run."""
from __future__ import annotations

from openpyxl.styles import Alignment, Font

from .base import F_NUM, GREY, OVERRIDE_FILL, S_AI, Ctx, _fill, _head_row, _title


def write_analyst_inputs(wb, ctx: Ctx):
    ws = wb.create_sheet(S_AI)
    pal, ai = ctx.palette, ctx.analyst
    _title(ws, f"{ctx.fin.name} - Analyst Inputs",
           "Sourced inputs from <SYMBOL>_analyst_inputs.json written by the host agent. Each changes the model only where "
           "shown (orange cells on the Drivers / Valuation Summary sheets).", pal)
    for col, w in zip("ABCDEF", (34, 16, 18, 16, 50, 90)):
        ws.column_dimensions[col].width = w
    ws.column_dimensions["G"].width = 16
    _head_row(ws, 4, ["Item", "Analyst value", "Unit", "Model value", "Rationale", "Source", "Changes the model"], pal)
    if ai is None:
        ws.cell(5, 1, "None: the model uses only reported data and config/market.json.").font = Font(color=GREY)
        return
    if ai.prepared_by or ai.as_of:
        ws.cell(3, 1, f"Prepared by {ai.prepared_by or 'n/a'} on {ai.as_of or 'n/a'} ({ai.path})").font = Font(size=9, color=GREY)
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
    ws.sheet_view.showGridLines = False
