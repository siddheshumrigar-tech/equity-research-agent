"""Lender Dashboard in the standard look of the industrial models (``dashboard.py``) with bank metrics, and the hidden
Dashboard_Calc sheet behind it.

Dashboard: the shared ``dashboard_header`` (banner with logo, Financial Year selector in E6, seven KPI cards, share
box) and eight charts at ``dashboard.CHART_ANCHORS``. Dashboard_Calc: the live KPI strip, the historical + 5-year
forecast performance table and the quarterly asset quality block, then the blocks that follow Dashboard!E6 (cards,
spread, funding mix, where income goes, P&L waterfall, NII history, ROE path, share info).

Every metric cell is a live Excel formula referencing Drivers, Income Statement, Balance Sheet, Capital & Returns,
Quarterly, Cost of Equity, Residual Income, Valuation Summary and Checks (zero hardcoded model floats).
"""
from __future__ import annotations

from typing import Dict, List

from openpyxl.chart import BarChart, LineChart, Reference, ScatterChart, Series
from openpyxl.chart.data_source import AxDataSource, StrRef
from openpyxl.chart.legend import Legend
from openpyxl.chart.marker import Marker
from openpyxl.chart.series import DataPoint
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.drawing.line import LineProperties
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter

from ..brand import text_on
from ..dashboard import (CHART_BG, GREEN, HIGHLIGHT, LINE_DARK, RATING_COLOURS, RED, SLICE_GROUP_BELOW, _axes,
                         _base_style, _labels, _lookup, _other_slice_label, _place, _rich, _row_series, _series,
                         dashboard_header, slice_format)
from .bank_base import S_CAP, BankCtx
from .bank_statements import F_NPA, F_PCT2
from .bank_valuation import F_RET
from .base import (F_EPS, F_NUM, F_PCT, F_RS, F_X, GREY, LABEL_MAX, S_BS, S_CALC, S_DASH, S_IS, S_Q, S_VAL, _fill,
                   _head_row, _label, _put, _section, _title, q)

# KPI cards: (title, Dashboard_Calc card key, number format, is_ratio, good_when_up), as ``dashboard.CARDS``
LENDER_CARDS = [("NII", "nii", '#,##0', False, True), ("Other Income", "oi", '#,##0', False, True),
                ("Op. Cost", "cost", '#,##0', False, False), ("PBT", "pbt", '#,##0', False, True),
                ("Net Profit", "np", '#,##0', False, True), ("ROA", "roa", '0.00%', True, True),
                ("ROE", "roe", '0.0%', True, True)]
CARD_SRC = {"nii": (S_IS, "nii"), "oi": (S_IS, "other_income_normal"), "cost": (S_IS, "operating_cost"),
            "pbt": (S_IS, "pbt"), "np": (S_IS, "net_profit"), "roa": (S_CAP, "roa"), "roe": (S_CAP, "roe")}
SPREAD_ROWS = [("NII", "nii_ratio"), ("Other income", "other_income_ratio"),
               ("Operating cost incl. provisions", "expense_ratio"), ("ROA", "roa")]
FUNDING_ROWS = [("Deposits", "deposits"), ("Borrowings", "borrowings"), ("Net worth", "total_equity"),
                ("Other liabilities", "other_liabilities")]
# "where income goes": (label, Income Statement key, sign, side), as ``dashboard.PIE_ROWS``
PIE_ROWS = [("Net interest income", "nii", "", "in"), ("Other income", "other_income_normal", "", "in"),
            ("Operating cost", "operating_cost", "", "use"), ("Tax", "tax", "", "use"),
            ("Minority share", "minority_share", "-", "use"),
            ("Attributable profit", "profit_attributable", "", "use"), ("Other", None, "", "other")]
WATERFALL_STEPS = [("Net interest income", "nii", "total"), ("Other income", "other_income_normal", "+"),
                   ("Operating cost", "operating_cost", "-"), ("Tax", "tax", "-"), ("Other items", None, "plug"),
                   ("Net profit", "net_profit", "total")]
