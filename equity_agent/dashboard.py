"""Tesla-style executive Dashboard + hidden Dashboard_Calc sheet.

Layout follows the reference ``Tesla Financial model`` dashboard: banner with logo
(B1:E5), "Financial Year" selector (B6:C7 / E6), seven KPI cards across F1:S7,
share-info box (T2:X7) and eight charts in two rows (rows 8-24 and 25-39).
Every figure is a formula on Dashboard_Calc, which looks values up by the year
in Dashboard!E6 with INDEX/MATCH. Colours come from the company's logo palette.
"""
from __future__ import annotations

import io
from typing import List

from openpyxl.chart import BarChart, LineChart, Reference, ScatterChart, Series
from openpyxl.chart.data_source import AxDataSource, NumDataSource, NumRef, StrRef
from openpyxl.chart.label import DataLabelList
from openpyxl.chart.legend import Legend
from openpyxl.chart.marker import Marker
from openpyxl.chart.series import DataPoint, SeriesLabel
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.chart.text import RichText, Text
from openpyxl.chart.title import Title
from openpyxl.drawing.line import LineProperties
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor, TwoCellAnchor
from openpyxl.drawing.text import CharacterProperties, Paragraph, ParagraphProperties, RegularTextRun
from openpyxl.drawing.xdr import XDRPositiveSize2D
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.utils.units import pixels_to_EMU
from openpyxl.worksheet.datavalidation import DataValidation

from .brand import text_on
from .excel.base import (F_NUM, INPUT_FILL, S_BS, S_CALC, S_CB, S_CF, S_DASH, S_DRV, S_IS, S_WC, Ctx, _fill,
                         mark_input, q)

RED = "C00000"
GREEN = "00B050"
NEUTRAL = "7F7F7F"  # card change text when no colour rule fires (zero or n/a)
HIGHLIGHT = "FFC000"  # the year picked in Dashboard!E6
LINE_DARK = "404040"
CHART_BG = "F2F2F2"

# Tesla column widths; F..S hold the seven 2-column KPI cards; T..X the share box (header T, labels U:V,
# values W:X). E is wide enough for the year and the up / down spin button on its right edge.
COL_WIDTHS = {"A": 1.5, "B": 11.2, "C": 11.2, "D": 1.5, "E": 16.5, "T": 16, "U": 13, "V": 10, "W": 13,
              "X": 15, "Y": 11.2, "Z": 11.2}
YEAR_CELL = "E6"
SPINNER_W_PX = 20  # spin button width; it covers the right edge of E6:E7
SPINNER_SHAPE_ID = 99 * 1024 + 1  # VML idmap block 99, away from the comment drawings (block 1)
CARD_COL_WIDTH = 10.5
CARDS = [  # (title, calc row key, number format, is_ratio, good_when_up)
    ("Revenue", "rev", '#,##0', False, True),
    ("COGS", "cogs", '#,##0', False, False),
    ("OPEX", "opex", '#,##0', False, False),
    ("Gross Profit", "gp", '#,##0', False, True),
    ("Net Profit", "np", '#,##0', False, True),
    ("ROA", "roa", '0.0%', True, True),
    ("ROE", "roe", '0.0%', True, True),
]
# share box rows 1-7: (key, label); values sit in W:X
SHARE_BOX = [("industry", "Industry"), ("mcap", "Market cap (₹ Cr)"), ("price", "Price (₹)"),
             ("target", "12-month target (₹)"), ("upside", "Upside to target"), ("rating", "Rating"),
             ("checks", "Model checks")]
RATING_COLOURS = {"BUY": ("006100", "C6EFCE"), "ADD": ("375623", "E2EFDA"), "REDUCE": ("9C5700", "FFEB9C"),
                  "SELL": ("9C0006", "FFC7CE")}
SLICE_GROUP_BELOW = 0.03  # "where revenue goes": uses below this share of the total go into one "Other" slice
EXPENSE_GROUP_BELOW = 0.01  # expense items below this share of expenses in every reported year join "Other"
# "where revenue goes": (label, Income Statement key, sign, side); side "in" = income column, "use" = where it goes
PIE_ROWS = [("Revenue", "sales", "", "in"), ("Other income", "other_income", "", "in"),
            ("COGS", "cogs", "", "use"), ("Operating expenses", "opex", "", "use"),
            ("Depreciation", "depreciation", "", "use"), ("Interest", "interest", "", "use"),
            ("Tax", "tax", "", "use"), ("Minority share", "minority_share", "-", "use"),
            ("Attributable profit", "profit_attributable", "", "use"), ("Other", None, "", "other")]


def _other_slice_label() -> str:
    return f"Other (each < {SLICE_GROUP_BELOW:.0%})"


def slice_format(name: str) -> str:
    """Number format of a "where revenue goes" share: the slice name and the share, nothing for a share that rounds
    to zero (conditional sections, so the hygiene pass leaves it as is; the negative section's condition is strictly
    negative, so Excel adds no second minus sign)."""
    name = name.replace('"', "'")
    return f'[>=0.005]"{name} "0%;[<=-0.005]"{name} "-0%;""'


def share_box_cell(key: str) -> str:
    """Dashboard address of a share-box value (e.g. ``share_box_cell("rating")`` -> ``"W6"``)."""
    return f"W{1 + [k for k, _ in SHARE_BOX].index(key)}"


def expense_groups(fin, threshold: float = EXPENSE_GROUP_BELOW):
    """Expense-breakup bars: (label, [expense item indexes]). Items below ``threshold`` of total expenses in every
    reported year are summed into the company's "Other ..." item when there is one, else into one "Other" bar.
    The grouping is fixed at build time (so the chart has no empty bars); the values follow Dashboard!E6."""
    items = list(fin.expense_items)
    tots = [sum(it.values[i] for it in items) for i in range(fin.n)]
    small = [k for k, it in enumerate(items)
             if all(t <= 0 or abs(it.values[i]) / t < threshold for i, t in enumerate(tots))]
    if not small or len(small) == len(items):
        return [(it.name, [k]) for k, it in enumerate(items)]
    pct = f"{threshold:.0%}"
    other = next((k for k, it in enumerate(items) if k not in small and it.name.lower().startswith("other")), None)
    out = []
    for k, it in enumerate(items):
        if k in small:
            continue
        out.append((f"{it.name} (incl. items < {pct})", [k] + small) if k == other else (it.name, [k]))
    if other is None:
        out.append((f"Other (items < {pct} each)", small))
    return out
# (from col, from row, to col, to row) as 0-based marker positions
CHART_ANCHORS = {
    "revenue": (1, 7, 9, 24), "expenses": (9, 7, 14, 24), "pie": (14, 7, 19, 24), "margins": (19, 7, 26, 24),
    "waterfall": (1, 24, 9, 39), "trade": (9, 24, 14, 39), "liquidity": (14, 24, 19, 39), "fcf": (19, 24, 26, 39),
}


