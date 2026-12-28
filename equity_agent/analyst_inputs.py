"""Sourced analyst inputs written by the host agent: ``<SYMBOL>_analyst_inputs.json``.

Everything here changes numbers, so every entry must carry a ``source``:

    {"type": "annual_report" | "concall" | "investor_presentation" | "exchange_filing" | "news" | "website" |
             "regulator" | "industry_report" | "channel_check" | "expert_call" | "other",
     "title": "Q2 FY27 earnings call", "url": "https://..."  (or "document": "AR FY26 p.42"),
     "date": "2026-10-15"}

Entries without a valid source are rejected (exit code 6). Applied overrides are
listed on the Excel ``Analyst Inputs`` sheet, highlighted in the driver table, and
labelled "analyst input" in the PDF.

Schema (all keys optional except ``symbol``)::

    {
      "symbol": "RELIANCE",
      "prepared_by": "Claude (host agent)",
      "as_of": "2026-11-12",
      "driver_overrides": [
        {"driver": "sales_growth", "years": {"FY27": 0.11, "FY28": 0.10}, "rationale": "...", "source": {...}},
        {"driver": "ebitda_margin", "all_years": 0.20, "rationale": "...", "source": {...}}
      ],
      "terminal": {"growth": 0.05, "ronic": 0.14, "rationale": "...", "source": {...}},
      "peers": {"symbols": ["INFY", "HCLTECH"], "reason": "...", "source": {...}},
      "sotp": {"segments": [
                 {"segment": "O2C", "method": "EV/EBITDA", "metric": "FY28E EBITDA", "metric_value_cr": 62000,
                  "multiple": 7.5, "source": {...}},
                 {"segment": "Jio (66% stake)", "method": "Stake value", "value_cr": 450000, "source": {...}}],
               "other_adjustment_cr": 0, "adjustment_note": "holding-company discount", "source": {...}},
      "segments": [{"name": "Home care", "revenue_share": 0.33, "ebit_share": 0.29, "period": "FY26",
                    "source": {...}}],
      "catalysts": [{"date": "2027-01-15", "event": "Q3 FY27 results", "impact": "positive|negative|neutral",
                     "source": {...}}],
      "revenue_build": {"template": "consumer", "segments": [{"name": "...", "kpis": {...}}]},
      "guidance": [{"id": "g1", "metric": "revenue_growth", "period": "FY27", "low": 0.10, "high": 0.12,
                    "unit": "pct", "date_given": "2026-10-15", "source": {...}},
                   {"metric": "other", "label": "Store openings", "period": "FY27", "value": 120, "unit": "stores",
                    "date_given": "2026-10-15", "source": {...}}],
      "promoter_pledge": {"pledged_share": 0.12, "as_of": "2026-09-30", "previous_share": 0.08,
                          "previous_as_of": "2026-06-30", "source": {...}}
    }

``revenue_build`` (sector template, segment KPIs with >= 3 reported years and every forecast year, each KPI
sourced) is described in ``revenue_build.py``; it replaces the top-down revenue-growth path.

Two blocks change no number (``changes_model`` False in ``entries()``):

* ``guidance``: the record of what management guided, stored with each final render in the history file so a
  later run can score it against reported figures. Each entry: ``metric`` (one of ``GUIDANCE_METRICS``, or
  ``other`` with a ``label``: stored but not scoreable), ``period`` (``FY27`` / ``FY27E``, ``Q3 FY27`` or
  ``H1 FY27``), a ``value`` or a ``low`` / ``high`` range, ``unit``, ``date_given`` and ``source``; ``id`` is
  optional (``g1``, ``g2``, ... by position when left out). A driver override may name ``guidance_id`` instead of
  repeating the source (and, for a full-year point value of a metric that is a driver, instead of ``years``).
* ``promoter_pledge``: pledged share of the promoter holding (0-1) with its as-of date and source, and
  optionally the previous value and date. It feeds the ``PROMOTER_PLEDGE`` flag (``checks.py``), which is
  raised only when this entry is supplied: Screener has no pledge figure.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .drivers import YEAR_DRIVERS, Drivers, Override
from .errors import InputValidationError

SOURCE_TYPES = ("annual_report", "concall", "investor_presentation", "exchange_filing", "news", "website",
                "regulator", "industry_report", "other", "channel_check", "expert_call")
# Primary research recorded by the analyst: it cannot be checked against public documents (disclosure in the PDF).
PRIMARY_RESEARCH_TYPES = ("channel_check", "expert_call")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DRIVER_RANGES = {"sales_growth": (-0.5, 1.0), "cogs_pct": (0, 0.95), "ebitda_margin": (-0.5, 0.8),
                 "other_income_pct": (0, 0.3), "interest_rate": (0, 0.3), "dep_rate": (0, 0.6), "tax_rate": (0, 0.5),
                 "minority_pct": (-0.6, 0.6), "retire_rate": (0, 0.5), "sales_to_capital": (0.1, 50),
                 "non_capex_growth": (0, 1.0),
                 "capex_mult": (0, 3), "cwip_ratio": (0, 5), "lease_add_pct": (0, 0.3), "lease_repay_rate": (0, 1),
                 "dso": (0, 400), "dio": (0, 400),
                 "dpo": (0, 400), "dividend_payout": (0, 1.5), "other_ca_pct": (0, 3), "other_liab_pct": (0, 3)}


# Guidance record. Scoreable metrics are the ones the engine reports itself (unit fixed per metric); "other" is
# stored with a label and marked not scoreable. ``driver``: the model driver a guidance_id reference can fill.
GUIDANCE_METRICS: Dict[str, dict] = {
    "revenue_growth": {"label": "Revenue growth", "units": ("pct",), "driver": "sales_growth"},
    "ebitda_margin": {"label": "EBITDA margin", "units": ("pct",), "driver": "ebitda_margin"},
    "tax_rate": {"label": "Tax rate", "units": ("pct",), "driver": "tax_rate"},
    "capex": {"label": "Capex", "units": ("cr", "pct_of_revenue"), "driver": None},
    "revenue": {"label": "Revenue", "units": ("cr",), "driver": None},
    "ebitda": {"label": "EBITDA", "units": ("cr",), "driver": None},
    "net_profit": {"label": "Net profit", "units": ("cr",), "driver": None},
}
GUIDANCE_OTHER = "other"
GUIDANCE_UNITS = {"pct": "%", "cr": "₹ Cr", "pct_of_revenue": "% of revenue"}
_PCT_UNITS = ("pct", "pct_of_revenue")
_PERIOD = re.compile(r"^(?:(Q[1-4]|H[12]|9M)\s*)?FY(\d{2})E?$", re.IGNORECASE)


def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def guidance_period(text) -> Optional[str]:
    """'FY27E' -> 'FY27', 'q3fy27' -> 'Q3 FY27'; None when it is not a fiscal year, half, nine months or quarter."""
    m = _PERIOD.match(str(text or "").strip())
    if not m:
        return None
    return (f"{m.group(1).upper()} " if m.group(1) else "") + f"FY{m.group(2)}"


def guidance_ids(items) -> List[str]:
    """The id of every guidance entry: its own ``id``, or g<position> (1-based) when it has none."""
    return [str(g.get("id") or f"g{i + 1}").strip() if isinstance(g, dict) else f"g{i + 1}"
            for i, g in enumerate(items or [])]


def guidance_errors(items) -> List[str]:
    errs: List[str] = []
    if not isinstance(items, list):
        return ["guidance must be a list of entries."]
    ids = guidance_ids(items)
    for i, g in enumerate(items):
        where = f"guidance[{i}]"
        if not isinstance(g, dict):
            errs.append(f"{where}: must be an object.")
            continue
        if ids.count(ids[i]) > 1:
            errs.append(f"{where}: id '{ids[i]}' is used more than once.")
        metric = g.get("metric")
        if metric not in GUIDANCE_METRICS and metric != GUIDANCE_OTHER:
            errs.append(f"{where}: metric must be one of {', '.join(GUIDANCE_METRICS)} or '{GUIDANCE_OTHER}'.")
            continue
        unit = str(g.get("unit", "")).strip()
        if metric == GUIDANCE_OTHER:
            if not str(g.get("label", "")).strip():
                errs.append(f"{where}: metric 'other' needs a label (e.g. 'Store openings').")
            if not unit:
                errs.append(f"{where}: unit is required (free text for 'other', e.g. 'stores').")
        elif unit not in GUIDANCE_METRICS[metric]["units"]:
            errs.append(f"{where}: unit for {metric} must be one of {', '.join(GUIDANCE_METRICS[metric]['units'])}.")
        if guidance_period(g.get("period")) is None:
            errs.append(f"{where}: period must be a fiscal year ('FY27' or 'FY27E'), a quarter ('Q3 FY27'), a half "
                        "('H1 FY27') or nine months ('9M FY27').")
        has_value, has_range = "value" in g, "low" in g or "high" in g
        if has_value == has_range:
            errs.append(f"{where}: give either 'value' or a 'low' and 'high' range.")
        elif has_value and not _is_num(g["value"]):
            errs.append(f"{where}: value must be a number.")
        elif has_range and not (_is_num(g.get("low")) and _is_num(g.get("high")) and g["low"] <= g["high"]):
            errs.append(f"{where}: low and high must be numbers with low <= high.")
        else:
            nums = [g["value"]] if has_value else [g["low"], g["high"]]
            if unit in _PCT_UNITS and metric != GUIDANCE_OTHER and not all(-1 <= x <= 2 for x in nums):
                errs.append(f"{where}: {nums} outside -1..2; percentages are decimals (0.12, not 12).")
        if not _DATE.match(str(g.get("date_given", ""))):
            errs.append(f"{where}: date_given (the date the guidance was given) must be YYYY-MM-DD.")
        errs += source_errors(g.get("source"), where)
    return errs


def pledge_errors(p) -> List[str]:
    where = "promoter_pledge"
    if not isinstance(p, dict):
        return [f"{where}: must be an object (pledged_share, as_of, source)."]
    errs: List[str] = []
    if not (_is_num(p.get("pledged_share")) and 0 <= p["pledged_share"] <= 1):
        errs.append(f"{where}.pledged_share: pledged shares / promoter shares as a decimal between 0 and 1 "
                    "(0.12, not 12).")
    if not _DATE.match(str(p.get("as_of", ""))):
        errs.append(f"{where}.as_of must be YYYY-MM-DD.")
    if p.get("previous_share") is not None:
        if not (_is_num(p["previous_share"]) and 0 <= p["previous_share"] <= 1):
            errs.append(f"{where}.previous_share must be a decimal between 0 and 1.")
        if not _DATE.match(str(p.get("previous_as_of", ""))):
            errs.append(f"{where}.previous_as_of (YYYY-MM-DD) is required with previous_share.")
        elif _DATE.match(str(p.get("as_of", ""))) and p["previous_as_of"] >= p["as_of"]:
            errs.append(f"{where}.previous_as_of must be before as_of.")
    return errs + source_errors(p.get("source"), where)


def resolve_guidance_refs(data: dict) -> Tuple[List[dict], List[str]]:
    """Driver overrides with ``guidance_id`` filled in from the guidance entry they point to: the ``source`` (when
    the override has none) and, when the override gives no ``years`` / ``all_years``, the value, which needs a
    full-year point value of a metric that is this driver. Returns (overrides, errors)."""
    items = data.get("guidance") or []
    items = items if isinstance(items, list) else []
    by_id = {gid: g for gid, g in zip(guidance_ids(items), items) if isinstance(g, dict)}
    out, errs = [], []
    for i, ov in enumerate(data.get("driver_overrides", []) or []):
        gid = ov.get("guidance_id") if isinstance(ov, dict) else None
        if gid is None:
            out.append(ov)
            continue
        where = f"driver_overrides[{i}]"
        g = by_id.get(str(gid))
        if g is None:
            errs.append(f"{where}: guidance_id '{gid}' is not an id in 'guidance' ({', '.join(by_id) or 'none'}).")
            out.append(ov)
            continue
        ov = dict(ov)
        ov.setdefault("source", g.get("source"))
        ov.setdefault("rationale", f"Management guidance ({gid})")
        if not ov.get("years") and "all_years" not in ov:
            period = guidance_period(g.get("period")) or ""
            meta = GUIDANCE_METRICS.get(g.get("metric"), {})
            if meta.get("driver") != ov.get("driver") or " " in period or not period or not _is_num(g.get("value")):
                errs.append(f"{where}: guidance '{gid}' cannot supply the value (it needs a full-year point value "
                            f"of the same metric as the driver); give 'years' and keep guidance_id for the source.")
            else:
                ov["years"] = {period: g["value"]}
        out.append(ov)
    return out, errs


def source_errors(src, where: str) -> List[str]:
    if not isinstance(src, dict):
        return [f"{where}: missing 'source' object (type, title, url or document, date)."]
    errs = []
    if src.get("type") not in SOURCE_TYPES:
        errs.append(f"{where}: source.type must be one of {', '.join(SOURCE_TYPES)}.")
    if not str(src.get("title", "")).strip():
        errs.append(f"{where}: source.title is required.")
    if not (str(src.get("url", "")).strip() or str(src.get("document", "")).strip()):
        errs.append(f"{where}: source needs a url or a document reference.")
    if not _DATE.match(str(src.get("date", ""))):
        errs.append(f"{where}: source.date must be YYYY-MM-DD.")
    return errs


def source_text(src: dict) -> str:
    ref = src.get("url") or src.get("document") or ""
    return f"{src.get('title', '')} ({src.get('type', '')}, {src.get('date', '')}) {ref}".strip()


def short_source(src: dict) -> str:
    """'Title, YYYY-MM-DD' for tables; the full reference (type, URL or document) goes on the sources page."""
    return ", ".join(x for x in (str(src.get("title", "")).strip(), str(src.get("date", "")).strip()) if x)


_SOURCE_TEXT = re.compile(r"^(?P<title>.*?)\s*\((?P<type>[^()]*),\s*(?P<date>\d{4}-\d{2}-\d{2})\)")


def short_source_text(text: str) -> str:
    """``short_source`` for a string made by ``source_text`` (the text unchanged if it is not one)."""
    m = _SOURCE_TEXT.match(str(text or ""))
    return f"{m.group('title')}, {m.group('date')}" if m else str(text or "")


def source_type(text: str) -> Optional[str]:
    """The source type in a string made by ``source_text`` (None if it is not one)."""
    m = _SOURCE_TEXT.match(str(text or ""))
    return m.group("type").strip() if m else None


DRIVER_UNITS = {"dso": "days", "dio": "days", "dpo": "days", "sales_to_capital": "x", "cwip_ratio": "x", "capex_mult": "x"}
KPI_UNITS = {"cr": "₹ Cr", "pct": "%", "usd_mn": "US$ mn", "inr": "₹ per US$", "count": "number", "lakh": "₹ lakh",
             "units": "units"}


def driver_unit(key: str) -> str:
    return DRIVER_UNITS.get(key, "%")


def kpi_unit(key: str) -> str:
    """Display unit of a revenue-build KPI (the same key has the same unit in every template)."""
    from .revenue_build import OTHER, REGISTRY

    for t in list(REGISTRY.values()) + [OTHER]:
        for k in t.kpis + t.company_kpis:
            if k.key == key:
                return KPI_UNITS.get(k.unit, k.unit)
    return ""


@dataclass
class AppliedOverride:
    driver: str
    year_label: str
    value: float
    historical: Optional[float]
    model_value: float
    rationale: str
    source: str


@dataclass
class AnalystInputs:
    symbol: str
    prepared_by: str = ""
    as_of: str = ""
    driver_overrides: List[dict] = field(default_factory=list)
    terminal_growth: Optional[float] = None
    terminal_ronic: Optional[float] = None
    terminal_note: str = ""
    peer_symbols: Optional[List[str]] = None
    peer_reason: str = ""
    sotp: List[dict] = field(default_factory=list)
    sotp_other_adjustment_cr: float = 0.0
    sotp_adjustment_note: str = ""
    sotp_linked: bool = False  # every sotp segment names a build_segment of the multi-segment revenue build
    segments: List[dict] = field(default_factory=list)
    catalysts: List[dict] = field(default_factory=list)
    revenue_build: Optional[dict] = None  # raw block; revenue_build.build_revenue runs it against the financials
    guidance: List[dict] = field(default_factory=list)  # validated guidance record (changes no number)
    promoter_pledge: Optional[dict] = None  # sourced pledge figure for the PROMOTER_PLEDGE flag (changes no number)
    consensus: Optional[dict] = None  # sourced street target / estimates for the comparison (changes no number)
    applied: List[AppliedOverride] = field(default_factory=list)
    path: str = ""

    def apply(self, drivers: Drivers, forecast_labels: List[str]) -> List[AppliedOverride]:
        """Write per-year overrides into ``drivers``. Labels like 'FY27' or 'FY27E' map to forecast years."""
        idx = {lab.rstrip("E"): t for t, lab in enumerate(forecast_labels)}
        self.applied = []
        for ov in self.driver_overrides:
            key = ov["driver"]
            years = ov.get("years") or {}
            if "all_years" in ov:
                years = {lab.rstrip("E"): ov["all_years"] for lab in forecast_labels}
            for lab, val in years.items():
                t = idx.get(str(lab).upper().rstrip("E"))
                if t is None:
                    raise InputValidationError(f"analyst_inputs: driver '{key}' year '{lab}' is not a forecast year "
                                               f"({', '.join(forecast_labels)}).")
                src = source_text(ov["source"])
                model_value = drivers.value(key, "base", t)
                drivers.overrides.setdefault(key, {})[t] = Override(float(val), src)
                self.applied.append(AppliedOverride(key, forecast_labels[t], float(val), drivers.items[key].historical,
                                                    model_value, ov.get("rationale", ""), src))
        return self.applied

    def sotp_rows(self) -> Tuple[List[dict], float]:
        rows, total = [], 0.0
        for s in self.sotp:
            v = s.get("value_cr")
            if v is None:
                v = float(s["metric_value_cr"]) * float(s["multiple"])
            rows.append({**s, "ev_cr": float(v), "source_text": source_text(s["source"])})
            total += float(v)
        return rows, total

    def entries(self) -> List[dict]:
        """Flat list for the Excel 'Analyst Inputs' sheet, the research pack and the PDF. ``changes_model``:
        False for items that change no number (segment shares for the overview, catalysts);
        ``source_short``: title and date (the full reference, with the URL, is in ``source``)."""
        out = []
        for a in self.applied:
            out.append({"item": f"Driver: {a.driver} {a.year_label}", "value": a.value, "model": a.model_value,
                        "rationale": a.rationale, "source": a.source, "unit": driver_unit(a.driver)})
        if self.terminal_growth is not None:
            out.append({"item": "Terminal growth", "value": self.terminal_growth, "model": None, "unit": "%",
                        "rationale": self.terminal_note, "source": self._terminal_src})
        if self.terminal_ronic is not None:
            out.append({"item": "Terminal RONIC", "value": self.terminal_ronic, "model": None, "unit": "%",
                        "rationale": self.terminal_note, "source": self._terminal_src})
        if self.peer_symbols:
            out.append({"item": "Peer set", "value": ", ".join(self.peer_symbols), "model": None, "unit": "symbols",
                        "rationale": self.peer_reason, "source": self._peer_src})
        if self.sotp_linked:
            for s in self.sotp:
                out.append({"item": f"SOTP: {s['segment']}", "value": f"{_num(s['multiple'])}x, stake {s['stake']:.0%}",
                            "model": None, "unit": "x NTM EBITDA, stake %",
                            "rationale": s.get("method") or "EV/EBITDA on NTM segment EBITDA",
                            "source": source_text(s["source"])})
        for r in ([] if self.sotp_linked else self.sotp_rows()[0]):
            out.append({"item": f"SOTP: {r['segment']}", "value": r["ev_cr"], "model": None, "unit": "₹ Cr (EV)",
                        "rationale": r.get("method", ""), "source": r["source_text"]})
        for s in self.segments:
            out.append({"item": f"Segment: {s.get('name')}", "value": s.get("revenue_share"), "model": None,
                        "unit": "% of revenue",
                        "rationale": f"{s.get('period', '')} revenue share", "source": source_text(s["source"]),
                        "changes_model": False})
        rb = self.revenue_build or {}
        blocks = list(rb.get("segments") or [])
        if rb.get("company_kpis"):
            blocks.append({"name": "company", "kpis": rb["company_kpis"]})
        for s in blocks:
            for k, e in s["kpis"].items():
                fc = list((e.get("forecast") or {}).items())
                hist = list((e.get("history") or {}).items())
                pts = fc or hist
                value = f"{_num(pts[0][1])} -> {_num(pts[-1][1])}" if len(pts) > 1 else _num(pts[0][1])
                span = f"forecast {fc[0][0]}-{fc[-1][0]}" if fc else f"history {hist[0][0]}-{hist[-1][0]}"
                out.append({"item": f"Revenue build: {s['name']}, {k.replace('_', ' ')}", "value": value,
                            "model": None, "unit": kpi_unit(k), "rationale": span, "source": source_text(e["source"])})
        for c in self.catalysts:
            out.append({"item": f"Catalyst {c.get('date')}", "value": c.get("event"), "model": None, "unit": "event",
                        "rationale": c.get("impact", ""), "source": source_text(c["source"]),
                        "changes_model": False})
        for g in self.guidance:
            if g["value"] is None:
                rng = f"{_gnum(g['low'], g['unit'])} to {_gnum(g['high'], g['unit'])}"
            else:  # a percentage stays a number (the sheet and the PDF format it); other units print as given
                rng = g["value"] if g["unit"] in _PCT_UNITS and g["scoreable"] else _gnum(g["value"], g["unit"])
            note = f"Given {g['date_given']}; recorded for scoring, not a model input"
            out.append({"item": f"Guidance {g['id']}: {g['label']}, {g['period']}", "value": rng, "model": None,
                        "unit": g["unit_label"], "rationale": note + ("" if g["scoreable"] else "; not scoreable")
                        + (f". {g['note']}" if g.get("note") else ""),
                        "source": g["source_text"], "changes_model": False, "kind": "guidance"})
        if self.promoter_pledge:
            p = self.promoter_pledge
            prev = (f"; {p['previous_share']:.1%} on {p['previous_as_of']}" if p.get("previous_share") is not None
                    else "")
            out.append({"item": "Promoter pledge", "value": float(p["pledged_share"]), "model": None,
                        "unit": "% of promoter holding", "rationale": f"As of {p['as_of']}{prev}; feeds the "
                        "PROMOTER_PLEDGE flag, not a model input", "source": source_text(p["source"]),
                        "changes_model": False, "kind": "pledge"})
        for e in out:
            e.setdefault("changes_model", True)
            e.setdefault("kind", "input")
            e["source_short"] = short_source_text(e["source"])
        return out

    def guidance_record(self) -> List[dict]:
        """The guidance entries as stored in the history file (JSON-ready copies)."""
        return [dict(g, source=dict(g["source"])) for g in self.guidance]

    _terminal_src: str = ""
    _peer_src: str = ""


def _gnum(v, unit: str) -> str:
    return f"{v:.1%}" if unit in _PCT_UNITS else f"{v:,.6g}"


def normalise_guidance(items) -> List[dict]:
    """Validated guidance entries in their stored form: id, metric, label, period (no 'E'), period_type, value or
    low / high (the other None), unit, unit_label, date_given, scoreable, note, source, source_text."""
    out = []
    for gid, g in zip(guidance_ids(items), items or []):
        metric = g["metric"]
        meta = GUIDANCE_METRICS.get(metric)
        period = guidance_period(g["period"])
        unit = str(g["unit"]).strip()
        out.append({"id": gid, "metric": metric,
                    "label": str(g.get("label") or (meta["label"] if meta else "")).strip(),
                    "period": period, "period_type": "year" if " " not in period else "interim",
                    "value": float(g["value"]) if "value" in g else None,
                    "low": float(g["low"]) if "value" not in g else None,
                    "high": float(g["high"]) if "value" not in g else None,
                    "unit": unit, "unit_label": GUIDANCE_UNITS.get(unit, unit) if meta else unit,
                    "date_given": g["date_given"], "scoreable": meta is not None,
                    "note": str(g.get("note", "") or "").strip(),
                    "source": dict(g["source"]), "source_text": source_text(g["source"])})
    return out


def _num(v) -> str:
    return f"{v:.1%}" if isinstance(v, (int, float)) and abs(v) < 5 else f"{v:,.0f}"


def validate_analyst_inputs(data: dict, symbol: Optional[str] = None) -> List[str]:
    errs: List[str] = []
    if not isinstance(data, dict):
        return ["analyst_inputs must be a JSON object."]
    if any(k in data for k in ("draft", "_draft")):  # draft_inputs.DRAFT_KEYS: a draft never changes the model
        return ["analyst_inputs is still a draft (it carries 'draft' / '_draft'). Complete it, check every "
                "figure and source, then delete both keys to confirm it."]
    if symbol and str(data.get("symbol", "")).upper() != symbol.upper():
        errs.append(f"analyst_inputs.symbol '{data.get('symbol')}' does not match '{symbol}'.")
    if data.get("guidance"):
        errs += guidance_errors(data["guidance"])
    if data.get("promoter_pledge"):
        errs += pledge_errors(data["promoter_pledge"])
    if data.get("consensus"):
        from .consensus import block_errors

        errs += block_errors(data["consensus"])
    overrides, ref_errs = resolve_guidance_refs(data)
    errs += ref_errs
    for i, ov in enumerate(overrides):
        where = f"driver_overrides[{i}]"
        key = ov.get("driver")
        if key not in YEAR_DRIVERS:
            errs.append(f"{where}: driver must be one of {', '.join(YEAR_DRIVERS)}.")
            continue
        vals = list((ov.get("years") or {}).values()) + ([ov["all_years"]] if "all_years" in ov else [])
        if not vals:
            errs.append(f"{where}: give 'years' {{'FY27': value}} or 'all_years'.")
        lo, hi = DRIVER_RANGES[key]
        for v in vals:
            if not isinstance(v, (int, float)) or not lo <= v <= hi:
                errs.append(f"{where}: value {v!r} outside the allowed range {lo}..{hi} for {key} "
                            "(percentages are decimals, e.g. 0.12).")
        errs += source_errors(ov.get("source"), where)
    term = data.get("terminal")
    if term:
        for k, (lo, hi) in (("growth", (0.0, 0.09)), ("ronic", (0.03, 1.5))):
            if k in term and not (isinstance(term[k], (int, float)) and lo <= term[k] <= hi):
                errs.append(f"terminal.{k}: {term.get(k)!r} outside {lo}..{hi}.")
        errs += source_errors(term.get("source"), "terminal")
    peers = data.get("peers")
    if peers:
        syms = peers.get("symbols")
        if not syms or not all(isinstance(s, str) and re.fullmatch(r"[A-Za-z0-9&\-_.]{1,20}", s) for s in syms):
            errs.append("peers.symbols must be a non-empty list of NSE symbols.")
        if not str(peers.get("reason", "")).strip():
            errs.append("peers.reason is required.")
        errs += source_errors(peers.get("source"), "peers")
    sotp = data.get("sotp")
    if sotp:
        segs = sotp.get("segments") or []
        if not segs:
            errs.append("sotp.segments must list at least one segment.")
        linked = [bool(s.get("build_segment")) for s in segs if isinstance(s, dict)]
        if any(linked) and not all(linked):
            errs.append("sotp.segments: either every segment names a build_segment (SOTP on the revenue build) or "
                        "none does.")
        num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
        for i, s in enumerate(segs):
            where = f"sotp.segments[{i}]"
            if not str(s.get("segment", "")).strip():
                errs.append(f"{where}: segment name is required.")
            if s.get("build_segment"):
                if s.get("value_cr") is not None or s.get("metric_value_cr") is not None:
                    errs.append(f"{where}: a build_segment takes its EBITDA from the revenue build; drop value_cr / "
                                "metric_value_cr.")
                if not (num(s.get("multiple")) and s["multiple"] > 0):
                    errs.append(f"{where}: multiple (EV/EBITDA, x) must be a positive number.")
                for sc_key, ok, rule in (("multiple_bull", lambda x: x >= s["multiple"], "at least the base multiple"),
                                         ("multiple_bear", lambda x: 0 < x <= s["multiple"], "positive and at most "
                                                                                              "the base multiple")):
                    if s.get(sc_key) is not None and not (num(s[sc_key]) and num(s.get("multiple")) and ok(s[sc_key])):
                        errs.append(f"{where}: {sc_key} (scenario EV/EBITDA, x) must be a number, {rule}.")
                if not (num(s.get("stake")) and 0 < s["stake"] <= 1):
                    errs.append(f"{where}: stake (economic interest, 0-1) is required; minorities are deducted as "
                                "(1 - stake) x segment EV.")
            elif s.get("value_cr") is None and (s.get("metric_value_cr") is None or s.get("multiple") is None):
                errs.append(f"{where}: give value_cr, or metric_value_cr and multiple.")
            errs += source_errors(s.get("source"), where)
        if sotp.get("other_adjustment_cr"):
            errs += source_errors(sotp.get("source"), "sotp (other_adjustment_cr)")
    for i, s in enumerate(data.get("segments", []) or []):
        where = f"segments[{i}]"
        if not str(s.get("name", "")).strip():
            errs.append(f"{where}: name is required.")
        for k in ("revenue_share", "ebit_share"):
            if k in s and s[k] is not None and not (isinstance(s[k], (int, float)) and -1 <= s[k] <= 1.5):
                errs.append(f"{where}: {k} must be a decimal share (e.g. 0.33).")
        errs += source_errors(s.get("source"), where)
    for i, c in enumerate(data.get("catalysts", []) or []):
        where = f"catalysts[{i}]"
        if not _DATE.match(str(c.get("date", ""))) and not re.match(r"^(Q[1-4] )?FY\d{2}$|^\d{4}-\d{2}$",
                                                                     str(c.get("date", ""))):
            errs.append(f"{where}: date must be YYYY-MM-DD, YYYY-MM, FYxx or 'Qn FYxx'.")
        if not str(c.get("event", "")).strip():
            errs.append(f"{where}: event is required.")
        errs += source_errors(c.get("source"), where)
    if data.get("revenue_build"):
        from .revenue_build import validate_revenue_build

        errs += validate_revenue_build(data["revenue_build"], source_errors, overrides)
    return errs


def parse_analyst_inputs(data: dict, symbol: Optional[str] = None, path: str = "") -> AnalystInputs:
    errs = validate_analyst_inputs(data, symbol)
    if errs:
        raise InputValidationError("analyst_inputs.json failed validation:\n  - " + "\n  - ".join(errs))
    ai = AnalystInputs(symbol=str(data.get("symbol", symbol or "")).upper(), prepared_by=data.get("prepared_by", ""),
                       as_of=data.get("as_of", ""), driver_overrides=resolve_guidance_refs(data)[0],
                       guidance=normalise_guidance(data.get("guidance") or []),
                       promoter_pledge=dict(data["promoter_pledge"]) if data.get("promoter_pledge") else None,
                       segments=list(data.get("segments", []) or []), catalysts=list(data.get("catalysts", []) or []),
                       revenue_build=data.get("revenue_build") or None, path=path,
                       consensus=dict(data["consensus"]) if data.get("consensus") else None)
    term = data.get("terminal") or {}
    if term:
        ai.terminal_growth = term.get("growth")
        ai.terminal_ronic = term.get("ronic")
        ai.terminal_note = term.get("rationale", "")
        ai._terminal_src = source_text(term["source"])
    peers = data.get("peers") or {}
    if peers:
        ai.peer_symbols = [s.upper() for s in peers["symbols"]]
        ai.peer_reason = peers.get("reason", "")
        ai._peer_src = source_text(peers["source"])
    sotp = data.get("sotp") or {}
    if sotp:
        ai.sotp = list(sotp.get("segments", []))
        ai.sotp_other_adjustment_cr = float(sotp.get("other_adjustment_cr", 0) or 0)
        ai.sotp_adjustment_note = sotp.get("adjustment_note", "")
    return ai


def load_analyst_inputs(path, symbol: Optional[str] = None) -> Optional[AnalystInputs]:
    p = Path(path)
    if not p.exists():
        return None
    if p.name.lower().endswith(".draft.json"):
        raise InputValidationError(f"{p.name} is a draft and is never read as analyst inputs. Complete it and "
                                   f"save it as {p.name[:-len('.draft.json')]}.json.")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise InputValidationError(f"{p.name} is not valid JSON: {exc}") from exc
    return parse_analyst_inputs(data, symbol, str(p))


SCHEMA_EXAMPLE: Dict = {
    "symbol": "<SYMBOL>",
    "prepared_by": "<agent name>",
    "as_of": "YYYY-MM-DD",
    "driver_overrides": [{"driver": "sales_growth", "years": {"FY27": 0.11}, "rationale": "Management guidance",
                          "source": {"type": "concall", "title": "Q2 FY27 earnings call", "url": "https://...",
                                     "date": "YYYY-MM-DD"}}],
    "terminal": {"growth": 0.05, "ronic": 0.15, "rationale": "...",
                 "source": {"type": "other", "title": "...", "document": "...", "date": "YYYY-MM-DD"}},
    "peers": {"symbols": ["PEER1", "PEER2"], "reason": "closest business mix",
              "source": {"type": "annual_report", "title": "...", "url": "https://...", "date": "YYYY-MM-DD"}},
    "sotp": {"segments": [{"segment": "Segment A", "method": "EV/EBITDA", "metric": "FY28E EBITDA",
                           "metric_value_cr": 1000, "multiple": 10,
                           "source": {"type": "investor_presentation", "title": "...", "url": "https://...",
                                      "date": "YYYY-MM-DD"}}],
             "other_adjustment_cr": 0},
    "segments": [{"name": "Segment A", "revenue_share": 0.6, "ebit_share": 0.7, "period": "FY26",
                  "source": {"type": "annual_report", "title": "...", "document": "AR FY26 p.12", "date": "YYYY-MM-DD"}}],
    "catalysts": [{"date": "YYYY-MM-DD", "event": "Q3 results", "impact": "neutral",
                   "source": {"type": "exchange_filing", "title": "...", "url": "https://...", "date": "YYYY-MM-DD"}}],
    "guidance": [
        {"id": "g1", "metric": "revenue_growth (or ebitda_margin, tax_rate, capex, revenue, ebitda, net_profit; "
                               "'other' with a label is stored but not scored)",
         "period": "FY27 (or 'Q3 FY27', 'H1 FY27', '9M FY27')", "low": 0.10, "high": 0.12,
         "unit": "pct (decimals); cr for capex / revenue / ebitda / net_profit; pct_of_revenue for capex; free "
                 "text for 'other'",
         "date_given": "YYYY-MM-DD", "note": "optional",
         "source": {"type": "concall", "title": "Q2 FY27 earnings call", "url": "https://...", "date": "YYYY-MM-DD"}},
        {"metric": "other", "label": "Store openings", "period": "FY27", "value": 120, "unit": "stores",
         "date_given": "YYYY-MM-DD",
         "source": {"type": "investor_presentation", "title": "...", "url": "https://...", "date": "YYYY-MM-DD"}}],
    "promoter_pledge": {"pledged_share": 0.12, "as_of": "YYYY-MM-DD", "previous_share": 0.08,
                        "previous_as_of": "YYYY-MM-DD",
                        "source": {"type": "exchange_filing", "title": "Shareholding pattern, Sep 2026",
                                   "url": "https://...", "date": "YYYY-MM-DD"}},
    "consensus": {"as_of": "YYYY-MM-DD", "target": 3400, "target_low": 2900, "target_high": 4100, "analysts": 38,
                  "rating": "buy", "estimates": {"FY27": {"revenue_cr": 293000, "ebitda_cr": 78000, "eps": 154.0}},
                  "quarters": {"Dec 2026": {"revenue_cr": 74500, "ebitda_cr": 19800, "eps": 38.5}},
                  "source": {"type": "other", "title": "Consensus page or broker note (comparison only; changes "
                                                         "no model number)", "url": "https://...",
                             "date": "YYYY-MM-DD"}},
    "revenue_build": {
        "template": "consumer (one of revenue_build.templates; omit to use revenue_build.detected_template)",
        "rationale": "segment disclosure",
        "segments": [{"name": "Segment A", "kpis": {
            "revenue_cr": {"history": {"FY24": 900, "FY25": 950, "FY26": 1000},
                           "source": {"type": "annual_report", "title": "...", "document": "AR FY26 p.30",
                                      "date": "YYYY-MM-DD"}},
            "volume_growth": {"history": {"FY24": 0.06, "FY25": 0.04, "FY26": 0.05},
                              "forecast": {"FY27": 0.06, "FY28": 0.06, "FY29": 0.06, "FY30": 0.06, "FY31": 0.06},
                              "source": {"type": "concall", "title": "...", "url": "https://...",
                                         "date": "YYYY-MM-DD"}},
            "price_mix_growth": {"history": {"FY24": 0.02, "FY25": 0.01, "FY26": 0.0},
                                 "forecast": {"FY27": 0.02, "FY28": 0.02, "FY29": 0.02, "FY30": 0.02, "FY31": 0.02},
                                 "source": {"type": "concall", "title": "...", "url": "https://...",
                                            "date": "YYYY-MM-DD"}}}}]},
}
