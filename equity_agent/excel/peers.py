"""Peers sheet: comparison table, outlier filter and peer history."""
from __future__ import annotations

from openpyxl.styles import Alignment, Border, Font
from openpyxl.utils import get_column_letter

from ..peers import EV_EBITDA_RANGE

from .base import BLACK, BLUE, F_EPS, F_NUM, F_PCT, F_X1, GREY, S_PEERS, THIN, Ctx, _head_row, _put, _section, _title, q

PEER_COLS = [("name", "Company", None), ("symbol", "Symbol", None), ("price", "Price (₹)", F_EPS),
             ("market_cap", "Market cap (₹ Cr)", F_NUM), ("pe", "P/E (x)", F_X1), ("pb", "P/B (x)", F_X1),
             ("ev", "EV (₹ Cr)", F_NUM), ("ev_ebitda", "EV/EBITDA (x)", F_X1), ("roe", "ROE % (latest FY)", '0.0'),
             ("roce", "ROCE % (latest FY)", '0.0'), ("sales_growth_3y", "Sales CAGR 3y", F_PCT),
             ("ebitda_margin", "EBITDA margin", F_PCT), ("net_margin", "Net margin", F_PCT),
             ("div_yield", "Div. yield %", '0.00'), ("basis", "Basis", None)]


def write_peers(wb, ctx: Ctx):
    from ..peers import subject_snapshot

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
    from ..peers import HISTORY_METRICS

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
