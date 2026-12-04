"""Write the financial model workbook.

Actual years are typed-in reported values (blue font). Forecast years are Excel
formulas (black font) that reference the Drivers sheet, so the scenario switch
(Drivers!C4: 1 Base, 2 Bull, 3 Bear) re-runs the whole forecast and valuation.
Each driver also has one cell per forecast year (Drivers!G:K): working-capital
days glide from the last reported year, and sourced analyst overrides are typed
there (orange fill, cell comment with the source). The Python engine in
``model_engine.py`` / ``valuation.py`` computes the same numbers; tests
recalculate the workbook and compare.

The only stored (non-formula) model results are the bull / base / bear columns and
the reverse-DCF grid on the Scenarios sheet (snapshot at build); its check cells
prove the live scenario equals its stored value. The Checks sheet holds the
integrity checks and the master status shown on the Cover and the Dashboard; the
Cover is written last so its values link to the model.

Hygiene (``_finalize``): one input style (``mark_input``: yellow, or orange for a
sourced analyst input; the only unlocked cells), every sheet protected without a
password, number formats without negative zero (``safe_format``), print areas and
titles, and names for the main inputs and results. ``write_model`` stores cached
values with LibreOffice when it is installed (``recalc.cache_values``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Dict, List, Optional, Union

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.properties import CalcProperties
from openpyxl.worksheet.datavalidation import DataValidation

from .brand import Palette
from .checks import CATEGORY_TITLES, COMPANY, company_flags, flag_title, model_flags
from .drivers import DRIVER_ORDER, GLIDE_KEYS, YEAR_DRIVERS, Drivers
from .financials import CompanyFinancials, cost_of_revenue_label, opex_label
from .market_data import MarketData
from .model_engine import Forecast
from .peers import EV_EBITDA_RANGE
from .valuation import EPS_STEPS, G_STEPS, PE_STEPS, SHARE_BAND, WACC_STEPS, Valuation, fy1_end_date, min_spread

S_COVER, S_DASH, S_DRV, S_CB = "Cover Page", "Dashboard", "Drivers", "Cost Breakdown"
S_IS, S_PPE, S_WC, S_CF, S_BS = "Income Statement", "PP&E Schedule", "Working Capital", "Cash Flow", "Balance Sheet"
S_WACC, S_DCF, S_CALC = "CAPM & WACC", "DCF Valuation", "Dashboard_Calc"
S_VAL, S_PEERS, S_SCEN, S_AI = "Valuation Summary", "Peers", "Scenarios", "Analyst Inputs"
S_Q = "Quarterly"
S_SCH = "Schedules"
S_CHK = "Checks"
S_RB = "Revenue Build"
S_RAT = "Ratios"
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
READONLY_INPUTS = ("fade_years", "fy1_end")  # structural cells in the Drivers input block (locked)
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


# --------------------------------------------------------------------------- #
# styling helpers
# --------------------------------------------------------------------------- #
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


# --------------------------------------------------------------------------- #
# layouts (row numbers must be known before formulas reference other sheets)
# --------------------------------------------------------------------------- #
IS_KEYS = ["sales", "growth", "cogs", "gross_profit", "gross_margin", "opex", "ebitda", "ebitda_margin", None,
           "other_income", "exceptional_items", "depreciation", "ebit", "interest", "pbt", "pbt_margin", "tax",
           "tax_rate", "net_profit", "net_margin", "minority_share", "profit_attributable", "exceptional_items_at",
           "adjusted_pat", "profit_for_pe", None, "eps", "eps_adj", "dividend_payout", "dividends"]
PPE_KEYS = ["opening_net", "capex", "cwip_increase", "lease_additions", "depreciation", "other_movements",
            "closing_net", None, "gross_block", "retirements", "acc_dep", "cwip", None, ("h_build",), "growth",
            "lease_dep", "non_lease_dep", "capex_maint", "delta_sales", "capex_growth", None, ("h_ratios",),
            "capex_pct", "dep_rate_hist", "retire_rate_hist", "s2c_hist", "cwip_ratio_hist"]
SCH_KEYS = [("h_lease",), "lease_open", "lease_add", "lease_repaid", "lease_close", "lease_repay_rate",
            "lease_add_pct", None,
            ("h_debt",), "debt_open", "debt_net", "debt_close", "total_borrowings", "interest", "interest_rate", None,
            ("h_mi",), "mi_open", "mi_share", "mi_div", "mi_other", "mi_close", None,
            ("h_shares",), "shares", None,
            ("h_ev",), "ev_date", "ev_mcap", "ev_debt", "ev_mi", "ev_cash", "ev_inv", "ev", "ev_ebitda_ttm", "ev_ebitda"]
WC_KEYS = ["receivables", "inventory", "trade_payables", "other_ca", "other_liab", "nwc", "delta_nwc", None,
           "loans_advances", None, "dso", "dio", "dpo", "ccc"]
CF_KEYS = ["net_profit", "depreciation", "wc_other", "cfo", None, "capex", "other_investing", "cfi", None,
           "dividends", "minority_dividends", "lease_repaid", "other_financing", "cff", None, "net_cash_flow",
           "opening_cash", "closing_cash", None, "fcf", None, "cash_check"]
BS_KEYS = [("h_le",), "equity_capital", "reserves", "total_equity", "minority_interest", "lt_borrowings",
           "st_borrowings", "lease_liabilities", "other_borrowings", "borrowings", "trade_payables", "other_liab",
           "total_liabilities", None, ("h_a",), "fixed_assets", "cwip", "investments", "receivables", "inventory", "cash",
           "other_ca", "loans_advances", "total_assets", None, "balance_check", None, ("h_r",), "roa", "roe", "roce",
           "debt_equity", "invested_capital", "current_assets", "current_liabilities", "current_ratio", "quick_ratio",
           "cash_ratio"]


def _cb_keys(fin: CompanyFinancials) -> List:
    items = sorted(range(len(fin.expense_items)), key=lambda k: fin.expense_items[k].kind != "COGS")
    keys: List = [("h_items",)]
    keys += [f"item_{k}" for k in items]
    keys += [None, "total_cogs", "total_opex", "total_items", "reported_expenses", "rounding", None, ("h_pct",)]
    keys += [f"pct_{k}" for k in items]
    return keys


def build_layouts(ctx: Ctx):
    ctx.rows[S_IS] = _layout(IS_KEYS)
    ctx.rows[S_PPE] = _layout(PPE_KEYS)
    ctx.rows[S_WC] = _layout(WC_KEYS)
    ctx.rows[S_CF] = _layout(CF_KEYS)
    ctx.rows[S_BS] = _layout(BS_KEYS)
    ctx.rows[S_SCH] = _layout(SCH_KEYS)
    ctx.rows[S_CB] = _layout(_cb_keys(ctx.fin))
    if rb_provided(ctx):
        ctx.rows[S_RB] = _layout(_rb_keys(ctx.drivers.revenue_build))


def rb_provided(ctx: Ctx) -> bool:
    rb = ctx.drivers.revenue_build
    return rb is not None and rb.provided


def _rb_keys(rb) -> List:
    keys: List = []
    if rb.tpl.company_kpis:
        keys += [("h_co",)] + [f"c_{k.key}" for k in rb.tpl.company_kpis] + [None]
    keys += [("h_seg",)]
    for j, s in enumerate(rb.segments):
        keys += [(f"s{j}_head",), f"s{j}_rev", f"s{j}_growth"]
        keys += [f"s{j}_{k.key}" for k in rb.tpl.segment(s.kind).kpis if k.key != "revenue_cr"]
        keys += [f"s{j}_ebitda"] if rb.has_ebitda else []
        keys += [f"s{j}_share", None]
    keys += [("h_total",), "seg_total", "reported", "recon", "recon_pct", "cons", "cons_growth", None]
    if rb.has_ebitda:
        keys += [("h_ebitda",), "seg_ebitda", "reported_ebitda", "elim", "elim_pct", "cons_ebitda", "cons_margin",
                 None]
    keys += [("h_scen",), "offset", "scen_rev", "scen_growth", None, ("h_check",), "gap", "fy1_q"]
    if rb.tpl.cross_check is not None:
        keys += ["xc_implied", "xc_gap"]
    return keys


# --------------------------------------------------------------------------- #
# Drivers
# --------------------------------------------------------------------------- #
def write_drivers(wb, ctx: Ctx):
    ws = wb.create_sheet(S_DRV)
    pal, fin, n = ctx.palette, ctx.fin, ctx.n_act
    _title(ws, f"{fin.name} - Forecast Drivers & Valuation Inputs",
           f"History = {len(ctx.drivers.window_years)}-year figures "
           f"(FY{ctx.drivers.window_years[0] % 100:02d}-FY{ctx.drivers.window_years[-1] % 100:02d}). Revenue growth "
           "and EBITDA margin run from FY1 to long-run anchors (rows below the inputs). "
           "Yellow cells are inputs you can edit; orange cells are sourced analyst inputs; other cells are protected "
           "(no password).", pal)
    ws.column_dimensions["A"].width = LABEL_MAX
    ws["A5"] = "₹ Cr unless stated; rates as % (decimals)"
    ws["A5"].font = Font(size=9, italic=True, color=GREY)
    for c, w in zip("BCDEF", (12, 11, 11, 11, 11)):
        ws.column_dimensions[c].width = w
    nf = len(ctx.forecast.years)
    for t in range(nf):
        ws.column_dimensions[get_column_letter(YEAR_COL0 + t)].width = 10
    basis_col = YEAR_COL0 + nf
    ws.column_dimensions[get_column_letter(basis_col)].width = 80
    ws["A4"] = "Scenario (1 = Base, 2 = Bull, 3 = Bear)"
    ws["A4"].font = Font(bold=True)
    ws["C4"] = 1
    mark_input(ws["C4"], bold=True)
    ws["C4"].alignment = Alignment(horizontal="center")
    ws["D4"] = '=CHOOSE($C$4,"Base","Bull","Bear")'
    ws["D4"].font = Font(bold=True)
    dv = DataValidation(type="list", formula1='"1,2,3"', allow_blank=False)
    ws.add_data_validation(dv)
    dv.add("C4")
    heads = ["Driver", "Historical", "Base", "Bull", "Bear", "Active"] + ctx.forecast.year_labels + ["Basis"]
    _head_row(ws, 6, heads, pal)

    # row numbers first: driver rows, then the input block, then the long-run anchors
    r = 7
    for key in DRIVER_ORDER:
        ctx.drow[key] = r
        ctx.drv[key] = f"Drivers!$F${r}"
        r += 1
    r_inputs0 = r + 2
    inputs = _driver_inputs(ctx)
    for j, (key, *_rest) in enumerate(inputs):
        ctx.drv[key] = f"Drivers!$C${r_inputs0 + j}"
    glide_ref = ctx.drv["glide"]
    r_shares = r_inputs0 + len(inputs)
    ctx.drv["shares"] = f"Drivers!$C${r_shares}"
    r_sc0 = r_shares + 3  # scenario valuation inputs (section title on r_sc0)
    for j, key in enumerate(SC_KEYS, r_sc0 + 1):
        ctx.drow[key] = j
    for key, ref in (("wacc_off", "sc_wacc"), ("g_off", "sc_g"), ("pe_mult", "sc_pe"), ("ev_mult", "sc_ev")):
        ctx.drv[key] = f"Drivers!$F${ctx.drow[ref]}"
    ctx.drv["g_rf_margin"] = f"Drivers!$C${ctx.drow['sc_g_margin']}"
    arow = _anchor_rows(ctx, r_sc0 + len(SC_KEYS) + 3)
    ctx.rows[S_DRV] = arow
    wc_rows = _layout(WC_KEYS)
    last_a = ctx.col(n - 1)
    drow = ctx.drow
    path_cells = {"sales_growth": ("a_g_start", "a_g_scale"), "ebitda_margin": ("a_m_start", "a_m_scale")}
    off_rows = {"sales_growth": ("+", "growth_offset", "-", "growth_offset"),
                "ebitda_margin": ("+", "margin_offset", "-", "margin_offset"),
                "capex_mult": ("*", "capex_bull", "*", "capex_bear")}
    for key in DRIVER_ORDER:
        d = ctx.drivers.items[key]
        r = drow[key]
        fmt = {"pct": F_PCT, "x": F_X}.get(d.unit, '0.0')
        _label(ws, r, 1, d.label)
        hist = _history_formula(ctx, key)
        if hist is not None:
            h = ws.cell(r, 2, hist)
            h.number_format = fmt
            h.font = Font(color=GREY)
        if key in path_cells:
            base = f"=$C${arow['a_growth' if key == 'sales_growth' else 'a_margin']}"
        else:
            base = d.base
        bc = _put(ws, r, 3, base, fmt)
        if not (isinstance(base, str) and base.startswith("=")):
            mark_input(bc)
        if key == "ronic_share":
            mark_input(_put(ws, r, 4, d.bull, fmt))
            mark_input(_put(ws, r, 5, d.bear, fmt))
        elif key in off_rows:
            o1, k1, o2, k2 = off_rows[key]
            bull = f"=C{r}{o1}{ctx.drv[k1]}"
            if key == "ebitda_margin":  # operating expenses stay >= 0: bull margin <= gross margin
                bull = f"=MIN(C{r}{o1}{ctx.drv[k1]},1-$C${drow['cogs_pct']})"
            _put(ws, r, 4, bull, fmt)
            _put(ws, r, 5, f"=C{r}{o2}{ctx.drv[k2]}", fmt)
        else:
            _put(ws, r, 4, f"=C{r}", fmt)
            _put(ws, r, 5, f"=C{r}", fmt)
        a = ws.cell(r, 6, f"=CHOOSE($C$4,C{r},D{r},E{r})")
        a.number_format = fmt
        a.font = Font(bold=True)
        if key in YEAR_DRIVERS:
            for t in range(nf):
                col = YEAR_COL0 + t
                ov = ctx.drivers.overrides.get(key, {}).get(t)
                p = ctx.drivers.paths.get(key)
                if ov is not None and ov.kind == "build":  # base case of the Revenue Build + scenario offset
                    rb_row = {"sales_growth": "cons_growth", "ebitda_margin": "cons_margin"}[key]
                    f = f"={q(S_RB)}!{ctx.col(n + t)}{ctx.r(S_RB, rb_row)}+($F${r}-$C${r})"
                elif ov is not None:
                    f = f"={ov.value}+($F${r}-$C${r})"
                elif p is not None and t == 0:
                    v_ref, s_ref = (f"$C${arow[x]}" for x in path_cells[key])
                    f = f"={v_ref}+($F${r}-$C${r})*{s_ref}"
                elif p is not None:
                    # straight line from the latest earlier pinned year (analyst input, else FY1) to the driver value
                    t0 = max([k for k in ctx.drivers.overrides.get(key, {}) if k < t], default=0)
                    pin = f"${get_column_letter(YEAR_COL0 + t0)}${r}"
                    span = f"({ctx.drv['glide_to']}-1-{t0})"
                    f = f"={pin}+($F${r}-{pin})*IF({span}<=0,1,MIN(1,({t}-{t0})/{span}))"
                elif key in GLIDE_KEYS:
                    base0 = f"{q(S_WC)}!${last_a}${wc_rows[key]}"
                    f = f"=N({base0})+($F${r}-N({base0}))*MIN(1,{t + 1}/{glide_ref})"
                else:
                    f = f"=$F${r}"
                c = ws.cell(r, col, f)
                c.number_format = fmt
                if ov is not None and ov.kind == "build":
                    c.fill = _fill(BUILD_FILL)
                    c.comment = Comment(f"{ov.source}: base case + scenario offset", "equity-research-agent")
                elif ov is not None:
                    mark_input(c, sourced=True, bold=True)
                    c.comment = _comment(f"Analyst input: {ov.value}\nSource: {ov.source}")
        basis = d.basis + (" (clamped)" if d.clamped else "")
        if key in GLIDE_KEYS:
            basis += f"; per-year values glide from FY{fin.years[-1] % 100:02d} actual"
        if key in ctx.drivers.paths:
            p = ctx.drivers.paths[key]
            basis += (f"; {p.basis}" + (f" ({S_Q} sheet), bull / bear offset on the unreported part only"
                                        if ctx.drivers.fy1 is not None else "")
                      + "; straight line to the anchor (rows below)")
        ovs = ctx.drivers.overrides.get(key, {})
        if any(o.kind == "build" for o in ovs.values()):
            basis += f"; every forecast year from the {S_RB} sheet (green cells), which replaces the path"
        elif ovs:
            basis += "; analyst override in orange cells"
        ws.cell(r, basis_col, basis).font = Font(size=9, color=GREY)

    r = r_inputs0 - 1
    _section(ws, r, "Valuation & market inputs", pal, 6)
    r = r_inputs0
    ai = ctx.analyst
    ronic_ovr = ai.terminal_ronic if ai is not None and ai.terminal_ronic is not None else None
    attributable = fin.shares_basis.startswith("attributable")
    readonly = set(READONLY_INPUTS) | ({"mcap"} if attributable else set())
    for key, label, value, fmt, note in inputs:
        _label(ws, r, 1, label)
        formula = callable(value)
        c = ws.cell(r, 3, value() if formula else value)
        c.number_format = fmt
        c.font = Font(color=BLACK if formula else (GREY if key in readonly else BLUE))
        if not formula and key not in readonly:
            sourced = key in ("ronic_ovr", "g") and ai is not None and (
                (key == "g" and ai.terminal_growth is not None) or (key == "ronic_ovr" and ronic_ovr is not None))
            mark_input(c, sourced=sourced)
        ws.cell(r, basis_col, note).font = Font(size=9, color=GREY)
        assert ctx.drv[key] == f"Drivers!$C${r}", f"{key} cell moved"
        r += 1
    if attributable:
        # shares from the Schedules sheet (attributable profit / reported EPS); market cap = shares x price
        ws.cell(r, 1, f"Shares outstanding (Cr) = {fin.shares_basis} (Schedules)")
        c = ws.cell(r, 3, f"={q(S_SCH)}!{ctx.col(n - 1)}{ctx.r(S_SCH, 'shares')}")
        r_mcap = int(ctx.drv["mcap"].rsplit("$", 1)[1])
        ws.cell(r_mcap, 1, "Market capitalisation (₹ Cr) = shares x price")
        m = ws.cell(r_mcap, 3, f"={ctx.drv['shares']}*{ctx.drv['price']}")
        m.font = Font(color=BLACK)
        ws.cell(r_mcap, basis_col, f"Screener.in market cap {fin.market_cap_reported:,.0f} Cr (rounded)").font = \
            Font(size=9, color=GREY)
    else:
        ws.cell(r, 1, "Shares outstanding (Cr) = market cap / price")
        c = ws.cell(r, 3, f"={ctx.drv['mcap']}/{ctx.drv['price']}")
    c.number_format = '#,##0.00'
    _write_scenario_inputs(ws, ctx, r_sc0, basis_col)
    r = _write_anchors(ws, ctx, arow, basis_col) + 2
    if ctx.drivers.notes:
        ws.cell(r, 1, "Notes").font = Font(bold=True)
        for note in ctx.drivers.notes:
            r += 1
            ws.cell(r, 1, note).font = Font(size=9, color=GREY)
    ws.freeze_panes = "B7"
    ws.sheet_view.showGridLines = False


SC_KEYS = ["sc_head", "sc_wacc", "sc_g", "sc_g_margin", "sc_pe", "sc_ev"]


def _write_scenario_inputs(ws, ctx: Ctx, r0: int, basis_col: int):
    """Scenario valuation inputs: base / bull / bear and the active value (CHOOSE on C4). The P/E and EV/EBITDA rows
    are filled by ``_link_scenario_multiples`` once the Valuation Summary and Peers rows exist."""
    pal, sc, R = ctx.palette, ctx.cfg["scenarios"], ctx.drow
    _section(ws, r0, "Scenario valuation inputs (Active = CHOOSE($C$4, base, bull, bear))", pal, 6)
    _head_row(ws, R["sc_head"], ["Input", "", "Base", "Bull", "Bear", "Active"], pal)
    wo, go = sc.get("wacc_offset", {}), sc.get("terminal_growth_offset", {})
    rows = [("sc_wacc", "WACC offset (added to the CAPM WACC)", 0.0, wo.get("bull", 0.0), wo.get("bear", 0.0), F_PCT,
             "config/market.json scenarios.wacc_offset"),
            ("sc_g", "Terminal growth offset (bull capped below the risk-free rate, CAPM & WACC sheet)", 0.0,
             go.get("bull", 0.0), go.get("bear", 0.0), F_PCT, "config/market.json scenarios.terminal_growth_offset"),
            ("sc_pe", "P/E multiple (x): base / bull / bear (Valuation Summary)", None, None, None, F_X1,
             "Base = current + reversion share x (median - current); bear = MIN(current, base - 1 SD); "
             "bull = MAX(current, base + 1 SD)"),
            ("sc_ev", "Peer EV/EBITDA (x): median / 75th / 25th percentile (Peers)", None, None, None, F_X1,
             "Tukey-trimmed peer set (Peers sheet)")]
    for key, lab, b, u, e, fmt, note in rows:
        r = R[key]
        ws.cell(r, 1, lab)
        for col, val in ((3, b), (4, u), (5, e)):
            if val is not None:
                c = _put(ws, r, col, val, fmt, color=BLUE if col > 3 else BLACK)
                if col > 3:
                    mark_input(c)
        a = ws.cell(r, 6, f"=CHOOSE($C$4,C{r},D{r},E{r})")
        a.number_format = fmt
        a.font = Font(bold=True)
        ws.cell(r, basis_col, note).font = Font(size=9, color=GREY)
    r = R["sc_g_margin"]
    ws.cell(r, 1, "A higher terminal growth stays this far below the risk-free rate")
    mark_input(_put(ws, r, 3, float(sc.get("terminal_growth_rf_margin", 0.0025)), '0.00%'))
    ws.cell(r, basis_col, "config/market.json scenarios.terminal_growth_rf_margin; never below the base case").font = \
        Font(size=9, color=GREY)


def _link_scenario_multiples(wb, ctx: Ctx):
    ws, R, V = wb[S_DRV], ctx.drow, ctx.rows[S_VAL]
    vs = lambda k: f"={q(S_VAL)}!$C${V[k]}"
    for col, key in ((3, "pe_base"), (4, "pe_bull"), (5, "pe_bear")):
        _put(ws, R["sc_pe"], col, vs(key), F_X1)
    med = ctx.refs["peer_ev_ebitda"]
    for col, ref in ((3, med), (4, ctx.refs.get("peer_p75", med)), (5, ctx.refs.get("peer_p25", med))):
        _put(ws, R["sc_ev"], col, f"={ref}", F_X1)


def _history_formula(ctx: Ctx, key: str) -> Optional[str]:
    """The Drivers 'Historical' cell as a formula over the statement rows, term by term as in ``build_drivers``."""
    fin, d = ctx.fin, ctx.drivers
    L, n, c = fin.lines, fin.n, ctx.col
    if d.items[key].historical is None:
        return None
    w = len(d.window_years)
    idx = list(range(n - w, n))
    cell = lambda sheet, k_, i: f"{q(sheet)}!{c(i)}{ctx.r(sheet, k_)}"
    sales = lambda i: cell(S_IS, "sales", i)
    s = L["sales"]
    terms: List[str] = []
    if key == "sales_growth":
        k0 = n - 1 - w
        return f"=({sales(n - 1)}/{sales(k0)})^(1/{w})-1"
    if key == "cogs_pct":
        terms = [f"{cell(S_IS, 'cogs', k)}/{sales(k)}" for k in idx if s[k]]
    elif key == "ebitda_margin":
        terms = [f"{cell(S_IS, 'ebitda', k)}/{sales(k)}" for k in idx if s[k]]
    elif key == "other_income_pct":
        terms = [f"({cell(S_IS, 'other_income', k)}-{cell(S_IS, 'exceptional_items', k)})/{sales(k)}"
                 for k in idx if s[k]]
    elif key == "interest_rate":
        b = L["borrowings"]
        for k in idx:
            avg_b = (b[k] + b[k - 1]) / 2 if k > 0 else b[k]
            if avg_b > 1:
                den = (f"(({cell(S_BS, 'borrowings', k)}+{cell(S_BS, 'borrowings', k - 1)})/2)" if k > 0
                       else cell(S_BS, "borrowings", k))
                terms.append(f"{cell(S_IS, 'interest', k)}/{den}")
    elif key == "dep_rate":
        gross = d.dep_basis == "gross"
        base = fin.gross_block if gross else L["fixed_assets"]
        bkey = "gross_block" if gross else "closing_net"
        terms = [f"{cell(S_PPE, 'depreciation', k)}/{cell(S_PPE, bkey, k - 1)}" for k in idx if k > 0 and base[k - 1] > 0]
    elif key == "tax_rate":
        for k in idx:
            if L["pbt"][k] - L["exceptional_items"][k] > 0:
                adj = f"({cell(S_IS, 'pbt', k)}-{cell(S_IS, 'exceptional_items', k)})"
                terms.append(f"({adj}-{cell(S_IS, 'adjusted_pat', k)})/{adj}")
    elif key == "minority_pct":
        terms = [f"-{cell(S_IS, 'minority_share', k)}/{cell(S_IS, 'net_profit', k)}" for k in idx
                 if L["net_profit"][k] > 0]
    elif key == "sales_to_capital":
        ny = min(int(ctx.cfg["reinvestment"]["sales_to_capital_years"]), n)
        cap = lambda k: (f"({cell(S_PPE, 'closing_net', k)}+{cell(S_PPE, 'cwip', k)}"
                         f"-{cell(S_BS, 'lease_liabilities', k)})")
        terms = [f"{sales(k)}/{cap(k)}" for k in range(n - ny, n)
                 if L["fixed_assets"][k] + L["cwip"][k] - L["lease_liabilities"][k] > 0]
        return f"=MEDIAN({','.join(terms)})" if terms else None
    elif key == "cwip_ratio":
        terms = [f"{cell(S_PPE, 'cwip', k)}/{cell(S_PPE, 'capex', k)}" for k in idx if L["capex"][k] > 0]
    elif key == "retire_rate":
        terms = [f"{cell(S_PPE, 'retirements', k)}/{cell(S_PPE, 'gross_block', k - 1)}" for k in idx
                 if k > 0 and fin.gross_block[k - 1] > 0]
    elif key == "lease_repay_rate":
        lease = L["lease_liabilities"]
        terms = [f"{cell(S_SCH, 'lease_repaid', k)}/{cell(S_SCH, 'lease_open', k)}" for k in idx
                 if k > 0 and lease[k - 1] > 0]
    elif key == "lease_add_pct":
        terms = [f"{cell(S_SCH, 'lease_add', k)}/{sales(k)}" for k in idx if k > 0 and s[k]]
    elif key == "dso":
        terms = [f"{cell(S_WC, 'receivables', k)}/{sales(k)}*365" for k in idx if s[k]]
    elif key == "dio":
        terms = [f"{cell(S_WC, 'inventory', k)}/{cell(S_IS, 'cogs', k)}*365" for k in idx if L["cogs"][k] > 0]
    elif key == "dpo":
        if d.dpo_basis == "cogs":
            terms = [f"{cell(S_WC, 'trade_payables', k)}/{cell(S_IS, 'cogs', k)}*365" for k in idx if L["cogs"][k] > 0]
        else:
            terms = [f"{cell(S_WC, 'trade_payables', k)}/({cell(S_IS, 'cogs', k)}+{cell(S_IS, 'opex', k)})*365"
                     for k in idx if L["expenses"][k] > 0]
    elif key == "dividend_payout":
        terms = [cell(S_IS, "dividend_payout", k) for k in idx]
    elif key in ("other_ca_pct", "other_liab_pct"):
        row = "other_ca" if key == "other_ca_pct" else "other_liab"
        return f"={cell(S_WC, row, n - 1)}/{sales(n - 1)}"
    return f"=AVERAGE({','.join(terms)})" if terms else None


ANCHOR_KEYS = ["a_co_cagr", "a_peer_med", "a_avg", "a_floor", "a_cap", "a_growth", "a_margin_med", "a_margin",
               "a_g_start", "a_m_start", "a_g_scale", "a_m_scale"]


def _anchor_rows(ctx: Ctx, start: int) -> Dict[str, int]:
    """Row numbers of the long-run anchor block (section title on ``start``) and its peer table."""
    a = ctx.drivers.anchors
    rows = {"h_anchor": start}
    for j, k in enumerate(ANCHOR_KEYS, start + 1):
        rows[k] = j
    r = rows[ANCHOR_KEYS[-1]] + 2
    rows["h_peers"] = r
    for j, _sym in enumerate(a.peer_cagrs):
        rows[f"peer_{j}"] = r + 1 + j
    r += 1 + len(a.peer_cagrs)
    if a.fences is not None:
        for k in ("a_k", "a_q1", "a_q3", "a_lo", "a_hi"):
            rows[k] = r
            r += 1
    rows["method"] = r + 1
    return rows


def _write_anchors(ws, ctx: Ctx, R: Dict[str, int], basis_col: int) -> int:
    """Long-run anchors for revenue growth and EBITDA margin, and the FY1 start of each path; returns the last row."""
    from .drivers import PATH_CLAMPS

    fin, d, pal = ctx.fin, ctx.drivers, ctx.palette
    a = d.anchors
    n, c = fin.n, ctx.col
    sr, mr = ctx.r(S_IS, "sales"), ctx.r(S_IS, "ebitda_margin")
    fy_lr = f"FY{(fin.years[-1] + a.glide_to) % 100:02d}E"
    fy1 = ctx.forecast.year_labels[0]
    _section(ws, R["h_anchor"], f"Long-run anchors: revenue growth and EBITDA margin reach them in {fy_lr}", pal, 6)
    C = lambda k: f"$C${R[k]}"
    y0 = lambda i: f"FY{fin.years[i] % 100:02d}"
    span = a.company_span
    co = (f"=({q(S_IS)}!${c(n - 1)}${sr}/{q(S_IS)}!${c(n - 1 - span)}${sr})^(1/{span})-1"
          if a.company_cagr is not None else '="n/a"')
    peer_rows = [R[f"peer_{j}"] for j in range(len(a.peer_cagrs))]
    if a.fences is not None and peer_rows:
        rng = f"D{peer_rows[0]}:D{peer_rows[-1]}"
        pmed = f'=IF(COUNT({rng})>=2,MEDIAN({rng}),"n/a")'
    else:
        pmed = '="n/a"'
    fallback = repr(a.average) if a.company_cagr is None and a.peer_median is None else "0"
    avg = (f"=IF(ISNUMBER({C('a_peer_med')}),IF(ISNUMBER({C('a_co_cagr')}),AVERAGE({C('a_co_cagr')},"
           f"{C('a_peer_med')}),{C('a_peer_med')}),IF(ISNUMBER({C('a_co_cagr')}),{C('a_co_cagr')},{fallback}))")
    ms = a.margin_span
    cogs = f"$C${ctx.drow['cogs_pct']}"
    anchored = q_anchored(ctx)

    def start(key, q_key, hist_row):
        lo, hi = PATH_CLAMPS[key]
        if anchored:
            return f"={q_cell(q_key)}"
        if d.fy1 is not None:  # anchored in Python but not on the sheet (should not happen): the value itself
            return repr(d.paths[key].start)
        clamp = (f"MIN(MAX($B${hist_row},{lo}),{hi})" if d.items[key].historical is not None
                 else repr(d.items[key].clamp_value))
        return f"=MIN({clamp},1-{cogs})" if key == "ebitda_margin" else f"={clamp}"

    def scale(key, q_key):
        if anchored:
            return f"={q_cell(q_key)}"
        return repr(d.paths[key].scale) if d.fy1 is not None else 1

    src = "Quarterly sheet" if anchored else "3-yr figure, clamped (no quarter of the year reported)"
    rows = [
        ("a_co_cagr", f"Revenue CAGR, company, {y0(n - 1 - span)}-{y0(n - 1)} ({span} years)", co, F_PCT, ""),
        ("a_peer_med", f"Revenue CAGR, peers, {a.peer_years} years: median after Tukey trimming (table below)", pmed,
         F_PCT, "Needs at least two peers inside the fences"),
        ("a_avg", "Average of the two (the company alone when there is no peer median)", avg, F_PCT, ""),
        ("a_floor", "Floor: terminal growth", f"={ctx.drv['g']}", F_PCT, ""),
        ("a_cap", "Cap", f"={ctx.drv['growth_cap']}", F_PCT, ""),
        ("a_growth", f"Revenue growth anchor ({fy_lr}) = MIN(MAX(average, floor), cap) -> Base",
         f"=MIN(MAX({C('a_avg')},{C('a_floor')}),{C('a_cap')})", F_PCT, ""),
        ("a_margin_med", f"EBITDA margin, company median {y0(n - ms)}-{y0(n - 1)} ({ms} years)",
         f"=MEDIAN({q(S_IS)}!{c(n - ms)}{mr}:{c(n - 1)}{mr})", F_PCT, ""),
        ("a_margin", f"EBITDA margin anchor ({fy_lr}), capped at the gross margin (1 - COGS) -> Base",
         f"=MIN({C('a_margin_med')},1-{cogs})", F_PCT, ""),
        ("a_g_start", f"{fy1} revenue growth (path start, base case)",
         start("sales_growth", "fy1_growth", ctx.drow["sales_growth"]), F_PCT, src),
        ("a_m_start", f"{fy1} EBITDA margin (path start, base case)",
         start("ebitda_margin", "fy1_margin", ctx.drow["ebitda_margin"]), F_PCT, src),
        ("a_g_scale", f"Share of the bull / bear growth offset applied in {fy1}", scale("sales_growth", "growth_scale"),
         '0.000', "Unreported part of the year" if anchored else "Whole year"),
        ("a_m_scale", f"Share of the bull / bear margin offset applied in {fy1}", scale("ebitda_margin", "margin_scale"),
         '0.000', "Unreported part of the year" if anchored else "Whole year"),
    ]
    for key, label, v, fmt, note in rows:
        _label(ws, R[key], 1, label).font = Font(bold=key in ("a_growth", "a_margin"))
        _put(ws, R[key], 3, v, fmt, bold=key in ("a_growth", "a_margin"))
        if note:
            ws.cell(R[key], basis_col, note).font = Font(size=9, color=GREY)
    _head_row(ws, R["h_peers"], [f"Peer revenue CAGR, {a.peer_years} years", "", "CAGR", "In median"], pal)
    for j, (sym, v) in enumerate(a.peer_cagrs.items()):
        r = R[f"peer_{j}"]
        ws.cell(r, 1, sym)
        _put(ws, r, 3, v, F_PCT)
        if a.fences is not None:
            _put(ws, r, 4, f'=IF(AND(C{r}>={C("a_lo")},C{r}<={C("a_hi")}),C{r},"excluded")', F_PCT)
    if not a.peer_cagrs:
        ws.cell(R["h_peers"] + 1, 1, "No peer reports every yearly growth rate.").font = Font(size=9, color=GREY)
    if a.fences is not None:
        rng = f"C{peer_rows[0]}:C{peer_rows[-1]}"
        for key, label, v, fmt in (
                ("a_k", "Tukey multiple of the interquartile range", a.iqr_k, '0.0'),
                ("a_q1", "Quartile 1", f"=QUARTILE({rng},1)", F_PCT),
                ("a_q3", "Quartile 3", f"=QUARTILE({rng},3)", F_PCT),
                ("a_lo", "Lower fence = Q1 - k x (Q3 - Q1)", f"={C('a_q1')}-{C('a_k')}*({C('a_q3')}-{C('a_q1')})", F_PCT),
                ("a_hi", "Upper fence = Q3 + k x (Q3 - Q1)", f"={C('a_q3')}+{C('a_k')}*({C('a_q3')}-{C('a_q1')})", F_PCT)):
            ws.cell(R[key], 1, label)
            c = _put(ws, R[key], 3, v, fmt)
            if key == "a_k":
                mark_input(c)
    m = ws.cell(R["method"], 1, ctx.cfg["anchors"].get("method", ""))
    m.font = Font(size=9, color=GREY)
    return R["method"]


def _driver_inputs(ctx: Ctx) -> list:
    """(key, label, value, number format, note) for the valuation, market and scenario inputs on the Drivers sheet."""
    cfg, val, ai = ctx.cfg, ctx.val, ctx.analyst
    w = cfg["target_weights"]
    sc, an = cfg["scenarios"], cfg["anchors"]
    capex_mult = sc.get("capex_mult", {"bull": 1.0, "bear": 1.0})
    g_input = ai.terminal_growth if ai is not None and ai.terminal_growth is not None else cfg["terminal_growth"]
    g_note = ("Analyst input: " + ai._terminal_src) if ai is not None and ai.terminal_growth is not None \
        else cfg.get("terminal_growth_source", "")
    ronic_ovr = ai.terminal_ronic if ai is not None and ai.terminal_ronic is not None else None
    beta_note = val.beta_source + (f" (raw regression beta {val.beta_raw:.2f})" if val.beta_raw is not None else "")
    return [
        ("rf", "Risk-free rate (INR)", cfg["risk_free_rate"], F_PCT, cfg.get("risk_free_source", "")),
        ("erp", "Equity risk premium (India)", cfg["equity_risk_premium"], F_PCT, cfg.get("equity_risk_premium_source", "")),
        ("beta", "Beta (Blume-adjusted regression vs Nifty 50)", val.beta, '0.00', beta_note),
        ("g", "Terminal growth", g_input, F_PCT, g_note),
        ("w_dcf", "Target weight: DCF", w.get("dcf", 0.5), '0%', "Renormalised over available methods"),
        ("w_pe", "Target weight: P/E vs own history", w.get("pe", 0.25), '0%', ""),
        ("w_ev", "Target weight: EV/EBITDA vs peers", w.get("ev_ebitda", 0.25), '0%', ""),
        ("ntm_w", f"Share of {ctx.forecast.year_labels[0]} after the valuation date (NTM weight, DCF stub)",
         lambda: (f"=MIN(1,IF({ctx.drv['vdate']}>={ctx.drv['fy1_end']},0,"
                  f"YEARFRAC({ctx.drv['vdate']},{ctx.drv['fy1_end']},3)))"), '0.0000',
         "YEARFRAC(valuation date, FY1 end, actual/365); next-12-month weight and the share of FY1 FCFF in the DCF"),
        ("div_yield", "Dividend yield", val.dividend_yield, '0.00%', "Screener.in; used for roll-forward and total return"),
        ("roic_cap", "Cap on current ROIC", cfg.get("roic_cap", 1.0), '0%', "Limits reinvestment math for asset-light firms"),
        ("ronic_ovr", "Terminal RONIC override (blank = rule)", ronic_ovr, F_PCT,
         ("Analyst input: " + ai._terminal_src) if ronic_ovr is not None else "Blank: RONIC = WACC + share x (ROIC - WACC)"),
        ("ronic_cap", "Cap on terminal RONIC (rule only; an analyst RONIC is not capped)", cfg.get("ronic_cap", 1.0),
         '0%', cfg.get("ronic_cap_source", "config/market.json")),
        ("fade_years", "Fade years (structural, read-only)", int(cfg.get("fade_years", 5)), '0',
         "Sets the number of DCF fade columns: change fade_years in config/market.json and rebuild"),
        ("glide", "Working-capital glide years", int(cfg.get("wc_glide_years", 2)), '0',
         "Days move from the last reported year to the driver over this many years"),
        ("price", "Current share price (₹)", ctx.fin.price, F_EPS,
         (f"{ctx.snapshot.price_source}; price date {ctx.snapshot.price_date}" if ctx.snapshot is not None
          else f"Screener.in price, fetched {ctx.fin.fetched_at}")),
        ("mcap", "Market capitalisation (₹ Cr)", ctx.fin.market_cap, F_NUM, "Screener.in"),
        ("growth_offset", "Scenario offset: revenue growth (bull +, bear -)", sc.get("growth_offset", 0.03), F_PCT,
         "config/market.json scenarios"),
        ("margin_offset", "Scenario offset: EBITDA margin (bull +, bear -)", sc.get("margin_offset", 0.015), F_PCT,
         "config/market.json scenarios"),
        ("capex_bull", "Scenario multiple: capex, bull", capex_mult.get("bull", 1.0), '0.00',
         "config/market.json scenarios"),
        ("capex_bear", "Scenario multiple: capex, bear", capex_mult.get("bear", 1.0), '0.00',
         "config/market.json scenarios"),
        ("glide_to", "Revenue growth and EBITDA margin reach the long-run anchor in forecast year",
         int(an["glide_to_year"]), '0', "Straight line from FY1; config/market.json anchors"),
        ("growth_cap", "Cap on the long-run revenue growth anchor", float(an["growth_cap"]), F_PCT,
         "config/market.json anchors"),
        ("vdate", "Valuation date", date.fromisoformat(val.valuation_date), F_DATE,
         "DCF periods run from this date; run date unless config valuation_date is set"),
        ("fy1_end", f"End of {ctx.forecast.year_labels[0]} (first forecast year; read-only)", fy1_end_date(ctx.fin),
         F_DATE, f"Fiscal year ends in {ctx.fin.period_labels[-1][:3]}"),
        ("min_spread", "Minimum WACC - terminal growth spread", min_spread(cfg), F_PCT,
         "Terminal growth <= WACC - spread; ROIC and RONIC >= g + spread. config/market.json min_wacc_g_spread"),
    ] + [(f"rating_{j}", f"Rating threshold: {label} when expected total return >=", float(t), F_PCT,
          "config/market.json rating_thresholds" + (f"; below the last threshold: {cfg.get('rating_floor', 'SELL')}"
                                                    if j == len(cfg["rating_thresholds"]) - 1 else ""))
         for j, (t, label) in enumerate(cfg["rating_thresholds"])] + [
        ("share_lo", "P/E history share count: profit / EPS used above this x today's count", SHARE_BAND[0], F_X,
         "Else today's count (Valuation Summary section 1)"),
        ("share_hi", "P/E history share count: profit / EPS used below this x today's count", SHARE_BAND[1], F_X, ""),
        ("peer_ev_lo", "Peer EV/EBITDA kept above (x)", EV_EBITDA_RANGE[0], F_X1, "Peers sheet, before Tukey trimming"),
        ("peer_ev_hi", "Peer EV/EBITDA kept below (x)", EV_EBITDA_RANGE[1], F_X1, ""),
        ("stale_tol", "Snapshot check tolerance (₹ per share)", 0.01, '0.00',
         "Scenarios sheet: a live value further than this from its stored value is STALE"),
    ]


# --------------------------------------------------------------------------- #
# Income statement
# --------------------------------------------------------------------------- #
def write_revenue_build(wb, ctx: Ctx):
    """Segment revenue from sourced KPIs (template formula), reconciled to reported revenue in the base year; the
    active-scenario revenue row feeds the Income Statement. Without a build: a note on the top-down fallback."""
    from .revenue_build import BASE_YEAR_TOLERANCE, FALLBACK_WARNING, FY1_LINT, REGISTRY

    ws = wb.create_sheet(S_RB)
    pal, fin, n = ctx.palette, ctx.fin, ctx.n_act
    rb = ctx.drivers.revenue_build
    if not rb_provided(ctx):
        detected = REGISTRY[rb.detected if rb is not None else "generic"]
        _title(ws, f"{fin.name} - Revenue build", f"{FALLBACK_WARNING}: revenue growth follows the Drivers path.", pal)
        ws.column_dimensions["A"].width = 110
        lines = [f"Template for this company ({fin.sector} / {fin.industry}): {detected.label}. {detected.description}."]
        if detected.builds:
            lines.append(f"Formula: {detected.formula_text}. KPIs per segment (each sourced, >= 3 reported years plus "
                         f"every forecast year): " + ", ".join(k.label for k in detected.kpis) + "."
                         + (" Company KPIs: " + ", ".join(k.label for k in detected.company_kpis) + "."
                            if detected.company_kpis else ""))
        lines.append("Supply analyst_inputs.revenue_build to replace the top-down path (see the research pack).")
        for j, text in enumerate(lines, 4):
            ws.cell(j, 1, text)
        ws.sheet_view.showGridLines = False
        return
    tpl, R, c = rb.tpl, ctx.rows[S_RB], ctx.col
    _title(ws, f"{fin.name} - Revenue build ({tpl.label.lower()} template)",
           f"Per segment: {tpl.formula_text}. Blue = reported inputs, orange = sourced forecast inputs. The active-"
           "scenario revenue row feeds the Income Statement.", pal)
    _period_header(ws, ctx)
    col_of = {y: i for i, y in enumerate(fin.years)}
    base_i = col_of[rb.base_year]
    nf = len(ctx.forecast.years)
    fc_cols = range(n, n + nf)
    hist_cols = [col_of[y] for y in rb.hist_years]
    width = ctx.n_all

    def put(key, i, v, fmt=F_NUM, bold=False, fill=None):
        cell = _put(ws, R[key], 2 + i, v, fmt, bold=bold)
        if fill:
            cell.fill = _fill(fill)
        return cell

    def label(key, text, bold=False, note=None):
        a = ws.cell(R[key], 1, text)
        a.font = Font(bold=bold)
        if note:
            a.comment = Comment(note, "equity-research-agent")

    fmt_of = lambda kpi: {"pct": F_PCT, "inr": F_EPS, "lakh": F_EPS}.get(kpi.unit, F_NUM)

    def kpi_rows(sb, specs, key_of, indent="  "):
        """Reported (blue) and sourced forecast (orange) KPI values; projected KPIs are formulas (below)."""
        for kpi in specs:
            if kpi.key == "revenue_cr":
                continue
            label(key_of(kpi.key), f"{indent}{kpi.label}" + (" %" if kpi.unit == "pct" else ""),
                  note=f"Source: {sb.sources[kpi.key]}")
            for y, v in sb.history[kpi.key].items():
                put(key_of(kpi.key), col_of[y], v, fmt_of(kpi))
            if kpi.project is None:
                for t, v in enumerate(sb.forecast.get(kpi.key, [])):
                    put(key_of(kpi.key), n + t, v, fmt_of(kpi), fill=OVERRIDE_FILL)

    co_cells = lambda i: {}
    if tpl.company_kpis:
        _section(ws, R["h_co"], "Company KPIs (one set for all segments)", pal, width)
        kpi_rows(rb.company, tpl.company_kpis, lambda key: f"c_{key}", indent="")
        co_cells = lambda i: {kpi.key: f"{c(i)}{R['c_' + kpi.key]}" for kpi in tpl.company_kpis}

    _section(ws, R["h_seg"], f"Segment build: {tpl.formula_text}", pal, width)
    for j, s in enumerate(rb.segments):
        k = lambda key: f"s{j}_{key}"
        st = tpl.segment(s.kind)
        ws.cell(R[k("head")], 1, s.name + (f" ({st.formula_text})" if s.kind else "")).font = Font(
            bold=True, color=pal.dark)
        rev, gr = R[k("rev")], R[k("growth")]
        label(k("rev"), "  Revenue (₹ Cr)", True, f"Source: {s.sources['revenue_cr']}")
        label(k("growth"), "  Revenue growth %")
        hist = s.history["revenue_cr"]
        for y, v in hist.items():
            i = col_of[y]
            put(k("rev"), i, v, bold=True)
            if y - 1 in hist:
                put(k("growth"), i, f"={c(i)}{rev}/{c(i - 1)}{rev}-1", F_PCT)
        kpi_rows(s, st.kpis, k)
        cells = lambda i: {**co_cells(i), **{kpi.key: f"{c(i)}{R[k(kpi.key)]}" for kpi in st.kpis
                                             if kpi.key != "revenue_cr"}}
        for i in fc_cols:
            for kpi in st.kpis:
                if kpi.project is not None:
                    put(k(kpi.key), i, "=" + kpi.excel_project(cells(i), cells(i - 1)), fmt_of(kpi))
            put(k("growth"), i, "=" + st.excel_growth(cells(i), cells(i - 1)), F_PCT)
            put(k("rev"), i, f"={c(i - 1)}{rev}*(1+{c(i)}{gr})", bold=True)
        if rb.has_ebitda:
            label(k("ebitda"), "  EBITDA (₹ Cr) = revenue x EBITDA margin")
            mrow = R[k(tpl.margin_kpi)]
            for i in [col_of[y] for y in hist if y in s.history[tpl.margin_kpi]] + list(fc_cols):
                put(k("ebitda"), i, f"={c(i)}{rev}*{c(i)}{mrow}")
        label(k("share"), "  Share of segment total")
        for i in hist_cols + list(fc_cols):
            put(k("share"), i, f"={c(i)}{rev}/{c(i)}{R['seg_total']}", F_PCT)

    _section(ws, R["h_total"], "Reconciliation to reported revenue", pal, width)
    label("seg_total", "Segment total (₹ Cr)", True)
    label("reported", "Reported revenue (Income Statement)")
    label("recon", "Reconciling item (reported - segments; forecast at the base-year share)")
    label("recon_pct", "  Reconciling item, % of segment total")
    label("cons", "Revenue, base case (₹ Cr)", True)
    label("cons_growth", "  Revenue growth, base case (Drivers, green cells)")
    rr = f"${c(base_i)}${R['recon_pct']}"
    for i in hist_cols + list(fc_cols):
        put("seg_total", i, "=" + "+".join(f"{c(i)}{R[f's{j}_rev']}" for j in range(len(rb.segments))), bold=True)
        put("cons", i, f"={c(i)}{R['seg_total']}+{c(i)}{R['recon']}", bold=True)
        if i < n:
            put("reported", i, f"={ctx.ref(S_IS, 'sales', i)}")
            put("recon", i, f"={c(i)}{R['reported']}-{c(i)}{R['seg_total']}")
            put("recon_pct", i, f"={c(i)}{R['recon']}/{c(i)}{R['seg_total']}", F_PCT)
        else:
            put("recon", i, f"={c(i)}{R['seg_total']}*{rr}")
            put("cons_growth", i, f"={c(i)}{R['cons']}/{c(i - 1)}{R['cons']}-1", F_PCT)

    if rb.has_ebitda:
        _section(ws, R["h_ebitda"], "EBITDA: segments + eliminations (Drivers EBITDA margin, green cells)", pal, width)
        label("seg_ebitda", "Segment EBITDA (₹ Cr)", True)
        label("reported_ebitda", "Reported EBITDA (Income Statement)")
        label("elim", "Eliminations / unallocated (reported - segments; forecast at the base-year share)")
        label("elim_pct", "  Eliminations, % of segment EBITDA")
        label("cons_ebitda", "EBITDA, base case (₹ Cr)", True)
        label("cons_margin", "  EBITDA margin, base case (Drivers)")
        e_cols = [col_of[y] for y in rb.hist_years if rb.segment_ebitda(y) is not None]
        er = f"${c(base_i)}${R['elim_pct']}"
        for i in e_cols + list(fc_cols):
            put("seg_ebitda", i, "=" + "+".join(f"{c(i)}{R[f's{j}_ebitda']}" for j in range(len(rb.segments))),
                bold=True)
            put("cons_ebitda", i, f"={c(i)}{R['seg_ebitda']}+{c(i)}{R['elim']}", bold=True)
            put("cons_margin", i, f"={c(i)}{R['cons_ebitda']}/{c(i)}{R['cons']}", F_PCT)
            if i < n:
                put("reported_ebitda", i, f"={ctx.ref(S_IS, 'ebitda', i)}")
                put("elim", i, f"={c(i)}{R['reported_ebitda']}-{c(i)}{R['seg_ebitda']}")
                put("elim_pct", i, f"={c(i)}{R['elim']}/{c(i)}{R['seg_ebitda']}", F_PCT)
            else:
                put("elim", i, f"={c(i)}{R['seg_ebitda']}*{er}")

    _section(ws, R["h_scen"], "Active scenario (Drivers C4)", pal, width)
    g_row = ctx.drow["sales_growth"]
    label("offset", "Scenario growth offset (Drivers: active - base revenue growth)")
    label("scen_rev", "Revenue, active scenario (to the Income Statement)", True)
    label("scen_growth", "  Revenue growth, active scenario")
    put("scen_rev", n - 1, f"={ctx.ref(S_IS, 'sales', n - 1)}", bold=True)
    for i in fc_cols:
        put("offset", i, f"=Drivers!$F${g_row}-Drivers!$C${g_row}", F_PCT)
        put("scen_rev", i, f"={c(i - 1)}{R['scen_rev']}*(1+{c(i)}{R['cons_growth']}+{c(i)}{R['offset']})", bold=True)
        put("scen_growth", i, f"={c(i)}{R['scen_rev']}/{c(i - 1)}{R['scen_rev']}-1", F_PCT)

    _section(ws, R["h_check"], "Checks", pal, width)
    label("gap", f"Base-year gap: reconciling item / reported revenue (limit {BASE_YEAR_TOLERANCE:.0%}, Checks sheet)")
    put("gap", base_i, f"={c(base_i)}{R['recon']}/{c(base_i)}{R['reported']}", '0.00%')
    if q_anchored(ctx):
        label("fy1_q", f"{ctx.forecast.year_labels[0]} revenue: build vs reported quarters + remaining quarters "
                       f"(lint above {FY1_LINT:.0%}; the build is used)")
        put("fy1_q", n, f"={c(n)}{R['cons']}/{q_cell('fy1_sales')}-1", F_PCT)
    xc = tpl.cross_check
    if xc is not None:
        label("xc_implied", xc.label)
        label("xc_gap", f"  Cross-check / build revenue - 1 (lint above {xc.tolerance:.0%})")
        co_hist = [col_of[y] for y in rb.hist_years if all(y in h for h in rb.company.history.values())]
        for i in co_hist + list(fc_cols):
            put("xc_implied", i, "=" + xc.excel_implied(co_cells(i)))
            put("xc_gap", i, f"={c(i)}{R['xc_implied']}/{c(i)}{R['cons']}-1", F_PCT)
    ws.freeze_panes = "B5"


def write_income_statement(wb, ctx: Ctx):
    ws = wb.create_sheet(S_IS)
    fin, L, n = ctx.fin, ctx.fin.lines, ctx.n_act
    view = "consolidated" if fin.consolidated else "standalone"
    _title(ws, f"{fin.name} - Income Statement",
           f"Actuals: Screener.in {view} figures (reported). Forecast: formulas on the Drivers sheet.", ctx.palette)
    _period_header(ws, ctx)
    R = ctx.rows[S_IS]
    c = ctx.col
    D, dy = ctx.drv, ctx.dy

    def prev(key, i):
        return f"{c(i - 1)}{R[key]}"

    w = lambda *a, **k: _write_row(ws, ctx, S_IS, *a, **k)
    if rb_provided(ctx):  # revenue build, active scenario (base-case build growth + scenario offset)
        sales_f = lambda i: f"={q(S_RB)}!{c(i)}{ctx.r(S_RB, 'scen_rev')}"
    else:
        sales_f = lambda i: f"={prev('sales', i)}*(1+{dy('sales_growth', i)})"
    w("sales", "Revenue (Sales)", L["sales"], sales_f, bold=True)
    w("growth", "  Revenue growth %", lambda i: None if i == 0 else f"=IFERROR({c(i)}{R['sales']}/{prev('sales', i)}-1,NA())",
      lambda i: f"=IFERROR({c(i)}{R['sales']}/{prev('sales', i)}-1,NA())", fmt=F_PCT)
    w("cogs", cost_of_revenue_label(fin), L["cogs"], lambda i: f"={c(i)}{R['sales']}*{dy('cogs_pct', i)}")
    w("gross_profit", "Gross profit", lambda i: f"={c(i)}{R['sales']}-{c(i)}{R['cogs']}",
      lambda i: f"={c(i)}{R['sales']}-{c(i)}{R['cogs']}", bold=True, top_border=True)
    pct = lambda key: (lambda i: f"=IFERROR({c(i)}{R[key]}/{c(i)}{R['sales']},NA())")
    w("gross_margin", "  Gross margin %", pct("gross_profit"), pct("gross_profit"), fmt=F_PCT)
    w("opex", opex_label(fin), L["opex"], lambda i: f"={c(i)}{R['gross_profit']}-{c(i)}{R['ebitda']}")
    w("ebitda", "EBITDA (Operating profit)", L["ebitda"], lambda i: f"={c(i)}{R['sales']}*{dy('ebitda_margin', i)}",
      bold=True, top_border=True)
    w("ebitda_margin", "  EBITDA margin %", pct("ebitda"), pct("ebitda"), fmt=F_PCT)
    w("other_income", "Other income (incl. exceptional items in actuals)", L["other_income"],
      lambda i: f"={c(i)}{R['sales']}*{dy('other_income_pct', i)}")
    w("exceptional_items", "  of which exceptional items, pre-tax (none forecast)", L["exceptional_items"],
      lambda i: 0, indent=1)
    if ctx.drivers.dep_basis == "gross":
        # capped at the opening net block
        dep_f = lambda i: (f"=MIN({q(S_PPE)}!{c(i - 1)}{ctx.r(S_PPE, 'gross_block')}*{dy('dep_rate', i)},"
                           f"{q(S_PPE)}!{c(i - 1)}{ctx.r(S_PPE, 'closing_net')})")
    else:
        dep_f = lambda i: f"={q(S_PPE)}!{c(i - 1)}{ctx.r(S_PPE, 'closing_net')}*{dy('dep_rate', i)}"
    w("depreciation", "Depreciation & amortisation", L["depreciation"], dep_f)
    ebit = lambda i: f"={c(i)}{R['ebitda']}+{c(i)}{R['other_income']}-{c(i)}{R['depreciation']}"
    w("ebit", "EBIT (after other income)", ebit, ebit, bold=True, top_border=True)
    w("interest", "Interest (finance cost)", L["interest"],
      lambda i: f"={q(S_BS)}!{c(i - 1)}{ctx.r(S_BS, 'borrowings')}*{dy('interest_rate', i)}")
    w("pbt", "Profit before tax", L["pbt"], lambda i: f"={c(i)}{R['ebit']}-{c(i)}{R['interest']}", bold=True, top_border=True)
    w("pbt_margin", "  PBT margin %", pct("pbt"), pct("pbt"), fmt=F_PCT)
    w("tax", "Tax (reported: PBT - PAT; forecast: tax rate x PBT)", lambda i: f"={c(i)}{R['pbt']}-{c(i)}{R['net_profit']}",
      lambda i: f"=MAX({c(i)}{R['pbt']},0)*{dy('tax_rate', i)}")
    w("tax_rate", "  Effective tax rate %", lambda i: f"=IFERROR({c(i)}{R['tax']}/{c(i)}{R['pbt']},NA())",
      lambda i: f"=IFERROR({c(i)}{R['tax']}/{c(i)}{R['pbt']},NA())", fmt=F_PCT)
    w("net_profit", "Profit after tax (PAT)", L["net_profit"],
      lambda i: f"={c(i)}{R['pbt']}-{c(i)}{R['tax']}", bold=True, top_border=True)
    w("net_margin", "  Net margin %", pct("net_profit"), pct("net_profit"), fmt=F_PCT)
    w("minority_share", "Minority share (Screener sign: negative = deduction)", L["minority_share"],
      lambda i: f"=-{c(i)}{R['net_profit']}*{dy('minority_pct', i)}")
    w("profit_attributable", "Profit attributable to shareholders (actual: Screener 'Profit for EPS')",
      L["profit_attributable"], lambda i: f"={c(i)}{R['net_profit']}+{c(i)}{R['minority_share']}", bold=True)
    w("exceptional_items_at", "Exceptional items, after tax (none forecast)", L["exceptional_items_at"], lambda i: 0)
    w("adjusted_pat", "Adjusted PAT (excl. exceptional items; actual: Screener 'Profit excl Excep')", L["adjusted_pat"],
      lambda i: f"={c(i)}{R['net_profit']}-{c(i)}{R['exceptional_items_at']}")
    w("profit_for_pe", "Earnings for P/E: attributable profit excl. exceptional items (actual: Screener 'Profit for "
      "PE')", L["profit_for_pe"], lambda i: f"={c(i)}{R['profit_attributable']}-{c(i)}{R['exceptional_items_at']}")
    eps_act = [fin.eps[i] if fin.eps[i] is not None else f"={c(i)}{R['profit_attributable']}/{D['shares']}"
               for i in range(n)]
    w("eps", "Reported EPS (₹) (actual: Screener; forecast: attributable profit / current shares)", eps_act,
      lambda i: f"={c(i)}{R['profit_attributable']}/{D['shares']}", fmt=F_EPS)
    adj_attr = lambda i: f"({c(i)}{R['profit_attributable']}+{c(i)}{R['adjusted_pat']}-{c(i)}{R['net_profit']})"
    w("eps_adj", "Adjusted EPS (₹) (excl. exceptional items)",
      lambda i: (f"=IF({c(i)}{R['profit_attributable']}=0,{c(i)}{R['eps']},"
                 f"{c(i)}{R['eps']}*{adj_attr(i)}/{c(i)}{R['profit_attributable']})"),
      lambda i: f"={adj_attr(i)}/{D['shares']}", fmt=F_EPS)
    w("dividend_payout", "Dividend payout %", L["dividend_payout"], lambda i: f"={dy('dividend_payout', i)}", fmt=F_PCT)
    div = lambda i: f"=MAX({c(i)}{R['profit_attributable']},0)*{c(i)}{R['dividend_payout']}"
    w("dividends", "Dividends (attributable profit x payout)", div, div)


# --------------------------------------------------------------------------- #
# Quarterly results and the FY1 anchor
# --------------------------------------------------------------------------- #
Q_DATA = [("sales", "Revenue", F_NUM), ("expenses", "Operating expenses", F_NUM), ("ebitda", "EBITDA", F_NUM),
          ("other_income", "Other income", F_NUM), ("depreciation", "Depreciation", F_NUM),
          ("interest", "Interest", F_NUM), ("pbt", "Profit before tax", F_NUM), ("tax", "Tax (PBT - PAT)", F_NUM),
          ("net_profit", "PAT (before minority share)", F_NUM), ("eps", "EPS (₹, on attributable profit)", F_EPS)]
Q_KEYS = [k for k, _, _ in Q_DATA] + [None, "sales_yoy", "sales_qoq", "ebitda_margin", "ebitda_yoy", "net_profit_yoy"]
Q_ROWS = _layout(Q_KEYS)
Q_BLOCK0 = Q_ROWS["net_profit_yoy"] + 3  # first row of the FY1 block (section title one row above)
Q_BLOCK = ["n_reported", "ytd_sales", "prior_sales", "ytd_growth", "ytd_ebitda", "ytd_margin", "remaining_ly",
           "remaining_sales", "remaining_ebitda", "fy1_sales", "fy1_ebitda", "fy0_sales", "fy0_check", "fy1_growth",
           "fy1_margin", "growth_scale", "margin_scale", "ttm_sales", "fy1_vs_ttm"]
Q_BROWS = {k: Q_BLOCK0 + j for j, k in enumerate(Q_BLOCK)}  # Drivers FY1 path starts link to fy1_growth / fy1_margin


def q_cell(key: str) -> str:
    return f"{S_Q}!$B${Q_BROWS[key]}"


def _q_shown(fin) -> List[str]:
    """The latest quarters with a revenue figure (Quarterly sheet columns)."""
    from .quarterly import QUARTERS_SHOWN

    qd, labs = fin.quarters, fin.quarter_labels
    return [lab for i, lab in enumerate(labs) if qd.get("sales") and i < len(qd["sales"])
            and qd["sales"][i] is not None][-QUARTERS_SHOWN:]


def q_anchored(ctx: Ctx) -> bool:
    """True when the Quarterly sheet carries the FY1 calculation (Drivers FY1 links to it)."""
    a = ctx.drivers.fy1
    shown = set(_q_shown(ctx.fin))
    return a is not None and all(lab in shown for lab in a.reported + a.prior + a.remaining)


def write_quarterly(wb, ctx: Ctx):
    from .quarterly import prior_label

    ws = wb.create_sheet(S_Q)
    pal, fin = ctx.palette, ctx.fin
    view = "consolidated" if fin.consolidated else "standalone"
    fy1 = f"FY{(fin.years[-1] + 1) % 100:02d}"
    fy0 = f"FY{fin.years[-1] % 100:02d}"
    _title(ws, f"{fin.name} - Quarterly results and {fy1}E",
           f"Screener.in {view} quarterly results (₹ Cr). {fy1}E revenue = year to date + {fy0}'s remaining quarters "
           f"x (1 + year-to-date YoY growth); EBITDA on the year-to-date margin. Drivers!G links to this sheet.", pal)
    ws.column_dimensions["A"].width = 64
    ws.freeze_panes = "B5"
    ws.sheet_view.showGridLines = False
    qd, labs = fin.quarters, fin.quarter_labels
    shown = _q_shown(fin)
    if not shown:
        ws.cell(4, 1, "Screener.in shows no quarterly results for this company.").font = Font(italic=True, color=GREY)
        return
    pos = {lab: labs.index(lab) for lab in shown}
    col = {lab: get_column_letter(2 + j) for j, lab in enumerate(shown)}
    ttm_c = get_column_letter(2 + len(shown))
    ws["A3"] = "₹ Cr (unless stated)"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws["A4"] = "Fiscal year"
    ws["A4"].font = Font(size=8, color=GREY)
    for j, lab in enumerate(shown + ["TTM"]):
        c = get_column_letter(2 + j)
        ws.column_dimensions[c].width = 11.5
        h = ws[f"{c}3"]
        h.value = lab
        h.font = Font(bold=True, color=pal.text_on_dark)
        h.fill = _fill(pal.dark)
        h.alignment = Alignment(horizontal="center")
        y = ws[f"{c}4"]
        y.value = f"FY{fin.quarter_fy(lab) % 100:02d}" if lab != "TTM" else "Last 4Q"
        y.font = Font(size=8, color=GREY)
        y.alignment = Alignment(horizontal="center")
    get = lambda key, lab: (qd[key][pos[lab]] if key in qd and pos[lab] < len(qd[key]) else None)
    R = Q_ROWS
    last4 = shown[-4:] if len(shown) >= 4 else []
    for key, label, fmt in Q_DATA:
        r = R[key]
        ws.cell(r, 1, label).font = Font(bold=key in ("sales", "ebitda", "net_profit"))
        for lab in shown:
            if key == "tax":
                v = (f"={col[lab]}{R['pbt']}-{col[lab]}{R['net_profit']}"
                     if get("pbt", lab) is not None and get("net_profit", lab) is not None else None)
            else:
                v = get(key, lab)
            if v is not None:
                _put(ws, r, 2 + shown.index(lab), v, fmt)
        if last4 and all((get(key, lab) is not None) if key != "tax" else
                         (get("pbt", lab) is not None and get("net_profit", lab) is not None) for lab in last4):
            _put(ws, r, 2 + len(shown), f"=SUM({col[last4[0]]}{r}:{col[last4[-1]]}{r})", fmt, bold=True)

    def growth_row(key, label, src, lag):
        r = R[key]
        ws.cell(r, 1, label)
        for j, lab in enumerate(shown):
            prev = (prior_label(lab) if lag == 4 else (shown[j - 1] if j > 0 else None))
            if prev not in col:
                continue
            a, b = get(src, prev), get(src, lab)
            if a is not None and a > 0 and b is not None:
                _put(ws, r, 2 + j, f"={col[lab]}{R[src]}/{col[prev]}{R[src]}-1", F_PCT)

    growth_row("sales_yoy", "  Revenue YoY", "sales", 4)
    growth_row("sales_qoq", "  Revenue QoQ", "sales", 1)
    r = R["ebitda_margin"]
    ws.cell(r, 1, "  EBITDA margin")
    for j, lab in enumerate(shown + (["TTM"] if last4 else [])):
        c = get_column_letter(2 + j)
        if lab == "TTM" or (get("sales", lab) and get("ebitda", lab) is not None):
            _put(ws, r, 2 + j, f"={c}{R['ebitda']}/{c}{R['sales']}", F_PCT)
    growth_row("ebitda_yoy", "  EBITDA YoY", "ebitda", 4)
    growth_row("net_profit_yoy", "  PAT YoY", "net_profit", 4)

    a = ctx.drivers.fy1
    _section(ws, Q_BLOCK0 - 1, f"{fy1}E from the quarters reported", pal, len(shown) + 1)
    if not q_anchored(ctx):
        reported = any(fin.quarter_fy(x) == fin.years[-1] + 1 for x in shown)
        why = (f"{fy1} is not anchored on reported quarters (see the Drivers notes)" if reported
               else f"No quarter of {fy1} is reported yet")
        ws.cell(Q_BLOCK0, 1, f"{why}: {fy1}E uses the driver value on the Drivers sheet.").font = Font(italic=True,
                                                                                                      color=GREY)
        if last4:
            ws.cell(Q_BLOCK0 + 1, 1, "Trailing twelve months revenue")
            _put(ws, Q_BLOCK0 + 1, 2, f"={ttm_c}{R['sales']}", F_NUM)
        return
    B = Q_BROWS
    s = "Income Statement"
    fy0_col = ctx.col(ctx.n_act - 1)
    cells = lambda labels, key="sales": "+".join(f"{col[x]}{R[key]}" for x in labels) or "0"
    rem_text = ", ".join(a.remaining) if a.remaining else "none"
    fy0_cells = cells(sorted(a.prior + a.remaining, key=shown.index))
    rows = [
        ("n_reported", f"Quarters of {fy1} reported ({', '.join(a.reported)})", a.n, '0'),
        ("ytd_sales", f"Revenue, {fy1} year to date", f"={cells(a.reported)}", F_NUM),
        ("prior_sales", f"Revenue, same quarters of {fy0} ({', '.join(a.prior)})", f"={cells(a.prior)}", F_NUM),
        ("ytd_growth", "Year-to-date revenue growth (YoY)", f"=B{B['ytd_sales']}/B{B['prior_sales']}-1", F_PCT),
        ("ytd_ebitda", f"EBITDA, {fy1} year to date", f"={cells(a.reported, 'ebitda')}", F_NUM),
        ("ytd_margin", "Year-to-date EBITDA margin", f"=B{B['ytd_ebitda']}/B{B['ytd_sales']}", F_PCT),
        ("remaining_ly", f"Revenue, remaining quarters of {fy0} ({rem_text})", f"={cells(a.remaining)}", F_NUM),
        ("remaining_sales", f"{fy1}E revenue, remaining quarters = {fy0} same quarters x (1 + YTD growth)",
         f"=B{B['remaining_ly']}*(1+B{B['ytd_growth']})", F_NUM),
        ("remaining_ebitda", f"{fy1}E EBITDA, remaining quarters = revenue x YTD margin",
         f"=B{B['remaining_sales']}*B{B['ytd_margin']}", F_NUM),
        ("fy1_sales", f"{fy1}E revenue = year to date + remaining quarters",
         f"=B{B['ytd_sales']}+B{B['remaining_sales']}", F_NUM),
        ("fy1_ebitda", f"{fy1}E EBITDA = year to date + remaining quarters",
         f"=B{B['ytd_ebitda']}+B{B['remaining_ebitda']}", F_NUM),
        ("fy0_sales", f"{fy0}A revenue (Income Statement)", f"={q(s)}!${fy0_col}${ctx.r(S_IS, 'sales')}", F_NUM),
        ("fy0_check", f"Check: {fy0} four quarters - {fy0}A revenue", f"={fy0_cells}-B{B['fy0_sales']}", F_NUM),
        ("fy1_growth", f"{fy1}E revenue growth (Drivers!G, base case)", f"=B{B['fy1_sales']}/B{B['fy0_sales']}-1",
         F_PCT),
        ("fy1_margin", f"{fy1}E EBITDA margin (Drivers!G, base case)", f"=B{B['fy1_ebitda']}/B{B['fy1_sales']}", F_PCT),
        ("growth_scale", f"Share of a bull / bear growth offset applied in {fy1}E ({fy0} remaining quarters / "
                         f"{fy0}A revenue)", f"=B{B['remaining_ly']}/B{B['fy0_sales']}", '0.000'),
        ("margin_scale", f"Share of a bull / bear margin offset applied in {fy1}E (remaining / {fy1}E revenue)",
         f"=B{B['remaining_sales']}/B{B['fy1_sales']}", '0.000'),
        ("ttm_sales", "Trailing twelve months revenue", f"={ttm_c}{R['sales']}" if last4 else None, F_NUM),
        ("fy1_vs_ttm", f"{fy1}E revenue vs trailing twelve months",
         f"=B{B['fy1_sales']}/B{B['ttm_sales']}-1" if last4 else None, F_PCT),
    ]
    for key, label, v, fmt in rows:
        ws.cell(B[key], 1, label).font = Font(bold=key in ("fy1_sales", "fy1_ebitda", "fy1_growth", "fy1_margin"))
        if v is not None:
            _put(ws, B[key], 2, v, fmt, bold=key in ("fy1_sales", "fy1_ebitda", "fy1_growth", "fy1_margin"))


# --------------------------------------------------------------------------- #
# Cost breakdown
# --------------------------------------------------------------------------- #
def write_cost_breakdown(wb, ctx: Ctx):
    ws = wb.create_sheet(S_CB)
    fin, n = ctx.fin, ctx.n_act
    _title(ws, f"{fin.name} - Cost Breakdown",
           "Actuals: Screener.in expense schedule (₹ Cr). Forecast: each item keeps its last reported share of COGS / "
           "operating expenses.", ctx.palette)
    _period_header(ws, ctx)
    R = ctx.rows[S_CB]
    c = ctx.col
    last = n - 1
    _section(ws, R["h_items"], "Expense items (₹ Cr)", ctx.palette, ctx.n_all)
    cogs_r, opex_r = ctx.r(S_IS, "cogs"), ctx.r(S_IS, "opex")
    for k, it in enumerate(fin.expense_items):
        key = f"item_{k}"
        base_row = cogs_r if it.kind == "COGS" else opex_r
        rr = R[key]
        fc = lambda i, rr=rr, base_row=base_row: (
            f"=IF({q(S_IS)}!${c(last)}${base_row}=0,0,${c(last)}{rr}/{q(S_IS)}!${c(last)}${base_row}*{q(S_IS)}!{c(i)}{base_row})")
        _write_row(ws, ctx, S_CB, key, f"{it.name} [{it.kind}]", it.values, fc)
    cogs_keys = [R[f"item_{k}"] for k, it in enumerate(fin.expense_items) if it.kind == "COGS"]
    item_rows = [R[f"item_{k}"] for k in range(len(fin.expense_items))]

    def sum_of(rows):
        return lambda i: "=" + ("+".join(f"{c(i)}{r}" for r in rows) if rows else "0")

    _write_row(ws, ctx, S_CB, "total_cogs", "Total COGS items", sum_of(cogs_keys), sum_of(cogs_keys), bold=True, top_border=True)
    _write_row(ws, ctx, S_CB, "total_opex", "Operating expenses (Income Statement)",
               lambda i: f"={q(S_IS)}!{c(i)}{opex_r}", lambda i: f"={q(S_IS)}!{c(i)}{opex_r}")
    _write_row(ws, ctx, S_CB, "total_items", "Sum of expense items", sum_of(item_rows), sum_of(item_rows), bold=True)
    _write_row(ws, ctx, S_CB, "reported_expenses", "Reported total expenses (Screener)", fin.lines["expenses"], None)
    _write_row(ws, ctx, S_CB, "rounding", "Rounding difference (reported - items)",
               lambda i: f"={c(i)}{R['reported_expenses']}-{c(i)}{R['total_items']}", None)
    _section(ws, R["h_pct"], "Share of revenue", ctx.palette, ctx.n_all)
    for k, it in enumerate(fin.expense_items):
        f = lambda i, k=k: f"=IFERROR({c(i)}{R[f'item_{k}']}/{q(S_IS)}!{c(i)}{ctx.r(S_IS, 'sales')},NA())"
        _write_row(ws, ctx, S_CB, f"pct_{k}", f"{it.name} % of revenue", f, f, fmt=F_PCT)


# --------------------------------------------------------------------------- #
# PP&E
# --------------------------------------------------------------------------- #
def write_ppe(wb, ctx: Ctx):
    ws = wb.create_sheet(S_PPE)
    fin, L, n = ctx.fin, ctx.fin.lines, ctx.n_act
    _title(ws, f"{fin.name} - PP&E Schedule",
           "Net block roll-forward. Capex passes through CWIP; new leases (right-of-use additions, Schedules sheet) "
           "add to the block without cash. 'Other movements' in actual years = acquisitions, disposals and "
           "revaluations implied by the reported balances. Forecast capex = (maintenance + growth) x the scenario "
           "multiple (rows below).", ctx.palette)
    _period_header(ws, ctx)
    R = ctx.rows[S_PPE]
    c, dy = ctx.col, ctx.dy
    is_r, bs_r, sch_r = ctx.rows[S_IS], ctx.rows[S_BS], ctx.rows[S_SCH]
    x = lambda key, i: f"{c(i)}{R[key]}"  # this sheet
    sales = lambda i: f"{q(S_IS)}!{c(i)}{is_r['sales']}"
    sch = lambda key, i: f"{q(S_SCH)}!{c(i)}{sch_r[key]}"
    gross = fin.gross_block is not None
    both = lambda f, first=None: (lambda i: first if i == 0 else f(i))  # actual years: nothing before the first
    w = lambda *a, **k: _write_row(ws, ctx, S_PPE, *a, **k)
    w("opening_net", "Opening net block", both(lambda i: f"={x('closing_net', i - 1)}"),
      lambda i: f"={x('closing_net', i - 1)}")
    w("capex", "Add: capex (fixed assets purchased)", L["capex"],
      lambda i: f"=({x('capex_maint', i)}+{x('capex_growth', i)})*{dy('capex_mult', i)}")
    cwip_inc = lambda i: f"={x('cwip', i)}-{x('cwip', i - 1)}"
    w("cwip_increase", "Less: increase in capital work in progress", both(cwip_inc), cwip_inc)
    lease_add = lambda i: f"={sch('lease_add', i)}"
    w("lease_additions", "Add: right-of-use additions (new leases)", both(lease_add), lease_add)
    dep = lambda i: f"={q(S_IS)}!{c(i)}{is_r['depreciation']}"
    w("depreciation", "Less: depreciation", dep, dep)
    w("other_movements", "Other movements (balancing, actuals only)",
      both(lambda i: (f"={x('closing_net', i)}-{x('opening_net', i)}-{x('capex', i)}+{x('cwip_increase', i)}"
                      f"-{x('lease_additions', i)}+{x('depreciation', i)}")), lambda i: 0)
    w("closing_net", "Closing net block (Fixed assets)", L["fixed_assets"],
      lambda i: (f"={x('opening_net', i)}+{x('capex', i)}-{x('cwip_increase', i)}+{x('lease_additions', i)}"
                 f"-{x('depreciation', i)}+{x('other_movements', i)}"),
      bold=True, top_border=True)
    if gross:
        w("gross_block", "Gross block", fin.gross_block,
          lambda i: (f"={x('gross_block', i - 1)}+{x('capex', i)}-{x('cwip_increase', i)}+{x('lease_additions', i)}"
                     f"-{x('retirements', i)}"))
        w("retirements", "Retirements (fully depreciated; leave gross block and accumulated depreciation)",
          both(lambda i: f"={x('acc_dep', i - 1)}+{x('depreciation', i)}-{x('acc_dep', i)}"),
          lambda i: f"=MIN({x('gross_block', i - 1)}*{dy('retire_rate', i)},{x('acc_dep', i - 1)})")
        w("acc_dep", "Accumulated depreciation", fin.acc_dep,
          lambda i: f"={x('acc_dep', i - 1)}+{x('depreciation', i)}-{x('retirements', i)}")
    else:
        ws.cell(R["gross_block"], 1, "Gross block (not reported by Screener)")
        ws.cell(R["retirements"], 1, "Retirements (no gross block: none)")
        ws.cell(R["acc_dep"], 1, "Accumulated depreciation (not reported by Screener)")
    w("cwip", "Capital work in progress", L["cwip"],
      lambda i: f"=MIN({x('capex', i)}*{dy('cwip_ratio', i)},{x('cwip', i - 1)}+{x('capex', i)})")
    _section(ws, R["h_build"], "Capex build (forecast): capex = (maintenance + growth) x scenario multiple", ctx.palette,
             ctx.n_all)
    w("growth", "Revenue growth", both(lambda i: f"={q(S_IS)}!{c(i)}{is_r['growth']}"),
      lambda i: f"={q(S_IS)}!{c(i)}{is_r['growth']}", fmt=F_PCT)
    lease_dep = lambda i: f"=MIN({x('depreciation', i)},{sch('lease_repaid', i)})"
    w("lease_dep", "Lease depreciation (proxy: lease principal repaid)", lease_dep, lease_dep)
    nld = lambda i: f"={x('depreciation', i)}-{x('lease_dep', i)}"
    w("non_lease_dep", "Non-lease depreciation", nld, nld)
    w("capex_maint", "Maintenance capex = non-lease depreciation x (1 + revenue growth)", None,
      lambda i: f"={x('non_lease_dep', i)}*(1+{x('growth', i)})")
    d_sales = lambda i: f"={sales(i)}-{sales(i - 1)}"
    w("delta_sales", "Increase in revenue", both(d_sales), d_sales)
    w("capex_growth", "Growth capex = max(0, increase in revenue) / sales-to-capital", None,
      lambda i: f"=MAX(0,{x('delta_sales', i)})/{dy('sales_to_capital', i)}")
    _section(ws, R["h_ratios"], "Ratios", ctx.palette, ctx.n_all)
    cpct = lambda i: f'=IF({sales(i)}>0,{x("capex", i)}/{sales(i)},"n/a")'
    w("capex_pct", "Capex % of revenue", cpct, cpct, fmt=F_PCT)
    base_key = "gross_block" if gross else "closing_net"
    dr = lambda i: f'=IF({x(base_key, i - 1)}>0,{x("depreciation", i)}/{x(base_key, i - 1)},"n/a")'
    w("dep_rate_hist", f"Depreciation % of opening {'gross' if gross else 'net'} block", both(dr), dr, fmt=F_PCT)
    if gross:
        rr = lambda i: f'=IF({x("gross_block", i - 1)}>0,{x("retirements", i)}/{x("gross_block", i - 1)},"n/a")'
        w("retire_rate_hist", "Retirements % of opening gross block", both(rr), rr, fmt=F_PCT)
    cap = lambda i: f"({x('closing_net', i)}+{x('cwip', i)}-{q(S_BS)}!{c(i)}{bs_r['lease_liabilities']})"
    s2c = lambda i: f'=IF({cap(i)}>0,{sales(i)}/{cap(i)},"n/a")'
    w("s2c_hist", "Sales-to-capital: revenue / (net block + CWIP - lease liabilities)", s2c, s2c, fmt=F_X)
    cr = lambda i: f'=IF({x("capex", i)}>0,{x("cwip", i)}/{x("capex", i)},"n/a")'
    w("cwip_ratio_hist", "CWIP / capex", cr, cr, fmt=F_X)


# --------------------------------------------------------------------------- #
# Schedules: leases (debt, minority interest and share count follow)
# --------------------------------------------------------------------------- #
def write_schedules(wb, ctx: Ctx):
    ws = wb.create_sheet(S_SCH)
    fin, L = ctx.fin, ctx.fin.lines
    _title(ws, f"{fin.name} - Schedules",
           "Roll-forwards behind the Balance Sheet. Leases: new leases add to the net block and to lease liabilities "
           "without cash; the principal repaid (Screener 'Financial liabilities' in financing cash flow) is a "
           "financing outflow.", ctx.palette)
    _period_header(ws, ctx)
    R = ctx.rows[S_SCH]
    c, dy = ctx.col, ctx.dy
    is_r, bs_r = ctx.rows[S_IS], ctx.rows[S_BS]
    x = lambda key, i: f"{c(i)}{R[key]}"
    sales = lambda i: f"{q(S_IS)}!{c(i)}{is_r['sales']}"
    both = lambda f: (lambda i: None if i == 0 else f(i))
    w = lambda *a, **k: _write_row(ws, ctx, S_SCH, *a, **k)
    _section(ws, R["h_lease"], "Lease liabilities (Ind AS 116)", ctx.palette, ctx.n_all)
    w("lease_open", "Opening lease liabilities", both(lambda i: f"={x('lease_close', i - 1)}"),
      lambda i: f"={x('lease_close', i - 1)}")
    if ctx.drivers.lease_basis == "revenue":
        add_f = lambda i: f"=MAX(0,{x('lease_open', i)}*{q(S_IS)}!{c(i)}{is_r['growth']}+{x('lease_repaid', i)})"
        add_lab = "Add: new leases (liabilities grow with revenue; principal repaid not reported)"
    else:
        add_f = lambda i: f"={sales(i)}*{dy('lease_add_pct', i)}"
        add_lab = "Add: new leases (right-of-use additions)"
    w("lease_add", add_lab, both(lambda i: f"={x('lease_close', i)}-{x('lease_open', i)}+{x('lease_repaid', i)}"),
      add_f)
    w("lease_repaid", "Less: lease principal repaid", L["lease_repaid"],
      lambda i: f"={x('lease_open', i)}*{dy('lease_repay_rate', i)}")
    w("lease_close", "Closing lease liabilities (Balance Sheet)",
      lambda i: f"={q(S_BS)}!{c(i)}{bs_r['lease_liabilities']}",
      lambda i: f"={x('lease_open', i)}+{x('lease_add', i)}-{x('lease_repaid', i)}", bold=True, top_border=True)
    rr = lambda i: f'=IF({x("lease_open", i)}>0,{x("lease_repaid", i)}/{x("lease_open", i)},"n/a")'
    w("lease_repay_rate", "Principal repaid % of opening lease liabilities", both(rr), rr, fmt=F_PCT)
    ap = lambda i: f'=IF({sales(i)}>0,{x("lease_add", i)}/{sales(i)},"n/a")'
    w("lease_add_pct", "New leases % of revenue", both(ap), ap, fmt=F_PCT)

    # debt other than leases: held flat unless a net new borrowing is typed in (yellow input cells)
    bs = lambda key, i: f"{q(S_BS)}!{c(i)}{bs_r[key]}"
    _section(ws, R["h_debt"], "Borrowings (excl. leases): held flat; type net new borrowing in the yellow cells",
             ctx.palette, ctx.n_all)
    w("debt_open", "Opening borrowings excl. leases", both(lambda i: f"={x('debt_close', i - 1)}"),
      lambda i: f"={x('debt_close', i - 1)}")
    w("debt_net", "Net new borrowing (forecast input; 0 = held flat)",
      both(lambda i: f"={x('debt_close', i)}-{x('debt_open', i)}"), lambda i: 0)
    for i in range(ctx.n_act, ctx.n_all):
        mark_input(ws.cell(R["debt_net"], 2 + i))
    dc = lambda i: f"={bs('lt_borrowings', i)}+{bs('st_borrowings', i)}+{bs('other_borrowings', i)}"
    w("debt_close", "Closing borrowings excl. leases (long-term + short-term + other)", dc, dc, bold=True,
      top_border=True)
    tb = lambda i: f"={bs('borrowings', i)}"
    w("total_borrowings", "Total borrowings incl. leases (Balance Sheet)", tb, tb, bold=True)
    it = lambda i: f"={q(S_IS)}!{c(i)}{is_r['interest']}"
    w("interest", "Interest (Income Statement; forecast = rate x opening total borrowings)", it, it)
    ir = lambda i: f'=IF({x("total_borrowings", i - 1)}>0,{x("interest", i)}/{x("total_borrowings", i - 1)},"n/a")'
    w("interest_rate", "Interest / opening total borrowings", both(ir), ir, fmt=F_PCT)

    # minority interest: opening + share of profit - dividends to minorities
    _section(ws, R["h_mi"], "Minority interest: opening + share of profit - dividends to minorities", ctx.palette,
             ctx.n_all)
    w("mi_open", "Opening minority interest", both(lambda i: f"={x('mi_close', i - 1)}"),
      lambda i: f"={x('mi_close', i - 1)}")
    share = lambda i: f"=-{q(S_IS)}!{c(i)}{is_r['minority_share']}"
    w("mi_share", "Add: minority share of profit", share, share)
    w("mi_div", "Less: dividends to minorities (forecast: share of profit x dividend payout)", None,
      lambda i: f"=MAX(0,{x('mi_share', i)})*{dy('dividend_payout', i)}")
    w("mi_other", "Other changes (actuals: balancing - dividends, stake sales, acquisitions)",
      both(lambda i: f"={x('mi_close', i)}-{x('mi_open', i)}-{x('mi_share', i)}"), lambda i: 0)
    w("mi_close", "Closing minority interest (Balance Sheet)", lambda i: f"={bs('minority_interest', i)}",
      lambda i: f"={x('mi_open', i)}+{x('mi_share', i)}-{x('mi_div', i)}+{x('mi_other', i)}", bold=True,
      top_border=True)

    # share count
    D = ctx.drv
    _section(ws, R["h_shares"], "Share count", ctx.palette, ctx.n_all)
    eps = lambda i: f"{q(S_IS)}!{c(i)}{is_r['eps']}"
    w("shares", "Shares (Cr) = attributable profit / reported EPS (forecast: held at the valuation count)",
      lambda i: f'=IF({eps(i)}>0,{q(S_IS)}!{c(i)}{is_r["profit_attributable"]}/{eps(i)},"n/a")',
      lambda i: f"={D['shares']}", fmt='#,##0.00')

    # current enterprise value: one definition, latest reported balance sheet (the peers use the same date)
    b = fin.latest_bs or {k: L[k][-1] for k in ("borrowings", "minority_interest", "cash", "investments")}
    label = b.get("label", fin.period_labels[-1])
    on_annual = label == fin.period_labels[-1]
    _section(ws, R["h_ev"], f"Current enterprise value on the latest reported balance sheet ({label}), column B",
             ctx.palette, ctx.n_all)
    last = ctx.n_act - 1
    comp = lambda key: f"={bs(key, last)}" if on_annual else b[key]
    ttm = ctx.fin.ttm.get("ebitda")
    rows = [("ev_date", "Balance-sheet date", label, None),
            ("ev_mcap", "Market capitalisation (Drivers)", f"={D['mcap']}", F_NUM),
            ("ev_debt", "Add: borrowings incl. leases", comp("borrowings"), F_NUM),
            ("ev_mi", "Add: minority interest", comp("minority_interest"), F_NUM),
            ("ev_cash", "Less: cash & equivalents", comp("cash"), F_NUM),
            ("ev_inv", "Less: investments", comp("investments"), F_NUM),
            ("ev", "Enterprise value = market cap + borrowings + minority interest - cash - investments",
             f"=B{R['ev_mcap']}+B{R['ev_debt']}+B{R['ev_mi']}-B{R['ev_cash']}-B{R['ev_inv']}", F_NUM),
            ("ev_ebitda_ttm", "EBITDA, trailing twelve months" if ttm else "EBITDA, latest year (no TTM reported)",
             ttm if ttm else f"={q(S_IS)}!{c(last)}{is_r['ebitda']}", F_NUM),
            ("ev_ebitda", "EV / EBITDA (x)", f'=IF(B{R["ev_ebitda_ttm"]}>0,B{R["ev"]}/B{R["ev_ebitda_ttm"]},"n/a")',
             F_X1)]
    for key, lab, v, fmt in rows:
        _label(ws, R[key], 1, lab).font = Font(bold=key in ("ev", "ev_ebitda"))
        _put(ws, R[key], 2, v, fmt, bold=key in ("ev", "ev_ebitda"))
    ws.sheet_view.showGridLines = False


# --------------------------------------------------------------------------- #
# Working capital
# --------------------------------------------------------------------------- #
def write_working_capital(wb, ctx: Ctx):
    ws = wb.create_sheet(S_WC)
    fin, L, n = ctx.fin, ctx.fin.lines, ctx.n_act
    _title(ws, f"{fin.name} - Working Capital",
           "Days on year-end balances: DSO = receivables / revenue x 365; DIO = inventories / COGS x 365; DPO = "
           "trade payables / " + ("COGS" if ctx.drivers.dpo_basis == "cogs" else "total expenses") + " x 365 "
           "(the same definitions as the PDF report). Loans & advances are non-operating (held flat, outside working "
           "capital).", ctx.palette)
    _period_header(ws, ctx)
    R = ctx.rows[S_WC]
    c, dy = ctx.col, ctx.dy
    is_r = ctx.rows[S_IS]
    sales = lambda i: f"{q(S_IS)}!{c(i)}{is_r['sales']}"
    cogs = lambda i: f"{q(S_IS)}!{c(i)}{is_r['cogs']}"
    if ctx.drivers.dpo_basis == "cogs":
        pay_base = cogs
    else:
        pay_base = lambda i: f"({q(S_IS)}!{c(i)}{is_r['cogs']}+{q(S_IS)}!{c(i)}{is_r['opex']})"
    w = lambda *a, **k: _write_row(ws, ctx, S_WC, *a, **k)
    w("receivables", "Trade receivables", L["receivables"], lambda i: f"={sales(i)}*{dy('dso', i)}/365")
    w("inventory", "Inventories", L["inventory"], lambda i: f"={cogs(i)}*{dy('dio', i)}/365")
    w("trade_payables", "Trade payables", L["trade_payables"], lambda i: f"={pay_base(i)}*{dy('dpo', i)}/365")
    ol = [a + b for a, b in zip(L["other_liability_items"], L["advance_from_customers"])]
    w("other_ca", "Other operating assets (other asset items)", L["other_asset_items"],
      lambda i: f"={sales(i)}*{dy('other_ca_pct', i)}")
    w("other_liab", "Other liabilities (other items + customer advances)", ol,
      lambda i: f"={sales(i)}*{dy('other_liab_pct', i)}")
    nwc = lambda i: (f"={c(i)}{R['receivables']}+{c(i)}{R['inventory']}+{c(i)}{R['other_ca']}"
                     f"-{c(i)}{R['trade_payables']}-{c(i)}{R['other_liab']}")
    w("nwc", "Operating net working capital", nwc, nwc, bold=True, top_border=True)
    w("delta_nwc", "Change in net working capital", lambda i: None if i == 0 else f"={c(i)}{R['nwc']}-{c(i - 1)}{R['nwc']}",
      lambda i: f"={c(i)}{R['nwc']}-{c(i - 1)}{R['nwc']}")
    w("loans_advances", "Loans & advances (non-operating, held flat)", L["loans_advances"],
      lambda i: f"={c(i - 1)}{R['loans_advances']}")
    # n/a when the base is not positive (equity_agent.ratios.days returns None there)
    day = lambda bal, base: (lambda i: f'=IF({base(i)}>0,{c(i)}{R[bal]}/{base(i)}*365,"n/a")')
    ccc = lambda i: (f'=IF(OR(ISTEXT({c(i)}{R["dso"]}),ISTEXT({c(i)}{R["dpo"]})),"n/a",'
                     f'{c(i)}{R["dso"]}+N({c(i)}{R["dio"]})-{c(i)}{R["dpo"]})')
    dso, dio, dpo = day("receivables", sales), day("inventory", cogs), day("trade_payables", pay_base)
    w("dso", "Receivable days (DSO)", dso, dso, fmt=F_DAYS)
    w("dio", "Inventory days (DIO)", dio, dio, fmt=F_DAYS)
    w("dpo", "Payable days (DPO)" + ("" if ctx.drivers.dpo_basis == "cogs" else " on total expenses"), dpo, dpo, fmt=F_DAYS)
    w("ccc", "Cash conversion cycle (days)", ccc, ccc, fmt=F_DAYS, bold=True)


# --------------------------------------------------------------------------- #
# Cash flow
# --------------------------------------------------------------------------- #
def write_cash_flow(wb, ctx: Ctx):
    ws = wb.create_sheet(S_CF)
    fin, L, n = ctx.fin, ctx.fin.lines, ctx.n_act
    _title(ws, f"{fin.name} - Cash Flow Statement",
           "Actual CFO/CFI/CFF are reported totals; component lines in actual years are derived from them. "
           "Forecast: indirect method from the model.", ctx.palette)
    _period_header(ws, ctx)
    R = ctx.rows[S_CF]
    c = ctx.col
    is_r, wc_r, ppe_r, bs_r = ctx.rows[S_IS], ctx.rows[S_WC], ctx.rows[S_PPE], ctx.rows[S_BS]
    w = lambda *a, **k: _write_row(ws, ctx, S_CF, *a, **k)
    np_ = lambda i: f"={q(S_IS)}!{c(i)}{is_r['net_profit']}"
    dep = lambda i: f"={q(S_IS)}!{c(i)}{is_r['depreciation']}"
    w("net_profit", "Net profit", np_, np_)
    w("depreciation", "Add: depreciation", dep, dep)
    w("wc_other", "Working capital & other items",
      lambda i: f"={c(i)}{R['cfo']}-{c(i)}{R['net_profit']}-{c(i)}{R['depreciation']}",
      lambda i: f"=-{q(S_WC)}!{c(i)}{wc_r['delta_nwc']}")
    w("cfo", "Cash from operating activities", L["cfo"],
      lambda i: f"={c(i)}{R['net_profit']}+{c(i)}{R['depreciation']}+{c(i)}{R['wc_other']}", bold=True, top_border=True)
    w("capex", "Capex", [-v for v in L["capex"]], lambda i: f"=-{q(S_PPE)}!{c(i)}{ppe_r['capex']}")
    w("other_investing", "Other investing (investments, acquisitions, interest received)",
      lambda i: f"={c(i)}{R['cfi']}-{c(i)}{R['capex']}", lambda i: 0)
    w("cfi", "Cash from investing activities", L["cfi"], lambda i: f"={c(i)}{R['capex']}+{c(i)}{R['other_investing']}",
      bold=True, top_border=True)
    w("dividends", "Dividends paid", [-v for v in L["dividends_paid"]], lambda i: f"=-{q(S_IS)}!{c(i)}{is_r['dividends']}")
    sch_r = ctx.rows[S_SCH]
    w("minority_dividends", "Dividends paid to minorities (forecast; actuals in other financing)", None,
      lambda i: f"=-{q(S_SCH)}!{c(i)}{sch_r['mi_div']}")
    lease = lambda i: f"=-{q(S_SCH)}!{c(i)}{sch_r['lease_repaid']}"
    w("lease_repaid", "Lease principal repaid", lease, lease)
    w("other_financing", "Borrowings & other financing (forecast: net new borrowing excl. leases)",
      lambda i: f"={c(i)}{R['cff']}-{c(i)}{R['dividends']}-{c(i)}{R['lease_repaid']}",
      lambda i: f"={q(S_SCH)}!{c(i)}{sch_r['debt_net']}")
    w("cff", "Cash from financing activities", L["cff"],
      lambda i: (f"={c(i)}{R['dividends']}+{c(i)}{R['minority_dividends']}+{c(i)}{R['lease_repaid']}"
                 f"+{c(i)}{R['other_financing']}"),
      bold=True, top_border=True)
    ncf = lambda i: f"={c(i)}{R['cfo']}+{c(i)}{R['cfi']}+{c(i)}{R['cff']}"
    w("net_cash_flow", "Net cash flow", L["net_cash_flow"], ncf, bold=True)
    w("opening_cash", "Opening cash & equivalents", lambda i: None if i == 0 else f"={c(i - 1)}{R['closing_cash']}",
      lambda i: f"={c(i - 1)}{R['closing_cash']}")
    w("closing_cash", "Closing cash & equivalents (actual: balance sheet)", lambda i: f"={q(S_BS)}!{c(i)}{bs_r['cash']}",
      lambda i: f"={c(i)}{R['opening_cash']}+{c(i)}{R['net_cash_flow']}", bold=True)
    fcf = lambda i: f"={c(i)}{R['cfo']}+{c(i)}{R['capex']}"  # capex is negative here; FCFF is on the DCF sheet
    w("fcf", "Free cash flow = CFO - capex (FCFF: DCF sheet)", fcf, fcf, bold=True)
    chk = lambda i: f"={c(i)}{R['cfo']}+{c(i)}{R['cfi']}+{c(i)}{R['cff']}-{c(i)}{R['net_cash_flow']}"
    w("cash_check", "Check: CFO + CFI + CFF - net cash flow (reported years: Screener's rounding; Checks sheet)", chk,
      chk, fmt='#,##0.0;-#,##0.0;0.0')


# --------------------------------------------------------------------------- #
# Balance sheet
# --------------------------------------------------------------------------- #
def write_balance_sheet(wb, ctx: Ctx):
    ws = wb.create_sheet(S_BS)
    fin, L, n = ctx.fin, ctx.fin.lines, ctx.n_act
    _title(ws, f"{fin.name} - Balance Sheet",
           "Actuals reported by Screener.in. Forecast cash comes from the Cash Flow sheet, so the balance check is a "
           "real check (no plug).", ctx.palette)
    _period_header(ws, ctx)
    R = ctx.rows[S_BS]
    c = ctx.col
    is_r, wc_r, ppe_r, cf_r = ctx.rows[S_IS], ctx.rows[S_WC], ctx.rows[S_PPE], ctx.rows[S_CF]
    w = lambda *a, **k: _write_row(ws, ctx, S_BS, *a, **k)
    flat = lambda key: (lambda i: f"={c(i - 1)}{R[key]}")
    _section(ws, R["h_le"], "Equity & liabilities", ctx.palette, ctx.n_all)
    w("equity_capital", "Equity share capital", L["equity_capital"], flat("equity_capital"))
    w("reserves", "Reserves", L["reserves"],
      lambda i: (f"={c(i - 1)}{R['reserves']}+{q(S_IS)}!{c(i)}{is_r['profit_attributable']}"
                 f"-{q(S_IS)}!{c(i)}{is_r['dividends']}"))
    te = lambda i: f"={c(i)}{R['equity_capital']}+{c(i)}{R['reserves']}"
    w("total_equity", "Total shareholders' equity", te, te, bold=True)
    sch = lambda key, i: f"{q(S_SCH)}!{c(i)}{ctx.r(S_SCH, key)}"
    w("minority_interest", "Minority interest (Schedules)", L["minority_interest"], lambda i: f"={sch('mi_close', i)}")
    w("lt_borrowings", "Long-term borrowings (forecast: + net new borrowing, Schedules)", L["lt_borrowings"],
      lambda i: f"={c(i - 1)}{R['lt_borrowings']}+{sch('debt_net', i)}", indent=1)
    w("st_borrowings", "Short-term borrowings", L["st_borrowings"], flat("st_borrowings"), indent=1)
    w("lease_liabilities", "Lease liabilities (Schedules)", L["lease_liabilities"],
      lambda i: f"={q(S_SCH)}!{c(i)}{ctx.r(S_SCH, 'lease_close')}", indent=1)
    w("other_borrowings", "Other borrowings", L["other_borrowings"], flat("other_borrowings"), indent=1)
    br = lambda i: (f"={c(i)}{R['lt_borrowings']}+{c(i)}{R['st_borrowings']}+{c(i)}{R['lease_liabilities']}"
                    f"+{c(i)}{R['other_borrowings']}")
    w("borrowings", "Total borrowings", br, br, bold=True)
    w("trade_payables", "Trade payables", lambda i: f"={q(S_WC)}!{c(i)}{wc_r['trade_payables']}",
      lambda i: f"={q(S_WC)}!{c(i)}{wc_r['trade_payables']}")
    w("other_liab", "Other liabilities & provisions", lambda i: f"={q(S_WC)}!{c(i)}{wc_r['other_liab']}",
      lambda i: f"={q(S_WC)}!{c(i)}{wc_r['other_liab']}")
    tl = lambda i: (f"={c(i)}{R['total_equity']}+{c(i)}{R['minority_interest']}+{c(i)}{R['borrowings']}"
                    f"+{c(i)}{R['trade_payables']}+{c(i)}{R['other_liab']}")
    w("total_liabilities", "TOTAL EQUITY & LIABILITIES", tl, tl, bold=True, top_border=True)
    _section(ws, R["h_a"], "Assets", ctx.palette, ctx.n_all)
    w("fixed_assets", "Net fixed assets", lambda i: f"={q(S_PPE)}!{c(i)}{ppe_r['closing_net']}",
      lambda i: f"={q(S_PPE)}!{c(i)}{ppe_r['closing_net']}")
    w("cwip", "Capital work in progress", lambda i: f"={q(S_PPE)}!{c(i)}{ppe_r['cwip']}",
      lambda i: f"={q(S_PPE)}!{c(i)}{ppe_r['cwip']}")
    w("investments", "Investments", L["investments"], flat("investments"))
    for key, lab in (("receivables", "Trade receivables"), ("inventory", "Inventories"),
                     ("other_ca", "Other operating assets"), ("loans_advances", "Loans & advances")):
        f = lambda i, key=key: f"={q(S_WC)}!{c(i)}{wc_r[key]}"
        w(key, lab, f, f)
    w("cash", "Cash & equivalents", L["cash"], lambda i: f"={q(S_CF)}!{c(i)}{cf_r['closing_cash']}")
    ta = lambda i: "=" + "+".join(f"{c(i)}{R[k]}" for k in ("fixed_assets", "cwip", "investments", "receivables",
                                                             "inventory", "cash", "other_ca", "loans_advances"))
    w("total_assets", "TOTAL ASSETS", ta, ta, bold=True, top_border=True)
    chk = lambda i: f"=ROUND({c(i)}{R['total_assets']}-{c(i)}{R['total_liabilities']},2)"
    w("balance_check", "Balance check (assets - liabilities) = 0", chk, chk, fmt='0.00;-0.00;0.00', bold=True)
    _section(ws, R["h_r"], "Returns & liquidity", ctx.palette, ctx.n_all)
    # Returns on average balances (prior and current year-end), as equity_agent.ratios: n/a in the first year.
    def on_avg(num, bal):
        def f(i):
            if i == 0:
                return "n/a"
            avg = f"({bal(i - 1)}+{bal(i)})/2"
            return f'=IF({avg}>0,{num(i)}/({avg}),"n/a")'
        return f

    np_ = lambda i: f"{q(S_IS)}!{c(i)}{is_r['net_profit']}"
    ebit_ = lambda i: f"({q(S_IS)}!{c(i)}{is_r['pbt']}+{q(S_IS)}!{c(i)}{is_r['interest']})"
    eq_ = lambda i: f"{c(i)}{R['total_equity']}"
    ta_ = lambda i: f"{c(i)}{R['total_assets']}"
    cap_ = lambda i: f"({c(i)}{R['total_equity']}+{c(i)}{R['borrowings']})"
    roa, roe, roce = on_avg(np_, ta_), on_avg(np_, eq_), on_avg(ebit_, cap_)
    de = lambda i: f"=IFERROR({c(i)}{R['borrowings']}/{c(i)}{R['total_equity']},NA())"
    ic = lambda i: f"={c(i)}{R['fixed_assets']}+{c(i)}{R['cwip']}+{q(S_WC)}!{c(i)}{wc_r['nwc']}"
    ca = lambda i: (f"={c(i)}{R['receivables']}+{c(i)}{R['inventory']}+{c(i)}{R['cash']}+{c(i)}{R['other_ca']}"
                    f"+{c(i)}{R['loans_advances']}")
    cl = lambda i: f"={c(i)}{R['trade_payables']}+{c(i)}{R['st_borrowings']}+{c(i)}{R['other_liab']}"
    cr = lambda i: f"=IFERROR({c(i)}{R['current_assets']}/{c(i)}{R['current_liabilities']},NA())"
    qr = lambda i: f"=IFERROR(({c(i)}{R['current_assets']}-{c(i)}{R['inventory']})/{c(i)}{R['current_liabilities']},NA())"
    cashr = lambda i: f"=IFERROR({c(i)}{R['cash']}/{c(i)}{R['current_liabilities']},NA())"
    w("roa", "Return on assets (net profit / average total assets)", roa, roa, fmt=F_PCT)
    w("roe", "Return on equity (net profit / average equity)", roe, roe, fmt=F_PCT)
    w("roce", "ROCE, pre-tax ((PBT + interest) / average (equity + borrowings))", roce, roce, fmt=F_PCT)
    w("debt_equity", "Debt / equity", de, de, fmt=F_X)
    w("invested_capital", "Operating invested capital (net block + CWIP + operating NWC)", ic, ic)
    w("current_assets", "Current assets (approx.: receivables + inventory + cash + other assets)", ca, ca)
    w("current_liabilities", "Current liabilities (approx.: payables + ST borrowings + other liabilities)", cl, cl)
    w("current_ratio", "Current ratio (approx.)", cr, cr, fmt=F_X)
    w("quick_ratio", "Quick ratio (approx.)", qr, qr, fmt=F_X)
    w("cash_ratio", "Cash ratio (approx.)", cashr, cashr, fmt=F_X)


# --------------------------------------------------------------------------- #
# CAPM & WACC
# --------------------------------------------------------------------------- #
WACC_ROWS = {"rf": 5, "beta": 6, "erp": 7, "ke": 8, "kd_pre": 9, "tax": 10, "kd_post": 11, "e": 12, "d": 13,
             "we": 14, "wd": 15, "wacc_base": 16, "g_base": 17, "wacc_off": 18, "wacc": 19, "g_off": 20, "g": 21}


def write_wacc(wb, ctx: Ctx):
    ws = wb.create_sheet(S_WACC)
    pal = ctx.palette
    _title(ws, f"{ctx.fin.name} - CAPM & WACC", "Market-value weights: market cap and latest reported borrowings.", pal)
    ws["A3"] = "Rates as %; amounts in ₹ Cr"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws.column_dimensions["A"].width = 40
    ws.column_dimensions["C"].width = 14
    ws.column_dimensions["D"].width = 90
    D, R, n = ctx.drv, WACC_ROWS, ctx.n_act
    last = ctx.col(n - 1)
    bs_b = ctx.r(S_BS, "borrowings")
    v = ctx.val
    rows = [
        ("rf", "Risk-free rate", f"={D['rf']}", F_PCT, "Drivers sheet"),
        ("beta", "Beta (Blume-adjusted)", f"={D['beta']}", '0.00',
         v.beta_source + (f"; raw {v.beta_raw:.2f}" if v.beta_raw is not None else "")),
        ("erp", "Equity risk premium", f"={D['erp']}", F_PCT, "Drivers sheet"),
        ("ke", "Cost of equity (Ke = Rf + Beta x ERP)", "=C5+C6*C7", F_PCT, ""),
        ("kd_pre", "Pre-tax cost of debt", f"={D['interest_rate']}", F_PCT, "Interest rate driver"),
        ("tax", "Tax rate", f"={D['tax_rate']}", F_PCT, "Tax rate driver"),
        ("kd_post", "Post-tax cost of debt", "=C9*(1-C10)", F_PCT, ""),
        ("e", "Equity value (market cap, ₹ Cr)", f"={D['mcap']}", F_NUM, ""),
        ("d", "Debt (borrowings incl. leases, ₹ Cr)", f"={q(S_BS)}!${last}${bs_b}", F_NUM, f"FY{ctx.fin.years[-1] % 100:02d} balance sheet"),
        ("we", "Weight of equity", "=C12/(C12+C13)", F_PCT, ""),
        ("wd", "Weight of debt", "=C13/(C12+C13)", F_PCT, ""),
        ("wacc_base", "WACC, base case", "=C8*C14+C11*C15", F_PCT, ""),
        ("g_base", "Terminal growth, base case (at most WACC - minimum spread)", f"=MIN({D['g']},C16-{D['min_spread']})",
         F_PCT, "Minimum spread: Drivers input block"),
        ("wacc_off", "Scenario offset: WACC (Drivers, active scenario)", f"={D['wacc_off']}", F_PCT, ""),
        ("wacc", "WACC used (active scenario)", "=C16+C18", F_PCT, "Ke for the 12-month roll-forward is unchanged"),
        ("g_off", "Scenario offset: terminal growth (Drivers, active scenario)", f"={D['g_off']}", F_PCT, ""),
        ("g", "Terminal growth used = base + offset (a higher g stays below the risk-free rate, never below base); "
              "at most WACC used - minimum spread",
         f"=MIN(IF(C20>0,MAX(C17,MIN(C17+C20,C5-{D['g_rf_margin']})),C17+C20),C19-{D['min_spread']})", F_PCT,
         "Margin below the risk-free rate: Drivers scenario inputs"),
    ]
    for key, label, f, fmt, note in rows:
        r = R[key]
        ws.cell(r, 1, label).font = Font(bold=key in ("ke", "wacc", "g"))
        cell = ws.cell(r, 3, f)
        cell.number_format = fmt
        cell.font = Font(bold=key in ("ke", "wacc", "g"))
        ws.cell(r, 4, note).font = Font(size=9, color=GREY)
    ws.sheet_view.showGridLines = False


# --------------------------------------------------------------------------- #
# DCF (3-stage)
# --------------------------------------------------------------------------- #
DCF_LINE_KEYS = ["revenue", "growth", "ebitda", "dep", "ebit", "ebit_margin", "tax_rate", "nopat", "add_dep", "capex",
                 "lease_add", "dnwc", "reinvestment", "reinv_rate", "fcff", "frac", "period", "df", "pv"]
DCF_ROWS = {k: 5 + i for i, k in enumerate(DCF_LINE_KEYS)}
_SUM_KEYS = ["wacc", "g", "vdate", "stub", "ic_prev", "ic_last", "roic_raw", "roic_cap", "roic", "ronic_share",
             "ronic_ovr", "ronic_cap", "ronic", "sum_pv_explicit", "sum_pv_fade", "sum_pv", "tv", "pv_tv", "ev",
             "tv_share", "bs_date", "cash", "inv", "debt", "minority", "equity", "shares", "dcf_value", "ke",
             "div_yield", "dcf_12m", "tv_nopat_mult", None, "exit_mult", "exit_value"]
DCF_ROWS.update({k: 6 + len(DCF_LINE_KEYS) + i for i, k in enumerate(_SUM_KEYS) if k})
DCF_ROWS["sens_head"] = DCF_ROWS["exit_value"] + 4
HELPER_COL0 = 14  # column N: sensitivity helper area


def write_dcf(wb, ctx: Ctx):
    ws = wb.create_sheet(S_DCF)
    pal, fin, n = ctx.palette, ctx.fin, ctx.n_act
    R, D = DCF_ROWS, ctx.drv
    nf = len(ctx.forecast.years)
    nfade = int(ctx.cfg.get("fade_years", 5))
    ntot = nf + nfade
    _title(ws, f"{fin.name} - DCF Valuation (3-stage FCFF, mid-year discounting)",
           "Explicit years: FCFF = EBIT x (1 - t) - (capex + new leases - D&A + change in NWC); EBIT excludes other "
           "income (cash and investments are added in the bridge) and lease liabilities are debt. Fade years: growth "
           "falls linearly to g; the reinvestment rate moves from the year-5 rate to g / RONIC. Terminal value = "
           "NOPAT x (1 + g) x (1 - g / RONIC) / (WACC - g).", pal)
    ws.column_dimensions["A"].width = LABEL_MAX
    for j in range(ntot + 1):
        ws.column_dimensions[get_column_letter(2 + j)].width = 12
    ws.cell(3, 1, "₹ Cr").font = Font(size=9, italic=True, color=GREY)
    is_r, ppe_r, wc_r, bs_r = ctx.rows[S_IS], ctx.rows[S_PPE], ctx.rows[S_WC], ctx.rows[S_BS]
    first, lastx = "B", get_column_letter(1 + nf)
    lastf = get_column_letter(1 + ntot)
    g_ref, w_ref = f"$C${R['g']}", f"$C${R['wacc']}"
    for j in range(ntot):
        c = get_column_letter(2 + j)
        explicit = j < nf
        h = ws[f"{c}3"]
        h.value = ctx.forecast.year_labels[j] if explicit else f"FY{ctx.val.years[j] % 100:02d}F"
        h.font = Font(bold=True, color=pal.text_on_light if explicit else "FFFFFF")
        h.fill = _fill(pal.light if explicit else "7F7F7F")
        h.alignment = Alignment(horizontal="center")
        ws[f"{c}4"] = "Explicit" if explicit else "Fade"
        ws[f"{c}4"].font = Font(size=8, color=GREY)
        ws[f"{c}4"].alignment = Alignment(horizontal="center")
        p = get_column_letter(1 + j)
        if explicit:
            src = ctx.col(n + j)
            cells = {
                "revenue": f"={q(S_IS)}!{src}{is_r['sales']}",
                "growth": f"={q(S_IS)}!{src}{is_r['growth']}",
                "ebitda": f"={q(S_IS)}!{src}{is_r['ebitda']}",
                "dep": f"={q(S_IS)}!{src}{is_r['depreciation']}",
                "ebit": f"={c}{R['ebitda']}-{c}{R['dep']}",
                "ebit_margin": f"=IFERROR({c}{R['ebit']}/{c}{R['revenue']},NA())",
                "tax_rate": f"={ctx.dy('tax_rate', n + j)}",
                "nopat": f"={c}{R['ebit']}*(1-{c}{R['tax_rate']})",
                "add_dep": f"={c}{R['dep']}",
                "capex": f"={q(S_PPE)}!{src}{ppe_r['capex']}",
                "lease_add": f"={q(S_SCH)}!{src}{ctx.r(S_SCH, 'lease_add')}",
                "dnwc": f"={q(S_WC)}!{src}{wc_r['delta_nwc']}",
                "reinvestment": f"={c}{R['capex']}+{c}{R['lease_add']}-{c}{R['dep']}+{c}{R['dnwc']}",
                "reinv_rate": f"=IF({c}{R['nopat']}>0,{c}{R['reinvestment']}/{c}{R['nopat']},0)",
                "fcff": f"={c}{R['nopat']}-{c}{R['reinvestment']}",
            }
        else:
            k = j - nf + 1
            r5 = f"${lastx}${R['reinv_rate']}"
            cells = {
                "growth": f"=${lastx}${R['growth']}+({g_ref}-${lastx}${R['growth']})*{k}/{nfade}",
                "revenue": f"={p}{R['revenue']}*(1+{c}{R['growth']})",
                "ebit_margin": f"=${lastx}${R['ebit_margin']}",
                "ebit": f"={c}{R['revenue']}*{c}{R['ebit_margin']}",
                "tax_rate": f"=${lastx}${R['tax_rate']}",
                "nopat": f"={c}{R['ebit']}*(1-{c}{R['tax_rate']})",
                "reinv_rate": f"={r5}+({g_ref}/$C${R['ronic']}-{r5})*{k}/{nfade}",
                "reinvestment": f"={c}{R['nopat']}*{c}{R['reinv_rate']}",
                "fcff": f"={c}{R['nopat']}-{c}{R['reinvestment']}",
            }
        # periods from the valuation date: only the stub of FY1 counts; each year's cash flow at its midpoint
        cells["frac"] = f"=$C${R['stub']}" if j == 0 else 1
        cells["period"] = (f"={c}{R['frac']}/2" if j == 0 else
                           f"=SUM($B${R['frac']}:{p}{R['frac']})+{c}{R['frac']}/2")
        cells["df"] = f"=1/(1+{w_ref})^{c}{R['period']}"
        cells["pv"] = f"={c}{R['fcff']}*{c}{R['frac']}*{c}{R['df']}"
        for key, v in cells.items():
            cell = ws.cell(R[key], 2 + j, v)
            fmt = {"tax_rate": F_PCT, "growth": F_PCT, "ebit_margin": F_PCT, "reinv_rate": F_PCT, "df": '0.0000',
                   "period": '0.00', "frac": '0.00'}.get(key, F_NUM)
            cell.number_format = fmt
            if key in ("fcff", "pv"):
                cell.font = Font(bold=True)
    labels = {"revenue": "Revenue", "growth": "  Revenue growth", "ebitda": "EBITDA", "dep": "Depreciation & amortisation",
              "ebit": "EBIT (operating, excl. other income)", "ebit_margin": "  EBIT margin", "tax_rate": "Tax rate",
              "nopat": "NOPAT = EBIT x (1 - t)", "add_dep": "D&A (memo)", "capex": "Capex",
              "lease_add": "New leases (right-of-use additions)", "dnwc": "Increase in net working capital",
              "reinvestment": "Net reinvestment = capex + new leases - D&A + change in NWC (fade: NOPAT x rate)",
              "reinv_rate": "Reinvestment rate = net reinvestment / NOPAT (fade: year-5 rate -> g / RONIC)",
              "fcff": "Free cash flow to firm (FCFF)",
              "frac": "Share of the year after the valuation date (FY1: stub)",
              "period": "Discount period from the valuation date (years, mid-period)", "df": "Discount factor",
              "pv": "Present value of FCFF = FCFF x share x discount factor"}
    for key, lab in labels.items():
        _label(ws, R[key], 1, lab).font = Font(bold=key in ("fcff", "pv"))
    last = ctx.col(n - 1)
    lastx_ic = ctx.col(n + nf - 1)
    prevx_ic = ctx.col(n + nf - 2)
    bic = ctx.r(S_BS, "invested_capital")
    avg_ic = f"AVERAGE(C{R['ic_prev']},C{R['ic_last']})"
    lb = fin.latest_bs or {}
    on_latest = bool(lb) and ctx.val.bridge_date == lb.get("label") and lb.get("label") != fin.period_labels[-1]

    def bridge_ref(bs_key, sch_key):
        """Half-year balance sheet (Schedules current-EV block) when it is the bridge date, else the annual one."""
        if on_latest:
            return f"={q(S_SCH)}!$B${ctx.r(S_SCH, sch_key)}"
        return f"={q(S_BS)}!${last}${bs_r[bs_key]}"

    summary = [
        ("wacc", "WACC", f"={q(S_WACC)}!$C${WACC_ROWS['wacc']}", F_PCT),
        ("g", "Terminal growth", f"={q(S_WACC)}!$C${WACC_ROWS['g']}", F_PCT),
        ("vdate", "Valuation date (Drivers)", f"={D['vdate']}", F_DATE),
        ("stub", f"Share of {ctx.forecast.year_labels[0]} after the valuation date (Drivers, YEARFRAC)",
         f"={D['ntm_w']}", '0.0000'),
        ("ic_prev", f"Operating invested capital {ctx.forecast.year_labels[-2]}", f"={q(S_BS)}!${prevx_ic}${bic}", F_NUM),
        ("ic_last", f"Operating invested capital {ctx.forecast.year_labels[-1]}", f"={q(S_BS)}!${lastx_ic}${bic}", F_NUM),
        ("roic_raw", "Current ROIC (final explicit NOPAT / average invested capital)",
         f'=IF({avg_ic}>0,{lastx}{R["nopat"]}/{avg_ic},"n/a")', F_PCT),
        ("roic_cap", "ROIC cap", f"={D['roic_cap']}", '0%'),
        ("roic", "ROIC used (capped; floored at g + 1%)",
         f"=IF({avg_ic}>0,MIN(C{R['roic_cap']},MAX(C{R['roic_raw']},C{R['g']}+{ctx.drv['min_spread']})),C{R['roic_cap']})", F_PCT),
        ("ronic_share", "Share of ROIC premium kept (active scenario)", f"={D['ronic_share']}", '0%'),
        ("ronic_ovr", "Terminal RONIC override (Drivers)", f'=IF(ISNUMBER({D["ronic_ovr"]}),{D["ronic_ovr"]},"none")', F_PCT),
        ("ronic_cap", "Cap on the RONIC rule", f"={D['ronic_cap']}", '0%'),
        ("ronic", "Terminal RONIC = MIN(cap, MAX(WACC, MIN(ROIC, WACC + share x (ROIC - WACC)))), floored at g + 1%",
         f"=MAX(C{R['g']}+{ctx.drv['min_spread']},IF(ISNUMBER(C{R['ronic_ovr']}),C{R['ronic_ovr']},MIN(C{R['ronic_cap']},"
         f"MAX(C{R['wacc']},MIN(C{R['roic']},C{R['wacc']}+C{R['ronic_share']}*(C{R['roic']}-C{R['wacc']}))))))", F_PCT),
        ("sum_pv_explicit", "PV of FCFF, explicit years", f"=SUM({first}{R['pv']}:{lastx}{R['pv']})", F_NUM),
        ("sum_pv_fade", "PV of FCFF, fade years", f"=SUM({get_column_letter(2 + nf)}{R['pv']}:{lastf}{R['pv']})", F_NUM),
        ("sum_pv", "Sum of PV of FCFF", f"=C{R['sum_pv_explicit']}+C{R['sum_pv_fade']}", F_NUM),
        ("tv", "Terminal value = NOPAT x (1+g) x (1 - g/RONIC) / (WACC - g)",
         f"={lastf}{R['nopat']}*(1+C{R['g']})*(1-C{R['g']}/C{R['ronic']})/(C{R['wacc']}-C{R['g']})", F_NUM),
        ("pv_tv", "PV of terminal value (final-year mid-year factor)", f"=C{R['tv']}*{lastf}{R['df']}", F_NUM),
        ("ev", "Enterprise value", f"=C{R['sum_pv']}+C{R['pv_tv']}", F_NUM),
        ("tv_share", "Terminal value share of EV", f"=C{R['pv_tv']}/C{R['ev']}", '0%'),
        ("bs_date", "Equity bridge: latest balance sheet on or before the valuation date", ctx.val.bridge_date
         or fin.period_labels[-1], None),
        ("cash", "Add: cash & equivalents", bridge_ref("cash", "ev_cash"), F_NUM),
        ("inv", "Add: investments", bridge_ref("investments", "ev_inv"), F_NUM),
        ("debt", "Less: borrowings (incl. leases)", bridge_ref("borrowings", "ev_debt"), F_NUM),
        ("minority", "Less: minority interest", bridge_ref("minority_interest", "ev_mi"), F_NUM),
        ("equity", "Equity value", f"=C{R['ev']}+C{R['cash']}+C{R['inv']}-C{R['debt']}-C{R['minority']}", F_NUM),
        ("shares", "Shares outstanding (Cr)", f"={D['shares']}", '#,##0.00'),
        ("dcf_value", "DCF value per share today (₹)", f"=C{R['equity']}/C{R['shares']}", F_RS),
        ("ke", "Cost of equity", f"={q(S_WACC)}!$C${WACC_ROWS['ke']}", F_PCT),
        ("div_yield", "Dividend yield", f"={D['div_yield']}", '0.00%'),
        ("dcf_12m", "DCF value in 12 months (₹) = value x (1 + Ke - dividend yield)",
         f"=C{R['dcf_value']}*(1+C{R['ke']}-C{R['div_yield']})", F_RS),
        ("tv_nopat_mult", "Implied terminal multiple of NOPAT (x)",
         f"=C{R['tv']}/({lastf}{R['nopat']}*(1+C{R['g']}))", F_X1),
        ("exit_mult", "Cross-check: current EV / EBITDA (x) (Schedules)",
         f"={q(S_SCH)}!$B${ctx.r(S_SCH, 'ev_ebitda')}", F_X1),
        ("exit_value", "Cross-check: exit-multiple value per share (₹)",
         f"=IFERROR((C{R['sum_pv_explicit']}+{lastx}{R['ebitda']}*C{R['exit_mult']}/(1+C{R['wacc']})"
         f"^SUM(B{R['frac']}:{lastx}{R['frac']})+C{R['cash']}"
         f"+C{R['inv']}-C{R['debt']}-C{R['minority']})/C{R['shares']},\"n/a\")", F_RS),
    ]
    for key, lab, f, fmt in summary:
        r = R[key]
        bold = key in ("ev", "equity", "dcf_value", "dcf_12m")
        _label(ws, r, 1, lab).font = Font(bold=bold)
        cell = ws.cell(r, 3, f)
        if fmt:
            cell.number_format = fmt
        cell.font = Font(bold=bold)
        if key in ("dcf_value", "dcf_12m"):
            cell.fill = _fill(pal.light)
            ws.cell(r, 1).fill = _fill(pal.light)
    _write_sensitivity(ws, ctx, nf, nfade)
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = "B5"


def _write_sensitivity(ws, ctx: Ctx, nf: int, nfade: int):
    """WACC x g grid. Each cell re-runs the fade and terminal stages (explicit FCFF fixed) via a helper row."""
    R, D, pal = DCF_ROWS, ctx.drv, ctx.palette
    h = R["sens_head"]
    ws.cell(h - 1, 1, "Sensitivity: DCF value per share today (₹) - WACC (rows) vs terminal growth (columns)").font = \
        Font(bold=True, color=pal.dark)
    ws.cell(h, 1, "WACC \\ g").font = Font(bold=True)
    lastx = get_column_letter(1 + nf)
    hs, sc = h + len(WACC_STEPS) + 1, 2 + len(G_STEPS)  # step inputs: row below the grid, column right of it
    ws.cell(hs, 1, "Step from the active g (input)").font = Font(size=9, color=GREY)
    ws.cell(h, sc, "WACC step (input)").font = Font(size=9, color=GREY)
    for j, s in enumerate(G_STEPS):
        mark_input(_put(ws, hs, 2 + j, s, F_PCT))
        cell = ws.cell(h, 2 + j, f"=$C${R['g']}+{get_column_letter(2 + j)}${hs}")
        cell.number_format = F_PCT
        cell.font = Font(bold=True, color=pal.text_on_dark)
        cell.fill = _fill(pal.dark)
    bridge = f"$C${R['cash']}+$C${R['inv']}-$C${R['debt']}-$C${R['minority']}"
    avg_ic = f"AVERAGE($C${R['ic_prev']},$C${R['ic_last']})"
    H = HELPER_COL0
    hc = lambda k: get_column_letter(H + k)
    ws.cell(h - 1, H, "Sensitivity helper (one row per grid cell): WACC, g, ROIC, RONIC, then growth / revenue / FCFF "
                      "for each fade year (reinvestment rate from the year-5 rate to g / RONIC), then value per "
                      "share").font = Font(size=8, color=GREY)
    for i, s in enumerate(WACC_STEPS):
        r = h + 1 + i
        mark_input(_put(ws, r, sc, s, F_PCT))
        wc = ws.cell(r, 1, f"=$C${R['wacc']}+${get_column_letter(sc)}{r}")
        wc.number_format = F_PCT
        wc.font = Font(bold=True)
        for j in range(len(G_STEPS)):
            hr = h + 1 + i * len(G_STEPS) + j
            w_, g_ = f"${hc(0)}{hr}", f"${hc(1)}{hr}"
            ws.cell(hr, H, f"=$A{r}")
            ws.cell(hr, H + 1, f"={get_column_letter(2 + j)}${h}")
            ws.cell(hr, H + 2, f"=IF({avg_ic}>0,MIN($C${R['roic_cap']},MAX($C${R['roic_raw']},{g_}+{ctx.drv['min_spread']})),$C${R['roic_cap']})")
            roic_ = f"${hc(2)}{hr}"
            ws.cell(hr, H + 3, f"=MAX({g_}+{ctx.drv['min_spread']},IF(ISNUMBER($C${R['ronic_ovr']}),$C${R['ronic_ovr']},"
                               f"MIN($C${R['ronic_cap']},MAX({w_},MIN({roic_},"
                               f"{w_}+$C${R['ronic_share']}*({roic_}-{w_}))))))")
            ronic_ = f"${hc(3)}{hr}"
            r5 = f"${lastx}${R['reinv_rate']}"
            pv_terms = []
            for k in range(1, nfade + 1):
                cg, crv, cf = H + 4 + 3 * (k - 1), H + 5 + 3 * (k - 1), H + 6 + 3 * (k - 1)
                ws.cell(hr, cg, f"=${lastx}${R['growth']}+({g_}-${lastx}${R['growth']})*{k}/{nfade}")
                prev_rev = f"${lastx}${R['revenue']}" if k == 1 else f"{hc(crv - H - 3)}{hr}"
                ws.cell(hr, crv, f"={prev_rev}*(1+{get_column_letter(cg)}{hr})")
                rate_k = f"({r5}+({g_}/{ronic_}-{r5})*{k}/{nfade})"
                ws.cell(hr, cf, f"={get_column_letter(crv)}{hr}*${lastx}${R['ebit_margin']}*(1-${lastx}${R['tax_rate']})"
                                f"*(1-{rate_k})")
                pv_terms.append(f"{get_column_letter(cf)}{hr}/(1+{w_})^${get_column_letter(1 + nf + k)}${R['period']}")
            rev_last = f"{get_column_letter(H + 5 + 3 * (nfade - 1))}{hr}"
            nopat_last = f"{rev_last}*${lastx}${R['ebit_margin']}*(1-${lastx}${R['tax_rate']})"
            tv = (f"{nopat_last}*(1+{g_})*(1-{g_}/{ronic_})/({w_}-{g_})"
                  f"/(1+{w_})^${get_column_letter(1 + nf + nfade)}${R['period']}")
            explicit = (f"SUMPRODUCT($B${R['fcff']}:${lastx}${R['fcff']},$B${R['frac']}:${lastx}${R['frac']},"
                        f"1/(1+{w_})^$B${R['period']}:${lastx}${R['period']})")
            vcol = H + 4 + 3 * nfade
            ws.cell(hr, vcol, f'=IF({w_}-{g_}<0.005,"n/a",({explicit}+{"+".join(pv_terms)}+{tv}+{bridge})/$C${R["shares"]})')
            cell = ws.cell(r, 2 + j, f"={get_column_letter(vcol)}{hr}")
            cell.number_format = '#,##0'
            if i == 2 and j == 2:
                cell.font = Font(bold=True)
                cell.fill = _fill(pal.light)
    for k in range(4 + 3 * nfade + 1):
        ws.column_dimensions[get_column_letter(H + k)].hidden = True


# --------------------------------------------------------------------------- #
# Peers
# --------------------------------------------------------------------------- #
PEER_COLS = [("name", "Company", None), ("symbol", "Symbol", None), ("price", "Price (₹)", F_EPS),
             ("market_cap", "Market cap (₹ Cr)", F_NUM), ("pe", "P/E (x)", F_X1), ("pb", "P/B (x)", F_X1),
             ("ev", "EV (₹ Cr)", F_NUM), ("ev_ebitda", "EV/EBITDA (x)", F_X1), ("roe", "ROE % (latest FY)", '0.0'),
             ("roce", "ROCE % (latest FY)", '0.0'), ("sales_growth_3y", "Sales CAGR 3y", F_PCT),
             ("ebitda_margin", "EBITDA margin", F_PCT), ("net_margin", "Net margin", F_PCT),
             ("div_yield", "Div. yield %", '0.00'), ("basis", "Basis", None)]


def write_peers(wb, ctx: Ctx):
    from .peers import subject_snapshot

    ws = wb.create_sheet(S_PEERS)
    pal = ctx.palette
    ps = ctx.peers
    src = ps.source if ps is not None else "No peer data (offline run without a cached peer snapshot)"
    _title(ws, f"{ctx.fin.name} - Peer Comparison",
           f"{src}. EV = market cap + borrowings - cash - investments; multiples on TTM figures where Screener shows "
           "them. Blue cells are Screener values.", pal)
    heads = [h for _, h, _ in PEER_COLS] + ["Balance sheet", "Date aligned (1 = yes)", "EV/EBITDA valid",
                                            "EV/EBITDA kept (Tukey)", "Status"]
    _head_row(ws, 4, heads, pal)
    ws.column_dimensions["A"].width = 30
    for j in range(2, len(heads) + 1):
        ws.column_dimensions[get_column_letter(j)].width = 13
    ws.column_dimensions[get_column_letter(len(heads))].width = 28
    rows = [subject_snapshot(ctx.fin)] + (list(ps.peers) if ps is not None else [])
    r0 = 5
    evc = get_column_letter(1 + [k for k, _, _ in PEER_COLS].index("ev_ebitda"))
    c_bs, c_al, c_val, c_kept, c_st = (len(PEER_COLS) + k for k in range(1, 6))
    L_al, L_val, L_kept = (get_column_letter(x) for x in (c_al, c_val, c_kept))
    lo, hi = ctx.drv["peer_ev_lo"], ctx.drv["peer_ev_hi"]  # Drivers inputs (peers.EV_EBITDA_RANGE)
    pm = ctx.val.peer_multiple
    last = r0 + len(rows) - 1
    rm = last + 2
    # trim block below the medians: quartiles of the valid values, fences, then quartiles of the kept values
    tb = rm + 2
    T = {key: tb + k for k, key in enumerate(("t_k", "t_q1", "t_q3", "t_lo", "t_hi", "t_med", "t_p25", "t_p75"))}
    p1, pn = r0 + 1, max(last, r0 + 1)
    vrng, krng = f"{L_val}{p1}:{L_val}{pn}", f"{L_kept}{p1}:{L_kept}{pn}"
    for i, p in enumerate(rows):
        r = r0 + i
        for j, (key, _, fmt) in enumerate(PEER_COLS, 1):
            v = getattr(p, key)
            if v is None:
                continue
            c = _put(ws, r, j, v, fmt)
            if i == 0:
                c.font = Font(bold=True, color=BLUE if not isinstance(v, str) else BLACK)
        ws.cell(r, c_bs, p.bs_date or "n/a")
        if i == 0:
            continue
        status = pm.status.get(p.symbol, "") if pm is not None else ""
        _put(ws, r, c_al, 0 if status.startswith("balance sheet") else 1, '0')
        _put(ws, r, c_val, f'=IF(AND(ISNUMBER({evc}{r}),{evc}{r}>{lo},{evc}{r}<{hi},{L_al}{r}=1),{evc}{r},"")', F_X1)
        _put(ws, r, c_kept, f'=IF(ISNUMBER({L_val}{r}),IF(COUNT({vrng})<2,{L_val}{r},IF(AND({L_val}{r}>=$C${T["t_lo"]},'
                            f'{L_val}{r}<=$C${T["t_hi"]}),{L_val}{r},"")),"")', F_X1)
        ws.cell(r, c_st, status).font = Font(size=9, color=GREY if status == "kept" else "C00000")
    ws.cell(rm, 1, "Peer median (excl. subject; EV/EBITDA: Tukey-trimmed)").font = Font(bold=True)
    for j, (key, _, fmt) in enumerate(PEER_COLS, 1):
        if fmt is None or key in ("price", "market_cap", "ev"):
            continue
        col = get_column_letter(j)
        if key == "ev_ebitda":
            f = f"=C{T['t_med']}"
        else:
            f = (f'=IF(COUNT({col}{r0 + 1}:{col}{last})>=1,MEDIAN({col}{r0 + 1}:{col}{last}),"n/a")'
                 if len(rows) > 1 else '="n/a"')
        c = ws.cell(rm, j, f)
        c.number_format = fmt
        c.font = Font(bold=True)
    k_iqr = float(ctx.cfg["relative"]["peer_iqr_k"])
    two = f"COUNT({vrng})>=2"
    trim = [("t_k", "Tukey multiple of the interquartile range", k_iqr, '0.0'),
            ("t_q1", "Valid EV/EBITDA: quartile 1 (QUARTILE = QUARTILE.INC)", f'=IF({two},QUARTILE({vrng},1),"n/a")', F_X1),
            ("t_q3", "Valid EV/EBITDA: quartile 3 (QUARTILE = QUARTILE.INC)", f'=IF({two},QUARTILE({vrng},3),"n/a")', F_X1),
            ("t_lo", "Lower fence = Q1 - k x (Q3 - Q1)",
             f'=IF({two},C{T["t_q1"]}-C{T["t_k"]}*(C{T["t_q3"]}-C{T["t_q1"]}),"n/a")', F_X1),
            ("t_hi", "Upper fence = Q3 + k x (Q3 - Q1)",
             f'=IF({two},C{T["t_q3"]}+C{T["t_k"]}*(C{T["t_q3"]}-C{T["t_q1"]}),"n/a")', F_X1),
            ("t_med", "Trimmed median EV/EBITDA (base case)",
             f'=IF(COUNT({krng})>=2,MEDIAN({krng}),"n/a")', F_X1),
            ("t_p25", "Trimmed 25th percentile (bear case)", f'=IF(COUNT({krng})>=2,QUARTILE({krng},1),"n/a")',
             F_X1),
            ("t_p75", "Trimmed 75th percentile (bull case)", f'=IF(COUNT({krng})>=2,QUARTILE({krng},3),"n/a")',
             F_X1)]
    if len(rows) > 1:
        for key, lab, f, fmt in trim:
            ws.cell(T[key], 1, lab).font = Font(bold=key == "t_med")
            _put(ws, T[key], 3, f, fmt, bold=key == "t_med")
        ctx.refs["peer_ev_ebitda"] = f"{q(S_PEERS)}!$C${T['t_med']}"
        ctx.refs["peer_p25"] = f"{q(S_PEERS)}!$C${T['t_p25']}"
        ctx.refs["peer_p75"] = f"{q(S_PEERS)}!$C${T['t_p75']}"
    else:
        ctx.refs["peer_ev_ebitda"] = f"{q(S_PEERS)}!${evc}${rm}"
    ws.cell(rm + 1, 1, f"EV/EBITDA uses peers between {EV_EBITDA_RANGE[0]:.0f}x and {EV_EBITDA_RANGE[1]:.0f}x "
                       "(Drivers inputs) whose balance sheet is within "
                       f"{int(ctx.cfg['relative']['peer_bs_max_gap_months'])} months of the subject's (unknown dates "
                       "kept), then drops Tukey outliers; at least two peers.").font = Font(size=9, color=GREY)
    nxt = T["t_p75"] + 2
    if ps is not None and ps.warnings:
        for k, wtxt in enumerate(ps.warnings):
            ws.cell(nxt + k, 1, wtxt).font = Font(size=9, color=GREY)
        nxt += len(ps.warnings)
    if ps is not None and ps.has_history:
        _write_peer_history(ws, ctx, rows, nxt + 1)
    ws.freeze_panes = "B5"
    ws.sheet_view.showGridLines = False


PEER_HISTORY_LABELS = {"sales_growth": "Revenue growth", "ebitda_margin": "EBITDA margin", "net_margin": "Net margin",
                       "roe": "ROE (net profit / average equity)",
                       "roce": "ROCE ((PBT + interest) / average (equity + borrowings))"}


def _write_peer_history(ws, ctx: Ctx, companies, r: int):
    """Five fiscal years of each ratio: reported values per company, live peer median, company gap to the median."""
    from .peers import HISTORY_METRICS

    pal, ps = ctx.palette, ctx.peers
    years = ps.history_years()
    if not years:
        return
    ny = len(years)
    width = 2 + ny + 1
    _section(ws, r, "Multi-year ratios vs peers (fiscal years; one set of definitions for every company)", pal, width)
    others = sorted({p.year_end for p in ps.peers if p.year_end and p.year_end != companies[0].year_end})
    note = ("Computed from each company's Screener annual P&L and balance sheet. Average balances use the opening and "
            "closing year. Peer median needs at least two peers; gap = company minus median.")
    if others:
        names = ", ".join(p.symbol for p in ps.peers if p.year_end in others)
        note += f" Different fiscal year-end: {names}."
    ws.cell(r + 1, 1, note).font = Font(size=9, color=GREY)
    r += 3
    ctx.refs["peer_history"] = {}
    for metric in HISTORY_METRICS:
        _head_row(ws, r, [PEER_HISTORY_LABELS[metric], "Symbol"] + years + ["Years above median"], pal)
        r0 = r + 1
        for i, p in enumerate(companies):
            rr = r0 + i
            ws.cell(rr, 1, p.name).font = Font(bold=i == 0)
            ws.cell(rr, 2, p.symbol).font = Font(bold=i == 0)
            hist = p.history.get(metric, {})
            for j, y in enumerate(years):
                v = hist.get(y)
                if v is not None:
                    _put(ws, rr, 3 + j, v, F_PCT, bold=i == 0)
        last = r0 + len(companies) - 1
        rm, rg = last + 1, last + 2
        ws.cell(rm, 1, "Peer median (excl. subject)").font = Font(bold=True)
        ws.cell(rg, 1, "Company minus median").font = Font(bold=True, color=pal.dark)
        refs = {}
        for j, y in enumerate(years):
            col = get_column_letter(3 + j)
            rng = f"{col}{r0 + 1}:{col}{last}"
            c = ws.cell(rm, 3 + j, f'=IF(COUNT({rng})>=2,MEDIAN({rng}),"n/a")' if last > r0 else '="n/a"')
            c.number_format, c.font = F_PCT, Font(bold=True)
            g = ws.cell(rg, 3 + j, f'=IF(AND(ISNUMBER({col}{r0}),ISNUMBER({col}{rm})),{col}{r0}-{col}{rm},"n/a")')
            g.number_format, g.font = '+0.0%;-0.0%;0.0%', Font(bold=True, color=pal.dark)
            refs[y] = (f"{col}{rm}", f"{col}{rg}")
        c1, c2 = get_column_letter(3), get_column_letter(2 + ny)
        ab = ws.cell(rg, 3 + ny, f'=COUNTIF({c1}{rg}:{c2}{rg},">0")&" of "&COUNT({c1}{rg}:{c2}{rg})')
        ab.font, ab.alignment = Font(bold=True), Alignment(horizontal="center")
        for k in range(r0, rg + 1):
            ws.cell(k, 1).border = Border(bottom=THIN)
        ctx.refs["peer_history"][metric] = refs
        r = rg + 2


# --------------------------------------------------------------------------- #
# Valuation summary (methods -> target -> rating)
# --------------------------------------------------------------------------- #
def _rating_formula(cell: str, cfg: dict, drv: Dict[str, str]) -> str:
    """Rating from the expected total return; the thresholds are Drivers input cells (config rating_thresholds)."""
    expr = f'"{cfg.get("rating_floor", "SELL")}"'
    for j, (_t, label) in reversed(list(enumerate(cfg["rating_thresholds"]))):
        expr = f'IF({cell}>={drv[f"rating_{j}"]},"{label}",{expr})'
    return "=" + expr


def write_valuation_summary(wb, ctx: Ctx):
    ws = wb.create_sheet(S_VAL)
    pal, fin, v, n, D = ctx.palette, ctx.fin, ctx.val, ctx.n_act, ctx.drv
    _title(ws, f"{fin.name} - Valuation Summary (12-month target)",
           "Target = weighted blend of DCF (rolled forward 12 months), P/E vs own 5-year history and EV/EBITDA vs peer "
           "median, on next-twelve-months (NTM) earnings; weights renormalise over methods that are available. A sourced "
           "sum-of-the-parts replaces the blend.", pal)
    ws["A3"] = "₹ per share unless stated; amounts in ₹ Cr"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws.column_dimensions["A"].width = 52
    for col in "BCDEFGH":
        ws.column_dimensions[col].width = 13
    ws.column_dimensions["I"].width = 70
    is_r = ctx.rows[S_IS]
    R: Dict[str, int] = {}
    r = 4
    _section(ws, r, "1. P/E vs own history (fiscal-year-end, actual traded price, that year's share count)", pal, 8)
    r += 1
    hist = list(v.pe_history.items())
    _head_row(ws, r, ["", *[k for k, _ in hist]], pal)
    R["pe_head"] = r
    labels_idx = {f"FY{y % 100:02d}": k for k, y in enumerate(fin.years)}
    md = ctx.md
    prices = (md.month_end_prices_unadj or md.month_end_prices) if md is not None else {}
    from .valuation import _MONTH

    rel = ctx.cfg["relative"]
    rows = {"price": "Month-end price at fiscal year end (₹)",
            "earn": "Earnings for P/E: attributable profit excl. exceptional items (₹ Cr)",
            "attrib": "Attributable profit (₹ Cr)", "eps": "Reported EPS (₹)",
            "shares": "Share count (Cr) = attributable profit / EPS if within the Drivers band of today's, else today's",
            "pe": "P/E (x)", "kept": "P/E kept (x) (years above the outlier multiple x median excluded)"}
    for j, key in enumerate(rows):
        R[f"pe_{key}"] = r + 1 + j
        ws.cell(r + 1 + j, 1, rows[key])
    r = R["pe_kept"] + 1
    for key in ("pe_out_mult", "pe_med_all"):
        R[key] = r
        r += 1
    rng = f"B{R['pe_pe']}:{get_column_letter(max(2, len(hist) + 1))}{R['pe_pe']}"
    krng = f"B{R['pe_kept']}:{get_column_letter(max(2, len(hist) + 1))}{R['pe_kept']}"
    for j, (lab, pe) in enumerate(hist, 2):
        k = labels_idx[lab]
        mon = _MONTH.get(fin.period_labels[k][:3])
        price = prices.get(f"{fin.years[k]}-{mon:02d}")
        cl = get_column_letter(j)
        isc = lambda key: f"{q(S_IS)}!{ctx.col(k)}{is_r[key]}"
        _put(ws, R["pe_price"], j, price, F_EPS)
        _put(ws, R["pe_earn"], j, f"={isc('profit_for_pe')}", F_NUM)
        _put(ws, R["pe_attrib"], j, f"={isc('profit_attributable')}", F_NUM)
        _put(ws, R["pe_eps"], j, f"={isc('eps')}", F_EPS)
        ratio = f"({cl}{R['pe_attrib']}/{cl}{R['pe_eps']})/{D['shares']}"
        _put(ws, R["pe_shares"], j, f"=IF(AND({cl}{R['pe_eps']}>0,{cl}{R['pe_attrib']}>0),IF(AND({ratio}>{D['share_lo']},"
                                    f"{ratio}<{D['share_hi']}),{cl}{R['pe_attrib']}/{cl}{R['pe_eps']},{D['shares']}),{D['shares']})",
             '#,##0.00')
        _put(ws, R["pe_pe"], j, f"={cl}{R['pe_price']}/({cl}{R['pe_earn']}/{cl}{R['pe_shares']})", F_X1, bold=True)
        _put(ws, R["pe_kept"], j, f'=IF(COUNT({rng})<2,{cl}{R["pe_pe"]},IF({cl}{R["pe_pe"]}<=$C${R["pe_out_mult"]}'
                                  f'*$C${R["pe_med_all"]},{cl}{R["pe_pe"]},"excluded"))', F_X1)
    ws.cell(R["pe_out_mult"], 1, "Outlier multiple of the median (config relative.pe_outlier_multiple)")
    mark_input(_put(ws, R["pe_out_mult"], 3, float(rel["pe_outlier_multiple"]), '0.0'))
    ws.cell(R["pe_med_all"], 1, "Median P/E, all years (x)")
    _put(ws, R["pe_med_all"], 3, f'=IF(COUNT({rng})>=1,MEDIAN({rng}),"n/a")', F_X1)
    ttm_pe = fin.ttm.get("profit_for_pe")
    cur_earn = ttm_pe if ttm_pe and ttm_pe > 0 else f"={q(S_IS)}!{ctx.col(n - 1)}{is_r['profit_for_pe']}"
    first_fc, second_fc = ctx.col(n), ctx.col(n + 1)
    shares = D["shares"]
    w_ = D["ntm_w"]
    items = [
        ("pe_median", "Median P/E of the kept years (x)", f'=IF(COUNT({krng})>=2,MEDIAN({krng}),"n/a")', F_X1),
        ("pe_mean", "Mean P/E of the kept years (x)", f'=IF(COUNT({krng})>=2,AVERAGE({krng}),"n/a")', F_X1),
        ("pe_sd", "Standard deviation of the kept years (x)", f'=IF(COUNT({krng})>=2,STDEV({krng}),"n/a")', F_X1),
        ("pe_cur_earn", "Earnings for the current P/E (₹ Cr): " + ("trailing twelve months, Screener 'Profit for PE'"
                                                                    if ttm_pe and ttm_pe > 0 else
                                                                    f"{fin.year_labels[-1]} (no TTM figure)"),
         cur_earn, F_NUM),
        ("pe_current", "Current P/E (x) = market cap / earnings for P/E",
         f'=IF(C{{cur_earn}}>0,{D["mcap"]}/C{{cur_earn}},"n/a")', F_X1),
        ("pe_rev", "Share of the gap to the median closed (config relative.pe_reversion)", float(rel["pe_reversion"]),
         '0%'),
        ("pe_base", "Base P/E (x) = current + share x (median - current)",
         '=IF(AND(ISNUMBER(C{cur}),ISNUMBER(C{med})),C{cur}+C{rev}*(C{med}-C{cur}),IF(ISNUMBER(C{cur}),C{cur},C{med}))',
         F_X1),
        ("pe_bear", "Bear P/E (x) = MIN(current, base - 1 SD)",
         '=MIN(IF(ISNUMBER(C{cur}),C{cur},C{base}),C{base}-IF(ISNUMBER(C{sd}),C{sd},0))', F_X1),
        ("pe_bull", "Bull P/E (x) = MAX(current, base + 1 SD)",
         '=MAX(IF(ISNUMBER(C{cur}),C{cur},C{base}),C{base}+IF(ISNUMBER(C{sd}),C{sd},0))', F_X1),
        ("ntm_eps", f"NTM EPS (₹) = weight x {ctx.forecast.year_labels[0]} + (1 - weight) x {ctx.forecast.year_labels[1]}",
         f"=({w_}*{q(S_IS)}!{first_fc}{is_r['profit_attributable']}+(1-{w_})*{q(S_IS)}!{second_fc}{is_r['profit_attributable']})/{shares}",
         F_EPS),
        ("pe_active", "P/E used, active scenario (x) (Drivers scenario inputs)", f"={D['pe_mult']}", F_X1),
        ("pe_value", "P/E value per share (₹) = P/E used x NTM EPS", None, F_RS),
        ("pe_low", "P/E value, bear multiple (₹)", None, F_RS),
        ("pe_high", "P/E value, bull multiple (₹)", None, F_RS),
    ]
    for key, *_ in items:
        R[key] = r
        r += 1
    sub = dict(cur=R["pe_current"], med=R["pe_median"], rev=R["pe_rev"], base=R["pe_base"], sd=R["pe_sd"],
               cur_earn=R["pe_cur_earn"], bull=R["pe_bull"], bear=R["pe_bear"])
    for key, lab, f, fmt in items:
        ws.cell(R[key], 1, lab)
        if f is None:
            continue
        if isinstance(f, str) and "{" in f and key != "ntm_eps":
            f = f.format(**sub)
        c = _put(ws, R[key], 3, f, fmt, bold=key in ("pe_base",),
                 color=BLUE if key in ("pe_rev",) or (key == "pe_cur_earn" and not isinstance(f, str)) else None)
        if key == "pe_rev":
            mark_input(c)
    pe_ok = f'AND(ISNUMBER(C{R["pe_base"]}),C{R["ntm_eps"]}>0)'
    for key, m in (("pe_value", "pe_active"), ("pe_low", "pe_bear"), ("pe_high", "pe_bull")):
        _put(ws, R[key], 3, f'=IF({pe_ok},C{R[m]}*C{R["ntm_eps"]},"n/a")', F_RS, bold=key == "pe_value")
    ws.cell(R["pe_base"], 9, v.pe_source).font = Font(size=9, color=GREY)

    r += 1
    _section(ws, r, "2. EV/EBITDA vs peer median", pal, 8)
    r += 1
    dcf = DCF_ROWS
    bridge = (f"{q(S_DCF)}!$C${dcf['cash']}+{q(S_DCF)}!$C${dcf['inv']}-{q(S_DCF)}!$C${dcf['debt']}"
              f"-{q(S_DCF)}!$C${dcf['minority']}")
    ev_rows = [
        ("peer_mult", "Peer median EV/EBITDA (x), Tukey-trimmed (Peers)", f"={ctx.refs['peer_ev_ebitda']}", F_X1),
        ("peer_active", "EV/EBITDA used, active scenario (x) (Drivers scenario inputs: median, 75th pct., 25th pct.)",
         f"={D['ev_mult']}", F_X1),
        ("ev_guard", "Multi-segment guard: 1 = segments in different industries, no sourced SOTP and Screener's "
                     "peers (EV/EBITDA weight 0)", 1 if v.ev_weight_zeroed else 0, '0'),
        ("ntm_ebitda", "NTM EBITDA (₹ Cr)",
         f"={w_}*{q(S_IS)}!{first_fc}{is_r['ebitda']}+(1-{w_})*{q(S_IS)}!{second_fc}{is_r['ebitda']}", F_NUM),
        ("bridge", "Cash + investments - borrowings - minority (₹ Cr)", f"={bridge}", F_NUM),
        ("ev_value", "EV/EBITDA value per share (₹)", None, F_RS),
    ]
    for key, lab, f, fmt in ev_rows:
        R[key] = r
        ws.cell(r, 1, lab)
        if f:
            _put(ws, r, 3, f, fmt)
        r += 1
    _put(ws, R["ev_value"], 3, f'=IF(AND(ISNUMBER(C{R["peer_active"]}),C{R["ntm_ebitda"]}>0),'
                               f'(C{R["peer_active"]}*C{R["ntm_ebitda"]}+C{R["bridge"]})/{shares},"n/a")', F_RS, bold=True)
    ws.cell(R["peer_mult"], 9, v.ev_source).font = Font(size=9, color=GREY)

    r += 1
    _section(ws, r, "3. Target price", pal, 8)
    r += 1
    _head_row(ws, r, ["Method", "Value (₹)", "Weight (input)", "Weight used", "Contribution"], pal)
    r += 1
    methods = [("dcf", "DCF, rolled forward 12 months", f"={q(S_DCF)}!$C${dcf['dcf_12m']}", D["w_dcf"]),
               ("pe", "P/E vs own history", f"=C{R['pe_value']}", D["w_pe"]),
               ("ev", "EV/EBITDA vs peers", f"=C{R['ev_value']}", f"IF(C{R['ev_guard']}=1,0,{D['w_ev']})")]
    mrows = {}
    for key, lab, f, wref in methods:
        mrows[key] = r
        ws.cell(r, 1, lab)
        _put(ws, r, 2, f, F_RS)
        _put(ws, r, 3, f"={wref}", '0%')
        r += 1
    avail = "+".join(f"IF(ISNUMBER(B{mrows[k]}),C{mrows[k]},0)" for k in mrows)
    for key in mrows:
        rr = mrows[key]
        _put(ws, rr, 4, f"=IF(ISNUMBER(B{rr}),C{rr}/({avail}),0)", '0%')
        _put(ws, rr, 5, f"=IF(ISNUMBER(B{rr}),B{rr}*D{rr},0)", F_RS)
    R.update({f"m_{k}": rr for k, rr in mrows.items()})
    R["blend"] = r
    ws.cell(r, 1, "Blended value (₹)").font = Font(bold=True)
    _put(ws, r, 5, f"=SUM(E{mrows['dcf']}:E{mrows['ev']})", F_RS, bold=True)
    r += 2
    ai = ctx.analyst
    sotp_rows = v.sotp
    R["sotp_head"] = r
    _section(ws, r, "4. Sum of the parts (analyst input; replaces the blend when present)", pal, 8)
    r += 1
    if sotp_rows and v.sotp_linked:
        r, sotp_ref = _write_linked_sotp(ws, ctx, R, r, f"C{R['bridge']}+{q(S_DCF)}!$C${dcf['minority']}", shares, w_)
        sotp_active = 1
    elif sotp_rows:
        _head_row(ws, r, ["Segment", "Metric (₹ Cr)", "Multiple (x)", "EV (₹ Cr)", "Method", "", "", "", "Source"], pal)
        r += 1
        s0 = r
        for s in sotp_rows:
            ws.cell(r, 1, s["segment"])
            if s.get("value_cr") is None:
                mark_input(_put(ws, r, 2, float(s["metric_value_cr"]), F_NUM), sourced=True)
                mark_input(_put(ws, r, 3, float(s["multiple"]), F_X1), sourced=True)
                _put(ws, r, 4, f"=B{r}*C{r}", F_NUM)
            else:
                mark_input(_put(ws, r, 4, float(s["value_cr"]), F_NUM), sourced=True)
            ws.cell(r, 5, s.get("method", ""))
            ws.cell(r, 9, s["source_text"]).font = Font(size=9, color=GREY)
            ws.cell(r, 1).fill = _fill(OVERRIDE_FILL)
            r += 1
        R["sotp_ev"] = r
        ws.cell(r, 1, "Total segment EV (₹ Cr)").font = Font(bold=True)
        _put(ws, r, 4, f"=SUM(D{s0}:D{r - 1})", F_NUM, bold=True)
        r += 1
        R["sotp_adj"] = r
        ws.cell(r, 1, "Less: other adjustment (₹ Cr) " + (f"- {ai.sotp_adjustment_note}" if ai else ""))
        _put(ws, r, 4, ai.sotp_other_adjustment_cr if ai else 0.0, F_NUM, color="C55A11")
        r += 1
        R["sotp_value"] = r
        ws.cell(r, 1, "SOTP value per share (₹)").font = Font(bold=True)
        _put(ws, r, 4, f"=(D{R['sotp_ev']}+C{R['bridge']}-D{R['sotp_adj']})/{shares}", F_RS, bold=True)
        sotp_active, sotp_ref = 1, f"D{R['sotp_value']}"
    else:
        ws.cell(r, 1, "Not used (no SOTP in analyst_inputs.json).").font = Font(size=9, color=GREY)
        sotp_active, sotp_ref = 0, "0"
    r += 2
    _section(ws, r, "5. Target, return and rating", pal, 8)
    r += 1
    final = [
        ("sotp_on", "SOTP active (1 = yes)", sotp_active, '0'),
        ("target", "TARGET PRICE, 12 months (₹)", None, F_RS),
        ("price", "Current price (₹)", f"={D['price']}", F_RS),
        ("upside", "Upside / (downside)", None, '+0.0%;-0.0%;0.0%'),
        ("div_yield", "Dividend yield", f"={D['div_yield']}", '0.00%'),
        ("etr", "Expected total return (upside + dividend yield)", None, '+0.0%;-0.0%;0.0%'),
        ("rating", "Rating", None, None),
    ]
    for key, lab, f, fmt in final:
        R[key] = r
        ws.cell(r, 1, lab).font = Font(bold=key in ("target", "rating", "etr"))
        if f is not None:
            _put(ws, r, 3, f, fmt)
        r += 1
    _put(ws, R["target"], 3, f"=IF(C{R['sotp_on']}=1,{sotp_ref},E{R['blend']})", F_RS, bold=True)
    _put(ws, R["upside"], 3, f"=C{R['target']}/C{R['price']}-1", '+0.0%;-0.0%;0.0%')
    _put(ws, R["etr"], 3, f"=C{R['upside']}+C{R['div_yield']}", '+0.0%;-0.0%;0.0%', bold=True)
    _put(ws, R["rating"], 3, _rating_formula(f"C{R['etr']}", ctx.cfg, ctx.drv), None, bold=True)
    for key in ("target", "rating"):
        ws.cell(R[key], 3).fill = _fill(pal.light)
        ws.cell(R[key], 1).fill = _fill(pal.light)
    th = ", ".join(f"{lab} >= {t:+.0%}" for t, lab in ctx.cfg["rating_thresholds"]) + f", else {ctx.cfg.get('rating_floor', 'SELL')}"
    ws.cell(R["rating"], 9, f"Rating on expected total return: {th}").font = Font(size=9, color=GREY)
    _write_target_sensitivity(ws, ctx, R, mrows, sotp_ref, r + 1)
    ctx.rows[S_VAL] = R
    ctx.refs.update({"target": f"{q(S_VAL)}!$C${R['target']}", "rating": f"{q(S_VAL)}!$C${R['rating']}",
                     "upside": f"{q(S_VAL)}!$C${R['upside']}", "etr": f"{q(S_VAL)}!$C${R['etr']}",
                     "blend": f"{q(S_VAL)}!$E${R['blend']}", "pe_value": f"{q(S_VAL)}!$C${R['pe_value']}",
                     "ev_value": f"{q(S_VAL)}!$C${R['ev_value']}"})
    ws.sheet_view.showGridLines = False


def _write_linked_sotp(ws, ctx: Ctx, R: Dict[str, int], r: int, net_cash: str, shares: str, w_: str):
    """SOTP on the Revenue Build segments: NTM segment EBITDA x sourced multiple, minorities as (1 - stake) x EV,
    eliminations at the EBITDA-weighted average multiple, net cash once. Returns (next row, value-per-share cell)."""
    from .valuation import ELIM_SEGMENT

    v, ai, n = ctx.val, ctx.analyst, ctx.n_act
    rb = ctx.drivers.revenue_build
    f1, f2 = ctx.col(n), ctx.col(n + 1)
    rbq = q(S_RB)
    ntm_rb = lambda row: f"({w_}*{rbq}!{f1}{row}+(1-{w_})*{rbq}!{f2}{row})"
    R["sotp_scale"] = r
    ws.cell(r, 1, "Scenario scale: NTM EBITDA, active scenario / base-case Revenue Build")
    _put(ws, r, 2, f"=C{R['ntm_ebitda']}/{ntm_rb(ctx.r(S_RB, 'cons_ebitda'))}", '0.0000')
    r += 1
    _head_row(ws, r, ["Segment", "NTM EBITDA (₹ Cr)", "Multiple (x)", "EV (₹ Cr)", "Stake", "Minority (₹ Cr)",
                      "Attributable EV (₹ Cr)", "", "Source"], pal=ctx.palette)
    r += 1
    s0 = r
    seg_row = {s.name: j for j, s in enumerate(rb.segments)}
    k = f"$B${R['sotp_scale']}"
    for s in v.sotp:
        ws.cell(r, 1, s["segment"])
        if s["segment"] == ELIM_SEGMENT:
            _put(ws, r, 2, f"={ntm_rb(ctx.r(S_RB, 'cons_ebitda'))}*{k}-SUM(B{s0}:B{r - 1})", F_NUM)
            _put(ws, r, 3, f"=SUM(D{s0}:D{r - 1})/SUM(B{s0}:B{r - 1})", F_X1)
            _put(ws, r, 5, 1, '0%')
        else:
            j = seg_row[s["build_segment"]]
            _put(ws, r, 2, f"={ntm_rb(ctx.r(S_RB, f's{j}_ebitda'))}*{k}", F_NUM)
            for col, val, fmt in ((3, s["multiple"], F_X1), (5, s["stake"], '0%')):
                mark_input(_put(ws, r, col, float(val), fmt), sourced=True)
        _put(ws, r, 4, f"=B{r}*C{r}", F_NUM)
        _put(ws, r, 6, f"=(1-E{r})*D{r}", F_NUM)
        _put(ws, r, 7, f"=D{r}-F{r}", F_NUM)
        ws.cell(r, 9, s["source_text"]).font = Font(size=9, color=GREY)
        r += 1
    R["sotp_ev"] = r
    ws.cell(r, 1, "Total (₹ Cr)").font = Font(bold=True)
    for col in (2, 4, 6, 7):
        _put(ws, r, col, f"=SUM({get_column_letter(col)}{s0}:{get_column_letter(col)}{r - 1})", F_NUM, bold=True)
    r += 1
    R["sotp_cash"] = r
    ws.cell(r, 1, "Add: cash + investments - borrowings (₹ Cr; minorities are in the stakes, not at book)")
    _put(ws, r, 7, f"={net_cash}", F_NUM)
    r += 1
    R["sotp_adj"] = r
    ws.cell(r, 1, "Less: other adjustment (₹ Cr) " + (f"- {ai.sotp_adjustment_note}" if ai else ""))
    _put(ws, r, 7, ai.sotp_other_adjustment_cr if ai else 0.0, F_NUM, color="C55A11")
    r += 1
    R["sotp_value"] = r
    ws.cell(r, 1, "SOTP value per share (₹)").font = Font(bold=True)
    _put(ws, r, 7, f"=(G{R['sotp_ev']}+G{R['sotp_cash']}-G{R['sotp_adj']})/{shares}", F_RS, bold=True)
    return r + 1, f"G{R['sotp_value']}"


def _write_target_sensitivity(ws, ctx: Ctx, R: Dict[str, int], mrows: Dict[str, int], sotp_ref: str, r: int):
    """Target price grids as live formulas: WACC x g (DCF grid on the DCF sheet, rolled forward 12 months) and P/E
    multiple x NTM EPS. Only that method's value changes; the other contributions and the weights are kept."""
    pal, v, dcf = ctx.palette, ctx.val, DCF_ROWS
    _section(ws, r, "6. Target price sensitivity (₹, live; a sourced SOTP replaces every cell)", pal, 8)
    sotp_on = f"$C${R['sotp_on']}"
    contrib = lambda k: f"$E${mrows[k]}"
    wt = lambda k: f"$D${mrows[k]}"
    roll = f"(1+{q(S_DCF)}!$C${dcf['ke']}-{q(S_DCF)}!$C${dcf['div_yield']})"
    r += 1
    R["tg_head"] = r
    ws.cell(r, 1, "Target: WACC (rows) \\ terminal growth (columns)").font = Font(bold=True)
    h = dcf["sens_head"]
    for j in range(len(G_STEPS)):
        cell = ws.cell(r, 2 + j, f"={q(S_DCF)}!{get_column_letter(2 + j)}${h}")
        cell.number_format = F_PCT
        cell.font = Font(bold=True, color=pal.text_on_dark)
        cell.fill = _fill(pal.dark)
    for i in range(len(WACC_STEPS)):
        rr = r + 1 + i
        _put(ws, rr, 1, f"={q(S_DCF)}!$A${h + 1 + i}", F_PCT, bold=True)
        for j in range(len(G_STEPS)):
            x = f"{q(S_DCF)}!{get_column_letter(2 + j)}{h + 1 + i}"
            f = (f'=IF({sotp_on}=1,{sotp_ref},IF(ISNUMBER({x}),{contrib("pe")}+{contrib("ev")}+{wt("dcf")}*{x}*{roll},'
                 f'"n/a"))')
            _put(ws, rr, 2 + j, f, '#,##0', bold=i == 2 and j == 2)
    ws.cell(r, 9, "DCF value per share at each WACC / g (DCF sheet grid) x (1 + Ke - dividend yield), times the DCF "
                  "weight used, plus the P/E and EV/EBITDA contributions").font = Font(size=9, color=GREY)
    r += 1 + len(WACC_STEPS) + 1
    R["tp_head"] = r
    if not v.target_grid_pe_eps:
        ws.cell(r, 1, "Target: P/E x NTM EPS not shown (no P/E value).").font = Font(size=9, color=GREY)
        R["sens_end"] = r + 1
        return
    ws.cell(r, 1, "Target: P/E multiple (rows) \\ NTM EPS (columns)").font = Font(bold=True)
    hs, sc = r + 1 + len(PE_STEPS), 2 + len(EPS_STEPS)  # step inputs: row below the grid, column right of it
    ws.cell(hs, 1, "NTM EPS step (input)").font = Font(size=9, color=GREY)
    ws.cell(r, sc, "P/E step (input)").font = Font(size=9, color=GREY)
    for j, s in enumerate(EPS_STEPS):
        mark_input(_put(ws, hs, 2 + j, s, '0%'))
        cell = ws.cell(r, 2 + j, f"=$C${R['ntm_eps']}*(1+{get_column_letter(2 + j)}${hs})")
        cell.number_format = F_EPS
        cell.font = Font(bold=True, color=pal.text_on_dark)
        cell.fill = _fill(pal.dark)
    for i, s in enumerate(PE_STEPS):
        rr = r + 1 + i
        mark_input(_put(ws, rr, sc, s, '0%'))
        _put(ws, rr, 1, f"=$C${R['pe_active']}*(1+${get_column_letter(sc)}{rr})", F_X1, bold=True)
        for j in range(len(EPS_STEPS)):
            f = (f"=IF({sotp_on}=1,{sotp_ref},{contrib('dcf')}+{contrib('ev')}+{wt('pe')}*$A{rr}"
                 f"*{get_column_letter(2 + j)}${r})")
            _put(ws, rr, 2 + j, f, '#,##0', bold=i == 2 and j == 2)
    ws.cell(r, 9, "P/E used x (1 + step) times NTM EPS x (1 + step), times the P/E weight used, plus the DCF and "
                  "EV/EBITDA contributions").font = Font(size=9, color=GREY)
    R["sens_end"] = hs + 1


