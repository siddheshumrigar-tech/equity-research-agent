"""Scenarios sheet: live bull / base / bear (one calculation block per scenario), live check and the reverse-DCF grid."""
from __future__ import annotations

from typing import Dict, List, Optional

from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from ..drivers import GLIDE_KEYS, YEAR_DRIVERS

from .base import (F_EPS, F_NUM, F_PCT, F_RS, F_X, F_X1, GREY, S_BS, S_DCF, S_DRV, S_IS, S_PPE, S_RB, S_SCEN, S_SCH,
                   S_VAL, S_WC, YEAR_COL0, Ctx, _head_row, _put, _section, _title, mark_input, q)
from .dcf import DCF_ROWS
from .layout import WC_KEYS, rb_provided
from .wacc import WACC_ROWS

SCEN_ROWS = ["sales_growth", "ebitda_margin", "capex_pct", "ronic", "wacc", "terminal_growth", "dcf_value",
             "dcf_value_12m", "pe_value", "ev_ebitda_value", "target", "expected_total_return", "probability"]
SCEN_INDEX = {"base": 1, "bull": 2, "bear": 3}  # Drivers!C4
SCEN_COL = {"bull": 2, "base": 3, "bear": 4}  # columns B / C / D of the summary table
DRV_COL = {"base": "C", "bull": "D", "bear": "E"}  # Drivers scenario columns
SOTP_COL = {"base": "B", "bull": "C", "bear": "D"}  # Valuation Summary linked-SOTP multiple columns
_RATE_FMT = {"sales_growth": F_PCT, "ebitda_margin": F_PCT, "other_income_pct": F_PCT, "interest_rate": F_PCT,
             "dep_rate": F_PCT, "retire_rate": F_PCT, "tax_rate": F_PCT, "minority_pct": F_PCT,
             "sales_to_capital": F_X, "non_capex_growth": F_PCT, "capex_mult": '0.00', "cwip_ratio": F_X,
             "lease_add_pct": F_PCT, "lease_repay_rate": F_PCT, "dso": '0.0', "dio": '0.0', "dpo": '0.0',
             "dividend_payout": F_PCT, "other_ca_pct": F_PCT, "other_liab_pct": F_PCT, "cogs_pct": F_PCT}


def write_scenarios(wb, ctx: Ctx):
    """Bull / base / bear as live formulas: each scenario runs through its own forecast, 3-stage DCF, multiples and
    blend (or linked SOTP) in a calculation block below the reverse-DCF grid, reading only the Drivers, Revenue
    Build, statement and valuation input cells, so an edited input moves all three columns at once. The
    reverse-DCF grid stays a snapshot at build."""
    ws = wb.create_sheet(S_SCEN)
    pal, v, D = ctx.palette, ctx.val, ctx.drv
    build_idx = SCEN_INDEX.get(ctx.forecast.scenario, 1)
    _title(ws, f"{ctx.fin.name} - Bull / Base / Bear",
           "Columns B-D: live formulas. Each scenario runs through its own forecast, DCF and multiples in the "
           "calculation blocks below the reverse-DCF grid (scenario columns of the Drivers sheet). Column E follows "
           "Drivers!C4 through the model sheets; the check below compares the two.", pal)
    ws["A3"] = "₹ per share unless stated; amounts in ₹ Cr"
    ws["A3"].font = Font(size=9, italic=True, color=GREY)
    ws.column_dimensions["A"].width = 60
    nf = len(ctx.forecast.years)
    nfade = int(ctx.cfg.get("fade_years", 5))
    for j in range(2, 3 + nf + nfade):
        ws.column_dimensions[get_column_letter(j)].width = 13
    _head_row(ws, 4, ["Live scenarios", "Bull", "Base", "Bear", "Live (Drivers!C4)"], pal)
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
        R[key] = 5 + i
    probs = ctx.cfg["scenarios"].get("probabilities", {"bull": 0.25, "base": 0.5, "bear": 0.25})
    for key in SCEN_ROWS:
        r = R[key]
        lab, fmt = labels[key]
        ws.cell(r, 1, lab)
        for s, j in SCEN_COL.items():
            if key == "probability":
                mark_input(_put(ws, r, j, float(probs.get(s, 0.0)), fmt))
            # the scenario formulas are written by _write_block (below)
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
    ws.cell(r, 9, "Column E (model sheets, Drivers!C4) against the live scenario block of the same scenario").font = \
        Font(size=9, color=GREY)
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

    # live scenario calculation blocks
    r = g0 + max(len(grid), 1) + 2
    R["calc_head"] = r
    _section(ws, r, "Live scenario calculation: each scenario through forecast, 3-stage DCF, multiples and value "
                    "(Drivers scenario columns C / D / E; nothing stored)", pal, 2 + nf + nfade)
    r += 2
    for s in ("bull", "base", "bear"):
        out, r = _write_block(ws, ctx, s, r, nf, nfade)
        R[f"blk_{s}"] = out["head"]
        for key in SCEN_ROWS:
            if key == "probability":
                continue
            _put(ws, R[key], SCEN_COL[s], f"={out[key]}", labels[key][1], bold=key == "target")
        r += 2
    ctx.rows[S_SCEN] = R
    ws.freeze_panes = "B5"
    ws.sheet_view.showGridLines = False


