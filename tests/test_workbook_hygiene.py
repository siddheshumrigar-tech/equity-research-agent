"""Task 15: formula integrity and workbook hygiene (inputs, protection, names, print setup, formats, cached values)."""
import re
import zipfile

import openpyxl
import pytest
from openpyxl.cell.cell import MergedCell

from equity_agent import excel_writer as xw
from equity_agent import recalc as erecalc


@pytest.fixture(scope="module")
def wb(built_tata):
    return openpyxl.load_workbook(built_tata.xlsx_path)


def _formulas(wb):
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith("="):
                    yield ws, c


def _iferror_fallbacks(formula: str):
    """The last top-level argument of every IFERROR( ... ) in ``formula``."""
    out, i = [], 0
    while True:
        i = formula.find("IFERROR(", i)
        if i < 0:
            return out
        j, depth, last, in_str = i + len("IFERROR("), 1, None, False
        start = j
        while j < len(formula) and depth:
            ch = formula[j]
            if ch == '"':
                in_str = not in_str
            elif not in_str and ch == "(":
                depth += 1
            elif not in_str and ch == ")":
                depth -= 1
            elif not in_str and ch == "," and depth == 1:
                last = j
            j += 1
        out.append(formula[(last if last is not None else start) + 1:j - 1].strip())
        i += 1


def test_iferror_parser():
    assert _iferror_fallbacks('=IFERROR(A1/B1,0)+IFERROR(MAX(1,2),NA())') == ["0", "NA()"]
    assert _iferror_fallbacks('=IFERROR(IF(A1,",",1),"n/a")') == ['"n/a"']


def test_no_iferror_zero(wb):
    bad = [(ws.title, c.coordinate, c.value) for ws, c in _formulas(wb)
           if any(f in ("0", "0.0") for f in _iferror_fallbacks(c.value))]
    assert not bad, bad[:5]


def test_glide_base_wrapped_in_n(wb):
    ws = wb["Drivers"]
    labels = {ws.cell(r, 1).value: r for r in range(7, 40) if ws.cell(r, 1).value}
    r = next(v for k, v in labels.items() if str(k).startswith("Receivable days"))
    f = ws.cell(r, xw.YEAR_COL0).value
    assert f.startswith("=N('Working Capital'!"), f


def test_no_literal_spreads_or_thresholds(wb):
    """The WACC - g spread, rating thresholds, the P/E share band, the peer multiple range and stale tolerance are
    input cells, not literals in formulas."""
    pats = [r"[-+]0\.01\b", r">=0\.15", r">=0\.05", r">=-0\.05", r"0\.67", r"<1\.5\)", r"<100\.0", r"<0\.01,"]
    bad = [(ws.title, c.coordinate, c.value) for ws, c in _formulas(wb)
           for p in pats if re.search(p, re.sub(r'"[^"]*"', "", c.value))]
    assert not bad, bad[:5]


def test_constant_inputs_on_drivers(wb, built_tata, res_tata):
    ws = wb["Drivers"]
    labels = {str(ws.cell(r, 1).value): r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value}
    spread = next(r for k, r in labels.items() if k.startswith("Minimum WACC - terminal growth spread"))
    assert ws.cell(spread, 3).value == pytest.approx(res_tata.cfg.get("min_wacc_g_spread", 0.01))
    th = [r for k, r in labels.items() if k.startswith("Rating threshold")]
    assert [ws.cell(r, 3).value for r in th] == [t for t, _ in res_tata.cfg["rating_thresholds"]]
    rating = wb["Valuation Summary"]
    f = next(c.value for row in rating.iter_rows() for c in row
             if isinstance(c.value, str) and c.value.startswith('=IF(') and '"BUY"' in c.value)
    assert f"Drivers!$C${th[0]}" in f
    fade = next(r for k, r in labels.items() if k.startswith("Fade years"))
    assert "read-only" in ws.cell(fade, 1).value
    assert ws.cell(fade, 3).protection.locked


def test_python_reads_min_spread():
    from equity_agent.config import with_defaults
    from equity_agent.valuation import scenario_rates
    cfg = with_defaults({})
    assert cfg["min_wacc_g_spread"] == pytest.approx(0.01)
    cfg["min_wacc_g_spread"] = 0.02
    w, g = scenario_rates(0.10, 0.095, 0.07, "base", cfg)
    assert g == pytest.approx(0.08)