def write_valuation_extras(wb, ctx: Ctx):
    """Valuation Summary sections 7 and 8: the football field (the PDF's bars, ``football_rows``, as live formulas
    with a floating-bar chart; current price and target as thin marker bars) and the multiples implied at the current
    price and at the target on NTM figures (``ratios.implied_multiples``)."""
    from openpyxl.chart import BarChart, Reference, Series
    from openpyxl.chart.data_source import AxDataSource, StrRef
    from openpyxl.chart.series import DataPoint
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.drawing.line import LineProperties

    ws = wb[S_VAL]
    pal, v, fin, D = ctx.palette, ctx.val, ctx.fin, ctx.drv
    R = ctx.rows[S_VAL]
    dcf, n = DCF_ROWS, ctx.n_act
    shares = D["shares"]
    r = R["sens_end"] + 1
    _section(ws, r, "7. Football field (₹ per share, live; the PDF valuation page shows the same bars)", pal, 8)
    r += 1
    R["ff_head"] = r
    _head_row(ws, r, ["Football field bar", "Low (₹)", "High (₹)", "Width (₹)", "Chart label"], pal)
    ws.cell(r, 1).alignment = Alignment(horizontal="left")
    bars = []  # (label, low, high, label formula or None, note)
    snap = ctx.snapshot
    lo52, hi52 = (snap.low_52, snap.high_52) if snap is not None else (fin.low_52, fin.high_52)
    if lo52 and hi52:
        bars.append(("52-week range", float(lo52), float(hi52), None,
                     "Market snapshot" + (f" ({snap.price_date_text})" if snap is not None else "")))
    if any(x is not None for row in v.sensitivity_grid for x in row):
        h = dcf["sens_head"]
        grid = f"{q(S_DCF)}!$B${h + 1}:${get_column_letter(1 + len(G_STEPS))}${h + len(WACC_STEPS)}"
        roll = f"(1+{q(S_DCF)}!$C${dcf['ke']}-{q(S_DCF)}!$C${dcf['div_yield']})"
        bars.append(("DCF, 12m (WACC, g +/-1pp)", f"=MIN({grid})*{roll}", f"=MAX({grid})*{roll}", None,
                     "DCF sheet WACC x g grid, rolled forward 12 months at Ke - dividend yield"))
    if v.pe_low is not None:
        lab = (f'="P/E "&TEXT(C{R["pe_bear"]},"0")&"x-"&TEXT(C{R["pe_bull"]},"0")&"x NTM EPS (bear-bull): "'
               f'&TEXT(B{{r}},"#,##0")&" - "&TEXT(C{{r}},"#,##0")')
        bars.append(("P/E bear-bull multiple x NTM EPS", f"=C{R['pe_low']}", f"=C{R['pe_high']}", lab,
                     "Section 1: bear and bull P/E x NTM EPS"))
    pm = v.peer_multiple
    if v.ev_ebitda_value is not None and pm is not None and pm.q1 is not None and "peer_p25" in ctx.refs:
        to_ps = lambda ref: f"=({ref}*C{R['ntm_ebitda']}+C{R['bridge']})/{shares}"
        lab = (f'="Peer EV/EBITDA "&TEXT({ctx.refs["peer_p25"]},"0")&"x-"&TEXT({ctx.refs["peer_p75"]},"0")'
               f'&"x (25th-75th pct.): "&TEXT(B{{r}},"#,##0")&" - "&TEXT(C{{r}},"#,##0")')
        bars.append(("Peer EV/EBITDA 25th-75th percentile", to_ps(ctx.refs["peer_p25"]), to_ps(ctx.refs["peer_p75"]),
                     lab, "Peers sheet trimmed quartiles x NTM EBITDA + bridge, per share"))
    if v.scenarios:
        sc = ctx.rows[S_SCEN]["target"]
        bars.append(("Bear - bull scenarios", f"={q(S_SCEN)}!$D${sc}", f"={q(S_SCEN)}!$B${sc}", None,
                     "Scenarios sheet (snapshot at build)"))
    f0 = r + 1
    for j, (label, lo, hi, lab, note) in enumerate(bars):
        rr = f0 + j
        ws.cell(rr, 1, label)
        c_lo = _put(ws, rr, 2, lo, F_RS)
        c_hi = _put(ws, rr, 3, hi, F_RS)
        if not isinstance(lo, str):
            c_lo.font = c_hi.font = Font(color=BLUE)
        _put(ws, rr, 4, f"=C{rr}-B{rr}", F_RS)
        _put(ws, rr, 5, lab.format(r=rr) if lab else f'=A{rr}&": "&TEXT(B{rr},"#,##0")&" - "&TEXT(C{rr},"#,##0")')
        ws.cell(rr, 9, note).font = Font(size=9, color=GREY)
    f1 = f0 + len(bars) - 1
    span = f"(MAX($C${f0}:$C${f1})-MIN($B${f0}:$B${f1}))*0.006" if bars else "1"
    for j, (label, ref) in enumerate((("Current price", D["price"]), ("12-month target", ctx.refs["target"]))):
        rr = f1 + 1 + j
        ws.cell(rr, 1, label)
        _put(ws, rr, 4, f"={span}", F_RS)
        _put(ws, rr, 2, f"={ref}-D{rr}/2", F_RS)
        _put(ws, rr, 3, f"=B{rr}+D{rr}", F_RS)
        _put(ws, rr, 5, f'="{label}: "&TEXT({ref},"#,##0")')
        ws.cell(rr, 9, "Marker bar centred on the value").font = Font(size=9, color=GREY)
    R["ff_last"] = last = f1 + 2
    ws.column_dimensions["E"].width = 13

    # 8. implied multiples
    r = last + 2
    _section(ws, r, "8. Multiples implied at the current price and at the target (next twelve months)", pal, 8)
    r += 1
    w_ = D["ntm_w"]
    f1c, f2c = ctx.col(n), ctx.col(n + 1)
    ntm = lambda sheet, key: f"{w_}*{q(sheet)}!{f1c}{ctx.r(sheet, key)}+(1-{w_})*{q(sheet)}!{f2c}{ctx.r(sheet, key)}"
    cf = lambda col: f"{q(S_CF)}!{col}{ctx.r(S_CF, 'cfo')}+{q(S_CF)}!{col}{ctx.r(S_CF, 'capex')}"
    inputs = [("im_eps", "NTM EPS (₹, section 1)", f"=C{R['ntm_eps']}", F_EPS),
              ("im_ebitda", "NTM EBITDA (₹ Cr, section 2)", f"=C{R['ntm_ebitda']}", F_NUM),
              ("im_fcf", "NTM free cash flow = CFO - capex (₹ Cr, Cash Flow)",
               f"={w_}*({cf(f1c)})+(1-{w_})*({cf(f2c)})", F_NUM),
              ("im_book", "NTM book equity (₹ Cr, Balance Sheet)", f"={ntm(S_BS, 'total_equity')}", F_NUM),
              ("im_bridge", "Net cash bridge: cash + investments - borrowings - minority (₹ Cr, section 2)",
               f"=C{R['bridge']}", F_NUM)]
    for key, lab, f, fmt in inputs:
        R[key] = r
        ws.cell(r, 1, lab)
        _put(ws, r, 3, f, fmt)
        r += 1
    _head_row(ws, r, ["Implied at", "Current price", "12-month target"], pal)
    ws.cell(r, 1).alignment = Alignment(horizontal="left")
    r += 1
    R["im_price"] = r
    ws.cell(r, 1, "Price (₹)")
    _put(ws, r, 2, f"={D['price']}", F_RS)
    _put(ws, r, 3, f"={ctx.refs['target']}", F_RS)
    from .ratios import IMPLIED_LABELS
    rows = {"mcap": ("=" + "{c}" + f"{R['im_price']}*{shares}", F_NUM),
            "ev": ("={c}{mcap}-$C$" + str(R["im_bridge"]), F_NUM),
            "pe": (f'=IF($C${R["im_eps"]}>0,{{c}}{R["im_price"]}/$C${R["im_eps"]},"n/a")', F_X1),
            "ev_ebitda": (f'=IF($C${R["im_ebitda"]}>0,{{c}}{{ev}}/$C${R["im_ebitda"]},"n/a")', F_X1),
            "fcf_yield": (f'=IF({{c}}{{mcap}}>0,$C${R["im_fcf"]}/{{c}}{{mcap}},"n/a")', F_PCT),
            "pb": (f'=IF($C${R["im_book"]}>0,{{c}}{{mcap}}/$C${R["im_book"]},"n/a")', F_X1)}
    for key in IMPLIED_LABELS:
        r += 1
        R[f"im_{key}"] = r
    for key, lab in IMPLIED_LABELS.items():
        rr = R[f"im_{key}"]
        ws.cell(rr, 1, lab)
        f, fmt = rows[key]
        for col in "BC":
            _put(ws, rr, 2 if col == "B" else 3, f.format(c=col, mcap=R["im_mcap"], ev=R["im_ev"]), fmt,
                 bold=key in ("pe", "ev_ebitda"))
    ws.cell(R["im_pe"], 9, "P/E and EV/EBITDA implied by the target show what the target asks the market to pay; "
                           "compare them with section 1 (own history) and the Peers sheet").font = Font(size=9, color=GREY)
    ctx.rows[S_VAL] = R

    # football-field chart below section 8: invisible low bar + visible width (floating bars)
    if bars:
        ch = BarChart()
        ch.type, ch.grouping, ch.overlap, ch.gapWidth = "bar", "stacked", 100, 50
        cats = Reference(ws, min_col=5, min_row=f0, max_row=last)
        base = Series(Reference(ws, min_col=2, min_row=f0, max_row=last), title="Low")
        base.graphicalProperties = GraphicalProperties(noFill=True, ln=LineProperties(noFill=True))
        width = Series(Reference(ws, min_col=4, min_row=f0, max_row=last), title="Range")
        width.graphicalProperties = GraphicalProperties(solidFill=pal.primary, ln=LineProperties(noFill=True))
        for idx, colr in ((len(bars), "404040"), (len(bars) + 1, "00B050")):
            dp = DataPoint(idx=idx)
            dp.graphicalProperties = GraphicalProperties(solidFill=colr, ln=LineProperties(solidFill=colr))
            width.dPt.append(dp)
        for s in (base, width):
            s.cat = AxDataSource(strRef=StrRef(f=f"{q(S_VAL)}!$E${f0}:$E${last}"))
            ch.series.append(s)
        ch.title = "Football field (₹ per share): current price grey, target green"
        ch.legend = None
        ch.y_axis.number_format = '#,##0'
        ch.y_axis.majorGridlines = None
        ch.x_axis.scaling.orientation = "maxMin"
        ch.x_axis.delete = ch.y_axis.delete = False
        lows = [b[1] for b in bars if not isinstance(b[1], str)] + [x for x in (
            v.pe_low, min((x for row in v.sensitivity_grid for x in row if x is not None), default=None),
            v.scenarios["bear"].target if v.scenarios else None) if x is not None]
        if lows:
            lo = min(lows + [fin.price, v.target_price])
            ch.y_axis.scaling.min = max(0.0, float(int(lo * 0.8 / 100) * 100))
        ch.width, ch.height = 24, 9
        ws.add_chart(ch, f"A{r + 2}")
        R["ff_chart"] = r + 2


