"""Dashboard (Task 16): share box, card colour rules, charts whose series match their titles, one FCF definition
(CFO - capex) and the year selector (Dashboard!E6) driving every chart."""
import re
import zipfile

import openpyxl
import pytest

from equity_agent import dashboard as D
from equity_agent.excel_writer import S_CALC, S_CF

from test_excel import _recalc_modified


@pytest.fixture(scope="module")
def wb_tcs(built_tcs):
    return openpyxl.load_workbook(built_tcs.xlsx_path)


@pytest.fixture(scope="module")
def lay_tcs(res_tcs):
    return D.CalcLayout(len(D.expense_groups(res_tcs.fin)))


def dashboard_chart_parts(z):
    """Chart part names drawn on the Dashboard sheet (other sheets have charts too)."""
    wb = openpyxl.load_workbook(z.filename, read_only=True)
    idx = wb.sheetnames.index("Dashboard") + 1
    rel = z.read(f"xl/worksheets/_rels/sheet{idx}.xml.rels").decode()
    drawing = re.search(r'Target="[^"]*?(drawing\d+\.xml)"', rel).group(1)
    drels = z.read(f"xl/drawings/_rels/{drawing}.rels").decode()
    return ["xl/charts/" + m for m in re.findall(r'Target="[^"]*?(chart\d+\.xml)"', drels)]


def _charts(path):
    """{chart title: (xml, [Dashboard_Calc refs])} from the Dashboard's chart parts."""
    out = {}
    with zipfile.ZipFile(path) as z:
        for n in dashboard_chart_parts(z):
            xml = z.read(n).decode("utf-8")
            title = "".join(re.findall(r"<a:t>(.*?)</a:t>", re.split(r"</(?:c:)?title>", xml)[0]))
            out[title] = (xml, re.findall(r"<(?:c:)?f>(.*?)</(?:c:)?f>", xml))
    return out


def _cells(ref):
    """'Dashboard_Calc'!$B$3:$D$3 -> [(row, col), ...]"""
    rng = ref.split("!")[1].replace("$", "")
    a, _, b = rng.partition(":")
    c1, r1 = openpyxl.utils.cell.coordinate_from_string(a)
    c2, r2 = openpyxl.utils.cell.coordinate_from_string(b or a)
    i1, i2 = openpyxl.utils.column_index_from_string(c1), openpyxl.utils.column_index_from_string(c2)
    return [(r, c) for r in range(r1, r2 + 1) for c in range(i1, i2 + 1)]


# ------------------------------------------------------------------ share box
def test_share_box_labels_fill_and_links(wb_tcs, res_tcs, built_tcs):
    ws, fin = wb_tcs["Dashboard"], res_tcs.fin
    labels = [ws.cell(r, 21).value for r in range(1, 8)]
    assert labels[0] == "Industry" and labels[-1] == "Model checks"
    assert "Upside to target" in labels and "Rating" in labels and "12-month target (₹)" in labels
    assert not any(str(x).rstrip().endswith("-") for x in labels)
    merged = {str(m) for m in ws.merged_cells.ranges}
    assert "T1:T7" in merged and all(f"U{r}:V{r}" in merged and f"W{r}:X{r}" in merged for r in range(1, 8))
    assert fin.symbol in ws["T1"].value
    # the filled header covers every box row (merged T1:T7; the old STATUS row sat outside the filled merge)
    assert ws["T1"].fill.start_color.rgb.endswith(built_tcs.palette.light)
    assert ws.column_dimensions["U"].width + ws.column_dimensions["V"].width >= 22
    calc = wb_tcs[S_CALC]
    ind = ws[D.share_box_cell("industry")].value
    assert ind.startswith(f"='{S_CALC}'!") and calc[ind.split("!")[1].replace("$", "")].value == fin.industry


def test_share_box_values(recalc_tcs, res_tcs):
    v, fin = res_tcs.valuation, res_tcs.fin
    get = lambda key: recalc_tcs[("DASHBOARD", D.share_box_cell(key))]
    assert get("price") == pytest.approx(fin.price)
    assert get("target") == pytest.approx(v.target_price, abs=0.01)
    assert get("upside") == pytest.approx(v.target_price / fin.price - 1, abs=1e-6)
    assert get("rating") == v.rating
    assert get("checks") == "OK"


def test_rating_colours_use_current_ratings(wb_tcs):
    ws = wb_tcs["Dashboard"]
    cell = D.share_box_cell("rating")
    rules = [r.formula[0] for cf in ws.conditional_formatting for r in cf.rules if cell in str(cf.sqref)]
    for rating in ("BUY", "ADD", "REDUCE", "SELL"):
        assert any(f'"{rating}"' in f for f in rules)
    assert not any("ACCUMULATE" in f or "HOLD" in f for f in rules)


