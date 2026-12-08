"""Lender valuation sheets: Peers and the Valuation Summary (price to book, P/E, target, peer cross-check, sum of
the parts); ``docs/upgrade/bank-model.md`` sections 6.2 to 6.4 and 7. Cost of Equity and Residual Income are in
``bank_residual``, Scenarios in ``bank_scenarios``."""
from __future__ import annotations

from typing import Dict, Optional

from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from ..bank.peers import PB_RANGE
from ..valuation import _MONTH

from .base import (F_EPS, F_NUM, F_PCT, F_RS, F_X, F_X1, GREY, S_BS, S_IS, S_PEERS, S_SCEN, S_VAL, _fill, _head_row,
                   _label, _put, _section, _title, mark_input, q)
from .bank_base import COE_ROWS, S_COE, S_RI, SCEN_ROWS, BankCtx
from .valuation_summary import _rating_formula

F_PCT2 = '0.00%'
F_RET = '+0.0%;-0.0%;0.0%'


# ----------------------------------------------------------------------------------------------------------- #
# Peers
# ----------------------------------------------------------------------------------------------------------- #

PEER_COLS = [("symbol", "Symbol", None), ("name", "Name", None), ("price", "Price (₹)", F_EPS),
             ("market_cap", "Market cap (₹ Cr)", F_NUM), ("book_value", "Book value / share (₹)", F_EPS),
             ("pb", "P/B (x)", F_X), ("roe", "ROE", F_PCT), ("pe", "P/E (x)", F_X1), ("roe_year", "ROE year", None)]


def write_bank_peers(wb, ctx: BankCtx):
    """Peer price to book and ROE (a cross-check of the P/B leg, never a leg). Medians are formulas over the peers
    with 0 < P/B < the upper limit and a positive ROE."""
    ws = wb.create_sheet(S_PEERS)
    ps, pal = ctx.peers, ctx.palette
    src = ps.source if ps is not None else "No peer data (offline run without a cached peer snapshot)"
    _title(ws, f"{ctx.fin.name} - Peer Comparison (price to book and ROE)",
           f"{src}. P/B = price / Screener book value per share; ROE = last fiscal year's net profit / average net "
           "worth. Market cap in ₹ Cr. Blue cells are Screener values. A cross-check only: peers are not a "
           "valuation leg.", pal)
    heads = [h for _, h, _ in PEER_COLS] + ["P/B used", "ROE used"]
    _head_row(ws, 4, heads, pal)
    ws.column_dimensions["A"].width = 16
    ws.column_dimensions["B"].width = 34
    for j in range(3, len(heads) + 1):
        ws.column_dimensions[get_column_letter(j)].width = 13
    ws.freeze_panes = "A5"
    ws.sheet_view.showGridLines = False
    if ps is None or not ps.peers:
        ws.cell(5, 1, "No peer snapshot: the peer cross-check is left out.").font = Font(color=GREY)
        return
    r0 = 5
    last = r0 + len(ps.peers) - 1
    rm = last + 2
    R = {"lo": rm + 4, "hi": rm + 5, "count": rm, "pb": rm + 1, "roe": rm + 2}
    lo, hi = f"$C${R['lo']}", f"$C${R['hi']}"
    for i, p in enumerate(ps.peers):
        r = r0 + i
        for j, (key, _, fmt) in enumerate(PEER_COLS, 1):
            v = getattr(p, key)
            if v is not None and v != "":
                _put(ws, r, j, v, fmt)
        ok = f"AND(ISNUMBER(F{r}),ISNUMBER(G{r}),F{r}>{lo},F{r}<{hi},G{r}>0)"
        _put(ws, r, 10, f'=IF({ok},F{r},"")', F_X)
        _put(ws, r, 11, f'=IF({ok},G{r},"")', F_PCT)
    used_pb, used_roe = f"J{r0}:J{last}", f"K{r0}:K{last}"
    ws.cell(R["count"], 1, "Peers used (P/B inside the range, ROE > 0)").font = Font(bold=True)
    _put(ws, R["count"], 3, f"=COUNT({used_pb})", '0')
    ws.cell(R["pb"], 1, "Peer median P/B (x), at least two peers").font = Font(bold=True)
    _put(ws, R["pb"], 3, f'=IF(COUNT({used_pb})>=2,MEDIAN({used_pb}),"n/a")', F_X, bold=True)
    ws.cell(R["roe"], 1, "Peer median ROE, the same peers").font = Font(bold=True)
    _put(ws, R["roe"], 3, f'=IF(COUNT({used_roe})>=2,MEDIAN({used_roe}),"n/a")', F_PCT, bold=True)
    ws.cell(R["lo"], 1, "P/B used above (x)")
    mark_input(_put(ws, R["lo"], 3, float(PB_RANGE[0]), F_X1))
    ws.cell(R["hi"], 1, "P/B used below (x)")
    mark_input(_put(ws, R["hi"], 3, float(PB_RANGE[1]), F_X1))
    ctx.rows[S_PEERS] = R
    for key in ("count", "pb", "roe"):
        ctx.refs[f"peer_{key}"] = f"{S_PEERS}!$C${R[key]}"