CHART_TITLES = {"revenue": "Net Interest Income (₹ Cr) and Growth Y-o-Y", "expenses": "Funding Mix (₹ Cr)",
                "pie": "Where Income Goes", "margins": "Spread (% of Avg Assets)", "waterfall": "P&L Waterfall (₹ Cr)",
                "trade": "Quarterly Gross & Net NPA (%)", "trade_fallback": "NII & Attributable Profit (₹ Cr)",
                "liquidity": "Valuation Legs vs Price (₹/sh)", "fcf": "ROE: Reported vs Forecast"}


def dash_perf_indices(n_act: int, n_fc: int, max_hist: int = 5) -> List[int]:
    """Statement column indices shown on the Dashboard performance table: up to the last ``max_hist`` ratio-bearing
    reported years (indices ``1 .. n_act - 1``) followed by all ``n_fc`` forecast years."""
    avail_act = list(range(1, n_act))
    return avail_act[-max_hist:] + list(range(n_act, n_act + n_fc))


def dash_npa_indices(fin, max_quarters: int = 8) -> List[int]:
    """Indices into ``fin.quarter_labels`` of up to the latest ``max_quarters`` quarters reporting Gross or Net NPA."""
    qd = fin.quarters or {}
    gnpa = qd.get("gross_npa") or []
    nnpa = qd.get("net_npa") or []
    has_val = lambda arr, j: j < len(arr) and arr[j] is not None
    valid = [j for j in range(len(fin.quarter_labels)) if has_val(gnpa, j) or has_val(nnpa, j)]
    return valid[-max_quarters:]


