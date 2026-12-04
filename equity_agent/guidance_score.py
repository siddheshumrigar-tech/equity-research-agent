"""Score recorded management guidance against the figures Screener reports.

Guidance entries come from ``analyst_inputs.json`` (``guidance``) and are stored with each final render in the
history file (``history.guidance_log``). Once Screener reports the period an entry covers, the entry is scored:

* **met**: the reported figure is inside the guided range, or within a tolerance of a guided point value
  (config ``guidance_scoring``: 0.5 percentage points for a % metric, 2% of the value for a ₹ Cr metric);
* **beaten** / **missed**: above / below it, for the metrics where more is better (revenue growth, revenue, EBITDA
  margin, EBITDA, net profit). Capex and the tax rate have no better side, so a figure outside the guidance is
  **missed** in either direction, with ``direction`` saying which;
* **not_scored**, with the reason: a metric the engine does not report (``scoreable`` false), a period Screener
  has not reported yet, or a figure Screener does not publish for that period (quarterly capex and tax rate).
  Entries are never dropped.

Every actual is a reported Screener number or a sum / ratio of them. Scoring changes no number in the model.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

HIGHER_IS_BETTER = ("revenue_growth", "revenue", "ebitda_margin", "ebitda", "net_profit")
TWO_SIDED = ("capex", "tax_rate")  # no better side: outside the guidance is a miss either way
PCT_UNITS = ("pct", "pct_of_revenue")
DEFAULT_TOLERANCE = {"point_tolerance_pp": 0.005, "point_tolerance_rel": 0.02}
INTERIM_QUARTERS = {"Q1": (1,), "Q2": (2,), "Q3": (3,), "Q4": (4,), "H1": (1, 2), "H2": (3, 4), "9M": (1, 2, 3)}
STATUSES = ("met", "beaten", "missed", "not_scored")
_MONTHS = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}
_LAB = re.compile(r"([A-Za-z]{3})\w*\s+(\d{4})")
_PERIOD = re.compile(r"^(?:(Q[1-4]|H[12]|9M)\s+)?FY(\d{2})$")


def _month_year(label: str) -> Optional[Tuple[int, int]]:
    m = _LAB.match(str(label or "").strip())
    if not m or m.group(1).title() not in _MONTHS:
        return None
    return _MONTHS[m.group(1).title()], int(m.group(2))


def _quarter_no(fin, label: str) -> Optional[int]:
    """1-4: position of a quarter label in its fiscal year, from the annual year-end month."""
    my = _month_year(label)
    end = _month_year(fin.period_labels[-1])
    if my is None or end is None:
        return None
    return ((my[0] - end[0] - 1) % 12) // 3 + 1


def _not_scored(reason: str) -> dict:
    return {"status": "not_scored", "reason": reason, "actual": None, "actual_period": None, "difference": None,
            "difference_pct": None, "direction": None}


def _annual_actual(fin, metric: str, unit: str, fy: int):
    """(value, label) of a full-year metric, or (None, reason)."""
    if fy > fin.years[-1]:
        return None, f"FY{fy % 100:02d} is not reported yet (latest reported year FY{fin.years[-1] % 100:02d})."
    if fy not in fin.years:
        return None, f"FY{fy % 100:02d} is not in the reported history on Screener."
    i = fin.years.index(fy)
    L = fin.lines
    label = fin.period_labels[i]
    if metric == "revenue":
        return L["sales"][i], label
    if metric == "ebitda":
        return L["ebitda"][i], label
    if metric == "net_profit":
        return L["net_profit"][i], label
    if metric == "tax_rate":
        return L["tax_rate"][i], label
    if metric == "ebitda_margin":
        return (L["ebitda"][i] / L["sales"][i], label) if L["sales"][i] else (None, "Reported revenue is zero.")
    if metric == "revenue_growth":
        if i == 0 or fin.years[i - 1] != fy - 1 or not L["sales"][i - 1]:
            return None, f"FY{(fy - 1) % 100:02d} revenue is not in the reported history, so growth cannot be computed."
        return L["sales"][i] / L["sales"][i - 1] - 1, label
    if metric == "capex":
        if unit == "pct_of_revenue":
            return (L["capex"][i] / L["sales"][i], label) if L["sales"][i] else (None, "Reported revenue is zero.")
        return L["capex"][i], label
    return None, f"The engine does not report '{metric}'."


def _interim_actual(fin, metric: str, part: str, fy: int):
    """(value, label) of a quarter, half or nine-month metric from Screener's quarterly table, or (None, reason)."""
    if metric in ("capex", "tax_rate"):
        return None, (f"Screener's quarterly table has no {metric.replace('_', ' ')}; only full-year guidance on it "
                      "can be scored.")
    labels = list(fin.quarter_labels or [])
    sales = fin.quarters.get("sales") or []
    by_no: Dict[int, int] = {}
    for j, lab in enumerate(labels):
        if fin.quarter_fy(lab) == fy and j < len(sales) and sales[j] is not None:
            no = _quarter_no(fin, lab)
            if no:
                by_no[no] = j
    need = INTERIM_QUARTERS[part]
    name = f"{part} FY{fy % 100:02d}"
    if any(n not in by_no for n in need):
        last = _month_year(labels[-1]) if labels else None
        first = _month_year(labels[0]) if labels else None
        last_fy = fin.quarter_fy(labels[-1]) if labels else None
        if last is None or last_fy is None or fy > last_fy or (fy == last_fy and max(need) > (_quarter_no(fin, labels[-1]) or 0)):
            latest = f" (latest reported quarter {labels[-1]})" if labels else ""
            return None, f"{name} is not reported yet{latest}."
        return None, (f"{name} is not in Screener's quarterly table"
                      + (f" (it starts at {labels[0]})." if first else "."))
    idx = [by_no[n] for n in need]
    label = " + ".join(labels[j] for j in idx)

    def total(key):
        vals = fin.quarters.get(key) or []
        if any(j >= len(vals) or vals[j] is None for j in idx):
            return None
        return sum(vals[j] for j in idx)

    rev = total("sales")
    if metric == "revenue":
        return rev, label
    if metric in ("ebitda", "net_profit"):
        v = total(metric)
        return (v, label) if v is not None else (None, f"Screener's quarterly table has no {metric} for {name}.")
    if metric == "ebitda_margin":
        e = total("ebitda")
        return (e / rev, label) if e is not None and rev else (None, f"No quarterly EBITDA for {name}.")
    if metric == "revenue_growth":
        pos = {lab: j for j, lab in enumerate(labels)}
        prior = []
        for j in idx:
            mon, yr = _month_year(labels[j])
            p = next((k for lab, k in pos.items() if _month_year(lab) == (mon, yr - 1)), None)
            if p is None or p >= len(sales) or sales[p] is None:
                return None, f"The year-earlier quarters of {name} are not in Screener's quarterly table."
            prior.append(sales[p])
        return (rev / sum(prior) - 1, label) if sum(prior) > 0 else (None, "Year-earlier revenue is zero.")
    return None, f"The engine does not report '{metric}'."