RAT_KEYS = [("h_dupont",), "net_margin", "asset_turnover", "equity_multiplier", "roe_dupont", "roe_bs", None,
            ("h_roic",), "ebit_operating", "tax_rate", "nopat", "invested_capital", "roic", "roce", None,
            ("h_ps",), "shares", "eps", "bvps", "dps", "fcf", "fcfps", None,
            ("h_cmp",), "price_cmp", "pe_cmp", "pb_cmp", "ev_cmp", "ev_ebitda_cmp", "fcf_yield_cmp", "div_yield_cmp",
            None,
            ("h_tgt",), "price_tgt", "pe_tgt", "pb_tgt", "ev_tgt", "ev_ebitda_tgt", "fcf_yield_tgt", "div_yield_tgt"]


def write_ratios(wb, ctx: Ctx):
    """Ratios sheet (after Schedules): DuPont, ROIC, per-share data and multiples by year at the current price and at
    the target, as live formulas on the statements; definitions in ``equity_agent.ratios`` (``extended``,
    ``multiples``), checked cell by cell in tests/test_ratios_sheet.py."""
    from .ratios import EXTENDED_LABELS, MULTIPLE_LABELS

    ws = wb.create_sheet(S_RAT, index=wb.sheetnames.index(S_SCH) + 1)
    fin = ctx.fin
    _title(ws, f"{fin.name} - Ratios",
           "DuPont, return on invested capital, per-share data and valuation multiples by year (reported and "
           "forecast), at the current price and at the 12-month target. Returns use average balances, so the first "
           "reported year has none.", ctx.palette)
    _period_header(ws, ctx)
    ctx.rows[S_RAT] = R = _layout(RAT_KEYS)
    c = ctx.col
    w = lambda key, label, f, fmt=F_PCT, bold=False: _write_row(ws, ctx, S_RAT, key, label, f, f, fmt=fmt, bold=bold)
    x = lambda sheet, key, i: f"{q(sheet)}!{c(i)}{ctx.r(sheet, key)}"
    me = lambda key, i: f"{c(i)}{R[key]}"
    num = lambda key, i: f"ISNUMBER({me(key, i)})"

    def avg(sheet, key, i):
        return f"({x(sheet, key, i - 1)}+{x(sheet, key, i)})/2"

    pal = ctx.palette
    _section(ws, R["h_dupont"], "DuPont: ROE = net margin x asset turnover x equity multiplier", pal, ctx.n_all)
    w("net_margin", EXTENDED_LABELS["net_margin"],
      lambda i: f'=IF({x(S_IS, "sales", i)}>0,{x(S_IS, "net_profit", i)}/{x(S_IS, "sales", i)},"n/a")')
    w("asset_turnover", EXTENDED_LABELS["asset_turnover"],
      lambda i: "n/a" if i == 0 else (f'=IF({avg(S_BS, "total_assets", i)}>0,{x(S_IS, "sales", i)}/'
                                      f'({avg(S_BS, "total_assets", i)}),"n/a")'), fmt=F_X)
    w("equity_multiplier", EXTENDED_LABELS["equity_multiplier"],
      lambda i: "n/a" if i == 0 else (f'=IF({avg(S_BS, "total_equity", i)}>0,({avg(S_BS, "total_assets", i)})/'
                                      f'({avg(S_BS, "total_equity", i)}),"n/a")'), fmt=F_X)
    w("roe_dupont", EXTENDED_LABELS["roe_dupont"],
      lambda i: (f'=IF(AND({num("net_margin", i)},{num("asset_turnover", i)},{num("equity_multiplier", i)}),'
                 f'{me("net_margin", i)}*{me("asset_turnover", i)}*{me("equity_multiplier", i)},"n/a")'), bold=True)
    w("roe_bs", "ROE on the Balance Sheet (check: same)", lambda i: f"={x(S_BS, 'roe', i)}")

    _section(ws, R["h_roic"], "Return on invested capital", pal, ctx.n_all)
    w("ebit_operating", EXTENDED_LABELS["ebit_operating"],
      lambda i: f"={x(S_IS, 'ebitda', i)}-{x(S_IS, 'depreciation', i)}", fmt=F_NUM)
    w("tax_rate", EXTENDED_LABELS["tax_rate"],
      lambda i: f'=IF({x(S_IS, "pbt", i)}>0,{x(S_IS, "tax", i)}/{x(S_IS, "pbt", i)},"n/a")')
    w("nopat", EXTENDED_LABELS["nopat"],
      lambda i: f'=IF({num("tax_rate", i)},{me("ebit_operating", i)}*(1-{me("tax_rate", i)}),"n/a")', fmt=F_NUM)
    w("invested_capital", EXTENDED_LABELS["invested_capital"], lambda i: f"={x(S_BS, 'invested_capital', i)}",
      fmt=F_NUM)
    w("roic", EXTENDED_LABELS["roic"],
      lambda i: "n/a" if i == 0 else (f'=IF(AND({num("nopat", i)},({c(i - 1)}{R["invested_capital"]}+'
                                      f'{me("invested_capital", i)})/2>0),{me("nopat", i)}/(({c(i - 1)}'
                                      f'{R["invested_capital"]}+{me("invested_capital", i)})/2),"n/a")'), bold=True)
    w("roce", "ROCE, pre-tax (Balance Sheet)", lambda i: f"={x(S_BS, 'roce', i)}")

    _section(ws, R["h_ps"], "Per share (that year's share count; forecast at the valuation count)", pal, ctx.n_all)
    per = lambda f: (lambda i: f'=IF(AND({num("shares", i)},N({me("shares", i)})>0),({f(i)})/{me("shares", i)},"n/a")')
    w("shares", EXTENDED_LABELS["shares"], lambda i: f"={x(S_SCH, 'shares', i)}", fmt='#,##0.00')
    w("eps", EXTENDED_LABELS["eps"], lambda i: f"={x(S_IS, 'eps', i)}", fmt=F_EPS)
    w("bvps", EXTENDED_LABELS["bvps"], per(lambda i: x(S_BS, "total_equity", i)), fmt=F_EPS)
    w("dps", EXTENDED_LABELS["dps"], per(lambda i: x(S_IS, "dividends", i)), fmt=F_EPS)
    w("fcf", EXTENDED_LABELS["fcf"], lambda i: f"={x(S_CF, 'cfo', i)}+{x(S_CF, 'capex', i)}", fmt=F_NUM)
    w("fcfps", EXTENDED_LABELS["fcfps"], per(lambda i: me("fcf", i)), fmt=F_EPS)

    for tag, sfx, ref, title in (("CMP", "cmp", ctx.drv["price"], "Multiples at the current price"),
                                 ("target", "tgt", ctx.refs["target"], "Multiples at the 12-month target")):
        _section(ws, R[f"h_{sfx}"], f"{title} (EV on each year-end balance sheet: price x shares + borrowings "
                                    f"incl. leases + minority - cash - investments)", pal, ctx.n_all)
        P = lambda i, sfx=sfx: me(f"price_{sfx}", i)
        k = lambda key, sfx=sfx: f"{key}_{sfx}"
        w(k("price"), f"Price (₹) at {tag}", lambda i, ref=ref: f"={ref}", fmt=F_EPS)
        w(k("pe"), f"{MULTIPLE_LABELS['pe']} at {tag}",
          lambda i, P=P: f'=IF(AND({num("eps", i)},N({me("eps", i)})>0),{P(i)}/{me("eps", i)},"n/a")', fmt=F_X1)
        w(k("pb"), f"{MULTIPLE_LABELS['pb']} at {tag}",
          lambda i, P=P: f'=IF(AND({num("bvps", i)},N({me("bvps", i)})>0),{P(i)}/{me("bvps", i)},"n/a")', fmt=F_X1)
        w(k("ev"), f"{MULTIPLE_LABELS['ev']} at {tag}",
          lambda i, P=P: (f'=IF({num("shares", i)},{P(i)}*{me("shares", i)}+{x(S_BS, "borrowings", i)}'
                          f'+{x(S_BS, "minority_interest", i)}-{x(S_BS, "cash", i)}-{x(S_BS, "investments", i)},"n/a")'),
          fmt=F_NUM)
        w(k("ev_ebitda"), f"{MULTIPLE_LABELS['ev_ebitda']} at {tag}",
          lambda i, k=k: (f'=IF(AND({num(k("ev"), i)},{x(S_IS, "ebitda", i)}>0),{me(k("ev"), i)}/'
                          f'{x(S_IS, "ebitda", i)},"n/a")'), fmt=F_X1, bold=True)
        w(k("fcf_yield"), f"{MULTIPLE_LABELS['fcf_yield']} at {tag}",
          lambda i, P=P: f'=IF({num("fcfps", i)},{me("fcfps", i)}/{P(i)},"n/a")')
        w(k("div_yield"), f"{MULTIPLE_LABELS['div_yield']} at {tag}",
          lambda i, P=P: f'=IF({num("dps", i)},{me("dps", i)}/{P(i)},"n/a")')
    ws.sheet_view.showGridLines = False


