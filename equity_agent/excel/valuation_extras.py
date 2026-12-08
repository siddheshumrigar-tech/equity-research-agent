"""Valuation Summary sections 7 and 8: football field and implied multiples (written after the Scenarios sheet)."""
from __future__ import annotations

from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from ..valuation import G_STEPS, WACC_STEPS

from .base import (BLUE, F_EPS, F_NUM, F_PCT, F_RS, F_X1, GREY, S_BS, S_CF, S_DCF, S_SCEN, S_VAL, Ctx, _head_row, _put,
                   _section, q)
from .dcf import DCF_ROWS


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
                     "Scenarios sheet (live bear / base / bull)"))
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
    from ..ratios import IMPLIED_LABELS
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