# ----------------------------------------------------------------------------------------------------------- #
# Valuation Summary
# ----------------------------------------------------------------------------------------------------------- #


def _band(ws, ctx: BankCtx, R: Dict[str, int], r: int, pfx: str, name: str, hist: Dict[str, float], denom_label: str,
          denom, cur_label: str, cur_value, reversion: float, outlier: float, cfg_key: str,
          factor: Optional[str], factor_ok: bool, fmt: str, source: str) -> int:
    """One multiple band (P/B or P/E) as the engine's ``valuation.pe_band``: the fiscal-year-end multiples of the
    last years on that year's share count, outliers above a multiple of the median dropped, base = current + share
    x (median - current), bear / bull from one standard deviation. ``denom(k)`` is the cell holding the year's net
    worth or earnings; ``factor`` (a cell reference) scales the band to the bank alone in a sum of the parts.
    Rows go to ``R`` as ``<pfx>_...``; ``<pfx>_base_used`` / ``_bear_used`` / ``_bull_used`` are what the Drivers
    scenario inputs link to. Returns the next free row."""
    fin, D, pal = ctx.fin, ctx.drv, ctx.palette
    md = ctx.md
    prices = (md.month_end_prices_unadj or md.month_end_prices) if md is not None else {}
    idx = {f"FY{y % 100:02d}": k for k, y in enumerate(fin.years)}
    years = list(hist)
    _head_row(ws, r, ["", *years], pal)
    rows = {"price": "Month-end price at fiscal year end (₹)", "den": denom_label,
            "attrib": "Attributable profit (₹ Cr)", "eps": "Reported EPS (₹)",
            "shares": "Share count (Cr) = attributable profit / EPS if within the Drivers band of today's, else today's",
            "mult": f"{name} (x)", "kept": f"{name} kept (x) (years above the outlier multiple x median excluded)"}
    for j, key in enumerate(rows):
        R[f"{pfx}_{key}"] = r + 1 + j
        _label(ws, r + 1 + j, 1, rows[key])
    r = R[f"{pfx}_kept"] + 1
    for key in ("out_mult", "med_all", "median", "mean", "sd", "cur_den", "current", "rev", "base", "bear", "bull"):
        R[f"{pfx}_{key}"] = r
        r += 1
    P = lambda key: R[f"{pfx}_{key}"]
    last_col = get_column_letter(max(2, len(years) + 1))
    rng, krng = f"B{P('mult')}:{last_col}{P('mult')}", f"B{P('kept')}:{last_col}{P('kept')}"
    for j, lab in enumerate(years, 2):
        k = idx[lab]
        mon = _MONTH.get(fin.period_labels[k][:3])
        cl = get_column_letter(j)
        _put(ws, P("price"), j, prices.get(f"{fin.years[k]}-{mon:02d}"), F_EPS)
        _put(ws, P("den"), j, f"={denom(k)}", F_NUM)
        _put(ws, P("attrib"), j, f"={ctx.cell(S_IS, 'profit_attributable', k)}", F_NUM)
        has_eps = k < len(fin.eps) and fin.eps[k] is not None
        if has_eps:
            _put(ws, P("eps"), j, f"={ctx.cell(S_IS, 'eps', k)}", F_EPS)
            ratio = f"({cl}{P('attrib')}/{cl}{P('eps')})/{D['shares']}"
            sh = (f"=IF(AND({cl}{P('eps')}>0,{cl}{P('attrib')}>0),IF(AND({ratio}>{D['share_lo']},{ratio}<{D['share_hi']}),"
                  f"{cl}{P('attrib')}/{cl}{P('eps')},{D['shares']}),{D['shares']})")
        else:
            sh = f"={D['shares']}"
        _put(ws, P("shares"), j, sh, '#,##0.00')
        _put(ws, P("mult"), j, f"={cl}{P('price')}/({cl}{P('den')}/{cl}{P('shares')})", fmt, bold=True)
        _put(ws, P("kept"), j, f'=IF(COUNT({rng})<2,{cl}{P("mult")},IF({cl}{P("mult")}<=$C${P("out_mult")}'
                               f'*$C${P("med_all")},{cl}{P("mult")},"excluded"))', fmt)
    c = lambda key: f"C{P(key)}"
    num = lambda key: f"ISNUMBER({c(key)})"
    items = [
        ("out_mult", f"Outlier multiple of the median (config {cfg_key})", float(outlier), '0.0', True),
        ("med_all", f"Median {name}, all years (x)", f'=IF(COUNT({rng})>=1,MEDIAN({rng}),"n/a")', fmt, False),
        ("median", f"Median {name} of the kept years (x)", f'=IF(COUNT({krng})>=2,MEDIAN({krng}),"n/a")', fmt, False),
        ("mean", f"Mean {name} of the kept years (x)", f'=IF(COUNT({krng})>=2,AVERAGE({krng}),"n/a")', fmt, False),
        ("sd", "Standard deviation of the kept years (x)", f'=IF(COUNT({krng})>=2,STDEV({krng}),"n/a")', fmt, False),
        ("cur_den", cur_label, cur_value, F_NUM, False),
        ("current", f"Current {name} (x) = market cap / the figure above",
         f'=IF({c("cur_den")}>0,{D["mcap"]}/{c("cur_den")},"n/a")', fmt, False),
        ("rev", "Share of the gap to the median closed (config)", float(reversion), '0%', True),
        ("base", f"Base {name} (x) = current + share x (median - current)",
         f'=IF(AND({num("current")},{num("median")}),{c("current")}+{c("rev")}*({c("median")}-{c("current")}),'
         f'IF({num("current")},{c("current")},{c("median")}))', fmt, False),
        ("bear", f"Bear {name} (x) = MIN(current, base - 1 SD)",
         f'=IF({num("base")},MIN(IF({num("current")},{c("current")},{c("base")}),{c("base")}-IF({num("sd")},{c("sd")},0)),'
         f'"n/a")', fmt, False),
        ("bull", f"Bull {name} (x) = MAX(current, base + 1 SD)",
         f'=IF({num("base")},MAX(IF({num("current")},{c("current")},{c("base")}),{c("base")}+IF({num("sd")},{c("sd")},0)),'
         f'"n/a")', fmt, False),
    ]
    for key, label, f, f_, is_input in items:
        _label(ws, P(key), 1, label)
        cell = _put(ws, P(key), 3, f, f_, bold=key == "base")
        if is_input:
            mark_input(cell)
    ws.cell(P("base"), 9, source).font = Font(size=9, color=GREY)
    if factor is None:
        for key in ("base", "bear", "bull"):
            R[f"{pfx}_{key}_used"] = P(key)
        return r
    R[f"{pfx}_factor"] = r
    _label(ws, r, 1, f"Sum of the parts: factor on the {name} band (the bank alone; section 0)")
    _put(ws, r, 3, f"={factor}" if factor_ok else "n/a", '0.0000')
    r += 1
    for key in ("base", "bear", "bull"):
        R[f"{pfx}_{key}_used"] = r
        _label(ws, r, 1, f"{key.title()} {name} of the bank alone (x) = band x factor")
        _put(ws, r, 3, (f'=IF({num(key)},{c(key)}*C{R[f"{pfx}_factor"]},"n/a")' if factor_ok else "n/a"), fmt,
             bold=key == "base")
        r += 1
    return r


