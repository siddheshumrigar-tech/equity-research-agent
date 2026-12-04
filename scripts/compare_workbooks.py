"""Guard for refactors of the Excel writer: build the fixture workbooks, then compare two sets cell by cell.

    python scripts/compare_workbooks.py generate OUT_DIR     # before the change (keep OUT_DIR outside the repository)
    python scripts/compare_workbooks.py generate NEW_DIR     # after the change
    python scripts/compare_workbooks.py compare OUT_DIR NEW_DIR

``generate`` builds, offline from ``tests/fixtures``, one workbook per fixture ticker (TATATECH, ASIANPAINT, TCS,
RELIANCE, MARUTI) without analyst inputs, one with the sample analyst inputs in ``tests/fixtures/agent`` (overrides,
revenue build, SOTP), and the TATATECH final render with its narrative fixture (flag responses). Cached values and
the history file are off, as in the tests. Run both sets on the same day: the workbook carries the build date.

``compare`` searches both directories for ``*.xlsx``; files are matched by relative path. For every pair the script compares,
with openpyxl: sheet order, sheet state and tab colour, dimensions, every cell (value or formula, number format, font,
fill, border, alignment, protection, comment, hyperlink), merged cells, column widths and row heights, freeze panes,
data validations, conditional formats, sheet protection, print settings (area, titles, orientation, paper, fit to
page, margins), charts and images per sheet (count, type, anchor, series references), defined names and the
calculation properties. It then compares the raw parts of the two zip files byte by byte (all but
``docProps/core.xml``, which holds the time of saving) and lists parts that differ.

Exit status 0 when nothing differs, 1 otherwise. No network, no LLM.
"""
from __future__ import annotations

import os
import sys
import zipfile
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
SYMBOLS = ("TATATECH", "ASIANPAINT", "TCS", "RELIANCE", "MARUTI")
MAX_SHOWN = 40
VOLATILE_PARTS = {"docProps/core.xml"}  # created / modified time stamps


def _style(c) -> tuple:
    """Every style attribute of a cell as comparable text (openpyxl style objects have a full repr)."""
    return (c.number_format, repr(c.font), repr(c.fill), repr(c.border), repr(c.alignment), repr(c.protection))


STYLE_PARTS = ("number_format", "font", "fill", "border", "alignment", "protection")


def _comment(c):
    return None if c.comment is None else (c.comment.text, c.comment.author, c.comment.width, c.comment.height)


def _validations(ws) -> list:
    return sorted((str(dv.sqref), dv.type, dv.operator, dv.formula1, dv.formula2, dv.allow_blank, dv.showDropDown,
                   dv.showErrorMessage, dv.showInputMessage, dv.error, dv.errorTitle, dv.prompt, dv.promptTitle,
                   dv.errorStyle) for dv in ws.data_validations.dataValidation)


def _conditional(ws) -> list:
    out = []
    for rng in ws.conditional_formatting:
        for rule in rng.rules:
            dxf = rule.dxf
            out.append((str(rng.sqref), rule.type, rule.operator, tuple(rule.formula or ()), rule.priority,
                        rule.stopIfTrue, repr(dxf.font) if dxf else None, repr(dxf.fill) if dxf else None,
                        repr(dxf.border) if dxf else None, repr(rule.colorScale), repr(rule.dataBar),
                        repr(rule.iconSet)))
    return sorted(out, key=repr)


def _anchor(a) -> tuple:
    out = [type(a).__name__]
    for name in ("_from", "to"):
        m = getattr(a, name, None)
        if m is not None:
            out.append((m.col, m.colOff, m.row, m.rowOff))
    ext = getattr(a, "ext", None)
    if ext is not None:
        out.append((ext.width, ext.height))
    return tuple(out)


def _series(s) -> tuple:
    def ref(x):
        if x is None:
            return None
        for kind in ("numRef", "strRef"):
            r = getattr(x, kind, None)
            if r is not None:
                return r.f
        return repr(x)
    title = None
    if s.tx is not None:
        title = s.tx.strRef.f if s.tx.strRef is not None else s.tx.v
    return (title, ref(s.val), ref(s.cat), ref(getattr(s, "xVal", None)), ref(getattr(s, "yVal", None)))


def _charts(ws) -> list:
    out = []
    for ch in ws._charts:
        # the full serialised chart: type, series, axes, colours, labels, title
        from openpyxl.xml.functions import tostring
        out.append((type(ch).__name__, _anchor(ch.anchor), tuple(_series(s) for s in ch.series),
                    tostring(ch._write())))
    return out


def _images(ws) -> list:
    return [(_anchor(im.anchor), im.width, im.height, im.format) for im in ws._images]


