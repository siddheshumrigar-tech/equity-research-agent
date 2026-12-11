"""Workbook hygiene of the lender workbook: the checks of ``tests/test_workbook_hygiene.py`` (industrial) applied to
a lender on the automatic core and to one with a bank build and a sum of the parts."""
import re

import openpyxl
import pytest
from openpyxl.cell.cell import MergedCell

from equity_agent import excel_writer as xw
from equity_agent.excel.bank_base import LENDER_NAMED_RANGES, S_BB, S_CAP, S_COE, S_RI
from lender_workbook_utils import case_result, case_values, case_workbook
from test_workbook_hygiene import _formulas, _iferror_fallbacks, _is_input

CASES = ["HDFCBANK", "LICHSGFIN", "HDFC_GROUP_BUILD"]


@pytest.fixture(scope="module", params=CASES)
def book(request):
    path, cmap = case_workbook(request.param)
    return request.param, openpyxl.load_workbook(path), cmap


def test_no_iferror_zero(book):
    _, wb, _ = book
    bad = [(ws.title, c.coordinate, c.value) for ws, c in _formulas(wb)
           if any(f in ("0", "0.0") for f in _iferror_fallbacks(c.value))]
    assert not bad, bad[:5]
    assert not [c.coordinate for _, c in _formulas(wb) if "IFERROR(" in c.value]  # the lender sheets use none at all
    assert not [(ws.title, c.coordinate, c.value) for ws, c in _formulas(wb) if "_xlfn." in c.value]


def test_no_literal_spreads_or_thresholds(book):
    """The Ke - g spread, the rating thresholds, the share-count band, the scenario offsets, the stale tolerance and
    the leverage limits are input cells, not literals in formulas."""
    _, wb, _ = book
    pats = [r"[-+]0\.01\b", r">=0\.15", r">=0\.05", r">=-0\.05", r"0\.67", r"<1\.5\)", r"<0\.01,", r"\d[-+]0\.02\b",
            r"\*0\.06\b", r"\*1\.1\b", r"<=20\b", r"<=12\b", r"PERCENTILE\([^)]*,0\."]
    bad = [(ws.title, c.coordinate, c.value) for ws, c in _formulas(wb)
           for p in pats if re.search(p, re.sub(r'"[^"]*"', "", c.value))]
    assert not bad, bad[:5]


def test_constant_inputs_on_drivers(book):
    case, wb, cmap = book
    res = case_result(case)
    ws, D = wb["Drivers"], cmap["drv"]
    at = lambda key: ws[D[key].split("!")[1].replace("$", "")]
    assert at("min_spread").value == pytest.approx(res.cfg.get("min_wacc_g_spread", 0.01))
    assert [at(f"rating_{j}").value for j in range(len(res.cfg["rating_thresholds"]))] == \
        [t for t, _ in res.cfg["rating_thresholds"]]
    rating = wb["Valuation Summary"].cell(cmap["rows"]["Valuation Summary"]["rating"], 3).value
    assert rating.startswith("=IF(") and '"BUY"' in rating and D["rating_0"] in rating
    w = res.valuation.weights_config
    assert [at(k).value for k in ("w_ri", "w_pb", "w_pe")] == [w["residual_income"], w["pb"], w["pe"]]
    assert sum(at(k).value for k in ("w_ri", "w_pb", "w_pe")) == pytest.approx(1.0)
    sc = res.cfg["bank"]["scenarios"]
    assert at("growth_off").value == sc["asset_growth_offset"] and at("spread_share").value == sc["spread_offset_share"]
    assert at("lev_ceiling").value == res.cfg["bank"]["leverage"]["ceiling"][res.kind]
    fade = at("fade_years")
    assert "read-only" in ws.cell(fade.row, 1).value and fade.protection.locked
    assert at("fy1_end").protection.locked and not at("vdate").protection.locked
    assert ws["C4"].value == 1 and ws.data_validations.dataValidation[0].formula1 == '"1,2,3"'
    assert ws["D4"].value == '=CHOOSE($C$4,"Base","Bull","Bear")'


def test_protection_and_one_input_style(book):
    case, wb, cmap = book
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
    D = cmap["drv"]
    for key in ("rf", "erp", "beta", "g", "price", "w_ri", "growth_off", "stale_tol"):
        assert ("Drivers", D[key].split("!")[1].replace("$", "")) in where, key
    assert ("Drivers", "C4") in where
    assert any(t == "Checks" for t, _ in where)  # check limits are inputs
    assert any(t == "Valuation Summary" for t, _ in where)  # reversion share, outlier multiple
    # formulas are never unlocked
    assert not [c for c in unlocked if isinstance(c.value, str) and c.value.startswith("=")]
    if case == "HDFC_GROUP_BUILD":  # sourced analyst inputs are orange and unlocked
        orange = [c for c in unlocked if (c.fill.start_color.rgb or "")[-6:] == xw.OVERRIDE_FILL]
        sheets = {c.parent.title for c in orange}
        assert {S_BB, "Valuation Summary", "Drivers"} <= sheets  # build KPIs, subsidiaries, terminal growth
    else:
        assert not [c for c in unlocked if (c.fill.start_color.rgb or "")[-6:] == xw.OVERRIDE_FILL]


