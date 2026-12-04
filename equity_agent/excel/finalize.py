"""Workbook hygiene, run last: number formats without negative zero (``safe_format``), sheet protection, print setup
and defined names."""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from openpyxl.utils import get_column_letter

from .base import S_DASH, S_DCF, Ctx, q
from .dcf import DCF_ROWS


def _split_sections(fmt: str) -> List[str]:
    out, cur, in_q = [], "", False
    for ch in fmt:
        if ch == '"':
            in_q = not in_q
        if ch == ";" and not in_q:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return out + [cur]


def _unquoted(sec: str) -> str:
    return re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", sec)


def is_date_format(fmt: str) -> bool:
    return fmt != "General" and bool(re.search(r"[dmyhs]", _unquoted(fmt), re.I))


def _zero_text(sec: str) -> str:
    """How zero looks in a format section (no sign): quoted text kept, the number pattern as 0 with its decimals."""
    out, i = "", 0
    while i < len(sec):
        ch = sec[i]
        if ch == '"':
            j = sec.index('"', i + 1)
            out += sec[i + 1:j]
            i = j + 1
        elif ch == "\\":
            out += sec[i + 1:i + 2]
            i += 2
        elif ch == "_":
            out += " "
            i += 2
        elif ch == "*":
            i += 2
        elif ch == "[":
            i = sec.index("]", i) + 1
        elif ch in "#0?,.":
            m = re.match(r"[#0?,]*(\.([0#?]+))?", sec[i:])
            dec = len(m.group(2) or "")
            out += "0" + ("." + "0" * dec if dec else "")
            i += max(1, m.end())
        elif ch == "+":
            i += 1
        else:
            out += ch
            i += 1
    return out


def safe_format(fmt: str) -> str:
    """A number format that shows no negative zero in Excel: values that round to zero at the shown precision display
    as an unsigned zero (a literal), positives and negatives as before. Excel adds a minus sign to a negative value
    in every section whose condition is not strictly negative (the else section too), so the negatives that round
    away from zero take a [<=-h] section with an explicit '-' or parentheses, the small negatives a [<0] literal and
    everything else the positive pattern (checked in Excel, tests/test_workbook_hygiene.py). LibreOffice adds its
    own minus in the first section, so it shows those negatives with two signs."""
    if not fmt or fmt == "General" or "@" in fmt or fmt.startswith(("[>=", "[<=-")) or is_date_format(fmt):
        return fmt
    secs = _split_sections(fmt)
    pos = secs[0]
    m = re.search(r"\.([0#?]+)", _unquoted(pos))
    dec = len(m.group(1)) if m else 0
    h = 0.5 * 10 ** -dec / (100 if "%" in _unquoted(pos) else 1)
    hs = f"{h:.12f}".rstrip("0").rstrip(".")
    neg = secs[1] if len(secs) > 1 and secs[1] else pos
    if "-" not in _unquoted(neg) and "(" not in _unquoted(neg):
        neg = "-" + neg
    return f'[<=-{hs}]{neg};[<0]"{_zero_text(pos)}";{pos}'


NAMED_RANGES = ("Scenario", "SelectedYear", "WACC", "g", "Target", "Shares")
EMU_PER_PT = 12700


def _drawing_end(ws, drawing):
    """Last (column, row), 1-based, that a chart or image covers: the end cell of a two-cell anchor, else the start
    cell plus the drawing's size over the column widths (about 5.25 pt per character) and row heights (15 pt
    default). A cell-string anchor (not yet written) uses the chart size in cm or the image size in px."""
    anchor = drawing.anchor
    if isinstance(anchor, str):
        from openpyxl.utils.cell import coordinate_from_string, column_index_from_string
        letters, row = coordinate_from_string(anchor)
        col = column_index_from_string(letters)
        if hasattr(drawing, "series") or hasattr(drawing, "plot_area"):  # chart: width / height in cm
            w, h = drawing.width / 2.54 * 72, drawing.height / 2.54 * 72
        else:  # image: px at 96 dpi
            w, h = (drawing.width or 0) * 0.75, (drawing.height or 0) * 0.75
    else:
        to = getattr(anchor, "to", None)
        if to is not None:
            return to.col + 1, to.row + 1
        start, ext = getattr(anchor, "_from", None), getattr(anchor, "ext", None)
        if start is None:
            return None
        col, row = start.col + 1, start.row + 1
        if ext is None:
            return col, row
        w, h = ext.width / EMU_PER_PT, ext.height / EMU_PER_PT
    while w > 0:
        dim = ws.column_dimensions.get(get_column_letter(col))
        w -= ((dim.width if dim is not None and dim.width else 8.43) * 5.25)
        col += 1 if w > 0 else 0
    while h > 0:
        dim = ws.row_dimensions.get(row)
        h -= (dim.height if dim is not None and dim.height else 15.0)
        row += 1 if h > 0 else 0
    return col, row


def _finalize(wb, ctx: Ctx, names: Optional[Dict[str, str]] = None):
    """Formats without negative zero; every sheet protected without a password (input cells unlocked, columns and
    rows can still be resized); print areas, landscape A4 fitted to the page width with the frozen rows / columns as
    print titles (the Dashboard on one page); workbook names for the main inputs and results (``names``: the
    defined names of another workbook layout, e.g. the lender workbook; default: the industrial ``NAMED_RANGES``)."""
    from openpyxl.workbook.defined_name import DefinedName

    cache: Dict[str, str] = {}
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                f = c.number_format
                if c.value is not None and f and f != "General":
                    if f not in cache:
                        cache[f] = safe_format(f)
                    if cache[f] != f:
                        c.number_format = cache[f]
        ws.protection.sheet = True
        ws.protection.formatColumns = False
        ws.protection.formatRows = False
        last_col, last_row = max(1, ws.max_column), max(1, ws.max_row)
        for d in list(ws._charts) + list(ws._images):  # Excel prints only the print area: include the drawings
            end = _drawing_end(ws, d)
            if end is not None:
                last_col, last_row = max(last_col, end[0]), max(last_row, end[1])
        ws.print_area = f"A1:{get_column_letter(last_col)}{last_row}"
        ws.page_setup.orientation = "landscape"
        ws.page_setup.paperSize = ws.PAPERSIZE_A4
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 1 if ws.title == S_DASH else 0
        fp = ws.freeze_panes
        if fp and ws.title != S_DASH:
            m = re.match(r"([A-Z]+)(\d+)", fp)
            col, row_ = m.group(1), int(m.group(2))
            if row_ > 1:
                ws.print_title_rows = f"1:{row_ - 1}"
            if col != "A":
                ws.print_title_cols = f"A:{get_column_letter(max(1, ws[col + '1'].column - 1))}"
    if names is not None:
        for name, ref in names.items():
            wb.defined_names[name] = DefinedName(name, attr_text=ref)
        return
    names = {"Scenario": "Drivers!$C$4", "SelectedYear": f"{S_DASH}!$E$6",
             "WACC": f"{q(S_DCF)}!$C${DCF_ROWS['wacc']}", "g": f"{q(S_DCF)}!$C${DCF_ROWS['g']}",
             "Target": ctx.refs["target"], "Shares": ctx.drv["shares"]}
    for name in NAMED_RANGES:
        wb.defined_names[name] = DefinedName(name, attr_text=names[name])
