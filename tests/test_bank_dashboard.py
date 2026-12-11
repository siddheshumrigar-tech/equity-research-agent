"""The lender Dashboard has the standard layout of the industrial models (``dashboard.dashboard_header`` + eight charts
at ``dashboard.CHART_ANCHORS``) with bank metrics; its cards recalculate to the Python engine and follow
Dashboard!E6, and the saved workbook has the year spin button."""
import re
import zipfile

import openpyxl
import pytest
from openpyxl.utils import get_column_letter

from equity_agent.excel.bank_base import S_CAP  # the excel package first: it imports equity_agent.dashboard
from equity_agent.excel.bank_dashboard import CHART_TITLES
from equity_agent.excel.base import S_CALC, S_DASH
from equity_agent.dashboard import CHART_ANCHORS
from lender_utils import LENDERS, lender_result
from lender_workbook_utils import case_values, case_workbook
from test_excel import _recalc_modified

CARD_TITLES = ["NII (₹ Cr)", "Other Income (₹ Cr)", "Op. Cost (₹ Cr)", "PBT (₹ Cr)", "Net Profit (₹ Cr)", "ROA", "ROE"]
CARD_CELLS = ["F3", "H3", "J3", "L3", "N3", "P3", "R3"]


def _title(ch) -> str:
    return "".join(run.t for p in ch.title.tx.rich.p for run in (p.r or []))


@pytest.mark.parametrize("sym", LENDERS)
def test_standard_layout_and_charts(sym):
    res = lender_result(sym)
    path, _ = case_workbook(sym)
    wb = openpyxl.load_workbook(path)
    ws = wb[S_DASH]
    merged = {str(m) for m in ws.merged_cells.ranges}
    assert {"B6:C7", "E6:E7", "T1:T7", "F1:G2", "R3:S4"} <= merged
    assert ws.column_dimensions["A"].width == 1.5 and ws.column_dimensions["E"].width == 16.5
    assert ws.sheet_view.showGridLines is False and ws.sheet_view.showRowColHeaders is False
    assert ws["E6"].value == res.fin.years[-1]
    dvs = ws.data_validations.dataValidation
    years = list(res.fin.years) + list(res.forecast.years)
    assert len(dvs) == 1 and dvs[0].type == "list" and str(dvs[0].sqref) == "E6"
    assert dvs[0].formula1 == '"' + ",".join(str(y) for y in years) + '"'
    assert [ws[f"{get_column_letter(6 + 2 * k)}1"].value for k in range(7)] == CARD_TITLES
    assert ws["U6"].value == "Rating" and ws["W6"].value.startswith(f"='{S_CALC}'!$B$")
    assert all(ws[c].value.startswith(f"='{S_CALC}'!$B$") for c in CARD_CELLS)
    charts = {(c.anchor._from.col, c.anchor._from.row, c.anchor.to.col, c.anchor.to.row): _title(c) for c in ws._charts}
    assert len(ws._charts) == 8
    assert charts == {CHART_ANCHORS[k]: CHART_TITLES[k] for k in CHART_ANCHORS}
    assert wb.sheetnames[-1] == S_CALC and wb[S_CALC].sheet_state == "hidden"
    assert S_CALC not in " ".join(str(c.value) for row in wb["Cover Page"].iter_rows() for c in row if c.value)


@pytest.mark.parametrize("sym", LENDERS)
def test_cards_recalculate_to_the_engine(sym):
    res = lender_result(sym)
    _, cmap = case_workbook(sym)
    vals = case_values(sym)
    L, n = res.fin.lines, res.fin.n
    got = [vals[("DASHBOARD", c)] for c in CARD_CELLS]
    cap_col = get_column_letter(1 + n)
    cap = [vals[("CAPITAL & RETURNS", f"{cap_col}{cmap['rows'][S_CAP][k]}")] for k in ("roa", "roe")]
    want = [L["nii"][-1], L["other_income_normal"][-1], L["operating_cost"][-1], L["pbt"][-1], L["net_profit"][-1],
            *cap]
    assert got == pytest.approx(want, rel=1e-9)
    assert vals[("DASHBOARD", "F5")] == pytest.approx(L["nii"][-1] / L["nii"][-2] - 1, rel=1e-9)
    assert vals[("DASHBOARD", "W3")] == pytest.approx(res.fin.price)
    assert vals[("DASHBOARD", "W6")] == res.valuation.rating and vals[("DASHBOARD", "W7")] == "OK"


def test_year_selector_moves_the_cards(tmp_path):
    res = lender_result("HDFCBANK")
    path, _ = case_workbook("HDFCBANK")
    vals = _recalc_modified(path, tmp_path, {("Dashboard", "E6"): res.forecast.years[0]})
    F = res.forecast.lines
    assert vals[("DASHBOARD", "F3")] == pytest.approx(F["nii"][0], rel=1e-9)
    assert vals[("DASHBOARD", "N3")] == pytest.approx(F["net_profit"][0], rel=1e-9)
    assert vals[("DASHBOARD", "F5")] == pytest.approx(F["nii"][0] / res.fin.lines["nii"][-1] - 1, rel=1e-9)


def test_lender_model_has_the_year_spin_button(tmp_path):
    from equity_agent.excel.bank_workbook import write_lender_model

    res = lender_result("SBIN")
    path = tmp_path / "SBIN_Financial_Model.xlsx"
    write_lender_model(path, res, cache_values=False)
    with zipfile.ZipFile(path) as z:
        idx = openpyxl.load_workbook(z.filename, read_only=True).sheetnames.index(S_DASH) + 1
        sheet = z.read(f"xl/worksheets/sheet{idx}.xml").decode()
        rels = z.read(f"xl/worksheets/_rels/sheet{idx}.xml.rels").decode()
        ctrl = z.read(re.search(r'Target="/([^"]*ctrlProp\d+\.xml)"', rels).group(1)).decode()
    years = list(res.fin.years) + list(res.forecast.years)
    assert "<legacyDrawing" in sheet and 'name="Year Spinner"' in sheet
    assert 'objectType="Spin"' in ctrl and 'fmlaLink="$E$6"' in ctrl
    assert f'min="{years[0]}"' in ctrl and f'max="{years[-1]}"' in ctrl and f'val="{res.fin.years[-1]}"' in ctrl