def _group_block(ws, ctx: BankCtx, R: Dict[str, int], r: int) -> int:
    """Sum of the parts of a bank group (sourced inputs, orange): the subsidiaries at stake x value x (1 - holding
    company discount), what is removed from the standalone bank, and the two multiple factors."""
    g, pal, D, n = ctx.group, ctx.palette, ctx.drv, ctx.n_act
    detail = ctx.val.group or {}
    _section(ws, r, "0. Sum of the parts (sourced analyst input): the bank on standalone figures + its subsidiaries",
             pal, 8)
    r += 1
    _head_row(ws, r, ["Subsidiary", "Stake", "Value of 100% (₹ Cr)", "Attributable (₹ Cr)", "Method", "", "", "",
                      "Source"], pal)
    r += 1
    s0 = r
    for row in g.rows:
        ws.cell(r, 1, row["name"] + (" (listed)" if row["listed"] else " (unlisted)"))
        mark_input(_put(ws, r, 2, row["stake"], F_PCT), sourced=True)
        mark_input(_put(ws, r, 3, row["value_cr"], F_NUM), sourced=True)
        _put(ws, r, 4, f"=B{r}*C{r}", F_NUM)
        ws.cell(r, 5, row.get("method", "")).font = Font(size=9, color=GREY)
        ws.cell(r, 9, row.get("source_text", "")).font = Font(size=9, color=GREY)
        r += 1
    last = n - 1
    bs = lambda key, i: ctx.cell(S_BS, key, i)
    ok = detail.get("pb_multiple_factor") is not None
    roll = f"{q(S_COE)}!$C${COE_ROWS['roll']}"
    rows = [
        ("grp_gross", "Subsidiaries, attributable value (₹ Cr)", f"=SUM(D{s0}:D{r - 1})", F_NUM, None),
        ("grp_disc", "Holding-company discount", g.discount, F_PCT, g.sources.get("holding_company_discount", "")),
        ("grp_value", "Subsidiaries after the discount (₹ Cr)", "=C{grp_gross}*(1-C{grp_disc})", F_NUM, None),
        ("grp_ps_today", "Subsidiaries per share today (₹)", f"=C{{grp_value}}/{D['shares']}", F_RS, None),
        ("grp_ps", "Subsidiaries per share in 12 months (₹) = today x roll-forward (1 + Ke base - dividend yield; "
                   "Cost of Equity sheet) -> added to the target", f"=C{{grp_ps_today}}*{roll}", F_RS, None),
        ("grp_cost", "Investment in subsidiaries at cost (₹ Cr): removed from net worth in every year", g.cost_cr,
         F_NUM, g.sources.get("investment_in_subsidiaries_cost_cr", "")),
        ("grp_div", f"Dividends from subsidiaries in {ctx.fin.year_labels[-1].rstrip('A')} (₹ Cr, pre-tax)",
         g.dividends_cr, F_NUM, g.sources.get("subsidiary_dividends_cr", "")),
        ("grp_ratio", "Dividends / average total assets (held; removed from profit after tax in every year)",
         f"=C{{grp_div}}/{bs('avg_assets', last)}", '0.0000%', None),
        ("grp_sigma", "Subsidiaries' share of today's market value", f"=C{{grp_value}}/{D['mcap']}", F_PCT, None),
        # the two factors are written once the bands exist: they use the current P/B and P/E denominators
        ("grp_pb_factor", "Factor on the P/B band = (1 - share) x current net worth / (current net worth - cost) "
                          "(the current P/B's net worth, section 1)", "n/a", '0.0000', None),
        ("grp_pe_factor", "Factor on the P/E band = (1 - share) x current earnings / (current earnings - dividends "
                          f"after tax at the {ctx.forecast.year_labels[0]} tax rate) (the current P/E's earnings, "
                          "section 2)", "n/a", '0.0000', None),
    ]
    for key, _label_, _f, _fmt, _src in rows:
        R[key] = r
        r += 1
    for key, label, f, fmt, src in rows:
        _label(ws, R[key], 1, label)
        sourced = not isinstance(f, str)
        if isinstance(f, str) and f.startswith("="):
            f = f.format(**{k: R[k] for k in R if k.startswith("grp_")})
        cell = _put(ws, R[key], 3, f, fmt, bold=key == "grp_ps")
        if sourced:
            mark_input(cell, sourced=True)
        if src:
            ws.cell(R[key], 9, src).font = Font(size=9, color=GREY)
    return r + 1