# --------------------------------------------------------------------------- #
# Dashboard_Calc
# --------------------------------------------------------------------------- #
class CalcLayout:
    def __init__(self, n_items: int):
        self.year = 3
        self.kpi = {"rev": 5, "cogs": 6, "opex": 7, "gp": 8, "np": 9, "roa": 10, "roe": 11}
        self.margins = 14  # 4 rows
        self.pie = 20  # header (categories, threshold) one row above; PIE_ROWS, then a totals row
        self.pie_total = self.pie + len(PIE_ROWS)
        self.items = self.pie_total + 3
        self.n_items = n_items
        self.wf = self.items + n_items + 2  # header row; 9 steps follow
        self.trade = self.wf + 12  # 4 rows
        self.liq = self.trade + 6  # 3 rows
        # labels, revenue, growth, revenue (other years), revenue (selected year), fiscal year
        self.hist = self.liq + 5
        self.fcf = self.hist + 8  # labels, x (year - 2000), CFO - capex, selected year (x, y)
        self.info = self.fcf + 6  # share info rows


def _lookup(ctx: Ctx, sheet: str, key: str, year_cell: str) -> str:
    r = ctx.r(sheet, key)
    last = ctx.last_col
    return f"INDEX({q(sheet)}!$B${r}:${last}${r},MATCH({year_cell},{q(sheet)}!$B$4:${last}$4,0))"


