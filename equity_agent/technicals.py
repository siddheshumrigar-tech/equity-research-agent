"""Price-based indicators computed from yfinance daily closes (reproducible, no hand-drawn levels).

* 50- and 200-day simple moving averages and the date of the last 50/200 cross
* RSI(14), Wilder smoothing
* distance from the 52-week high and low
* support / resistance: swing pivots (a close that is the extreme of +/- 10 sessions)
  over the last year, clustered within 2%; nearest levels below / above the last close
* 1M / 3M / 12M absolute returns and returns relative to the Nifty 50

Extended set (``compute_technicals(..., extended=True)``, industrial report only):

* MACD(12, 26, 9): EMAs with alpha 2/(n+1) seeded with the SMA of the first n values; MACD = EMA12 - EMA26,
  signal = EMA9 of MACD, histogram = MACD - signal, last MACD / signal cross (bullish / bearish)
* Bollinger Bands(20, 2): 20-day SMA +/- 2 population standard deviations, %B and bandwidth
* over the last 252 sessions (needs >= 60 daily returns): annualised volatility (sample stdev x sqrt(252)),
  Sharpe ratio against the configured risk-free rate, maximum drawdown with its peak and trough dates
"""
from __future__ import annotations

import math
import statistics
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Tuple

SESSIONS = {"1M": 21, "3M": 63, "6M": 126, "12M": 252}
EXTENDED_SCALARS = ("macd", "macd_signal", "macd_hist", "macd_cross", "macd_cross_date", "bb_upper", "bb_middle",
                    "bb_lower", "bb_pct_b", "bb_bandwidth", "volatility", "sharpe", "risk_free", "max_drawdown",
                    "drawdown_peak_date", "drawdown_trough_date")
SERIES = ("sma50_series", "sma200_series", "rsi_series", "macd_series", "macd_signal_series", "bb_upper_series",
          "bb_lower_series")


def sma(values: List[float], n: int) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    s = 0.0
    for i, v in enumerate(values):
        s += v
        if i >= n:
            s -= values[i - n]
        out.append(s / n if i >= n - 1 else None)
    return out


def rsi(values: List[float], n: int = 14) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    if len(values) <= n:
        return out
    gains = [max(0.0, values[i] - values[i - 1]) for i in range(1, len(values))]
    losses = [max(0.0, values[i - 1] - values[i]) for i in range(1, len(values))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n + 1, len(values)):
        ag = (ag * (n - 1) + gains[i - 1]) / n
        al = (al * (n - 1) + losses[i - 1]) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def ema(values: List[Optional[float]], n: int) -> List[Optional[float]]:
    """EMA with alpha 2/(n+1), seeded with the SMA of the first n values; None before the seed. Leading None
    values (a series that starts late, e.g. MACD) are skipped and stay None."""
    out: List[Optional[float]] = [None] * len(values)
    start = next((i for i, v in enumerate(values) if v is not None), len(values))
    if len(values) - start < n:
        return out
    a = 2.0 / (n + 1)
    e = sum(values[start:start + n]) / n
    out[start + n - 1] = e
    for i in range(start + n, len(values)):
        e = e + a * (values[i] - e)
        out[i] = e
    return out


def macd(values: List[float], fast: int = 12, slow: int = 26, signal: int = 9
         ) -> Tuple[List[Optional[float]], List[Optional[float]], List[Optional[float]]]:
    """(MACD, signal, histogram) series: EMA(fast) - EMA(slow), EMA(signal) of MACD, MACD - signal."""
    ef, es = ema(values, fast), ema(values, slow)
    line = [a - b if a is not None and b is not None else None for a, b in zip(ef, es)]
    sig = ema(line, signal)
    hist = [a - b if a is not None and b is not None else None for a, b in zip(line, sig)]
    return line, sig, hist


def bollinger(values: List[float], n: int = 20, k: float = 2.0
              ) -> Tuple[List[Optional[float]], List[Optional[float]], List[Optional[float]]]:
    """(upper, middle, lower) series: SMA(n) +/- k population standard deviations of the last n values."""
    up: List[Optional[float]] = [None] * len(values)
    mid: List[Optional[float]] = [None] * len(values)
    lo: List[Optional[float]] = [None] * len(values)
    for i in range(n - 1, len(values)):
        w = values[i - n + 1: i + 1]
        m, sd = sum(w) / n, statistics.pstdev(w)
        up[i], mid[i], lo[i] = m + k * sd, m, m - k * sd
    return up, mid, lo