# --------------------------------------------------------------------------- #
# Scenarios
# --------------------------------------------------------------------------- #
SCEN_ROWS = ["sales_growth", "ebitda_margin", "capex_pct", "ronic", "wacc", "terminal_growth", "dcf_value",
             "dcf_value_12m", "pe_value", "ev_ebitda_value", "target", "expected_total_return", "probability"]
SCEN_INDEX = {"base": 1, "bull": 2, "bear": 3}  # Drivers!C4


def write_scenarios(wb, ctx: Ctx):
    """Bull / base / bear and the reverse-DCF grid as a snapshot at build, with live stale checks. Excel data tables
    would recompute them, but LibreOffice (the only engine available to verify the workbook) evaluates data tables
    only one dependency level deep, so stored values are kept, per the plan."""
    ws = wb.create_sheet(S_SCEN)
    pal, v, D = ctx.palette, ctx.val, ctx.drv
    build_idx = SCEN_INDEX.get(ctx.forecast.scenario, 1)
    _title(ws, f"{ctx.fin.name} - Bull / Base / Bear",
           "Columns B-D: snapshot at build (each scenario through forecast, DCF and multiples, computed by the Python "
           "engine; grey values). Column E is live and follows Drivers!C4. If an input changes, the stale checks below "
           "say so: rebuild the model to refresh the snapshot.", pal)
    ws["A3"] = "₹ per share unless stated; amounts in ₹ Cr"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws.column_dimensions["A"].width = 52
    for col in "BCDEF":
        ws.column_dimensions[col].width = 14
    _head_row(ws, 4, ["Snapshot at build", "Bull", "Base", "Bear", "Live (Drivers!C4)"], pal)
    labels = {"sales_growth": ("Revenue growth, long run (driver)", F_PCT),
              "ebitda_margin": ("EBITDA margin, long run (driver)", F_PCT),
              "capex_pct": ("Capex % of revenue, forecast average", F_PCT), "ronic": ("Terminal RONIC", F_PCT),
              "wacc": ("WACC (base + scenario offset)", F_PCT),
              "terminal_growth": ("Terminal growth (base + scenario offset)", F_PCT),
              "dcf_value": ("DCF value today (₹)", F_RS), "dcf_value_12m": ("DCF value, 12 months (₹)", F_RS),
              "pe_value": ("P/E value (₹)", F_RS), "ev_ebitda_value": ("EV/EBITDA value (₹)", F_RS),
              "target": ("Scenario value, model blend (₹)", F_RS),
              "expected_total_return": ("Expected total return", '+0.0%;-0.0%'), "probability": ("Probability", '0%')}
    dcf = DCF_ROWS
    live = {"sales_growth": f"={D['sales_growth']}", "ebitda_margin": f"={D['ebitda_margin']}",
            "capex_pct": (f"=AVERAGE({q(S_PPE)}!{ctx.col(ctx.n_act)}{ctx.r(S_PPE, 'capex_pct')}:"
                          f"{ctx.last_col}{ctx.r(S_PPE, 'capex_pct')})"),
            "ronic": f"={q(S_DCF)}!$C${dcf['ronic']}",
            "wacc": f"={q(S_DCF)}!$C${dcf['wacc']}", "terminal_growth": f"={q(S_DCF)}!$C${dcf['g']}",
            "dcf_value": f"={q(S_DCF)}!$C${dcf['dcf_value']}", "dcf_value_12m": f"={q(S_DCF)}!$C${dcf['dcf_12m']}",
            "pe_value": f"={ctx.refs['pe_value']}", "ev_ebitda_value": f"={ctx.refs['ev_value']}"}
    # the SOTP on the revenue build values every scenario; otherwise the scenario value is the model blend
    tgt_ref = ctx.refs["target"] if v.sotp_linked else ctx.refs["blend"]
    if v.sotp_linked:
        labels["target"] = ("Scenario value, sum of the parts (₹)", F_RS)
    live["target"] = f"={tgt_ref}"
    live["expected_total_return"] = f"={tgt_ref}/{D['price']}-1+{D['div_yield']}"
    R = {}
    for i, key in enumerate(SCEN_ROWS):
        r = 5 + i
        R[key] = r
        lab, fmt = labels[key]
        ws.cell(r, 1, lab)
        for j, s in enumerate(("bull", "base", "bear"), 2):
            sv = v.scenarios.get(s)
            val = getattr(sv, key) if sv is not None else None
            if val is None:
                ws.cell(r, j, "n/a")
                continue
            _put(ws, r, j, val, fmt, color=GREY)
        if key in live:
            _put(ws, r, 5, live[key], fmt, bold=key == "target")
    r = 5 + len(SCEN_ROWS) + 1
    ws.cell(r, 1, "Probability-weighted value (₹)").font = Font(bold=True)
    _put(ws, r, 3, f"=SUMPRODUCT(B{R['probability']}:D{R['probability']},B{R['target']}:D{R['target']})", F_RS, bold=True)
    R["weighted"] = r
    r += 1
    ws.cell(r, 1, "Check: live value - stored value of the live scenario (must be 0)").font = Font(bold=True)
    _put(ws, r, 3, f"=ROUND(E{R['target']}-CHOOSE(Drivers!$C$4,C{R['target']},B{R['target']},D{R['target']}),2)",
         '0.00', bold=True)
    R["check"] = r
    r += 1
    ws.cell(r, 1, "Scenario snapshot status").font = Font(bold=True)
    _put(ws, r, 3, f'=IF(ABS(C{R["check"]})<{D["stale_tol"]},"OK","STALE: rebuild the model")', None, bold=True)
    R["status"] = r

    # reverse DCF: DCF value today at one flat 5-year growth rate, snapshot; implied growth live at the live price
    r += 2
    R["rev_head"] = r
    _section(ws, r, f"Reverse DCF (snapshot at build, {ctx.forecast.scenario} scenario): DCF value today at one flat "
                    "revenue growth rate for the 5 explicit years, all other drivers unchanged", pal, 6)
    r += 1
    price = D["price"]
    grid = v.reverse_dcf_grid
    R["rev_price"] = r
    ws.cell(r, 1, "Current price (₹, live)")
    _put(ws, r, 3, f"={price}", F_RS)
    r += 1
    R["rev_growth"] = r
    R["rev_status"] = r + 1
    R["rev_grid0"] = g0 = r + 3
    g1 = g0 + max(len(grid), 1) - 1
    ws.cell(r, 1, "Implied revenue growth a year (linear interpolation in the first bracketing interval)").font = \
        Font(bold=True)
    if grid:
        k = f"MATCH(TRUE,$C${g0}:$C${g1 - 1},0)"
        at = lambda col, off: f"INDEX(${col}${g0}:${col}${g1},{k}+{off})"
        f = (f'=IF(ISNA({k}),"not reached",{at("A", 0)}+(C{R["rev_price"]}-{at("B", 0)})/({at("B", 1)}-{at("B", 0)})'
             f'*({at("A", 1)}-{at("A", 0)}))')
        _put(ws, r, 3, f, F_PCT, bold=True)
    else:
        ws.cell(r, 3, "not computed")
    ws.cell(R["rev_status"], 1, "Reverse-DCF snapshot status (build scenario active and scenario check 0)").font = \
        Font(bold=True)
    _put(ws, R["rev_status"], 3, f'=IF(AND(Drivers!$C$4={build_idx},C{R["status"]}="OK"),"OK",'
                                 f'"STALE: rebuild the model")', None, bold=True)
    _head_row(ws, g0 - 1, ["Flat growth, 5 years", "DCF value today (₹)", "Brackets the price"], pal)
    for j, (gr, val) in enumerate(grid):
        rr = g0 + j
        _put(ws, rr, 1, gr, '0%', color=GREY)
        if val is None:
            ws.cell(rr, 2, "n/a")
        else:
            _put(ws, rr, 2, val, F_RS, color=GREY)
        if j < len(grid) - 1:
            _put(ws, rr, 3, f"=AND(ISNUMBER(B{rr}),ISNUMBER(B{rr + 1}),"
                            f"(N(B{rr})-$C${R['rev_price']})*(N(B{rr + 1})-$C${R['rev_price']})<=0)", None)
    ctx.rows[S_SCEN] = R
    ws.freeze_panes = "B5"
    ws.sheet_view.showGridLines = False


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #
CHECK_STATUS_OK = "OK"


