"""Technical view: price with 50/200-day averages, support / resistance, RSI(14), returns, computed commentary;
with extended technicals (industrial report) also Bollinger Bands, MACD, volatility, Sharpe and maximum drawdown."""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from reportlab.platypus import Paragraph

from ..common import R, pair
from ..layout import section_title
from ..styles import CONTENT_W, HALF_W, RS, data_table, fmt_num, fmt_pct, fmt_pp, fmt_signed

CHART_DAYS = 252
PERIODS = ("1M", "3M", "6M", "12M")


def _date(s: Optional[str]) -> str:
    if not s:
        return "n/a"
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").strftime("%d %b %Y")
    except ValueError:
        return str(s)


def _vs(price: float, level: Optional[float]) -> Optional[float]:
    """Price relative to a level: +5% = price 5% above it."""
    return price / level - 1 if level else None


def rsi_zone(v: Optional[float]) -> str:
    if v is None:
        return "not available"
    if v >= 70:
        return "overbought (70 or above)"
    if v <= 30:
        return "oversold (30 or below)"
    return "neutral (between 30 and 70)"


def technical_commentary(t) -> List[str]:
    """Plain statements computed from the indicators; no forecast and no judgement beyond the definitions."""
    last = t.last_close
    out = []
    if t.trend:
        s = f"<b>Trend.</b> {t.trend[0].upper()}{t.trend[1:]}."
    else:
        s = "<b>Trend.</b> Fewer than 200 sessions of history, so the long-term average is not available."
    parts = []
    for lab, lvl in (("50-day", t.sma50), ("200-day", t.sma200)):
        d = _vs(last, lvl)
        if d is not None:
            parts.append(f"{fmt_pct(abs(d))} {'above' if d >= 0 else 'below'} the {lab} average ({RS}{lvl:,.0f})")
    if parts:
        s += f" The close of {RS}{last:,.0f} on {_date(t.last_date)} is " + " and ".join(parts) + "."
    out.append(s)
    if t.last_cross:
        side = "above" if t.last_cross == "golden" else "below"
        out.append(f"<b>Moving-average cross.</b> The 50-day average last crossed {side} the 200-day average on "
                   f"{_date(t.last_cross_date)} (a {'golden' if side == 'above' else 'death'} cross).")
    elif t.sma200 is not None:
        out.append("<b>Moving-average cross.</b> No cross of the 50-day and 200-day averages in the history held.")
    if t.rsi14 is not None:
        out.append(f"<b>Momentum.</b> RSI(14) is {t.rsi14:.0f}, {rsi_zone(t.rsi14)}.")
    lv = []
    # one sign convention with the levels table: price vs level = price / level - 1
    if t.supports:
        lv.append(f"nearest support {RS}{t.supports[0]:,.0f} (price vs level {fmt_pct(_vs(last, t.supports[0]), 1, True)})")
    else:
        lv.append(f"no swing low below the price in the last year (52-week low {RS}{t.low_52w:,.0f})")
    if t.resistances:
        lv.append(f"nearest resistance {RS}{t.resistances[0]:,.0f} "
                  f"(price vs level {fmt_pct(_vs(last, t.resistances[0]), 1, True)})")
    else:
        lv.append(f"no swing high above the price in the last year (52-week high {RS}{t.high_52w:,.0f})")
    out.append("<b>Levels.</b> " + lv[0][0].upper() + lv[0][1:] + "; " + lv[1] + f". The stock is "
               f"{fmt_pct(abs(t.from_high))} below its 52-week high and {fmt_pct(t.from_low)} above its 52-week low.")
    a, rel = t.returns.get("12M"), t.relative.get("12M")
    if a is not None:
        s = f"<b>Relative performance.</b> 12-month return {fmt_pct(a, 1, True)}"
        if rel is not None:
            s += (f", {fmt_pp(abs(rel), 1, False)} {'ahead of' if rel >= 0 else 'behind'} the Nifty 50 "
                  f"({fmt_pct(a - rel, 1, True)})")
        out.append(s + ".")
    if t.macd is not None:
        out += _extended_commentary(t)
    return out


def _dec(v: Optional[float], d: int = 2) -> str:
    """Plain decimal: a leading minus for negatives, no '-0' (fmt_signed) and no '+' on positives (fmt_num)."""
    if v is None:
        return "n/a"
    return fmt_signed(v, d) if v < 0 else fmt_num(v, d)


def _side(a: float, b: Optional[float]) -> str:
    if b is None:
        return "with no signal line yet"
    return "above" if a > b else ("below" if a < b else "level with")


def _pct_b_reading(v: Optional[float]) -> str:
    if v is None:
        return "bands of zero width"
    if v > 1:
        return "above the upper band"
    if v < 0:
        return "below the lower band"
    return "inside the bands"