def write_bank_dashboard(wb, ctx: BankCtx):
    """Write the lender ``Dashboard`` (standard layout, eight charts) and the hidden ``Dashboard_Calc`` sheet with
    100% live formulas."""
    dash = wb.create_sheet(S_DASH)
    ws = wb.create_sheet(S_CALC)
    pal, fin, v, D = ctx.palette, ctx.fin, ctx.val, ctx.drv
    V = ctx.rows[S_VAL]
    Q = ctx.rows[S_Q]
    _title(
        ws,
        f"{fin.name} - Dashboard calculations",
        f"Live tables behind the Dashboard: valuation, returns, spread, asset quality and {ctx.n_fc}-year forecast; "
        "the year blocks follow Dashboard!E6 (₹ Cr unless stated; per-share values in ₹; switch active scenario in "
        "Drivers!C4).",
        pal,
    )
    ws["A3"] = "₹ Cr unless stated; per-share values in ₹; ratios on average assets or average net worth"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 90

    perf_idx = dash_perf_indices(ctx.n_act, ctx.n_fc)
    n_perf = len(perf_idx)
    ws.column_dimensions["A"].width = LABEL_MAX
    for j in range(max(n_perf, 10)):
        ws.column_dimensions[get_column_letter(2 + j)].width = 12.5

    R: Dict[str, int] = {}
    r = 4
    # ---- 1. Executive Valuation & Return KPI Strip (A4:C16) ----------------------------------------------- #
    _section(ws, r, "1. Executive Valuation & Return KPIs (live links)", pal, 2)
    r += 1
    cur_pb_ref = f"{q(S_VAL)}!$C${V['pb_current']}"
    if "pb_factor" in V:
        fac_ref = f"{q(S_VAL)}!$C${V['pb_factor']}"
        cur_pb_formula = f'=IF(AND(ISNUMBER({cur_pb_ref}),ISNUMBER({fac_ref})),{cur_pb_ref}*{fac_ref},"n/a")'
    else:
        cur_pb_formula = f"={cur_pb_ref}"
    kpis = [
        ("kpi_price", "Share price (₹)", f"={D['price']}", F_RS, False),
        ("kpi_target", "12-month target price (₹)", f"={ctx.refs['target']}", F_RS, True),
        ("kpi_ri", "Residual income value, 12m (₹)", f"={ctx.refs['ri_12m']}", F_RS, False),
        ("kpi_pb", "Price to book value (₹)", f"={ctx.refs['pb_value']}", F_RS, False),
        ("kpi_pe", "P/E value (₹)", f"={ctx.refs['pe_value']}", F_RS, False),
        ("kpi_etr", "Expected total return (upside + dividend yield)", f"={ctx.refs['etr']}", F_RET, True),
        ("kpi_rating", "Rating", f"={ctx.refs['rating']}", None, True),
        ("kpi_scenario", "Active scenario (Drivers!C4)", "=Drivers!$D$4", None, True),
        ("kpi_ke", "Cost of equity (Ke)", f"={ctx.refs['ke']}", F_PCT2, False),
        ("kpi_cur_pb", "Current P/B (x)", cur_pb_formula, F_X, False),
        ("kpi_tgt_pb", "Target P/B, active scenario (x)", f"={q(S_VAL)}!$C${V['pb_active']}", F_X, False),
        ("kpi_checks", "Model checks", f"={ctx.refs['model_checks']}", None, True),
    ]
    thin = Side(style="thin", color="D9D9D9")
    for key, label, formula, fmt, bold in kpis:
        R[key] = r
        lbl = _label(ws, r, 1, label)
        lbl.font = Font(bold=bold)
        cell = _put(ws, r, 3, formula, fmt, bold=bold)
        ws.cell(r, 1).border = Border(bottom=thin)
        ws.cell(r, 2).border = Border(bottom=thin)
        cell.border = Border(bottom=thin)
        if key in ("kpi_target", "kpi_rating"):
            ws.cell(r, 1).fill = _fill(pal.light)
            ws.cell(r, 2).fill = _fill(pal.light)
            cell.fill = _fill(pal.light)
        r += 1

    rc = f"C{R['kpi_rating']}"
    for rating, (font_c, fill_c) in RATING_COLOURS.items():
        ws.conditional_formatting.add(
            rc, FormulaRule(formula=[f'$C${R["kpi_rating"]}="{rating}"'], font=Font(color=font_c, bold=True),
                            fill=_fill(fill_c))
        )
    ec = f"C{R['kpi_etr']}"
    ws.conditional_formatting.add(ec, FormulaRule(formula=[f"AND(ISNUMBER({ec}),{ec}>0)"],
                                                  font=Font(color=GREEN, bold=True)))
    ws.conditional_formatting.add(ec, FormulaRule(formula=[f"AND(ISNUMBER({ec}),{ec}<0)"],
                                                  font=Font(color=RED, bold=True)))
    cc = f"C{R['kpi_checks']}"
    ws.conditional_formatting.add(cc, FormulaRule(formula=[f'$C${R["kpi_checks"]}="OK"'],
                                                  font=Font(color="006100", bold=True), fill=_fill("C6EFCE")))
    ws.conditional_formatting.add(cc, FormulaRule(formula=[f'LEFT($C${R["kpi_checks"]},4)="FAIL"'],
                                                  font=Font(color="9C0006", bold=True), fill=_fill("FFC7CE")))

    # ---- 2. Historical + Forecast Performance Table ------------------------------------------------------- #
    r += 1
    _section(ws, r, "2. Historical & Forecast Performance (reported years + 5-year forecast)", pal, n_perf)
    r += 1
    R["perf_head"] = r
    ws.cell(r, 1, "Metric").font = Font(bold=True, color=pal.text_on_dark)
    ws.cell(r, 1).fill = _fill(pal.dark)
    for j, i in enumerate(perf_idx):
        col = 2 + j
        actual = i < ctx.n_act
        h = ws.cell(r, col, ctx.labels[i])
        h.font = Font(bold=True, color=pal.text_on_dark if actual else pal.text_on_light)
        h.fill = _fill(pal.dark if actual else pal.light)
        h.alignment = Alignment(horizontal="center")
    r += 1

    pb_years = list(v.pb_history)

    def pb_formula(i: int) -> str:
        bvps_ref = ctx.cell(S_CAP, "bvps", i)
        if i < ctx.n_act:
            fy_lab = f"FY{fin.years[i] % 100:02d}"
            if fy_lab in v.pb_history:
                vs_col = get_column_letter(2 + pb_years.index(fy_lab))
                return f"={q(S_VAL)}!{vs_col}{V['pb_mult']}"
        return f'=IF({bvps_ref}>0,{D["price"]}/{bvps_ref},"n/a")'

    perf_rows = [
        ("perf_nii_aa", "NII / average assets", lambda i: f"={ctx.cell(S_CAP, 'nii_ratio', i)}", F_PCT2, True),
        ("perf_cost_aa", "Cost-plus-provisions / average assets",
         lambda i: f"={ctx.cell(S_CAP, 'expense_ratio', i)}", F_PCT2, False),
        ("perf_roa", "ROA (PAT / average total assets)", lambda i: f"={ctx.cell(S_CAP, 'roa', i)}", F_PCT2, False),
        ("perf_roe", "ROE (attributable profit / average net worth)",
         lambda i: f"={ctx.cell(S_CAP, 'roe', i)}", F_PCT, True),
        ("perf_pb", "P/B (x) (reported: year-end traded P/B; forecast: current price / BVPS)",
         pb_formula, F_X, False),
        ("perf_assets", "Total assets (₹ Cr)", lambda i: f"={ctx.cell(S_BS, 'total_assets', i)}", F_NUM, True),
        ("perf_nii", "Net interest income (₹ Cr)", lambda i: f"={ctx.cell(S_IS, 'nii', i)}", F_NUM, True),
        ("perf_profit", "Attributable profit (₹ Cr)",
         lambda i: f"={ctx.cell(S_IS, 'profit_attributable', i)}", F_NUM, True),
        ("perf_bvps", "Book value per share, BVPS (₹)", lambda i: f"={ctx.cell(S_CAP, 'bvps', i)}", F_EPS, False),
    ]
    for key, label, fn, fmt, bold in perf_rows:
        R[key] = r
        _label(ws, r, 1, label).font = Font(bold=bold)
        for j, i in enumerate(perf_idx):
            cell = _put(ws, r, 2 + j, fn(i), fmt, bold=bold)
            if key == "perf_assets":
                cell.border = Border(top=Side(style="thin", color="808080"))
        if key == "perf_assets":
            ws.cell(r, 1).border = Border(top=Side(style="thin", color="808080"))
        r += 1

    # ---- 3. Quarterly Asset Quality Block ----------------------------------------------------------------- #
    r += 1
    q_show = dash_npa_indices(fin)
    _section(ws, r, "3. Quarterly Asset Quality (Gross & Net NPA % of advances)", pal, max(len(q_show), 2))
    r += 1
    R["npa_head"] = r
    if q_show:
        _head_row(ws, r, ["Quarter", *[fin.quarter_labels[j] for j in q_show]], pal)
        ws.cell(r, 1).alignment = Alignment(horizontal="left")
        r += 1
        qd = fin.quarters or {}
        for key, q_key, label, bold in (
            ("gross_npa", "gross_npa", "Gross NPA (% of gross advances)", True),
            ("net_npa", "net_npa", "Net NPA (% of net advances)", False),
        ):
            R[key] = r
            _label(ws, r, 1, label).font = Font(bold=bold)
            series = qd.get(q_key) or []
            for j, q_idx in enumerate(q_show):
                has_v = q_idx < len(series) and series[q_idx] is not None
                q_col = get_column_letter(2 + q_idx)
                val = f"={q(S_Q)}!{q_col}{Q[q_key]}" if has_v else "n/a"
                _put(ws, r, 2 + j, val, F_NPA if has_v else None, bold=bold)
            r += 1
    else:
        _head_row(ws, r, ["Asset quality", "Status"], pal)
        ws.cell(r, 1).alignment = Alignment(horizontal="left")
        r += 1
        for key, label in (
            ("gross_npa", "Gross NPA (% of gross advances)"),
            ("net_npa", "Net NPA (% of net advances)"),
        ):
            R[key] = r
            _label(ws, r, 1, label)
            c = ws.cell(r, 2, "not reported on Screener")
            c.font = Font(color=GREY, italic=True)
            r += 1

    _write_year_blocks(ws, ctx, R, r + 1)
    ws.sheet_state = "hidden"
    ctx.rows[S_CALC] = R

    dashboard_header(wb, dash, ctx, LENDER_CARDS, {key: R[f"card_{key}"] for _, key, *_ in LENDER_CARDS}, R["info"])
    _add_dashboard_charts(dash, ws, ctx, R, n_perf, len(q_show))
    note = dash.cell(41, 2, f"Source: Screener.in ({fin.view}) fetched {fin.fetched_at}. A = reported, E = model "
                            f"forecast (scenario switch in Drivers!C4). Cards and charts follow the year in E6, "
                            f"except the quarterly NPA chart (latest quarters) and the valuation legs (today). "
                            f"Op. cost = expenses + depreciation, incl. provisions. Detail tables on the "
                            f"Dashboard_Calc sheet. Not investment advice.")
    note.font = Font(size=8, italic=True, color="7F7F7F")


