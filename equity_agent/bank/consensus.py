"""Lender model vs Street consensus comparison (banks and NBFCs).

Consensus is shown for comparison only; it never changes the base forecast, the target price, the rating or any
other model number.

Two sources, labelled row by row:

* **market data**: Yahoo Finance analyst data via yfinance on ``MarketData.consensus`` (or consensus fields on the
  market object / dict): mean / median / high / low target, number of analysts, recommendation and current / next
  fiscal year EPS estimates (matched to FY1 / FY2 when Yahoo's year-ago EPS is within 5% of the last reported year's
  EPS).
* **analyst input**: a sourced ``consensus`` block in lender ``analyst_inputs.json`` written by the host agent.
  Supports both flat lender keys (``target_price``, ``analyst_count``, ``fy1_nii_cr``, ``fy2_nii_cr``,
  ``fy1_net_profit_cr``, ``fy2_net_profit_cr``, ``fy1_eps``, ``fy2_eps``) and the nested ``estimates`` shape
  (``target``, ``analysts``, ``estimates: {"FY27": {"nii_cr", "net_profit_cr", "eps"}}``) so host agents have one
  consistent contract across industrial and lender runs. Each sourced figure replaces the market-data figure for
  that row.
"""
from __future__ import annotations

import math
import re
from typing import Dict, List, Optional

from ..analyst_inputs import source_errors, source_text
from ..checks import HIGH, MEDIUM, Flag
from ..consensus import ANALYST, MARKET, YEAR_MATCH_TOLERANCE, fetch_enabled, parse_yahoo

_FY = re.compile(r"^FY(\d{2})E?$", re.IGNORECASE)
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

LENDER_CONSENSUS_GAP_MEDIUM = 0.20
LENDER_CONSENSUS_GAP_HIGH = 0.35
LENDER_CONSENSUS_MIN_ANALYSTS_HIGH = 5

FLAT_ESTIMATE_MAP = {
    "fy1_nii_cr": (0, "nii_cr"),
    "fy2_nii_cr": (1, "nii_cr"),
    "fy1_net_profit_cr": (0, "net_profit_cr"),
    "fy2_net_profit_cr": (1, "net_profit_cr"),
    "fy1_eps": (0, "eps"),
    "fy2_eps": (1, "eps"),
}
ESTIMATE_KEY_ALIASES = {
    "nii_cr": "nii_cr",
    "net_interest_income_cr": "nii_cr",
    "net_profit_cr": "net_profit_cr",
    "profit_attributable_cr": "net_profit_cr",
    "eps": "eps",
}
ALLOWED_TOP_KEYS = {
    "source", "as_of", "target", "target_price", "target_low", "target_high", "analysts", "analyst_count",
    "rating", "recommendation", "estimates", "note", *FLAT_ESTIMATE_MAP,
}


def _num(x) -> Optional[float]:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    val = float(x)
    return None if math.isnan(val) or math.isinf(val) else val


def _fy(label: str) -> str:
    return str(label).strip().upper().rstrip("AE")


def _diff(model: Optional[float], cons: Optional[float]) -> Optional[float]:
    return model / cons - 1.0 if model is not None and cons else None