def write_checks(wb, ctx: Ctx):
    """Model-integrity checks (live) with a master status cell, then the credibility items: TV share, the
    reverse-DCF snapshot and the model flags (with the analyst's response status). Only the integrity checks set the
    master status; the flags need the analyst's answer, not a model fix."""
    ws = wb.create_sheet(S_CHK)
    pal, fin, n, D, cfg = ctx.palette, ctx.fin, ctx.n_act, ctx.drv, ctx.cfg
    _title(ws, f"{fin.name} - Model checks",
           "Integrity checks recalculate with the model; MODEL CHECKS is OK only when every one passes (it is shown on "
           "the Cover and the Dashboard). Credibility items below need the analyst's judgement and do not change it.",
           pal)
    for col, w in zip("ABCDE", (66, 14, 14, 16, 90)):
        ws.column_dimensions[col].width = w
    R: Dict[str, int] = {}
    c, last = ctx.col, ctx.last_col
    rng = lambda sheet, key, i0, i1: f"{q(sheet)}!{c(i0)}{ctx.r(sheet, key)}:{c(i1)}{ctx.r(sheet, key)}"
    absmax = lambda x: f"=MAX(MAX({x}),-MIN({x}))"
    dcf, scen, vs = DCF_ROWS, ctx.rows[S_SCEN], ctx.rows[S_VAL]
    A = ctx.rows[S_DRV]
    ok = f'"{CHECK_STATUS_OK}","FAIL"'
    items = [
        ("bal", "Balance sheet balances (largest |assets - liabilities|, every year, ₹ Cr)",
         absmax(rng(S_BS, "balance_check", 0, ctx.n_all - 1)), 0.01, "<=", '#,##0.00',
         "Forecast cash comes from the Cash Flow sheet, so this is a real check (no plug)"),
        ("cash", "Cash flow adds up in the reported years (largest |CFO + CFI + CFF - net cash flow|, ₹ Cr)",
         absmax(rng(S_CF, "cash_check", 0, n - 1)), 2.0, "<=", '#,##0.0',
         "Limit: Screener rounds each line to 1 Cr (input cell). Balance-sheet cash is not compared: Screener's "
         "'Cash Equivalents' excludes some bank balances"),
        ("netblock", "Net block stays >= 0 in the forecast (smallest closing net block, ₹ Cr)",
         f"=MIN({rng(S_PPE, 'closing_net', n, ctx.n_all - 1)})", 0.0, ">=", F_NUM,
         "Depreciation is capped at the opening net block"),
        ("wacc_g", "WACC above terminal growth (WACC - g, active scenario)",
         f"={q(S_DCF)}!$C${dcf['wacc']}-{q(S_DCF)}!$C${dcf['g']}", f"={D['min_spread']}", ">=", F_PCT,
         "Terminal growth is capped at WACC - the minimum spread (Drivers input block)"),
        ("weights", "Target weights used sum to 1",
         f"=SUM({q(S_VAL)}!$D${vs['m_dcf']}:$D${vs['m_ev']})", 1.0, "=", '0.000',
         "Weights renormalise over the methods with a value"),
        ("order", "Scenario order: bear <= base <= bull (smallest step between scenario values, ₹; snapshot)",
         (f"=MIN({q(S_SCEN)}!$C${scen['target']}-{q(S_SCEN)}!$D${scen['target']},"
          f"{q(S_SCEN)}!$B${scen['target']}-{q(S_SCEN)}!$C${scen['target']})"), 0.0, ">=", F_RS,
         "Scenarios sheet, columns B-D"),
        ("snapshot", "Scenario snapshot matches the live model (Scenarios check cell, ₹)",
         f"={q(S_SCEN)}!$C${scen['check']}", f"={D['stale_tol']}", "abs<", '0.00',
         "Rebuild the model after changing inputs; the stored bull / base / bear values are from the build"),
    ]
    if q_anchored(ctx):
        items.append(("q_fy0", f"Quarterly: four {fin.year_labels[-1]} quarters vs reported annual revenue (gap, %)",
                      f"={q_cell('fy0_check')}/{q_cell('fy0_sales')}", 0.01, "abs<=", '0.00%',
                      "The FY1 anchor adds last year's remaining quarters, so they must add up to the year"))
    if rb_provided(ctx):
        from .revenue_build import BASE_YEAR_TOLERANCE

        bi = ctx.fin.years.index(ctx.drivers.revenue_build.base_year)
        items.append(("rb_gap", f"Revenue build: segments vs reported revenue in {fin.year_labels[bi]} (reconciling "
                                "item / reported revenue)",
                      f"={q(S_RB)}!{c(bi)}{ctx.r(S_RB, 'gap')}", BASE_YEAR_TOLERANCE, "abs<=", '0.00%',
                      "A smaller gap is carried as a reconciling line at its base-year share of the segments"))
    cogs = f"Drivers!$C${ctx.drow['cogs_pct']}"
    items += [
        ("a_growth", "Long-run revenue growth anchor between its floor (terminal growth) and cap",
         f"=Drivers!$C${A['a_growth']}", f"=Drivers!$C${A['a_cap']}", "anchor", F_PCT,
         "Drivers anchor block; the limit column shows the cap"),
        ("a_margin", "Long-run EBITDA margin anchor at most the gross margin (1 - COGS driver)",
         f"=Drivers!$C${A['a_margin']}", f"=1-{cogs}", "<=", F_PCT, "Drivers anchor block"),
    ]
    _head_row(ws, 4, ["Integrity check", "Value", "Limit", "Status", "Note"], pal)
    r = 5
    for key, lab, val, lim, op, fmt, note in items:
        R[key] = r
        ws.cell(r, 1, lab)
        _put(ws, r, 2, val, fmt)
        lc = _put(ws, r, 3, lim, fmt)
        if not isinstance(lim, str):
            mark_input(lc)
        test = {"<=": f"B{r}<=C{r}", ">=": f"ROUND(B{r},9)>=C{r}", "=": f"ABS(B{r}-C{r})<0.000001",
                "abs<": f"ABS(B{r})<C{r}", "abs<=": f"ABS(B{r})<=C{r}",
                "anchor": f"AND(ROUND(B{r},9)>=ROUND(Drivers!$C${A['a_floor']},9),ROUND(B{r},9)<=ROUND(C{r},9))"}[op]
        _put(ws, r, 4, f"=IF(ISNUMBER(B{r}),IF({test},{ok}),\"FAIL\")", None, bold=True)
        ws.cell(r, 5, note).font = Font(size=9, color=GREY)
        r += 1
    first, lastr = 5, r - 1
    r += 1
    R["master"] = r
    ws.cell(r, 1, "MODEL CHECKS").font = Font(bold=True, size=12)
    nfail = f'COUNTIF(D{first}:D{lastr},"FAIL")'
    _put(ws, r, 4, f'=IF({nfail}=0,"{CHECK_STATUS_OK}","FAIL: "&{nfail}&IF({nfail}=1," check"," checks"))', None,
         bold=True)
    for col in range(1, 5):
        ws.cell(r, col).fill = _fill(pal.light)
    ws.conditional_formatting.add(f"D{first}:D{r}", FormulaRule(formula=[f'LEFT(D{first},4)="FAIL"'],
                                                                font=Font(color="9C0006", bold=True),
                                                                fill=_fill("FFC7CE")))
    ws.conditional_formatting.add(f"D{first}:D{r}", FormulaRule(formula=[f'D{first}="{CHECK_STATUS_OK}"'],
                                                                font=Font(color="006100", bold=True),
                                                                fill=_fill("C6EFCE")))

    # credibility items
    r += 2
    _head_row(ws, r, ["Credibility item", "Value", "Limit", "Status", "Note"], pal)
    r += 1
    R["tv"] = r
    ws.cell(r, 1, "Terminal value share of DCF enterprise value")
    _put(ws, r, 2, f"={q(S_DCF)}!$C${dcf['tv_share']}", '0%')
    mark_input(_put(ws, r, 3, float(cfg["checks"]["tv_share_max"]), '0%'))
    _put(ws, r, 4, f'=IF(B{r}<=C{r},"within limit","above limit")', None, bold=True)
    ws.cell(r, 5, f"Flag {flag_title('TV_SHARE_HIGH')} (TV_SHARE_HIGH) above the limit").font = Font(size=9, color=GREY)
    r += 1
    R["rev"] = r
    ws.cell(r, 1, "Reverse-DCF snapshot (valid for the build scenario)")
    _put(ws, r, 4, f"={q(S_SCEN)}!$C${scen['rev_status']}", None, bold=True)
    ws.cell(r, 5, "Scenarios sheet; switching Drivers!C4 makes it stale by design").font = Font(size=9, color=GREY)
    r += 2
    resp = ctx.flag_responses or {}
    # two blocks of flags (static text, at build): the model family, then the company family. Neither feeds the
    # MODEL CHECKS master cell above; they need the analyst's answer, not a model fix.
    blocks = (("flags", "Model credibility flags (at build)", model_flags(ctx.flags)),
              ("company_flags", f"{CATEGORY_TITLES[COMPANY]} (at build)", company_flags(ctx.flags)))
    for key, heading, family in blocks:
        flags = [fl for fl in family if fl.severity in ("high", "medium")]
        hi = [fl for fl in flags if fl.severity == "high"]
        waiting = [fl for fl in hi if fl.code not in resp]
        R[key] = r
        ws.cell(r, 1, heading).font = Font(bold=True)
        ws.cell(r, 4, (f"{len(hi)} high, {len(waiting)} awaiting response" if hi else "no high flags")).font = \
            Font(bold=True, color="C00000" if waiting else BLACK)
        if key == "company_flags":
            ws.cell(r, 5, "Earnings quality and governance of the company (cash conversion, receivable days, "
                          "promoter stake, other income, promoter pledge when supplied); not part of MODEL "
                          "CHECKS").font = Font(size=9, color=GREY)
        r += 1
        _head_row(ws, r, ["Flag", "Severity", "Code", "Status", "Message"], pal)
        for fl in flags:
            r += 1
            ws.cell(r, 1, flag_title(fl.code)).font = Font(bold=fl.severity == "high")
            ws.cell(r, 2, fl.severity.upper())
            ws.cell(r, 3, fl.code).font = Font(size=8, color=GREY)
            st = ("answered" if fl.code in resp else "awaiting response") if fl.severity == "high" else "note"
            ws.cell(r, 4, st).font = Font(bold=st == "awaiting response", color="C00000" if st == "awaiting response"
                                          else BLACK)
            ws.cell(r, 5, fl.message).font = Font(size=9)
        if not flags:
            r += 1
            ws.cell(r, 1, "None.").font = Font(size=9, color=GREY)
        r += 2
    ctx.rows[S_CHK] = R
    ctx.refs["model_checks"] = f"{q(S_CHK)}!$D${R['master']}"
    ctx.refs["flag_status"] = f"{q(S_CHK)}!$D${R['flags']}"
    ctx.refs["company_flag_status"] = f"{q(S_CHK)}!$D${R['company_flags']}"
    ws.freeze_panes = "A5"
    ws.sheet_view.showGridLines = False


