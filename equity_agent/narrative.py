"""Narrative written by the host agent: ``<SYMBOL>_narrative.json``.

The tool never writes opinions. The host agent (Claude, Hermes, ...) reads
``<SYMBOL>_research_pack.json``, researches the company (annual report, earnings calls,
exchange filings, industry sources) and writes the narrative. Rules enforced here:

* every factual claim cites a source with a marker like ``[2]`` that refers to
  ``sources[].id``; unknown markers are errors
* model numbers are written as tokens, e.g. ``{{target_price}}``, and filled in by the
  renderer, so text and model cannot disagree; unknown tokens are errors
* any other number in a sentence without a citation marker produces a lint warning
* ``flag_responses`` must answer every high-severity model flag
* ``headline`` and at least three ``thesis_points`` are required; all other sections are
  optional and are left out of the PDF when missing
* a framework that is present must be complete: 6 PESTLE factors, 5 Porter forces, >= 3 points per SWOT
  quadrant, ESG as separate environmental / social / governance texts
* a risk's ``shock`` ``{driver, delta, years}`` re-runs the model to compute its effect on the target; a plain
  ``impact_on_tp_pct`` is range-checked and shown as an analyst estimate
* ``market_sizing`` ``{text?, markets: [{market, level: TAM|SAM|SOM, metric, base_year, base_value, target_year?,
  target_value?, source_ids}]}``: every row cites existing ``sources[].id``; values come from the cited research and
  the engine computes only the CAGR (``market_cagr``)
* ``value_chain`` ``{text?, stages: [{stage, description, company_role: present|partial|absent, key_players?}]}``
  with at least two stages
* ``review`` ``{reviewed_by, role, date}`` records a human analyst's review; without it the disclosures say the
  report was not reviewed
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .analyst_inputs import SOURCE_TYPES
from .capital_allocation import capital_allocation
from .errors import InputValidationError
from .model_engine import forecast_revenue_cagr
from .ratios import latest_actual

TOKEN_RE = re.compile(r"\{\{\s*([a-z0-9_.]+)\s*\}\}")
CITE_RE = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
NUM_RE = re.compile(r"(?<![A-Za-z])(\d[\d,]*(?:\.\d+)?)\s*(%|x|bn|cr|crore|mn|lakh|bps)?", re.I)
PORTER_FORCES = ("new_entrants", "supplier_power", "buyer_power", "substitutes", "rivalry")
PORTER_LABELS = {"new_entrants": "Threat of new entrants", "supplier_power": "Bargaining power of suppliers",
                 "buyer_power": "Bargaining power of buyers", "substitutes": "Threat of substitutes",
                 "rivalry": "Competitive rivalry"}
RATINGS = ("low", "moderate", "high")
PESTLE = ("political", "economic", "social", "technological", "legal", "environmental")
SWOT = ("strengths", "weaknesses", "opportunities", "threats")
TEXT_SECTIONS = ("company_overview", "business_model", "management", "industry", "esg")
# Canonical chart keys a thesis point may name in ``exhibit``. A chart already shown elsewhere in the report is not
# redrawn: the thesis point (or the later section) prints "See Exhibit N" instead.
THESIS_EXHIBITS = {
    "rev_ebitda": "Revenue and EBITDA margin",
    "margins": "EBITDA and net margin",
    "fcf": "Cash generation: CFO and CFO - capex",
    "roe": "ROE and ROCE vs the cost of capital",
    "wc_days": "Working-capital days (reported)",
    "peers_pe": "Trailing P/E vs peers",
    "price": "12-month price vs the Nifty 50",
    "quarterly_margin": "Quarterly revenue and EBITDA margin",
    "revenue_build": "Revenue by segment (needs analyst_inputs.revenue_build)",
    "segment_mix": "Segment share of revenue (analyst segments or the revenue build)",
    "cc_growth": "Constant-currency vs reported revenue growth (IT services revenue build)",
    "peer_scatter": "Peer valuation: EV/EBITDA against 3-year revenue growth",
}
MARKET_SHARE_TOLERANCE = 0.005  # shares may sum to at most 100% + this (rounding)
MARKET_LEVELS = ("TAM", "SAM", "SOM")  # total / serviceable / obtainable market
VALUE_CHAIN_ROLES = ("present", "partial", "absent")  # the company's role in a value-chain stage
VALUE_CHAIN_MIN = 2  # stages in a value chain
ESG = ("environmental", "social", "governance")
SWOT_MIN = 3  # bullets per SWOT quadrant
REVIEW_KEYS = ("reviewed_by", "role", "date")
RISK_PCT_RANGE = (-0.9, 0.9)  # a plain impact_on_tp_pct (analyst estimate): fraction of the target
SHOCK_LIMITS = {"pct": 0.20, "days": 120.0, "x": 3.0}  # largest |delta| per driver unit (0.20 = 20 pp)


@dataclass
class RiskImpact:
    """Effect of one narrative risk on the 12-month target.

    ``basis`` is "model" when the risk gives a ``shock`` (the model re-runs with the driver change) or "analyst
    estimate" for a plain ``impact_on_tp_pct``."""
    pct: float
    target: float
    basis: str
    description: str = ""

    def to_dict(self) -> dict:
        return {"impact_on_target": round(self.pct, 4), "target_if_it_happens": round(self.target, 2),
                "basis": self.basis, "shock": self.description or None}