def validate_lender_consensus(block) -> List[str]:
    """Validate ``analyst_inputs.json`` -> ``consensus`` for a lender."""
    if not isinstance(block, dict):
        return ["consensus must be an object."]
    errs = source_errors(block.get("source"), "consensus")
    unknown = [k for k in block if k not in ALLOWED_TOP_KEYS]
    if unknown:
        errs.append(f"consensus: unknown field(s) {', '.join(map(str, unknown))}.")

    pos = lambda x: _num(x) is not None and _num(x) > 0
    for key in ("target", "target_price", "target_low", "target_high"):
        if block.get(key) is not None and not pos(block[key]):
            errs.append(f"consensus.{key} must be a positive number (Rs per share).")
    if block.get("target") is not None and block.get("target_price") is not None:
        t1, t2 = _num(block["target"]), _num(block["target_price"])
        if t1 is not None and t2 is not None and abs(t1 - t2) > 1e-6:
            errs.append("consensus.target and consensus.target_price disagree; give one.")

    for key in ("analysts", "analyst_count"):
        if block.get(key) is not None and not (
            isinstance(block[key], int) and not isinstance(block[key], bool) and block[key] > 0
        ):
            errs.append(f"consensus.{key} must be a positive whole number.")
    if block.get("analysts") is not None and block.get("analyst_count") is not None:
        if block["analysts"] != block["analyst_count"]:
            errs.append("consensus.analysts and consensus.analyst_count disagree; give one.")

    if block.get("as_of") is not None and not (isinstance(block["as_of"], str) and _DATE.match(block["as_of"])):
        errs.append("consensus.as_of must be a date YYYY-MM-DD.")

    any_est = False
    for flat_key, (_idx, canon) in FLAT_ESTIMATE_MAP.items():
        if block.get(flat_key) is None:
            continue
        v = _num(block[flat_key])
        if v is None or (canon != "eps" and v <= 0):
            errs.append(f"consensus.{flat_key} must be a number" + ("" if canon == "eps" else " above 0") + ".")
        else:
            any_est = True

    est = block.get("estimates")
    if est is not None and not isinstance(est, dict):
        errs.append("consensus.estimates must map a fiscal year (e.g. 'FY27') to {nii_cr, net_profit_cr, eps}.")
        est = None
    for year, vals in (est or {}).items():
        if not _FY.match(str(year)) or not isinstance(vals, dict):
            errs.append(f"consensus.estimates: '{year}' must be a fiscal year like 'FY27' with an object of figures.")
            continue
        for k, v in vals.items():
            canon = ESTIMATE_KEY_ALIASES.get(k)
            if canon is None:
                errs.append(
                    f"consensus.estimates.{year}: unknown figure '{k}' "
                    "(for a lender use nii_cr, net_profit_cr, eps)."
                )
            elif _num(v) is None or (canon != "eps" and _num(v) <= 0):
                errs.append(
                    f"consensus.estimates.{year}.{k} must be a number"
                    + ("" if canon == "eps" else " above 0") + "."
                )
            else:
                any_est = True

    tgt = _num(block.get("target_price"))
    if tgt is None:
        tgt = _num(block.get("target"))
    if tgt is None and not any_est:
        errs.append("consensus: give a target (target_price / target) or at least one estimate.")
    lo, hi = _num(block.get("target_low")), _num(block.get("target_high"))
    if lo is not None and hi is not None and lo > hi:
        errs.append("consensus.target_low is above consensus.target_high.")
    if tgt is not None and ((lo is not None and tgt < lo) or (hi is not None and tgt > hi)):
        errs.append("consensus target must lie between target_low and target_high.")
    return errs


block_errors = validate_lender_consensus


def _normalise_analyst_block(block: Optional[dict], fc_labels: List[str]) -> dict:
    if not block:
        return {}
    tgt = _num(block.get("target_price"))
    if tgt is None:
        tgt = _num(block.get("target"))
    analysts = block.get("analyst_count") if block.get("analyst_count") is not None else block.get("analysts")
    rec = block.get("rating") if block.get("rating") is not None else block.get("recommendation")
    by_idx: Dict[int, Dict[str, float]] = {}
    fy_to_idx = {_fy(lab): i for i, lab in enumerate(fc_labels)}
    for year, vals in (block.get("estimates") or {}).items():
        idx = fy_to_idx.get(_fy(year))
        if idx is None or not isinstance(vals, dict):
            continue
        slot = by_idx.setdefault(idx, {})
        for k, v in vals.items():
            canon = ESTIMATE_KEY_ALIASES.get(k)
            if canon and _num(v) is not None:
                slot[canon] = float(v)
    for flat_key, (idx, canon) in FLAT_ESTIMATE_MAP.items():
        if block.get(flat_key) is not None and _num(block[flat_key]) is not None:
            by_idx.setdefault(idx, {})[canon] = float(block[flat_key])
    return {
        "target": tgt,
        "target_low": _num(block.get("target_low")),
        "target_high": _num(block.get("target_high")),
        "analysts": int(analysts) if analysts else None,
        "rating": str(rec) if rec else None,
        "as_of": block.get("as_of"),
        "source": block.get("source"),
        "by_idx": by_idx,
    }