# --------------------------------------------------------------------------- #
# Analyst inputs
# --------------------------------------------------------------------------- #
def write_analyst_inputs(wb, ctx: Ctx):
    ws = wb.create_sheet(S_AI)
    pal, ai = ctx.palette, ctx.analyst
    _title(ws, f"{ctx.fin.name} - Analyst Inputs",
           "Sourced inputs from <SYMBOL>_analyst_inputs.json written by the host agent. Each changes the model only where "
           "shown (orange cells on the Drivers / Valuation Summary sheets).", pal)
    for col, w in zip("ABCDEF", (34, 16, 18, 16, 50, 90)):
        ws.column_dimensions[col].width = w
    ws.column_dimensions["G"].width = 16
    _head_row(ws, 4, ["Item", "Analyst value", "Unit", "Model value", "Rationale", "Source", "Changes the model"], pal)
    if ai is None:
        ws.cell(5, 1, "None: the model uses only reported data and config/market.json.").font = Font(color=GREY)
        return
    if ai.prepared_by or ai.as_of:
        ws.cell(3, 1, f"Prepared by {ai.prepared_by or 'n/a'} on {ai.as_of or 'n/a'} ({ai.path})").font = Font(size=9, color=GREY)
    for i, e in enumerate(ai.entries()):
        r = 5 + i
        ws.cell(r, 1, e["item"])
        c = ws.cell(r, 2, e["value"])
        if isinstance(e["value"], float) and abs(e["value"]) < 5:
            c.number_format = '0.0%'
        elif isinstance(e["value"], float):
            c.number_format = F_NUM
        if e.get("kind", "input") == "input":  # guidance and the pledge are records, not inputs to the model
            c.fill = _fill(OVERRIDE_FILL)
        ws.cell(r, 3, e.get("unit", ""))
        if e["model"] is not None:
            m = ws.cell(r, 4, e["model"])
            m.number_format = '0.0%' if abs(e["model"]) < 5 else '0.0'
        ws.cell(r, 5, e["rationale"]).alignment = Alignment(wrap_text=True)
        ws.cell(r, 6, e["source"]).alignment = Alignment(wrap_text=True)
        ws.cell(r, 7, "yes" if e["changes_model"] else "no (record only)")
    ws.sheet_view.showGridLines = False