@dataclass
class Narrative:
    data: dict
    tokens: Dict[str, str]
    lint: List[str] = field(default_factory=list)
    path: str = ""
    risk_impacts: List[Optional[RiskImpact]] = field(default_factory=list)  # aligned with data["risks"]

    @property
    def flag_responses(self) -> Dict[str, str]:
        return self.data.get("flag_responses", {}) or {}

    @property
    def review(self) -> Optional[dict]:
        """``{reviewed_by, role, date}`` when a human analyst reviewed the report, else None."""
        rv = self.data.get("review")
        return dict(rv) if isinstance(rv, dict) and all(str(rv.get(k, "")).strip() for k in REVIEW_KEYS) else None

    def risk_impact(self, i: int) -> Optional[RiskImpact]:
        return self.risk_impacts[i] if 0 <= i < len(self.risk_impacts) else None

    def has(self, key: str) -> bool:
        v = self.data.get(key)
        return bool(v) and (not isinstance(v, str) or v.strip() != "")

    def text(self, value) -> str:
        """Fill tokens in a string."""
        if not isinstance(value, str):
            return value
        return TOKEN_RE.sub(lambda m: self.tokens.get(m.group(1), m.group(0)), value)

    def get(self, key, default=None):
        return self.data.get(key, default)

    @property
    def sources(self) -> List[dict]:
        return list(self.data.get("sources", []) or [])


# --------------------------------------------------------------------------- #
# tokens
# --------------------------------------------------------------------------- #
def _rs(x) -> str:
    return "n/a" if x is None else f"₹{x:,.0f}" if abs(x) >= 100 else f"₹{x:,.2f}"


def _pct(x, d=1) -> str:
    return "n/a" if x is None else f"{x * 100:.{d}f}%"


def _signed(x) -> str:
    return "n/a" if x is None else f"{x * 100:+.1f}%"


def _x(x) -> str:
    return "n/a" if x is None else f"{x:.1f}x"


def _cr(x) -> str:
    return "n/a" if x is None else f"₹{x:,.0f} Cr"