def extract_market_consensus(md, symbol: str = "", cfg: Optional[dict] = None) -> dict:
    """Normalise consensus fields from ``MarketData`` or a market dict; {} when absent or disabled."""
    if not fetch_enabled(cfg) or md is None:
        return {}
    raw: dict = {}
    if isinstance(md, dict):
        raw = dict(md.get("consensus") or md)
    else:
        raw = dict(getattr(md, "consensus", None) or {})
        if not raw:
            # check direct attributes if set on a mock/custom market object
            for k in ("target_mean", "targetMeanPrice", "target_price", "target"):
                if getattr(md, k, None) is not None:
                    raw = {attr: getattr(md, attr) for attr in dir(md) if not attr.startswith("_")
                           and not callable(getattr(md, attr, None))}
                    break
    if not raw:
        return {}
    tick = f"{symbol.upper()}.NS" if symbol and not symbol.upper().endswith((".NS", ".BO")) else symbol
    if "info" in raw or "earnings_estimate" in raw:
        parsed = parse_yahoo(raw, tick, str(raw.get("fetched_at") or ""))
        if parsed:
            return parsed
    # handle raw Yahoo info keys placed directly in the dict
    if any(k in raw for k in ("targetMeanPrice", "targetMedianPrice", "numberOfAnalystOpinions")):
        parsed = parse_yahoo({"info": raw, "earnings_estimate": raw.get("earnings_estimate") or []},
                             tick, str(raw.get("fetched_at") or ""))
        if parsed:
            raw = {**raw, **parsed}
    out: dict = {}
    tgt = _num(raw.get("target_mean"))
    if tgt is None:
        tgt = _num(raw.get("target_price"))
    if tgt is None:
        tgt = _num(raw.get("target"))
    if tgt is not None and tgt > 0:
        out["target_mean"] = tgt
    for key, aliases in (
        ("target_median", ("target_median", "targetMedianPrice")),
        ("target_high", ("target_high", "targetHighPrice")),
        ("target_low", ("target_low", "targetLowPrice")),
        ("recommendation_mean", ("recommendation_mean", "recommendationMean")),
    ):
        for a in aliases:
            v = _num(raw.get(a))
            if v is not None and v > 0:
                out[key] = v
                break
    for a in ("analysts", "analyst_count", "numberOfAnalystOpinions"):
        n = _num(raw.get(a))
        if n and n > 0:
            out["analysts"] = int(n)
            break
    rec = raw.get("recommendation") or raw.get("recommendationKey") or raw.get("rating")
    if rec and str(rec).lower() != "none":
        out["recommendation"] = str(rec).replace("_", " ")
    years: Dict[str, dict] = {}
    if isinstance(raw.get("years"), dict):
        for slot in ("current", "next"):
            if isinstance(raw["years"].get(slot), dict):
                years[slot] = dict(raw["years"][slot])
    for flat_key, (idx, canon) in FLAT_ESTIMATE_MAP.items():
        v = _num(raw.get(flat_key))
        if v is not None and (canon == "eps" or v > 0):
            slot = "current" if idx == 0 else "next"
            years.setdefault(slot, {})[canon] = v
    if years:
        out["years"] = years
    if not out or ("target_mean" not in out and "years" not in out):
        return {}
    out["source"] = str(raw.get("source") or (f"Yahoo Finance analyst data via yfinance ({tick})" if tick
                                              else "Yahoo Finance via yfinance"))
    out["fetched_at"] = str(raw.get("fetched_at") or getattr(md, "fetched_at", "") or "")
    return out