# --------------------------------------------------------------------------- #
# one scenario block
# --------------------------------------------------------------------------- #
def _write_block(ws, ctx: Ctx, scen: str, r0: int, nf: int, nfade: int):
    """Write the calculation block of one scenario from row ``r0``. Columns: B = last reported year (opening
    balances), C.. = forecast years, then the fade years. Returns (summary cell refs, next free row)."""
    pal, fin, n, D = ctx.palette, ctx.fin, ctx.n_act, ctx.drv
    drv = ctx.drivers
    X = DRV_COL[scen]
    gross = drv.dep_basis == "gross"
    last = ctx.col(n - 1)
    fc_col = lambda t: get_column_letter(3 + t)  # forecast year t (0-based) -> sheet column
    LX = fc_col(nf - 1)
    rows: Dict[str, int] = {}
    r = r0
    _head_row(ws, r, [f"{scen.capitalize()} scenario (Drivers column {X})",
                      f"{ctx.fin.year_labels[-1]} (opening)",
                      *ctx.forecast.year_labels, *[f"FY{y % 100:02d}F" for y in ctx.val.years[nf:nf + nfade]]], pal)
    head = r
    r += 1

    def row(key, label, bold=False):
        nonlocal r
        rows[key] = r
        ws.cell(r, 1, label).font = Font(bold=bold)
        r += 1
        return rows[key]

    def put(key, t, f, fmt=F_NUM, bold=False):
        """t = -1: opening column B; 0..: forecast / fade column."""
        col = 2 if t < 0 else 3 + t
        _put(ws, rows[key], col, f, fmt, bold=bold)

    x = lambda key, t: f"{'B' if t < 0 else fc_col(t)}{rows[key]}"
    drow = ctx.drow

    # ---- revenue build replica (price-deck stress: the build follows the scenario itself)
    rb = drv.revenue_build
    stressed_build = rb_provided(ctx) and bool(rb.tpl.stress_kpi)
    rb_growth: Optional[List[str]] = None
    rb_margin: Optional[List[str]] = None
    if stressed_build:
        rb_growth, rb_margin = _write_stressed_build(ws, ctx, scen, row, put, x, nf)

    # ---- per-year drivers
    ws.cell(r, 1, "Drivers (per forecast year)").font = Font(bold=True, color=pal.dark)
    r += 1
    arow = ctx.rows[S_DRV]
    wc_rows = ctx.rows.get(S_WC)
    for key in YEAR_DRIVERS:
        row(f"d_{key}", f"  {drv.items[key].label}")
    rbr = ctx.rows.get(S_RB, {})
    for key in YEAR_DRIVERS:
        dr = drow[key]
        sc, bc = f"{S_DRV}!${X}${dr}", f"{S_DRV}!$C${dr}"
        path_cells = {"sales_growth": ("a_g_start", "a_g_scale"), "ebitda_margin": ("a_m_start", "a_m_scale")}
        for t in range(nf):
            ov = drv.overrides.get(key, {}).get(t)
            p = drv.paths.get(key)
            ycol = get_column_letter(YEAR_COL0 + t)
            if ov is not None and ov.kind == "build":
                rb_row = {"sales_growth": "cons_growth", "ebitda_margin": "cons_margin"}[key]
                if key == "sales_growth" and ov.scenario is not None:
                    f = f"={rb_growth[t]}"
                elif key == "ebitda_margin" and rb_margin is not None:
                    f = f"={rb_margin[t]}+({sc}-{bc})"
                else:
                    f = f"={q(S_RB)}!{ctx.col(n + t)}{rbr[rb_row]}+({sc}-{bc})"
            elif ov is not None:
                # the sourced analyst cell on Drivers, net of the active offset, plus this scenario's offset
                f = f"={S_DRV}!${ycol}${dr}-({S_DRV}!$F${dr}-{bc})+({sc}-{bc})"
            elif p is not None and t == 0:
                v_ref, s_ref = (f"{S_DRV}!$C${arow[k]}" for k in path_cells[key])
                f = f"={v_ref}+({sc}-{bc})*{s_ref}"
            elif p is not None:
                t0 = max([k for k in drv.overrides.get(key, {}) if k < t], default=0)
                pin = f"${fc_col(t0)}${rows['d_' + key]}"
                span = f"({D['glide_to']}-1-{t0})"
                f = f"={pin}+({sc}-{pin})*IF({span}<=0,1,MIN(1,({t}-{t0})/{span}))"
            elif key in GLIDE_KEYS:
                base0 = f"{q(S_WC)}!${last}${wc_rows[key]}"
                f = f"=N({base0})+({sc}-N({base0}))*MIN(1,{t + 1}/{D['glide']})"
            else:
                f = f"={sc}"
            put(f"d_{key}", t, f, _RATE_FMT.get(key, F_PCT))
    d = lambda key, t: x(f"d_{key}", t)

    # ---- forecast
    ws.cell(r, 1, "Forecast (₹ Cr)").font = Font(bold=True, color=pal.dark)
    r += 1
    labs = [("sales", "Revenue", True), ("growth", "  Revenue growth"), ("cogs", "COGS"), ("ebitda", "EBITDA", True),
            ("opex", "Operating expenses = revenue - COGS - EBITDA"), ("other_income", "Other income"),
            ("depreciation", "Depreciation" + (" (capped at the opening net block)" if gross else "")),
            ("interest", "Interest = rate x opening borrowings"), ("pbt", "Profit before tax"),
            ("tax", "Tax = MAX(PBT, 0) x tax rate"), ("net_profit", "Profit after tax"),
            ("profit_attributable", "Profit attributable = PAT x (1 - minority share)", True),
            ("lease_repaid", "Lease principal repaid"), ("lease_additions", "New leases"),
            ("lease_liabilities", "Lease liabilities"), ("lease_dep", "Lease depreciation (proxy: principal repaid)"),
            ("capex_maintenance", "Maintenance capex = non-lease depreciation x (1 + growth)"),
            ("capex_growth", "Growth capex = MAX(0, revenue - opening x (1 + growth needing no capex)) / S2C"),
            ("capex", "Capex = (maintenance + growth) x scenario multiple", True), ("cwip", "CWIP"),
            ("capitalised", "Capitalised = opening CWIP + capex - CWIP")]
    if gross:
        labs += [("retirements", "Retirements"), ("gross_block", "Gross block"), ("acc_dep", "Accumulated depreciation")]
    labs += [("fixed_assets", "Net block"), ("debt_x", "Borrowings excl. leases (+ net new borrowing, Schedules)"),
             ("borrowings", "Borrowings incl. leases"), ("receivables", "Receivables"), ("inventory", "Inventories"),
             ("trade_payables", "Trade payables"), ("other_ca", "Other operating assets"),
             ("other_liab", "Other liabilities"), ("nwc", "Operating net working capital"),
             ("delta_nwc", "Change in net working capital"), ("ebit_operating", "Operating EBIT = EBITDA - D&A"),
             ("nopat", "NOPAT = EBIT x (1 - t)"), ("reinvestment", "Net reinvestment = capex + new leases - D&A + dNWC"),
             ("fcff", "FCFF", True), ("invested_capital", "Invested capital = net block + CWIP + NWC"),
             ("capex_pct", "Capex % of revenue")]
    for key, lab, *b in labs:
        row(key, lab, bool(b and b[0]))
    sh = lambda sheet, key: f"{q(sheet)}!${last}${ctx.r(sheet, key)}"
    put("sales", -1, f"={sh(S_IS, 'sales')}")
    put("cwip", -1, f"={sh(S_PPE, 'cwip')}")
    put("fixed_assets", -1, f"={sh(S_PPE, 'closing_net')}")
    if gross:
        put("gross_block", -1, f"={sh(S_PPE, 'gross_block')}")
        put("acc_dep", -1, f"={sh(S_PPE, 'acc_dep')}")
    put("lease_liabilities", -1, f"={sh(S_BS, 'lease_liabilities')}")
    put("debt_x", -1, f"={sh(S_SCH, 'debt_close')}")
    put("borrowings", -1, f"={sh(S_BS, 'borrowings')}")
    put("nwc", -1, f"={sh(S_WC, 'nwc')}")
    for t in range(nf):
        c = lambda key: x(key, t)
        p = lambda key: x(key, t - 1)
        put("sales", t, f"={p('sales')}*(1+{d('sales_growth', t)})", bold=True)
        put("growth", t, f"={c('sales')}/{p('sales')}-1", F_PCT)
        put("cogs", t, f"={c('sales')}*{d('cogs_pct', t)}")
        put("ebitda", t, f"={c('sales')}*{d('ebitda_margin', t)}", bold=True)
        put("opex", t, f"={c('sales')}-{c('cogs')}-{c('ebitda')}")
        put("other_income", t, f"={c('sales')}*{d('other_income_pct', t)}")
        if gross:
            put("depreciation", t, f"=MIN({p('gross_block')}*{d('dep_rate', t)},{p('fixed_assets')})")
        else:
            put("depreciation", t, f"={p('fixed_assets')}*{d('dep_rate', t)}")
        put("interest", t, f"={p('borrowings')}*{d('interest_rate', t)}")
        put("pbt", t, f"={c('ebitda')}+{c('other_income')}-{c('depreciation')}-{c('interest')}")
        put("tax", t, f"=MAX({c('pbt')},0)*{d('tax_rate', t)}")
        put("net_profit", t, f"={c('pbt')}-{c('tax')}")
        put("profit_attributable", t, f"={c('net_profit')}-{c('net_profit')}*{d('minority_pct', t)}", bold=True)
        put("lease_repaid", t, f"={p('lease_liabilities')}*{d('lease_repay_rate', t)}")
        if drv.lease_basis == "revenue":
            put("lease_additions", t, f"=MAX(0,{p('lease_liabilities')}*{c('growth')}+{c('lease_repaid')})")
        else:
            put("lease_additions", t, f"={c('sales')}*{d('lease_add_pct', t)}")
        put("lease_liabilities", t, f"={p('lease_liabilities')}+{c('lease_additions')}-{c('lease_repaid')}")
        put("lease_dep", t, f"=MIN({c('depreciation')},{c('lease_repaid')})")
        put("capex_maintenance", t, f"=({c('depreciation')}-{c('lease_dep')})*(1+{c('growth')})")
        put("capex_growth", t, f"=MAX(0,{c('sales')}-{p('sales')}*(1+{d('non_capex_growth', t)}))"
                              f"/{d('sales_to_capital', t)}")
        put("capex", t, f"=({c('capex_maintenance')}+{c('capex_growth')})*{d('capex_mult', t)}", bold=True)
        put("cwip", t, f"=MIN({c('capex')}*{d('cwip_ratio', t)},{p('cwip')}+{c('capex')})")
        put("capitalised", t, f"={p('cwip')}+{c('capex')}-{c('cwip')}")
        if gross:
            put("retirements", t, f"=MIN({p('gross_block')}*{d('retire_rate', t)},{p('acc_dep')})")
            put("gross_block", t, f"={p('gross_block')}+{c('capitalised')}+{c('lease_additions')}-{c('retirements')}")
            put("acc_dep", t, f"={p('acc_dep')}+{c('depreciation')}-{c('retirements')}")
        put("fixed_assets", t, f"={p('fixed_assets')}+{c('capitalised')}+{c('lease_additions')}-{c('depreciation')}")
        put("debt_x", t, f"={p('debt_x')}+{q(S_SCH)}!{ctx.col(n + t)}{ctx.r(S_SCH, 'debt_net')}")
        put("borrowings", t, f"={c('debt_x')}+{c('lease_liabilities')}")
        put("receivables", t, f"={c('sales')}*{d('dso', t)}/365")
        put("inventory", t, f"={c('cogs')}*{d('dio', t)}/365")
        pay_base = c("cogs") if drv.dpo_basis == "cogs" else f"({c('cogs')}+{c('opex')})"
        put("trade_payables", t, f"={pay_base}*{d('dpo', t)}/365")
        put("other_ca", t, f"={c('sales')}*{d('other_ca_pct', t)}")
        put("other_liab", t, f"={c('sales')}*{d('other_liab_pct', t)}")
        put("nwc", t, f"={c('receivables')}+{c('inventory')}+{c('other_ca')}-{c('trade_payables')}-{c('other_liab')}")
        put("delta_nwc", t, f"={c('nwc')}-{p('nwc')}")
        put("ebit_operating", t, f"={c('ebitda')}-{c('depreciation')}")
        put("nopat", t, f"={c('ebit_operating')}*(1-{d('tax_rate', t)})")
        put("reinvestment", t, f"={c('capex')}+{c('lease_additions')}-{c('depreciation')}+{c('delta_nwc')}")
        put("fcff", t, f"={c('nopat')}-{c('reinvestment')}", bold=True)
        put("invested_capital", t, f"={c('fixed_assets')}+{c('cwip')}+{c('nwc')}")
        put("capex_pct", t, f"={c('capex')}/{c('sales')}", F_PCT)

    # ---- 3-stage DCF
    ws.cell(r, 1, "3-stage DCF (stub from the bridge balance sheet, mid-year discounting)").font = \
        Font(bold=True, color=pal.dark)
    r += 1
    wr = lambda k: f"{q(S_WACC_)}!$C${WACC_ROWS[k]}"
    dc = lambda k: f"{q(S_DCF)}!$C${DCF_ROWS[k]}"
    sp = D["min_spread"]
    scal = [("wacc", "WACC = base WACC + scenario offset (Drivers)", f"={wr('wacc_base')}+{S_DRV}!${X}${drow['sc_wacc']}",
             F_PCT),
            ("g_off", "Terminal growth offset (Drivers)", f"={S_DRV}!${X}${drow['sc_g']}", F_PCT),
            ("g", "Terminal growth (a higher g stays below the risk-free rate, never below base; <= WACC - spread)",
             None, F_PCT),
            ("growth_last", f"Revenue growth, {ctx.forecast.year_labels[-1]}", f"={LX}{rows['growth']}", F_PCT),
            ("ebit_margin", f"Operating EBIT margin, {ctx.forecast.year_labels[-1]}",
             f"={LX}{rows['ebit_operating']}/{LX}{rows['sales']}", F_PCT),
            ("tax_last", f"Tax rate, {ctx.forecast.year_labels[-1]}", f"={LX}{rows['d_tax_rate']}", F_PCT),
            ("reinv_rate", f"Reinvestment rate, {ctx.forecast.year_labels[-1]} (0 when NOPAT <= 0)",
             f"=IF({LX}{rows['nopat']}>0,{LX}{rows['reinvestment']}/{LX}{rows['nopat']},0)", F_PCT),
            ("avg_ic", "Average invested capital, final two explicit years",
             f"=AVERAGE({fc_col(nf - 2)}{rows['invested_capital']},{LX}{rows['invested_capital']})", F_NUM),
            ("roic", "ROIC used (capped; floored at g + spread)", None, F_PCT),
            ("ronic_share", "Share of ROIC premium kept (Drivers)", f"={S_DRV}!${X}${drow['ronic_share']}", '0%'),
            ("ronic", "Terminal RONIC", None, F_PCT)]
    for key, lab, f, fmt in scal:
        row(key, lab, key in ("wacc", "g", "ronic"))
        if f is not None:
            put(key, 0, f, fmt)
    C = lambda key: f"$C${rows[key]}"
    g_base = wr("g_base")
    put("g", 0, f"=MIN(IF({C('g_off')}>0,MAX({g_base},MIN({g_base}+{C('g_off')},{wr('rf')}-{D['g_rf_margin']})),"
                f"{g_base}+{C('g_off')}),{C('wacc')}-{sp})", F_PCT)
    put("roic", 0, f"=IF({C('avg_ic')}>0,MIN({D['roic_cap']},MAX({LX}{rows['nopat']}/{C('avg_ic')},{C('g')}+{sp})),"
                   f"{D['roic_cap']})", F_PCT)
    put("ronic", 0, f"=MAX({C('g')}+{sp},IF(ISNUMBER({D['ronic_ovr']}),{D['ronic_ovr']},MIN({D['ronic_cap']},"
                    f"MAX({C('wacc')},MIN({C('roic')},{C('wacc')}+{C('ronic_share')}*({C('roic')}-{C('wacc')}))))))",
        F_PCT)
    for key, lab in (("f_growth", "Fade: revenue growth (final explicit -> g)"), ("f_revenue", "Fade: revenue"),
                     ("f_nopat", "Fade: NOPAT = revenue x EBIT margin x (1 - t)"),
                     ("f_rate", "Fade: reinvestment rate (year-5 rate -> g / RONIC)"),
                     ("cf", "FCFF (explicit, then fade)"), ("frac", "Share of the year after the bridge balance sheet"),
                     ("period", "Discount period (mid-year)"), ("df", "Discount factor"), ("pv", "PV of FCFF")):
        row(key, lab, key in ("cf", "pv"))
    ntot = nf + nfade
    for j in range(ntot):
        col = fc_col(j)
        prv = fc_col(j - 1)
        if j < nf:
            put("cf", j, f"={col}{rows['fcff']}", bold=True)
        else:
            k = j - nf + 1
            put("f_growth", j, f"={C('growth_last')}+({C('g')}-{C('growth_last')})*{k}/{nfade}", F_PCT)
            prev_rev = f"{LX}{rows['sales']}" if k == 1 else f"{prv}{rows['f_revenue']}"
            put("f_revenue", j, f"={prev_rev}*(1+{col}{rows['f_growth']})")
            put("f_nopat", j, f"={col}{rows['f_revenue']}*{C('ebit_margin')}*(1-{C('tax_last')})")
            put("f_rate", j, f"={C('reinv_rate')}+({C('g')}/{C('ronic')}-{C('reinv_rate')})*{k}/{nfade}", F_PCT)
            put("cf", j, f"={col}{rows['f_nopat']}*(1-{col}{rows['f_rate']})", bold=True)
        put("frac", j, f"={D['dcf_stub']}" if j == 0 else 1, '0.00')
        if j == 0:
            put("period", j, f"={col}{rows['frac']}/2", '0.00')
        else:
            put("period", j, f"=SUM($C${rows['frac']}:{prv}{rows['frac']})+{col}{rows['frac']}/2", '0.00')
        put("df", j, f"=1/(1+{C('wacc')})^{col}{rows['period']}", '0.0000')
        put("pv", j, f"={col}{rows['cf']}*{col}{rows['frac']}*{col}{rows['df']}", bold=True)
    LF = fc_col(ntot - 1)
    bridge = f"{dc('cash')}+{dc('inv')}-{dc('debt')}-{dc('minority')}"
    roll = f"(1+{dc('ke')}-{dc('div_yield')})"
    tail_keys = [("tv", "Terminal value = NOPAT x (1 + g) x (1 - g / RONIC) / (WACC - g)"),
                 ("pv_tv", "PV of terminal value"), ("ev", "Enterprise value"),
                 ("bridge", "Cash + investments - borrowings - minority (DCF bridge)"),
                 ("dcf_value", "DCF value today (₹) = (EV + bridge) / shares x (1 + Ke - yield) ^ gap"),
                 ("dcf_12m", "DCF value, 12 months (₹)"), ("ntm_eps", "NTM EPS (₹)"),
                 ("ntm_ebitda", "NTM EBITDA (₹ Cr)"), ("pe_mult", "P/E multiple (Drivers)"),
                 ("pe_value", "P/E value (₹)"), ("ev_mult", "Peer EV/EBITDA (Drivers)"),
                 ("ev_value", "EV/EBITDA value (₹)"), ("dcf_leg", "DCF leg (12 months; n/a when not positive)"),
                 ("w_used", "Weights of the usable legs (Valuation Summary weight inputs)"),
                 ("blend", "Model blend (₹)")]
    for key, lab in tail_keys:
        row(key, lab, key in ("dcf_value", "blend"))
    tail = [("tv", "Terminal value = NOPAT x (1 + g) x (1 - g / RONIC) / (WACC - g)",
             f"={LF}{rows['f_nopat'] if nfade else rows['nopat']}*(1+{C('g')})*(1-{C('g')}/{C('ronic')})"
             f"/({C('wacc')}-{C('g')})", F_NUM),
            ("pv_tv", "PV of terminal value", f"={C('tv')}*{LF}{rows['df']}", F_NUM),
            ("ev", "Enterprise value", f"=SUM(C{rows['pv']}:{LF}{rows['pv']})+{C('pv_tv')}", F_NUM),
            ("bridge", "Cash + investments - borrowings - minority (DCF bridge)", f"={bridge}", F_NUM),
            ("dcf_value", "DCF value today (₹) = (EV + bridge) / shares x (1 + Ke - yield) ^ gap",
             f"=({C('ev')}+{C('bridge')})/{D['shares']}*{roll}^{dc('gap')}", F_RS),
            ("dcf_12m", "DCF value, 12 months (₹)", f"={C('dcf_value')}*{roll}", F_RS),
            ("ntm_eps", "NTM EPS (₹)", f"=({D['ntm_w']}*C{rows['profit_attributable']}+(1-{D['ntm_w']})"
                                      f"*D{rows['profit_attributable']})/{D['shares']}", F_EPS),
            ("ntm_ebitda", "NTM EBITDA (₹ Cr)",
             f"={D['ntm_w']}*C{rows['ebitda']}+(1-{D['ntm_w']})*D{rows['ebitda']}", F_NUM),
            ("pe_mult", "P/E multiple (Drivers)", f"={S_DRV}!${X}${drow['sc_pe']}", F_X1),
            ("pe_value", "P/E value (₹)", None, F_RS),
            ("ev_mult", "Peer EV/EBITDA (Drivers)", f"={S_DRV}!${X}${drow['sc_ev']}", F_X1),
            ("ev_value", "EV/EBITDA value (₹)", None, F_RS),
            ("dcf_leg", "DCF leg (12 months; n/a when not positive)", f'=IF({C("dcf_12m")}>0,{C("dcf_12m")},"n/a")',
             F_RS),
            ("w_used", "Weights of the usable legs (Valuation Summary weight inputs)", None, '0%'),
            ("blend", "Model blend (₹)", None, F_RS)]
    for key, lab, f, fmt in tail:
        if f is not None:
            put(key, 0, f, fmt, bold=key in ("dcf_value", "blend"))
    put("pe_value", 0, f'=IF(AND(ISNUMBER({C("pe_mult")}),{C("ntm_eps")}>0),{C("pe_mult")}*{C("ntm_eps")},"n/a")', F_RS)
    ev_eq = f"{C('ev_mult')}*{C('ntm_ebitda')}+{C('bridge')}"
    put("ev_value", 0, f'=IF(ISNUMBER({C("ev_mult")}),IF(AND({C("ntm_ebitda")}>0,{ev_eq}>0),({ev_eq})/{D["shares"]},'
                       f'"n/a"),"n/a")', F_RS)
    VR = ctx.rows[S_VAL]
    wt = {k: f"{q(S_VAL)}!$C${VR['m_' + k]}" for k in ("dcf", "pe", "ev")}
    legs = {"dcf": C("dcf_leg"), "pe": C("pe_value"), "ev": C("ev_value")}
    tot = "+".join(f"IF(ISNUMBER({legs[k]}),{wt[k]},0)" for k in legs)
    num = "+".join(f"IF(ISNUMBER({legs[k]}),{legs[k]}*{wt[k]},0)" for k in legs)
    put("w_used", 0, f"={tot}", '0%')
    put("blend", 0, f"=IF({C('w_used')}>0,({num})/{C('w_used')},IF(ISNUMBER({C('dcf_leg')}),{C('dcf_leg')},0))",
        F_RS, bold=True)
    target = C("blend")
    if ctx.val.sotp_linked:
        target = _write_sotp(ws, ctx, scen, row, put, C, rows)
    row("target", "Scenario value (₹)", True)
    put("target", 0, f"={target}", F_RS, bold=True)
    row("etr", "Expected total return")
    put("etr", 0, f"={C('target')}/{D['price']}-1+{D['div_yield']}", '+0.0%;-0.0%')
    a = lambda key: f"$C${rows[key]}"
    out = {"head": head,
           "sales_growth": f"{S_DRV}!${X}${drow['sales_growth']}", "ebitda_margin": f"{S_DRV}!${X}${drow['ebitda_margin']}",
           "capex_pct": f"AVERAGE(C{rows['capex_pct']}:{LX}{rows['capex_pct']})", "ronic": a("ronic"),
           "wacc": a("wacc"), "terminal_growth": a("g"), "dcf_value": a("dcf_value"), "dcf_value_12m": a("dcf_12m"),
           "pe_value": a("pe_value"), "ev_ebitda_value": a("ev_value"), "target": a("target"),
           "expected_total_return": a("etr")}
    return out, r


