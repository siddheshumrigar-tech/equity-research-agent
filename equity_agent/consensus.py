"""Model vs consensus: the street's target and estimates next to the model's. Consensus never changes the model.

Two sources, each row labelled with its own:

* **market data**: Yahoo Finance analyst data through yfinance (``download``), fetched with the rest of the market
  data and cached in the same file (``MarketData.consensus``). Optional: a failure adds a warning and nothing else.
  It has the mean / median / high / low target, the number of analysts, the recommendation and, for the current
  and the next fiscal year, EPS and revenue estimates. It has no EBITDA estimate. Yahoo does not name the fiscal
  year of an estimate; the two years are matched to the model's FY1 / FY2 only when Yahoo's year-ago revenue (else
  its year-ago EPS) is within ``YEAR_MATCH_TOLERANCE`` of the last reported year, otherwise they are left out (spike:
  ``docs/upgrade/step7-consensus-spike.md``).
* **analyst input**: a sourced ``consensus`` block in ``analyst_inputs.json`` written by the host agent (a broker
  note, an exchange or data-vendor page). Each figure it gives replaces the market-data figure for that row. Its
  optional ``quarters`` map (``{"Dec 2026": {revenue_cr, ebitda_cr, eps}}``) is the only source of quarterly
  consensus; only the earnings preview / recap notes (``earnings_note.py``) read it.

``compare`` builds the rows (target, FY1 / FY2 revenue, EBITDA, EPS: model, consensus, difference, source);
``gap_flag`` raises ``CONSENSUS_GAP`` (low / medium, config ``checks.consensus_gap_low`` / ``_medium``) when the
model target is far from the consensus target. For industrial companies only.
"""
from __future__ import annotations

import math
import re
import time
from typing import Dict, List, Optional

MARKET, ANALYST = "market data", "analyst input"
YEAR_MATCH_TOLERANCE = 0.05  # Yahoo year-ago revenue vs last reported revenue
INFO_KEYS = ("targetMeanPrice", "targetMedianPrice", "targetHighPrice", "targetLowPrice", "numberOfAnalystOpinions",
             "recommendationKey", "recommendationMean", "currency", "financialCurrency")
TABLE_COLS = {"earnings_estimate": ("period", "avg", "low", "high", "yearAgoEps", "numberOfAnalysts", "currency"),
              "revenue_estimate": ("period", "avg", "low", "high", "yearAgoRevenue", "numberOfAnalysts", "currency")}
PERIODS = {"0y": "current", "+1y": "next"}
ESTIMATE_KEYS = ("revenue_cr", "ebitda_cr", "eps")
_FY = re.compile(r"^FY(\d{2})E?$", re.IGNORECASE)
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
GAP_LOW, GAP_MEDIUM = 0.15, 0.30


def _num(x) -> Optional[float]:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    x = float(x)
    return None if math.isnan(x) or math.isinf(x) else x


# --------------------------------------------------------------------------- #
# market data (yfinance)
# --------------------------------------------------------------------------- #
def _records(df, cols) -> List[dict]:
    """A yfinance estimate table (pandas, indexed by period) as plain records with the columns kept."""
    if df is None or getattr(df, "empty", True):
        return []
    out = []
    for period, row in df.iterrows():
        rec = {"period": str(period)}
        for c in cols[1:]:
            if c in row.index:
                v = row[c]
                rec[c] = v if isinstance(v, str) else _num(float(v)) if v is not None and v == v else None
        out.append(rec)
    return out


def raw_from_ticker(ticker) -> dict:
    """The few analyst fields this module uses, as plain JSON (the shape of the saved test samples)."""
    raw: dict = {"info": {}, "earnings_estimate": [], "revenue_estimate": []}
    info = ticker.info or {}
    raw["info"] = {k: info.get(k) for k in INFO_KEYS}
    for name, cols in TABLE_COLS.items():
        try:
            raw[name] = _records(getattr(ticker, name), cols)
        except Exception:  # one table missing does not lose the rest
            raw[name] = []
    return raw