def compare_lender_consensus(fin, forecast, val, market=None, block: Optional[dict] = None,
                             cfg: Optional[dict] = None) -> Optional[dict]:
    """Build lender Model vs Consensus comparison dict, or None when neither source has consensus data."""
    mkt = extract_market_consensus(market, symbol=fin.symbol, cfg=cfg)
    labels = forecast.year_labels
    blk = _normalise_analyst_block(block, labels)
    if not mkt and not blk:
        return None

    F = forecast.lines
    notes: List[str] = []
    sources: Dict[str, str] = {}
    if blk and blk.get("source"):
        sources[ANALYST] = (
            source_text(blk["source"]) + (f"; consensus as of {blk['as_of']}" if blk.get("as_of") else "")
        )
    if mkt:
        fetched = mkt.get("fetched_at") or "n/a"
        sources[MARKET] = f"{mkt.get('source', 'Yahoo Finance via yfinance')}, fetched {fetched}"

    # Match market-data fiscal years to FY1 / FY2 via year-ago EPS when Yahoo supplies it
    ymap: Dict[int, dict] = {}
    years = mkt.get("years") or {}
    if years:
        cur = years.get("current") or {}
        ago_eps = _num(cur.get("year_ago_eps"))
        if ago_eps is not None:
            shares = fin.shares_cr
            eps_refs = [
                x for x in (
                    fin.eps[-1] if fin.eps else None,
                    fin.lines["profit_for_pe"][-1] / shares if shares else None,
                    fin.lines["profit_attributable"][-1] / shares if shares else None,
                )
                if x
            ]
            eps_ok = bool(eps_refs and any(abs(ago_eps / x - 1.0) <= YEAR_MATCH_TOLERANCE for x in eps_refs))
            if eps_ok:
                ymap = {
                    0: {k: v for k, v in cur.items() if "revenue" not in k},
                    1: {k: v for k, v in (years.get("next") or {}).items() if "revenue" not in k},
                }
            else:
                notes.append(
                    f"Yahoo's fiscal-year EPS estimates are not shown: its year-ago EPS ({ago_eps:,.2f}) does not "
                    f"match {fin.year_labels[-1]} reported EPS within {YEAR_MATCH_TOLERANCE:.0%}, so the fiscal "
                    "years cannot be matched."
                )
        else:
            # Direct current/next estimates without year_ago_eps (excluding industrial revenue fields)
            ymap = {
                0: {k: v for k, v in cur.items() if "revenue" not in k},
                1: {k: v for k, v in (years.get("next") or {}).items() if "revenue" not in k},
            }

    rows: List[dict] = []

    def add(key: str, item: str, unit: str, model_val: Optional[float], cons_val: Optional[float],
            source: str, detail: str = ""):
        if cons_val is None:
            return
        rows.append({
            "key": key,
            "item": item,
            "unit": unit,
            "model": model_val,
            "consensus": cons_val,
            "difference": _diff(model_val, cons_val),
            "source": source,
            "detail": detail,
        })

    if blk.get("target") is not None:
        rng = (
            f"range {blk['target_low']:,.0f}-{blk['target_high']:,.0f}"
            if blk.get("target_low") is not None and blk.get("target_high") is not None else ""
        )
        n_txt = f"{blk['analysts']} analysts" if blk.get("analysts") else ""
        add("target", "12-month target price", "Rs", val.target_price, float(blk["target"]), ANALYST,
            "; ".join(x for x in (n_txt, rng) if x))
        tgt_src, analysts, rec = ANALYST, blk.get("analysts"), blk.get("rating")
        lo, hi = blk.get("target_low"), blk.get("target_high")
    elif mkt.get("target_mean") is not None:
        bits = [f"mean of {mkt['analysts']} analysts" if mkt.get("analysts") else "mean"]
        if mkt.get("target_median") is not None:
            bits.append(f"median {mkt['target_median']:,.0f}")
        if mkt.get("target_low") is not None and mkt.get("target_high") is not None:
            bits.append(f"range {mkt['target_low']:,.0f}-{mkt['target_high']:,.0f}")
        add("target", "12-month target price", "Rs", val.target_price, float(mkt["target_mean"]), MARKET,
            "; ".join(bits))
        tgt_src, analysts, rec = MARKET, mkt.get("analysts"), mkt.get("recommendation")
        lo, hi = mkt.get("target_low"), mkt.get("target_high")
    else:
        tgt_src = None
        analysts = blk.get("analysts") or mkt.get("analysts")
        rec = blk.get("rating") or mkt.get("recommendation")
        lo, hi = None, None

    by_idx = blk.get("by_idx") or {}
    for t in (0, 1):
        if t >= len(labels):
            break
        lab = labels[t]
        b = by_idx.get(t, {})
        m = ymap.get(t, {})
        model_vals = {
            "nii_cr": F["nii"][t],
            "net_profit_cr": F["profit_attributable"][t],
            "eps": F["eps"][t],
        }
        spec = (
            ("nii_cr", "net interest income", "Rs Cr"),
            ("net_profit_cr", "attributable profit", "Rs Cr"),
            ("eps", "EPS", "Rs"),
        )
        for k, name, unit in spec:
            if b.get(k) is not None:
                add(f"{k}_fy{t + 1}", f"{lab} {name}", unit, model_vals[k], float(b[k]), ANALYST)
            elif m.get(k) is not None and _num(m[k]) is not None:
                n_est = m.get("eps_analysts") if k == "eps" else None
                detail = (f"mean of {n_est} analysts" if n_est else "") + ("; normalised EPS" if k == "eps" else "")
                add(f"{k}_fy{t + 1}", f"{lab} {name}", unit, model_vals[k], float(m[k]), MARKET, detail.lstrip("; "))

    if not rows:
        return None
    target_row = next((r for r in rows if r["key"] == "target"), None)
    cons_target = target_row["consensus"] if target_row else None
    return {
        "rows": rows,
        "sources": {k: v for k, v in sources.items() if any(r["source"] == k for r in rows)},
        "notes": notes,
        "price": val.price,
        "model_target": val.target_price,
        "consensus_target": cons_target,
        "target_source": tgt_src,
        "target_gap": _diff(val.target_price, cons_target),
        "model_upside": val.upside,
        "consensus_upside": (cons_target / val.price - 1.0) if cons_target and val.price else None,
        "consensus_target_low": lo,
        "consensus_target_high": hi,
        "analysts": analysts,
        "analyst_count": analysts,
        "recommendation": rec,
        "model_rating": val.rating,
        "statement": "Consensus is shown for comparison only; it does not change any model number.",
    }