S_WACC_ = "CAPM & WACC"


def _write_stressed_build(ws, ctx: Ctx, scen: str, row, put, x, nf: int):
    """Revenue Build replica for a price-deck template: the stressed KPI x (1 + this scenario's stress) in every
    forecast year, the projected KPIs, segment growth and revenue, the reconciled total and its growth (and EBITDA
    margin when the build has segment EBITDA). Returns per-year cell refs of growth and margin (or None)."""
    rb, n = ctx.drivers.revenue_build, ctx.n_act
    tpl, RB, c = rb.tpl, ctx.rows[S_RB], ctx.col
    rbq = q(S_RB)
    sk = tpl.stress_kpi
    ws_cell = lambda key, label: row(key, label)
    stress = {"base": "0", "bull": f"{rbq}!$B${RB['stress_bull']}", "bear": f"{rbq}!$B${RB['stress_bear']}"}[scen]
    ws.cell(row("rb_head", f"Revenue Build, {scen} price deck (stress x every forecast year)"), 1).font = \
        Font(bold=True, color=ctx.palette.dark)
    rbc = lambda key, i: f"{rbq}!{c(i)}{RB[key]}"
    loc = lambda key, i: x(key, i - n)  # forecast overall column i -> this block
    co_cells = lambda i: ({kpi.key: rbc('c_' + kpi.key, i) for kpi in tpl.company_kpis} if tpl.company_kpis else {})
    seg_rev: Dict[int, callable] = {}
    margin_cell: Dict[int, callable] = {}
    for j, s in enumerate(rb.segments):
        st = tpl.segment(s.kind)
        k = lambda key, j=j: f"s{j}_{key}"
        if s.kind is not None:  # not stressed: the build's own rows
            seg_rev[j] = lambda i, k=k: rbc(k("rev"), i)
            if rb.has_ebitda:
                margin_cell[j] = lambda i, k=k, mk=tpl.margin_kpi: rbc(k(mk), i)
            continue
        projected = [kpi for kpi in st.kpis if kpi.project is not None and kpi.key != "revenue_cr"]
        ws_cell(f"{scen}_{k(sk)}", f"  {s.name}: {tpl.kpi(sk).label.split(' (')[0]}, {scen}")
        for kpi in projected:
            ws_cell(f"{scen}_{k(kpi.key)}", f"  {s.name}: {kpi.label}")
        ws_cell(f"{scen}_{k('growth')}", f"  {s.name}: revenue growth")
        ws_cell(f"{scen}_{k('rev')}", f"  {s.name}: revenue (₹ Cr)")
        proj_keys = {kpi.key for kpi in projected}

        def cells(i, j=j, k=k, st=st, proj_keys=proj_keys):
            out = dict(co_cells(i))
            for kpi in st.kpis:
                if kpi.key == "revenue_cr":
                    continue
                if i >= n and (kpi.key in proj_keys or kpi.key == sk):
                    out[kpi.key] = loc(f"{scen}_{k(kpi.key)}", i)
                elif kpi.key == sk:
                    out[kpi.key] = rbc(k(sk + "_scen"), i)
                else:
                    out[kpi.key] = rbc(k(kpi.key), i)
            out["revenue_cr"] = loc(f"{scen}_{k('rev')}", i) if i >= n else rbc(k("rev"), i)
            return out

        for i in range(n, n + nf):
            t = i - n
            put(f"{scen}_{k(sk)}", t, f"={rbc(k(sk), i)}*(1+{stress})", F_EPS)
            for kpi in projected:
                put(f"{scen}_{k(kpi.key)}", t, "=" + kpi.excel_project(cells(i), cells(i - 1)), F_EPS)
            put(f"{scen}_{k('growth')}", t, "=" + st.excel_growth(cells(i), cells(i - 1)), F_PCT)
            prev = loc(f"{scen}_{k('rev')}", i - 1) if i > n else rbc(k("rev"), i - 1)
            put(f"{scen}_{k('rev')}", t, f"={prev}*(1+{loc(f'{scen}_' + k('growth'), i)})")
        seg_rev[j] = lambda i, k=k: loc(f"{scen}_{k('rev')}", i)
        if rb.has_ebitda:
            mk = tpl.margin_kpi
            margin_cell[j] = (lambda i, k=k, mk=mk: loc(f"{scen}_{k(mk)}", i)) if mk in proj_keys else \
                (lambda i, k=k, mk=mk: rbc(k(mk), i))
    base_i = {y: i for i, y in enumerate(ctx.fin.years)}[rb.base_year]
    rr = f"{rbq}!${c(base_i)}${RB['recon_pct']}"
    ws_cell(f"{scen}_cons", "  Revenue, reconciled to reported (₹ Cr)")
    ws_cell(f"{scen}_cons_growth", "  Revenue growth (to the drivers)")
    for i in range(n, n + nf):
        t = i - n
        tot = "(" + "+".join(seg_rev[j](i) for j in range(len(rb.segments))) + ")"
        put(f"{scen}_cons", t, f"={tot}*(1+{rr})")
        prev = loc(f"{scen}_cons", i - 1) if i > n else rbc("cons", i - 1)
        put(f"{scen}_cons_growth", t, f"={loc(f'{scen}_cons', i)}/{prev}-1", F_PCT)
    growth = [loc(f"{scen}_cons_growth", i) for i in range(n, n + nf)]
    margin = None
    if rb.has_ebitda:
        er = f"{rbq}!${c(base_i)}${RB['elim_pct']}"
        ws_cell(f"{scen}_cons_margin", "  EBITDA margin (segments + eliminations)")
        margin = []
        for i in range(n, n + nf):
            seg_e = "(" + "+".join(f"{seg_rev[j](i)}*{margin_cell[j](i)}" for j in range(len(rb.segments))) + ")"
            put(f"{scen}_cons_margin", i - n, f"={seg_e}*(1+{er})/{loc(f'{scen}_cons', i)}", F_PCT)
            margin.append(loc(f"{scen}_cons_margin", i))
    return growth, margin


