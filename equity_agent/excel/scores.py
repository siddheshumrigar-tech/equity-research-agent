"""Scores sheet: the composite financial-health scores of ``equity_agent.scores`` (Altman, Piotroski, Beneish,
Ohlson, Sloan, Montier, Graham number, Greenblatt Magic Formula) with every component, by reported year, as live
formulas on the statement sheets, Ratios and Drivers. Coefficients and cut-offs sit in a constants block at the
bottom; tests/test_scores_sheet.py checks every cell against the Python series."""
from __future__ import annotations

from typing import Dict, List, Tuple

from openpyxl.styles import Font

from .. import scores as sc
from .base import (F_EPS, F_NUM, F_PCT, F_X, S_BS, S_CF, S_IS, S_PPE, S_RAT, S_SCORES, S_WC, Ctx, _label, _layout,
                   _period_header, _put, _section, _title, _write_row, q)

F_RATIO = "0.000"
F_FLAG = "0"
F_TEXT = "General"
F_SHARES = "#,##0.00"
F_COEF = "0.0000"

BENEISH_VARS = ("dsri", "gmi", "aqi", "sgi", "depi", "sgai", "lvgi", "tata")
OHLSON_VARS = ("size", "tlta", "wcta", "clca", "oeneg", "nita", "futl", "intwo", "chin")

# Constants block (column A label, column B value); tests/test_scores_sheet.py checks the values
CONST_LABELS: Dict[str, str] = {
    **{f"k_alt_x{j}": f"Altman coefficient on X{j}" for j in range(1, 6)},
    "k_alt_safe": "Altman safe zone: score above",
    "k_alt_distress": "Altman distress zone: score below",
    "k_pio_strong": "Piotroski strong: F-Score at least",
    "k_pio_weak": "Piotroski weak: F-Score at most",
    "k_ben_const": "Beneish constant",
    **{f"k_ben_{v}": f"Beneish coefficient on {v.upper()}" for v in BENEISH_VARS},
    "k_ben_manip": "Beneish likely manipulator: M above",
    "k_ben_unlikely": "Beneish unlikely manipulator: M at most",
    "k_ohl_const": "Ohlson constant",
    **{f"k_ohl_{v}": f"Ohlson coefficient on {v.upper()}" for v in OHLSON_VARS},
    "k_ohl_usd_inr": "Ohlson size: USD/INR (config scores.ohlson.usd_inr)",
    "k_ohl_index": "Ohlson size: US GDP price-level index, 1968 = 100",
    "k_ohl_elev": "Ohlson elevated: probability at least",
    "k_ohl_high": "Ohlson high: probability at least",
    "k_slo_safe": "Sloan safe: |accruals ratio| at most",
    "k_slo_danger": "Sloan danger: accruals ratio above",
    "k_mon_days": "Montier C2-C4 day floor: rise of at least (days)",
    "k_mon_growth": "Montier C6: total asset growth above",
    "k_mon_mod": "Montier moderate: C-Score at least",
    "k_mon_high": "Montier high: C-Score at least",
    "k_gra_mult": "Graham number multiple (P/E 15 x P/B 1.5)",
    "k_gsec": "10Y G-sec yield (config gsec_10y_yield)",
}


