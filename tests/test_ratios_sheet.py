"""Task 17: Ratios sheet (DuPont, ROIC, per-share data, multiples by year at CMP and at the target) and the Valuation
Summary football field and implied multiples, all live formulas equal to equity_agent.ratios / football_rows."""
import zipfile

import openpyxl
import pytest

from equity_agent import ratios
from equity_agent.excel.base import split_label
from equity_agent.excel_writer import S_RAT, S_VAL

RAT = S_RAT.upper()
VAL = S_VAL.upper()


@pytest.fixture(scope="module")
def wb_tcs(built_tcs):
    return openpyxl.load_workbook(built_tcs.xlsx_path)


def _rows(ws):
    return {ws.cell(r, 1).value: r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value}


def _check_series(vals, row, want, label, rel=1e-6):
    for i, w in enumerate(want):
        col = openpyxl.utils.get_column_letter(2 + i)
        got = vals.get((RAT, f"{col}{row}"))
        if w is None:
            assert got in ("n/a", None), (label, i, got)
        else:
            assert got == pytest.approx(w, rel=rel, abs=1e-6), (label, i)


def test_ratios_sheet_position(wb_tcs):
    names = wb_tcs.sheetnames
    assert names.index(S_RAT) == names.index("Schedules") + 1
    cover = wb_tcs["Cover Page"]
    links = [str(cover.cell(r, 2).value) for r in range(1, cover.max_row + 1)]
    assert any(f"'{S_RAT}'!A1" in x for x in links)


def test_dupont_multiplies_to_roe(res_tcs):
    x = ratios.extended(res_tcs)
    roe = ratios.annual(res_tcs)["roe"]
    for i in range(1, len(roe)):
        assert x["roe_dupont"][i] == pytest.approx(roe[i], rel=1e-9)
        assert x["net_margin"][i] * x["asset_turnover"][i] * x["equity_multiplier"][i] == pytest.approx(roe[i])
    assert x["roe_dupont"][0] is None


@pytest.mark.parametrize("which", ["tcs", "reliance"])
def test_ratios_sheet_matches_python(which, request):
    res = request.getfixturevalue(f"res_{which}")
    built = request.getfixturevalue(f"built_{which}")
    vals = request.getfixturevalue(f"recalc_{which}")
    ws = openpyxl.load_workbook(built.xlsx_path)[S_RAT]
    R = _rows(ws)
    x = ratios.extended(res)
    row = lambda label: R[split_label(label)[0]]  # a label over 60 characters keeps its name; definition in a comment
    for key, label in ratios.EXTENDED_LABELS.items():
        _check_series(vals, row(label), x[key], key)
    for tag, price in (("CMP", res.fin.price), ("target", res.valuation.target_price)):
        m = ratios.multiples(res, price)
        for key, label in ratios.MULTIPLE_LABELS.items():
            _check_series(vals, row(f"{label} at {tag}"), m[key], f"{key} {tag}")
def test_new_ratio_definitions(res_tcs):
    res = res_tcs
    L, F = res.fin.lines, res.forecast.lines
    n, n_all = res.fin.n, res.fin.n + len(res.forecast.years)
    cat = lambda k: list(L[k]) + list(F[k])
    x = ratios.extended(res)
    near = lambda got, want: got == pytest.approx(want, rel=1e-9)
    debt, cash, inv, ebitda, sales = cat("borrowings"), cat("cash"), cat("investments"), cat("ebitda"), cat("sales")
    for i in range(n_all):
        assert near(x["net_debt_ebitda"][i], (debt[i] - cash[i] - inv[i]) / ebitda[i]), i
    for i in range(n):
        den = L["interest"][i] + L["lease_repaid"][i] + L["repayment_of_borrowings"][i]
        assert den > 0
        assert near(x["dscr"][i], (L["net_profit"][i] + L["depreciation"][i] + L["interest"][i]) / den), i
    assert x["dscr"][n:] == [None] * (n_all - n)
    for price in (res.fin.price, res.valuation.target_price):
        m = ratios.multiples(res, price, x)
        for i in range(n_all):
            ev = price * x["shares"][i] + debt[i] + cat("minority_interest")[i] - cash[i] - inv[i]
            ebit = ebitda[i] - cat("depreciation")[i]
            assert near(m["ev_sales"][i], ev / sales[i]), i
            assert near(m["ps"][i], price * x["shares"][i] / sales[i]), i
            assert near(m["ev_ebit"][i], ev / ebit), i
            assert near(m["earnings_yield"][i], ebit / ev), i
        assert m["peg"][0] is None
        eps = x["eps"]
        for i in range(1, n_all):
            g = eps[i] / eps[i - 1] - 1
            assert m["peg"][i] is None if g <= 0 else near(m["peg"][i], price / eps[i] / (g * 100)), i
        assert any(p is not None for p in m["peg"])