def risk_stats(dates: List[str], closes: List[float], risk_free: Optional[float], sessions: int = 252) -> dict:
    """Annualised volatility, Sharpe ratio and maximum drawdown over the last ``sessions`` closes. All None with
    fewer than 60 daily returns; Sharpe None without a risk-free rate or with zero volatility; the drawdown dates are
    None when the window has no fall from a running high."""
    out = dict(volatility=None, sharpe=None, max_drawdown=None, peak_date=None, trough_date=None)
    c, d = closes[-sessions:], dates[-sessions:]
    r = [c[i] / c[i - 1] - 1 for i in range(1, len(c))]
    if len(r) < 60:
        return out
    vol = statistics.stdev(r) * math.sqrt(252)
    out["volatility"] = vol
    if risk_free is not None and vol > 0:
        out["sharpe"] = (statistics.mean(r) * 252 - risk_free) / vol
    peak_i, worst, worst_peak, worst_i = 0, 0.0, None, None
    for i, v in enumerate(c):
        if v > c[peak_i]:
            peak_i = i
        dd = v / c[peak_i] - 1
        if dd < worst:
            worst, worst_peak, worst_i = dd, peak_i, i
    out["max_drawdown"] = worst
    if worst_i is not None:
        out["peak_date"], out["trough_date"] = d[worst_peak], d[worst_i]
    return out


def pivots(values: List[float], window: int = 10):
    highs, lows = [], []
    for i in range(window, len(values) - window):
        seg = values[i - window: i + window + 1]
        if values[i] == max(seg):
            highs.append(values[i])
        if values[i] == min(seg):
            lows.append(values[i])
    return highs, lows


def cluster(levels: List[float], tol: float = 0.02) -> List[float]:
    out: List[List[float]] = []
    for v in sorted(levels):
        if out and abs(v / (sum(out[-1]) / len(out[-1])) - 1) <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(c) / len(c) for c in out]


def period_return(values: List[float], sessions: int) -> Optional[float]:
    if len(values) <= sessions:
        return None
    return values[-1] / values[-1 - sessions] - 1


@dataclass
class Technicals:
    last_date: str
    last_close: float
    sma50: Optional[float]
    sma200: Optional[float]
    last_cross: Optional[str]  # "golden" / "death"
    last_cross_date: Optional[str]
    rsi14: Optional[float]
    high_52w: float
    low_52w: float
    from_high: float
    from_low: float
    supports: List[float]
    resistances: List[float]
    returns: Dict[str, Optional[float]] = field(default_factory=dict)
    relative: Dict[str, Optional[float]] = field(default_factory=dict)
    trend: str = ""
    sma50_series: List[Optional[float]] = field(default_factory=list)
    sma200_series: List[Optional[float]] = field(default_factory=list)
    rsi_series: List[Optional[float]] = field(default_factory=list)
    # extended set (compute_technicals(..., extended=True)); None / [] otherwise
    macd: Optional[float] = None
    macd_signal: Optional[float] = None
    macd_hist: Optional[float] = None
    macd_cross: Optional[str] = None  # "bullish" / "bearish"
    macd_cross_date: Optional[str] = None
    bb_upper: Optional[float] = None
    bb_middle: Optional[float] = None
    bb_lower: Optional[float] = None
    bb_pct_b: Optional[float] = None
    bb_bandwidth: Optional[float] = None
    volatility: Optional[float] = None
    sharpe: Optional[float] = None
    risk_free: Optional[float] = None
    max_drawdown: Optional[float] = None
    drawdown_peak_date: Optional[str] = None
    drawdown_trough_date: Optional[str] = None
    macd_series: List[Optional[float]] = field(default_factory=list)
    macd_signal_series: List[Optional[float]] = field(default_factory=list)
    bb_upper_series: List[Optional[float]] = field(default_factory=list)
    bb_lower_series: List[Optional[float]] = field(default_factory=list)

    def to_dict(self, series: bool = False) -> dict:
        d = asdict(self)
        if not series:
            for k in SERIES:
                d.pop(k)
        for k in EXTENDED_SCALARS:  # absent unless computed, so the lender pack keeps its keys
            if d.get(k) is None:
                d.pop(k, None)
        return d