def _is_input(c) -> bool:
    fill = (c.fill.start_color.rgb or "")[-6:] if c.fill is not None and c.fill.fill_type == "solid" else ""
    return fill in (xw.INPUT_FILL, xw.OVERRIDE_FILL) and (c.font.color is not None and
                                                         (c.font.color.rgb or "")[-6:] == xw.BLUE)


def test_protection_and_one_input_style(wb):
    unlocked = []
    for ws in wb.worksheets:
        assert ws.protection.sheet, ws.title
        assert not ws.protection.password, ws.title
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c, MergedCell):
                    continue
                if not c.protection.locked:
                    unlocked.append(c)
                    assert _is_input(c), (ws.title, c.coordinate)
                elif c.fill is not None and c.fill.fill_type == "solid" and \
                        (c.fill.start_color.rgb or "")[-6:] == xw.INPUT_FILL:
                    pytest.fail(f"input-styled cell is locked: {ws.title}!{c.coordinate}")
    where = {(c.parent.title, c.coordinate) for c in unlocked}
    assert ("Drivers", "C4") in where
    assert ("Dashboard", "E6") in where
    d = wb["Drivers"]
    rf = next(r for r in range(1, d.max_row + 1) if d.cell(r, 1).value == "Risk-free rate (INR)")
    assert ("Drivers", f"C{rf}") in where
    assert any(t == "Checks" for t, _ in where)  # check limits are inputs


def test_named_ranges(wb):
    names = {n: wb.defined_names[n].attr_text for n in ("Scenario", "SelectedYear", "WACC", "g", "Target", "Shares")}
    assert names["Scenario"] == "Drivers!$C$4"
    assert names["SelectedYear"] == "Dashboard!$E$6"
    assert names["WACC"].startswith("'DCF Valuation'!$C$")
    assert names["Target"].startswith("'Valuation Summary'!$C$")
    assert names["Shares"].startswith("Drivers!$C$")


def test_print_setup(wb):
    for ws in wb.worksheets:
        assert ws.print_area, ws.title
        assert ws.page_setup.orientation == "landscape", ws.title
        assert ws.sheet_properties.pageSetUpPr.fitToPage, ws.title
        if ws.freeze_panes and ws.freeze_panes[1:] not in ("1", ""):
            assert ws.print_title_rows, ws.title
    dash = wb["Dashboard"]
    assert dash.page_setup.fitToWidth == 1 and dash.page_setup.fitToHeight == 1


def test_print_area_covers_charts_and_images(wb):
    """Excel prints only the print area, so charts that reach past the last used column must widen it."""
    from openpyxl.utils import range_boundaries
    for ws in wb.worksheets:
        drawings = list(ws._charts) + list(ws._images)
        if not drawings:
            continue
        _, _, max_col, max_row = range_boundaries(ws.print_area.split(",")[0].split("!")[-1].replace("$", ""))
        for d in drawings:
            a = d.anchor
            end = getattr(a, "to", None) or a._from
            assert end.col + 1 <= max_col and end.row + 1 <= max_row, (ws.title, end.col, end.row, ws.print_area)


def test_units_in_headers(wb):
    skip = {"Cover Page", "Dashboard", "Dashboard_Calc", "Analyst Inputs"}
    for ws in wb.worksheets:
        if ws.title in skip:
            continue
        top = " ".join(str(ws.cell(r, c).value) for r in range(1, 7) for c in range(1, 8) if ws.cell(r, c).value)
        assert "₹ Cr" in top, ws.title


def test_long_labels_moved_to_comments(wb):
    for name in ("Income Statement", "Balance Sheet", "Cash Flow", "PP&E Schedule", "Schedules", "DCF Valuation"):
        ws = wb[name]
        width = ws.column_dimensions["A"].width
        for r in range(5, ws.max_row + 1):
            v = ws.cell(r, 1).value
            has_data = ws.cell(r, 2).value is not None or ws.cell(r, 3).value is not None
            if isinstance(v, str) and not v.startswith("=") and has_data:  # headings may overflow empty cells
                assert len(v) <= xw.LABEL_MAX, (name, r, v)
        assert width >= xw.LABEL_MAX
    ws = wb["Income Statement"]
    r = next(r for r in range(5, 40) if str(ws.cell(r, 1).value).startswith("Reported EPS"))
    assert ws.cell(r, 1).value == "Reported EPS (₹)"
    assert "attributable profit / current shares" in ws.cell(r, 1).comment.text


