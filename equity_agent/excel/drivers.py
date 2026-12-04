"""Drivers sheet: scenario switch, driver table with one cell per forecast year, anchors, input block and scenario
offsets."""
from __future__ import annotations

from datetime import date
from typing import Dict, List, Optional

from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from ..drivers import DRIVER_ORDER, GLIDE_KEYS, YEAR_DRIVERS
from ..peers import EV_EBITDA_RANGE
from ..valuation import SHARE_BAND, bridge_end_date, fy1_end_date, min_spread

from .base import (BLACK, BLUE, BUILD_FILL, F_DATE, F_EPS, F_NUM, F_PCT, F_X, F_X1, GREY, LABEL_MAX, READONLY_INPUTS,
                   S_BS, S_DRV, S_IS, S_PPE, S_Q, S_RB, S_SCH, S_VAL, S_WC, YEAR_COL0, Ctx, _comment, _fill, _head_row,
                   _label, _layout, _put, _section, _title, mark_input, q)
from .layout import WC_KEYS
from .quarterly import q_anchored, q_cell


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
                    if ov.scenario is not None:  # the build follows the active scenario itself (price deck)
                        f = f"={q(S_RB)}!{ctx.col(n + t)}{ctx.r(S_RB, rb_row)}"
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
                    c.comment = Comment(f"{ov.source}: " + ("active scenario of the build (price deck moved)"
                                                            if ov.scenario is not None
                                                            else "base case + scenario offset"),
                                        "equity-research-agent")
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
    from ..drivers import PATH_CLAMPS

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
    vd = date.fromisoformat(val.valuation_date)
    beta_note = val.beta_source + (f" (raw regression beta {val.beta_raw:.2f})" if val.beta_raw is not None else "")
    return [
        ("rf", "Risk-free rate (INR)", cfg["risk_free_rate"], F_PCT, cfg.get("risk_free_source", "")),
        ("erp", "Equity risk premium (India)", cfg["equity_risk_premium"], F_PCT, cfg.get("equity_risk_premium_source", "")),
        ("beta", "Beta (Blume-adjusted regression vs Nifty 50)", val.beta, '0.00', beta_note),
        ("g", "Terminal growth", g_input, F_PCT, g_note),
        ("w_dcf", "Target weight: DCF", w.get("dcf", 0.5), '0%', "Renormalised over available methods"),
        ("w_pe", "Target weight: P/E vs own history", w.get("pe", 0.25), '0%', ""),
        ("w_ev", "Target weight: EV/EBITDA vs peers", w.get("ev_ebitda", 0.25), '0%', ""),
        ("ntm_w", f"Share of {ctx.forecast.year_labels[0]} after the valuation date (NTM weight)",
         lambda: (f"=MIN(1,IF({ctx.drv['vdate']}>={ctx.drv['fy1_end']},0,"
                  f"YEARFRAC({ctx.drv['vdate']},{ctx.drv['fy1_end']},3)))"), '0.0000',
         "YEARFRAC(valuation date, FY1 end, actual/365); weight of FY1 in next-12-month EPS and EBITDA"),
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
        ("bs_date", f"Balance sheet of the equity bridge: {val.bridge_date} (date)", bridge_end_date(ctx.fin, vd),
         F_DATE, "Latest balance sheet reported on or before the valuation date; the DCF cash flows start here"),
        ("dcf_stub", f"Share of {ctx.forecast.year_labels[0]} after the bridge balance sheet (DCF stub)",
         lambda: (f"=MIN(1,IF({ctx.drv['bs_date']}>={ctx.drv['fy1_end']},0,"
                  f"YEARFRAC({ctx.drv['bs_date']},{ctx.drv['fy1_end']},3)))"), '0.0000',
         "FY1 FCFF is counted from the balance-sheet date, so cash generated since then is in the value"),
        ("bs_gap", "Years from the bridge balance sheet to the valuation date",
         lambda: f"=MAX(0,({ctx.drv['vdate']}-{ctx.drv['bs_date']})/365)", '0.0000',
         "The value at the balance-sheet date is rolled forward over this period at Ke - dividend yield"),
    ]