def build_tokens(res) -> Dict[str, str]:
    f, v, fc, d = res.fin, res.valuation, res.forecast, res.drivers
    L = f.lines
    y = f"FY{f.years[-1] % 100:02d}"
    t = res.technicals
    tok = {
        "company": f.name, "symbol": f.symbol, "price": _rs(f.price), "market_cap": _cr(f.market_cap),
        "target_price": _rs(v.target_price), "upside": _signed(v.upside), "rating": v.rating,
        "expected_total_return": _signed(v.expected_total_return), "dividend_yield": _pct(v.dividend_yield),
        "dcf_value": _rs(v.dcf_value), "dcf_value_12m": _rs(v.dcf_value_12m), "pe_value": _rs(v.pe_value),
        "ev_ebitda_value": _rs(v.ev_ebitda_value), "sotp_value": _rs(v.sotp_value), "wacc": _pct(v.wacc, 1),
        "cost_of_equity": _pct(v.ke, 1), "beta": f"{v.beta:.2f}", "terminal_growth": _pct(v.terminal_growth),
        "roic": _pct(v.roic), "terminal_ronic": _pct(v.ronic), "tv_share": _pct(v.tv_share, 0),
        "mean_pe": _x(v.pe_mean), "median_pe": _x(v.pe_median), "current_pe": _x(v.pe_current),
        "target_pe": _x(v.pe_base), "peer_ev_ebitda": _x(v.peer_ev_ebitda), "current_ev_ebitda": _x(v.current_ev_ebitda),
        "trailing_pe": _x(f.pe), "reverse_dcf_growth": _pct(v.reverse_dcf_growth),
        "prob_weighted_value": _rs(v.prob_weighted_value),
        "latest_fy": y, "revenue_latest": _cr(L["sales"][-1]), "ebitda_latest": _cr(L["ebitda"][-1]),
        "net_profit_latest": _cr(L["net_profit"][-1]), "pat_latest": _cr(L["net_profit"][-1]),
        "attributable_profit_latest": _cr(L["profit_attributable"][-1]),
        "adjusted_pat_latest": _cr(L["adjusted_pat"][-1]),
        "eps_latest": _rs(f.eps[-1]) if f.eps[-1] is not None else "n/a",
        "ebitda_margin_latest": _pct(L["ebitda"][-1] / L["sales"][-1] if L["sales"][-1] else None),
        "net_margin_latest": _pct(L["net_profit"][-1] / L["sales"][-1] if L["sales"][-1] else None),
        # latest reported year on the model's definitions (average balances), as in the tables and the Excel model
        "roe": _pct(latest_actual(res, "roe")), "roce": _pct(latest_actual(res, "roce")),
        # forecast-period revenue CAGR and average EBITDA margin (the "Forecast" column vs the company's record),
        # FY1 values and the long-run anchors (the drivers table)
        "growth_forecast": _pct(forecast_revenue_cagr(f, fc)),
        "margin_forecast": _pct(sum(e / s for e, s in zip(fc.lines["ebitda"], fc.lines["sales"]) if s)
                                / len(fc.years)),
        "growth_fy1": _pct(d.value("sales_growth", "base", 0)), "margin_fy1": _pct(d.value("ebitda_margin", "base", 0)),
        "growth_long_run": _pct(d.value("sales_growth")), "margin_long_run": _pct(d.value("ebitda_margin")),
        "fy1": fc.year_labels[0], "fy2": fc.year_labels[1], "fy_last": fc.year_labels[-1],
        "revenue_fy1": _cr(fc.lines["sales"][0]), "revenue_fy2": _cr(fc.lines["sales"][1]),
        "eps_ntm": _rs(v.ntm_eps) if v.ntm_eps else "n/a",
        # dividend discount cross-check (not in the target); "n/a" when the DDM is not meaningful
        "ddm_value_12m": _rs(getattr(getattr(v, "ddm", None), "value_12m", None)),
    }
    n = f.n
    for k, yrs in (("revenue_cagr_3y", 3), ("revenue_cagr_5y", 5)):
        if n > yrs and L["sales"][-1 - yrs] > 0 and L["sales"][-1] > 0:
            tok[k] = _pct((L["sales"][-1] / L["sales"][-1 - yrs]) ** (1 / yrs) - 1)
    # operating leverage (latest reported year) and uses of CFO over the window (equity_agent/capital_allocation.py)
    ca = capital_allocation(res)
    lat, share = ca["latest"], ca["window"]["shares_of_cfo"]
    tok.update({"dol_latest": _x(lat["dol"]), "incremental_ebitda_margin_latest": _pct(lat["incremental_ebitda_margin"]),
                "roiic_3y_latest": _pct(lat["roiic_3y"]), "capex_share_of_cfo": _pct(share["capex"]),
                "dividend_share_of_cfo": _pct(share["dividends"])})
    for s, sv in v.scenarios.items():
        tok[f"{s}_value"] = _rs(sv.target)
        tok[f"{s}_return"] = _signed(sv.expected_total_return)
    if t is not None:
        tok.update({"return_1m": _signed(t.returns.get("1M")), "return_3m": _signed(t.returns.get("3M")),
                    "return_12m": _signed(t.returns.get("12M")), "relative_12m": _signed(t.relative.get("12M")),
                    "rsi": f"{t.rsi14:.0f}" if t.rsi14 is not None else "n/a", "sma200": _rs(t.sma200),
                    "high_52w": _rs(t.high_52w), "low_52w": _rs(t.low_52w)})
    snap = getattr(res, "snapshot", None)
    if snap is not None:  # one price, price date and 52-week range, as on page 1
        tok.update({"price": _rs(snap.price), "price_date": snap.price_date_text,
                    "high_52w": _rs(snap.high_52), "low_52w": _rs(snap.low_52)})
    if f.shareholding:
        for k, lab in (("promoter_holding", "Promoters"), ("fii_holding", "FIIs"), ("dii_holding", "DIIs")):
            vals = f.shareholding.get(lab)
            if vals and vals[-1] is not None:
                tok[k] = f"{vals[-1]:.1f}%"
    return tok


# --------------------------------------------------------------------------- #
# validation
# --------------------------------------------------------------------------- #
def _strings(data, path="") -> List[tuple]:
    """(path, text) for every string in the narrative except sources and ids."""
    out = []
    if isinstance(data, dict):
        for k, v in data.items():
            if k in ("sources", "source_ids", "rating", "symbol", "as_of", "prepared_by", "date", "impact_level",
                     "review", "shock"):
                continue
            out += _strings(v, f"{path}.{k}" if path else k)
    elif isinstance(data, list):
        for i, v in enumerate(data):
            out += _strings(v, f"{path}[{i}]")
    elif isinstance(data, str):
        out.append((path, data))
    return out


def lint_numbers(path: str, text: str) -> List[str]:
    warns = []
    clean = TOKEN_RE.sub("", text)
    for sent in re.split(r"(?<=[.!?;])\s+", clean):
        if CITE_RE.search(sent):
            continue
        s2 = re.sub(r"\bFY\d{2,4}[AE]?\b|\bQ[1-4]\b|\bH[12]\b|\b(19|20)\d{2}\b", "", sent)
        for m in NUM_RE.finditer(s2):
            raw = m.group(1).replace(",", "")
            try:
                num = float(raw)
            except ValueError:
                continue
            if num <= 10 and not m.group(2):
                continue  # small counts ("three", "5 brands") are allowed
            warns.append(f"{path}: number '{m.group(0).strip()}' has no citation marker or token: \"{sent.strip()[:90]}\"")
            break
    return warns