def test_number_formats_avoid_negative_zero(wb):
    seen = set()
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                f = c.number_format
                if f and f != "General" and isinstance(c.value, (int, float, str)) and not xw.is_date_format(f):
                    seen.add(f)
                    assert xw.safe_format(f) == f, (ws.title, c.coordinate, f)
    assert any(f.startswith("[<=-") for f in seen)


def test_safe_format_unit():
    # Excel adds a minus sign to a negative value in any section whose condition is not strictly negative (the
    # else section included), so small negatives go in a [<0] section and the rest of the negatives in [<=-h]
    assert xw.safe_format("0.0%") == '[<=-0.0005]-0.0%;[<0]"0.0%";0.0%'
    assert xw.safe_format("#,##0;(#,##0);0") == '[<=-0.5](#,##0);[<0]"0";#,##0'
    assert xw.safe_format('0.00"x"') == '[<=-0.005]-0.00"x";[<0]"0.00x";0.00"x"'
    assert xw.safe_format("+0.0%;-0.0%;0.0%") == '[<=-0.0005]-0.0%;[<0]"0.0%";+0.0%'
    assert xw.safe_format("dd-mmm-yyyy") == "dd-mmm-yyyy"
    assert xw.safe_format(xw.safe_format("0.0%")) == xw.safe_format("0.0%")


RENDER_FMTS = ["0.0%", "#,##0;(#,##0);0", "#,##0.0;(#,##0.0);0.0", "#,##0.00", '"₹ "#,##0.00', '0.00"x"', "0%", "0.00",
               "+0.0%;-0.0%;0.0%"]
RENDER_VALS = [-0.0003, -0.00004, 0.0003, -2.5, 3.25, 0]
# What Excel shows for each value (rows) in each format (columns)
EXCEL_TEXT = [
    ["0.0%", "0", "0.0", "0.00", "₹ 0.00", "0.00x", "0%", "0.00", "0.0%"],
    ["0.0%", "0", "0.0", "0.00", "₹ 0.00", "0.00x", "0%", "0.00", "0.0%"],
    ["0.0%", "0", "0.0", "0.00", "₹ 0.00", "0.00x", "0%", "0.00", "+0.0%"],
    ["-250.0%", "(3)", "(2.5)", "-2.50", "-₹ 2.50", "-2.50x", "-250%", "-2.50", "-250.0%"],
    ["325.0%", "3", "3.3", "3.25", "₹ 3.25", "3.25x", "325%", "3.25", "+325.0%"],
    ["0.0%", "0", "0.0", "0.00", "₹ 0.00", "0.00x", "0%", "0.00", "+0.0%"],
]


def _render_book(path):
    book = openpyxl.Workbook()
    ws = book.active
    for j, f in enumerate(RENDER_FMTS):
        for i, v in enumerate(RENDER_VALS):
            ws.cell(i + 1, j + 1, f"={v}*1").number_format = xw.safe_format(f)
    book.save(path)


def _excel():
    try:
        import win32com.client
        return win32com.client.DispatchEx("Excel.Application")
    except Exception:  # no pywin32 or no Excel
        return None


@pytest.mark.skipif(erecalc.soffice_path() is None, reason="LibreOffice not installed")
def test_safe_formats_render_without_negative_zero_libreoffice(tmp_path):
    """LibreOffice shows no negative zero either (it adds its own minus sign in the first section, so its
    negatives read "--2.50"; the workbook is formatted for Excel)."""
    import subprocess
    p = tmp_path / "f.xlsx"
    _render_book(p)
    subprocess.run([erecalc.soffice_path(), "--headless", "--convert-to",
                    "csv:Text - txt - csv (StarCalc):44,34,76,1,,0,false,true,true", "--outdir", str(tmp_path), str(p)],
                   check=True, capture_output=True, timeout=180)
    text = (tmp_path / "f.csv").read_text(encoding="utf-8")
    assert not re.search(r"(^|[,\"(])-0(\.0+)?(%|x)?($|[,\"])", text, re.M), text
    assert "(0)" not in text and "(0.0)" not in text