def _write_sotp(ws, ctx: Ctx, scen: str, row, put, C, rows):
    """Linked SOTP of the scenario, as Valuation Summary section 4: NTM segment EBITDA of the base-case build x
    (scenario NTM EBITDA / build NTM EBITDA) x the scenario multiple, stakes, eliminations at the EBITDA-weighted
    average multiple, net cash and the other adjustment. Returns the value-per-share cell."""
    from ..valuation import ELIM_SEGMENT

    v, n, D = ctx.val, ctx.n_act, ctx.drv
    VR, RB = ctx.rows[S_VAL], ctx.rows[S_RB]
    rbq, vs = q(S_RB), q(S_VAL)
    f1, f2 = ctx.col(n), ctx.col(n + 1)
    w_ = D["ntm_w"]
    ntm_rb = lambda key: f"({w_}*{rbq}!${f1}${RB[key]}+(1-{w_})*{rbq}!${f2}${RB[key]})"
    rb = ctx.drivers.revenue_build
    seg_idx = {s.name: j for j, s in enumerate(rb.segments)}
    segs = [s for s in v.sotp if s["segment"] != ELIM_SEGMENT]
    s0 = VR["sotp_ev"] - len(v.sotp)  # first segment row of the SOTP table
    m0 = VR["sotp_stress"] + 2  # first scenario-multiple row
    mc = SOTP_COL[scen]
    row("sotp_k", "SOTP scale: NTM EBITDA / base-case build NTM EBITDA")
    put("sotp_k", 0, f"={C('ntm_ebitda')}/{ntm_rb('cons_ebitda')}", '0.0000')
    ev_terms, e_terms, attr_terms = [], [], []
    for i, s in enumerate(segs):
        key = f"sotp_{i}"
        row(key, f"  {s['segment']}: NTM EBITDA x multiple x stake (₹ Cr)")
        j = seg_idx[s["build_segment"]]
        e = f"{ntm_rb(f's{j}_ebitda')}*{C('sotp_k')}"
        mult = f"{vs}!${mc}${m0 + i}"
        stake = f"{vs}!$E${s0 + v.sotp.index(s)}"
        put(key, 0, f"={e}*{mult}*{stake}")
        e_terms.append(e)
        ev_terms.append(f"{e}*{mult}")
        attr_terms.append(C(key))
    row("sotp_elim", "  Eliminations / unallocated at the EBITDA-weighted average multiple (₹ Cr)")
    seg_e = "(" + "+".join(e_terms) + ")"
    avg = f"({'+'.join(ev_terms)})/{seg_e}"
    put("sotp_elim", 0, f"=({ntm_rb('cons_ebitda')}*{C('sotp_k')}-{seg_e})*{avg}")
    row("sotp_value", "Sum of the parts (₹) = (attributable EV + net cash - other adjustment) / shares", True)
    put("sotp_value", 0, f"=({'+'.join(attr_terms)}+{C('sotp_elim')}+{vs}!$G${VR['sotp_cash']}"
                         f"-{vs}!$G${VR['sotp_adj']})/{D['shares']}", F_RS, bold=True)
    return C("sotp_value")