def _bold(ws, r: int, text: str):
    ws.cell(r, 1, text).font = Font(bold=True)


def _write_year_blocks(ws, ctx: BankCtx, R: Dict[str, int], r: int):
    """Dashboard_Calc blocks that follow Dashboard!E6 (the formulas of ``dashboard.build_calc`` on lender lines),
    starting at row ``r``; their rows go into ``R``."""
    fin, n_all = ctx.fin, ctx.n_all
    R["year"] = r
    _bold(ws, r, "Selected year / prior year (Dashboard!E6)")
    ws.cell(r, 2, f"={q(S_DASH)}!$E$6")
    ws.cell(r, 3, f"=B{r}-1")
    cur, pri = f"$B${r}", f"$C${r}"

    # cards: B = selected year, C = prior year, D = change (pp for ratios); a missing year is "n/a" (ratios start
    # in the second reported year, they use averages)
    r += 2
    R["cards_head"] = r
    _bold(ws, r, "Dashboard cards (selected year vs prior year)")
    for j, h in enumerate(("Selected", "Prior", "Change"), 2):
        ws.cell(r, j, h).font = Font(bold=True)
    r += 1
    for title, key, fmt, is_ratio, _ in LENDER_CARDS:
        sheet, src = CARD_SRC[key]
        R[f"card_{key}"] = r
        ws.cell(r, 1, title)
        years = f"{q(sheet)}!$B$4:${ctx.last_col}$4"
        if is_ratio:
            first = f"{q(sheet)}!$B$4"
            ws.cell(r, 2, f'=IF({cur}>{first},{_lookup(ctx, sheet, src, cur)},"n/a")')
            ws.cell(r, 3, f'=IF(AND(ISNUMBER(MATCH({pri},{years},0)),{pri}>{first}),'
                          f'{_lookup(ctx, sheet, src, pri)},"n/a")')
            ws.cell(r, 4, f'=IF(AND(ISNUMBER(B{r}),ISNUMBER(C{r})),(B{r}-C{r})*100,"n/a")').number_format = '0.0'
        else:
            ws.cell(r, 2, f"={_lookup(ctx, sheet, src, cur)}")
            ws.cell(r, 3, f'=IF(ISNUMBER(MATCH({pri},{years},0)),{_lookup(ctx, sheet, src, pri)},"n/a")')
            ws.cell(r, 4, f'=IF(AND(ISNUMBER(B{r}),ISNUMBER(C{r})),IF(C{r}<>0,B{r}/C{r}-1,"n/a"),"n/a")'
                    ).number_format = '0.0%'
        ws.cell(r, 2).number_format = ws.cell(r, 3).number_format = fmt
        r += 1

    r += 1
    _bold(ws, r, "Spread (selected year, % of average assets)")
    r += 1
    R["spread"] = r
    for label, key in SPREAD_ROWS:
        ws.cell(r, 1, label)
        ws.cell(r, 2, f"={_lookup(ctx, S_CAP, key, cur)}").number_format = '0.00%'
        r += 1

    r += 1
    _bold(ws, r, "Funding mix (selected year, ₹ Cr)")
    r += 1
    R["funding"] = r
    for label, key in FUNDING_ROWS:
        ws.cell(r, 1, label)
        ws.cell(r, 2, f"={_lookup(ctx, S_BS, key, cur)}").number_format = '#,##0'
        r += 1

    # where income goes: C = share of NII + other income, D = share of the uses (costs, tax, minority, profit; uses
    # below the threshold in H go into "Other"), F = raw share
    r += 1
    hdr = r
    _bold(ws, hdr, "Where income goes (selected year, ₹ Cr)")
    ws.cell(hdr, 3, "NII + other income")
    ws.cell(hdr, 4, "Costs, tax and profit")
    ws.cell(hdr, 6, "Raw share")
    ws.cell(hdr, 7, "Group below")
    ws.cell(hdr, 8, SLICE_GROUP_BELOW).number_format = "0%"
    th = f"$H${hdr}"
    p = R["pie"] = hdr + 1
    tot = R["pie_total"] = p + len(PIE_ROWS)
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
        ws.cell(r, 2).number_format = '#,##0'
        if side != "other":
            ws.cell(r, 6).number_format = '0.0%'
        for col in "CD":
            ws[f"{col}{r}"].number_format = slice_format(_other_slice_label() if side == "other" else label)
    ws.cell(tot, 1, "Totals")
    ws.cell(tot, 3, f"=SUM(B{p}:B{p + 1})")
    ws.cell(tot, 4, f"=SUM(B{u1}:B{u2})")
    for col in "CD":
        ws[f"{col}{tot}"].number_format = '#,##0'

    # P&L waterfall (stacked columns with an invisible base), the step formulas of build_calc
    w0 = R["wf"] = tot + 2
    for j, h in enumerate(("P&L waterfall", "Delta", "Start", "End", "Base", "Up", "Up <0", "Down", "Down <0",
                           "Total"), 1):
        ws.cell(w0, j, h).font = Font(bold=True)
    for k, (label, key, kind) in enumerate(WATERFALL_STEPS):
        r = w0 + 1 + k
        ws.cell(r, 1, label)
        if kind == "total":
            ws.cell(r, 2, f"={_lookup(ctx, S_IS, key, cur)}")
            ws.cell(r, 3, 0)
            ws.cell(r, 4, f"=B{r}")
            for col in range(5, 10):
                ws.cell(r, col, 0)
            ws.cell(r, 10, f"=B{r}")
        else:
            if kind == "-":
                ws.cell(r, 2, f"=-{_lookup(ctx, S_IS, key, cur)}")
            elif kind == "+":
                ws.cell(r, 2, f"={_lookup(ctx, S_IS, key, cur)}")
            else:  # balancing step so the bars end exactly at net profit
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
        for col in range(2, 11):
            ws.cell(r, col).number_format = '#,##0'

    # NII history (all years; labels, NII, growth, NII other years, NII selected year, fiscal year) and the ROE path
    # (labels, x = fiscal year - 2000, ROE, selected year (x, y))
    h = R["hist"] = R["wf"] + len(WATERFALL_STEPS) + 3
    _bold(ws, h - 1, "NII history (all years; the selected year is highlighted)")
    for k, label in enumerate(("Year", "NII (₹ Cr)", "Growth Y-o-Y", "NII (other years)", "NII (selected year)",
                               "Fiscal year")):
        ws.cell(h + k, 1, label)
    fc = R["roe_path"] = h + 8
    _bold(ws, fc - 1, "ROE (attributable profit / average net worth), all years")
    for k, label in enumerate(("Year", "Chart x (fiscal year - 2000)", "ROE", "Selected year (x, y)")):
        ws.cell(fc + k, 1, label)
    last = get_column_letter(1 + n_all)
    yr_row = f"$B${h + 5}:${last}${h + 5}"
    for i in range(n_all):
        col = 2 + i
        L = get_column_letter(col)
        src = ctx.col(i)
        ws.cell(h, col, ctx.labels[i])
        ws.cell(h + 1, col, f"={q(S_IS)}!{src}{ctx.r(S_IS, 'nii')}").number_format = '#,##0'
        if i > 0:  # no growth for the first year (the chart starts at the second)
            P = get_column_letter(col - 1)
            ws.cell(h + 2, col, f'=IF({P}{h + 1}>0,{L}{h + 1}/{P}{h + 1}-1,"n/a")').number_format = '0.0%'
        ws.cell(h + 3, col, f"=IF({L}{h + 5}={cur},0,{L}{h + 1})").number_format = '#,##0'
        ws.cell(h + 4, col, f"=IF({L}{h + 5}={cur},{L}{h + 1},0)").number_format = '#,##0'
        ws.cell(h + 5, col, ctx.years[i])
        ws.cell(fc, col, ctx.labels[i])
        ws.cell(fc + 1, col, ctx.years[i] - 2000).number_format = '"FY"00'
        if i > 0:  # ROE starts in the second reported year (average net worth)
            ws.cell(fc + 2, col, f"={q(S_CAP)}!{src}{ctx.r(S_CAP, 'roe')}").number_format = '0.0%'
    ws.cell(fc + 3, 2, f"={cur}-2000")
    ws.cell(fc + 3, 3, f"=INDEX($B${fc + 2}:${last}${fc + 2},MATCH({cur},{yr_row},0))").number_format = '0.0%'

    # share info (SHARE_BOX order)
    info = R["info"] = fc + 6
    _bold(ws, info - 1, "Share information (Dashboard share box)")
    rows = [("Industry", fin.industry or fin.sector, None), ("Market cap (₹ Cr)", f"={ctx.drv['mcap']}", '#,##0.00'),
            ("Price (₹)", f"={ctx.drv['price']}", '#,##0.00'),
            ("12-month target (₹)", f"={ctx.refs['target']}", '#,##0.00'),
            ("Upside to target", f"={ctx.refs['upside']}", '+0.0%;-0.0%'),
            ("Rating", f"={ctx.refs['rating']}", None), ("Model checks", f"={ctx.refs['model_checks']}", None)]
    for k, (label, value, fmt) in enumerate(rows):
        ws.cell(info + k, 1, label)
        c = ws.cell(info + k, 2, value)
        if fmt:
            c.number_format = fmt