def constant_values(ctx: Ctx, variant: str) -> List[Tuple[str, object, str]]:
    """(key, value, number format) of the constants block for an Altman variant; "n/a" for a missing market input."""
    cut = ctx.cfg["scores"]
    alt, oh = cut["altman"], cut["ohlson"]
    coef = sc.ALTMAN_Z if variant == "z" else sc.ALTMAN_Z2
    pre = "z" if variant == "z" else "z2"
    num = lambda v: "n/a" if v is None else float(v)
    out = [(f"k_alt_x{j}", float(w), F_COEF) for j, w in enumerate(coef, 1)]
    out += [("k_alt_safe", float(alt[f"{pre}_safe"]), F_EPS), ("k_alt_distress", float(alt[f"{pre}_distress"]), F_EPS),
            ("k_pio_strong", float(cut["piotroski"]["strong_min"]), F_FLAG),
            ("k_pio_weak", float(cut["piotroski"]["weak_max"]), F_FLAG),
            ("k_ben_const", sc.BENEISH["const"], F_COEF)]
    out += [(f"k_ben_{v}", sc.BENEISH[v], F_COEF) for v in BENEISH_VARS]
    out += [("k_ben_manip", float(cut["beneish"]["manipulator_above"]), F_EPS),
            ("k_ben_unlikely", float(cut["beneish"]["unlikely_max"]), F_EPS),
            ("k_ohl_const", sc.OHLSON["const"], F_COEF)]
    out += [(f"k_ohl_{v}", sc.OHLSON[v], F_COEF) for v in OHLSON_VARS]
    out += [("k_ohl_usd_inr", num(oh.get("usd_inr")), F_COEF), ("k_ohl_index", num(oh.get("price_level_index")), F_EPS),
            ("k_ohl_elev", float(oh["elevated_p"]), F_PCT), ("k_ohl_high", float(oh["high_p"]), F_PCT),
            ("k_slo_safe", float(cut["sloan"]["safe_abs"]), F_PCT),
            ("k_slo_danger", float(cut["sloan"]["danger_abs"]), F_PCT),
            ("k_mon_days", float(cut["montier"]["min_rise_days"]), F_EPS),
            ("k_mon_growth", float(sc.MONTIER_ASSET_GROWTH), F_PCT),
            ("k_mon_mod", float(cut["montier"]["moderate_min"]), F_FLAG),
            ("k_mon_high", float(cut["montier"]["high_min"]), F_FLAG),
            ("k_gra_mult", float(sc.GRAHAM_MULTIPLE), F_EPS),
            ("k_gsec", num(ctx.cfg.get("gsec_10y_yield")), F_PCT)]
    return out


def _keys(variant: str, consts: List[str]) -> list:
    alt = [f"alt_x{j}" for j in range(1, 6 if variant == "z" else 5)]
    return (["variant", None, ("h_shared",), *sc.SHARED_KEYS, None,
             ("h_alt",), *alt, "alt_z", "alt_zone", None,
             ("h_pio",), *[f"pio_t{j}" for j in range(1, 10)], "pio_f", "pio_zone", None,
             ("h_ben",), *[f"ben_{v}" for v in BENEISH_VARS], "ben_m", "ben_zone", None,
             ("h_ohl",), *[f"ohl_{v}" for v in OHLSON_VARS], "ohl_o", "ohl_p", "ohl_zone", None,
             ("h_slo",), "slo_accruals", "slo_ratio", "slo_zone", None,
             ("h_mon",), *[f"mon_t{j}" for j in range(1, 7)], "mon_c", "mon_zone", None,
             ("h_gra",), "gra_eps", "gra_bvps", "gra_number", "gra_price_ratio", "gra_zone", None,
             ("h_grb",), "grb_ebit", "grb_ic", "grb_roc", "grb_ey", "grb_zone", None,
             ("h_const",), *consts])


