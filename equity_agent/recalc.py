"""Recalculate an .xlsx without Excel, and store the results as cached values.

``recalc(path)`` returns ``{(SHEET_UPPER, "B5"): value}`` from LibreOffice headless when ``soffice`` is installed
(closest to Excel), else from the pure-Python ``formulas`` package (tests use it for Excel-vs-Python parity).

``cache_values(path)`` recalculates with LibreOffice and writes each formula's result into the workbook as its cached
value (``<v>``), leaving everything else exactly as openpyxl wrote it: formulas, styles, comments, data validation,
conditional formats, charts, protection, names and print setup. LibreOffice's own re-saved copy is used only as the
source of the values, because a LibreOffice round trip rewrites charts and styles. Excel still recalculates on open
(``fullCalcOnLoad``); the cached values serve viewers that do not calculate (file previews, pandas, mail clients).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Dict, Optional
from xml.sax.saxutils import escape

ERRORS = {"#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A", "#GETTING_DATA"}


def soffice_path() -> Optional[str]:
    for name in ("soffice", "libreoffice"):
        p = shutil.which(name)
        if p:
            return p
    for p in (r"C:\Program Files\LibreOffice\program\soffice.exe", "/usr/bin/soffice",
              "/usr/lib/libreoffice/program/soffice", "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        if Path(p).exists():
            return p
    return None


def _formulas_available() -> bool:
    try:
        import formulas  # noqa: F401
        return True
    except ImportError:
        return False


def available() -> bool:
    return soffice_path() is not None or _formulas_available()


def _read_values(path: Path) -> dict:
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True)
    out = {}
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if c.value is not None:
                    out[(ws.title.upper(), c.coordinate)] = c.value
    return out


def _libreoffice_copy(path: Path, outdir: str) -> Path:
    """LibreOffice-recalculated copy of ``path`` in ``outdir``."""
    subprocess.run([soffice_path(), "--headless", "--calc", "--convert-to", "xlsx", "--outdir", outdir, str(path)],
                   check=True, capture_output=True, timeout=240)
    out = Path(outdir) / path.name
    if not out.exists():
        raise RuntimeError(f"LibreOffice did not convert {path}")
    return out


def recalc(path: str | Path) -> dict:
    path = Path(path)
    if soffice_path():
        with tempfile.TemporaryDirectory() as td:
            return _read_values(_libreoffice_copy(path, td))
    import formulas
    xl = formulas.ExcelModel().loads(str(path)).finish()
    sol = xl.calculate()
    out = {}
    pat = re.compile(r"^'?\[[^\]]+\](.+?)'?!([A-Z]+\d+)$")
    for k, v in sol.items():
        m = pat.match(str(k))
        if not m:
            continue
        try:
            val = v.value[0, 0]
        except Exception:
            continue
        if hasattr(val, "item"):
            val = val.item()
        out[(m.group(1).upper(), m.group(2))] = val
    return out


def _sheet_files(z: zipfile.ZipFile) -> Dict[str, str]:
    """Sheet title -> worksheet part name, from the workbook relationships."""
    wb = z.read("xl/workbook.xml").decode("utf-8")
    rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8")
    targets = {m.group(1): m.group(2) for m in re.finditer(r'<Relationship[^>]*Id="([^"]+)"[^>]*Target="([^"]+)"', rels)}
    targets.update({m.group(2): m.group(1) for m in
                    re.finditer(r'<Relationship[^>]*Target="([^"]+)"[^>]*Id="([^"]+)"', rels)})
    out = {}
    for m in re.finditer(r'<sheet\b[^>]*/>', wb):
        tag = m.group(0)
        name = re.search(r'name="([^"]*)"', tag).group(1)
        rid = re.search(r'r:id="([^"]*)"', tag).group(1)
        t = targets[rid].lstrip("/")
        out[_unescape(name)] = t if t.startswith("xl/") else "xl/" + t
    return out


def _unescape(s: str) -> str:
    return s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'").replace("&amp;", "&")


def _cached(value) -> Optional[tuple]:
    """(cell type attribute or None, text of <v>) for a recalculated value."""
    import datetime as dt

    from openpyxl.utils.datetime import to_excel

    if value is None:
        return None
    if isinstance(value, bool):
        return "b", "1" if value else "0"
    if isinstance(value, (int, float)):
        return None, repr(float(value)) if isinstance(value, float) else str(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return None, repr(float(to_excel(value)))
    s = str(value)
    if s in ERRORS:
        return "e", s
    return "str", escape(s)


_CELL = re.compile(r'<c r="([A-Z]+[0-9]+)"([^>]*)><f>([^<]*)</f><v\s*/>|<c r="([A-Z]+[0-9]+)"([^>]*)><f>([^<]*)</f><v></v>')


def _fill_sheet(xml: str, values: Dict[str, object]) -> str:
    def sub(m):
        ref = m.group(1) or m.group(4)
        attrs = m.group(2) if m.group(1) else m.group(5)
        formula = m.group(3) if m.group(1) else m.group(6)
        cv = _cached(values.get(ref))
        if cv is None:
            return m.group(0)
        t, text = cv
        attrs = re.sub(r'\st="[^"]*"', "", attrs) + (f' t="{t}"' if t else "")
        return f'<c r="{ref}"{attrs}><f>{formula}</f><v>{text}</v>'

    return _CELL.sub(sub, xml)


def cache_values(path: str | Path) -> bool:
    """Store LibreOffice-calculated results as the cached values of every formula cell in ``path`` (in place).
    Returns False (file unchanged) when LibreOffice is not installed."""
    path = Path(path)
    if soffice_path() is None:
        return False
    with tempfile.TemporaryDirectory() as td:
        values = _read_values(_libreoffice_copy(path, td))
        by_sheet: Dict[str, Dict[str, object]] = {}
        for (sheet, ref), v in values.items():
            by_sheet.setdefault(sheet, {})[ref] = v
        tmp = path.with_name(path.name + ".caching")  # same folder, so the final replace is atomic
        with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            parts = {part: title for title, part in _sheet_files(zin).items()}
            for item in zin.infolist():
                data = zin.read(item.filename)
                title = parts.get(item.filename)
                if title is not None:
                    data = _fill_sheet(data.decode("utf-8"), by_sheet.get(title.upper(), {})).encode("utf-8")
                zout.writestr(item, data)
        os.replace(tmp, path)
    return True