compare = compare_lender_consensus


def lender_gap_flag(cmp: Optional[dict], cfg: Optional[dict] = None) -> Optional[Flag]:
    """CONSENSUS_GAP for lenders: medium at >= 20% target gap; high at >= 35% with >= 5 analysts."""
    if not cmp or cmp.get("target_gap") is None:
        return None
    bc = ((cfg or {}).get("bank") or {}).get("checks") or {}
    med = float(bc.get("consensus_gap_medium", LENDER_CONSENSUS_GAP_MEDIUM))
    high = float(bc.get("consensus_gap_high", LENDER_CONSENSUS_GAP_HIGH))
    min_analysts = int(bc.get("consensus_gap_high_min_analysts", LENDER_CONSENSUS_MIN_ANALYSTS_HIGH))
    gap = float(cmp["target_gap"])
    if abs(gap) < med - 1e-12:
        return None
    analysts = int(cmp.get("analysts") or 0)
    if abs(gap) >= high - 1e-12 and analysts >= min_analysts:
        sev, limit = HIGH, high
    else:
        sev, limit = MEDIUM, med
    return Flag(
        "CONSENSUS_GAP",
        sev,
        f"The model target Rs {cmp['model_target']:,.0f} is {abs(gap):.0%} "
        f"{'above' if gap > 0 else 'below'} the consensus target Rs {cmp['consensus_target']:,.0f} "
        f"({cmp['target_source']}"
        + (f", {analysts} analysts" if analysts else "")
        + f"; limit {limit:.0%}). Consensus does not change the model; explain in the narrative what the model "
          "assumes on margins, credit costs, growth or cost of equity that the street does not, or the reverse.",
        gap,
    )


gap_flag = lender_gap_flag


def to_summary(cmp: Optional[dict]) -> Optional[dict]:
    """Round lender consensus comparison for ``summary.json`` and ``research_pack.json``."""
    if not cmp:
        return None
    r = lambda x, d=4: (round(x, d) + 0.0) if isinstance(x, float) else x
    out = {k: r(v) for k, v in cmp.items() if k not in ("rows",)}
    out["rows"] = [
        {k: r(v, 2 if k in ("model", "consensus") else 4) for k, v in row.items()}
        for row in cmp["rows"]
    ]
    return out