def parse_yahoo(raw: dict, tick: str = "", fetched_at: str = "") -> dict:
    """Normalise ``raw_from_ticker`` output. {} when Yahoo has neither a target nor an estimate in rupees."""
    info = raw.get("info") or {}
    cur = info.get("currency") or info.get("financialCurrency")
    out: dict = {}
    if cur in (None, "INR"):
        for key, src in (("target_mean", "targetMeanPrice"), ("target_median", "targetMedianPrice"),
                         ("target_high", "targetHighPrice"), ("target_low", "targetLowPrice"),
                         ("recommendation_mean", "recommendationMean")):
            v = _num(info.get(src))
            if v is not None and v > 0:
                out[key] = v
        n = _num(info.get("numberOfAnalystOpinions"))
        if n:
            out["analysts"] = int(n)
        if info.get("recommendationKey") and info["recommendationKey"] != "none":
            out["recommendation"] = str(info["recommendationKey"]).replace("_", " ")
    years: Dict[str, dict] = {}
    for rec in raw.get("earnings_estimate") or []:
        slot = PERIODS.get(rec.get("period"))
        if slot and rec.get("currency", "INR") == "INR" and _num(rec.get("avg")) is not None:
            years.setdefault(slot, {}).update(
                eps=_num(rec["avg"]), eps_low=_num(rec.get("low")), eps_high=_num(rec.get("high")),
                eps_analysts=int(_num(rec.get("numberOfAnalysts")) or 0), year_ago_eps=_num(rec.get("yearAgoEps")))
    for rec in raw.get("revenue_estimate") or []:
        slot = PERIODS.get(rec.get("period"))
        avg = _num(rec.get("avg"))
        if slot and rec.get("currency", "INR") == "INR" and avg is not None and avg > 0:
            ago = _num(rec.get("yearAgoRevenue"))
            years.setdefault(slot, {}).update(
                revenue_cr=avg / 1e7, revenue_analysts=int(_num(rec.get("numberOfAnalysts")) or 0),
                year_ago_revenue_cr=ago / 1e7 if ago else None)
    if years:
        out["years"] = years
    if not out or ("target_mean" not in out and "years" not in out):
        return {}
    out["source"] = f"Yahoo Finance analyst data via yfinance ({tick})" if tick else "Yahoo Finance via yfinance"
    out["fetched_at"] = fetched_at
    return out


def download(yf, tick: str) -> dict:
    """Consensus for one Yahoo ticker (one ``Ticker`` object: the info call and two estimate tables)."""
    return parse_yahoo(raw_from_ticker(yf.Ticker(tick)), tick, time.strftime("%Y-%m-%d %H:%M"))


def fetch_enabled(cfg: Optional[dict]) -> bool:
    import os

    env = os.environ.get("EQUITY_AGENT_CONSENSUS", "").strip().lower()
    if env:
        return env not in ("0", "false", "no", "off")
    return bool(((cfg or {}).get("consensus") or {}).get("fetch", True))


# --------------------------------------------------------------------------- #
# analyst input block
# --------------------------------------------------------------------------- #
def block_errors(block) -> List[str]:
    """Validation of ``analyst_inputs.json`` -> ``consensus``."""
    from .analyst_inputs import source_errors

    if not isinstance(block, dict):
        return ["consensus must be an object."]
    errs = source_errors(block.get("source"), "consensus")
    pos = lambda x: _num(x) is not None and _num(x) > 0
    for key in ("target", "target_low", "target_high"):
        if block.get(key) is not None and not pos(block[key]):
            errs.append(f"consensus.{key} must be a positive number (Rs per share).")
    if block.get("analysts") is not None and not (isinstance(block["analysts"], int) and block["analysts"] > 0):
        errs.append("consensus.analysts must be a positive whole number.")
    if block.get("as_of") is not None and not (isinstance(block["as_of"], str) and _DATE.match(block["as_of"])):
        errs.append("consensus.as_of must be a date YYYY-MM-DD.")
    est = block.get("estimates")
    if est is not None and not isinstance(est, dict):
        errs.append("consensus.estimates must map a fiscal year (e.g. 'FY27') to {revenue_cr, ebitda_cr, eps}.")
        est = None
    quarters = block.get("quarters")
    if quarters is not None and not isinstance(quarters, dict):
        errs.append("consensus.quarters must map a quarter (e.g. 'Dec 2026') to {revenue_cr, ebitda_cr, eps}.")
        quarters = None
    from .results_day import quarter_key

    any_est = False
    for name, period_ok, what, periods in (("estimates", lambda p: bool(_FY.match(p)), "a fiscal year like 'FY27'", est),
                                           ("quarters", lambda p: quarter_key(p) is not None,
                                            "a quarter like 'Dec 2026' (month and year)", quarters)):
        for year, vals in (periods or {}).items():
            if not period_ok(str(year)) or not isinstance(vals, dict):
                errs.append(f"consensus.{name}: '{year}' must be {what} with an object of figures.")
                continue
            for k, v in vals.items():
                if k not in ESTIMATE_KEYS:
                    errs.append(f"consensus.{name}.{year}: unknown figure '{k}' (use {', '.join(ESTIMATE_KEYS)}).")
                elif _num(v) is None or (k != "eps" and _num(v) <= 0):
                    errs.append(f"consensus.{name}.{year}.{k} must be a number"
                                + ("" if k == "eps" else " above 0") + ".")
                else:
                    any_est = True
    if block.get("target") is None and not any_est:
        errs.append("consensus: give a target or at least one estimate.")
    lo, hi, t = (_num(block.get(k)) for k in ("target_low", "target_high", "target"))
    if lo is not None and hi is not None and lo > hi:
        errs.append("consensus.target_low is above consensus.target_high.")
    if t is not None and ((lo is not None and t < lo) or (hi is not None and t > hi)):
        errs.append("consensus.target must lie between target_low and target_high.")
    return errs