def actual_for(fin, metric: str, unit: str, period: str):
    """(value, period label) Screener reports for a guidance entry's metric and period, or (None, reason)."""
    m = _PERIOD.match(str(period or "").strip())
    if not m:
        return None, f"Period '{period}' is not a fiscal year, half, nine months or quarter."
    fy = 2000 + int(m.group(2))
    if m.group(1):
        return _interim_actual(fin, metric, m.group(1), fy)
    return _annual_actual(fin, metric, unit, fy)


def score_entry(g: dict, fin, tolerance: Optional[dict] = None) -> dict:
    """One guidance entry with its score: status, actual, difference (actual minus the guided value or the nearer
    end of the range; percentage points as a fraction for % metrics, ₹ Cr otherwise), difference_pct (relative,
    ₹ Cr metrics only) and direction (above / below / within)."""
    tol = {**DEFAULT_TOLERANCE, **(tolerance or {})}
    out = {k: g.get(k) for k in ("id", "metric", "label", "period", "value", "low", "high", "unit", "unit_label",
                                 "date_given", "recorded_on", "source_text")}
    metric, unit = g.get("metric"), g.get("unit")
    if not g.get("scoreable", True) or metric not in HIGHER_IS_BETTER + TWO_SIDED:
        out.update(_not_scored("Not a metric the engine reports itself; it can be scored only when the actual figure "
                               "is supplied with a source."))
        return out
    actual, info = actual_for(fin, metric, unit, g.get("period"))
    if actual is None:
        out.update(_not_scored(info))
        return out
    is_pct = unit in PCT_UNITS
    if g.get("value") is not None:
        ref = float(g["value"])
        slack = tol["point_tolerance_pp"] if is_pct else abs(ref) * tol["point_tolerance_rel"]
        diff = actual - ref
        inside = abs(diff) <= slack + 1e-12
    else:
        low, high = float(g["low"]), float(g["high"])
        inside = low - 1e-12 <= actual <= high + 1e-12
        ref = low if actual < low else high if actual > high else None
        diff = 0.0 if inside else actual - ref
    direction = "within" if inside else ("above" if diff > 0 else "below")
    if inside:
        status = "met"
    elif metric in TWO_SIDED:
        status = "missed"
    else:
        status = "beaten" if diff > 0 else "missed"
    out.update({"status": status, "reason": None, "actual": round(actual, 6 if is_pct else 2),
                "actual_period": info, "difference": round(diff, 6 if is_pct else 2),
                "difference_pct": (None if is_pct or not ref else round(diff / abs(ref), 6)),
                "direction": direction})
    return out