def build_calc(wb, ctx: Ctx) -> CalcLayout:
    ws = wb.create_sheet(S_CALC)
    fin = ctx.fin
    groups = expense_groups(fin)
    lay = CalcLayout(len(groups))
    ws.column_dimensions["A"].width = 34
    for c in "BCDEFGHIJ":
        ws.column_dimensions[c].width = 12
    ws["A1"] = "DASHBOARD CALCULATIONS - driven by Dashboard!E6 (do not edit)"
    ws["A1"].font = Font(bold=True)
    ws.cell(lay.year, 1, "Selected year / prior year")
    ws.cell(lay.year, 2, f"={q(S_DASH)}!$E$6")
    ws.cell(lay.year, 3, f"=B{lay.year}-1")
    ws.cell(4, 1, "KPI")
    for j, h in enumerate(("Selected", "Prior", "Change"), 2):
        ws.cell(4, j, h).font = Font(bold=True)
    cur, pri = f"$B${lay.year}", f"$C${lay.year}"
    kpi_src = {"rev": (S_IS, "sales", "Revenue"), "cogs": (S_IS, "cogs", "COGS"), "opex": (S_IS, "opex", "OPEX"),
               "gp": (S_IS, "gross_profit", "Gross Profit"), "np": (S_IS, "net_profit", "Net Profit"),
               "roa": (S_BS, "roa", "ROA"), "roe": (S_BS, "roe", "ROE")}
    for key, r in lay.kpi.items():
        sheet, src, label = kpi_src[key]
        ws.cell(r, 1, label)
        ws.cell(r, 2, f"={_lookup(ctx, sheet, src, cur)}")
        ws.cell(r, 3, f'=IFERROR({_lookup(ctx, sheet, src, pri)},"n/a")')
        if key in ("roa", "roe"):
            ws.cell(r, 4, f'=IFERROR((B{r}-C{r})*100,"n/a")')
        else:
            ws.cell(r, 4, f'=IFERROR(B{r}/C{r}-1,"n/a")')

    ws.cell(lay.margins - 1, 1, "Margins (selected year)").font = Font(bold=True)
    for k, (label, key) in enumerate((("Gross margin", "gross_margin"), ("EBITDA margin", "ebitda_margin"),
                                      ("PBT margin", "pbt_margin"), ("Net margin", "net_margin"))):
        ws.cell(lay.margins + k, 1, label)
        ws.cell(lay.margins + k, 2, f"={_lookup(ctx, S_IS, key, cur)}").number_format = '0.0%'

    # where revenue goes: column C = share of revenue + other income, D = share of the uses (costs, tax, minority,
    # profit; uses below the threshold in H go into "Other"), E = slice label (blank for a zero slice), F = raw share
    p, tot = lay.pie, lay.pie_total
    hdr = p - 1
    ws.cell(hdr, 1, "Where revenue goes (selected year, ₹ Cr; negatives shown as 0)").font = Font(bold=True)
    ws.cell(hdr, 3, "Revenue + other income")
    ws.cell(hdr, 4, "Costs, tax and profit")
    ws.cell(hdr, 6, "Raw share")
    ws.cell(hdr, 7, "Group below")
    ws.cell(hdr, 8, SLICE_GROUP_BELOW).number_format = "0%"
    th = f"$H${hdr}"
    uses = [p + k for k, row in enumerate(PIE_ROWS) if row[3] == "use"]
    u1, u2 = uses[0], uses[-1]
    for k, (label, key, sign, side) in enumerate(PIE_ROWS):
        r = p + k
        if side == "other":
            ws.cell(r, 1, _other_slice_label())
            ws.cell(r, 2, f'=SUMIF($F${u1}:$F${u2},"<"&{th},$B${u1}:$B${u2})')
            ws.cell(r, 3, 0)
            ws.cell(r, 4, f'=SUMIF($F${u1}:$F${u2},"<"&{th},$F${u1}:$F${u2})')
            ws.cell(r, 6, 0)
        else:
            ws.cell(r, 1, label)
            ws.cell(r, 2, f"=MAX(0,{sign}{_lookup(ctx, S_IS, key, cur)})")
            if side == "in":
                ws.cell(r, 3, f"=IF($C${tot}>0,B{r}/$C${tot},0)")
                ws.cell(r, 4, 0)
                ws.cell(r, 6, 0)
            else:
                ws.cell(r, 3, 0)
                ws.cell(r, 6, f"=IF($D${tot}>0,B{r}/$D${tot},0)")
                ws.cell(r, 4, f"=IF(F{r}>={th},F{r},0)")
    ws.cell(tot, 1, "Totals")
    ws.cell(tot, 3, f"=SUM(B{p}:B{p + 1})")
    ws.cell(tot, 4, f"=SUM(B{u1}:B{u2})")

    ws.cell(lay.items - 1, 1, f"Expense breakup (₹ Cr, selected year; items below {EXPENSE_GROUP_BELOW:.0%} of "
                              f"expenses in every reported year grouped)").font = Font(bold=True)
    for k, (name, idx) in enumerate(groups):
        ws.cell(lay.items + k, 1, name)
        ws.cell(lay.items + k, 2, "=" + "+".join(_lookup(ctx, S_CB, f"item_{j}", cur) for j in idx))

    # waterfall
    w0 = lay.wf
    for j, h in enumerate(("P&L waterfall", "Delta", "Start", "End", "Base", "Up", "Up <0", "Down", "Down <0", "Total"), 1):
        ws.cell(w0, j, h).font = Font(bold=True)
    steps = [("Revenue", "sales", "total"), ("COGS", "cogs", "-"), ("OPEX", "opex", "-"),
             ("Other income", "other_income", "+"), ("Depreciation", "depreciation", "-"), ("Interest", "interest", "-"),
             ("Tax", "tax", "-"), ("Other items", None, "plug"), ("Net profit", "net_profit", "total")]
    for k, (label, key, kind) in enumerate(steps):
        r = w0 + 1 + k
        ws.cell(r, 1, label)
        if kind == "total":
            ws.cell(r, 2, f"={_lookup(ctx, S_IS, key, cur)}")
            ws.cell(r, 3, 0)
            ws.cell(r, 4, f"=B{r}")
            for col in range(5, 10):
                ws.cell(r, col, 0)
            ws.cell(r, 10, f"=B{r}")
            continue
        if kind == "-":
            ws.cell(r, 2, f"=-{_lookup(ctx, S_IS, key, cur)}")
        elif kind == "+":
            ws.cell(r, 2, f"={_lookup(ctx, S_IS, key, cur)}")
        else:  # balancing step so the bars end exactly at reported net profit
            ws.cell(r, 2, f"={_lookup(ctx, S_IS, 'net_profit', cur)}-D{r - 1}")
        ws.cell(r, 3, f"=D{r - 1}")
        ws.cell(r, 4, f"=C{r}+B{r}")
        S, E = f"C{r}", f"D{r}"
        lo, hi = f"MIN({S},{E})", f"MAX({S},{E})"
        cross = f"AND({lo}<0,{hi}>0)"
        ws.cell(r, 5, f"=IF({lo}>=0,{lo},IF({hi}<=0,{hi},0))")
        ws.cell(r, 6, f"=IF({E}>{S},IF({lo}>=0,{E}-{S},IF({hi}<=0,{S}-{E},{hi})),0)")
        ws.cell(r, 7, f"=IF({E}>{S},IF({cross},{lo},0),0)")
        ws.cell(r, 8, f"=IF({E}<{S},IF({lo}>=0,{S}-{E},IF({hi}<=0,{E}-{S},{hi})),0)")
        ws.cell(r, 9, f"=IF({E}<{S},IF({cross},{lo},0),0)")
        ws.cell(r, 10, 0)

    ws.cell(lay.trade - 1, 1, "Trade cycle (days)").font = Font(bold=True)
    for k, (label, key) in enumerate((("DSO", "dso"), ("DIO", "dio"), ("DPO", "dpo"), ("Cash cycle", "ccc"))):
        ws.cell(lay.trade + k, 1, label)
        ws.cell(lay.trade + k, 2, f"=IFERROR(ROUND({_lookup(ctx, S_WC, key, cur)},0),NA())")  # n/a days: a gap in the chart
    ws.cell(lay.liq - 1, 1, "Liquidity ratios (approx.)").font = Font(bold=True)
    for k, (label, key) in enumerate((("Current ratio", "current_ratio"), ("Quick ratio", "quick_ratio"),
                                      ("Cash ratio", "cash_ratio"))):
        ws.cell(lay.liq + k, 1, label)
        ws.cell(lay.liq + k, 2, f"=ROUND({_lookup(ctx, S_BS, key, cur)},2)")

    h = lay.hist
    ws.cell(h - 1, 1, "Revenue history (all years; the selected year is highlighted)").font = Font(bold=True)
    for k, label in enumerate(("Year", "Revenue", "Growth Y-o-Y", "Revenue (other years)",
                               "Revenue (selected year)", "Fiscal year")):
        ws.cell(h + k, 1, label)
    fc = lay.fcf
    ws.cell(fc - 1, 1, "Free cash flow = CFO - capex, reported and forecast (the DCF uses FCFF)").font = Font(bold=True)
    for k, label in enumerate(("Year", "Chart x (fiscal year - 2000)", "CFO - capex", "Selected year (x, y)")):
        ws.cell(fc + k, 1, label)
    yr_row = f"$B${h + 5}:${get_column_letter(1 + ctx.n_all)}${h + 5}"
    for i in range(ctx.n_all):
        col = 2 + i
        L = get_column_letter(col)
        src = ctx.col(i)
        ws.cell(h, col, ctx.labels[i])
        ws.cell(h + 1, col, f"={q(S_IS)}!{src}{ctx.r(S_IS, 'sales')}")
        if i > 0:
            P = get_column_letter(col - 1)
            ws.cell(h + 2, col, f"=IF({P}{h + 1}>0,{L}{h + 1}/{P}{h + 1}-1,NA())")
        ws.cell(h + 3, col, f"=IF({L}{h + 5}={cur},0,{L}{h + 1})")
        ws.cell(h + 4, col, f"=IF({L}{h + 5}={cur},{L}{h + 1},0)")
        ws.cell(h + 5, col, ctx.years[i])
        ws.cell(fc, col, ctx.labels[i])
        ws.cell(fc + 1, col, ctx.years[i] - 2000)
        ws.cell(fc + 2, col, f"={q(S_CF)}!{src}{ctx.r(S_CF, 'cfo')}+{q(S_CF)}!{src}{ctx.r(S_CF, 'capex')}")
    ws.cell(fc + 3, 2, f"={cur}-2000")
    ws.cell(fc + 3, 3, f"=INDEX($B${fc + 2}:${get_column_letter(1 + ctx.n_all)}${fc + 2},MATCH({cur},{yr_row},0))")

    checks = f"={ctx.refs['model_checks']}" if "model_checks" in ctx.refs else "n/a"
    info = [("Industry", fin.industry or fin.sector), ("Market cap (₹ Cr)", f"={ctx.drv['mcap']}"),
            ("Price (₹)", f"={ctx.drv['price']}"), ("12-month target (₹)", f"={ctx.refs['target']}"),
            ("Upside to target", f"={ctx.refs['upside']}"), ("Rating", f"={ctx.refs['rating']}"),
            ("Model checks", checks)]
    for k, (label, f) in enumerate(info):
        ws.cell(lay.info + k, 1, label)
        ws.cell(lay.info + k, 2, f)
    # number formats (also used by chart data labels)
    fmt_ranges = [(lay.kpi["rev"], lay.kpi["np"], "BC", "#,##0"), (lay.kpi["roa"], lay.kpi["roe"], "BC", "0.0%"),
                  (lay.kpi["rev"], lay.kpi["np"], "D", "0.0%"), (lay.kpi["roa"], lay.kpi["roe"], "D", "0.0"),
                  (lay.pie, lay.pie_total, "B", "#,##0"), (lay.pie_total, lay.pie_total, "CD", "#,##0"),
                  (lay.pie, lay.pie_total - 1, "F", "0.0%"),
                  (lay.items, lay.items + max(lay.n_items, 1) - 1, "B", "#,##0"),
                  (lay.wf + 1, lay.wf + 9, "BCDEFGHIJ", "#,##0"), (lay.trade, lay.trade + 3, "B", "0"),
                  (lay.liq, lay.liq + 2, "B", "0.00"), (lay.info + 1, lay.info + 3, "B", "#,##0.00"),
                  (lay.info + 4, lay.info + 4, "B", "+0.0%;-0.0%"), (lay.fcf + 3, lay.fcf + 3, "C", "#,##0")]
    for r1, r2, cols, fmt in fmt_ranges:
        for r in range(r1, r2 + 1):
            for col in cols:
                ws[f"{col}{r}"].number_format = fmt
    # slice shares carry their name in the number format ("COGS 58%"); a zero point prints nothing, so a series
    # (one per slice, two columns) is labelled only in the column where it has a value
    for k, row in enumerate(PIE_ROWS):
        for col in "CD":
            ws[f"{col}{lay.pie + k}"].number_format = slice_format(_other_slice_label() if row[3] == "other"
                                                                   else row[0])
    for r in (lay.hist + 1, lay.hist + 3, lay.hist + 4, lay.fcf + 2):
        for i in range(ctx.n_all):
            ws.cell(r, 2 + i).number_format = "#,##0"
    for i in range(ctx.n_all):
        ws.cell(lay.hist + 2, 2 + i).number_format = "0.0%"
        ws.cell(lay.fcf + 1, 2 + i).number_format = '"FY"00'
    ws.sheet_state = "hidden"
    return lay


