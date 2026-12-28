"""Capital Allocation sheet: operating leverage (all years) and the uses of cash from operations (reported years) as
live formulas on the Income Statement, Ratios and Cash Flow sheets; definitions in ``equity_agent.ratios``
(``operating_leverage``) and ``equity_agent.capital_allocation``. tests/test_capital_allocation_sheet.py checks every
cell against the Python values."""
from __future__ import annotations

from openpyxl.styles import Font

from .. import capital_allocation as ca
from ..ratios import OPERATING_LEVERAGE_LABELS, OPERATING_LEVERAGE_NOTES
from .base import (F_NUM, F_PCT, F_X, S_CAP, S_CF, S_IS, S_RAT, S_SCORES, Ctx, _comment, _head_row, _label, _layout,
                   _period_header, _put, _section, _title, _write_row, q)

OL_KEYS = tuple(OPERATING_LEVERAGE_LABELS)
USE_ROWS = ("cfo", "capex", "acquisitions", "investments_purchased", "investments_sold", "net_investments",
            "other_investing", "dividends", "lease_principal", "repayment", "proceeds_from_borrowings",
            "net_debt_repaid", "interest_paid", "equity_raised", "other_financing", "net_change_in_cash")
CAP_KEYS = ([("h_ol",), *OL_KEYS, None, ("h_uses",), *USE_ROWS, "identity", None,
             ("h_share",), *[f"share_{k}" for k in ca.USE_KEYS], "share_total", None,
             ("h_win",), "win_first", "win_last", "win_head", "win_cfo", *[f"win_{k}" for k in ca.USE_KEYS],
             "win_nopat_first", "win_nopat_last", "win_ic_first", "win_ic_last", "win_roiic"])
IDENTITY_LABEL = "Check: CFO - sum of uses (0)"
SHARE_TOTAL_LABEL = "Total of the shares of CFO (100%)"


def share_label(key: str) -> str:
    return f"{ca.SHORT_LABELS[key]}, share of CFO"


def window_label(key: str) -> str:
    return f"{ca.SHORT_LABELS[key]}, window total"

WINDOW_LABELS = {"win_first": "Window start (fiscal year)", "win_last": "Window end (fiscal year)",
                 "win_nopat_first": "NOPAT, window start (Ratios)", "win_nopat_last": "NOPAT, window end (Ratios)",
                 "win_ic_first": "Invested capital, window start (Ratios)",
                 "win_ic_last": "Invested capital, window end (Ratios)",
                 "win_roiic": "ROIIC over the window (delta NOPAT / delta IC)"}