def _extended_commentary(t) -> List[str]:
    out = []
    s = f"<b>MACD.</b> MACD(12, 26, 9) is {_dec(t.macd)}, {_side(t.macd, t.macd_signal)} its signal line"
    if t.macd_signal is not None:
        s += f" ({_dec(t.macd_signal)}); the histogram is {_dec(t.macd_hist)}"
    s += "."
    if t.macd_cross:
        s += (f" The last cross was {t.macd_cross} (MACD crossing {'above' if t.macd_cross == 'bullish' else 'below'}"
              f" the signal) on {_date(t.macd_cross_date)}.")
    else:
        s += " No MACD / signal cross in the history held."
    out.append(s)
    if t.bb_upper is not None:
        out.append(f"<b>Bollinger Bands.</b> The 20-day bands run from {RS}{t.bb_lower:,.0f} to {RS}{t.bb_upper:,.0f} "
                   f"around the {RS}{t.bb_middle:,.0f} average; %B is {_dec(t.bb_pct_b)} "
                   f"({_pct_b_reading(t.bb_pct_b)}) and the bandwidth is {fmt_pct(t.bb_bandwidth)} of the average.")
    if t.volatility is None:
        out.append("<b>Risk.</b> Fewer than 60 daily returns, so volatility, Sharpe ratio and drawdown are not "
                   "available.")
        return out
    s = f"<b>Risk.</b> One-year volatility is {fmt_pct(t.volatility)} (annualised standard deviation of daily returns)"
    if t.sharpe is not None:
        s += f"; the Sharpe ratio is {_dec(t.sharpe)} against a risk-free rate of {fmt_pct(t.risk_free, 2)}."
    else:
        s += "; the Sharpe ratio is not available (no risk-free rate or zero volatility)."
    if t.drawdown_trough_date:
        s += (f" The maximum drawdown over the last {CHART_DAYS} sessions was {fmt_pct(abs(t.max_drawdown))}, from the "
              f"{_date(t.drawdown_peak_date)} peak to the {_date(t.drawdown_trough_date)} trough.")
    else:
        s += f" The price did not fall below a running high in the last {CHART_DAYS} sessions (no drawdown)."
    out.append(s)
    return out


def _risk_table(r: R, t):
    rows = [[r.P("Indicator", "thl"), r.P("Value", "th"), r.P("Reading", "th")]]

    def add(lab, val, reading=""):
        rows.append([r.P(lab, "tdl"), r.P(val, "td"), r.P(reading, "td")])

    add("MACD (12-day minus 26-day EMA)", _dec(t.macd),
        _side(t.macd, t.macd_signal) + " signal" if t.macd_signal is not None else "no signal line yet")
    add("Signal (9-day EMA of MACD)", _dec(t.macd_signal))
    add("Histogram (MACD minus signal)", _dec(t.macd_hist),
        "" if t.macd_hist is None else ("positive" if t.macd_hist > 0 else ("negative" if t.macd_hist < 0 else "zero")))
    add("Last MACD / signal cross", "",
        f"{t.macd_cross.capitalize()}, {_date(t.macd_cross_date)}" if t.macd_cross else "None in history")
    add(f"Bollinger upper ({RS})", fmt_num(t.bb_upper, 0), "20-day average + 2 SD")
    add(f"Bollinger middle ({RS})", fmt_num(t.bb_middle, 0), "20-day average")
    add(f"Bollinger lower ({RS})", fmt_num(t.bb_lower, 0), "20-day average - 2 SD")
    add("%B", _dec(t.bb_pct_b), _pct_b_reading(t.bb_pct_b))
    add("Bandwidth", fmt_pct(t.bb_bandwidth), "(upper - lower) / middle")
    add("Volatility, 1 year (annualised)", fmt_pct(t.volatility), "SD of daily returns x sqrt(252)")
    add("Sharpe ratio, 1 year", _dec(t.sharpe),
        f"risk-free rate {fmt_pct(t.risk_free, 2)}" if t.risk_free is not None else "no risk-free rate")
    add(f"Maximum drawdown, last {CHART_DAYS} sessions", fmt_pct(t.max_drawdown),
        f"peak {_date(t.drawdown_peak_date)}, trough {_date(t.drawdown_trough_date)}" if t.drawdown_trough_date
        else ("no drawdown" if t.max_drawdown is not None else ""))
    return data_table(r.theme, rows, [CONTENT_W * 0.38, CONTENT_W * 0.18, CONTENT_W * 0.44], total_rows=())


def _levels_table(r: R, t):
    last = t.last_close
    rows = [[r.P("Indicator", "thl"), r.P(f"Level ({RS})", "th"), r.P("Price vs level", "th")]]

    def add(lab, lvl, show_vs=True, bold=False):
        rows.append([r.P(f"<b>{lab}</b>" if bold else lab, "tdl"), r.P(fmt_num(lvl, 0) if lvl is not None else "n/a",
                                                                      "tdb" if bold else "td"),
                     r.P(fmt_pct(_vs(last, lvl), 1, True) if show_vs else "", "td")])

    add(f"Price ({_date(t.last_date)})", last, show_vs=False, bold=True)
    for k in range(len(t.resistances) - 1, -1, -1):
        add(f"Resistance R{k + 1}", t.resistances[k])
    for k, lvl in enumerate(t.supports):
        add(f"Support S{k + 1}", lvl)
    add("50-day average", t.sma50)
    add("200-day average", t.sma200)
    add("52-week high", t.high_52w)
    add("52-week low", t.low_52w)
    rows.append([r.P("RSI(14)", "tdl"), r.P(f"{t.rsi14:.1f}" if t.rsi14 is not None else "n/a", "td"),
                 r.P(rsi_zone(t.rsi14).split(" (")[0], "td")])
    cross = (f"{'Golden' if t.last_cross == 'golden' else 'Death'}, {_date(t.last_cross_date)}"
             if t.last_cross else "None in history")
    rows.append([r.P("Last 50/200-day cross", "tdl"), r.P("", "td"), r.P(cross, "td")])
    return data_table(r.theme, rows, [HALF_W * 0.44, HALF_W * 0.22, HALF_W * 0.34], total_rows=())