def _last_cross(dates: List[str], a: List[Optional[float]], b: List[Optional[float]]):
    """(+1 / -1, date) of the last change of sign of a - b, scanning back while both are defined."""
    for i in range(len(a) - 1, 0, -1):
        a0, b0, a1, b1 = a[i - 1], b[i - 1], a[i], b[i]
        if None in (a0, b0, a1, b1):
            break
        if (a0 - b0) * (a1 - b1) < 0 or (a0 == b0 and a1 != b1):
            return (1 if a1 > b1 else -1), dates[i]
    return None, None


def _extended(dates: List[str], close: List[float], risk_free: Optional[float], last: float) -> dict:
    """MACD, Bollinger Bands and risk statistics; %B at ``last``, the snapshot price shown in the levels table."""
    m, sig, hist = macd(close)
    up, mid, lo = bollinger(close)
    side, when = _last_cross(dates, m, sig)
    u, c, l = up[-1], mid[-1], lo[-1]
    pct_b = (last - l) / (u - l) if u is not None and u - l > 0 else None
    bw = (u - l) / c if u is not None and c else None
    rs = risk_stats(dates, close, risk_free)
    return dict(macd=m[-1], macd_signal=sig[-1], macd_hist=hist[-1],
                macd_cross={1: "bullish", -1: "bearish"}.get(side), macd_cross_date=when,
                bb_upper=u, bb_middle=c, bb_lower=l, bb_pct_b=pct_b, bb_bandwidth=bw,
                volatility=rs["volatility"], sharpe=rs["sharpe"], risk_free=risk_free,
                max_drawdown=rs["max_drawdown"], drawdown_peak_date=rs["peak_date"],
                drawdown_trough_date=rs["trough_date"], macd_series=m, macd_signal_series=sig,
                bb_upper_series=up, bb_lower_series=lo)


def compute_technicals(dates: List[str], close: List[float], index: Optional[List[float]] = None,
                       price: Optional[float] = None, price_date: Optional[str] = None,
                       high_52: Optional[float] = None, low_52: Optional[float] = None,
                       extended: bool = False, risk_free: Optional[float] = None) -> Optional[Technicals]:
    """``price`` / ``price_date`` / ``high_52`` / ``low_52`` come from the market snapshot so the technical page
    shows the same price and 52-week range as the rest of the report; without them the last close and the
    closes of the last 252 sessions are used. ``extended`` adds MACD, Bollinger Bands, volatility, Sharpe (against
    ``risk_free``) and maximum drawdown."""
    if len(close) < 60:
        return None
    s50, s200, r = sma(close, 50), sma(close, 200), rsi(close, 14)
    cross = cross_date = None
    for i in range(len(close) - 1, 0, -1):
        a0, b0, a1, b1 = s50[i - 1], s200[i - 1], s50[i], s200[i]
        if None in (a0, b0, a1, b1):
            break
        if (a0 - b0) * (a1 - b1) < 0 or (a0 == b0 and a1 != b1):
            cross, cross_date = ("golden" if a1 > b1 else "death"), dates[i]
            break
    yr = close[-252:]
    last = price if price else close[-1]
    hi = high_52 if high_52 else max(yr)
    lo = low_52 if low_52 else min(yr)
    ph, pl = pivots(yr)
    res = [x for x in cluster(ph) if x > last * 1.005]
    sup = [x for x in cluster(pl) if x < last * 0.995]
    rets = {k: period_return(close, n) for k, n in SESSIONS.items()}
    rel = {}
    if index is not None and len(index) == len(close):
        for k, n in SESSIONS.items():
            a, b = period_return(close, n), period_return(index, n)
            rel[k] = (a - b) if a is not None and b is not None else None
    trend = ""
    if s50[-1] is not None and s200[-1] is not None:
        if last > s50[-1] > s200[-1]:
            trend = "uptrend (price above 50-day above 200-day average)"
        elif last < s50[-1] < s200[-1]:
            trend = "downtrend (price below 50-day below 200-day average)"
        else:
            trend = "range-bound (moving averages not aligned)"
    ext = _extended(dates, close, risk_free, last) if extended else {}
    return Technicals(last_date=price_date or dates[-1], last_close=last, sma50=s50[-1], sma200=s200[-1], last_cross=cross,
                      last_cross_date=cross_date, rsi14=r[-1], high_52w=hi, low_52w=lo, from_high=last / hi - 1,
                      from_low=last / lo - 1, supports=sorted(sup, reverse=True)[:3], resistances=sorted(res)[:3],
                      returns=rets, relative=rel, trend=trend, sma50_series=s50, sma200_series=s200, rsi_series=r,
                      **ext)