def _market_share_errors(ms) -> List[str]:
    """Rows of one market: a company, a share (0-1], one common metric; shares sum to 100% or less."""
    if not ms:
        return []
    if not isinstance(ms, list):
        return ["market_share must be a list of {company, share, metric, source_ids}."]
    errs: List[str] = []
    shares, metrics = [], set()
    for i, x in enumerate(ms):
        if not isinstance(x, dict) or not str(x.get("company", "")).strip() or not str(x.get("metric", "")).strip():
            errs.append(f"market_share[{i}] needs 'company', 'share' and 'metric'.")
            continue
        s = x.get("share")
        if not isinstance(s, (int, float)) or not 0 < s <= 1:
            errs.append(f"market_share[{i}].share must be a fraction above 0 and at most 1 (0.12 = 12%).")
            continue
        shares.append(float(s))
        metrics.add(str(x["metric"]).strip())
    if len(metrics) > 1:
        errs.append("market_share: use one metric for every row (the exhibit title states it); found "
                    + "; ".join(sorted(metrics)) + ".")
    if sum(shares) > 1 + MARKET_SHARE_TOLERANCE:
        errs.append(f"market_share: shares sum to {sum(shares):.1%}, above 100% of one market. Shares must be of "
                    "the whole market (not of the listed peers only).")
    return errs


def _filled(v) -> bool:
    return isinstance(v, str) and v.strip() != ""


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def market_year(y) -> Optional[int]:
    """'FY26' / 'FY2026' / 'FY26E' -> 2026; 2030 or '2030' -> 2030; anything else -> None."""
    if isinstance(y, bool):
        return None
    if isinstance(y, int):
        return y if 1900 <= y <= 2200 else None
    m = re.match(r"^\s*(FY)?(\d{2}|\d{4})E?\s*$", str(y or ""), re.I)
    if not m or (not m.group(1) and len(m.group(2)) == 2):
        return None
    n = int(m.group(2))
    return 2000 + n if n < 100 else n


def market_cagr(row: dict) -> Optional[float]:
    """CAGR from base_value in base_year to target_value in target_year; None without a valid target."""
    by, ty = market_year(row.get("base_year")), market_year(row.get("target_year"))
    b, t = row.get("base_value"), row.get("target_value")
    if by is None or ty is None or ty <= by or not _num(b) or not _num(t) or b <= 0 or t <= 0:
        return None
    return (t / b) ** (1.0 / (ty - by)) - 1


def _market_sizing_errors(ms, ids) -> List[str]:
    """{text?, markets: [{market, level, metric, base_year, base_value, target_year?, target_value?,
    source_ids}]}: every row is sourced; the engine computes only the CAGR."""
    if not ms:
        return []
    if not isinstance(ms, dict) or not isinstance(ms.get("markets"), list) or not ms["markets"]:
        return ["market_sizing must be {text?, markets: [{market, level, metric, base_year, base_value, "
                "target_year?, target_value?, source_ids}]} with at least one market."]
    errs: List[str] = []
    for i, x in enumerate(ms["markets"]):
        w = f"market_sizing.markets[{i}]"
        if not isinstance(x, dict) or not _filled(x.get("market")) or not _filled(x.get("metric")):
            errs.append(f"{w} needs 'market' and 'metric'.")
            continue
        if x.get("level") not in MARKET_LEVELS:
            errs.append(f"{w}.level must be one of {', '.join(MARKET_LEVELS)}.")
        by = market_year(x.get("base_year"))
        if by is None:
            errs.append(f"{w}.base_year must be a year (FY26 or 2025).")
        if not _num(x.get("base_value")) or x["base_value"] <= 0:
            errs.append(f"{w}.base_value must be a number above 0.")
        ty, tv = x.get("target_year"), x.get("target_value")
        if ty is not None:
            ty_n = market_year(ty)
            if ty_n is None:
                errs.append(f"{w}.target_year must be a year (FY30 or 2030).")
            elif by is not None and ty_n <= by:
                errs.append(f"{w}.target_year {ty} must come after base_year {x.get('base_year')}.")
            if not _num(tv) or tv <= 0:
                errs.append(f"{w}: a target_year needs a target_value above 0.")
        elif tv is not None:
            errs.append(f"{w}: target_value needs a target_year.")
        sids = x.get("source_ids")
        if not isinstance(sids, list) or not sids:
            errs.append(f"{w}.source_ids must list at least one sources[].id.")
        else:
            bad = [str(n) for n in sids if not isinstance(n, int) or isinstance(n, bool) or n not in ids]
            if bad:
                errs.append(f"{w}.source_ids {', '.join(bad)} have no matching sources[].id.")
    return errs