SCHEMA_EXAMPLE = {"as_of": "YYYY-MM-DD", "target": 3400, "target_low": 2900, "target_high": 4100, "analysts": 38,
                  "rating": "buy (free text, as the source states it)",
                  "estimates": {"FY27": {"revenue_cr": 293000, "ebitda_cr": 78000, "eps": 154.0},
                                "FY28": {"revenue_cr": 307000, "eps": 161.0}},
                  "quarters": {"Dec 2026": {"revenue_cr": 74500, "ebitda_cr": 19800, "eps": 38.5}},
                  "source": {"type": "other", "title": "Consensus page of a data vendor or a broker note",
                             "url": "https://...", "date": "YYYY-MM-DD"}}


# --------------------------------------------------------------------------- #
# comparison
# --------------------------------------------------------------------------- #
def _fy(label: str) -> str:
    return label.upper().rstrip("E")


def _diff(model: Optional[float], cons: Optional[float]) -> Optional[float]:
    return model / cons - 1 if model is not None and cons else None


def compare(fin, forecast, val, market: Optional[dict] = None, block: Optional[dict] = None) -> Optional[dict]:
    """Model vs consensus rows, or None when there is no consensus from either source.

    ``market``: ``MarketData.consensus`` (``parse_yahoo``); ``block``: the validated analyst-input block."""
    market, block = market or {}, block or {}
    if not market and not block:
        return None
    from .analyst_inputs import source_text

    F, labels = forecast.lines, forecast.year_labels
    notes: List[str] = []
    sources: Dict[str, str] = {}
    if block:
        sources[ANALYST] = (source_text(block["source"])
                            + (f"; consensus as of {block['as_of']}" if block.get("as_of") else ""))
    if market:
        sources[MARKET] = f"{market.get('source', 'Yahoo Finance via yfinance')}, fetched {market.get('fetched_at') or 'n/a'}"

    # Yahoo's current / next fiscal year -> the model's FY1 / FY2: only when its year-ago figures are the last
    # reported year's (revenue within the tolerance; else EPS, reported or excluding exceptional items)
    ymap: Dict[int, dict] = {}
    years = market.get("years") or {}
    if years:
        cur = years.get("current") or {}
        ago, last = cur.get("year_ago_revenue_cr"), fin.lines["sales"][-1]
        rev_ok = bool(ago and last and abs(ago / last - 1) <= YEAR_MATCH_TOLERANCE)
        ago_eps = cur.get("year_ago_eps")
        eps_refs = [x for x in ((fin.eps[-1] if fin.eps else None),
                                fin.lines["profit_for_pe"][-1] / fin.shares_cr if fin.shares_cr else None) if x]
        eps_ok = bool(ago_eps and any(abs(ago_eps / x - 1) <= YEAR_MATCH_TOLERANCE for x in eps_refs))
        if rev_ok or eps_ok:
            keep = (lambda y: y) if rev_ok else (lambda y: {k: v for k, v in y.items() if "revenue" not in k})
            ymap = {0: keep(cur), 1: keep(years.get("next") or {})}
            if not rev_ok and cur.get("revenue_cr") is not None:
                notes.append("Yahoo's revenue estimates are not shown: its year-ago revenue "
                             + (f"({ago:,.0f} Cr) " if ago else "") + f"does not match {fin.year_labels[-1]} "
                             f"reported revenue ({last:,.0f} Cr); the fiscal years are matched on EPS.")
        else:
            notes.append("Yahoo's fiscal-year estimates are not shown: neither its year-ago revenue "
                         + (f"({ago:,.0f} Cr) " if ago else "") + f"nor its year-ago EPS matches {fin.year_labels[-1]} "
                         f"as reported within {YEAR_MATCH_TOLERANCE:.0%}, so the years cannot be matched.")
    best = {_fy(k): v for k, v in (block.get("estimates") or {}).items()}

    rows: List[dict] = []

    def add(key, item, unit, model, cons, source, detail=""):
        if cons is None:
            return
        rows.append({"key": key, "item": item, "unit": unit, "model": model, "consensus": cons,
                     "difference": _diff(model, cons), "source": source, "detail": detail})

    # target
    if block.get("target") is not None:
        rng = (f"range {block['target_low']:,.0f}-{block['target_high']:,.0f}"
               if block.get("target_low") is not None and block.get("target_high") is not None else "")
        n = f"{block['analysts']} analysts" if block.get("analysts") else ""
        add("target", "12-month target price", "Rs", val.target_price, float(block["target"]), ANALYST,
            "; ".join(x for x in (n, rng) if x))
        tgt_src, analysts, rec = ANALYST, block.get("analysts"), block.get("rating")
        lo, hi = block.get("target_low"), block.get("target_high")
    elif market.get("target_mean") is not None:
        bits = [f"mean of {market['analysts']} analysts" if market.get("analysts") else "mean"]
        if market.get("target_median") is not None:
            bits.append(f"median {market['target_median']:,.0f}")
        if market.get("target_low") is not None and market.get("target_high") is not None:
            bits.append(f"range {market['target_low']:,.0f}-{market['target_high']:,.0f}")
        add("target", "12-month target price", "Rs", val.target_price, market["target_mean"], MARKET, "; ".join(bits))
        tgt_src, analysts, rec = MARKET, market.get("analysts"), market.get("recommendation")
        lo, hi = market.get("target_low"), market.get("target_high")
    else:
        tgt_src, analysts, rec, lo, hi = None, None, None, None, None

    shares = fin.shares_cr
    for t in (0, 1):
        if t >= len(labels):
            break
        lab = labels[t]
        b, m = best.get(_fy(lab), {}), ymap.get(t, {})
        model = {"revenue_cr": F["sales"][t], "ebitda_cr": F["ebitda"][t], "eps": F["profit_attributable"][t] / shares}
        for k, name, unit in (("revenue_cr", "revenue", "Rs Cr"), ("ebitda_cr", "EBITDA", "Rs Cr"), ("eps", "EPS", "Rs")):
            if b.get(k) is not None:
                add(f"{k}_fy{t + 1}", f"{lab} {name}", unit, model[k], float(b[k]), ANALYST)
            elif m.get(k) is not None:
                n = m.get("eps_analysts" if k == "eps" else "revenue_analysts")
                add(f"{k}_fy{t + 1}", f"{lab} {name}", unit, model[k], float(m[k]), MARKET,
                    (f"mean of {n} analysts" if n else "") + ("; normalised EPS" if k == "eps" else ""))
    if not rows:
        return None
    target_row = next((r for r in rows if r["key"] == "target"), None)
    cons_target = target_row["consensus"] if target_row else None
    return {
        "rows": rows, "sources": {k: v for k, v in sources.items() if any(r["source"] == k for r in rows)},
        "notes": notes, "price": val.price,
        "model_target": val.target_price, "consensus_target": cons_target, "target_source": tgt_src,
        "target_gap": _diff(val.target_price, cons_target),
        "model_upside": val.upside, "consensus_upside": (cons_target / val.price - 1) if cons_target else None,
        "consensus_target_low": lo, "consensus_target_high": hi, "analysts": analysts, "recommendation": rec,
        "model_rating": val.rating,
        "statement": "Consensus is shown for comparison only; it does not change any model number.",
    }


