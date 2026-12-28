"""Shared pieces of the workbook writer: sheet names, number formats, colours, the build context (``Ctx``) and the cell
helpers.

Every sheet module imports from here; this module imports no sheet module.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Union

from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection, Side
from openpyxl.utils import get_column_letter

from ..brand import Palette
from ..drivers import Drivers
from ..financials import CompanyFinancials
from ..market_data import MarketData
from ..model_engine import Forecast
from ..valuation import Valuation

S_COVER, S_DASH, S_DRV, S_CB = "Cover Page", "Dashboard", "Drivers", "Cost Breakdown"
S_IS, S_PPE, S_WC, S_CF, S_BS = "Income Statement", "PP&E Schedule", "Working Capital", "Cash Flow", "Balance Sheet"
S_WACC, S_DCF, S_CALC = "CAPM & WACC", "DCF Valuation", "Dashboard_Calc"
S_VAL, S_PEERS, S_SCEN, S_AI = "Valuation Summary", "Peers", "Scenarios", "Analyst Inputs"
S_Q = "Quarterly"
S_SCH = "Schedules"
S_CHK = "Checks"
S_MC = "Monte Carlo"
S_RB = "Revenue Build"
S_RAT = "Ratios"
S_SCORES = "Scores"
S_CAP = "Capital Allocation"
S_DDM = "DDM Valuation"
BUILD_FILL = "E2EFDA"  # Drivers cells that link to the revenue build

F_NUM = '#,##0;(#,##0);0'
F_NUM1 = '#,##0.0;(#,##0.0);0.0'
F_PCT = '0.0%'
F_DAYS = '0'
F_X = '0.00"x"'
F_X1 = '0.0"x"'
F_EPS = '#,##0.00'
F_RS = '"₹ "#,##0.00'
F_DATE = 'dd-mmm-yyyy'

BLUE, BLACK, GREY = "0000FF", "000000", "7F7F7F"
OVERRIDE_FILL = "FCE4D6"  # sourced analyst input
INPUT_FILL = "FFF2CC"  # editable input (unlocked; the rest of each sheet is protected)
READONLY_INPUTS = ("fade_years", "fy1_end", "bs_date")  # structural cells in the Drivers input block (locked)
LABEL_MAX = 60  # longer row labels keep their name; the definition moves to a cell comment
THIN = Side(style="thin", color="D9D9D9")
YEAR_COL0 = 7  # Drivers!G = first forecast year

Value = Union[float, int, str, None]


def q(sheet: str) -> str:
    return f"'{sheet}'"


@dataclass
class Ctx:
    fin: CompanyFinancials
    drivers: Drivers
    forecast: Forecast
    val: Valuation
    palette: Palette
    cfg: dict
    md: Optional[MarketData]
    peers: object = None
    analyst: object = None
    flags: list = field(default_factory=list)
    snapshot: object = None  # market_data.MarketSnapshot: the one price, price date and 52-week range
    rows: Dict[str, Dict[str, int]] = field(default_factory=dict)
    drv: Dict[str, str] = field(default_factory=dict)  # driver/input key -> absolute ref (active value)
    drow: Dict[str, int] = field(default_factory=dict)  # driver key -> Drivers row
    refs: Dict[str, str] = field(default_factory=dict)  # named results (target, rating, upside, ...)
    flag_responses: Dict[str, str] = field(default_factory=dict)  # narrative answers to the flags (by code)
    monte_carlo: object = None  # monte_carlo.MonteCarloResult: stored snapshot sheet when present
    consensus: Optional[dict] = None  # consensus.compare: comparison block on the Analyst Inputs sheet

    @property
    def n_act(self) -> int:
        return self.fin.n

    @property
    def n_all(self) -> int:
        return self.fin.n + len(self.forecast.years)

    @property
    def years(self) -> List[int]:
        return list(self.fin.years) + list(self.forecast.years)

    @property
    def labels(self) -> List[str]:
        return self.fin.year_labels + self.forecast.year_labels

    @staticmethod
    def col(i: int) -> str:
        return get_column_letter(2 + i)

    @property
    def last_col(self) -> str:
        return self.col(self.n_all - 1)

    def r(self, sheet: str, key: str) -> int:
        return self.rows[sheet][key]

    def ref(self, sheet: str, key: str, i: int, absolute: bool = False) -> str:
        c = self.col(i)
        row = self.r(sheet, key)
        return f"{q(sheet)}!${c}${row}" if absolute else f"{q(sheet)}!{c}{row}"

    def dy(self, key: str, i: int) -> str:
        """Per-year driver cell for overall column index ``i`` (a forecast year)."""
        t = i - self.n_act
        return f"Drivers!${get_column_letter(YEAR_COL0 + t)}${self.drow[key]}"


def _fill(hex_: str) -> PatternFill:
    return PatternFill("solid", start_color=hex_, end_color=hex_)


def _title(ws, text: str, sub: str, pal: Palette):
    ws["A1"] = text
    ws["A1"].font = Font(name="Calibri", size=14, bold=True, color=pal.dark)
    ws["A2"] = sub
    ws["A2"].font = Font(name="Calibri", size=9, italic=True, color=GREY)


def _period_header(ws, ctx: Ctx, n_cols: Optional[int] = None):
    pal = ctx.palette
    n = ctx.n_all if n_cols is None else n_cols
    ws.column_dimensions["A"].width = LABEL_MAX
    ws["A3"] = "₹ Cr (unless stated)"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws["A4"] = "Fiscal year"
    ws["A4"].font = Font(size=8, color=GREY)
    for i in range(n):
        c = ctx.col(i)
        ws.column_dimensions[c].width = 11.5
        actual = i < ctx.n_act
        h = ws[f"{c}3"]
        h.value = ctx.labels[i]
        h.font = Font(bold=True, color=pal.text_on_dark if actual else pal.text_on_light)
        h.fill = _fill(pal.dark if actual else pal.light)
        h.alignment = Alignment(horizontal="center")
        y = ws[f"{c}4"]
        y.value = ctx.years[i]
        y.font = Font(size=8, color=GREY)
        y.alignment = Alignment(horizontal="center")
    ws.freeze_panes = "B5"
    ws.sheet_view.showGridLines = False


def _layout(keys: List[Optional[Union[str, tuple]]], start: int = 5) -> Dict[str, int]:
    out, r = {}, start
    for k in keys:
        if isinstance(k, str):
            out[k] = r
        elif isinstance(k, tuple):
            out[k[0]] = r
        r += 1
    return out


def _write_row(ws, ctx: Ctx, sheet: str, key: str, label: str, actual: Union[List[Value], Callable[[int], Value], None],
               forecast: Union[Callable[[int], Value], None], fmt: str = F_NUM, bold: bool = False,
               indent: int = 0, top_border: bool = False):
    r = ctx.r(sheet, key)
    a = _label(ws, r, 1, label)
    a.font = Font(bold=bold)
    a.alignment = Alignment(indent=indent)
    for i in range(ctx.n_all):
        is_act = i < ctx.n_act
        src = actual if is_act else forecast
        if src is None:
            continue
        v = src[i] if isinstance(src, list) else src(i)
        if v is None:
            continue
        cell = ws.cell(r, 2 + i, v)
        is_formula = isinstance(v, str) and v.startswith("=")
        cell.font = Font(bold=bold, color=BLACK if is_formula else (BLUE if not isinstance(v, str) else BLACK))
        cell.number_format = fmt
        if top_border:
            cell.border = Border(top=Side(style="thin", color="808080"))
    if top_border:
        a.border = Border(top=Side(style="thin", color="808080"))


def _section(ws, row: int, text: str, pal: Palette, width: int):
    c = _label(ws, row, 1, text)
    c.font = Font(bold=True, color=pal.dark)
    for i in range(1, width + 2):
        ws.cell(row, i).border = Border(bottom=Side(style="thin", color=pal.primary))


def _head_row(ws, row: int, heads: List[str], pal: Palette, start_col: int = 1):
    for j, h in enumerate(heads, start_col):
        c = ws.cell(row, j, h)
        c.font = Font(bold=True, color=pal.text_on_dark)
        c.fill = _fill(pal.dark)
        c.alignment = Alignment(horizontal="center", wrap_text=True)


def _put(ws, row: int, col: int, value, fmt: Optional[str] = None, bold: bool = False, color: Optional[str] = None):
    c = ws.cell(row, col, value)
    if fmt:
        c.number_format = fmt
    is_formula = isinstance(value, str) and value.startswith("=")
    c.font = Font(bold=bold, color=color or (BLACK if is_formula or isinstance(value, str) else BLUE))
    return c


def mark_input(c, sourced: bool = False, bold: Optional[bool] = None):
    """The one input style: blue font on a pale-yellow fill (orange for a sourced analyst input), unlocked while
    the rest of the sheet is protected."""
    c.fill = _fill(OVERRIDE_FILL if sourced else INPUT_FILL)
    c.font = Font(name=c.font.name, size=c.font.sz, bold=bool(c.font.bold) if bold is None else bold, color=BLUE)
    c.protection = Protection(locked=False)
    return c


def split_label(text: str) -> tuple:
    """(short label, full text or None): a label longer than ``LABEL_MAX`` keeps its name and moves the definition
    (the first long parenthesis, else the part after '=' / ':' / ';') to a cell comment."""
    if not isinstance(text, str) or len(text) <= LABEL_MAX or text.startswith("="):
        return text, None
    short = text
    i = 0
    while True:
        i = short.find(" (", i)
        if i < 0:
            break
        depth, j = 0, i + 1
        for j in range(i + 1, len(short)):
            depth += {"(": 1, ")": -1}.get(short[j], 0)
            if depth == 0:
                break
        if j - i - 2 > 12 and short[:i].strip():
            short = short[:i].rstrip()
            break
        i = j
    if len(short) > LABEL_MAX:
        for sep in (" = ", ": ", "; ", ", ", " - "):
            k = short.find(sep)
            if 0 < k <= LABEL_MAX:
                short = short[:k].rstrip()
                break
    if len(short) > LABEL_MAX:
        short = short[:LABEL_MAX - 3].rstrip() + "..."
    return short, text


def _comment(text: str) -> Comment:
    c = Comment(text, "equity-research-agent")
    c.width, c.height = 320, max(60, 15 * (len(text) // 45 + 2))
    return c


def _label(ws, row: int, col: int, text):
    """Write a row label; a long definition goes to a cell comment (see ``split_label``)."""
    short, full = split_label(text)
    c = ws.cell(row, col, short)
    if full is not None:
        c.comment = _comment(full)
    return c