# --------------------------------------------------------------------------- #
# chart helpers
# --------------------------------------------------------------------------- #
def _cp(sz: int, color: str = "404040", bold: bool = False) -> CharacterProperties:
    return CharacterProperties(sz=sz, b=bold, solidFill=color)


def _rich(sz: int = 900, color: str = "404040", bold: bool = False) -> RichText:
    cp = _cp(sz, color, bold)
    return RichText(p=[Paragraph(pPr=ParagraphProperties(defRPr=cp), endParaRPr=cp)])


def _chart_title(text: str, color: str) -> Title:
    cp = _cp(1600, color, True)
    para = Paragraph(pPr=ParagraphProperties(defRPr=cp), r=[RegularTextRun(rPr=cp, t=text)])
    return Title(tx=Text(rich=RichText(p=[para])), overlay=False)


def _base_style(ch, title: str, ctx: Ctx):
    ch.title = _chart_title(title, ctx.palette.dark)
    ch.graphical_properties = GraphicalProperties(solidFill=CHART_BG, ln=LineProperties(noFill=True))
    ch.plot_area.graphicalProperties = GraphicalProperties(noFill=True)
    ch.legend = None
    ch.roundedCorners = False


def _axes(ch, value_fmt: str = '#,##0', hide_value_axis: bool = False, hide_cat_axis: bool = False):
    ch.x_axis.delete = hide_cat_axis
    ch.y_axis.delete = hide_value_axis
    ch.y_axis.majorGridlines = None
    ch.y_axis.number_format = value_fmt
    ch.x_axis.txPr = _rich(800)
    ch.y_axis.txPr = _rich(800)
    ch.x_axis.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill="BFBFBF"))
    ch.y_axis.graphicalProperties = GraphicalProperties(ln=LineProperties(noFill=True))


def _series(ws, col: int, r1: int, r2: int, cat_col: int, title: str, color: str) -> Series:
    vals = Reference(ws, min_col=col, min_row=r1, max_row=r2)
    s = Series(vals, title=title)
    s.cat = AxDataSource(strRef=StrRef(f=f"{q(ws.title)}!${get_column_letter(cat_col)}${r1}:${get_column_letter(cat_col)}${r2}"))
    s.graphicalProperties = GraphicalProperties(solidFill=color, ln=LineProperties(solidFill=color))
    return s


def _row_series(ws, row: int, c1: int, c2: int, cat_row: int, title: str) -> Series:
    vals = Reference(ws, min_col=c1, max_col=c2, min_row=row, max_row=row)
    s = Series(vals, title=title)
    s.cat = AxDataSource(strRef=StrRef(
        f=f"{q(ws.title)}!${get_column_letter(c1)}${cat_row}:${get_column_letter(c2)}${cat_row}"))
    return s


def _labels(fmt: str, pos: str = "outEnd", sz: int = 800, color: str = "404040") -> DataLabelList:
    d = DataLabelList()
    d.showVal = True
    d.showCatName = d.showSerName = d.showPercent = d.showLegendKey = False
    d.showLeaderLines = False
    # number format comes from the source cells on Dashboard_Calc (label numFmt without
    # sourceLinked is not schema-valid and can trigger Excel's repair prompt)
    d.position = pos
    d.txPr = _rich(sz, color)
    return d


def _place(ws, ch, key: str):
    c1, r1, c2, r2 = CHART_ANCHORS[key]
    ch.anchor = TwoCellAnchor(editAs="twoCell", _from=AnchorMarker(col=c1, colOff=0, row=r1, rowOff=0),
                              to=AnchorMarker(col=c2, colOff=0, row=r2, rowOff=0))
    ws.add_chart(ch)


