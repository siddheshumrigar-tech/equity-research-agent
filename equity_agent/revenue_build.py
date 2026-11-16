"""Revenue build: forecast revenue bottom-up from sourced segment KPIs.

The host agent supplies ``analyst_inputs.revenue_build`` (schema below). A fixed set of sector templates defines the
KPIs each segment needs and how they turn into revenue growth; the template is detected from Screener's sector /
industry and ``revenue_build.template`` overrides the detection. Without a build the model keeps its top-down growth
path and says so (``FALLBACK_WARNING`` in ``summary.json`` and the PDF).

Schema::

    "revenue_build": {
      "template": "consumer",                       # optional; default = detected template
      "rationale": "Segment disclosure from the annual report",
      "segments": [
        {"name": "Decorative paints, India",
         "kpis": {
           "revenue_cr":       {"history": {"FY24": 30300, "FY25": 28700, "FY26": 30100}, "source": {...}},
           "volume_growth":    {"history": {...}, "forecast": {"FY27": 0.07, ...}, "source": {...}},
           "price_mix_growth": {"history": {...}, "forecast": {"FY27": 0.01, ...}, "source": {...}}}}]}

Rules: every KPI carries a source; history covers at least ``MIN_HISTORY`` reported years including the last
reported year (the base year); forecast KPIs cover every forecast year. The segments must add up to reported revenue
in the base year within ``BASE_YEAR_TOLERANCE``; the remaining gap is a reconciling line held at its base-year share
of the segment total. The build replaces the revenue-growth path in every forecast year (the quarter anchor included:
a lint note when the two FY1 figures differ by more than ``FY1_LINT``); bull / bear offsets apply on top, as for an
analyst override.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from .errors import InputValidationError

MIN_HISTORY = 3
BASE_YEAR_TOLERANCE = 0.02
FY1_LINT = 0.03
FALLBACK_WARNING = "Revenue build not provided; top-down growth used"
_FY = re.compile(r"^FY(\d{2})E?$", re.I)


@dataclass(frozen=True)
class KPI:
    key: str
    label: str
    unit: str  # "cr" (Rs crore) or "pct" (decimal)
    forecast: bool  # True: a value for every forecast year; False: history only (the level is forecast by the build)
    lo: float
    hi: float


@dataclass(frozen=True)
class Template:
    key: str
    label: str
    description: str
    sectors: Tuple[str, ...]  # lower-case substrings of Screener's sector
    industries: Tuple[str, ...]  # lower-case substrings of Screener's industry
    kpis: Tuple[KPI, ...]
    growth: Optional[Callable[[Dict[str, float]], float]] = None  # segment growth from one year's KPI values
    excel_growth: Optional[Callable[[Dict[str, str]], str]] = None  # the same as an Excel expression on KPI cells
    formula_text: str = ""

    @property
    def builds(self) -> bool:
        return self.growth is not None

    def kpi(self, key: str) -> KPI:
        return next(k for k in self.kpis if k.key == key)


REVENUE = KPI("revenue_cr", "Revenue (₹ Cr)", "cr", False, 0.0, 1e9)

REGISTRY: Dict[str, Template] = {
    "consumer": Template(
        "consumer", "Consumer", "Per segment: volume growth and price / mix growth",
        sectors=("fast moving consumer goods", "consumer durables"),
        industries=("paints", "personal care", "household", "packaged foods", "fmcg"),
        kpis=(REVENUE, KPI("volume_growth", "Volume growth", "pct", True, -0.5, 1.0),
              KPI("price_mix_growth", "Price / mix growth", "pct", True, -0.5, 1.0)),
        growth=lambda k: (1 + k["volume_growth"]) * (1 + k["price_mix_growth"]) - 1,
        excel_growth=lambda c: f"(1+{c['volume_growth']})*(1+{c['price_mix_growth']})-1",
        formula_text="revenue growth = (1 + volume growth) x (1 + price / mix growth) - 1"),
    "generic": Template(
        "generic", "Generic", "No segment KPIs: the top-down revenue-growth path is used", sectors=(), industries=(),
        kpis=()),
}


def detect_template(sector: str, industry: str) -> str:
    s, i = (sector or "").lower(), (industry or "").lower()
    for key, t in REGISTRY.items():
        if t.builds and (any(x in s for x in t.sectors) or any(x in i for x in t.industries)):
            return key
    return "generic"


def template_info(key: str) -> dict:
    """What the research pack tells the host agent about a template."""
    t = REGISTRY[key]
    return {"key": t.key, "label": t.label, "description": t.description, "formula": t.formula_text,
            "kpis": [{"key": k.key, "label": k.label, "unit": "Rs Cr" if k.unit == "cr" else "decimal",
                      "history_years_min": MIN_HISTORY, "forecast_every_year": k.forecast} for k in t.kpis]}


def _fy(label) -> Optional[int]:
    m = _FY.match(str(label).strip())
    return 2000 + int(m.group(1)) if m else None


# --------------------------------------------------------------------------- #
# validation without the financials (called from analyst_inputs)
# --------------------------------------------------------------------------- #
def validate_revenue_build(rb, source_errors: Callable[[object, str], List[str]],
                           driver_overrides: Optional[list] = None) -> List[str]:
    if not isinstance(rb, dict):
        return ["revenue_build must be an object."]
    errs: List[str] = []
    key = rb.get("template")
    if key is not None and key not in REGISTRY:
        return [f"revenue_build.template must be one of {', '.join(REGISTRY)}."]
    segs = rb.get("segments")
    if key == "generic":
        if segs:
            errs.append("revenue_build: the generic template takes no segments (it uses top-down growth).")
        return errs
    if not isinstance(segs, list) or not segs:
        return ["revenue_build.segments must list at least one segment."]
    if any(ov.get("driver") == "sales_growth" for ov in driver_overrides or []):
        errs.append("revenue_build and a sales_growth driver override both set revenue growth; keep one.")
    names = [str(s.get("name", "")).strip() for s in segs if isinstance(s, dict)]
    if len(set(names)) != len(names):
        errs.append("revenue_build.segments: names must be unique.")
    # the template is checked here only when given; build_revenue checks the detected one
    t = REGISTRY.get(key) if key else None
    for i, s in enumerate(segs):
        where = f"revenue_build.segments[{i}]"
        if not isinstance(s, dict) or not str(s.get("name", "")).strip():
            errs.append(f"{where}: name is required.")
            continue
        kpis = s.get("kpis")
        if not isinstance(kpis, dict) or not kpis:
            errs.append(f"{where}: kpis must be an object of KPI entries.")
            continue
        known = {k.key: k for k in t.kpis} if t else None
        if known is not None:
            for k in known:
                if k not in kpis:
                    errs.append(f"{where}: KPI '{k}' is required by the {t.key} template.")
            for k in kpis:
                if k not in known:
                    errs.append(f"{where}: KPI '{k}' is not part of the {t.key} template "
                                f"({', '.join(known)}).")
        for k, e in kpis.items():
            w = f"{where}.kpis.{k}"
            if not isinstance(e, dict):
                errs.append(f"{w}: must be an object with history / forecast / source.")
                continue
            spec = known.get(k) if known else None
            hist = e.get("history") or {}
            if not isinstance(hist, dict) or len(hist) < MIN_HISTORY:
                errs.append(f"{w}: history needs at least {MIN_HISTORY} reported years.")
            fc = e.get("forecast") or {}
            if spec is not None and spec.forecast and not fc:
                errs.append(f"{w}: forecast values are required for every forecast year.")
            if spec is not None and not spec.forecast and fc:
                errs.append(f"{w}: no forecast values (the build forecasts this KPI).")
            for part, vals in (("history", hist), ("forecast", fc)):
                if not isinstance(vals, dict):
                    continue
                for lab, v in vals.items():
                    if _fy(lab) is None:
                        errs.append(f"{w}.{part}: year '{lab}' must look like FY26.")
                    elif not isinstance(v, (int, float)) or isinstance(v, bool):
                        errs.append(f"{w}.{part}.{lab}: value must be a number.")
                    elif spec is not None and not spec.lo <= v <= spec.hi:
                        errs.append(f"{w}.{part}.{lab}: {v!r} outside {spec.lo}..{spec.hi} "
                                    "(percentages are decimals, e.g. 0.08).")
            errs += source_errors(e.get("source"), w)
    return errs


# --------------------------------------------------------------------------- #
# the build
# --------------------------------------------------------------------------- #
@dataclass
class SegmentBuild:
    name: str
    history: Dict[str, Dict[int, float]]  # kpi -> {fiscal year: value}
    forecast: Dict[str, List[float]]  # kpi -> value per forecast year
    sources: Dict[str, str]  # kpi -> source text
    revenue: List[float] = field(default_factory=list)  # forecast revenue per year
    growth: List[float] = field(default_factory=list)  # forecast revenue growth per year


@dataclass
class RevenueBuild:
    template: str  # template used ("generic" = no build)
    detected: str  # template detected from the sector / industry
    provided: bool
    segments: List[SegmentBuild] = field(default_factory=list)
    hist_years: List[int] = field(default_factory=list)  # reported years with revenue for every segment
    base_year: Optional[int] = None
    reported_base: Optional[float] = None
    segment_total_base: Optional[float] = None
    labels: List[str] = field(default_factory=list)  # forecast year labels
    revenue: List[float] = field(default_factory=list)  # consolidated build revenue (base case) per forecast year
    growth: List[float] = field(default_factory=list)  # its growth per forecast year
    fy1_quarters: Optional[float] = None  # FY1 revenue from the quarter anchor (when FY1 is anchored)
    lint: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    rationale: str = ""

    @property
    def tpl(self) -> Template:
        return REGISTRY[self.template]

    @property
    def reconciling_base(self) -> Optional[float]:
        if self.reported_base is None or self.segment_total_base is None:
            return None
        return self.reported_base - self.segment_total_base

    @property
    def reconciling_ratio(self) -> float:
        """Reconciling item as a share of the segment total in the base year (held in the forecast)."""
        if not self.segment_total_base:
            return 0.0
        return self.reconciling_base / self.segment_total_base

    @property
    def base_gap(self) -> Optional[float]:
        """Reconciling item / reported revenue in the base year."""
        if not self.reported_base:
            return None
        return self.reconciling_base / self.reported_base

    @property
    def fy1_vs_quarters(self) -> Optional[float]:
        if not self.provided or not self.fy1_quarters or not self.revenue:
            return None
        return self.revenue[0] / self.fy1_quarters - 1

    def segment_total(self, year: int) -> Optional[float]:
        vals = [s.history.get("revenue_cr", {}).get(year) for s in self.segments]
        return sum(vals) if vals and all(v is not None for v in vals) else None

    def to_dict(self) -> dict:
        return {"template": self.template, "detected_template": self.detected, "provided": self.provided,
                "segments": [s.name for s in self.segments],
                "base_year": f"FY{self.base_year % 100:02d}" if self.base_year else None,
                "base_year_gap": round(self.base_gap, 6) if self.base_gap is not None else None,
                "revenue_cr": [round(x, 2) for x in self.revenue],
                "growth": [round(x, 6) for x in self.growth],
                "fy1_vs_quarter_anchor": (round(self.fy1_vs_quarters, 6) if self.fy1_vs_quarters is not None
                                          else None),
                "lint": list(self.lint), "warning": None if self.provided else FALLBACK_WARNING}


def build_revenue(fin, raw: Optional[dict], labels: List[str], fy1_anchor=None) -> RevenueBuild:
    """Run the build from ``analyst_inputs.revenue_build`` (``raw``, already structurally valid) or return the
    fallback. Raises ``InputValidationError`` when the inputs do not fit the reported financials."""
    detected = detect_template(fin.sector, fin.industry)
    key = (raw or {}).get("template") or detected
    if not raw or not REGISTRY[key].builds or not raw.get("segments"):
        return RevenueBuild(template="generic", detected=detected, provided=False, labels=list(labels),
                            warnings=[FALLBACK_WARNING + (f" (the {REGISTRY[detected].label.lower()} template "
                                                          "applies: see the research pack for its KPIs)."
                                                          if REGISTRY[detected].builds else ".")])
    tpl = REGISTRY[key]
    from .analyst_inputs import source_errors, source_text

    errs: List[str] = []
    if not raw.get("template"):  # KPIs and ranges against the detected template (validation saw no template)
        errs = validate_revenue_build({**raw, "template": key}, source_errors)
    if errs:
        raise InputValidationError("analyst_inputs.json failed validation:\n  - " + "\n  - ".join(errs))
    base_year = fin.years[-1]
    reported = set(fin.years)
    want = [_fy(lab) for lab in labels]
    segments: List[SegmentBuild] = []
    for i, s in enumerate(raw["segments"]):
        where = f"revenue_build.segments[{i}] ({s['name']})"
        hist, fcst, srcs = {}, {}, {}
        for spec in tpl.kpis:
            e = s["kpis"][spec.key]
            h = {_fy(lab): float(v) for lab, v in (e.get("history") or {}).items()}
            bad = sorted(y for y in h if y not in reported)
            if bad:
                errs.append(f"{where}.{spec.key}: history years {', '.join(f'FY{y % 100:02d}' for y in bad)} are not "
                            "reported years.")
            if base_year not in h:
                errs.append(f"{where}.{spec.key}: history must include the base year FY{base_year % 100:02d}.")
            hist[spec.key] = h
            srcs[spec.key] = source_text(e["source"])
            if spec.forecast:
                f = {_fy(lab): float(v) for lab, v in (e.get("forecast") or {}).items()}
                extra = sorted(y for y in f if y not in want)
                missing = [lab for lab, y in zip(labels, want) if y not in f]
                if extra:
                    errs.append(f"{where}.{spec.key}: forecast years {', '.join(f'FY{y % 100:02d}' for y in extra)} "
                                f"are not forecast years ({', '.join(labels)}).")
                if missing:
                    errs.append(f"{where}.{spec.key}: forecast missing {', '.join(missing)}.")
                fcst[spec.key] = [f.get(y, 0.0) for y in want]
        segments.append(SegmentBuild(s["name"], hist, fcst, srcs))
    if errs:
        raise InputValidationError("analyst_inputs.json failed validation:\n  - " + "\n  - ".join(errs))

    rb = RevenueBuild(template=key, detected=detected, provided=True, segments=segments, base_year=base_year,
                      labels=list(labels), rationale=str(raw.get("rationale", "")))
    rb.hist_years = [y for y in fin.years if rb.segment_total(y) is not None]
    rb.reported_base = float(fin.lines["sales"][-1])
    rb.segment_total_base = rb.segment_total(base_year)
    gap = rb.base_gap
    if gap is None or abs(gap) > BASE_YEAR_TOLERANCE:
        raise InputValidationError(
            "analyst_inputs.json failed validation:\n  - revenue_build: segments add up to "
            f"{rb.segment_total_base:,.0f} Cr in FY{base_year % 100:02d}, {abs(gap or 1):.1%} "
            f"{'below' if (gap or 0) > 0 else 'above'} reported revenue {rb.reported_base:,.0f} Cr "
            f"(limit {BASE_YEAR_TOLERANCE:.0%}).")

    # forecast: each segment compounds its template growth; the reconciling item keeps its base-year share
    for s in segments:
        prev = s.history["revenue_cr"][base_year]
        for t in range(len(labels)):
            g = tpl.growth({k: v[t] for k, v in s.forecast.items()})
            prev = prev * (1 + g)
            s.growth.append(g)
            s.revenue.append(prev)
    cons_prev = rb.reported_base
    for t in range(len(labels)):
        total = sum(s.revenue[t] for s in segments)
        cons = total * (1 + rb.reconciling_ratio)
        rb.revenue.append(cons)
        rb.growth.append(cons / cons_prev - 1 if cons_prev else 0.0)
        cons_prev = cons

    if fy1_anchor is not None:
        rb.fy1_quarters = float(fy1_anchor.sales)
        d = rb.fy1_vs_quarters
        if d is not None and abs(d) > FY1_LINT:
            rb.lint.append(f"Revenue build {labels[0]} revenue {rb.revenue[0]:,.0f} Cr is {abs(d):.1%} "
                           f"{'above' if d > 0 else 'below'} the estimate from reported quarters "
                           f"({rb.fy1_quarters:,.0f} Cr); the build is used.")
    rb.warnings = list(rb.lint)
    return rb


def apply_build(drivers, rb: RevenueBuild) -> None:
    """The build's base-case growth replaces the revenue-growth path in every forecast year."""
    from .drivers import Override

    drivers.revenue_build = rb
    if not rb.provided:
        return
    src = f"Revenue build ({rb.tpl.label.lower()} template, Revenue Build sheet)"
    drivers.overrides["sales_growth"] = {t: Override(g, src, kind="build") for t, g in enumerate(rb.growth)}
    drivers.notes.append(f"Revenue growth from the revenue build ({rb.tpl.label.lower()} template: "
                         f"{rb.tpl.formula_text}); bull / bear offsets apply on top.")