def _value_chain_errors(vc) -> List[str]:
    """{text?, stages: [{stage, description, company_role, key_players?}]} with at least VALUE_CHAIN_MIN stages."""
    if not vc:
        return []
    if not isinstance(vc, dict) or not isinstance(vc.get("stages"), list):
        return ["value_chain must be {text?, stages: [{stage, description, company_role, key_players?}]}."]
    stages = vc["stages"]
    errs: List[str] = []
    if len(stages) < VALUE_CHAIN_MIN:
        errs.append(f"value_chain needs at least {VALUE_CHAIN_MIN} stages (found {len(stages)}).")
    for i, s in enumerate(stages):
        w = f"value_chain.stages[{i}]"
        if not isinstance(s, dict) or not _filled(s.get("stage")) or not _filled(s.get("description")):
            errs.append(f"{w} needs 'stage' and 'description'.")
            continue
        if s.get("company_role") not in VALUE_CHAIN_ROLES:
            errs.append(f"{w}.company_role must be one of {', '.join(VALUE_CHAIN_ROLES)}.")
        kp = s.get("key_players")
        if kp is not None and not (_filled(kp) or (isinstance(kp, list) and all(_filled(k) for k in kp))):
            errs.append(f"{w}.key_players must be a text or a list of names.")
    return errs


def _framework_errors(data: dict) -> List[str]:
    """A framework that is present must be complete: 6 PESTLE factors, 5 Porter forces, >= 3 bullets in every SWOT
    quadrant, and ESG as separate environmental / social / governance texts."""
    errs: List[str] = []
    porter = data.get("porter")
    if porter:
        if not isinstance(porter, dict):
            errs.append("porter must be an object keyed by force.")
        else:
            for k, v in porter.items():
                if k not in PORTER_FORCES:
                    errs.append(f"porter.{k}: unknown force (use {', '.join(PORTER_FORCES)}).")
                elif not isinstance(v, dict) or v.get("rating") not in RATINGS or not _filled(v.get("evidence")):
                    errs.append(f"porter.{k} needs rating (low / moderate / high) and evidence.")
            for k in PORTER_FORCES:
                if k not in porter:
                    errs.append(f"porter.{k} is missing: give all five forces or leave porter out.")
    pestle = data.get("pestle")
    if pestle:
        if not isinstance(pestle, dict):
            errs.append("pestle must be an object keyed by factor.")
        else:
            for k in pestle:
                if k not in PESTLE:
                    errs.append(f"pestle.{k}: unknown factor (use {', '.join(PESTLE)}).")
            for k in PESTLE:
                if not _filled(pestle.get(k)):
                    errs.append(f"pestle.{k} is missing: give all six factors or leave pestle out.")
    swot = data.get("swot")
    if swot:
        if not isinstance(swot, dict):
            errs.append("swot must be an object keyed by quadrant.")
        else:
            for k in swot:
                if k not in SWOT:
                    errs.append(f"swot.{k}: unknown quadrant (use {', '.join(SWOT)}).")
            for k in SWOT:
                pts = swot.get(k)
                n = sum(1 for x in pts if _filled(x)) if isinstance(pts, list) else 0
                if n < SWOT_MIN:
                    errs.append(f"swot.{k} needs at least {SWOT_MIN} points (found {n}).")
    esg = data.get("esg")
    if esg:
        if not isinstance(esg, dict):
            errs.append("esg must be an object with separate 'environmental', 'social' and 'governance' texts.")
        else:
            for k in esg:
                if k not in ESG:
                    errs.append(f"esg.{k}: unknown pillar (use {', '.join(ESG)}).")
            for k in ESG:
                if not _filled(esg.get(k)):
                    errs.append(f"esg.{k} is missing: give environmental, social and governance or leave esg out.")
    return errs


def _review_errors(rv) -> List[str]:
    if rv is None:
        return []
    if not isinstance(rv, dict):
        return ["review must be {reviewed_by, role, date} (leave it out when no human analyst reviewed the report)."]
    errs = [f"review.{k} is required." for k in REVIEW_KEYS if not str(rv.get(k, "")).strip()]
    if str(rv.get("date", "")).strip() and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(rv["date"])):
        errs.append("review.date must be YYYY-MM-DD.")
    return errs


def _norm_year(y, labels: List[str]) -> Optional[str]:
    """'FY27E' or 'FY27' -> the forecast label 'FY27E' when it is a forecast year."""
    s = str(y).strip().upper()
    s = s if s.endswith("E") else s + "E"
    return s if s in labels else None


