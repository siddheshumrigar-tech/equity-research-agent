"""Price-based inputs from yfinance: beta, daily price history, fiscal-year-end prices.

Only used for beta, price charts, technicals, price performance and the historical
P/E band. Fundamentals come from Screener. Every failure is reported as a warning
and the dependent output is left out; no series is invented.

Beta: OLS regression of 2-year weekly returns against the Nifty 50, then Blume
adjusted (0.67 x raw + 0.33) when ``beta_blume`` is true, then clamped to
[beta_min, beta_max].
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field, fields
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional


@dataclass
class MarketData:
    beta: Optional[float] = None
    beta_raw: Optional[float] = None
    beta_adjusted: Optional[float] = None
    beta_obs: int = 0
    beta_source: str = ""
    # daily closes (up to 2 years), aligned with the benchmark index
    price_dates: List[str] = field(default_factory=list)
    price_close: List[float] = field(default_factory=list)
    index_close: List[float] = field(default_factory=list)
    month_end_prices: Dict[str, float] = field(default_factory=dict)  # "YYYY-MM" -> close (split + dividend adjusted)
    month_end_prices_unadj: Dict[str, float] = field(default_factory=dict)  # split adjusted only (actual traded)
    # daily traded (not dividend-adjusted) close, high and low aligned with price_dates; empty in older caches
    price_close_unadj: List[float] = field(default_factory=list)
    price_high_unadj: List[float] = field(default_factory=list)
    price_low_unadj: List[float] = field(default_factory=list)
    fetched_at: str = ""
    warnings: List[str] = field(default_factory=list)
    # analyst consensus from Yahoo Finance (consensus.parse_yahoo); {} when not fetched or not available. Shown next
    # to the model for comparison only: it never changes a model number
    consensus: Dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return self.__dict__.copy()

    @classmethod
    def from_dict(cls, data: dict) -> "MarketData":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in names})

    def last_year(self, days: int = 252):
        """(dates, close, index) for the most recent ``days`` sessions."""
        return self.price_dates[-days:], self.price_close[-days:], self.index_close[-days:]


def compute_beta(stock: List[float], index: List[float]) -> Optional[float]:
    """OLS beta of simple returns of ``stock`` on ``index`` (aligned price lists)."""
    if len(stock) != len(index) or len(stock) < 3:
        return None
    rs = [stock[i] / stock[i - 1] - 1 for i in range(1, len(stock))]
    ri = [index[i] / index[i - 1] - 1 for i in range(1, len(index))]
    n = len(rs)
    ms, mi = sum(rs) / n, sum(ri) / n
    cov = sum((a - ms) * (b - mi) for a, b in zip(rs, ri)) / (n - 1)
    var = sum((b - mi) ** 2 for b in ri) / (n - 1)
    return cov / var if var > 0 else None


def blume(beta_raw: float) -> float:
    return 0.67 * beta_raw + 0.33


def _cache_file(cache_dir: Path, symbol: str) -> Path:
    return cache_dir / symbol.upper() / "market" / "yfinance.json"


def _series(yf, tick, period, interval, auto_adjust=True):
    s = yf.Ticker(tick).history(period=period, interval=interval, auto_adjust=auto_adjust)["Close"].dropna()
    s.index = s.index.tz_localize(None)
    return s


def download_market_data(symbol: str, cfg: dict) -> MarketData:
    md = MarketData(fetched_at=time.strftime("%Y-%m-%d %H:%M"))
    try:
        import yfinance as yf
    except ImportError:
        md.warnings.append("yfinance not installed; beta default used, price chart omitted.")
        return md
    tick = f"{symbol.upper()}.NS"
    bench = cfg.get("benchmark_index", "^NSEI")
    try:
        s = _series(yf, tick, "2y", "1wk").copy()
        i = _series(yf, bench, "2y", "1wk").copy()
        s.index, i.index = s.index.normalize(), i.index.normalize()
        j = s.to_frame("s").join(i.to_frame("i"), how="inner").dropna()
        if len(j) >= 50:
            md.beta_raw = compute_beta(list(j["s"]), list(j["i"]))
            md.beta_obs = len(j) - 1
            md.beta_source = f"2-yr weekly returns of {tick} vs {bench} ({md.beta_obs} weeks)"
        else:
            md.warnings.append(f"Only {len(j)} weekly prices for {tick}; beta default used.")
    except Exception as exc:  # network / ticker problems
        md.warnings.append(f"Beta download failed for {tick} ({exc.__class__.__name__}); beta default used.")
    try:
        s = _series(yf, tick, "2y", "1d").copy()
        i = _series(yf, bench, "2y", "1d").copy()
        s.index, i.index = s.index.normalize(), i.index.normalize()
        j = s.to_frame("s").join(i.to_frame("i"), how="inner").dropna()
        if len(j) >= 20:
            md.price_dates = [d.strftime("%Y-%m-%d") for d in j.index]
            md.price_close = [float(v) for v in j["s"]]
            md.index_close = [float(v) for v in j["i"]]
            try:
                h = yf.Ticker(tick).history(period="2y", interval="1d", auto_adjust=False)[["Close", "High", "Low"]]
                h.index = h.index.tz_localize(None).normalize()
                h = h.reindex(j.index)
                if not h.isna().any().any():
                    md.price_close_unadj = [float(v) for v in h["Close"]]
                    md.price_high_unadj = [float(v) for v in h["High"]]
                    md.price_low_unadj = [float(v) for v in h["Low"]]
                else:
                    md.warnings.append("Unadjusted daily prices incomplete; 52-week range taken from Screener.in.")
            except Exception as exc:
                md.warnings.append(f"Unadjusted daily prices failed ({exc.__class__.__name__}); 52-week range taken "
                                   "from Screener.in.")
        else:
            md.warnings.append("Less than 20 days of price history; price chart omitted.")
    except Exception as exc:
        md.warnings.append(f"Price history download failed ({exc.__class__.__name__}); price chart omitted.")
    try:
        m = _series(yf, tick, "10y", "1mo")
        md.month_end_prices = {d.strftime("%Y-%m"): float(v) for d, v in m.items() if not math.isnan(v)}
        mu = _series(yf, tick, "10y", "1mo", auto_adjust=False)
        md.month_end_prices_unadj = {d.strftime("%Y-%m"): float(v) for d, v in mu.items() if not math.isnan(v)}
    except Exception as exc:
        md.warnings.append(f"Monthly price history failed ({exc.__class__.__name__}); historical P/E band omitted.")
    from . import consensus

    if consensus.fetch_enabled(cfg):  # optional: analyst consensus for the comparison table; never blocks a run
        try:
            md.consensus = consensus.download(yf, tick)
        except Exception as exc:
            md.warnings.append(f"Analyst consensus not downloaded ({exc.__class__.__name__}); the model vs consensus "
                               "comparison is left out unless analyst_inputs.json has a consensus block.")
    return md


def fetch_market_data(symbol: str, cfg: dict, cache_dir: str | Path = "cache", offline: bool = False,
                      ttl_seconds: Optional[int] = 24 * 3600, refresh: bool = False) -> MarketData:
    cache = _cache_file(Path(cache_dir), symbol)
    fresh = cache.exists() and (offline or ttl_seconds is None
                                or (not refresh and time.time() - cache.stat().st_mtime < ttl_seconds))
    if fresh and not offline:
        # caches written before unadjusted prices / 2-year daily history were stored are refreshed
        raw = json.loads(cache.read_text(encoding="utf-8"))
        if "month_end_prices_unadj" not in raw or "price_close_unadj" not in raw:
            fresh = False
    if fresh:
        md = MarketData.from_dict(json.loads(cache.read_text(encoding="utf-8")))
        if not md.fetched_at:
            md.fetched_at = time.strftime("%Y-%m-%d %H:%M", time.localtime(cache.stat().st_mtime))
        return _apply_beta_bounds(md, cfg)
    if offline:
        md = MarketData()
        md.warnings.append("Offline run: no cached yfinance data; beta default used, price chart and P/E band omitted.")
        return _apply_beta_bounds(md, cfg)
    md = download_market_data(symbol, cfg)
    cache.parent.mkdir(parents=True, exist_ok=True)
    raw = md.to_dict()
    raw["warnings"] = list(md.warnings)
    cache.write_text(json.dumps(raw, indent=1), encoding="utf-8")
    return _apply_beta_bounds(md, cfg)


def _apply_beta_bounds(md: MarketData, cfg: dict) -> MarketData:
    lo, hi, default = cfg.get("beta_min", 0.5), cfg.get("beta_max", 2.0), cfg.get("beta_default", 1.0)
    if md.beta_raw is None:
        md.beta = default
        md.beta_adjusted = None
        md.beta_source = md.beta_source or f"Default {default:.2f} (no price history available)"
        return md
    adj = blume(md.beta_raw) if cfg.get("beta_blume", True) else md.beta_raw
    md.beta_adjusted = adj
    md.beta = min(max(adj, lo), hi)
    if "Blume" not in md.beta_source and cfg.get("beta_blume", True):
        md.beta_source = f"{md.beta_source}; raw {md.beta_raw:.2f}, Blume adjusted 0.67 x raw + 0.33"
    if md.beta != adj:
        md.warnings.append(f"Adjusted beta {adj:.2f} clamped to {md.beta:.2f}.")
    return md


# --------------------------------------------------------------------------- #
# one market snapshot: the price, price date and 52-week range every output uses
# --------------------------------------------------------------------------- #
MARKET_OPEN, MARKET_CLOSE = (9, 15), (15, 30)  # NSE session, local (IST) time
YEAR_SESSIONS = 252


def trading_date(stamp: str) -> Optional[date]:
    """NSE session a price fetched at ``stamp`` ("YYYY-MM-DD HH:MM", IST) belongs to. Before the open or at a
    weekend it is the previous weekday; exchange holidays are not modelled."""
    try:
        dt = datetime.strptime(stamp.strip()[:16], "%Y-%m-%d %H:%M")
    except (ValueError, AttributeError):
        return None
    d = dt.date()
    if d.weekday() < 5 and (dt.hour, dt.minute) >= MARKET_OPEN:
        return d
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def trading_days_between(a: date, b: date) -> int:
    """Weekdays after ``a`` up to and including ``b`` (0 when ``b`` is not after ``a``)."""
    n, d = 0, a
    while d < b:
        d += timedelta(days=1)
        n += d.weekday() < 5
    return n


@dataclass
class MarketSnapshot:
    price: float
    price_date: str  # ISO date of the session the price belongs to
    price_source: str
    high_52: Optional[float]
    low_52: Optional[float]
    range_source: str
    dates: List[str] = field(default_factory=list)  # daily series for technicals
    closes: List[float] = field(default_factory=list)
    closes_adjusted: bool = False  # True when only dividend-adjusted closes were available
    warnings: List[str] = field(default_factory=list)

    @property
    def price_date_text(self) -> str:
        return date.fromisoformat(self.price_date).strftime("%d %b %Y") if self.price_date else "n/a"


def build_snapshot(fin, md: Optional[MarketData]) -> MarketSnapshot:
    """CMP = the newer of Screener's price (timestamped at fetch) and yfinance's last traded close; 52-week high /
    low from unadjusted daily highs and lows (Screener's High / Low when those are not cached)."""
    warns: List[str] = []
    s_date = trading_date(fin.fetched_at or "")
    s_stamp = datetime.strptime(fin.fetched_at.strip()[:16], "%Y-%m-%d %H:%M") if s_date else None
    price, pdate, psrc = fin.price, s_date, f"Screener.in price, fetched {fin.fetched_at}"
    dates = list(md.price_dates) if md is not None else []
    unadj = md is not None and len(md.price_close_unadj) == len(dates) > 0
    closes = (list(md.price_close_unadj) if unadj else list(md.price_close)) if md is not None else []
    if dates and closes:
        y_date = date.fromisoformat(dates[-1])
        y_stamp = datetime.combine(y_date, datetime.min.time()).replace(hour=MARKET_CLOSE[0], minute=MARKET_CLOSE[1])
        if s_stamp is None or y_stamp > s_stamp:
            # the last adjusted close equals the traded close (adjustments only rescale earlier prices)
            price, pdate, psrc = closes[-1], y_date, f"yfinance last close (unadjusted), {y_date:%d %b %Y}"
    hi = lo = None
    if md is not None and unadj and len(md.price_high_unadj) == len(dates) == len(md.price_low_unadj):
        hi, lo = max(md.price_high_unadj[-YEAR_SESSIONS:]), min(md.price_low_unadj[-YEAR_SESSIONS:])
        rsrc = f"yfinance daily highs and lows (unadjusted), {min(len(dates), YEAR_SESSIONS)} sessions to {dates[-1]}"
    elif fin.high_52 and fin.low_52:
        hi, lo = fin.high_52, fin.low_52
        rsrc = f"Screener.in 52-week high / low, fetched {fin.fetched_at}"
    elif closes:
        hi, lo = max(closes[-YEAR_SESSIONS:]), min(closes[-YEAR_SESSIONS:])
        rsrc = "yfinance daily closes" + (" (dividend-adjusted)" if not unadj else "")
    else:
        rsrc = "not available"
    if hi is not None:
        hi, lo = max(hi, price), min(lo, price)  # the range always contains the price shown with it
    if closes and not unadj:
        warns.append("Technical indicators use dividend-adjusted daily closes (unadjusted closes not in the cached "
                     "market data); levels before ex-dividend dates are slightly understated.")
    return MarketSnapshot(price=price, price_date=pdate.isoformat() if pdate else "", price_source=psrc, high_52=hi,
                          low_52=lo, range_source=rsrc, dates=dates, closes=closes, closes_adjusted=bool(closes) and not unadj,
                          warnings=warns)


def apply_snapshot(fin, snap: MarketSnapshot) -> None:
    """Re-price ``fin`` at the snapshot price, keeping the share count (market cap, trailing P/E, yield move)."""
    if not fin.price or snap.price == fin.price:
        return
    shares, ratio = fin.shares_cr, snap.price / fin.price
    fin.price = snap.price
    fin.market_cap = shares * snap.price
    if fin.pe:
        fin.pe = fin.pe * ratio
    if fin.dividend_yield:
        fin.dividend_yield = fin.dividend_yield / ratio