def test_valuation_summary_implied_multiples(recalc_tcs, wb_tcs, res_tcs):
    R = _rows(wb_tcs[S_VAL])
    for col, price in (("B", res_tcs.fin.price), ("C", res_tcs.valuation.target_price)):
        m = ratios.implied_multiples(res_tcs, price)
        for key, label in ratios.IMPLIED_LABELS.items():
            got = recalc_tcs[(VAL, f"{col}{R[label]}")]
            assert got == pytest.approx(m[key], rel=1e-6), (key, col)
    # at the target: P/E = target / NTM EPS
    m = ratios.implied_multiples(res_tcs, res_tcs.valuation.target_price)
    assert m["pe"] == pytest.approx(res_tcs.valuation.target_price / res_tcs.valuation.ntm_eps)


def test_football_field_matches_pdf_rows(recalc_tcs, wb_tcs, res_tcs):
    from equity_agent.report.sections.valuation import football_rows

    ws = wb_tcs[S_VAL]
    R = _rows(ws)
    head = R["Football field bar"]
    want = football_rows(res_tcs)
    for j, (label, lo, hi) in enumerate(want):
        r = head + 1 + j
        assert recalc_tcs[(VAL, f"B{r}")] == pytest.approx(lo, rel=1e-6), label
        assert recalc_tcs[(VAL, f"C{r}")] == pytest.approx(hi, rel=1e-6), label
        assert recalc_tcs[(VAL, f"D{r}")] == pytest.approx(hi - lo, rel=1e-6, abs=1e-6)
        assert str(recalc_tcs[(VAL, f"E{r}")]).startswith(label.split(" ")[0])
    r_price, r_target = head + 1 + len(want), head + 2 + len(want)
    mid = lambda r: recalc_tcs[(VAL, f"B{r}")] + recalc_tcs[(VAL, f"D{r}")] / 2
    assert mid(r_price) == pytest.approx(res_tcs.fin.price, rel=1e-6)
    assert mid(r_target) == pytest.approx(res_tcs.valuation.target_price, rel=1e-6)


def test_valuation_summary_chart_anchored(built_tcs, wb_tcs):
    with zipfile.ZipFile(built_tcs.xlsx_path) as z:
        rels = {n: z.read(n).decode() for n in z.namelist() if n.startswith("xl/worksheets/_rels/")}
        wbx = z.read("xl/workbook.xml").decode()
        sheet_idx = wb_tcs.sheetnames.index(S_VAL) + 1
        rel = rels.get(f"xl/worksheets/_rels/sheet{sheet_idx}.xml.rels", "")
        assert "drawing" in rel
        drawing = rel.split('Target="')[1].split('"')[0].split("/")[-1]
        dxml = z.read(f"xl/drawings/{drawing}").decode()
    assert "CellAnchor" in dxml and "chart" in dxml
    import re
    row0 = int(re.search(r"<(?:xdr:)?row>(\d+)</(?:xdr:)?row>", dxml).group(1))
    R = _rows(wb_tcs[S_VAL])
    assert row0 + 1 > R["Football field bar"]  # below the football table
    assert S_VAL in wbx