def _risk_errors(risks, driver_units: Optional[Dict[str, str]], year_labels: Optional[List[str]],
                 driver_limits: Optional[Dict[str, float]] = None) -> List[str]:
    errs: List[str] = []
    for i, r in enumerate(risks or []):
        if not isinstance(r, dict) or not _filled(r.get("risk")) or not _filled(r.get("impact")):
            errs.append(f"risks[{i}] needs 'risk' and 'impact' (and ideally 'mitigant' and a 'shock' or "
                        "'impact_on_tp_pct').")
            continue
        pct, shock = r.get("impact_on_tp_pct"), r.get("shock")
        if pct is not None and shock is not None:
            errs.append(f"risks[{i}]: give either 'shock' (the model computes the impact) or 'impact_on_tp_pct', "
                        "not both.")
        if pct is not None and (isinstance(pct, bool) or not isinstance(pct, (int, float))
                                or not RISK_PCT_RANGE[0] <= pct <= RISK_PCT_RANGE[1]):
            errs.append(f"risks[{i}].impact_on_tp_pct must be a fraction between {RISK_PCT_RANGE[0]} and "
                        f"{RISK_PCT_RANGE[1]} (-0.10 = 10% below the target).")
        if shock is None:
            continue
        if not isinstance(shock, dict):
            errs.append(f"risks[{i}].shock must be {{driver, delta, years}}.")
            continue
        key, delta, years = shock.get("driver"), shock.get("delta"), shock.get("years")
        if not isinstance(key, str) or (driver_units is not None and key not in driver_units):
            errs.append(f"risks[{i}].shock.driver '{key}' is not a model driver"
                        + (f" (use {', '.join(driver_units)})." if driver_units else "."))
            key = None
        if isinstance(delta, bool) or not isinstance(delta, (int, float)) or delta == 0:
            errs.append(f"risks[{i}].shock.delta must be a non-zero number in the driver's unit "
                        "(-0.02 = 2 pp for a percentage driver, days for working-capital days).")
        elif key is not None and driver_units is not None:
            lim = (driver_limits or {}).get(key, SHOCK_LIMITS.get(driver_units[key], SHOCK_LIMITS["x"]))
            if abs(delta) > lim:
                errs.append(f"risks[{i}].shock.delta {delta} is outside +/-{lim:g} for {key} "
                            f"({'fractions: 0.02 = 2 pp' if driver_units[key] == 'pct' else driver_units[key]}).")
        if not isinstance(years, list) or not years:
            errs.append(f"risks[{i}].shock.years must list the forecast years affected, e.g. ['FY27E', 'FY28E'].")
        elif year_labels is not None:
            bad = [str(y) for y in years if _norm_year(y, year_labels) is None]
            if bad:
                errs.append(f"risks[{i}].shock.years {', '.join(bad)} not in the forecast "
                            f"({', '.join(year_labels)}).")
    return errs


def validate_narrative(data: dict, tokens: Dict[str, str], high_flag_codes: List[str],
                       symbol: Optional[str] = None, driver_units: Optional[Dict[str, str]] = None,
                       year_labels: Optional[List[str]] = None, exhibits: Optional[Dict[str, str]] = None,
                       driver_limits: Optional[Dict[str, float]] = None) -> (List[str], List[str]):
    """Errors (any one stops the final render, exit 6) and lint warnings. ``driver_units`` (driver key -> unit) and
    ``year_labels`` (forecast years) let risk shocks be checked against the model. ``exhibits`` (default: the
    industrial ``THESIS_EXHIBITS``) are the chart keys a thesis point may name and ``driver_limits`` the largest
    shock per driver (default: by unit); a lender passes its own (``bank.narrative``)."""
    exhibits = THESIS_EXHIBITS if exhibits is None else exhibits
    errs: List[str] = []
    if not isinstance(data, dict):
        return ["narrative must be a JSON object."], []
    if symbol and str(data.get("symbol", "")).upper() != symbol.upper():
        errs.append(f"narrative.symbol '{data.get('symbol')}' does not match '{symbol}'.")
    if not str(data.get("headline", "")).strip():
        errs.append("headline is required (one sentence stating the call and why).")
    elif len(data["headline"]) > 140:
        errs.append("headline must be at most 140 characters.")
    tp = data.get("thesis_points") or []
    if len(tp) < 3:
        errs.append("thesis_points needs at least three entries.")
    for i, p in enumerate(tp):
        if not isinstance(p, dict) or not str(p.get("title", "")).strip() or not str(p.get("text", "")).strip():
            errs.append(f"thesis_points[{i}] needs 'title' and 'text'.")
        elif str(p.get("exhibit") or "").strip() and str(p["exhibit"]).strip() not in exhibits:
            errs.append(f"thesis_points[{i}].exhibit '{p['exhibit']}' is not a chart key (use "
                        f"{', '.join(exhibits)}).")
    errs += _market_share_errors(data.get("market_share"))
    srcs = data.get("sources") or []
    ids = set()
    for i, s in enumerate(srcs):
        if not isinstance(s, dict) or not isinstance(s.get("id"), int):
            errs.append(f"sources[{i}] needs an integer 'id'.")
            continue
        ids.add(s["id"])
        if s.get("type") not in SOURCE_TYPES:
            errs.append(f"sources[{i}].type must be one of {', '.join(SOURCE_TYPES)}.")
        if not str(s.get("title", "")).strip():
            errs.append(f"sources[{i}].title is required.")
        if not (str(s.get("url", "")).strip() or str(s.get("document", "")).strip()):
            errs.append(f"sources[{i}] needs a url or document reference.")
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(s.get("date", ""))):
            errs.append(f"sources[{i}].date must be YYYY-MM-DD.")
    if not srcs:
        errs.append("sources must list at least one source.")
    errs += _market_sizing_errors(data.get("market_sizing"), ids)
    errs += _value_chain_errors(data.get("value_chain"))
    errs += _framework_errors(data)
    errs += _review_errors(data.get("review"))
    errs += _risk_errors(data.get("risks"), driver_units, year_labels, driver_limits)
    fr = data.get("flag_responses") or {}
    for code in high_flag_codes:
        if not str(fr.get(code, "")).strip():
            errs.append(f"flag_responses.{code} is required: the model raised this high-severity flag.")
    for path, text in _strings(data):
        for m in TOKEN_RE.finditer(text):
            if m.group(1) not in tokens:
                errs.append(f"{path}: unknown token {{{{{m.group(1)}}}}}.")
        for m in CITE_RE.finditer(text):
            for n in re.split(r"\s*,\s*", m.group(1)):
                if int(n) not in ids:
                    errs.append(f"{path}: citation [{n}] has no matching sources[].id.")
    lint: List[str] = []
    for path, text in _strings(data):
        lint += lint_numbers(path, text)
    return errs, lint