def _print(ws) -> dict:
    ps, pm, po = ws.page_setup, ws.page_margins, ws.print_options
    return {
        "print_area": ws.print_area, "print_title_rows": ws.print_title_rows, "print_title_cols": ws.print_title_cols,
        "orientation": ps.orientation, "paperSize": ps.paperSize, "fitToWidth": ps.fitToWidth,
        "fitToHeight": ps.fitToHeight, "scale": ps.scale, "fitToPage": ws.sheet_properties.pageSetUpPr and
        ws.sheet_properties.pageSetUpPr.fitToPage,
        "margins": (pm.left, pm.right, pm.top, pm.bottom, pm.header, pm.footer),
        "options": (po.horizontalCentered, po.verticalCentered, po.gridLines, po.headings),
        "header_footer": (ws.oddHeader.center.text, ws.oddFooter.center.text, ws.oddHeader.left.text,
                          ws.oddHeader.right.text, ws.oddFooter.left.text, ws.oddFooter.right.text),
        "row_breaks": [b.id for b in ws.row_breaks.brk], "col_breaks": [b.id for b in ws.col_breaks.brk],
    }


def _protection(ws) -> dict:
    p = ws.protection
    return {k: getattr(p, k) for k in ("sheet", "password", "objects", "scenarios", "formatCells", "formatColumns",
                                       "formatRows", "insertColumns", "insertRows", "insertHyperlinks",
                                       "deleteColumns", "deleteRows", "selectLockedCells", "selectUnlockedCells",
                                       "sort", "autoFilter", "pivotTables")}


def _view(ws) -> dict:
    v = ws.sheet_view
    return {"freeze_panes": ws.freeze_panes, "showGridLines": v.showGridLines, "zoomScale": v.zoomScale,
            "tabColor": ws.sheet_properties.tabColor and ws.sheet_properties.tabColor.rgb,
            "state": ws.sheet_state, "dimensions": ws.dimensions,
            "merged": sorted(str(m) for m in ws.merged_cells.ranges),
            "col_dims": sorted((k, d.width, d.hidden, d.outlineLevel) for k, d in ws.column_dimensions.items()),
            "row_dims": sorted((k, d.height, d.hidden, d.outlineLevel) for k, d in ws.row_dimensions.items()),
            "auto_filter": ws.auto_filter.ref}


def _names(wb) -> dict:
    out = {name: (dn.attr_text, dn.localSheetId, dn.hidden) for name, dn in wb.defined_names.items()}
    for ws in wb.worksheets:
        for name, dn in ws.defined_names.items():
            out[f"{ws.title}!{name}"] = (dn.attr_text, dn.localSheetId, dn.hidden)
    return out


def compare_workbooks(ref: Path, new: Path) -> tuple:
    """(list of differences, counts of what was compared)."""
    diffs: list = []
    n = {"sheets": 0, "cells": 0, "formulas": 0, "comments": 0, "validations": 0, "cond_formats": 0, "charts": 0,
         "images": 0, "names": 0, "parts": 0}

    def diff(where, a, b):
        diffs.append(f"{where}: {a!r} != {b!r}")

    wa, wb_ = load_workbook(ref), load_workbook(new)
    if wa.sheetnames != wb_.sheetnames:
        diff("sheet order", wa.sheetnames, wb_.sheetnames)
    if wa.active.title != wb_.active.title:
        diff("active sheet", wa.active.title, wb_.active.title)
    na, nb = _names(wa), _names(wb_)
    n["names"] += len(na)
    if na != nb:
        diff("defined names", na, nb)
    ca, cb = wa.calculation, wb_.calculation
    if repr(ca) != repr(cb):
        diff("calculation properties", repr(ca), repr(cb))
    if repr(wa.security) != repr(wb_.security):
        diff("workbook protection", repr(wa.security), repr(wb_.security))
    for name in wa.sheetnames:
        if name not in wb_.sheetnames:
            continue
        a, b = wa[name], wb_[name]
        n["sheets"] += 1
        for label, fn in (("view", _view), ("print", _print), ("protection", _protection)):
            da, db = fn(a), fn(b)
            for k in da:
                if da[k] != db[k]:
                    diff(f"{name} {label}.{k}", da[k], db[k])
        for label, fn, key in (("data validations", _validations, "validations"),
                               ("conditional formats", _conditional, "cond_formats"), ("charts", _charts, "charts"),
                               ("images", _images, "images")):
            la, lb = fn(a), fn(b)
            n[key] += len(la)
            if len(la) != len(lb):
                diff(f"{name} {label} count", len(la), len(lb))
            for i, (xa, xb) in enumerate(zip(la, lb)):
                if xa != xb:
                    diff(f"{name} {label}[{i}]", xa, xb)
        for r in range(1, max(a.max_row, b.max_row) + 1):
            for c in range(1, max(a.max_column, b.max_column) + 1):
                x, y = a.cell(r, c), b.cell(r, c)
                n["cells"] += 1
                if isinstance(x.value, str) and x.value.startswith("="):
                    n["formulas"] += 1
                if x.value != y.value or x.data_type != y.data_type:
                    diff(f"{name}!{x.coordinate} value", x.value, y.value)
                sa, sb = _style(x), _style(y)
                if sa != sb:
                    for part, pa, pb in zip(STYLE_PARTS, sa, sb):
                        if pa != pb:
                            diff(f"{name}!{x.coordinate} {part}", pa, pb)
                ka, kb = _comment(x), _comment(y)
                n["comments"] += ka is not None
                if ka != kb:
                    diff(f"{name}!{x.coordinate} comment", ka, kb)
                ha = x.hyperlink and (x.hyperlink.target, x.hyperlink.location)
                hb = y.hyperlink and (y.hyperlink.target, y.hyperlink.location)
                if ha != hb:
                    diff(f"{name}!{x.coordinate} hyperlink", ha, hb)
    # raw parts of the package (sheet XML, styles, drawings, charts, form controls, VML, relationships)
    with zipfile.ZipFile(ref) as za, zipfile.ZipFile(new) as zb:
        pa, pb = za.namelist(), zb.namelist()
        if pa != pb:
            diff("package parts", pa, pb)
        for part in pa:
            if part in VOLATILE_PARTS or part not in pb:
                continue
            n["parts"] += 1
            if za.read(part) != zb.read(part):
                diff(f"package part {part}", "bytes differ", "")
    return diffs, n