# --------------------------------------------------------------------------- #
# Cover page
# --------------------------------------------------------------------------- #
def write_cover(wb, ctx: Ctx):
    """Filled last, so its values can link to the model (price, market cap, target, return, rating, checks)."""
    ws = wb[S_COVER]
    pal, fin, val, D = ctx.palette, ctx.fin, ctx.val, ctx.drv
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 3
    ws.column_dimensions["B"].width = 34
    ws.column_dimensions["C"].width = 60
    for r in range(1, 5):
        for col in range(1, 5):
            ws.cell(r, col).fill = _fill(pal.dark)
    ws["B2"] = fin.name
    ws["B2"].font = Font(size=22, bold=True, color=pal.text_on_dark)
    ws["B3"] = f"NSE: {fin.symbol}" + (f"   BSE: {fin.bse_code}" if fin.bse_code else "") + f"   |   {fin.sector} - {fin.industry}"
    ws["B3"].font = Font(size=11, color=pal.text_on_dark)
    view = "consolidated" if fin.consolidated else "standalone"
    info = [
        ("Model date", date.today().isoformat()),
        ("Data source", f"Screener.in ({view}), fetched {fin.fetched_at} - {fin.source_url}"),
        ("Price data", "yfinance (beta, price history) - " + (val.beta_source or "")),
        ("Units", "₹ crore unless stated; per-share values in ₹"),
        ("Fiscal years", f"FY{fin.years[0] % 100:02d}A - FY{fin.years[-1] % 100:02d}A reported, "
                         f"{ctx.forecast.year_labels[0]} - {ctx.forecast.year_labels[-1]} forecast, then "
                         f"{int(ctx.cfg.get('fade_years', 5))} fade years"),
        ("Current price (₹)", f"={D['price']}", F_EPS),
        ("Price date", ctx.snapshot.price_date if ctx.snapshot is not None else "n/a"),
        ("52-week high / low (₹)", (f"{ctx.snapshot.high_52:,.0f} / {ctx.snapshot.low_52:,.0f}"
                                    if ctx.snapshot is not None and ctx.snapshot.high_52 else "n/a")),
        ("Market cap (₹ Cr)", f"={D['mcap']}", F_NUM),
        ("Scenario (Drivers!C4)", "=Drivers!$D$4"),
        ("12-month target price (₹)", f"={ctx.refs['target']}", F_EPS),
        ("Upside / (downside)", f"={ctx.refs['upside']}", '+0.0%;-0.0%;0.0%'),
        ("Expected total return", f"={ctx.refs['etr']}", '+0.0%;-0.0%;0.0%'),
        ("Rating", f"={ctx.refs['rating']}"),
        ("Model checks (Checks sheet)", f"={ctx.refs['model_checks']}"),
        ("Credibility flags (Checks sheet)", f"={ctx.refs['flag_status']}"),
        ("Company quality flags (Checks sheet)", f"={ctx.refs['company_flag_status']}"),
        ("Analyst inputs", ctx.analyst.path if ctx.analyst is not None else "none"),
    ]
    r = 6
    for k, v, *fmt in info:
        ws.cell(r, 2, k).font = Font(bold=True)
        cell = ws.cell(r, 3, v)
        cell.alignment = Alignment(horizontal="left")
        if fmt:
            cell.number_format = fmt[0]
        if k.startswith(("Rating", "Model checks")):
            cell.font = Font(bold=True)
        r += 1
    r += 1
    ws.cell(r, 2, "Contents").font = Font(size=13, bold=True, color=pal.dark)
    for name in (S_DASH, S_DRV, S_AI, S_CB, S_RB, S_IS, S_Q, S_PPE, S_WC, S_CF, S_BS, S_SCH, S_RAT, S_WACC, S_DCF, S_VAL,
                 S_PEERS, S_SCEN, S_CHK):
        r += 1
        c = ws.cell(r, 2, f'=HYPERLINK("#\'{name}\'!A1","{name}")')
        c.font = Font(color="0563C1", underline="single")
    r += 2
    ws.cell(r, 2, "How to read this model").font = Font(size=13, bold=True, color=pal.dark)
    notes = [
        "Yellow cells are inputs you can edit; orange cells are sourced analyst inputs; blue numbers are reported "
        "figures; black numbers are formulas.",
        "Sheets are protected without a password so formulas are not overwritten by accident (Review > Unprotect "
        "Sheet to edit them). Long row definitions are in cell comments.",
        "Named cells: " + ", ".join(NAMED_RANGES) + " (Formulas > Name Manager).",
        "Change the scenario in Drivers!C4 (1 Base, 2 Bull, 3 Bear). Only forecast years and the valuation change.",
        "Change the year on the Dashboard (cell E6) to update the KPI cards and charts.",
        "Liquidity ratios are approximations: Screener does not split current and non-current items.",
        "This is an educational model, not investment advice.",
    ]
    for t in notes:
        r += 1
        ws.cell(r, 2, "- " + t)
    for heading, family in ((CATEGORY_TITLES["model"], model_flags(ctx.flags)),
                            (CATEGORY_TITLES[COMPANY], company_flags(ctx.flags))):
        if not family:
            continue
        r += 2
        ws.cell(r, 2, heading).font = Font(size=13, bold=True, color="C00000")
        for fl in family:
            r += 1
            ws.cell(r, 2, f"[{fl.severity.upper()}] {flag_title(fl.code)}").font = Font(bold=fl.severity == "high",
                                                                            color="C00000" if fl.severity == "high" else BLACK)
            ws.cell(r, 3, fl.message)
    warnings = list(fin.warnings) + list(ctx.drivers.notes) + list(val.warnings) + (list(ctx.md.warnings) if ctx.md else [])
    if warnings:
        r += 2
        ws.cell(r, 2, "Data notes & warnings").font = Font(size=13, bold=True, color="C00000")
        for t in warnings:
            r += 1
            ws.cell(r, 2, "- " + t).alignment = Alignment(wrap_text=False)