# --------------------------------------------------------------------------- #
# charts
# --------------------------------------------------------------------------- #
def add_charts(ws, calc, lay: CalcLayout, ctx: Ctx):
    pal = ctx.palette
    n_all, n_act = ctx.n_all, ctx.n_act

    # 1. Revenue bars (reported dark, forecast light, selected year highlighted) + growth line on its own axis;
    #    from the second year, which is the first with a growth rate
    h = lay.hist
    ch = BarChart()
    ch.type, ch.grouping, ch.overlap, ch.gapWidth = "col", "stacked", 100, 60
    s = _row_series(calc, h + 3, 3, 1 + n_all, h, "Revenue (₹ Cr)")
    s.graphicalProperties = GraphicalProperties(solidFill=pal.dark, ln=LineProperties(noFill=True))
    for i in range(n_act, n_all):
        dp = DataPoint(idx=i - 1)
        dp.graphicalProperties = GraphicalProperties(solidFill=pal.light, ln=LineProperties(noFill=True))
        s.dPt.append(dp)
    ch.series.append(s)
    s = _row_series(calc, h + 4, 3, 1 + n_all, h, "Selected year")
    s.graphicalProperties = GraphicalProperties(solidFill=HIGHLIGHT, ln=LineProperties(noFill=True))
    ch.series.append(s)
    line = LineChart()
    s = _row_series(calc, h + 2, 3, 1 + n_all, h, "Growth Y-o-Y (right)")
    s.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=LINE_DARK, w=22225))
    s.marker = Marker(symbol="circle", size=4)
    s.marker.graphicalProperties = GraphicalProperties(solidFill=LINE_DARK, ln=LineProperties(solidFill=LINE_DARK))
    s.smooth = False
    line.series.append(s)
    _base_style(ch, "Revenue (₹ Cr) and Growth Y-o-Y", ctx)
    _axes(ch, '#,##0')
    line.y_axis.axId = 200
    line.y_axis.crosses = "max"
    line.y_axis.delete = False
    line.y_axis.majorGridlines = None
    line.y_axis.number_format = '0%'
    line.y_axis.txPr = _rich(800)
    line.y_axis.graphicalProperties = GraphicalProperties(ln=LineProperties(noFill=True))
    ch += line
    ch.legend = Legend()
    ch.legend.position = "t"
    ch.legend.overlay = False
    ch.legend.txPr = _rich(750)
    _place(ws, ch, "revenue")

    # 2. Expense breakup (horizontal bar)
    ch = BarChart()
    ch.type, ch.grouping, ch.gapWidth = "bar", "clustered", 78
    r2 = lay.items + max(lay.n_items, 1) - 1
    s = _series(calc, 2, lay.items, r2, 1, "₹ Cr", pal.primary)
    s.dLbls = _labels('#,##0')
    ch.series.append(s)
    _base_style(ch, "Expense Breakup (₹ Cr)", ctx)
    _axes(ch, '#,##0', hide_value_axis=True)
    ch.x_axis.scaling.orientation = "maxMin"
    _place(ws, ch, "expenses")

    # 3. Where revenue goes: 100% stacked; left column revenue + other income, right column the uses; uses below
    #    SLICE_GROUP_BELOW are one "Other" slice; zero slices are invisible and unlabelled
    ch = BarChart()
    ch.type, ch.grouping, ch.overlap, ch.gapWidth = "col", "percentStacked", 100, 45
    p = lay.pie
    use_colours = iter(pal.shades(sum(1 for row in PIE_ROWS if row[3] == "use")))
    for k, (label, _key, _sign, side) in enumerate(PIE_ROWS):
        r = p + k
        colr = {"in": pal.dark if k == 0 else pal.light, "other": "A6A6A6"}.get(side) or next(use_colours)
        s = Series(Reference(calc, min_col=3, max_col=4, min_row=r, max_row=r),
                   title=_other_slice_label() if side == "other" else label)
        s.cat = AxDataSource(strRef=StrRef(f=f"{q(calc.title)}!$C${p - 1}:$D${p - 1}"))
        s.graphicalProperties = GraphicalProperties(solidFill=colr, ln=LineProperties(solidFill="FFFFFF"))
        s.dLbls = _labels(slice_format(label), pos="ctr", sz=750, color=text_on(colr))  # name + share, from C:D
        ch.series.append(s)
    _base_style(ch, "Where Revenue Goes", ctx)
    _axes(ch, '0%', hide_value_axis=True)
    _place(ws, ch, "pie")

    # 4. Margins (horizontal bar)
    ch = BarChart()
    ch.type, ch.grouping, ch.gapWidth = "bar", "clustered", 40
    s = _series(calc, 2, lay.margins, lay.margins + 3, 1, "Margin", pal.primary)
    s.dLbls = _labels('0.0%', pos="ctr", color=pal.text_on_primary)
    ch.series.append(s)
    _base_style(ch, "Margins", ctx)
    _axes(ch, '0.0%')
    ch.x_axis.scaling.orientation = "maxMin"
    ch.graphical_properties = GraphicalProperties(solidFill=CHART_BG, ln=LineProperties(solidFill="D9D9D9"))
    _place(ws, ch, "margins")

    # 5. P&L waterfall (stacked column with invisible base)
    ch = BarChart()
    ch.type, ch.grouping, ch.overlap, ch.gapWidth = "col", "stacked", 100, 50
    w1, w2 = lay.wf + 1, lay.wf + 9
    colours = {5: None, 6: pal.primary, 7: pal.primary, 8: RED, 9: RED, 10: pal.dark}
    names = {5: "Base", 6: "Increase", 7: "Increase", 8: "Decrease", 9: "Decrease", 10: "Total"}
    for col in (5, 6, 7, 8, 9, 10):
        s = _series(calc, col, w1, w2, 1, names[col], colours[col] or "FFFFFF")
        if colours[col] is None:
            s.graphicalProperties = GraphicalProperties(noFill=True, ln=LineProperties(noFill=True))
        ch.series.append(s)
    _base_style(ch, "P&L Waterfall (₹ Cr)", ctx)
    _axes(ch, '#,##0')
    _place(ws, ch, "waterfall")

    # 6. Trade cycle days (horizontal bar, funnel-like)
    ch = BarChart()
    ch.type, ch.grouping, ch.gapWidth = "bar", "clustered", 40
    s = _series(calc, 2, lay.trade, lay.trade + 3, 1, "Days", pal.primary)
    s.dLbls = _labels('0', pos="outEnd")
    ch.series.append(s)
    _base_style(ch, "Trade Cycle (Days)", ctx)
    _axes(ch, '0', hide_value_axis=True)
    ch.x_axis.scaling.orientation = "maxMin"
    _place(ws, ch, "trade")

    # 7. Liquidity ratios (horizontal bar, value axis deleted)
    ch = BarChart()
    ch.type, ch.grouping, ch.gapWidth = "bar", "clustered", 30
    s = _series(calc, 2, lay.liq, lay.liq + 2, 1, "x", pal.dark)
    s.dLbls = _labels('0.00', pos="inEnd", color=pal.text_on_dark)
    ch.series.append(s)
    _base_style(ch, "Liquidity Ratios (approx.)", ctx)
    _axes(ch, '0.00', hide_value_axis=True)
    ch.x_axis.scaling.orientation = "maxMin"
    _place(ws, ch, "liquidity")

    # 8. Free cash flow = CFO - capex (one definition for reported and forecast years; the DCF uses FCFF).
    #    Scatter lines: the reported series ends at the last reported year and the forecast starts at the first
    #    forecast year (a break, no joining segment, no #N/A cells); the selected year is a marker.
    fc = lay.fcf
    ch = ScatterChart()
    ch.scatterStyle = "lineMarker"
    for c1, c2, title, colr, dash in ((2, 1 + n_act, "Reported", pal.dark, None),
                                      (2 + n_act, 1 + n_all, "Forecast", pal.primary, "dash")):
        xs = Reference(calc, min_col=c1, max_col=c2, min_row=fc + 1, max_row=fc + 1)
        ys = Reference(calc, min_col=c1, max_col=c2, min_row=fc + 2, max_row=fc + 2)
        s = Series(ys, xs, title=title)
        s.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=colr, w=28575, prstDash=dash))
        s.marker = Marker(symbol="none")
        s.smooth = False
        ch.series.append(s)
    s = Series(Reference(calc, min_col=3, min_row=fc + 3), Reference(calc, min_col=2, min_row=fc + 3),
               title="Selected year")
    s.graphicalProperties = GraphicalProperties(ln=LineProperties(noFill=True))
    s.marker = Marker(symbol="circle", size=9)
    s.marker.graphicalProperties = GraphicalProperties(solidFill=HIGHLIGHT, ln=LineProperties(solidFill=LINE_DARK))
    s.smooth = False
    ch.series.append(s)
    _base_style(ch, "Free Cash Flow = CFO - Capex (₹ Cr)", ctx)
    ch.legend = Legend()
    ch.legend.position = "t"
    ch.legend.overlay = False  # reserve space, so the legend does not cover the year labels
    ch.legend.txPr = _rich(750)
    _axes(ch, '#,##0')
    ch.x_axis.number_format = '"FY"00'
    ch.x_axis.scaling.min = ctx.years[0] - 2000
    ch.x_axis.scaling.max = ctx.years[-1] - 2000
    ch.x_axis.majorUnit = 1
    ch.x_axis.majorGridlines = None
    ch.x_axis.tickLblPos = "low"
    _place(ws, ch, "fcf")