# ------------------------------------------------------------------ cards
def test_card_colour_rules_follow_direction(wb_tcs):
    ws = wb_tcs["Dashboard"]
    by_title = {c[0]: c for c in D.CARDS}
    assert by_title["COGS"][4] is False and by_title["OPEX"][4] is False and by_title["Revenue"][4] is True
    for k, (title, _key, _fmt, _ratio, up) in enumerate(D.CARDS):
        addr = f"{openpyxl.utils.get_column_letter(6 + 2 * k)}5"
        assert ws[addr].font.color.rgb.endswith(D.NEUTRAL)  # grey unless a rule fires (zero or n/a)
        rules = [(r.formula[0], r.dxf.font.color.rgb) for cf in ws.conditional_formatting for r in cf.rules
                 if str(cf.sqref) == addr]
        good = next(c for f, c in rules if (f"{addr}>0" in f) == up and (f"{addr}<0" in f) != up)
        bad = next(c for f, c in rules if (f"{addr}<0" in f) == up and (f"{addr}>0" in f) != up)
        assert good.endswith(D.GREEN) and bad.endswith(D.RED)


# ------------------------------------------------------------------ charts
def test_eight_charts_and_series_match_titles(built_tcs, lay_tcs):
    charts = _charts(built_tcs.xlsx_path)
    assert len(charts) == 8
    rev = next(v for k, v in charts.items() if k.startswith("Revenue"))
    assert "<barChart>" in rev[0] and "<lineChart>" in rev[0]  # bars = revenue, line = growth (own axis)
    rows = {c[0] for ref in rev[1] if S_CALC in ref for c in _cells(ref)}
    assert {lay_tcs.hist + 2, lay_tcs.hist + 3, lay_tcs.hist + 4} <= rows
    fcf = next(v for k, v in charts.items() if k.startswith("Free Cash Flow"))
    assert "CFO - Capex" in next(k for k in charts if k.startswith("Free Cash Flow"))
    assert "FCFF" not in fcf[0]
    assert "Where Revenue Goes" in charts and 'grouping val="percentStacked"' in charts["Where Revenue Goes"][0]
    assert "<pieChart>" not in "".join(x for x, _ in charts.values())


def test_fcf_is_cfo_minus_capex_with_a_break(built_tcs, recalc_tcs, wb_tcs, lay_tcs, res_tcs):
    calc, cf = wb_tcs[S_CALC], wb_tcs[S_CF]
    rows = {cf.cell(r, 1).value: r for r in range(1, cf.max_row + 1) if cf.cell(r, 1).value}
    r_cfo, r_capex = rows["Cash from operating activities"], rows["Capex"]
    n_act, n_all = res_tcs.fin.n, res_tcs.fin.n + len(res_tcs.forecast.years)
    for i in range(n_all):
        col = openpyxl.utils.get_column_letter(2 + i)
        want = recalc_tcs[("CASH FLOW", f"{col}{r_cfo}")] + recalc_tcs[("CASH FLOW", f"{col}{r_capex}")]
        assert recalc_tcs[("DASHBOARD_CALC", f"{col}{lay_tcs.fcf + 2}")] == pytest.approx(want, abs=0.01)
    xml, refs = next(v for k, v in _charts(built_tcs.xlsx_path).items() if k.startswith("Free Cash Flow"))
    assert "<scatterChart>" in xml
    val_refs = [ref for ref in refs if f"${lay_tcs.fcf + 2}" in ref]
    cols = [sorted(c for _, c in _cells(ref)) for ref in val_refs]
    assert [2, 1 + n_act] in [[c[0], c[-1]] for c in cols]  # actual series stops at the last reported year
    assert [2 + n_act, 1 + n_all] in [[c[0], c[-1]] for c in cols]  # forecast starts at the first forecast year


def test_where_revenue_goes(recalc_tcs, lay_tcs, wb_tcs):
    calc = wb_tcs[S_CALC]
    p, n = lay_tcs.pie, len(D.PIE_ROWS)
    g = lambda col, r: recalc_tcs.get(("DASHBOARD_CALC", f"{col}{r}"))
    names = [calc.cell(p + k, 1).value for k in range(n)]
    assert names[:2] == ["Revenue", "Other income"]
    th = g("H", p - 1)
    assert th == pytest.approx(D.SLICE_GROUP_BELOW)
    assert sum(g("C", p + k) for k in range(n)) == pytest.approx(1)
    assert sum(g("D", p + k) for k in range(n)) == pytest.approx(1)
    raw = [g("F", p + k) for k in range(2, n - 1)]
    shown = [g("D", p + k) for k in range(2, n - 1)]
    for r, s in zip(raw, shown):
        assert s == pytest.approx(r if r >= th else 0)
    assert g("D", p + n - 1) == pytest.approx(sum(r for r in raw if r < th))
    for k in range(n):  # labels "<name> <share>" from the number format; a zero point prints nothing
        name = D._other_slice_label() if k == n - 1 else names[k]
        for col in "CD":
            assert calc[f"{col}{p + k}"].number_format == f'[>=0.005]"{name} "0%;[<=-0.005]"{name} "-0%;""'


