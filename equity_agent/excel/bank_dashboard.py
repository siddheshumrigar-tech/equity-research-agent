"""Lender Executive Dashboard sheet: live KPI strip, historical + 5-year forecast performance table, quarterly asset
quality block and four live-linked openpyxl charts.

Every metric cell is a live Excel formula referencing Drivers, Income Statement, Balance Sheet, Capital & Returns,
Quarterly, Cost of Equity, Residual Income, Valuation Summary and Checks (zero hardcoded model floats).
"""
from __future__ import annotations

from typing import Dict, List

from openpyxl.chart import BarChart, LineChart, Reference, Series
from openpyxl.chart.data_source import AxDataSource, StrRef
from openpyxl.chart.legend import Legend
from openpyxl.chart.marker import Marker
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.drawing.line import LineProperties
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, TwoCellAnchor
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter

from ..dashboard import CHART_BG, GREEN, LINE_DARK, RATING_COLOURS, RED, _chart_title, _rich
from .bank_base import S_CAP, BankCtx
from .bank_statements import F_NPA, F_PCT2
from .bank_valuation import F_RET
from .base import (F_EPS, F_NUM, F_PCT, F_RS, F_X, GREY, LABEL_MAX, S_BS, S_DASH, S_IS, S_Q, S_VAL, _fill, _head_row,
                   _label, _put, _section, _title, q)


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


def _style_chart(ch, title: str, pal, value_fmt: str):
    ch.title = _chart_title(title, pal.dark)
    ch.graphical_properties = GraphicalProperties(solidFill=CHART_BG, ln=LineProperties(solidFill="D9D9D9"))
    ch.plot_area.graphicalProperties = GraphicalProperties(noFill=True)
    ch.roundedCorners = False
    ch.x_axis.delete = False
    ch.y_axis.delete = False
    ch.y_axis.majorGridlines = None
    ch.y_axis.number_format = value_fmt
    ch.x_axis.txPr = _rich(800)
    ch.y_axis.txPr = _rich(800)
    ch.x_axis.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill="BFBFBF"))
    ch.y_axis.graphicalProperties = GraphicalProperties(ln=LineProperties(noFill=True))


def _line_series(ws, row: int, c1: int, c2: int, cat_row: int, title: str, color: str, dash: str = None) -> Series:
    vals = Reference(ws, min_col=c1, max_col=c2, min_row=row, max_row=row)
    s = Series(vals, title=title)
    s.cat = AxDataSource(
        strRef=StrRef(f=f"{q(ws.title)}!${get_column_letter(c1)}${cat_row}:${get_column_letter(c2)}${cat_row}")
    )
    s.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=color, w=25400, prstDash=dash))
    s.marker = Marker(symbol="circle", size=5)
    s.marker.graphicalProperties = GraphicalProperties(solidFill=color, ln=LineProperties(solidFill=color))
    s.smooth = False
    return s


def _anchor(ws, ch, c1: int, r1: int, c2: int, r2: int):
    ch.anchor = TwoCellAnchor(
        editAs="twoCell",
        _from=AnchorMarker(col=c1, colOff=0, row=r1, rowOff=0),
        to=AnchorMarker(col=c2, colOff=0, row=r2, rowOff=0),
    )
    ws.add_chart(ch)


def write_bank_dashboard(wb, ctx: BankCtx):
    """Write the lender ``Dashboard`` sheet with 100% live formulas and four charts."""
    ws = wb.create_sheet(S_DASH)
    pal, fin, v, D = ctx.palette, ctx.fin, ctx.val, ctx.drv
    V = ctx.rows[S_VAL]
    Q = ctx.rows[S_Q]
    _title(
        ws,
        f"{fin.name} - Executive Dashboard",
        f"Live summary of valuation, returns, spread, asset quality and {ctx.n_fc}-year forecast "
        "(₹ Cr unless stated; per-share values in ₹; switch active scenario in Drivers!C4).",
        pal,
    )
    ws["A3"] = "₹ Cr unless stated; per-share values in ₹; ratios on average assets or average net worth"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 90
    ws.sheet_properties.tabColor = pal.primary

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

    ctx.rows[S_DASH] = R
    _add_dashboard_charts(ws, ctx, R, n_perf, len(q_show), r + 1)


def _set_top_legend(ch):
    leg = Legend()
    leg.position = "t"
    leg.overlay = False
    leg.txPr = _rich(750)
    ch.legend = leg