def write_scores(wb, ctx: Ctx):
    """Scores sheet (after Ratios), reported years only. Same n/a rules as ``equity_agent.scores``: a guarded
    division gives "n/a" when the denominator is not positive, a score with any n/a component is "n/a", every score
    is "n/a" in the first reported year, cash-flow tests are "n/a" in a year without a reported cash flow."""
    fin, D = ctx.fin, ctx.drv
    variant, reason = sc.altman_variant(fin)
    consts = constant_values(ctx, variant)
    ws = wb.create_sheet(S_SCORES, index=wb.sheetnames.index(S_RAT) + 1)
    _title(ws, f"{fin.name} - Financial health scores",
           f"Composite scores on reported figures (reported years only). {sc.VARIANT_LABELS[variant]}: {reason}. "
           "n/a where an input is missing or a denominator is not positive, in the first reported year (Piotroski "
           "also the second) and for cash-flow tests in a year without a reported cash flow statement.", ctx.palette)
    _period_header(ws, ctx, n_cols=ctx.n_act)
    ctx.rows[S_SCORES] = R = _layout(_keys(variant, [k for k, _, _ in consts]))
    lab = sc.row_labels(variant)
    pal, n, c = ctx.palette, ctx.n_act, ctx.col

    x = lambda sheet, key, i: f"{q(sheet)}!{c(i)}{ctx.r(sheet, key)}"
    IS = lambda key, i: x(S_IS, key, i)
    BS = lambda key, i: x(S_BS, key, i)
    CF = lambda key, i: x(S_CF, key, i)
    RAT = lambda key, i: x(S_RAT, key, i)
    me = lambda key, i: f"{c(i)}{R[key]}"
    K = lambda key: f"$B${R[key]}"
    num = lambda ref: f"ISNUMBER({ref})"
    NA = '"n/a"'

    def row(key, f, fmt, shared=False, bold=False):
        fn = f if shared else (lambda i: "n/a" if i == 0 else f(i))
        _write_row(ws, ctx, S_SCORES, key, lab[key], fn, None, fmt=fmt, bold=bold)

    def rose(cur, prev, conds=None, op=">"):
        """1 when cur `op` prev; conds guard the inputs (n/a otherwise)."""
        test = f"IF({cur}{op}{prev},1,0)"
        return f"=IF(AND({','.join(conds)}),{test},{NA})" if conds else f"={test}"

    def index(num_t, den_t, num_p, den_p, inverse=False):
        """(num/den)_t / (num/den)_t-1 (inverse: prior / current); n/a unless both bases and the divisor are > 0."""
        a, b = f"{num_t}/{den_t}", f"{num_p}/{den_p}"
        top, bot = (b, a) if inverse else (a, b)
        return f"=IF(AND({den_t}>0,{den_p}>0),IF({bot}>0,({top})/({bot}),{NA}),{NA})"

    def zone3(key, src, hi_txt, mid_txt, lo_txt, hi_test, lo_test):
        s = lambda i: me(src, i)
        row(key, lambda i: (f'=IF({num(s(i))},IF({hi_test(s(i))},"{hi_txt}",IF({lo_test(s(i))},"{lo_txt}",'
                            f'"{mid_txt}")),{NA})'), F_TEXT)

    def total(key, first, last, k, expr, fmt, bold=True):
        row(key, lambda i: f"=IF(COUNT({me(first, i)}:{me(last, i)})={k},{expr(i)},{NA})", fmt, bold=bold)

    # ---- classification ------------------------------------------------- #
    _label(ws, R["variant"], 1, "Altman version used").font = Font(bold=True)
    _put(ws, R["variant"], 2, f"{sc.VARIANT_LABELS[variant]}: {reason}")

    # ---- shared inputs -------------------------------------------------- #
    _section(ws, R["h_shared"], "Inputs (Balance Sheet approximations; total liabilities = total assets - equity - "
                                "minority interest)", pal, n)
    row("ta", lambda i: f"={BS('total_assets', i)}", F_NUM, shared=True)
    row("tl", lambda i: f"={me('ta', i)}-{BS('total_equity', i)}-{BS('minority_interest', i)}", F_NUM, shared=True)
    row("ca", lambda i: f"={BS('current_assets', i)}", F_NUM, shared=True)
    row("cl", lambda i: f"={BS('current_liabilities', i)}", F_NUM, shared=True)
    row("wc", lambda i: f"={me('ca', i)}-{me('cl', i)}", F_NUM, shared=True)
    row("cf_reported", lambda i: f"=IF(AND({CF('cfo', i)}=0,{CF('cfi', i)}=0,{CF('cff', i)}=0),0,1)", F_FLAG,
        shared=True)
    _write_row(ws, ctx, S_SCORES, "ye_price", lab["ye_price"], sc.year_end_prices(fin, ctx.md), None, fmt=F_EPS)

    def shares(i):
        at, ep = IS("profit_attributable", i), IS("eps", i)
        ratio = f"({at}/{ep})/{D['shares']}"
        return (f"=IF(AND({ep}>0,{at}>0),IF(AND({ratio}>{D['share_lo']},{ratio}<{D['share_hi']}),{at}/{ep},"
                f"{D['shares']}),{D['shares']})")
    row("ye_shares", shares, F_SHARES, shared=True)
    row("mve", lambda i: f"=IF({num(me('ye_price', i))},{me('ye_price', i)}*{me('ye_shares', i)},{NA})", F_NUM,
        shared=True)
    row("soft_assets", lambda i: f"={BS('other_ca', i)}+{BS('loans_advances', i)}", F_NUM, shared=True)
    ta, tl, ca, cl = (lambda i: me("ta", i)), (lambda i: me("tl", i)), (lambda i: me("ca", i)), (lambda i: me("cl", i))
    cfr = lambda i: f"{me('cf_reported', i)}=1"
    on_ta = lambda expr: (lambda i: f"=IF({ta(i)}>0,({expr(i)})/{ta(i)},{NA})")

    # ---- Altman --------------------------------------------------------- #
    _section(ws, R["h_alt"], sc.VARIANT_LABELS[variant], pal, n)
    row("alt_x1", on_ta(lambda i: me("wc", i)), F_RATIO)
    row("alt_x2", on_ta(lambda i: BS("reserves", i)), F_RATIO)
    row("alt_x3", on_ta(lambda i: f"{IS('pbt', i)}+{IS('interest', i)}"), F_RATIO)
    if variant == "z":
        row("alt_x4", lambda i: (f"=IF(AND({num(me('mve', i))},{tl(i)}>0),{me('mve', i)}/{tl(i)},{NA})"), F_RATIO)
        row("alt_x5", on_ta(lambda i: IS("sales", i)), F_RATIO)
        xs = [f"alt_x{j}" for j in range(1, 6)]
    else:
        row("alt_x4", lambda i: f"=IF({tl(i)}>0,{BS('total_equity', i)}/{tl(i)},{NA})", F_RATIO)
        xs = [f"alt_x{j}" for j in range(1, 5)]
    total("alt_z", xs[0], xs[-1], len(xs), lambda i: "+".join(f"{K('k_' + k)}*{me(k, i)}" for k in xs), F_EPS)
    zone3("alt_zone", "alt_z", "Safe", "Grey", "Distress", lambda s: f"{s}>{K('k_alt_safe')}",
          lambda s: f"{s}<{K('k_alt_distress')}")

    # ---- Piotroski ------------------------------------------------------ #
    _section(ws, R["h_pio"], "Piotroski F-Score (nine tests, 1 = pass)", pal, n)
    p = lambda i: i - 1
    row("pio_t1", lambda i: f"=IF({IS('net_profit', i)}>0,1,0)", F_FLAG)
    row("pio_t2", lambda i: f"=IF({cfr(i)},IF({CF('cfo', i)}>0,1,0),{NA})", F_FLAG)
    row("pio_t3", lambda i: rose(BS("roa", i), BS("roa", p(i)), [num(BS("roa", i)), num(BS("roa", p(i)))]), F_FLAG)
    row("pio_t4", lambda i: f"=IF({cfr(i)},IF({CF('cfo', i)}>{IS('net_profit', i)},1,0),{NA})", F_FLAG)
    row("pio_t5", lambda i: rose(f"{BS('borrowings', i)}/{ta(i)}", f"{BS('borrowings', p(i))}/{ta(p(i))}",
                                 [f"{ta(i)}>0", f"{ta(p(i))}>0"], op="<="), F_FLAG)
    row("pio_t6", lambda i: rose(f"{ca(i)}/{cl(i)}", f"{ca(p(i))}/{cl(p(i))}", [f"{cl(i)}>0", f"{cl(p(i))}>0"]),
        F_FLAG)
    row("pio_t7", lambda i: f"=IF({cfr(i)},IF({CF('memo_proceeds', i)}<=0,1,0),{NA})", F_FLAG)
    gm = lambda i: f"{IS('gross_profit', i)}/{IS('sales', i)}"
    row("pio_t8", lambda i: rose(gm(i), gm(p(i)), [f"{IS('sales', i)}>0", f"{IS('sales', p(i))}>0"]), F_FLAG)
    row("pio_t9", lambda i: rose(RAT("asset_turnover", i), RAT("asset_turnover", p(i)),
                                 [num(RAT("asset_turnover", i)), num(RAT("asset_turnover", p(i)))]), F_FLAG)
    total("pio_f", "pio_t1", "pio_t9", 9, lambda i: f"SUM({me('pio_t1', i)}:{me('pio_t9', i)})", F_FLAG)
    zone3("pio_zone", "pio_f", "Strong", "Neutral", "Weak", lambda s: f"{s}>={K('k_pio_strong')}",
          lambda s: f"{s}<={K('k_pio_weak')}")

    # ---- Beneish -------------------------------------------------------- #
    _section(ws, R["h_ben"], "Beneish M-Score (8 variables)", pal, n)
    sal = lambda i: IS("sales", i)
    row("ben_dsri", lambda i: index(BS("receivables", i), sal(i), BS("receivables", p(i)), sal(p(i))), F_RATIO)
    row("ben_gmi", lambda i: index(IS("gross_profit", i), sal(i), IS("gross_profit", p(i)), sal(p(i)), inverse=True),
        F_RATIO)
    row("ben_aqi", lambda i: index(me("soft_assets", i), ta(i), me("soft_assets", p(i)), ta(p(i))), F_RATIO)
    row("ben_sgi", lambda i: f"=IF({sal(p(i))}>0,{sal(i)}/{sal(p(i))},{NA})", F_RATIO)
    dn = lambda i: f"({IS('depreciation', i)}+{BS('fixed_assets', i)})"
    row("ben_depi", lambda i: index(IS("depreciation", i), dn(i), IS("depreciation", p(i)), dn(p(i)), inverse=True),
        F_RATIO)
    row("ben_sgai", lambda i: index(IS("opex", i), sal(i), IS("opex", p(i)), sal(p(i))), F_RATIO)
    lv = lambda i: f"({BS('borrowings', i)}+{BS('trade_payables', i)}+{BS('other_liab', i)})"
    row("ben_lvgi", lambda i: index(lv(i), ta(i), lv(p(i)), ta(p(i))), F_RATIO)
    row("ben_tata", lambda i: (f"=IF({cfr(i)},IF({ta(i)}>0,({IS('net_profit', i)}-{CF('cfo', i)})/{ta(i)},{NA}),"
                               f"{NA})"), F_RATIO)
    total("ben_m", "ben_dsri", "ben_tata", 8,
          lambda i: K("k_ben_const") + "".join(f"+{K('k_ben_' + v)}*{me('ben_' + v, i)}" for v in BENEISH_VARS), F_EPS)
    zone3("ben_zone", "ben_m", "Likely manipulator", "Grey", "Unlikely manipulator",
          lambda s: f"{s}>{K('k_ben_manip')}", lambda s: f"{s}<={K('k_ben_unlikely')}")

    # ---- Ohlson --------------------------------------------------------- #
    _section(ws, R["h_ohl"], "Ohlson O-Score (probability of bankruptcy)", pal, n)
    fx, idx = K("k_ohl_usd_inr"), K("k_ohl_index")
    npf, dep = (lambda i: IS("net_profit", i)), (lambda i: IS("depreciation", i))
    row("ohl_size", lambda i: (f"=IF(AND(N({fx})>0,N({idx})>0,{ta(i)}>0),LN({ta(i)}*10/{fx}/({idx}/100)),{NA})"),
        F_RATIO)
    row("ohl_tlta", on_ta(tl), F_RATIO)
    row("ohl_wcta", on_ta(lambda i: me("wc", i)), F_RATIO)
    row("ohl_clca", lambda i: f"=IF({ca(i)}>0,{cl(i)}/{ca(i)},{NA})", F_RATIO)
    row("ohl_oeneg", lambda i: f"=IF({tl(i)}>{ta(i)},1,0)", F_FLAG)
    row("ohl_nita", on_ta(npf), F_RATIO)
    row("ohl_futl", lambda i: f"=IF({tl(i)}>0,({npf(i)}+{dep(i)})/{tl(i)},{NA})", F_RATIO)
    row("ohl_intwo", lambda i: f"=IF(AND({npf(i)}<0,{npf(p(i))}<0),1,0)", F_FLAG)
    ab = lambda i: f"(ABS({npf(i)})+ABS({npf(p(i))}))"
    row("ohl_chin", lambda i: f"=IF({ab(i)}>0,({npf(i)}-{npf(p(i))})/{ab(i)},{NA})", F_RATIO)
    total("ohl_o", "ohl_size", "ohl_chin", 9,
          lambda i: K("k_ohl_const") + "".join(f"+{K('k_ohl_' + v)}*{me('ohl_' + v, i)}" for v in OHLSON_VARS), F_EPS)
    row("ohl_p", lambda i: f"=IF({num(me('ohl_o', i))},EXP({me('ohl_o', i)})/(1+EXP({me('ohl_o', i)})),{NA})", F_PCT,
        bold=True)
    zone3("ohl_zone", "ohl_p", "High", "Elevated", "Low", lambda s: f"{s}>={K('k_ohl_high')}",
          lambda s: f"{s}<{K('k_ohl_elev')}")

    # ---- Sloan ---------------------------------------------------------- #
    _section(ws, R["h_slo"], "Sloan accruals ratio (balance sheet)", pal, n)
    nca = lambda i: f"({ca(i)}-{BS('cash', i)})"
    ncl = lambda i: f"({cl(i)}-{BS('st_borrowings', i)})"
    row("slo_accruals", lambda i: f"=({nca(i)}-{nca(p(i))})-({ncl(i)}-{ncl(p(i))})-{dep(i)}", F_NUM)
    avg_ta = lambda i: f"({ta(i)}+{ta(p(i))})/2"
    row("slo_ratio", lambda i: f"=IF({avg_ta(i)}>0,{me('slo_accruals', i)}/({avg_ta(i)}),{NA})", F_PCT, bold=True)
    sr = lambda i: me("slo_ratio", i)
    row("slo_zone", lambda i: (f'=IF({num(sr(i))},IF({sr(i)}>{K("k_slo_danger")},"Danger",IF({sr(i)}>'
                               f'{K("k_slo_safe")},"Warning",IF({sr(i)}<(-{K("k_slo_safe")}),"Cash-backed","Safe"))),'
                               f'{NA})'), F_TEXT)

    # ---- Montier -------------------------------------------------------- #
    _section(ws, R["h_mon"], "Montier C-Score (six warning signs, 1 = warning; C2-C4 count a rise of at least the "
                             "day floor below)", pal, n)
    gap = lambda i: f"({npf(i)}-{CF('cfo', i)})"
    row("mon_t1", lambda i: rose(gap(i), gap(p(i)), [cfr(i), cfr(p(i))]), F_FLAG)
    floor = K("k_mon_days")
    for j, key in ((2, "dso"), (3, "dio")):
        w = lambda i, key=key: x(S_WC, key, i)
        row(f"mon_t{j}", lambda i, w=w: rose(f"{w(i)}-{w(p(i))}", floor, [num(w(i)), num(w(p(i)))], op=">="),
            F_FLAG)
    oas = lambda i: f"{BS('other_ca', i)}/{sal(i)}*365"
    row("mon_t4", lambda i: rose(f"{oas(i)}-{oas(p(i))}", floor, [f"{sal(i)}>0", f"{sal(p(i))}>0"], op=">="),
        F_FLAG)
    if fin.gross_block is not None:
        gb = lambda i: x(S_PPE, "gross_block", i)
        row("mon_t5", lambda i: rose(f"{dep(i)}/{gb(i)}", f"{dep(p(i))}/{gb(p(i))}", [f"{gb(i)}>0", f"{gb(p(i))}>0"],
                                     op="<"), F_FLAG)
    else:  # no gross block reported
        row("mon_t5", lambda i: "n/a", F_FLAG)
    row("mon_t6", lambda i: f"=IF({ta(p(i))}>0,IF({ta(i)}/{ta(p(i))}-1>{K('k_mon_growth')},1,0),{NA})", F_FLAG)
    total("mon_c", "mon_t1", "mon_t6", 6, lambda i: f"SUM({me('mon_t1', i)}:{me('mon_t6', i)})", F_FLAG)
    zone3("mon_zone", "mon_c", "High", "Moderate", "Low", lambda s: f"{s}>={K('k_mon_high')}",
          lambda s: f"{s}<{K('k_mon_mod')}")

    # ---- Graham number -------------------------------------------------- #
    _section(ws, R["h_gra"], "Graham number (at the current price)", pal, n)
    row("gra_eps", lambda i: f"={RAT('eps', i)}", F_EPS)
    row("gra_bvps", lambda i: f"={RAT('bvps', i)}", F_EPS)
    e, b = (lambda i: me("gra_eps", i)), (lambda i: me("gra_bvps", i))
    row("gra_number", lambda i: (f"=IF(AND({num(e(i))},{num(b(i))}),IF(AND({e(i)}>0,{b(i)}>0),"
                                 f"SQRT({K('k_gra_mult')}*{e(i)}*{b(i)}),{NA}),{NA})"), F_EPS, bold=True)
    g = lambda i: me("gra_number", i)
    row("gra_price_ratio", lambda i: f"=IF({num(g(i))},IF({g(i)}>0,{D['price']}/{g(i)},{NA}),{NA})", F_X)
    row("gra_zone", lambda i: (f'=IF({num(me("gra_price_ratio", i))},IF({me("gra_price_ratio", i)}<1,'
                               f'"Below Graham number","Above Graham number"),{NA})'), F_TEXT)

    # ---- Greenblatt Magic Formula --------------------------------------- #
    _section(ws, R["h_grb"], "Greenblatt Magic Formula (earnings yield at the current price)", pal, n)
    row("grb_ebit", lambda i: f"={RAT('ebit_operating', i)}", F_NUM)
    row("grb_ic", lambda i: f"={RAT('invested_capital', i)}", F_NUM)
    eb, ic = (lambda i: me("grb_ebit", i)), (lambda i: me("grb_ic", i))
    row("grb_roc", lambda i: f"=IF(AND({num(eb(i))},{num(ic(i))}),IF({ic(i)}>0,{eb(i)}/{ic(i)},{NA}),{NA})", F_PCT,
        bold=True)
    row("grb_ey", lambda i: f"={RAT('earnings_yield_cmp', i)}", F_PCT, bold=True)
    ey, gs = (lambda i: me("grb_ey", i)), K("k_gsec")
    row("grb_zone", lambda i: (f'=IF(AND({num(ey(i))},{num(gs)}),IF({ey(i)}>{gs},"EY above 10Y G-sec",'
                               f'"EY below 10Y G-sec"),{NA})'), F_TEXT)

    # ---- constants ------------------------------------------------------ #
    _section(ws, R["h_const"], "Coefficients and cut-offs (published values; cut-offs and market inputs from "
                               "config/market.json scores)", pal, n)
    for key, value, fmt in consts:
        _label(ws, R[key], 1, CONST_LABELS[key])
        _put(ws, R[key], 2, value, fmt)
    ws.sheet_view.showGridLines = False