def test_expense_items_under_one_percent_grouped(res_tcs, recalc_tcs, lay_tcs):
    fin = res_tcs.fin
    groups = D.expense_groups(fin)
    names = [g[0] for g in groups]
    assert "Material Cost" not in names  # TCS: 0.0-0.1% of expenses in every year (was a 43 Cr bar)
    other = next(g for g in groups if len(g[1]) > 1)
    k = {it.name: j for j, it in enumerate(fin.expense_items)}
    assert set(other[1]) == {k["Material Cost"], k["Other Expenses"]}
    r = lay_tcs.items + names.index(other[0])
    want = fin.expense_items[k["Material Cost"]].values[-1] + fin.expense_items[k["Other Expenses"]].values[-1]
    assert recalc_tcs[("DASHBOARD_CALC", f"B{r}")] == pytest.approx(want)


def test_every_chart_follows_the_year_selector(built_tcs, wb_tcs):
    calc = wb_tcs[S_CALC]

    def depends(r, c, seen=()):
        v = calc.cell(r, c).value
        if not isinstance(v, str) or not v.startswith("="):
            return False
        if "$B$3" in v or "$E$6" in v:
            return True
        return any(depends(rr, cc, seen + ((r, c),)) for rr, cc in
                   ((int(m[1]), openpyxl.utils.column_index_from_string(m[0]))
                    for m in re.findall(r"(?<![!A-Z$])\$?([A-Z]{1,2})\$?(\d+)", v)) if (rr, cc) not in seen)

    for title, (_xml, refs) in _charts(built_tcs.xlsx_path).items():
        cells = [rc for ref in refs if S_CALC in ref for rc in _cells(ref)]
        assert any(depends(r, c) for r, c in cells), title


def test_selected_year_shows_a_or_e_and_moves_highlights(built_tcs, res_tcs, tmp_path, lay_tcs, wb_tcs):
    ws = wb_tcs["Dashboard"]
    fin = res_tcs.fin
    first_fc = fin.years[-1] + 1
    assert ws["E6"].number_format == f'[>={first_fc}]0" E";[>0]0" A";0'
    y = first_fc + 2
    vals = _recalc_modified(built_tcs.xlsx_path, tmp_path, {("Dashboard", "E6"): y})
    i = fin.n + 2
    col = openpyxl.utils.get_column_letter(2 + i)
    g = lambda addr: vals[("DASHBOARD_CALC", addr)]
    assert g(f"{col}{lay_tcs.hist + 4}") == pytest.approx(res_tcs.forecast.lines["sales"][2], rel=1e-6)
    assert g(f"{col}{lay_tcs.hist + 3}") == 0
    assert g(f"B{lay_tcs.fcf + 3}") == y - 2000
    assert g(f"C{lay_tcs.fcf + 3}") == pytest.approx(g(f"{col}{lay_tcs.fcf + 2}"))


# ------------------------------------------------------------------ year spin button
def test_year_spin_button_linked_to_e6(built_tcs, res_tcs):
    """An up / down form control (no macros) sits on the right edge of E6:E7 and steps Dashboard!E6 through the
    selectable years."""
    with zipfile.ZipFile(built_tcs.xlsx_path) as z:
        idx = openpyxl.load_workbook(z.filename, read_only=True).sheetnames.index("Dashboard") + 1
        sheet = z.read(f"xl/worksheets/sheet{idx}.xml").decode()
        rels = z.read(f"xl/worksheets/_rels/sheet{idx}.xml.rels").decode()
        ct = z.read("[Content_Types].xml").decode()
        vml_part = re.search(r'Target="/([^"]*vmlControls\d+\.vml)"', rels).group(1)
        ctrl_part = re.search(r'Target="/([^"]*ctrlProp\d+\.xml)"', rels).group(1)
        vml, ctrl = z.read(vml_part).decode(), z.read(ctrl_part).decode()
    years = res_tcs.fin.years
    assert "<legacyDrawing" in sheet and 'name="Year Spinner"' in sheet
    assert sheet.index("<drawing") < sheet.index("<legacyDrawing") < sheet.index("<controls>")
    assert f'PartName="/{ctrl_part}"' in ct and 'Extension="vml"' in ct
    assert 'objectType="Spin"' in ctrl and 'fmlaLink="$E$6"' in ctrl
    assert f'min="{years[0]}"' in ctrl and f'max="{years[-1] + 5}"' in ctrl and f'val="{years[-1]}"' in ctrl
    assert 'ObjectType="Spin"' in vml and "<x:FmlaLink>$E$6</x:FmlaLink>" in vml
    assert re.search(r"<x:Anchor>4, \d+, 5, \d+, 4, \d+, 6, \d+</x:Anchor>", vml)  # inside E6:E7