def test_named_ranges(book):
    _, wb, cmap = book
    names = {n: wb.defined_names[n].attr_text for n in LENDER_NAMED_RANGES}
    assert set(wb.defined_names) == set(LENDER_NAMED_RANGES)
    assert names["Scenario"] == "Drivers!$C$4"
    assert names["CostOfEquity"] == f"'Cost of Equity'!$C${cmap['rows'][S_COE]['ke']}"
    assert names["g"] == f"'Cost of Equity'!$C${cmap['rows'][S_COE]['g']}"
    assert names["Target"] == f"'Valuation Summary'!$C${cmap['rows']['Valuation Summary']['target']}"
    assert names["Shares"] == cmap["drv"]["shares"] and names["Shares"].startswith("Drivers!$C$")
    cover = wb["Cover Page"]
    text = " ".join(str(cover.cell(r, 2).value) for r in range(1, cover.max_row + 1))
    assert "Named cells: " + ", ".join(LENDER_NAMED_RANGES) in text


def test_print_setup(book):
    from openpyxl.utils import range_boundaries

    _, wb, _ = book
    for ws in wb.worksheets:
        assert ws.print_area, ws.title
        assert ws.page_setup.orientation == "landscape", ws.title
        assert ws.sheet_properties.pageSetUpPr.fitToPage, ws.title
        want_h = 1 if ws.title == "Dashboard" else 0
        assert ws.page_setup.fitToWidth == 1 and ws.page_setup.fitToHeight == want_h, ws.title
        if ws.freeze_panes and ws.freeze_panes[1:] not in ("1", "") and ws.title != "Dashboard":
            assert ws.print_title_rows, ws.title
        if ws.title == "Dashboard":
            assert len(ws._charts) == 8
            _, _, max_col, max_row = range_boundaries(ws.print_area.split(",")[0].split("!")[-1].replace("$", ""))
            for d in ws._charts:
                end = getattr(d.anchor, "to", None) or d.anchor._from
                assert end.col + 1 <= max_col and end.row + 1 <= max_row, (ws.title, end.col, end.row, ws.print_area)
        else:
            assert not ws._charts and not ws._images  # non-Dashboard sheets have no drawings
            assert ws.print_area.split("!")[-1].replace("$", "") == f"A1:{ws.dimensions.split(':')[1]}", ws.title


def test_units_in_headers(book):
    _, wb, _ = book
    for ws in wb.worksheets:
        if ws.title in ("Cover Page", "Analyst Inputs"):
            continue
        top = " ".join(str(ws.cell(r, c).value) for r in range(1, 7) for c in range(1, 8) if ws.cell(r, c).value)
        assert "₹ Cr" in top, ws.title
    cover = wb["Cover Page"]
    units = {cover.cell(r, 2).value: cover.cell(r, 3).value for r in range(6, 20)}
    assert units["Units"] == "₹ crore unless stated; per-share values in ₹"


def test_long_labels_moved_to_comments(book):
    case, wb, _ = book
    sheets = ["Dashboard_Calc", "Drivers", "Income Statement", "Balance Sheet", "Quarterly", S_CAP, S_COE, S_RI,
              "Valuation Summary", "Scenarios"] + ([S_BB] if case == "HDFC_GROUP_BUILD" else [])
    for name in sheets:
        ws = wb[name]
        for r in range(5, ws.max_row + 1):
            v = ws.cell(r, 1).value
            has_data = ws.cell(r, 2).value is not None or ws.cell(r, 3).value is not None
            if isinstance(v, str) and not v.startswith("=") and has_data:  # headings may overflow empty cells
                assert len(v) <= xw.LABEL_MAX, (name, r, v)
        assert ws.column_dimensions["A"].width >= xw.LABEL_MAX, name
    ws = wb["Income Statement"]
    r = next(r for r in range(5, 40) if str(ws.cell(r, 1).value).startswith("Reported EPS"))
    assert ws.cell(r, 1).value == "Reported EPS (₹)"
    assert "attributable profit / current shares" in ws.cell(r, 1).comment.text


def test_number_formats_avoid_negative_zero(book):
    case, wb, _ = book
    seen = set()
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                f = c.number_format
                if f and f != "General" and isinstance(c.value, (int, float, str)) and not xw.is_date_format(f):
                    seen.add(f)
                    assert xw.safe_format(f) == f, (ws.title, c.coordinate, f)
                if isinstance(c.value, str) and not c.value.startswith("="):
                    assert not re.search(r"(^|[\s(])-0\.0+%?($|[\s),;])", c.value), (ws.title, c.coordinate, c.value)
                if isinstance(c.value, float):
                    assert str(c.value) != "-0.0", (ws.title, c.coordinate)
    assert any(f.startswith("[<=-") for f in seen)
    # values that round to zero: every percentage and amount format has the unsigned-zero section
    vals = case_values(case)
    cap = wb[S_CAP]
    tiny = [(c.coordinate, c.number_format) for row in cap.iter_rows(min_row=5) for c in row
            if isinstance(vals.get(("CAPITAL & RETURNS", c.coordinate)), float)
            and abs(vals[("CAPITAL & RETURNS", c.coordinate)]) < 1e-12]
    assert all(f.startswith("[<=-") for _, f in tiny), tiny[:3]


def test_every_sheet_has_a_title_and_no_gridlines(book):
    _, wb, _ = book
    for ws in wb.worksheets:
        assert not ws.sheet_view.showGridLines, ws.title
        if ws.title not in ("Cover Page", "Dashboard"):  # the Dashboard has the standard banner, no A1 title
            assert isinstance(ws["A1"].value, str) and " - " in ws["A1"].value, ws.title
            assert isinstance(ws["A2"].value, str) and len(ws["A2"].value) > 20, ws.title
    assert wb.calculation.fullCalcOnLoad and wb.active.title == "Cover Page"