# --------------------------------------------------------------------------- #
# entry point
# --------------------------------------------------------------------------- #
def build_workbook(fin: CompanyFinancials, drivers: Drivers, forecast: Forecast, val: Valuation, palette: Palette,
                   cfg: dict, md: Optional[MarketData] = None, peers=None, analyst=None, flags=None,
                   snapshot=None, flag_responses=None) -> Workbook:
    from .config import with_defaults
    from .dashboard import build_dashboard  # local import: dashboard needs the row layouts

    ctx = Ctx(fin=fin, drivers=drivers, forecast=forecast, val=val, palette=palette, cfg=with_defaults(cfg), md=md,
              peers=peers, analyst=analyst, flags=list(flags or []), snapshot=snapshot,
              flag_responses=dict(flag_responses or {}))
    build_layouts(ctx)
    ctx.rows[S_DCF] = DCF_ROWS
    wb = Workbook()
    wb.active.title = S_COVER  # filled last (live links to the model)
    wb.create_sheet(S_DASH)  # placeholder position; filled by build_dashboard
    write_drivers(wb, ctx)
    write_analyst_inputs(wb, ctx)
    write_cost_breakdown(wb, ctx)
    write_revenue_build(wb, ctx)
    write_income_statement(wb, ctx)
    write_quarterly(wb, ctx)
    write_ppe(wb, ctx)
    write_working_capital(wb, ctx)
    write_cash_flow(wb, ctx)
    write_balance_sheet(wb, ctx)
    write_schedules(wb, ctx)
    write_wacc(wb, ctx)
    write_dcf(wb, ctx)
    write_peers(wb, ctx)
    write_valuation_summary(wb, ctx)
    _link_scenario_multiples(wb, ctx)
    write_scenarios(wb, ctx)
    write_valuation_extras(wb, ctx)  # football field + implied multiples (needs the Scenarios rows)
    write_ratios(wb, ctx)
    write_checks(wb, ctx)
    write_cover(wb, ctx)
    # sheet order: Valuation Summary before Peers
    wb.move_sheet(S_VAL, offset=-1)
    build_dashboard(wb, ctx)
    _finalize(wb, ctx)
    wb.calculation = CalcProperties(fullCalcOnLoad=True)
    wb.active = wb.sheetnames.index(S_DASH)
    return wb


def write_model(path, *args, cache_values: Optional[bool] = None, **kwargs) -> str:
    """Build and save the workbook. With LibreOffice installed the saved file also gets cached values (every formula's
    result stored next to it), so viewers that do not recalculate (previews, pandas, mail clients) show numbers; Excel
    still recalculates on open. ``cache_values=None`` follows the EQUITY_AGENT_CACHE_VALUES environment variable
    (default on; "0" turns it off)."""
    import os

    from . import recalc

    from .dashboard import add_year_spinner
    wb = build_workbook(*args, **kwargs)
    wb.save(path)
    spinner = getattr(wb, "year_spinner", None)
    if spinner:
        add_year_spinner(path, spinner)  # form control next to Dashboard!E6 (openpyxl cannot write one)
    if cache_values is None:
        cache_values = os.environ.get("EQUITY_AGENT_CACHE_VALUES", "1") != "0"
    if cache_values and recalc.soffice_path() is not None:
        recalc.cache_values(path)
    return str(path)


# --------------------------------------------------------------------------- #
# workbook hygiene: number formats, protection, print setup, names
# --------------------------------------------------------------------------- #
def _split_sections(fmt: str) -> List[str]:
    out, cur, in_q = [], "", False
    for ch in fmt:
        if ch == '"':
            in_q = not in_q
        if ch == ";" and not in_q:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return out + [cur]


def _unquoted(sec: str) -> str:
    return re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", sec)


def is_date_format(fmt: str) -> bool:
    return fmt != "General" and bool(re.search(r"[dmyhs]", _unquoted(fmt), re.I))


def _zero_text(sec: str) -> str:
    """How zero looks in a format section (no sign): quoted text kept, the number pattern as 0 with its decimals."""
    out, i = "", 0
    while i < len(sec):
        ch = sec[i]
        if ch == '"':
            j = sec.index('"', i + 1)
            out += sec[i + 1:j]
            i = j + 1
        elif ch == "\\":
            out += sec[i + 1:i + 2]
            i += 2
        elif ch == "_":
            out += " "
            i += 2
        elif ch == "*":
            i += 2
        elif ch == "[":
            i = sec.index("]", i) + 1
        elif ch in "#0?,.":
            m = re.match(r"[#0?,]*(\.([0#?]+))?", sec[i:])
            dec = len(m.group(2) or "")
            out += "0" + ("." + "0" * dec if dec else "")
            i += max(1, m.end())
        elif ch == "+":
            i += 1
        else:
            out += ch
            i += 1
    return out


def safe_format(fmt: str) -> str:
    """A number format that shows no negative zero in Excel: values that round to zero at the shown precision display
    as an unsigned zero (a literal), positives and negatives as before. Excel adds a minus sign to a negative value
    in every section whose condition is not strictly negative (the else section too), so the negatives that round
    away from zero take a [<=-h] section with an explicit '-' or parentheses, the small negatives a [<0] literal and
    everything else the positive pattern (checked in Excel, tests/test_workbook_hygiene.py). LibreOffice adds its
    own minus in the first section, so it shows those negatives with two signs."""
    if not fmt or fmt == "General" or "@" in fmt or fmt.startswith(("[>=", "[<=-")) or is_date_format(fmt):
        return fmt
    secs = _split_sections(fmt)
    pos = secs[0]
    m = re.search(r"\.([0#?]+)", _unquoted(pos))
    dec = len(m.group(1)) if m else 0
    h = 0.5 * 10 ** -dec / (100 if "%" in _unquoted(pos) else 1)
    hs = f"{h:.12f}".rstrip("0").rstrip(".")
    neg = secs[1] if len(secs) > 1 and secs[1] else pos
    if "-" not in _unquoted(neg) and "(" not in _unquoted(neg):
        neg = "-" + neg
    return f'[<=-{hs}]{neg};[<0]"{_zero_text(pos)}";{pos}'


NAMED_RANGES = ("Scenario", "SelectedYear", "WACC", "g", "Target", "Shares")
EMU_PER_PT = 12700


def _drawing_end(ws, drawing):
    """Last (column, row), 1-based, that a chart or image covers: the end cell of a two-cell anchor, else the start
    cell plus the drawing's size over the column widths (about 5.25 pt per character) and row heights (15 pt
    default). A cell-string anchor (not yet written) uses the chart size in cm or the image size in px."""
    anchor = drawing.anchor
    if isinstance(anchor, str):
        from openpyxl.utils.cell import coordinate_from_string, column_index_from_string
        letters, row = coordinate_from_string(anchor)
        col = column_index_from_string(letters)
        if hasattr(drawing, "series") or hasattr(drawing, "plot_area"):  # chart: width / height in cm
            w, h = drawing.width / 2.54 * 72, drawing.height / 2.54 * 72
        else:  # image: px at 96 dpi
            w, h = (drawing.width or 0) * 0.75, (drawing.height or 0) * 0.75
    else:
        to = getattr(anchor, "to", None)
        if to is not None:
            return to.col + 1, to.row + 1
        start, ext = getattr(anchor, "_from", None), getattr(anchor, "ext", None)
        if start is None:
            return None
        col, row = start.col + 1, start.row + 1
        if ext is None:
            return col, row
        w, h = ext.width / EMU_PER_PT, ext.height / EMU_PER_PT
    while w > 0:
        dim = ws.column_dimensions.get(get_column_letter(col))
        w -= ((dim.width if dim is not None and dim.width else 8.43) * 5.25)
        col += 1 if w > 0 else 0
    while h > 0:
        dim = ws.row_dimensions.get(row)
        h -= (dim.height if dim is not None and dim.height else 15.0)
        row += 1 if h > 0 else 0
    return col, row


def _finalize(wb, ctx: Ctx):
    """Formats without negative zero; every sheet protected without a password (input cells unlocked, columns and
    rows can still be resized); print areas, landscape A4 fitted to the page width with the frozen rows / columns as
    print titles (the Dashboard on one page); workbook names for the main inputs and results."""
    from openpyxl.workbook.defined_name import DefinedName

    cache: Dict[str, str] = {}
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                f = c.number_format
                if c.value is not None and f and f != "General":
                    if f not in cache:
                        cache[f] = safe_format(f)
                    if cache[f] != f:
                        c.number_format = cache[f]
        ws.protection.sheet = True
        ws.protection.formatColumns = False
        ws.protection.formatRows = False
        last_col, last_row = max(1, ws.max_column), max(1, ws.max_row)
        for d in list(ws._charts) + list(ws._images):  # Excel prints only the print area: include the drawings
            end = _drawing_end(ws, d)
            if end is not None:
                last_col, last_row = max(last_col, end[0]), max(last_row, end[1])
        ws.print_area = f"A1:{get_column_letter(last_col)}{last_row}"
        ws.page_setup.orientation = "landscape"
        ws.page_setup.paperSize = ws.PAPERSIZE_A4
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 1 if ws.title == S_DASH else 0
        fp = ws.freeze_panes
        if fp and ws.title != S_DASH:
            m = re.match(r"([A-Z]+)(\d+)", fp)
            col, row_ = m.group(1), int(m.group(2))
            if row_ > 1:
                ws.print_title_rows = f"1:{row_ - 1}"
            if col != "A":
                ws.print_title_cols = f"A:{get_column_letter(max(1, ws[col + '1'].column - 1))}"
    names = {"Scenario": "Drivers!$C$4", "SelectedYear": f"{S_DASH}!$E$6",
             "WACC": f"{q(S_DCF)}!$C${DCF_ROWS['wacc']}", "g": f"{q(S_DCF)}!$C${DCF_ROWS['g']}",
             "Target": ctx.refs["target"], "Shares": ctx.drv["shares"]}
    for name in NAMED_RANGES:
        wb.defined_names[name] = DefinedName(name, attr_text=names[name])