def _add_dashboard_charts(ws, ctx: BankCtx, R: Dict[str, int], n_perf: int, n_npa: int, r_bottom: int):
    pal = ctx.palette
    c_last = 1 + n_perf

    # Chart 1 (top-right, next to KPI strip): Valuation legs vs Price & Target (₹/share)
    ch1 = BarChart()
    ch1.type, ch1.grouping, ch1.gapWidth = "bar", "clustered", 55
    vals = Reference(ws, min_col=3, max_col=3, min_row=R["kpi_price"], max_row=R["kpi_pe"])
    s1 = Series(vals, title="₹ / share")
    s1.cat = AxDataSource(strRef=StrRef(f=f"{q(ws.title)}!$A${R['kpi_price']}:$A${R['kpi_pe']}"))
    s1.graphicalProperties = GraphicalProperties(solidFill=pal.primary, ln=LineProperties(solidFill=pal.primary))
    ch1.series.append(s1)
    _style_chart(ch1, "Price, 12m Target & Valuation Legs (₹/sh)", pal, F_RS)
    ch1.legend = None
    ch1.x_axis.scaling.orientation = "maxMin"
    _anchor(ws, ch1, 4, 3, max(11, c_last), R["kpi_checks"])

    # Chart 2 (bottom-left): Spread vs Cost + Provisions (% of average assets)
    ch2 = LineChart()
    ch2.series.append(_line_series(ws, R["perf_nii_aa"], 2, c_last, R["perf_head"], "NII / avg assets", pal.dark))
    ch2.series.append(
        _line_series(ws, R["perf_cost_aa"], 2, c_last, R["perf_head"], "Cost + provisions / avg assets", RED, "dash")
    )
    _style_chart(ch2, "Spread vs Cost + Provisions (% Avg Assets)", pal, F_PCT2)
    _set_top_legend(ch2)
    _anchor(ws, ch2, 0, r_bottom, 1, r_bottom + 14)

    # Chart 3 (bottom-centre): Return Trajectory (ROE & ROA)
    ch3 = LineChart()
    ch3.series.append(_line_series(ws, R["perf_roe"], 2, c_last, R["perf_head"], "ROE", pal.primary))
    ch3.series.append(_line_series(ws, R["perf_roa"], 2, c_last, R["perf_head"], "ROA", LINE_DARK, "dash"))
    _style_chart(ch3, "Return Trajectory: ROE & ROA", pal, F_PCT)
    _set_top_legend(ch3)
    _anchor(ws, ch3, 1, r_bottom, 6, r_bottom + 14)

    # Chart 4 (bottom-right): Quarterly Gross & Net NPA % when reported, else NII & Attributable Profit (₹ Cr)
    if n_npa >= 2:
        ch4 = LineChart()
        c_q = 1 + n_npa
        ch4.series.append(_line_series(ws, R["gross_npa"], 2, c_q, R["npa_head"], "Gross NPA %", RED))
        ch4.series.append(_line_series(ws, R["net_npa"], 2, c_q, R["npa_head"], "Net NPA %", pal.dark, "dash"))
        _style_chart(ch4, "Quarterly Gross & Net NPA (%)", pal, F_NPA)
        _set_top_legend(ch4)
    else:
        ch4 = BarChart()
        ch4.type, ch4.grouping, ch4.gapWidth = "col", "clustered", 60
        for row_k, title, color in (("perf_nii", "NII (₹ Cr)", pal.dark),
                                    ("perf_profit", "Attributable profit (₹ Cr)", pal.primary)):
            vals4 = Reference(ws, min_col=2, max_col=c_last, min_row=R[row_k], max_row=R[row_k])
            s4 = Series(vals4, title=title)
            s4.cat = AxDataSource(
                strRef=StrRef(f=f"{q(ws.title)}!$B${R['perf_head']}:${get_column_letter(c_last)}${R['perf_head']}")
            )
            s4.graphicalProperties = GraphicalProperties(solidFill=color, ln=LineProperties(noFill=True))
            ch4.series.append(s4)
        _style_chart(ch4, "NII & Attributable Profit (₹ Cr)", pal, F_NUM)
        _set_top_legend(ch4)
    _anchor(ws, ch4, 6, r_bottom, max(11, c_last), r_bottom + 14)