def _top_legend(ch):
    ch.legend = Legend()
    ch.legend.position = "t"
    ch.legend.overlay = False  # reserve space, so the legend does not cover the plot
    ch.legend.txPr = _rich(750)


def _line(s, color: str, dash: str = None):
    s.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=color, w=22225, prstDash=dash))
    s.marker = Marker(symbol="circle", size=4)
    s.marker.graphicalProperties = GraphicalProperties(solidFill=color, ln=LineProperties(solidFill=color))
    s.smooth = False
    return s


def _add_dashboard_charts(ws, calc, ctx: BankCtx, R: Dict[str, int], n_perf: int, n_npa: int):
    """The eight Dashboard charts at ``CHART_ANCHORS``, in the style of ``dashboard.add_charts``."""
    pal = ctx.palette
    n_all, n_act = ctx.n_all, ctx.n_act

    # 1. NII bars (reported dark, forecast light, selected year highlighted) + growth line on its own axis; from the
    #    second year, which is the first with a growth rate
    h = R["hist"]
    ch = BarChart()
    ch.type, ch.grouping, ch.overlap, ch.gapWidth = "col", "stacked", 100, 60
    s = _row_series(calc, h + 3, 3, 1 + n_all, h, "NII (₹ Cr)")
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
    line.series.append(_line(_row_series(calc, h + 2, 3, 1 + n_all, h, "Growth Y-o-Y (right)"), LINE_DARK))
    _base_style(ch, CHART_TITLES["revenue"], ctx)
    _axes(ch, '#,##0')
    line.y_axis.axId = 200
    line.y_axis.crosses = "max"
    line.y_axis.delete = False
    line.y_axis.majorGridlines = None
    line.y_axis.number_format = '0%'
    line.y_axis.txPr = _rich(800)
    line.y_axis.graphicalProperties = GraphicalProperties(ln=LineProperties(noFill=True))
    ch += line
    _top_legend(ch)
    _place(ws, ch, "revenue")

    # 2. Funding mix (horizontal bar)
    ch = BarChart()
    ch.type, ch.grouping, ch.gapWidth = "bar", "clustered", 78
    s = _series(calc, 2, R["funding"], R["funding"] + len(FUNDING_ROWS) - 1, 1, "₹ Cr", pal.primary)
    s.dLbls = _labels('#,##0')
    ch.series.append(s)
    _base_style(ch, CHART_TITLES["expenses"], ctx)
    _axes(ch, '#,##0', hide_value_axis=True)
    ch.x_axis.scaling.orientation = "maxMin"
    _place(ws, ch, "expenses")

    # 3. Where income goes: 100% stacked; left column NII + other income, right column the uses; uses below
    #    SLICE_GROUP_BELOW are one "Other" slice; zero slices are invisible and unlabelled
    ch = BarChart()
    ch.type, ch.grouping, ch.overlap, ch.gapWidth = "col", "percentStacked", 100, 45
    p = R["pie"]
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
    _base_style(ch, CHART_TITLES["pie"], ctx)
    _axes(ch, '0%', hide_value_axis=True)
    _place(ws, ch, "pie")

    # 4. Spread (horizontal bar)
    ch = BarChart()
    ch.type, ch.grouping, ch.gapWidth = "bar", "clustered", 40
    s = _series(calc, 2, R["spread"], R["spread"] + len(SPREAD_ROWS) - 1, 1, "% of avg assets", pal.primary)
    s.dLbls = _labels('0.00%', pos="ctr", color=pal.text_on_primary)
    ch.series.append(s)
    _base_style(ch, CHART_TITLES["margins"], ctx)
    _axes(ch, '0.00%')
    ch.x_axis.scaling.orientation = "maxMin"
    ch.graphical_properties = GraphicalProperties(solidFill=CHART_BG, ln=LineProperties(solidFill="D9D9D9"))
    _place(ws, ch, "margins")

    # 5. P&L waterfall (stacked column with invisible base)
    ch = BarChart()
    ch.type, ch.grouping, ch.overlap, ch.gapWidth = "col", "stacked", 100, 50
    w1, w2 = R["wf"] + 1, R["wf"] + len(WATERFALL_STEPS)
    colours = {5: None, 6: pal.primary, 7: pal.primary, 8: RED, 9: RED, 10: pal.dark}
    names = {5: "Base", 6: "Increase", 7: "Increase", 8: "Decrease", 9: "Decrease", 10: "Total"}
    for col in (5, 6, 7, 8, 9, 10):
        s = _series(calc, col, w1, w2, 1, names[col], colours[col] or "FFFFFF")
        if colours[col] is None:
            s.graphicalProperties = GraphicalProperties(noFill=True, ln=LineProperties(noFill=True))
        ch.series.append(s)
    _base_style(ch, CHART_TITLES["waterfall"], ctx)
    _axes(ch, '#,##0')
    _place(ws, ch, "waterfall")

    # 6. Quarterly Gross & Net NPA % (latest quarters) when reported, else NII & attributable profit over the
    #    performance table years
    if n_npa >= 2:
        ch = LineChart()
        c_q = 1 + n_npa
        ch.series.append(_line(_row_series(calc, R["gross_npa"], 2, c_q, R["npa_head"], "Gross NPA %"), RED))
        ch.series.append(_line(_row_series(calc, R["net_npa"], 2, c_q, R["npa_head"], "Net NPA %"), pal.dark, "dash"))
        _base_style(ch, CHART_TITLES["trade"], ctx)
        _axes(ch, F_NPA)
    else:
        ch = BarChart()
        ch.type, ch.grouping, ch.gapWidth = "col", "clustered", 60
        c_last = 1 + n_perf
        for row_k, title, color in (("perf_nii", "NII (₹ Cr)", pal.dark),
                                    ("perf_profit", "Attributable profit (₹ Cr)", pal.primary)):
            s = _row_series(calc, R[row_k], 2, c_last, R["perf_head"], title)
            s.graphicalProperties = GraphicalProperties(solidFill=color, ln=LineProperties(noFill=True))
            ch.series.append(s)
        _base_style(ch, CHART_TITLES["trade_fallback"], ctx)
        _axes(ch, '#,##0')
    _top_legend(ch)
    _place(ws, ch, "trade")

    # 7. Valuation legs vs price (horizontal bar, value axis deleted): price, target, RI, P/B, P/E (today)
    ch = BarChart()
    ch.type, ch.grouping, ch.gapWidth = "bar", "clustered", 30
    s = _series(calc, 3, R["kpi_price"], R["kpi_pe"], 1, "₹ / share", pal.dark)
    s.dLbls = _labels('#,##0', pos="inEnd", color=pal.text_on_dark)
    ch.series.append(s)
    _base_style(ch, CHART_TITLES["liquidity"], ctx)
    _axes(ch, '#,##0', hide_value_axis=True)
    ch.x_axis.scaling.orientation = "maxMin"
    _place(ws, ch, "liquidity")

    # 8. ROE: reported (from the second year, the first with an average net worth) and forecast as scatter lines with
    #    a break between them, the selected year as a marker
    fc = R["roe_path"]
    ch = ScatterChart()
    ch.scatterStyle = "lineMarker"
    for c1, c2, title, colr, dash in ((3, 1 + n_act, "Reported", pal.dark, None),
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
    _base_style(ch, CHART_TITLES["fcf"], ctx)
    _top_legend(ch)
    _axes(ch, '0.0%')
    ch.x_axis.number_format = '"FY"00'
    ch.x_axis.scaling.min = ctx.years[0] - 2000
    ch.x_axis.scaling.max = ctx.years[-1] - 2000
    ch.x_axis.majorUnit = 1
    ch.x_axis.majorGridlines = None
    ch.x_axis.tickLblPos = "low"
    _place(ws, ch, "fcf")