def test_safe_formats_render_in_excel(tmp_path):
    xl = _excel()
    if xl is None:
        pytest.skip("Microsoft Excel not available")
    p = tmp_path / "f.xlsx"
    _render_book(p)
    try:
        xl.Visible, xl.DisplayAlerts = False, False
        book = xl.Workbooks.Open(str(p), 0, True)
        ws = book.Worksheets(1)
        ws.Columns.AutoFit()
        shown = [[ws.Cells(i + 1, j + 1).Text for j in range(len(RENDER_FMTS))] for i in range(len(RENDER_VALS))]
        book.Close(False)
    finally:
        xl.Quit()
    assert shown == EXCEL_TEXT


def test_analyst_inputs_sheet_has_unit_column(wb):
    ws = wb["Analyst Inputs"]
    assert [ws.cell(4, c).value for c in range(1, 7)] == ["Item", "Analyst value", "Unit", "Model value", "Rationale",
                                                          "Source"]


def test_recalc_module_shared_with_tests():
    import recalc as trecalc
    assert trecalc.recalc is erecalc.recalc
    assert trecalc.available is erecalc.available


@pytest.mark.skipif(erecalc.soffice_path() is None, reason="LibreOffice not installed")
def test_cached_values_written(res_tata, tmp_path):
    r = res_tata
    p = xw.write_model(tmp_path / "c.xlsx", r.fin, r.drivers, r.forecast, r.valuation, r.palette, r.cfg, r.market,
                       peers=r.peers, analyst=r.analyst, flags=r.flags, snapshot=r.snapshot, cache_values=True)
    vals = openpyxl.load_workbook(p, data_only=True)
    form = openpyxl.load_workbook(p)
    vs = form["Valuation Summary"]
    tr = next(rr for rr in range(1, vs.max_row + 1) if vs.cell(rr, 1).value == "TARGET PRICE, 12 months (₹)")
    assert isinstance(vs.cell(tr, 3).value, str) and vs.cell(tr, 3).value.startswith("=")
    assert vals["Valuation Summary"].cell(tr, 3).value == pytest.approx(r.valuation.target_price, abs=0.01)
    ck = form["Checks"]
    master = next(rr for rr in range(1, ck.max_row + 1) if ck.cell(rr, 1).value == "MODEL CHECKS")
    assert vals["Checks"].cell(master, 4).value == "OK"
    assert vals["Drivers"]["D4"].value == "Base"
    # the rest of the workbook is unchanged: comments, validation, protection, names
    assert form["Drivers"].protection.sheet
    assert form.defined_names["Scenario"].attr_text == "Drivers!$C$4"
    assert form["Drivers"].data_validations.dataValidation
    with zipfile.ZipFile(p) as z:
        assert any(n.startswith("xl/comments") for n in z.namelist())
    assert form.calculation.fullCalcOnLoad


def test_cached_values_off_by_default_in_tests(built_tata):
    vals = openpyxl.load_workbook(built_tata.xlsx_path, data_only=True)
    assert vals["Drivers"]["D4"].value is None  # conftest disables caching (speed); the CLI default is on


def test_scenarios_sheet_is_live(wb):
    """Bull / base / bear (Scenarios B5:D16) are live formulas, not grey snapshot numbers; the probabilities are the
    one input style; the scenario blocks use no IFERROR, XLOOKUP or _xlfn functions."""
    ws = wb[xw.S_SCEN]
    for r in range(5, 5 + len(xw.SCEN_ROWS) - 1):
        for col in "BCD":
            c = ws[f"{col}{r}"]
            assert isinstance(c.value, str) and c.value.startswith("="), (c.coordinate, c.value)
            assert (c.font.color.rgb or "")[-6:] != xw.GREY, c.coordinate
    rp = 5 + xw.SCEN_ROWS.index("probability")
    for col in "BCD":
        assert _is_input(ws[f"{col}{rp}"]) and not ws[f"{col}{rp}"].protection.locked
    bad = [c.coordinate for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("=")
           and any(f in c.value.upper() for f in ("IFERROR(", "XLOOKUP(", "_XLFN."))]
    assert not bad, bad[:5]