def write_capital_allocation(wb, ctx: Ctx):
    """Capital Allocation sheet (after Scores). Block 1: operating leverage, every year; block 2: uses of CFO,
    reported years only (forecast cells n/a), the five new reported lines as blue values, residuals, net change in
    cash and the identity check (= 0) as formulas; block 3: shares of CFO; block 4: the window totals, shares and
    ROIIC, with the window start and end years in fixed cells."""
    fin, L = ctx.fin, ctx.fin.lines
    ws = wb.create_sheet(S_CAP, index=wb.sheetnames.index(S_SCORES) + 1)
    _title(ws, f"{fin.name} - Operating leverage and capital allocation",
           "Operating leverage on the Income Statement and Ratios (every year); uses of cash from operations from the "
           "reported cash-flow lines (reported years only; uses are outflows shown positive, so they sum to CFO). "
           "Buybacks sit in other financing (Screener has no buyback line).", ctx.palette)
    _period_header(ws, ctx)
    ctx.rows[S_CAP] = R = _layout(CAP_KEYS)
    pal, c, n_act, n_all = ctx.palette, ctx.col, ctx.n_act, ctx.n_all
    x = lambda sheet, key, i: f"{q(sheet)}!{c(i)}{ctx.r(sheet, key)}"
    me = lambda key, i: f"{c(i)}{R[key]}"
    num = lambda ref: f"ISNUMBER({ref})"
    NA = '"n/a"'

    # ---- operating leverage --------------------------------------------- #
    _section(ws, R["h_ol"], "Operating leverage (operating EBIT = EBITDA - depreciation; NOPAT and invested capital "
                            "from Ratios)", pal, n_all)

    def ol(key, f, fmt, first=1):
        _write_row(ws, ctx, S_CAP, key, OPERATING_LEVERAGE_LABELS[key], lambda i: "n/a" if i < first else f(i),
                   lambda i: f(i), fmt=fmt)
        ws.cell(R[key], 1).comment = _comment(OPERATING_LEVERAGE_NOTES[key])

    def grow(sheet, key):
        return lambda i: (f"=IF({x(sheet, key, i - 1)}>0,{x(sheet, key, i)}/{x(sheet, key, i - 1)}-1,{NA})")

    ol("sales_growth", grow(S_IS, "sales"), F_PCT)
    ol("ebit_growth", grow(S_RAT, "ebit_operating"), F_PCT)
    ol("dol", lambda i: (f"=IF(AND({num(me('sales_growth', i))},{num(me('ebit_growth', i))}),"
                         f"IF({me('sales_growth', i)}<>0,{me('ebit_growth', i)}/{me('sales_growth', i)},{NA}),{NA})"),
       F_X)
    ds = lambda i: f"({x(S_IS, 'sales', i)}-{x(S_IS, 'sales', i - 1)})"
    ol("incremental_ebitda_margin",
       lambda i: f"=IF({ds(i)}<>0,({x(S_IS, 'ebitda', i)}-{x(S_IS, 'ebitda', i - 1)})/{ds(i)},{NA})", F_PCT)
    nop, ic = (lambda i: x(S_RAT, "nopat", i)), (lambda i: x(S_RAT, "invested_capital", i))
    ol("roiic_3y", lambda i: (f"=IF(AND({num(nop(i))},{num(nop(i - 3))}),IF({ic(i)}-{ic(i - 3)}>0,"
                              f"({nop(i)}-{nop(i - 3)})/({ic(i)}-{ic(i - 3)}),{NA}),{NA})"), F_PCT, first=3)

    # ---- uses of CFO ---------------------------------------------------- #
    _section(ws, R["h_uses"], "Uses of cash from operations (₹ Cr; reported years; blue = reported Screener "
                              "cash-flow line)", pal, n_all)
    CF = lambda key: (lambda i: x(S_CF, key, i))
    fc_na = lambda i: "n/a"

    def use(key, actual, bold=False, top=False):
        _write_row(ws, ctx, S_CAP, key, ca.ROW_LABELS[key], actual, fc_na, fmt=F_NUM, bold=bold, top_border=top)

    use("cfo", lambda i: f"={CF('cfo')(i)}", bold=True)
    use("capex", lambda i: f"=-{CF('capex')(i)}")
    use("acquisitions", list(L["acquisitions"]))
    use("investments_purchased", list(L["investments_purchased"]))
    use("investments_sold", list(L["investments_sold"]))
    use("net_investments", lambda i: f"={me('investments_purchased', i)}-{me('investments_sold', i)}")
    use("other_investing", lambda i: (f"=-{CF('cfi')(i)}-{me('capex', i)}-{me('acquisitions', i)}"
                                      f"-{me('net_investments', i)}"))
    use("dividends", lambda i: f"=-{CF('dividends')(i)}")
    use("lease_principal", lambda i: f"=-{CF('lease_repaid')(i)}")
    use("repayment", lambda i: f"={CF('memo_repayment')(i)}")
    use("proceeds_from_borrowings", list(L["proceeds_from_borrowings"]))
    use("net_debt_repaid", lambda i: f"={me('repayment', i)}-{me('proceeds_from_borrowings', i)}")
    use("interest_paid", list(L["interest_paid_fin"]))
    use("equity_raised", lambda i: f"=-{CF('memo_proceeds')(i)}")
    use("other_financing", lambda i: (f"=-{CF('cff')(i)}-{me('dividends', i)}-{me('lease_principal', i)}"
                                      f"-{me('net_debt_repaid', i)}-{me('interest_paid', i)}-{me('equity_raised', i)}"))
    use("net_change_in_cash", lambda i: f"={CF('cfo')(i)}+{CF('cfi')(i)}+{CF('cff')(i)}", top=True)
    _write_row(ws, ctx, S_CAP, "identity", IDENTITY_LABEL,
               lambda i: f"={me('cfo', i)}-(" + "+".join(me(k, i) for k in ca.USE_KEYS) + ")", fc_na,
               fmt='#,##0.0;-#,##0.0;0.0')

    # ---- shares of CFO -------------------------------------------------- #
    _section(ws, R["h_share"], "Share of cash from operations (n/a when CFO is not positive)", pal, n_all)
    for k in ca.USE_KEYS:
        _write_row(ws, ctx, S_CAP, f"share_{k}", share_label(k),
                   lambda i, k=k: f"=IF({me('cfo', i)}>0,{me(k, i)}/{me('cfo', i)},{NA})", fc_na, fmt=F_PCT)
    first, last = f"share_{ca.USE_KEYS[0]}", f"share_{ca.USE_KEYS[-1]}"
    _write_row(ws, ctx, S_CAP, "share_total", SHARE_TOTAL_LABEL,
               lambda i: f"=IF({me('cfo', i)}>0,SUM({me(first, i)}:{me(last, i)}),{NA})", fc_na, fmt=F_PCT,
               bold=True, top_border=True)

    # ---- window --------------------------------------------------------- #
    _section(ws, R["h_win"], f"Cumulative window: the last {ca.WINDOW_YEARS} reported years (presentation window, "
                             "module constant)", pal, n_all)
    for key, year in (("win_first", fin.years[ca.window_start(n_act)]), ("win_last", fin.years[-1])):
        _label(ws, R[key], 1, WINDOW_LABELS[key])
        _put(ws, R[key], 2, int(year), "0")
    _head_row(ws, R["win_head"], ["₹ Cr", "Total", "Share of CFO"], pal)
    a0, a1 = c(0), c(n_act - 1)
    yrs = f"${a0}$4:${a1}$4"
    fy, ly = f"$B${R['win_first']}", f"$B${R['win_last']}"
    span = lambda row: (f"=SUMIFS(${a0}${row}:${a1}${row},{yrs},\">=\"&{fy},{yrs},\"<=\"&{ly})")
    tot_cfo = f"$B${R['win_cfo']}"
    for key, src in (("win_cfo", "cfo"), *[(f"win_{k}", k) for k in ca.USE_KEYS]):
        _label(ws, R[key], 1, window_label(src)).font = Font(bold=src == "cfo")
        _put(ws, R[key], 2, span(R[src]), F_NUM, bold=src == "cfo")
        if src != "cfo":
            _put(ws, R[key], 3, f"=IF({tot_cfo}>0,B{R[key]}/{tot_cfo},{NA})", F_PCT)

    def pick(key, year):
        row = ctx.r(S_RAT, key)
        return f"=INDEX({q(S_RAT)}!${a0}${row}:${a1}${row},MATCH({year},{yrs},0))"
    for key, src, yr in (("win_nopat_first", "nopat", fy), ("win_nopat_last", "nopat", ly),
                         ("win_ic_first", "invested_capital", fy), ("win_ic_last", "invested_capital", ly)):
        _label(ws, R[key], 1, WINDOW_LABELS[key])
        _put(ws, R[key], 2, pick(src, yr), F_NUM)
    b = lambda key: f"$B${R[key]}"
    _label(ws, R["win_roiic"], 1, WINDOW_LABELS["win_roiic"]).font = Font(bold=True)
    _put(ws, R["win_roiic"], 2,
         (f"=IF(AND({num(b('win_nopat_first'))},{num(b('win_nopat_last'))}),IF({b('win_ic_last')}-"
          f"{b('win_ic_first')}>0,({b('win_nopat_last')}-{b('win_nopat_first')})/({b('win_ic_last')}-"
          f"{b('win_ic_first')}),{NA}),{NA})"), F_PCT, bold=True)
    ws.sheet_view.showGridLines = False
