"""Estimate history: one JSON line per final render in ``<output-dir>/history/<SYMBOL>.jsonl``.

The report compares its estimates with the last report of an earlier valuation date (re-renders on the same day
replace that day's record when read, so a correction does not show as a change). ``EQUITY_AGENT_NO_HISTORY``
switches history off: nothing is read or written (tests set it).

The module also keeps the research run log (``learnings.json``, one entry per successful run), which used to live in
``memory/memory_manager.py``; the same switch turns it off.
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
# a lender's record carries these estimates instead (bank.pipeline.lender_estimates): no revenue or EBITDA
LENDER_ESTIMATES = (("net_interest_income", "nii", "Net interest income"),
                    ("profit_attributable", "profit_attributable", "Attributable profit"), ("eps", "eps", "EPS"),
                    ("bvps", "bvps", "Book value per share"))
RATING_ORDER = ("SELL", "REDUCE", "ADD", "BUY")


def estimate_spec(estimates: Optional[dict]) -> tuple:
    """``ESTIMATES``, or ``LENDER_ESTIMATES`` when the record's estimates are a lender's."""
    for vals in (estimates or {}).values():
        if isinstance(vals, dict) and "net_interest_income" in vals:
            return LENDER_ESTIMATES
    return ESTIMATES


def enabled() -> bool:
    return not os.environ.get(HISTORY_ENV)


def history_path(output_dir, symbol: str) -> Path:
    return Path(output_dir) / "history" / f"{symbol}.jsonl"


def estimates(res) -> dict:
    """FY1 / FY2 revenue, EBITDA and EPS of a run, keyed by forecast-year label."""
    F = res.forecast
    return {lab: {key: round(float(F.lines[line][i]), 2) for key, line, _ in ESTIMATES}
            for i, lab in enumerate(F.year_labels[:N_YEARS])}


def latest_quarter(fin) -> Optional[str]:
    """Label of the last quarter in Screener's quarterly table ('Sep 2026'), or None."""
    labels = list(getattr(fin, "quarter_labels", None) or [])
    return labels[-1] if labels else None


def record(res) -> dict:
    """What a final render publishes: FY1 / FY2 revenue, EBITDA and EPS, target, rating, price and date; the
    guidance record (``guidance``: the validated entries of analyst_inputs.json, each with id, metric, period, value
    or low / high, unit, date_given, scoreable and source) so a later run can score it against reported figures; the
    sourced promoter pledge; and the codes of the flags raised, by family."""
    f, v = res.fin, res.valuation
    est = estimates(res)
    snap = getattr(res, "snapshot", None)
    nar = getattr(res, "narrative", None)
    ai = getattr(res, "analyst", None)
    flags = list(getattr(res, "flags", None) or [])
    return {
        "date": v.valuation_date,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "symbol": f.symbol,
        "price": round(float(f.price), 2),
        "price_date": snap.price_date if snap is not None else None,
        "target": round(float(v.target_price), 2),
        "rating": v.rating,
        "upside": round(float(v.upside), 4),
        "latest_quarter": latest_quarter(f),  # what results-day refresh compares Screener with
        "estimates": est,
        "analyst_inputs": res.analyst is not None,
        "guidance": ai.guidance_record() if ai is not None else [],
        "promoter_pledge": dict(ai.promoter_pledge) if ai is not None and ai.promoter_pledge else None,
        "flags": {"model": [fl.code for fl in flags if getattr(fl, "category", "model") != "company"],
                  "company": [fl.code for fl in flags if getattr(fl, "category", "model") == "company"]},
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
    for key, _, label in estimate_spec(cur.get("estimates")):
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


# --------------------------------------------------------------------------- #
# Research run log (formerly memory/memory_manager.py)
# --------------------------------------------------------------------------- #
# A second, simpler log: one entry per successful CLI run (draft or final) with price, target and rating, the last
# RUN_LOG_KEEP runs across all symbols, in ``learnings.json``. It never feeds back into a valuation.
RUN_LOG_NAME = "learnings.json"
RUN_LOG_KEEP = 50
RUN_LOG_DIR_ENV = "EQUITY_AGENT_RUN_LOG_DIR"


def run_log_dir(output_dir=None) -> Path:
    """Folder of ``learnings.json``: ``EQUITY_AGENT_RUN_LOG_DIR`` when set; the ``memory/`` folder of a source
    checkout (where the log has always been); otherwise ``<output-dir>/history`` (an installed package must not
    write into site-packages)."""
    env = os.environ.get(RUN_LOG_DIR_ENV)
    if env:
        return Path(env)
    legacy = Path(__file__).resolve().parents[1] / "memory"
    if (legacy / "memory_manager.py").exists():
        return legacy
    return Path(output_dir or "output") / "history"


class RunLog:
    """Local log of completed research runs (``learnings.json``).

    It does not store valuation overrides: earlier versions saved a terminal growth value here that silently
    replaced the per-run assumption. Valuation inputs live only in config/market.json.
    """

    def __init__(self, memory_dir=None):
        self.memory_dir = str(memory_dir) if memory_dir else str(run_log_dir())
        os.makedirs(self.memory_dir, exist_ok=True)
        self.memory_file = os.path.join(self.memory_dir, RUN_LOG_NAME)
        self.data = self._load_memory()

    def _default_memory(self):
        return {
            "version": "2.0.0",
            "description": "Research history log. Valuation inputs live in config/market.json.",
            "research_history": [],
        }

    def _load_memory(self):
        if not os.path.exists(self.memory_file):
            data = self._default_memory()
            self._save_memory(data)
            return data
        try:
            with open(self.memory_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return self._default_memory()

    def _save_memory(self, data=None):
        with open(self.memory_file, "w", encoding="utf-8") as f:
            json.dump(self.data if data is None else data, f, indent=2, ensure_ascii=False)

    def log_research_run(self, ticker, name, cmp, target, verdict, margin_of_safety):
        """Append a completed run (keeps the last ``RUN_LOG_KEEP``)."""
        self.data.setdefault("research_history", []).append({
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "ticker": ticker.upper(),
            "name": name,
            "cmp": float(cmp),
            "target": float(target),
            "verdict": verdict,
            "margin_of_safety": margin_of_safety,
        })
        self.data["research_history"] = self.data["research_history"][-RUN_LOG_KEEP:]
        self._save_memory()


def log_run(res, output_dir=None, memory_dir=None) -> Optional[str]:
    """Log a successful run to ``learnings.json``; returns the file path, or None when history is switched off."""
    if not enabled():
        return None
    v = res.valuation
    log = RunLog(memory_dir or run_log_dir(output_dir))
    log.log_research_run(res.fin.symbol, res.fin.name, res.fin.price, v.target_price, v.verdict, f"{v.upside:+.1%}")
    return log.memory_file


def guidance_log(records: List[dict]) -> List[dict]:
    """Every guidance entry recorded in the history file, the latest statement of each (metric, label, period)
    last-wins by ``date_given`` then report date; each carries ``recorded_on`` (the report date). For the scoring
    step: entries with ``scoreable`` False are kept and reported as not scored."""
    best: dict = {}
    for rec in per_date(records):
        for g in rec.get("guidance") or []:
            key = (g.get("metric"), g.get("label"), g.get("period"))
            cur = best.get(key)
            if cur is None or (g.get("date_given") or "") >= (cur.get("date_given") or ""):
                best[key] = dict(g, recorded_on=rec["date"])
    return sorted(best.values(), key=lambda g: (g.get("period") or "", g.get("metric") or "", g.get("label") or ""))
