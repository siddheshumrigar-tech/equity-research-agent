"""Track record of past reports: what the share price did after each one.

For every report in ``history/<SYMBOL>.jsonl`` (final renders, one per valuation date): the share-price return
from the report's price to the latest close in the cached market data, whether the direction matched the rating
(BUY / ADD expect a rise, REDUCE / SELL a fall), and whether the 12-month target was reached within a year. Hit
rates are counted by rating.

Prices come only from the market data already cached for the ticker (``<cache>/<SYMBOL>/market/yfinance.json``);
nothing is downloaded here. The return is a price return (dividends excluded). A report dated on or after the
latest close is listed but not evaluated.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import history

POSITIVE = ("BUY", "ADD")
NEGATIVE = ("REDUCE", "SELL")
HORIZON_DAYS = 365


def price_series(cache_dir, symbol: str) -> Tuple[List[str], List[float], str]:
    """(dates, closes, basis) from the cached market data; empty lists when there is none. Traded (unadjusted)
    closes are used when the cache has them, else the dividend-adjusted series (its last close is the traded one)."""
    path = Path(cache_dir) / symbol.upper() / "market" / "yfinance.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], [], "no cached market data"
    dates = list(data.get("price_dates") or [])
    unadj = list(data.get("price_close_unadj") or [])
    if dates and len(unadj) == len(dates):
        return dates, unadj, "traded closes"
    closes = list(data.get("price_close") or [])
    if not dates or len(closes) != len(dates):
        return [], [], "no cached price history"
    return dates, closes, "dividend-adjusted closes (earlier levels slightly understated)"


def _days(a: str, b: str) -> Optional[int]:
    try:
        return (date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days
    except (TypeError, ValueError):
        return None


def expected_direction(rating) -> Optional[int]:
    r = str(rating or "").upper()
    return 1 if r in POSITIVE else -1 if r in NEGATIVE else None


def evaluate(records: List[dict], dates: List[str], closes: List[float], basis: str = "") -> dict:
    """Per-report rows and hit rates. ``records`` are history records; ``dates`` / ``closes`` the price series."""
    last_date, last_close = (dates[-1], closes[-1]) if dates else (None, None)
    rows = []
    for rec in history.per_date(records):
        start = rec.get("price_date") or rec.get("date")
        row = {"date": rec.get("date"), "rating": rec.get("rating"), "price": rec.get("price"),
               "target": rec.get("target"), "price_now": last_close, "price_now_date": last_date,
               "days": None, "return_since": None, "direction_matched": None, "target_reached": None,
               "matured": None, "note": None}
        days = _days(start, last_date) if start and last_date else None
        if not dates:
            row["note"] = basis or "no cached price history"
        elif not rec.get("price") or days is None or days <= 0:
            row["note"] = "report is not older than the latest cached close"
        else:
            ret = last_close / float(rec["price"]) - 1
            want = expected_direction(rec.get("rating"))
            row.update(days=days, return_since=round(ret, 4), matured=days >= HORIZON_DAYS,
                       direction_matched=(None if want is None or ret == 0 else (ret > 0) == (want > 0)))
            target = rec.get("target")
            if isinstance(target, (int, float)) and target != rec["price"]:
                window = [c for d, c in zip(dates, closes)
                          if d > start[:10] and (_days(start, d) or 0) <= HORIZON_DAYS]
                if window:
                    row["target_reached"] = (max(window) >= target if target > rec["price"] else min(window) <= target)
        rows.append(row)
    by: Dict[str, dict] = {}
    for row in rows:
        if row["direction_matched"] is None:
            continue
        b = by.setdefault(str(row["rating"]), {"reports": 0, "matched": 0, "returns": []})
        b["reports"] += 1
        b["matched"] += int(row["direction_matched"])
        b["returns"].append(row["return_since"])
    rates = {r: {"reports": b["reports"], "matched": b["matched"], "hit_rate": round(b["matched"] / b["reports"], 4),
                 "average_return": round(sum(b["returns"]) / len(b["returns"]), 4)} for r, b in by.items()}
    n = sum(b["reports"] for b in rates.values())
    m = sum(b["matched"] for b in rates.values())
    return {"reports": rows, "evaluated": n, "matched": m, "hit_rate": round(m / n, 4) if n else None,
            "by_rating": rates, "price_basis": basis, "as_of": last_date,
            "note": "Price return from each report's price to the latest cached close (dividends excluded). "
                    "Direction matched: BUY / ADD followed by a rise, REDUCE / SELL by a fall."}


def for_ticker(output_dir, cache_dir, symbol: str) -> Optional[dict]:
    """Track record of a ticker, or None when history is off or it has no reports."""
    if not history.enabled():
        return None
    records = history.load(history.history_path(output_dir, symbol))
    if not records:
        return None
    dates, closes, basis = price_series(cache_dir, symbol) if cache_dir is not None else ([], [], "no cache folder")
    return evaluate(records, dates, closes, basis)


def combine(records_by_ticker: Dict[str, Optional[dict]]) -> dict:
    """Hit rates by rating across tickers (the coverage table's summary)."""
    by: Dict[str, dict] = {}
    for tr in records_by_ticker.values():
        for row in (tr or {}).get("reports", []):
            if row.get("direction_matched") is None:
                continue
            b = by.setdefault(str(row["rating"]), {"reports": 0, "matched": 0, "returns": []})
            b["reports"] += 1
            b["matched"] += int(row["direction_matched"])
            b["returns"].append(row["return_since"])
    rates = {r: {"reports": b["reports"], "matched": b["matched"], "hit_rate": round(b["matched"] / b["reports"], 4),
                 "average_return": round(sum(b["returns"]) / len(b["returns"]), 4)}
             for r, b in sorted(by.items(), key=lambda kv: history.RATING_ORDER.index(kv[0])
                                if kv[0] in history.RATING_ORDER else 99)}
    n = sum(b["reports"] for b in rates.values())
    m = sum(b["matched"] for b in rates.values())
    return {"evaluated": n, "matched": m, "hit_rate": round(m / n, 4) if n else None, "by_rating": rates}


def one_line(tr: Optional[dict]) -> str:
    """'3 reports: 2 of 3 right; last ADD 2026-05-02: +4.1%' for tables; '' when there is nothing."""
    if not tr or not tr.get("reports"):
        return ""
    rows = tr["reports"]
    done = [r for r in rows if r["return_since"] is not None]
    text = f"{len(rows)} report(s)"
    if tr["evaluated"]:
        text += f": {tr['matched']} of {tr['evaluated']} right"
    if done:
        last = done[-1]
        text += f"; last {last['rating']} {last['date']}: {last['return_since']:+.1%}"
    return text
