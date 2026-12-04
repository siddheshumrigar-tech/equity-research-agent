"""Valuation Summary sheet: methods -> target -> rating, linked SOTP and the target sensitivity grid."""
from __future__ import annotations

from typing import Dict

from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from ..valuation import EPS_STEPS, G_STEPS, PE_STEPS, WACC_STEPS

from .base import (BLUE, F_EPS, F_NUM, F_PCT, F_RS, F_X1, GREY, OVERRIDE_FILL, S_DCF, S_IS, S_RB, S_VAL, Ctx, _fill,
                   _head_row, _put, _section, _title, mark_input, q)
from .dcf import DCF_ROWS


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
    from ..valuation import _MONTH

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
    ev_eq = f'C{R["peer_active"]}*C{R["ntm_ebitda"]}+C{R["bridge"]}'  # a non-positive value is not a usable leg
    _put(ws, R["ev_value"], 3, f'=IF(ISNUMBER(C{R["peer_active"]}),IF(AND(C{R["ntm_ebitda"]}>0,{ev_eq}>0),'
                               f'({ev_eq})/{shares},"n/a"),"n/a")', F_RS, bold=True)
    ws.cell(R["peer_mult"], 9, v.ev_source).font = Font(size=9, color=GREY)

    r += 1
    _section(ws, r, "3. Target price", pal, 8)
    r += 1
    _head_row(ws, r, ["Method", "Value (₹)", "Weight (input)", "Weight used", "Contribution"], pal)
    r += 1
    dcf12 = f"{q(S_DCF)}!$C${dcf['dcf_12m']}"
    methods = [("dcf", "DCF, rolled forward 12 months",
                f'=IF({dcf12}>0,{dcf12},"n/a")', D["w_dcf"]),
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
    ws.cell(r, 9, "A method whose value is not positive (negative DCF equity value, negative NTM EPS or EBITDA, "
                  "EBITDA at the peer multiple below net debt) shows n/a and is left out; its weight goes to the "
                  "others").font = Font(size=9, color=GREY)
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
        ("target_guard", "Target guard: 1 = the target is not positive (no usable method): the company cannot be "
                         "valued by these methods, no rating", None, '0'),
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
    _put(ws, R["target_guard"], 3, f"=IF(AND(ISNUMBER(C{R['target']}),C{R['target']}>0),0,1)", '0')
    _put(ws, R["rating"], 3, f'=IF(C{R["target_guard"]}=1,"NOT RATED",'
                             + _rating_formula(f"C{R['etr']}", ctx.cfg, ctx.drv)[1:] + ")", None, bold=True)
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
    from ..valuation import ELIM_SEGMENT

    v, ai, n = ctx.val, ctx.analyst, ctx.n_act
    rb = ctx.drivers.revenue_build
    f1, f2 = ctx.col(n), ctx.col(n + 1)
    rbq = q(S_RB)
    ntm_rb = lambda row: f"({w_}*{rbq}!{f1}{row}+(1-{w_})*{rbq}!{f2}{row})"
    R["sotp_scale"] = r
    ws.cell(r, 1, "Scenario scale: NTM EBITDA, active scenario / base-case Revenue Build")
    _put(ws, r, 2, f"=C{R['ntm_ebitda']}/{ntm_rb(ctx.r(S_RB, 'cons_ebitda'))}", '0.0000')
    r += 1
    # scenario multiples: base = sourced; bull / bear = base x (1 + stress) unless the segment has a sourced one
    from ..valuation import sotp_stress

    R["sotp_stress"] = r
    ws.cell(r, 1, "Bull / bear change in every segment multiple (config scenarios.sotp_multiple_stress)")
    mark_input(_put(ws, r, 3, sotp_stress(ctx.cfg, "bull"), '+0%;-0%;0%'))
    mark_input(_put(ws, r, 4, sotp_stress(ctx.cfg, "bear"), '+0%;-0%;0%'))
    r += 1
    _head_row(ws, r, ["Scenario multiples (x)", "Base", "Bull", "Bear", "Used (Drivers!C4)"], pal=ctx.palette)
    r += 1
    mult_row = {}
    raw = {e["build_segment"]: e for e in (ai.sotp if ai else [])}
    for s in v.sotp:
        if s["segment"] == ELIM_SEGMENT:
            continue
        mult_row[s["build_segment"]] = r
        ws.cell(r, 1, f"Multiple: {s['segment']}")
        mark_input(_put(ws, r, 2, float(s["multiple_base"]), F_X1), sourced=True)
        for col, key in ((3, "multiple_bull"), (4, "multiple_bear")):
            if raw.get(s["build_segment"], {}).get(key) is not None:  # sourced scenario multiple
                mark_input(_put(ws, r, col, float(s[key]), F_X1), sourced=True)
            else:
                _put(ws, r, col, f"=B{r}*(1+${get_column_letter(col)}${R['sotp_stress']})", F_X1)
        _put(ws, r, 5, f"=CHOOSE(Drivers!$C$4,B{r},C{r},D{r})", F_X1, bold=True)
        r += 1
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
            _put(ws, r, 3, f"=$E${mult_row[s['build_segment']]}", F_X1)  # the active scenario's multiple
            mark_input(_put(ws, r, 5, float(s["stake"]), '0%'), sourced=True)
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
    if v.target_grid_sotp:
        return _write_sotp_sensitivity(ws, ctx, R, r)
    _section(ws, r, "6. Target price sensitivity (₹, live)", pal, 8)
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


def _write_sotp_sensitivity(ws, ctx: Ctx, R: Dict[str, int], r: int):
    """The sum of the parts is the target: one live grid of the SOTP value per share at every segment multiple
    (static SOTP: segment value) x (1 + step) and NTM segment EBITDA x (1 + step). The WACC x g and P/E grids are
    left out, because every cell of them would be the SOTP."""
    from ..valuation import SOTP_EBITDA_STEPS, SOTP_MULT_STEPS

    pal, v, D = ctx.palette, ctx.val, ctx.drv
    _section(ws, r, "6. Target price sensitivity (₹, live): sum of the parts", pal, 8)
    r += 1
    R["tg_head"] = R["ts_head"] = r
    if v.sotp_linked:  # attributable EV + net cash - adjustment
        ev, rest = f"$G${R['sotp_ev']}", f"$G${R['sotp_cash']}-$G${R['sotp_adj']}"
        what = "every segment multiple (rows) \\ NTM EBITDA (columns)"
        note = ("Attributable segment EV x (1 + multiple step) x (1 + EBITDA step) + net cash - adjustment, per "
                "share; replaces the WACC x g and P/E grids, which a sum of the parts does not use")
    else:
        ev, rest = f"$D${R['sotp_ev']}", f"$C${R['bridge']}-$D${R['sotp_adj']}"
        what = "segment value: multiple (rows) \\ metric (columns)"
        note = ("Total segment EV x (1 + step) x (1 + step) + cash + investments - borrowings - minority - "
                "adjustment, per share; replaces the WACC x g and P/E grids, which a sum of the parts does not use")
    ws.cell(r, 1, f"Target: {what}").font = Font(bold=True)
    hs, sc = r + 1 + len(SOTP_MULT_STEPS), 2 + len(SOTP_EBITDA_STEPS)
    ws.cell(hs, 1, "NTM EBITDA / metric step (input)").font = Font(size=9, color=GREY)
    ws.cell(r, sc, "Multiple step (input)").font = Font(size=9, color=GREY)
    for j, s in enumerate(SOTP_EBITDA_STEPS):
        mark_input(_put(ws, hs, 2 + j, s, '+0%;-0%;0%'))
        cell = ws.cell(r, 2 + j, f"={get_column_letter(2 + j)}${hs}")
        cell.number_format = '+0%;-0%;0%'
        cell.font = Font(bold=True, color=pal.text_on_dark)
        cell.fill = _fill(pal.dark)
    for i, s in enumerate(SOTP_MULT_STEPS):
        rr = r + 1 + i
        mark_input(_put(ws, rr, sc, s, '+0%;-0%;0%'))
        _put(ws, rr, 1, f"=${get_column_letter(sc)}{rr}", '+0%;-0%;0%', bold=True)
        for j in range(len(SOTP_EBITDA_STEPS)):
            f = f"=({ev}*(1+$A{rr})*(1+{get_column_letter(2 + j)}${r})+{rest})/{D['shares']}"
            _put(ws, rr, 2 + j, f, '#,##0', bold=i == 2 and j == 2)
    ws.cell(r, 9, note).font = Font(size=9, color=GREY)
    R["tp_head"] = hs + 1
    R["sens_end"] = hs + 1