def load_narrative(path, res, high_flag_codes: List[str]) -> Narrative:
    p = Path(path)
    if not p.exists():
        raise InputValidationError(f"{p.name} not found. Write it from the research pack, then run --render again.")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise InputValidationError(f"{p.name} is not valid JSON: {exc}") from exc
    errs, lint, tokens, impacts = check_narrative(data, res, high_flag_codes)
    if errs:
        raise InputValidationError(f"{p.name} failed validation:\n  - " + "\n  - ".join(errs))
    return Narrative(data=data, tokens=tokens, lint=lint, path=str(p), risk_impacts=impacts)


def check_narrative(data, res, high_flag_codes: List[str]):
    """Validate parsed narrative content against a run: ``(errors, lint, tokens, risk_impacts)``.

    The same checks ``load_narrative`` applies before a render, without raising, so a caller (the tool server's
    validate-only tool) can report every error and lint. Risk impacts are computed only when there are no errors."""
    labels = list(res.forecast.year_labels)
    if getattr(res, "is_lender", False):  # lender tokens, exhibit keys and shock drivers (bank.narrative)
        from .bank import narrative as lender
        from .bank.pipeline import lender_tokens

        tokens = lender_tokens(res)
        errs, lint = validate_narrative(data, tokens, high_flag_codes, res.fin.symbol,
                                        driver_units=lender.shock_units(res), year_labels=labels,
                                        exhibits=lender.LENDER_THESIS_EXHIBITS,
                                        driver_limits=lender.shock_limits(res))
    else:
        tokens = build_tokens(res)
        errs, lint = validate_narrative(data, tokens, high_flag_codes, res.fin.symbol,
                                        driver_units={d.key: d.unit for d in res.drivers}, year_labels=labels)
    if errs:
        return errs, lint, tokens, []
    impacts = risk_impacts(res, data.get("risks") or [])
    lint += risk_lint(res, impacts)
    return errs, lint, tokens, impacts


# --------------------------------------------------------------------------- #
# risk impacts
# --------------------------------------------------------------------------- #
def _shock_text(res, shock: dict, years: List[str]) -> str:
    delta = float(shock["delta"])
    if getattr(res, "is_lender", False):  # ratios to average assets move by fractions of a point: two decimals
        from .bank.narrative import shock_label

        label, size = shock_label(res, shock["driver"]), f"{delta * 100:+.2f} pp"
    else:
        d = res.drivers.items[shock["driver"]]
        label = d.label
        size = (f"{delta * 100:+.1f} pp" if d.unit == "pct" else f"{delta:+.0f} days" if d.unit == "days"
                else f"{delta:+.2f}x")
    span = years[0] if len(years) == 1 else (f"{years[0]}-{years[-1]}" if _consecutive(res, years)
                                             else ", ".join(years))
    return f"{label} {size} in {span}"


def _consecutive(res, years: List[str]) -> bool:
    idx = [list(res.forecast.year_labels).index(y) for y in years]
    return idx == list(range(idx[0], idx[0] + len(idx)))


def shocked_target(res, driver: str, delta: float, years: List[str]) -> float:
    """12-month target with ``delta`` added to ``driver`` in the given forecast years; every other year and driver
    keeps its value (all years of the shocked driver are pinned, so the glide to the long-run anchor is unchanged)."""
    import copy
    from datetime import date

    if getattr(res, "is_lender", False):  # the lender model re-runs (bank forecast, residual income, P/B, P/E)
        from .bank.narrative import lender_shocked_target

        return lender_shocked_target(res, driver, delta, years)
    from .drivers import Override
    from .model_engine import run_forecast
    from .valuation import compute_valuation

    labels = list(res.forecast.year_labels)
    hit = {labels.index(y) for y in years}
    d2 = copy.deepcopy(res.drivers)
    n = len(labels)
    base = [res.drivers.value(driver, "base", t) for t in range(n)]
    old = res.drivers.overrides.get(driver, {})
    d2.overrides[driver] = {t: Override(base[t] + (delta if t in hit else 0.0),
                                        old[t].source if t in old else "risk shock",
                                        old[t].kind if t in old else "analyst") for t in range(n)}
    fc = run_forecast(res.fin, d2, res.forecast.scenario, n)
    v = compute_valuation(res.fin, d2, fc, res.market, res.cfg, peers=res.peers, analyst=res.analyst,
                          valuation_date=date.fromisoformat(res.valuation.valuation_date),
                          compute_reverse=False, compute_extras=False)
    return v.target_price


