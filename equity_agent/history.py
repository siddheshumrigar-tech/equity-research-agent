"""Estimate history: one JSON line per final render in ``<output-dir>/history/<SYMBOL>.jsonl``.

The report compares its estimates with the last report of an earlier valuation date (re-renders on the same day
replace that day's record when read, so a correction does not show as a change). ``EQUITY_AGENT_NO_HISTORY``
switches history off: nothing is read or written (tests set it).
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import List, Optional

HISTORY_ENV = "EQUITY_AGENT_NO_HISTORY"
N_YEARS = 2  # FY1 and FY2
ESTIMATES = (("revenue_cr", "sales", "Revenue"), ("ebitda_cr", "ebitda", "EBITDA"), ("eps", "eps", "EPS"))
RATING_ORDER = ("SELL", "REDUCE", "ADD", "BUY")


def enabled() -> bool:
    return not os.environ.get(HISTORY_ENV)


def history_path(output_dir, symbol: str) -> Path:
    return Path(output_dir) / "history" / f"{symbol}.jsonl"


def record(res) -> dict:
    """What a final render publishes: FY1 / FY2 revenue, EBITDA and EPS, target, rating, price and date."""
    f, v, F = res.fin, res.valuation, res.forecast
    est = {}
    for i, lab in enumerate(F.year_labels[:N_YEARS]):
        est[lab] = {key: round(float(F.lines[line][i]), 2) for key, line, _ in ESTIMATES}
    snap = getattr(res, "snapshot", None)
    nar = getattr(res, "narrative", None)
    return {
        "date": v.valuation_date,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "symbol": f.symbol,
        "price": round(float(f.price), 2),
        "price_date": snap.price_date if snap is not None else None,
        "target": round(float(v.target_price), 2),
        "rating": v.rating,
        "upside": round(float(v.upside), 4),
        "estimates": est,
        "analyst_inputs": res.analyst is not None,
        "reviewed_by_human": bool(nar is not None and getattr(nar, "review", None)),
    }


def load(path) -> List[dict]:
    """Records in file order; unreadable lines are skipped (a history file must never break a run)."""
    p = Path(path)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("date") and rec.get("target") is not None:
            out.append(rec)
    return out


def append(path, rec: dict) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return p


def per_date(records: List[dict]) -> List[dict]:
    """One record per valuation date (the last written), in date order."""
    by: dict = {}
    for rec in records:
        by[rec["date"]] = rec
    return [by[d] for d in sorted(by)]


def previous(records: List[dict], date: str) -> Optional[dict]:
    """The last record of the latest valuation date before ``date``."""
    earlier = [r for r in per_date(records) if r["date"] < date]
    return earlier[-1] if earlier else None


def _pct(old, new):
    if old is None or new is None or not old:
        return None
    return new / old - 1 if old > 0 else None


def rating_change(old: Optional[str], new: str) -> Optional[str]:
    if old is None:
        return None
    if old == new:
        return "unchanged"
    if old in RATING_ORDER and new in RATING_ORDER:
        return "upgrade" if RATING_ORDER.index(new) > RATING_ORDER.index(old) else "downgrade"
    return "changed"


def changes(prev: dict, cur: dict) -> List[dict]:
    """Rows {item, key, year, old, new, change}: each estimate for the current record's years (matched by year
    label, so after a fiscal-year roll the new year has no old value), then the target (% change) and the rating."""
    rows = []
    years = list(cur.get("estimates", {}))
    for key, _, label in ESTIMATES:
        for y in years:
            old = prev.get("estimates", {}).get(y, {}).get(key)
            new = cur["estimates"][y].get(key)
            rows.append({"item": f"{label} {y}", "key": key, "year": y, "old": old, "new": new,
                         "change": _pct(old, new)})
    rows.append({"item": "12-month target", "key": "target", "year": None, "old": prev.get("target"),
                 "new": cur["target"], "change": _pct(prev.get("target"), cur["target"])})
    rows.append({"item": "Rating", "key": "rating", "year": None, "old": prev.get("rating"), "new": cur["rating"],
                 "change": rating_change(prev.get("rating"), cur["rating"])})
    return rows