def track_record(scores: List[dict]) -> dict:
    """Management track record: entries, scored, met / beaten / missed / not scored, hit rate (met or beaten over
    scored) and the average miss (percentage points for % metrics, relative for ₹ Cr metrics)."""
    n = {s: sum(1 for x in scores if x["status"] == s) for s in STATUSES}
    scored = n["met"] + n["beaten"] + n["missed"]
    missed = [x for x in scores if x["status"] == "missed"]
    pp = [abs(x["difference"]) for x in missed if x.get("unit") in PCT_UNITS]
    rel = [abs(x["difference_pct"]) for x in missed if x.get("unit") not in PCT_UNITS and x.get("difference_pct") is not None]
    return {"entries": len(scores), "scored": scored, "met": n["met"], "beaten": n["beaten"], "missed": n["missed"],
            "not_scored": n["not_scored"],
            "hit_rate": round((n["met"] + n["beaten"]) / scored, 4) if scored else None,
            "average_miss_pp": round(sum(pp) / len(pp), 6) if pp else None,
            "average_miss_pct": round(sum(rel) / len(rel), 6) if rel else None}


def merge_entries(recorded: List[dict], current: List[dict]) -> List[dict]:
    """History entries plus this run's, one per (metric, label, period); this run's statement wins."""
    by = {(g.get("metric"), g.get("label"), g.get("period")): dict(g) for g in recorded or []}
    for g in current or []:
        by[(g.get("metric"), g.get("label"), g.get("period"))] = dict(g, recorded_on=g.get("recorded_on"))
    return sorted(by.values(), key=lambda g: (g.get("period") or "", g.get("metric") or "", g.get("label") or ""))


def score_guidance(entries: List[dict], fin, tolerance: Optional[dict] = None) -> dict:
    scores = [score_entry(g, fin, tolerance) for g in entries or []]
    return {"track_record": track_record(scores), "entries": scores,
            "tolerance": {**DEFAULT_TOLERANCE, **(tolerance or {})},
            "note": "Guidance is scored against reported Screener figures only and never changes the model. "
                    "difference = actual minus the guided value or the nearer end of the range (a fraction for % "
                    "metrics, i.e. 0.01 = 1 percentage point; ₹ Cr otherwise)."}


def for_run(res, output_dir=None) -> dict:
    """Scores for a run: the guidance recorded in the ticker's history file (when history is on and
    ``output_dir`` is given) plus the guidance of this run's analyst inputs."""
    from . import history

    recorded: List[dict] = []
    if output_dir is not None and history.enabled():
        recorded = history.guidance_log(history.load(history.history_path(output_dir, res.fin.symbol)))
    current = res.analyst.guidance_record() if getattr(res, "analyst", None) is not None else []
    return score_guidance(merge_entries(recorded, current), res.fin, (res.cfg or {}).get("guidance_scoring"))


def one_line(track: Optional[dict]) -> str:
    """'3 scored: 1 met, 1 beaten, 1 missed (avg miss 1.2 pp); 2 not scored' for tables; '' when no entries."""
    if not track or not track.get("entries"):
        return ""
    parts = []
    if track["scored"]:
        miss = []
        if track.get("average_miss_pp") is not None:
            miss.append(f"{track['average_miss_pp'] * 100:.1f} pp")
        if track.get("average_miss_pct") is not None:
            miss.append(f"{track['average_miss_pct']:.1%}")
        parts.append(f"{track['scored']} scored: {track['met']} met, {track['beaten']} beaten, {track['missed']} missed"
                     + (f" (avg miss {', '.join(miss)})" if miss else ""))
    if track["not_scored"]:
        parts.append(f"{track['not_scored']} not scored")
    return "; ".join(parts)