def write_bank_valuation_summary(wb, ctx: BankCtx):
    ws = wb.create_sheet(S_VAL)
    pal, fin, v, n, D = ctx.palette, ctx.fin, ctx.val, ctx.n_act, ctx.drv
    cfg = ctx.cfg
    _title(ws, f"{fin.name} - Valuation Summary (12-month target)",
           "Target = weighted blend of residual income (rolled forward 12 months), price to book and P/E vs own "
           "5-year history, on next-twelve-months figures; weights renormalise over the methods that have a value. "
           "With a sourced sum of the parts the legs value the bank alone and the subsidiaries are added.", pal)
    ws["A3"] = "₹ per share unless stated; amounts in ₹ Cr"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws.column_dimensions["A"].width = 60
    for col in "BCDEFGH":
        ws.column_dimensions[col].width = 13
    ws.column_dimensions["I"].width = 70
    R: Dict[str, int] = {}
    r = 4
    grouped = ctx.group is not None
    ok = grouped and (v.group or {}).get("pb_multiple_factor") is not None
    if grouped:
        r = _group_block(ws, ctx, R, r)
    ri = ctx.rows[S_RI]
    ri_cell = lambda key, col: f"{q(S_RI)}!${col}${ri[key]}"
    w_, shares = D["ntm_w"], D["shares"]
    fy1, fy2 = ctx.forecast.year_labels[:2]
    last = n - 1
    pbc, rel = cfg["bank"]["pb"], cfg["relative"]

    # ---- 1. price to book ------------------------------------------------------------------------------------ #
    _section(ws, r, "1. Price to book vs own history (fiscal-year-end traded price, that year's share count)", pal, 8)
    r += 1
    latest = fin.latest_bs or {}
    if latest and v.book_date == latest.get("label"):
        cur_label, cur_value = (f"Net worth on the latest balance sheet, {v.book_date} (Screener, ₹ Cr)",
                                float(latest["total_equity"]))
    else:
        cur_label, cur_value = (f"Net worth, {fin.year_labels[-1]} (₹ Cr)", f"={ctx.cell(S_BS, 'total_equity', last)}")
    r = _band(ws, ctx, R, r, "pb", "P/B", v.pb_history, "Net worth (₹ Cr)",
              lambda k: ctx.cell(S_BS, "total_equity", k), cur_label, cur_value, float(pbc["reversion"]),
              float(pbc["outlier_multiple"]), "bank.pb.outlier_multiple",
              f"C{R['grp_pb_factor']}" if grouped else None, ok, F_X, v.pb_source)
    items = [
        ("bvps_12m", f"Book value per share in 12 months (₹) = weight x {fy1} + (1 - weight) x {fy2} year-end net worth"
                     + (" of the bank alone" if grouped else ""),
         f"=({w_}*{ri_cell('book_open', 'C')}+(1-{w_})*{ri_cell('book_open', 'D')})/{shares}", F_EPS),
        ("pb_active", "P/B used, active scenario (x) (Drivers scenario inputs)", f"={D['pb_mult']}", F_X),
        ("pb_value", "Price to book value per share (₹) = P/B used x book value per share in 12 months", None, F_RS),
        ("pb_low", "Price to book value, bear multiple (₹)", None, F_RS),
        ("pb_high", "Price to book value, bull multiple (₹)", None, F_RS)]
    r = _value_rows(ws, R, r, items, "pb", "bvps_12m")

    # ---- 2. P/E ---------------------------------------------------------------------------------------------- #
    r += 1
    _section(ws, r, "2. P/E vs own history (earnings excl. exceptional items, that year's share count)", pal, 8)
    r += 1
    ttm = fin.ttm.get("profit_for_pe")
    if ttm and ttm > 0:
        cur_label, cur_value = ("Earnings for the current P/E (₹ Cr): trailing twelve months, Screener 'Profit for PE'",
                                float(ttm))
    else:
        cur_label, cur_value = (f"Earnings for the current P/E (₹ Cr): {fin.year_labels[-1]} (no TTM figure)",
                                f"={ctx.cell(S_IS, 'profit_for_pe', last)}")
    r = _band(ws, ctx, R, r, "pe", "P/E", v.pe_history,
              "Earnings for P/E: attributable profit excl. exceptional items (₹ Cr)",
              lambda k: ctx.cell(S_IS, "profit_for_pe", k), cur_label, cur_value,
              float(rel["pe_reversion"]), float(rel["pe_outlier_multiple"]), "relative.pe_outlier_multiple",
              f"C{R['grp_pe_factor']}" if grouped else None, ok, F_X1, v.pe_source)
    if ok:
        tax1 = ctx.dy("tax_rate", n)  # the FY1 forecast column, as drivers.value("tax_rate", "base", 0)
        b_cur, p_cur = f"C{R['pb_cur_den']}", f"C{R['pe_cur_den']}"
        ws.cell(R["grp_pb_factor"], 3).value = f"=(1-C{R['grp_sigma']})*{b_cur}/({b_cur}-C{R['grp_cost']})"
        ws.cell(R["grp_pe_factor"], 3).value = (f"=(1-C{R['grp_sigma']})*{p_cur}/({p_cur}-C{R['grp_div']}"
                                                f"*(1-{tax1}))")
    items = [
        ("ntm_eps", f"NTM EPS (₹) = weight x {fy1} + (1 - weight) x {fy2} attributable profit"
                    + (" of the bank alone" if grouped else "") + " / shares",
         f"=({w_}*{ri_cell('profit', 'B')}+(1-{w_})*{ri_cell('profit', 'C')})/{shares}", F_EPS),
        ("pe_active", "P/E used, active scenario (x) (Drivers scenario inputs)", f"={D['pe_mult']}", F_X1),
        ("pe_value", "P/E value per share (₹) = P/E used x NTM EPS", None, F_RS),
        ("pe_low", "P/E value, bear multiple (₹)", None, F_RS),
        ("pe_high", "P/E value, bull multiple (₹)", None, F_RS)]
    r = _value_rows(ws, R, r, items, "pe", "ntm_eps")

    # ---- 3. target ------------------------------------------------------------------------------------------- #
    r += 1
    _section(ws, r, "3. Target price", pal, 8)
    r += 1
    _head_row(ws, r, ["Method", "Value (₹)", "Weight (input)", "Weight used", "Contribution"], pal)
    r += 1
    ri12_ref = ri_cell("v_12m", "B")
    pb_ref, pe_ref = f"C{R['pb_value']}", f"C{R['pe_value']}"
    methods = [("ri", "Residual income, rolled forward 12 months (Residual Income sheet)",
                f'=IF({ri12_ref}>0,{ri12_ref},"n/a")', D["w_ri"]),
               ("pb", "Price to book vs own history",
                f'=IF(AND(ISNUMBER({pb_ref}),{pb_ref}>0),{pb_ref},"n/a")', D["w_pb"]),
               ("pe", "P/E vs own history",
                f'=IF(AND(ISNUMBER({pe_ref}),{pe_ref}>0),{pe_ref},"n/a")', D["w_pe"])]
    mrows = {}
    for key, lab, f, wref in methods:
        mrows[key] = r
        _label(ws, r, 1, lab)
        _put(ws, r, 2, f, F_RS)
        _put(ws, r, 3, f"={wref}", '0%')
        r += 1
    avail = "+".join(f"IF(AND(ISNUMBER(B{mrows[k]}),B{mrows[k]}>0),C{mrows[k]},0)" for k in mrows)
    for key, rr in mrows.items():
        _put(ws, rr, 4, f"=IF(AND(ISNUMBER(B{rr}),B{rr}>0,({avail})>0),C{rr}/({avail}),0)", '0%')
        _put(ws, rr, 5, f"=IF(AND(ISNUMBER(B{rr}),B{rr}>0),B{rr}*D{rr},0)", F_RS)
        R[f"m_{key}"] = rr
    R["blend"] = r
    ws.cell(r, 1, "Weighted value of the legs (₹)" + (": the bank alone" if grouped else "")).font = Font(bold=True)
    _put(ws, r, 5, f"=SUM(E{mrows['ri']}:E{mrows['pe']})", F_RS, bold=True)
    ws.cell(r, 9, "A method whose value is not positive (negative residual-income equity value, non-positive "
                  "12-month book value or NTM EPS) shows n/a and is left out; its weight goes to the others").font = \
        Font(size=9, color=GREY)
    r += 1
    R["subs"] = r
    ws.cell(r, 1, "Subsidiaries per share (₹), sum of the parts (section 0)" if grouped
            else "Subsidiaries per share (₹): no sum of the parts supplied")
    _put(ws, r, 5, f"=C{R['grp_ps']}" if grouped else 0, F_RS)
    r += 2
    scen = SCEN_ROWS
    w_sum = f"SUM(D{mrows['ri']}:D{mrows['pe']})"
    final = [
        ("target", "TARGET PRICE, 12 months (₹)",
         f"=IF({w_sum}>0,MAX(0,E{{blend}}+E{{subs}}),0)", F_RS),
        ("target_guard", "Target guard: 1 = the target is not positive (no usable method): the lender cannot be "
                         "valued by these methods, no rating",
         f"=IF(AND(ISNUMBER(C{{target}}),C{{target}}>0,{w_sum}>0),0,1)", '0'),
        ("price", "Current price (₹)", f"={D['price']}", F_RS),
        ("upside", "Upside / (downside)", "=C{target}/C{price}-1", F_RET),
        ("div_yield", "Dividend yield", f"={D['div_yield']}", F_PCT2),
        ("etr", "Expected total return (upside + dividend yield)", "=C{upside}+C{div_yield}", F_RET),
        ("rating", "Rating", None, None),
        ("weighted", "Probability-weighted value (₹) (Scenarios sheet, snapshot)",
         f"={q(S_SCEN)}!$C${scen['weighted']}", F_RS),
    ]
    for key, _lab, _f, _fmt in final:
        R[key] = r
        r += 1
    for key, lab, f, fmt in final:
        _label(ws, R[key], 1, lab).font = Font(bold=key in ("target", "rating", "etr"))
        if f is not None:
            _put(ws, R[key], 3, f.format(**R) if "{" in f else f, fmt, bold=key in ("target", "etr"))
    _put(ws, R["rating"], 3, f'=IF(C{R["target_guard"]}=1,"NOT RATED",'
                             + _rating_formula(f"C{R['etr']}", cfg, D)[1:] + ")", None, bold=True)
    for key in ("target", "rating"):
        ws.cell(R[key], 3).fill = _fill(pal.light)
        ws.cell(R[key], 1).fill = _fill(pal.light)
    th = ", ".join(f"{lab} >= {t:+.0%}" for t, lab in cfg["rating_thresholds"]) + f", else {cfg.get('rating_floor', 'SELL')}"
    ws.cell(R["rating"], 9, f"Rating on expected total return: {th}").font = Font(size=9, color=GREY)

    # ---- 4. peer cross-check --------------------------------------------------------------------------------- #
    if v.peer_check is not None and "peer_pb" in ctx.refs:
        r += 1
        _section(ws, r, "4. Peer cross-check of the price to book multiple (information and a flag; not a leg)", pal, 8)
        r += 1
        e0, e1 = ctx.cell(S_BS, "total_equity", last), ctx.cell(S_BS, "total_equity", last - 1)
        rows = [
            ("pc_count", "Peers used", f"={ctx.refs['peer_count']}", '0', False),
            ("pc_pb", "Peer median P/B (x) (Peers sheet)", f"={ctx.refs['peer_pb']}", F_X, False),
            ("pc_roe", "Peer median ROE (Peers sheet)", f"={ctx.refs['peer_roe']}", F_PCT, False),
            ("pc_co_roe", f"Company ROE, {fin.year_labels[-1]} = net profit / average net worth",
             f"={ctx.cell(S_IS, 'net_profit', last)}/(({e0}+{e1})/2)", F_PCT, False),
            ("pc_implied", "ROE-adjusted peer P/B (x) = peer median P/B x company ROE / peer median ROE",
             '=IF(AND(ISNUMBER(C{pc_pb}),ISNUMBER(C{pc_roe}),C{pc_co_roe}>0),C{pc_pb}*C{pc_co_roe}/C{pc_roe},"n/a")',
             F_X, False),
            ("pc_own", "Company base P/B (x), before any sum-of-the-parts scaling", f"=C{R['pb_base']}", F_X, False),
            ("pc_ratio", "Company base P/B / ROE-adjusted peer P/B",
             '=IF(AND(ISNUMBER(C{pc_implied}),ISNUMBER(C{pc_own})),C{pc_own}/C{pc_implied},"n/a")', '0.00', False),
            ("pc_max", "Limit: flagged above this ratio or below its inverse (config bank.pb.peer_ratio_max)",
             float(v.peer_check["ratio_max"]), '0.00', True),
            ("pc_status", "Status (flag PB_PEER_DIVERGENCE outside the band)",
             '=IF(ISNUMBER(C{pc_ratio}),IF(OR(C{pc_ratio}>C{pc_max},C{pc_ratio}<1/C{pc_max}),"outside the band",'
             '"within the band"),"n/a")', None, False),
        ]
        for key, *_x in rows:
            R[key] = r
            r += 1
        for key, lab, f, fmt, is_input in rows:
            _label(ws, R[key], 1, lab)
            cell = _put(ws, R[key], 3, f.format(**R) if isinstance(f, str) and "{" in f else f, fmt,
                        bold=key == "pc_status")
            if is_input:
                mark_input(cell)
        ws.cell(R["pc_implied"], 9, v.peer_check.get("basis", "")).font = Font(size=9, color=GREY)
    ctx.rows[S_VAL] = R
    ctx.refs.update({"target": f"{q(S_VAL)}!$C${R['target']}", "rating": f"{q(S_VAL)}!$C${R['rating']}",
                     "upside": f"{q(S_VAL)}!$C${R['upside']}", "etr": f"{q(S_VAL)}!$C${R['etr']}",
                     "blend": f"{q(S_VAL)}!$E${R['blend']}", "pb_value": f"{q(S_VAL)}!$C${R['pb_value']}",
                     "pe_value": f"{q(S_VAL)}!$C${R['pe_value']}"})
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = "B4"


def _value_rows(ws, R: Dict[str, int], r: int, items, pfx: str, per_share: str) -> int:
    """Rows from the multiple to the value per share of one leg; the value is n/a (no weight) without a multiple or
    with a per-share figure at or below zero."""
    for key, label, f, fmt in items:
        R[key] = r
        _label(ws, r, 1, label)
        if f is not None:
            _put(ws, r, 3, f, fmt)
        r += 1
    for key, m in ((f"{pfx}_value", f"{pfx}_active"), (f"{pfx}_low", f"{pfx}_bear_used"),
                   (f"{pfx}_high", f"{pfx}_bull_used")):
        ok = f'AND(ISNUMBER(C{R[f"{pfx}_base_used"]}),ISNUMBER(C{R[m]}),C{R[m]}>0,C{R[per_share]}>0)'
        _put(ws, R[key], 3, f'=IF({ok},C{R[m]}*C{R[per_share]},"n/a")', F_RS, bold=key == f"{pfx}_value")
    return r
