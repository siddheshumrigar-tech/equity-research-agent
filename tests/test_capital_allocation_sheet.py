"""Capital Allocation sheet: every operating-leverage and uses-of-cash cell is a live formula equal to
ratios.operating_leverage / capital_allocation.capital_allocation after a LibreOffice recalculation; the identity row
is 0; the sheet sits right after Scores and the Cover links to it."""
import openpyxl
import pytest
from openpyxl.utils import get_column_letter

from equity_agent.capital_allocation import ROW_LABELS, USE_KEYS, capital_allocation
from equity_agent.excel.base import split_label
from equity_agent.excel.capital_allocation import IDENTITY_LABEL, SHARE_TOTAL_LABEL, share_label, window_label
from equity_agent.excel_writer import S_CAP, S_SCORES
from equity_agent.ratios import OPERATING_LEVERAGE_LABELS, operating_leverage

SHEET = S_CAP.upper()


def _rows(ws):
    return {ws.cell(r, 1).value: r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value}


def _check(vals, row, i, want, what):
    got = vals.get((SHEET, f"{get_column_letter(2 + i)}{row}"))
    if want is None:
        assert got in ("n/a", None), (what, i, got)
    else:
        assert got == pytest.approx(want, rel=1e-6, abs=1e-6), (what, i, got)


@pytest.mark.parametrize("which", ["tcs", "asian"])
def test_capital_allocation_sheet_matches_python(which, request):
    res = request.getfixturevalue(f"res_{which}")
    built = request.getfixturevalue(f"built_{which}")
    vals = request.getfixturevalue(f"recalc_{which}")
    R = _rows(openpyxl.load_workbook(built.xlsx_path)[S_CAP])
    n, n_all = res.fin.n, res.fin.n + len(res.forecast.years)
    for key, want in operating_leverage(res).items():
        row = R[split_label(OPERATING_LEVERAGE_LABELS[key])[0]]
        for i in range(n_all):
            _check(vals, row, i, want[i], key)
    ca = capital_allocation(res)
    for key, want in ca["rows"].items():
        row = R[split_label(ROW_LABELS[key])[0]]
        for i in range(n_all):
            _check(vals, row, i, want[i] if i < n else None, key)
    for i in range(n):
        _check(vals, R[IDENTITY_LABEL], i, 0.0, "identity")
        cfo_pos = ca["rows"]["cfo"][i] > 0
        _check(vals, R[SHARE_TOTAL_LABEL], i, 1.0 if cfo_pos else None, "share total")
    for key in USE_KEYS:
        row = R[share_label(key)]
        for i in range(n_all):
            _check(vals, row, i, ca["shares_of_cfo"][key][i] if i < n else None, f"share {key}")
    w = ca["window"]
    _check(vals, R["Window start (fiscal year)"], 0, w["first_year"], "window start")
    _check(vals, R["Window end (fiscal year)"], 0, w["last_year"], "window end")
    _check(vals, R[window_label("cfo")], 0, w["totals"]["cfo"], "window cfo")
    for key in USE_KEYS:
        _check(vals, R[window_label(key)], 0, w["totals"][key], f"window {key}")
        _check(vals, R[window_label(key)], 1, w["shares_of_cfo"][key], f"window share {key}")
    _check(vals, R[split_label("ROIIC over the window (delta NOPAT / delta IC)")[0]], 0, w["roiic"], "window roiic")


@pytest.mark.parametrize("which", ["tcs", "asian"])
def test_capital_allocation_sheet_position_and_cover_link(which, request):
    built = request.getfixturevalue(f"built_{which}")
    wb = openpyxl.load_workbook(built.xlsx_path)
    names = wb.sheetnames
    assert names.index(S_CAP) == names.index(S_SCORES) + 1
    cover = wb["Cover Page"]
    links = [str(cover.cell(r, 2).value) for r in range(1, cover.max_row + 1)]
    assert any(f"'{S_CAP}'!A1" in x for x in links)
    ws = wb[S_CAP]
    R = _rows(ws)
    for key in ("acquisitions", "investments_purchased", "investments_sold", "proceeds_from_borrowings",
                "interest_paid"):  # the five reported lines: blue values, not formulas
        cell = ws.cell(R[ROW_LABELS[key]], 2)
        assert not str(cell.value).startswith("="), key
        assert (cell.font.color.rgb or "")[-6:] == "0000FF", key
    assert str(ws.cell(R[ROW_LABELS["other_financing"]], 2).value).startswith("=")
    assert all(len(str(k)) <= 60 for k, r in R.items() if r >= 5 and ws.cell(r, 2).value is not None)