def generate(out_dir: Path) -> int:
    os.environ["EQUITY_AGENT_NO_HISTORY"] = "1"
    os.environ["EQUITY_AGENT_CACHE_VALUES"] = "0"
    sys.path.insert(0, str(ROOT))
    from equity_agent.checks import high_flags
    from equity_agent.narrative import load_narrative
    from equity_agent.pipeline import analyse, write_outputs

    fixtures, agent = ROOT / "tests" / "fixtures" / "screener", ROOT / "tests" / "fixtures" / "agent"
    for sym in SYMBOLS:
        for variant in ("plain", "inputs", "final"):
            if variant == "final" and sym != "TATATECH":
                continue
            inputs = None if variant == "plain" else agent / f"{sym}_analyst_inputs.json"
            res = analyse(sym, cache_dir=fixtures, offline=True, analyst_inputs_path=inputs)
            if variant == "final":
                res.narrative = load_narrative(agent / "TATATECH_narrative.json", res,
                                               [f.code for f in high_flags(res.flags)])
            res = write_outputs(res, out_dir / f"{sym}_{variant}", make_pdf=False)
            print(f"built {res.xlsx_path}")
    return 0


def main(argv) -> int:
    if len(argv) == 3 and argv[1] == "generate":
        return generate(Path(argv[2]).resolve())
    if len(argv) != 4 or argv[1] != "compare":
        print(__doc__)
        return 2
    ref_dir, new_dir = Path(argv[2]), Path(argv[3])
    files = sorted(p.relative_to(ref_dir) for p in ref_dir.rglob("*.xlsx"))
    new_files = sorted(p.relative_to(new_dir) for p in new_dir.rglob("*.xlsx"))
    bad = 0
    if files != new_files:
        print(f"DIFFERENT FILE SETS: only in reference {sorted(set(files) - set(new_files))}, "
              f"only in new {sorted(set(new_files) - set(files))}")
        bad += 1
    if not files:
        print("no workbooks found")
        return 1
    total: dict = {}
    for rel in files:
        if rel not in new_files:
            continue
        diffs, n = compare_workbooks(ref_dir / rel, new_dir / rel)
        for k, v in n.items():
            total[k] = total.get(k, 0) + v
        counts = ", ".join(f"{v} {k}" for k, v in n.items())
        print(f"{'SAME' if not diffs else 'DIFF'}  {rel}  ({counts})")
        for d in diffs[:MAX_SHOWN]:
            print("    " + d[:300])
        if len(diffs) > MAX_SHOWN:
            print(f"    ... and {len(diffs) - MAX_SHOWN} more")
        bad += bool(diffs)
    print(f"\n{len(files)} workbooks; " + ", ".join(f"{v} {k}" for k, v in total.items()))
    print("RESULT: " + ("IDENTICAL" if not bad else f"{bad} WORKBOOK(S) DIFFER"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