def gap_flag(cmp: Optional[dict], cfg: Optional[dict] = None):
    """CONSENSUS_GAP: the model target is more than the configured distance from the consensus target."""
    if not cmp or cmp.get("target_gap") is None:
        return None
    from .checks import LOW, MEDIUM, Flag

    c = (cfg or {}).get("checks", {})
    low, med = float(c.get("consensus_gap_low", GAP_LOW)), float(c.get("consensus_gap_medium", GAP_MEDIUM))
    gap = cmp["target_gap"]
    if abs(gap) <= low:
        return None
    sev, limit = (MEDIUM, med) if abs(gap) > med else (LOW, low)
    return Flag("CONSENSUS_GAP", sev,
                f"The model target Rs {cmp['model_target']:,.0f} is {abs(gap):.0%} {'above' if gap > 0 else 'below'} "
                f"the consensus target Rs {cmp['consensus_target']:,.0f} ({cmp['target_source']}"
                + (f", {cmp['analysts']} analysts" if cmp.get("analysts") else "")
                + f"; limit {limit:.0%}). Consensus does not change the model; say what the model assumes that the "
                  "street does not, or the reverse.", gap)


def to_summary(cmp: Optional[dict]) -> Optional[dict]:
    """The comparison for ``summary.json`` and the research pack (rounded)."""
    if not cmp:
        return None
    r = lambda x, d=4: round(x, d) if isinstance(x, float) else x
    out = {k: r(v) for k, v in cmp.items() if k not in ("rows",)}
    out["rows"] = [{k: r(v, 2 if k in ("model", "consensus") else 4) for k, v in row.items()} for row in cmp["rows"]]
    return out