def risk_impacts(res, risks: List[dict]) -> List[Optional[RiskImpact]]:
    """Per risk: the model's impact on the target for a ``shock``, the analyst's ``impact_on_tp_pct`` otherwise."""
    tp = res.valuation.target_price
    labels = list(res.forecast.year_labels)
    out: List[Optional[RiskImpact]] = []
    for r in risks:
        shock = r.get("shock") if isinstance(r, dict) else None
        pct = r.get("impact_on_tp_pct") if isinstance(r, dict) else None
        if isinstance(shock, dict):
            years = sorted({_norm_year(y, labels) for y in shock["years"]}, key=labels.index)
            tgt = shocked_target(res, shock["driver"], float(shock["delta"]), years)
            out.append(RiskImpact(pct=tgt / tp - 1, target=tgt, basis="model",
                                  description=_shock_text(res, shock, years)))
        elif isinstance(pct, (int, float)) and not isinstance(pct, bool):
            out.append(RiskImpact(pct=float(pct), target=tp * (1 + float(pct)), basis="analyst estimate"))
        else:
            out.append(None)
    return out


def risk_lint(res, impacts: List[Optional[RiskImpact]]) -> List[str]:
    """RISK_IMPACT_EXCEEDS_BEAR: one risk alone takes the target below the bear case, so either the bear case is too
    mild or the impact is overstated."""
    bear = res.valuation.scenarios.get("bear")
    if bear is None:
        return []
    out = []
    for i, imp in enumerate(impacts):
        if imp is not None and imp.target < bear.target:
            out.append(f"RISK_IMPACT_EXCEEDS_BEAR: risks[{i}] ({imp.basis}) puts the target at {imp.target:,.0f}, "
                       f"below the bear case {bear.target:,.0f}; either the bear case is too mild or the impact is "
                       "overstated.")
    return out


SCHEMA_EXAMPLE = {
    "symbol": "<SYMBOL>",
    "prepared_by": "<agent name>",
    "as_of": "YYYY-MM-DD",
    "headline": "One sentence with the call and the reason, e.g. 'Share gains priced in; initiate at {{rating}}'",
    "thesis_points": [
        {"title": "Short claim", "text": "Two to four sentences of evidence specific to this company [1]. Model "
                                         "numbers as tokens: revenue {{revenue_latest}} in {{latest_fy}}.",
         "exhibit": "optional chart key: " + " | ".join(THESIS_EXHIBITS)}],
    "company_overview": "What the company does, segments, history [n].",
    "business_model": "How it makes money, pricing power, cost structure [n].",
    "management": "Leadership, track record, capital allocation, governance [n].",
    "industry": "Market size, growth, structure, regulation [n].",
    "market_share": [{"company": "Peer or self", "share": 0.12, "metric": "FY26 revenue share of organised market",
                      "source_ids": [1]}],
    "market_sizing": {"text": "optional: how the market is defined and what drives it [n]",
                      "markets": [{"market": "Market name", "level": " | ".join(MARKET_LEVELS),
                                   "metric": "unit and scope, e.g. ₹ Cr, domestic organised market",
                                   "base_year": "FY26", "base_value": 100000, "target_year": "FY30",
                                   "target_value": 150000, "source_ids": [1]}]},
    "value_chain": {"text": "optional: where value is captured [n]",
                    "stages": [{"stage": "Stage name", "description": "What happens at this stage [n]",
                                "company_role": " | ".join(VALUE_CHAIN_ROLES),
                                "key_players": ["Company A", "Company B"]}] * VALUE_CHAIN_MIN},
    "porter": {k: {"rating": "low | moderate | high", "evidence": "company-specific evidence [n]"} for k in PORTER_FORCES},
    "swot": {k: ["point with evidence [n]"] * SWOT_MIN for k in SWOT},
    "pestle": {k: "factor and how it affects this company [n]" for k in PESTLE},
    "esg": {k: f"Material {k} issues for this business with data [n]." for k in ESG},
    "risks": [{"risk": "Name", "impact": "What happens [n]", "mitigant": "...",
               "shock": {"driver": "sales_growth", "delta": -0.02, "years": ["FY27E", "FY28E"]}},
              {"risk": "Name", "impact": "What happens [n]", "mitigant": "...", "impact_on_tp_pct": -0.10}],
    "review": {"reviewed_by": "Name of the human analyst (leave the block out if nobody reviewed the report)",
               "role": "e.g. Senior analyst", "date": "YYYY-MM-DD"},
    "corporate_actions": [{"date": "YYYY-MM-DD", "event": "Acquisition / merger / buyback [n]"}],
    "flag_responses": {"<FLAG_CODE>": "Why the call stands despite the flag, or what was changed [n]"},
    "sources": [{"id": 1, "type": "annual_report", "title": "Annual Report FY26", "url": "https://...",
                 "date": "YYYY-MM-DD"}],
}