# --------------------------------------------------------------------------- #
# dashboard sheet
# --------------------------------------------------------------------------- #
def _logo_image(png: bytes):
    from openpyxl.drawing.image import Image as XLImage
    from PIL import Image

    im = Image.open(io.BytesIO(png))
    max_w, max_h = 76, 64
    scale = min(max_w / im.width, max_h / im.height)
    im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    buf.seek(0)
    xl = XLImage(buf)
    xl.width, xl.height = im.width, im.height
    off_x = max(2, (84 - im.width) // 2)
    off_y = max(2, (104 - im.height) // 2)
    xl.anchor = OneCellAnchor(_from=AnchorMarker(col=1, colOff=pixels_to_EMU(off_x), row=0, rowOff=pixels_to_EMU(off_y)),
                              ext=XDRPositiveSize2D(pixels_to_EMU(im.width), pixels_to_EMU(im.height)))
    return xl


def dashboard_header(wb, ws, ctx: Ctx, cards, kpi_rows: dict, info_row: int):
    """The standard Dashboard header on ``ws``: view settings and column widths, banner with logo (B1:E5),
    Financial Year selector (B6:C7 / E6, list validation, ``wb.year_spinner``), the KPI cards F1:S7 and the share
    box T1:X7. ``cards``: (title, key, number format, is_ratio, good_when_up) as ``CARDS``; ``kpi_rows[key]``: the
    Dashboard_Calc row with the selected-year value in B and the change in D; ``info_row``: the first of the seven
    share-info rows on Dashboard_Calc (``SHARE_BOX`` order, value in B)."""
    pal, fin = ctx.palette, ctx.fin
    ws.sheet_view.showGridLines = False
    ws.sheet_view.showRowColHeaders = False
    ws.sheet_view.zoomScale = 90
    ws.sheet_format.defaultColWidth = 11.2
    ws.sheet_format.defaultRowHeight = 15.6
    ws.sheet_properties.tabColor = pal.primary
    for k, w in COL_WIDTHS.items():
        ws.column_dimensions[k].width = w
    for i in range(14):
        ws.column_dimensions[get_column_letter(6 + i)].width = CARD_COL_WIDTH
    for r in range(1, 8):
        ws.row_dimensions[r].height = 15.6 if r != 3 else 18
    ws.row_dimensions[4].height = 18

    # banner B1:E5
    dark = _fill(pal.dark)
    for r in range(1, 6):
        for col in range(2, 6):
            ws.cell(r, col).fill = dark
    name_cells = "C1:E5" if pal.logo_png else "B1:E5"
    ws.merge_cells(name_cells)
    nm = ws[name_cells.split(":")[0]]
    nm.value = fin.name
    size = 20 if len(fin.name) <= 14 else (16 if len(fin.name) <= 24 else 13)
    nm.font = Font(name="Arial", size=size, bold=True, color=pal.text_on_dark)
    nm.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    if pal.logo_png:
        try:
            ws.add_image(_logo_image(pal.logo_png))
        except Exception:
            pass

    # financial year selector
    ws.merge_cells("B6:C7")
    ws.merge_cells("E6:E7")
    for addr in ("B6", "C6", "B7", "C7", "E6", "E7"):
        ws[addr].fill = _fill(pal.dark)
    ws["B6"] = "Financial Year"
    ws["B6"].font = Font(name="Arial", size=14, bold=True, color="E7E6E6" if pal.text_on_dark == "FFFFFF" else "000000")
    ws["B6"].alignment = Alignment(horizontal="center", vertical="center")
    ws["E6"] = fin.years[-1]
    ws["E6"].font = Font(name="Calibri", size=18, bold=True, color="E7E6E6" if pal.text_on_dark == "FFFFFF" else "000000")
    ws["E6"].alignment = Alignment(horizontal="center", vertical="center")
    mark_input(ws["E6"], bold=True)  # the one input style (Drivers!C4 and the Drivers inputs use it too)
    ws["E6"].number_format = f'[>={fin.years[-1] + 1}]0" E";[>0]0" A";0'  # 2026 A (reported) / 2027 E (forecast)
    ws["E7"].fill = _fill(INPUT_FILL)
    dv = DataValidation(type="list", formula1='"' + ",".join(str(y) for y in ctx.years) + '"', allow_blank=False,
                        showDropDown=False)
    dv.promptTitle = "Financial Year"
    dv.prompt = "Pick a fiscal year (A = reported, E = forecast)"
    ws.add_data_validation(dv)
    dv.add("E6")
    # up / down spin button next to the year; openpyxl cannot write form controls, so write_model adds it to the
    # saved file (add_year_spinner)
    wb.year_spinner = {"sheet": S_DASH, "min": ctx.years[0], "max": ctx.years[-1], "val": fin.years[-1]}

    # KPI cards F1:S7
    card_fill = _fill(pal.card_bg)
    sep = Side(style="medium", color="FFFFFF")
    for k, (title, key, fmt, is_ratio, good_when_up) in enumerate(cards):
        c1, c2 = 6 + 2 * k, 7 + 2 * k
        L1, L2 = get_column_letter(c1), get_column_letter(c2)
        for r in range(1, 8):
            for col in (c1, c2):
                cell = ws.cell(r, col)
                cell.fill = card_fill
                cell.border = Border(left=sep if col == c1 else None, right=sep if col == c2 else None)
        crow = kpi_rows[key]
        ws.merge_cells(f"{L1}1:{L2}2")
        t = ws[f"{L1}1"]
        t.value = title + ("" if is_ratio else " (₹ Cr)")
        t.font = Font(name="Arial", size=12, bold=True, color=pal.dark)
        t.alignment = Alignment(horizontal="center", vertical="center")
        ws.merge_cells(f"{L1}3:{L2}4")
        v = ws[f"{L1}3"]
        v.value = f"={q(S_CALC)}!$B${crow}"
        v.number_format = fmt
        v.font = Font(name="Calibri", size=22 if is_ratio else 18, bold=True, color="000000")
        v.alignment = Alignment(horizontal="center", vertical="center")
        ws.merge_cells(f"{L1}5:{L2}5")
        ch = ws[f"{L1}5"]
        ch.value = f"={q(S_CALC)}!$D${crow}"
        ch.number_format = '+0.0" pp";-0.0" pp";0.0" pp"' if is_ratio else '+0.0%;-0.0%;0.0%'
        ch.font = Font(name="Calibri", size=12, bold=True, color=NEUTRAL)  # zero or n/a stays grey
        ch.alignment = Alignment(horizontal="center", vertical="center")
        up, down = f"AND(ISNUMBER({L1}5),{L1}5>0)", f"AND(ISNUMBER({L1}5),{L1}5<0)"
        good, bad = (up, down) if good_when_up else (down, up)  # costs: a rise is red
        ws.conditional_formatting.add(f"{L1}5", FormulaRule(formula=[good], font=Font(color=GREEN, bold=True)))
        ws.conditional_formatting.add(f"{L1}5", FormulaRule(formula=[bad], font=Font(color=RED, bold=True)))
        ws.merge_cells(f"{L1}6:{L2}6")
        lab = ws[f"{L1}6"]
        lab.value = "VS Pre Year"
        lab.font = Font(name="Calibri", size=10, color="595959")
        lab.alignment = Alignment(horizontal="center", vertical="center")

    # share box T1:X7: header T1:T7 (filled through the last row), labels U:V, values W:X
    ws.merge_cells("T1:T7")
    hdr = ws["T1"]
    short = fin.name.replace(" Ltd", "").replace(" Limited", "")
    hdr.value = f"{short}\nNSE: {fin.symbol}"
    hdr.font = Font(name="Arial", size=13, bold=True, color=pal.text_on_light)
    hdr.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for r in range(1, 8):
        ws.cell(r, 20).fill = _fill(pal.light)
    fmts = {"mcap": F_NUM, "price": '#,##0.00', "target": '#,##0.00', "upside": '+0.0%;-0.0%;0.0%'}
    box = Side(style="thin", color="D9D9D9")
    for k, (key, label) in enumerate(SHARE_BOX):
        r = 1 + k
        if key == "price" and ctx.snapshot is not None:
            label = f"Price (₹, {ctx.snapshot.price_date_text})"
        ws.merge_cells(start_row=r, start_column=21, end_row=r, end_column=22)
        ws.merge_cells(start_row=r, start_column=23, end_row=r, end_column=24)
        a = ws.cell(r, 21, label)
        a.font = Font(name="Calibri", size=10, color="404040")
        a.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        b = ws.cell(r, 23, f"={q(S_CALC)}!$B${info_row + k}")
        b.font = Font(name="Calibri", size=10 if key == "industry" else 11, bold=True)
        b.alignment = Alignment(horizontal="center" if key in ("rating", "checks") else "left", vertical="center",
                                shrink_to_fit=True, indent=0 if key in ("rating", "checks") else 1)
        if key in fmts:
            b.number_format = fmts[key]
        for col in range(21, 25):
            ws.cell(r, col).border = Border(top=box, bottom=box, left=box if col in (21, 23) else None,
                                            right=box if col in (22, 24) else None)
    rc = share_box_cell("rating")
    for rating, (font_c, fill_c) in RATING_COLOURS.items():
        ws.conditional_formatting.add(rc, FormulaRule(formula=[f'${rc[0]}${rc[1:]}="{rating}"'],
                                                      font=Font(color=font_c, bold=True), fill=_fill(fill_c)))
    uc = share_box_cell("upside")
    ws.conditional_formatting.add(uc, FormulaRule(formula=[f"AND(ISNUMBER({uc}),{uc}>0)"],
                                                  font=Font(color="006100", bold=True)))
    ws.conditional_formatting.add(uc, FormulaRule(formula=[f"AND(ISNUMBER({uc}),{uc}<0)"],
                                                  font=Font(color="9C0006", bold=True)))
    cc = share_box_cell("checks")  # master status of the Checks sheet
    ws.conditional_formatting.add(cc, FormulaRule(formula=[f'${cc[0]}${cc[1:]}="OK"'],
                                                  font=Font(color="006100", bold=True), fill=_fill("C6EFCE")))
    ws.conditional_formatting.add(cc, FormulaRule(formula=[f'LEFT(${cc[0]}${cc[1:]},4)="FAIL"'],
                                                  font=Font(color="9C0006", bold=True), fill=_fill("FFC7CE")))


def build_dashboard(wb, ctx: Ctx):
    fin = ctx.fin
    lay = build_calc(wb, ctx)
    calc = wb[S_CALC]
    ws = wb[S_DASH]
    dashboard_header(wb, ws, ctx, CARDS, lay.kpi, lay.info)

    add_charts(ws, calc, lay, ctx)

    view = "consolidated" if fin.consolidated else "standalone"
    note = ws.cell(41, 2, f"Source: Screener.in ({view}) fetched {fin.fetched_at}. A = reported, E = model forecast "
                          f"({'Base' if ctx.forecast.scenario == 'base' else ctx.forecast.scenario} scenario switch in "
                          f"Drivers!C4). Every chart follows the year in E6 (highlighted in the revenue and cash-flow "
                          f"charts). Free cash flow = CFO - capex (the DCF uses FCFF). Liquidity ratios are "
                          f"approximations. Not investment advice.")
    note.font = Font(size=8, italic=True, color="7F7F7F")
    return lay


# --------------------------------------------------------------------------- #
# year spin button (form control, added to the saved file)
# --------------------------------------------------------------------------- #
_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_REL_VML = _NS_R + "/vmlDrawing"
_REL_CTRL = _NS_R + "/ctrlProp"
_CT_CTRL = "application/vnd.ms-excel.controlproperties+xml"
_CT_VML = "application/vnd.openxmlformats-officedocument.vmlDrawing"
_EMU_PX = 9525


def _col_px(width: float) -> int:
    """Excel's pixel width of a column (Calibri 11, maximum digit width 7 px)."""
    return int(width * 7 + 0.5)


def _spinner_box():
    """(left, top, right, bottom) of the spin button: VML anchor terms (0-based column / row, pixel offset) plus
    the sheet position in points for the VML style."""
    e_px = _col_px(COL_WIDTHS["E"])
    left_off, right_off = e_px - SPINNER_W_PX - 2, e_px - 2
    top_off, bottom_off = 1, 19  # rows 6 and 7 are 15.6 pt (about 21 px) each
    x_pt = sum(_col_px(COL_WIDTHS[c]) for c in "ABCD") * 0.75 + left_off * 0.75
    y_pt = 15.6 * 3 + 18 * 2 + top_off * 0.75  # rows 1-5
    h_px = 21 + bottom_off - top_off
    return {"col": 4, "left": left_off, "right": right_off, "row1": 5, "top": top_off, "row2": 6, "bottom": bottom_off,
            "x_pt": x_pt, "y_pt": y_pt, "w_pt": SPINNER_W_PX * 0.75, "h_pt": h_px * 0.75}


def _spinner_vml(spec: dict, link: str) -> str:
    b = _spinner_box()
    sid = SPINNER_SHAPE_ID
    return (
        '<xml xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office" '
        'xmlns:x="urn:schemas-microsoft-com:office:excel">'
        f'<o:shapelayout v:ext="edit"><o:idmap v:ext="edit" data="{sid // 1024}"/></o:shapelayout>'
        '<v:shapetype id="_x0000_t201" coordsize="21600,21600" o:spt="201" path="m,l,21600r21600,l21600,xe">'
        '<v:stroke joinstyle="miter"/><v:path shadowok="f" o:extrusionok="f" strokeok="f" fillok="f" '
        'o:connecttype="rect"/><o:lock v:ext="edit" shapetype="t"/></v:shapetype>'
        f'<v:shape id="_x0000_s{sid}" type="#_x0000_t201" style="position:absolute;margin-left:{b["x_pt"]:.2f}pt;'
        f'margin-top:{b["y_pt"]:.2f}pt;width:{b["w_pt"]:.2f}pt;height:{b["h_pt"]:.2f}pt;z-index:1" filled="f" '
        'fillcolor="window [65]" stroked="f" strokecolor="windowText [64]" o:insetmode="auto">'
        '<o:lock v:ext="edit" rotation="t"/>'
        '<x:ClientData ObjectType="Spin">'
        f'<x:Anchor>{b["col"]}, {b["left"]}, {b["row1"]}, {b["top"]}, {b["col"]}, {b["right"]}, {b["row2"]}, '
        f'{b["bottom"]}</x:Anchor>'
        '<x:PrintObject>False</x:PrintObject><x:AutoFill>False</x:AutoFill>'
        f'<x:Val>{spec["val"]}</x:Val><x:Min>{spec["min"]}</x:Min><x:Max>{spec["max"]}</x:Max>'
        f'<x:Inc>1</x:Inc><x:Page>1</x:Page><x:FmlaLink>{link}</x:FmlaLink>'
        '</x:ClientData></v:shape></xml>')


def _spinner_ctrl_prop(spec: dict, link: str) -> str:
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<formControlPr xmlns="http://schemas.microsoft.com/office/spreadsheetml/2009/9/main" objectType="Spin" '
            f'fmlaLink="{link}" max="{spec["max"]}" min="{spec["min"]}" page="1" val="{spec["val"]}"/>')


def _spinner_controls(ctrl_rid: str) -> str:
    b = _spinner_box()

    def marker(tag, row, off_px):
        return (f'<{tag}><xdr:col>{b["col"]}</xdr:col><xdr:colOff>{b["left" if tag == "from" else "right"] * _EMU_PX}'
                f'</xdr:colOff><xdr:row>{row}</xdr:row><xdr:rowOff>{off_px * _EMU_PX}</xdr:rowOff></{tag}>')

    return ('<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
            'xmlns:x14="http://schemas.microsoft.com/office/spreadsheetml/2009/9/main" '
            'xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
            f'xmlns:r="{_NS_R}"><mc:Choice Requires="x14"><controls>'
            '<mc:AlternateContent><mc:Choice Requires="x14">'
            f'<control shapeId="{SPINNER_SHAPE_ID}" r:id="{ctrl_rid}" name="Year Spinner">'
            '<controlPr defaultSize="0" print="0" autoPict="0" altText="Financial year up / down">'
            '<anchor moveWithCells="1">'
            f'{marker("from", b["row1"], b["top"])}{marker("to", b["row2"], b["bottom"])}'
            '</anchor></controlPr></control></mc:Choice></mc:AlternateContent>'
            '</controls></mc:Choice></mc:AlternateContent>')


def add_year_spinner(path, spec: dict) -> None:
    """Add an up / down spin button (Excel form control, no macros) linked to Dashboard!E6 to the saved workbook at
    ``path``. ``spec``: sheet title, min / max year and the starting value. Excel reads the VML shape and the
    control properties; viewers without form controls (LibreOffice, openpyxl) ignore them and keep the dropdown."""
    import os
    import re
    import zipfile
    from pathlib import Path

    from .recalc import _sheet_files

    path = Path(path)
    col, row = re.match(r"([A-Z]+)(\d+)$", YEAR_CELL).groups()
    link = f"${col}${row}"
    with zipfile.ZipFile(path) as zin:
        sheet_part = _sheet_files(zin)[spec["sheet"]]
        folder, name = sheet_part.rsplit("/", 1)
        rels_part = f"{folder}/_rels/{name}.rels"
        names = set(zin.namelist())
        n = 1
        while f"xl/ctrlProps/ctrlProp{n}.xml" in names or f"xl/drawings/vmlControls{n}.vml" in names:
            n += 1
        ctrl_part, vml_part = f"xl/ctrlProps/ctrlProp{n}.xml", f"xl/drawings/vmlControls{n}.vml"
        vml_rid, ctrl_rid = "rIdYearSpinVml", "rIdYearSpinCtrl"

        sheet = zin.read(sheet_part).decode("utf-8")
        if "<legacyDrawing" in sheet:  # a sheet has one VML part; the Dashboard has no comments
            raise RuntimeError(f"{spec['sheet']} already has a VML drawing; spin button not added")
        extra = f'<legacyDrawing xmlns:r="{_NS_R}" r:id="{vml_rid}"/>' + _spinner_controls(ctrl_rid)
        m = re.search(r"<drawing\b[^>]*/>", sheet)
        if m:
            sheet = sheet[:m.end()] + extra + sheet[m.end():]
        else:
            m = re.search(r"<(?:tableParts|extLst)\b|</worksheet>", sheet)
            sheet = sheet[:m.start()] + extra + sheet[m.start():]

        new_rels = (f'<Relationship Type="{_REL_VML}" Target="/{vml_part}" Id="{vml_rid}"/>'
                    f'<Relationship Type="{_REL_CTRL}" Target="/{ctrl_part}" Id="{ctrl_rid}"/>')
        if rels_part in names:
            rels = zin.read(rels_part).decode("utf-8").replace("</Relationships>", new_rels + "</Relationships>")
        else:
            rels = (f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{new_rels}'
                    '</Relationships>')

        ct = zin.read("[Content_Types].xml").decode("utf-8")
        if 'Extension="vml"' not in ct:
            ct = ct.replace("<Default ", f'<Default Extension="vml" ContentType="{_CT_VML}"/><Default ', 1)
        ct = ct.replace("</Types>", f'<Override PartName="/{ctrl_part}" ContentType="{_CT_CTRL}"/></Types>')

        replace = {sheet_part: sheet, rels_part: rels, "[Content_Types].xml": ct}
        tmp = path.with_name(path.name + ".spinner")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = replace.pop(item.filename, None)
                zout.writestr(item, data.encode("utf-8") if data is not None else zin.read(item.filename))
            for part, data in replace.items():  # a rels part the sheet did not have yet
                zout.writestr(part, data.encode("utf-8"))
            zout.writestr(vml_part, _spinner_vml(spec, link).encode("utf-8"))
            zout.writestr(ctrl_part, _spinner_ctrl_prop(spec, link).encode("utf-8"))
    os.replace(tmp, path)