def _returns_table(r: R, t):
    rows = [[r.P("%", "thl")] + [r.P(k, "th") for k in PERIODS]]
    absr = [t.returns.get(k) for k in PERIODS]
    rel = [t.relative.get(k) for k in PERIODS]
    idx = [a - b if a is not None and b is not None else None for a, b in zip(absr, rel)]
    pg = lambda x: fmt_pct(x, 1, True)
    rows.append([r.P(r.res.fin.symbol, "tdl")] + [r.P(pg(x), "td") for x in absr])
    rows.append([r.P("Nifty 50", "tdl")] + [r.P(pg(x), "td") for x in idx])
    rows.append([r.P("<b>Relative (pp)</b>", "tdl")] +
                [r.P(f"<b>{fmt_signed(x * 100)}</b>" if x is not None else "n/a", "tdb") for x in rel])
    return data_table(r.theme, rows, [HALF_W * 0.32] + [HALF_W * 0.17] * 4, total_rows=(3,))


def technical_view(r: R, num: int) -> list:
    res = r.res
    t, md, f = res.technicals, res.market, res.fin
    out = section_title(r.theme, "Technical view", num)
    if t is None:
        out.append(r.P("Fewer than 60 sessions of price history from yfinance; technical indicators are left out.",
                       "small"))
        return out
    out.append(r.P("The rating and target rest on the 12-month valuation. This page shows where the price stands "
                   "on standard indicators, computed from daily closes, as context for timing; it is not an input "
                   "to the target.", "small"))
    ext = t.macd is not None
    lines = technical_commentary(t)
    k = len(_extended_commentary(t)) if ext else 0
    bullets = lambda ls: out.extend(Paragraph(s, r.st["bul"], bulletText="■") for s in ls)
    bullets(lines[:len(lines) - k])
    n = min(CHART_DAYS, len(md.price_close))
    cut = lambda vals: list(vals[-n:])
    # extended: three panels in the same exhibit height as the two-panel chart (322 pt + one more source line), so the
    # page breaks up to the chart stay as on the plain page; the new bullets and table follow it and can move on
    h = 322 if ext else 330
    extra = (dict(bb_upper=cut(t.bb_upper_series), bb_lower=cut(t.bb_lower_series), macd=cut(t.macd_series),
                  macd_signal=cut(t.macd_signal_series)) if ext else {})
    p = r.charts.technical("tech_price", cut(md.price_dates), cut(md.price_close), cut(t.sma50_series),
                           cut(t.sma200_series), cut(t.rsi_series), t.supports, t.resistances, CONTENT_W, h,
                           label=f"{f.symbol} close", **extra)
    title = (f"Price, averages, Bollinger Bands, support / resistance, RSI(14) and MACD, last {n} sessions" if ext
             else f"Price, 50/200-day averages, support / resistance and RSI(14), last {n} sessions")
    out.append(r.ex.make(title, r.img(p, CONTENT_W, h),
                         f"yfinance daily closes ({f.symbol}.NS) to {_date(t.last_date)}. Averages are simple; RSI "
                         "uses Wilder smoothing. Support / resistance = closes that are the low / high of the "
                         "surrounding 21 sessions over the last year, grouped within 2%."
                         + (" Bollinger Bands = 20-day average +/- 2 SD. MACD = 12-day minus 26-day EMA, signal = "
                            "9-day EMA of MACD, bars = MACD minus signal." if ext else "")))
    bullets(lines[len(lines) - k:])
    left = r.ex.make("Technical levels", _levels_table(r, t),
                     "yfinance, computed. Resistances above and supports below the price; 52-week range as on page 1.")
    right = r.ex.make("Price performance vs the Nifty 50", _returns_table(r, t),
                      "yfinance; 1M / 3M / 6M / 12M = 21 / 63 / 126 / 252 sessions. Relative = stock minus index "
                      "return.")
    out.append(pair(left, right))
    if ext:
        out.append(r.ex.make("Momentum and risk indicators", _risk_table(r, t),
                             f"yfinance daily closes, last {CHART_DAYS} sessions; EMAs seeded with the simple average "
                             "of their first n closes; Bollinger SD = population SD of the last 20 closes; %B = "
                             "(snapshot price - lower) / (upper - lower); volatility = sample SD of daily returns x sqrt(252); "
                             "Sharpe = (mean daily return x 252 - risk-free rate) / volatility, risk-free rate from "
                             "config/market.json; drawdown = close / running high - 1."))
    return out
