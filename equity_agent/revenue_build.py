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
           "price_mix_growth": {"history": {...}, "forecast": {"FY27": 0.01, ...}, "source": {...}}}},
        {"name": "Other", "kind": "other",          # any template: sourced revenue growth only
         "kpis": {"revenue_cr": {...}, "revenue_growth": {"history": {...}, "forecast": {...}, "source": {...}}}}],
      "company_kpis": {...}}                        # templates with company-level KPIs (IT services)

Templates: ``REGISTRY`` (IT services, autos, multi-segment, consumer, pharma, cement, capital goods, metals,
generic). Multi-segment (detected from config
``multi_segment.symbols``) also builds segment EBITDA, sets the EBITDA margin and feeds the linked sum of the parts
(``valuation.linked_sotp``; ``sotp.segments[].build_segment``, checked by ``link_sotp``). A template's growth rule sees this year's and last
year's KPI values (company KPIs merged in), so level KPIs (units, USD/INR) work; history-only KPIs with a ``project``
rule (US$ revenue) are forecast by the build. ``CrossCheck`` compares a company-level revenue estimate with the build
(a lint, not a block).

Rules: every KPI carries a source; history covers at least ``MIN_HISTORY`` reported years including the last
reported year (the base year); forecast KPIs cover every forecast year. The segments must add up to reported revenue
in the base year within ``BASE_YEAR_TOLERANCE``; the remaining gap is a reconciling line held at its base-year share
of the segment total. The build replaces the revenue-growth path in every forecast year (the quarter anchor included:
a lint note when the two FY1 figures differ by more than ``FY1_LINT``); bull / bear offsets apply on top, as for an
analyst override.

Sector templates added in step 7: pharma (volume, price and new launches by geography), cement (volume x realisation
per tonne; ``Check`` rows for utilisation and EBITDA per tonne against the model's margin), capital goods (the only
stock-and-flow template: revenue = opening order book x execution rate, the order book is a projected KPI) and
metals (volume x price deck x realisation factor). A template with a ``stress_kpi`` (metals: the price deck) makes
its own bull and bear cases: the KPI is moved by +/- ``scenarios.price_deck_stress`` in every forecast year, the
build is run again, and the two growth paths are carried on the ``Override`` (``Override.scenario``), so
``Drivers.value`` returns them instead of base + offset. On the Revenue Build sheet the same stress is one cell
(``CHOOSE`` on Drivers!C4) that multiplies the deck, and the Drivers cells link to the build without the offset.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from .errors import InputValidationError

MIN_HISTORY = 3
BASE_YEAR_TOLERANCE = 0.02
FY1_LINT = 0.03
EBITDA_LINT = 0.05  # segment EBITDA vs reported EBITDA in the base year (a note, not a block)
# Reconciliation lints on the history the host agent supplied (notes, never a block; no number changes):
HISTORY_KPI_LINT = 0.02  # growth implied by a segment's historical KPIs vs its reported revenue growth (points)
FX_REVENUE_LINT = 0.02  # US$ revenue x USD/INR vs rupee revenue in the base year (share of rupee revenue)
FALLBACK_WARNING = "Revenue build not provided; top-down growth used"
_FY = re.compile(r"^FY(\d{2})E?$", re.I)


UNIT_TEXT = {"cr": "Rs Cr", "pct": "decimal", "usd_mn": "US$ mn", "inr": "Rs per US$", "count": "number",
             "lakh": "Rs lakh", "units": "units", "mt": "million tonnes", "rs_t": "Rs per tonne", "x": "ratio"}
# Sector constants (lints, never a block)
LEVEL_LINT = 0.02  # volume x realisation vs segment revenue in the base year (cement, metals)
CEMENT_MARGIN_LINT = 0.03  # EBITDA per tonne implied margin vs the model's EBITDA margin (points)
BOOK_TO_BILL_RANGE = (0.3, 3.0)  # order inflow / revenue in a forecast year (capital goods)
ORDER_BOOK_LINT = 0.05  # reported closing order book vs opening + inflow - revenue in the history
PRICE_DECK_STRESS = 0.10  # metals: bull / bear move the price deck by this share (config scenarios.price_deck_stress)

Vals = Dict[str, float]
Cells = Dict[str, str]


@dataclass(frozen=True)
class KPI:
    key: str
    label: str
    unit: str  # a key of UNIT_TEXT; "pct" values are decimals
    forecast: bool  # True: a value for every forecast year; False: history only (the level is forecast by the build)
    lo: float
    hi: float
    # history-only KPI the build projects each forecast year from this year's and last year's KPI values
    project: Optional[Callable[[Vals, Vals], float]] = None
    excel_project: Optional[Callable[[Cells, Cells], str]] = None
    # lints (never a block): forecast or projected values outside lint_lo..lint_hi; for a projected KPI, the reported
    # history against the projection rule run on the history (relative gap above history_lint)
    lint_lo: Optional[float] = None
    lint_hi: Optional[float] = None
    history_lint: Optional[float] = None


@dataclass(frozen=True)
class CrossCheck:
    """A company-level revenue estimate from other KPIs, compared with the build (lint above ``tolerance``)."""
    label: str
    implied: Callable[[Vals], float]  # implied revenue (Rs Cr) from one year's company KPI values
    excel_implied: Callable[[Cells], str]
    tolerance: float
    text: str


@dataclass(frozen=True)
class Check:
    """A derived row shown on the Revenue Build sheet for every forecast year, with an optional plausible range (a
    lint outside it, never a block). A segment check sees the segment's KPI values (company KPIs merged in, plus
    ``revenue_cr``) for this year and last year. A company check sees the company KPIs, ``revenue_cr`` (consolidated
    build revenue), ``total_<kpi>`` for the template's ``sums`` (over the template's own segments) and
    ``ebitda_margin`` (the model's base-case EBITDA margin for the year, known once the drivers are built)."""
    key: str
    label: str
    unit: str
    value: Callable[[Vals, Vals], float]
    excel: Callable[[Cells, Cells], str]
    text: str  # the rule in words (research pack)
    lo: Optional[float] = None
    hi: Optional[float] = None


@dataclass(frozen=True)
class Template:
    key: str
    label: str
    description: str
    sectors: Tuple[str, ...]  # lower-case substrings of Screener's sector
    industries: Tuple[str, ...]  # lower-case substrings of Screener's industry
    kpis: Tuple[KPI, ...]  # per segment
    # segment growth from this year's and last year's KPI values (company KPIs merged in; last year = the base year
    # history in the first forecast year)
    growth: Optional[Callable[[Vals, Vals], float]] = None
    excel_growth: Optional[Callable[[Cells, Cells], str]] = None  # the same as an Excel expression on KPI cells
    formula_text: str = ""
    company_kpis: Tuple[KPI, ...] = ()  # one set for the company (``revenue_build.company_kpis``)
    cross_check: Optional[CrossCheck] = None
    margin_kpi: Optional[str] = None  # segment EBITDA margin KPI: the build also sets the EBITDA margin
    # segment revenue (Rs Cr) implied by one year's KPI values in another currency (IT services: US$ revenue x
    # USD/INR); compared with revenue_cr in the base year, a lint above FX_REVENUE_LINT
    fx_revenue: Optional[Callable[[Vals], float]] = None
    fx_text: str = ""
    fx_title: str = "currency check"
    fx_hint: str = "Check that both series cover the same business and that USD/INR is the year's average"
    fx_tolerance: float = FX_REVENUE_LINT
    allows_other: bool = True  # segments of kind "other" allowed
    segment_checks: Tuple[Check, ...] = ()
    company_checks: Tuple[Check, ...] = ()
    sums: Tuple[str, ...] = ()  # segment KPIs added up over the template's own segments for the company checks
    # forecast KPI the bull / bear cases move by +/- the price-deck stress, instead of the flat growth offset
    stress_kpi: Optional[str] = None

    @property
    def builds(self) -> bool:
        return self.growth is not None

    def kpi(self, key: str) -> KPI:
        return next(k for k in self.kpis + self.company_kpis + OTHER.kpis if k.key == key)

    def segment(self, kind: Optional[str]) -> "Template":
        """The KPI set and growth rule for a segment: the template's own, or ``OTHER`` for ``"kind": "other"``."""
        return OTHER if kind == "other" else self


REVENUE = KPI("revenue_cr", "Revenue (₹ Cr)", "cr", False, 0.0, 1e9)
_PCT = (-0.5, 1.0)

# A segment outside the template's KPIs (spares and services at an automaker, say): sourced revenue growth only.
OTHER = Template(
    "other", "Other segment", "A segment the template's KPIs do not describe: sourced revenue growth",
    sectors=(), industries=(), kpis=(REVENUE, KPI("revenue_growth", "Revenue growth", "pct", True, *_PCT)),
    growth=lambda k, p: k["revenue_growth"], excel_growth=lambda c, p: c["revenue_growth"],
    formula_text="revenue growth as sourced")

_USD = KPI("usd_revenue_mn", "US$ revenue (mn)", "usd_mn", False, 0.0, 1e7,
           project=lambda k, p: p["usd_revenue_mn"] * (1 + k["cc_growth"] + k["cross_currency"]),
           excel_project=lambda c, p: f"{p['usd_revenue_mn']}*(1+{c['cc_growth']}+{c['cross_currency']})")

_VOL = KPI("volume_mt", "Volume (mn tonnes)", "mt", True, 0.0, 1e4)
_ORDER_BOOK = KPI(
    "order_book_cr", "Order book, closing (₹ Cr)", "cr", False, 0.0, 1e8,
    project=lambda k, p: p["order_book_cr"] + k["order_inflow_cr"] - p["order_book_cr"] * k["execution_rate"],
    excel_project=lambda c, p: f"{p['order_book_cr']}+{c['order_inflow_cr']}-{p['order_book_cr']}*{c['execution_rate']}",
    lint_lo=0.0, history_lint=ORDER_BOOK_LINT)

REGISTRY: Dict[str, Template] = {
    "it_services": Template(
        "it_services", "IT services",
        "Per segment: US$ revenue grown at constant-currency growth plus the company's cross-currency effect, "
        "converted at USD/INR; headcount x revenue per employee as a cross-check",
        sectors=("information technology",), industries=("software & consulting", "it enabled services"),
        kpis=(REVENUE, _USD, KPI("cc_growth", "Constant-currency growth", "pct", True, *_PCT)),
        company_kpis=(KPI("cross_currency", "Cross-currency effect", "pct", True, -0.2, 0.2),
                      KPI("usdinr", "USD/INR (average)", "inr", True, 40.0, 200.0),
                      KPI("headcount", "Headcount (average)", "count", True, 0.0, 1e8),
                      KPI("revenue_per_employee_lakh", "Revenue per employee (₹ lakh)", "lakh", True, 0.0, 1e4)),
        growth=lambda k, p: k["usd_revenue_mn"] * k["usdinr"] / (p["usd_revenue_mn"] * p["usdinr"]) - 1,
        excel_growth=lambda c, p: (f"({c['usd_revenue_mn']}*{c['usdinr']})/({p['usd_revenue_mn']}*{p['usdinr']})"
                                   "-1"),
        formula_text="US$ revenue = last year x (1 + cc growth + cross-currency); revenue growth = (US$ revenue x "
                     "USD/INR) / last year's - 1",
        fx_revenue=lambda k: k["usd_revenue_mn"] * k["usdinr"] / 10,  # US$ mn x Rs per US$ = Rs mn = Rs Cr x 10
        fx_text="US$ revenue x average USD/INR",
        cross_check=CrossCheck(
            "Headcount x revenue per employee (₹ Cr)",
            implied=lambda k: k["headcount"] * k["revenue_per_employee_lakh"] / 100,
            excel_implied=lambda c: f"{c['headcount']}*{c['revenue_per_employee_lakh']}/100",
            tolerance=0.05, text="headcount x revenue per employee within 5% of build revenue")),
    "autos": Template(
        "autos", "Autos", "Per segment (domestic, exports): units sold x average revenue per unit, with growth in "
                          "revenue per unit",
        sectors=(), industries=("passenger cars", "2/3 wheelers", "commercial vehicles", "tractors"),
        kpis=(REVENUE, KPI("units", "Units sold", "units", True, 0.0, 1e9),
              KPI("revenue_per_unit_growth", "Revenue per unit growth", "pct", True, *_PCT)),
        growth=lambda k, p: k["units"] / p["units"] * (1 + k["revenue_per_unit_growth"]) - 1,
        excel_growth=lambda c, p: f"{c['units']}/{p['units']}*(1+{c['revenue_per_unit_growth']})-1",
        formula_text="revenue growth = units / last year's units x (1 + revenue per unit growth) - 1"),
    "multi_segment": Template(
        "multi_segment", "Multi-segment",
        "Per segment: revenue growth and EBITDA margin; consolidated EBITDA = segments + eliminations; the segments "
        "feed the sum of the parts (sotp.segments[].build_segment)",
        sectors=(), industries=(),  # detected from config multi_segment.symbols, not from the sector
        kpis=(REVENUE, KPI("revenue_growth", "Revenue growth", "pct", True, *_PCT),
              KPI("ebitda_margin", "EBITDA margin", "pct", True, -1.0, 1.0)),
        growth=lambda k, p: k["revenue_growth"], excel_growth=lambda c, p: c["revenue_growth"],
        formula_text="revenue growth as sourced; segment EBITDA = revenue x EBITDA margin",
        margin_kpi="ebitda_margin", allows_other=False),
    "consumer": Template(
        "consumer", "Consumer", "Per segment: volume growth and price / mix growth",
        sectors=("fast moving consumer goods", "consumer durables"),
        industries=("paints", "personal care", "household", "packaged foods", "fmcg"),
        kpis=(REVENUE, KPI("volume_growth", "Volume growth", "pct", True, *_PCT),
              KPI("price_mix_growth", "Price / mix growth", "pct", True, *_PCT)),
        growth=lambda k, p: (1 + k["volume_growth"]) * (1 + k["price_mix_growth"]) - 1,
        excel_growth=lambda c, p: f"(1+{c['volume_growth']})*(1+{c['price_mix_growth']})-1",
        formula_text="revenue growth = (1 + volume growth) x (1 + price / mix growth) - 1"),
    "pharma": Template(
        "pharma", "Pharma",
        "Per geography (India, US, rest of world, API): base-business volume growth and price change (US: price "
        "erosion, a negative number) plus the growth contributed by new launches",
        sectors=("pharmaceuticals",), industries=("pharmaceuticals", "biotechnology"),
        kpis=(REVENUE, KPI("volume_growth", "Base-business volume growth", "pct", True, *_PCT),
              KPI("price_growth", "Price change (US: price erosion)", "pct", True, -0.5, 0.5),
              KPI("new_launch_contribution", "New launches, contribution to growth", "pct", True, -0.3, 0.5)),
        growth=lambda k, p: ((1 + k["volume_growth"]) * (1 + k["price_growth"]) - 1
                             + k["new_launch_contribution"]),
        excel_growth=lambda c, p: (f"(1+{c['volume_growth']})*(1+{c['price_growth']})-1"
                                   f"+{c['new_launch_contribution']}"),
        formula_text="revenue growth = (1 + base volume growth) x (1 + price change) - 1 + new-launch contribution"),
    "cement": Template(
        "cement", "Cement",
        "Per segment: volume (million tonnes) x realisation per tonne; for the company, capacity (utilisation) and "
        "EBITDA per tonne as a cross-check on the model's EBITDA margin",
        sectors=("cement",), industries=("cement",),
        kpis=(REVENUE, _VOL, KPI("realisation_per_tonne", "Realisation (₹ per tonne)", "rs_t", True, 0.0, 1e6)),
        company_kpis=(KPI("capacity_mt", "Capacity (mn tonnes)", "mt", True, 0.0, 1e4),
                      KPI("ebitda_per_tonne", "EBITDA (₹ per tonne)", "rs_t", True, -1e5, 1e5)),
        growth=lambda k, p: (k["volume_mt"] * k["realisation_per_tonne"]
                             / (p["volume_mt"] * p["realisation_per_tonne"]) - 1),
        excel_growth=lambda c, p: (f"({c['volume_mt']}*{c['realisation_per_tonne']})"
                                   f"/({p['volume_mt']}*{p['realisation_per_tonne']})-1"),
        formula_text="revenue growth = (volume x realisation per tonne) / last year's - 1",
        fx_revenue=lambda k: k["volume_mt"] * k["realisation_per_tonne"] / 10,  # mn t x Rs/t = Rs mn = Rs Cr x 10
        fx_text="volume x realisation per tonne", fx_title="level check", fx_tolerance=LEVEL_LINT,
        fx_hint="Check the units (million tonnes, Rs per tonne) and that volume and realisation describe the "
                "segment's revenue",
        sums=("volume_mt",),
        company_checks=(
            Check("utilisation", "Capacity utilisation (segment volume / capacity)", "pct",
                  value=lambda k, p: k["total_volume_mt"] / k["capacity_mt"],
                  excel=lambda c, p: f"{c['total_volume_mt']}/{c['capacity_mt']}",
                  text="volume of the cement segments must not exceed capacity (lint above 100% utilisation)",
                  hi=1.0),
            Check("implied_margin", "EBITDA per tonne x volume / build revenue", "pct",
                  value=lambda k, p: k["ebitda_per_tonne"] * k["total_volume_mt"] / 10 / k["revenue_cr"],
                  excel=lambda c, p: f"{c['ebitda_per_tonne']}*{c['total_volume_mt']}/10/{c['revenue_cr']}",
                  text="EBITDA per tonne x volume / build revenue = the EBITDA margin the per-tonne view implies"),
            Check("margin_gap", "Implied less model EBITDA margin (Drivers), points", "pct",
                  value=lambda k, p: (k["ebitda_per_tonne"] * k["total_volume_mt"] / 10 / k["revenue_cr"]
                                      - k["ebitda_margin"]),
                  excel=lambda c, p: (f"{c['ebitda_per_tonne']}*{c['total_volume_mt']}/10/{c['revenue_cr']}"
                                      f"-{c['ebitda_margin']}"),
                  text=f"implied EBITDA margin within {CEMENT_MARGIN_LINT:.0%} (points) of the model's EBITDA "
                       "margin (lint; override ebitda_margin with a source to align the model)",
                  lo=-CEMENT_MARGIN_LINT, hi=CEMENT_MARGIN_LINT))),
    "capital_goods": Template(
        "capital_goods", "Capital goods and defence",
        "Per segment, order-book driven: revenue = opening order book x execution rate; closing order book = "
        "opening + order inflow - revenue, rolled forward every forecast year",
        sectors=("electrical equipment", "aerospace & defen", "industrial manufacturing"),
        industries=("electrical equipment", "aerospace & defen", "defence", "ship building", "railway wagons",
                    "civil construction"),
        kpis=(REVENUE, _ORDER_BOOK, KPI("order_inflow_cr", "Order inflow (₹ Cr)", "cr", True, 0.0, 1e8),
              KPI("execution_rate", "Execution rate (revenue / opening order book)", "pct", True, 0.0, 3.0,
                  lint_hi=1.0)),
        growth=lambda k, p: p["order_book_cr"] * k["execution_rate"] / p["revenue_cr"] - 1,
        excel_growth=lambda c, p: f"{p['order_book_cr']}*{c['execution_rate']}/{p['revenue_cr']}-1",
        formula_text="revenue = opening order book x execution rate; closing order book = opening + order inflow "
                     "- revenue",
        segment_checks=(
            Check("book_to_bill", "Book-to-bill (order inflow / revenue)", "x",
                  value=lambda k, p: k["order_inflow_cr"] / k["revenue_cr"],
                  excel=lambda c, p: f"{c['order_inflow_cr']}/{c['revenue_cr']}",
                  text=f"book-to-bill (order inflow / revenue) between {BOOK_TO_BILL_RANGE[0]} and "
                       f"{BOOK_TO_BILL_RANGE[1]} in every forecast year (lint outside)",
                  lo=BOOK_TO_BILL_RANGE[0], hi=BOOK_TO_BILL_RANGE[1]),
            Check("book_cover", "Order book / revenue (years)", "x",
                  value=lambda k, p: k["order_book_cr"] / k["revenue_cr"],
                  excel=lambda c, p: f"{c['order_book_cr']}/{c['revenue_cr']}",
                  text="closing order book / revenue, in years of revenue (information)"))),
    "metals": Template(
        "metals", "Metals",
        "Per segment: volume (million tonnes) x realisation per tonne, where realisation = a sourced commodity "
        "price deck x a realisation factor; bull and bear move the price deck, not revenue growth",
        sectors=("ferrous metals", "diversified metals", "minerals & mining"),
        industries=("iron & steel", "aluminium", "copper", "zinc", "diversified metals", "industrial minerals"),
        kpis=(REVENUE, _VOL, KPI("price_deck", "Commodity price deck (₹ per tonne)", "rs_t", True, 0.0, 1e8),
              KPI("realisation_factor", "Realisation factor (realisation / deck price)", "x", True, 0.05, 20.0)),
        growth=lambda k, p: (k["volume_mt"] * k["price_deck"] * k["realisation_factor"]
                             / (p["volume_mt"] * p["price_deck"] * p["realisation_factor"]) - 1),
        excel_growth=lambda c, p: (f"({c['volume_mt']}*{c['price_deck']}*{c['realisation_factor']})"
                                   f"/({p['volume_mt']}*{p['price_deck']}*{p['realisation_factor']})-1"),
        formula_text="revenue growth = (volume x price deck x realisation factor) / last year's - 1",
        fx_revenue=lambda k: k["volume_mt"] * k["price_deck"] * k["realisation_factor"] / 10,
        fx_text="volume x price deck x realisation factor", fx_title="level check", fx_tolerance=LEVEL_LINT,
        fx_hint="Check the units (million tonnes, Rs per tonne) and that the realisation factor is the segment's "
                "revenue per tonne divided by the deck price",
        stress_kpi="price_deck"),
    "generic": Template(
        "generic", "Generic", "No segment KPIs: the top-down revenue-growth path is used", sectors=(), industries=(),
        kpis=()),
}


def detect_template(sector: str, industry: str, multi_segment: bool = False) -> str:
    """``multi_segment``: the symbol is in config ``multi_segment.symbols`` (Screener has no segment data)."""
    if multi_segment:
        return "multi_segment"
    s, i = (sector or "").lower(), (industry or "").lower()
    for key, t in REGISTRY.items():
        if t.builds and (any(x in s for x in t.sectors) or any(x in i for x in t.industries)):
            return key
    return "generic"


def _kpi_info(k: KPI) -> dict:
    return {"key": k.key, "label": k.label, "unit": UNIT_TEXT[k.unit], "history_years_min": MIN_HISTORY,
            "forecast_every_year": k.forecast}


def template_info(key: str) -> dict:
    """What the research pack tells the host agent about a template."""
    t = REGISTRY[key]
    out = {"key": t.key, "label": t.label, "description": t.description, "formula": t.formula_text,
           "kpis": [_kpi_info(k) for k in t.kpis]}
    if t.company_kpis:
        out["company_kpis"] = [_kpi_info(k) for k in t.company_kpis]
    if t.cross_check:
        out["cross_check"] = t.cross_check.text
    checks = [c.text for c in t.segment_checks + t.company_checks]
    for k in t.kpis + t.company_kpis:
        if k.lint_lo is not None:
            checks.append(f"{k.label}: lint when below {k.lint_lo:g} in a forecast year")
        if k.lint_hi is not None:
            checks.append(f"{k.label}: lint when above {k.lint_hi:g} in a forecast year")
        if k.history_lint is not None:
            checks.append(f"{k.label}: the reported history must follow the roll-forward within "
                          f"{k.history_lint:.0%} (lint; cancellations and revaluations explain a gap)")
    if t.fx_revenue is not None and t.fx_title != "currency check":
        checks.append(f"{t.fx_text} within {t.fx_tolerance:.0%} of segment revenue in the base year (lint)")
    if checks:
        out["checks"] = checks
    if t.stress_kpi:
        out["scenarios"] = (f"Bull and bear move {t.kpi(t.stress_kpi).label.split(' (')[0].lower()} by +/- config "
                            f"scenarios.price_deck_stress (default {PRICE_DECK_STRESS:.0%}) in every forecast year; "
                            "the flat revenue-growth offset is not applied")
    if t.builds and t.allows_other:
        out["other_segment"] = {"kind": "other", "description": OTHER.description,
                                "kpis": [_kpi_info(k) for k in OTHER.kpis]}
    return out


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
    if key and REGISTRY[key].margin_kpi and any(ov.get("driver") == "ebitda_margin" for ov in driver_overrides or []):
        errs.append(f"the {key} revenue build and an ebitda_margin driver override both set the EBITDA margin; "
                    "keep one.")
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
        kind = s.get("kind")
        if kind not in (None, "other"):
            errs.append(f"{where}: kind must be 'other' or omitted.")
            continue
        if kind == "other" and t is not None and not t.allows_other:
            errs.append(f"{where}: the {t.key} template takes no 'other' segments (every segment needs an EBITDA "
                        "margin).")
            continue
        spec_t = OTHER if kind == "other" else t
        errs += _kpi_errors(s.get("kpis"), spec_t, where,
                            "an other segment" if kind == "other" else f"the {t.key} template" if t else "",
                            source_errors)
    co = rb.get("company_kpis")
    if t is not None and t.company_kpis:
        errs += _kpi_errors(co, t, "revenue_build.company_kpis", f"the {t.key} template", source_errors,
                            company=True)
    elif t is not None and co:
        errs.append(f"revenue_build.company_kpis: the {t.key} template takes no company KPIs.")
    elif t is None and co is not None:  # template detected at build time: structure only for now
        errs += _kpi_errors(co, None, "revenue_build.company_kpis", "", source_errors)
    return errs


def _kpi_errors(kpis, t: Optional[Template], where: str, owner: str, source_errors, company: bool = False
                ) -> List[str]:
    """Checks one block of KPI entries (a segment's ``kpis`` or ``company_kpis``) against the template, when known."""
    if not isinstance(kpis, dict) or not kpis:
        return [f"{where}: {'company_kpis' if company else 'kpis'} must be an object of KPI entries."]
    errs: List[str] = []
    known = {k.key: k for k in (t.company_kpis if company else t.kpis)} if t else None
    if known is not None:
        for k in known:
            if k not in kpis:
                errs.append(f"{where}: KPI '{k}' is required by {owner}.")
        for k in kpis:
            if k not in known:
                errs.append(f"{where}: KPI '{k}' is not part of {owner} ({', '.join(known)}).")
    for k, e in kpis.items():
        w = f"{where}.kpis.{k}" if not company else f"{where}.{k}"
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
    forecast: Dict[str, List[float]]  # kpi -> value per forecast year (projected KPIs included)
    sources: Dict[str, str]  # kpi -> source text
    revenue: List[float] = field(default_factory=list)  # forecast revenue per year
    growth: List[float] = field(default_factory=list)  # forecast revenue growth per year
    kind: Optional[str] = None  # None = the template's KPIs; "other" = sourced revenue growth
    ebitda: List[float] = field(default_factory=list)  # forecast EBITDA per year (templates with margin_kpi)
    checks: Dict[str, List[Optional[float]]] = field(default_factory=dict)  # segment check -> value per year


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
    company: Optional[SegmentBuild] = None  # company-level KPIs (template.company_kpis)
    # segment EBITDA (templates with margin_kpi): consolidated = segments x (1 + base-year eliminations share)
    reported_ebitda_base: Optional[float] = None
    seg_ebitda_base: Optional[float] = None
    ebitda: List[float] = field(default_factory=list)  # consolidated build EBITDA (base case) per forecast year
    margin: List[float] = field(default_factory=list)  # its EBITDA margin per forecast year
    cross_implied: List[float] = field(default_factory=list)  # cross-check revenue per forecast year
    cross_gap: List[float] = field(default_factory=list)  # cross-check / build revenue - 1 per forecast year
    checks: Dict[str, List[Optional[float]]] = field(default_factory=dict)  # company check -> value per year
    # templates with a stress KPI (metals): the price-deck stress and the consolidated growth / revenue path of the
    # bull and bear cases (the deck moved by +/- stress in every forecast year)
    stress: Optional[float] = None
    scenario_growth: Dict[str, List[float]] = field(default_factory=dict)
    scenario_revenue: Dict[str, List[float]] = field(default_factory=dict)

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

    @property
    def has_ebitda(self) -> bool:
        return bool(self.ebitda)

    @property
    def elim_base(self) -> Optional[float]:
        """Eliminations / unallocated EBITDA in the base year: reported - segment total."""
        if self.reported_ebitda_base is None or self.seg_ebitda_base is None:
            return None
        return self.reported_ebitda_base - self.seg_ebitda_base

    @property
    def elim_ratio(self) -> float:
        """Eliminations as a share of segment EBITDA in the base year (held in the forecast)."""
        return self.elim_base / self.seg_ebitda_base if self.seg_ebitda_base else 0.0

    def segment_ebitda(self, year: int) -> Optional[float]:
        mk = self.tpl.margin_kpi
        vals = [s.history["revenue_cr"].get(year, None) for s in self.segments]
        ms = [s.history[mk].get(year) for s in self.segments]
        if not vals or any(v is None for v in vals + ms):
            return None
        return sum(v * m for v, m in zip(vals, ms))

    def segment_total(self, year: int) -> Optional[float]:
        vals = [s.history.get("revenue_cr", {}).get(year) for s in self.segments]
        return sum(vals) if vals and all(v is not None for v in vals) else None

    def to_dict(self) -> dict:
        extra: dict = {}
        if self.checks or any(s.checks for s in self.segments):  # keys present only for templates with checks
            rnd = lambda xs: [None if x is None else round(x, 6) for x in xs]  # noqa: E731
            extra["checks"] = {**{k: rnd(v) for k, v in self.checks.items()},
                               **{f"{s.name}: {k}": rnd(v) for s in self.segments for k, v in s.checks.items()}}
        if self.scenario_growth:
            extra["price_deck_stress"] = self.stress
            extra["scenario_growth"] = {k: [round(x, 6) for x in v] for k, v in self.scenario_growth.items()}
        return {**self._core_dict(), **extra}

    def _core_dict(self) -> dict:
        return {"template": self.template, "detected_template": self.detected, "provided": self.provided,
                "segments": [s.name for s in self.segments],
                "base_year": f"FY{self.base_year % 100:02d}" if self.base_year else None,
                "base_year_gap": round(self.base_gap, 6) if self.base_gap is not None else None,
                "revenue_cr": [round(x, 2) for x in self.revenue],
                "growth": [round(x, 6) for x in self.growth],
                "fy1_vs_quarter_anchor": (round(self.fy1_vs_quarters, 6) if self.fy1_vs_quarters is not None
                                          else None),
                "cross_check_gap": [round(x, 6) for x in self.cross_gap] or None,
                "ebitda_cr": [round(x, 2) for x in self.ebitda] or None,
                "ebitda_margin": [round(x, 6) for x in self.margin] or None,
                "eliminations_share_of_segment_ebitda": round(self.elim_ratio, 6) if self.has_ebitda else None,
                "lint": list(self.lint), "warning": None if self.provided else FALLBACK_WARNING}


def build_revenue(fin, raw: Optional[dict], labels: List[str], fy1_anchor=None, multi_segment: bool = False,
                  cfg: Optional[dict] = None) -> RevenueBuild:
    """Run the build from ``analyst_inputs.revenue_build`` (``raw``, already structurally valid) or return the
    fallback. Raises ``InputValidationError`` when the inputs do not fit the reported financials. ``cfg``: the
    market config (read from ``config/market.json`` when omitted; used for ``scenarios.price_deck_stress``)."""
    detected = detect_template(fin.sector, fin.industry, multi_segment)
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

    def read(name: str, kind: Optional[str], kpis: dict, specs: Tuple[KPI, ...], where: str) -> SegmentBuild:
        hist, fcst, srcs = {}, {}, {}
        for spec in specs:
            e = kpis[spec.key]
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
        return SegmentBuild(name, hist, fcst, srcs, kind=kind)

    segments = [read(s["name"], s.get("kind"), s["kpis"], tpl.segment(s.get("kind")).kpis,
                     f"revenue_build.segments[{i}] ({s['name']})") for i, s in enumerate(raw["segments"])]
    company = (read("Company", None, raw["company_kpis"], tpl.company_kpis, "revenue_build.company_kpis")
               if tpl.company_kpis else None)
    if errs:
        raise InputValidationError("analyst_inputs.json failed validation:\n  - " + "\n  - ".join(errs))

    rb = RevenueBuild(template=key, detected=detected, provided=True, segments=segments, base_year=base_year,
                      labels=list(labels), rationale=str(raw.get("rationale", "")), company=company)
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
    def year_vals(sb: Optional[SegmentBuild], t: int) -> Vals:
        """KPI values in forecast year t (t = -1: the base year)."""
        if sb is None:
            return {}
        if t < 0:
            return {k: h[base_year] for k, h in sb.history.items()}
        return {k: v[t] for k, v in sb.forecast.items() if t < len(v)}

    def run(stress: float = 0.0):
        """Every segment's forecast with the template's stress KPI moved by ``stress`` in every forecast year (0 =
        the base case). Per segment: (KPI values incl. projected ones, growth, revenue, [(this year's values, last
        year's values)]); then consolidated revenue and growth. ``revenue_cr`` is among the values."""
        out = []
        for s in segments:
            st = tpl.segment(s.kind)
            fc = {k: list(v) for k, v in s.forecast.items()}
            if stress and s.kind is None and tpl.stress_kpi in fc:
                fc[tpl.stress_kpi] = [v * (1 + stress) for v in fc[tpl.stress_kpi]]
            last = {**year_vals(company, -1), **year_vals(s, -1)}
            growth, revenue, years = [], [], []
            for t in range(len(labels)):
                cur = {**year_vals(company, t), **{k: v[t] for k, v in fc.items() if t < len(v)}}
                try:
                    for spec in st.kpis:
                        if spec.project is not None:
                            cur[spec.key] = spec.project(cur, last)
                            fc.setdefault(spec.key, []).append(cur[spec.key])
                    g = st.growth(cur, last)
                except ZeroDivisionError:
                    raise InputValidationError(
                        f"analyst_inputs.json failed validation:\n  - revenue_build.segments ({s.name}): a KPI the "
                        f"growth formula divides by is zero in {labels[t - 1] if t else f'FY{base_year % 100:02d}'}.")
                cur["revenue_cr"] = last["revenue_cr"] * (1 + g)
                growth.append(g)
                revenue.append(cur["revenue_cr"])
                years.append((cur, last))
                last = cur
            out.append((fc, growth, revenue, years))
        cons, cons_growth, prev = [], [], rb.reported_base
        for t in range(len(labels)):
            c = sum(o[2][t] for o in out) * (1 + rb.reconciling_ratio)
            cons.append(c)
            cons_growth.append(c / prev - 1 if prev else 0.0)
            prev = c
        return out, cons, cons_growth

    def lint_range(owner: str, label: str, vals, lo, hi, fmt) -> None:
        low = [f"{lab} {fmt(v)}" for lab, v in zip(labels, vals) if v is not None and lo is not None and v < lo]
        high = [f"{lab} {fmt(v)}" for lab, v in zip(labels, vals) if v is not None and hi is not None and v > hi]
        for off, word, limit in ((low, "below", lo), (high, "above", hi)):
            if off:
                rb.lint.append(f"Revenue build check: {owner}{label.strip().split(' (')[0].lower()} is {word} "
                               f"{fmt(limit)} ({', '.join(off)}); the build is used as supplied.")

    base_run, rb.revenue, rb.growth = run()
    for s, (fc, growth, revenue, years) in zip(segments, base_run):
        st = tpl.segment(s.kind)
        s.forecast, s.growth, s.revenue = fc, growth, revenue
        for spec in st.kpis:
            if spec.lint_lo is not None or spec.lint_hi is not None:
                lint_range(f"{s.name}: ", spec.label, fc[spec.key], spec.lint_lo, spec.lint_hi, _fmt_of(spec.unit))
        for chk in st.segment_checks:
            s.checks[chk.key] = [_safe(chk.value, cur, last) for cur, last in years]
            lint_range(f"{s.name}: ", chk.label, s.checks[chk.key], chk.lo, chk.hi, _fmt_of(chk.unit))
    if company is not None:
        for spec in tpl.company_kpis:
            if spec.lint_lo is not None or spec.lint_hi is not None:
                lint_range("", spec.label, company.forecast[spec.key], spec.lint_lo, spec.lint_hi,
                           _fmt_of(spec.unit))
    if tpl.stress_kpi:
        if cfg is None:
            from .config import load_market_config

            cfg = load_market_config()
        rb.stress = float((cfg.get("scenarios") or {}).get("price_deck_stress", PRICE_DECK_STRESS))
        for name, sign in (("bull", 1.0), ("bear", -1.0)):
            _, rb.scenario_revenue[name], rb.scenario_growth[name] = run(sign * rb.stress)

    mk = tpl.margin_kpi
    if mk:
        for s in segments:
            s.ebitda = [rv * m for rv, m in zip(s.revenue, s.forecast[mk])]
        rb.reported_ebitda_base = float(fin.lines["ebitda"][-1])
        rb.seg_ebitda_base = rb.segment_ebitda(base_year)
        for t in range(len(labels)):
            e = sum(s.ebitda[t] for s in segments) * (1 + rb.elim_ratio)
            rb.ebitda.append(e)
            rb.margin.append(e / rb.revenue[t] if rb.revenue[t] else 0.0)
        gap = rb.elim_base / rb.reported_ebitda_base if rb.reported_ebitda_base else None
        if gap is not None and abs(gap) > EBITDA_LINT:
            rb.lint.append(f"Segment EBITDA in FY{base_year % 100:02d} ({rb.seg_ebitda_base:,.0f} Cr) is {abs(gap):.1%} "
                           f"{'below' if gap > 0 else 'above'} reported EBITDA ({rb.reported_ebitda_base:,.0f} Cr); "
                           "the gap is carried as eliminations at its base-year share of segment EBITDA.")

    xc = tpl.cross_check
    if xc is not None and company is not None:
        rb.cross_implied = [xc.implied(year_vals(company, t)) for t in range(len(labels))]
        rb.cross_gap = [x / r - 1 for x, r in zip(rb.cross_implied, rb.revenue)]
        off = [f"{lab} {g:+.1%}" for lab, g in zip(labels, rb.cross_gap) if abs(g) > xc.tolerance]
        if off:
            rb.lint.append(f"Revenue build cross-check: {xc.label.split(' (')[0].lower()} differs from build revenue "
                           f"by more than {xc.tolerance:.0%} ({', '.join(off)}); the build is used.")

    company_checks(rb)  # those that need the model's EBITDA margin wait for apply_build
    rb.lint += reconciliation_lints(rb)

    if fy1_anchor is not None:
        rb.fy1_quarters = float(fy1_anchor.sales)
        d = rb.fy1_vs_quarters
        if d is not None and abs(d) > FY1_LINT:
            rb.lint.append(f"Revenue build {labels[0]} revenue {rb.revenue[0]:,.0f} Cr is {abs(d):.1%} "
                           f"{'above' if d > 0 else 'below'} the estimate from reported quarters "
                           f"({rb.fy1_quarters:,.0f} Cr); the build is used.")
    rb.warnings = list(rb.lint)
    return rb


def _fmt_of(unit: str) -> Callable[[float], str]:
    return {"pct": lambda v: f"{v:.1%}", "x": lambda v: f"{v:.2f}x", "mt": lambda v: f"{v:,.2f}"}.get(
        unit, lambda v: f"{v:,.0f}")


def _safe(fn, cur: Vals, last: Vals) -> Optional[float]:
    try:
        return fn(cur, last)
    except ZeroDivisionError:
        return None


def company_checks(rb: RevenueBuild, margins: Optional[List[float]] = None) -> None:
    """Company-level checks of the template (``Template.company_checks``), per forecast year. A check that needs
    the model's EBITDA margin (``margins``, base case) is left for the call from ``apply_build``. Lint only."""
    tpl = rb.tpl
    if not rb.provided or not tpl.company_checks:
        return
    own = [s for s in rb.segments if s.kind is None]
    n = len(rb.labels)

    def vals(t: int) -> Vals:
        if t < 0:
            out = _hist_vals(rb.company, rb.base_year)
            out["revenue_cr"] = rb.reported_base
            for k in tpl.sums:
                out[f"total_{k}"] = sum(s.history[k][rb.base_year] for s in own)
        else:
            out = {k: v[t] for k, v in rb.company.forecast.items()} if rb.company is not None else {}
            out["revenue_cr"] = rb.revenue[t]
            for k in tpl.sums:
                out[f"total_{k}"] = sum(s.forecast[k][t] for s in own)
            if margins is not None:
                out["ebitda_margin"] = margins[t]
        return out

    for chk in tpl.company_checks:
        if chk.key in rb.checks:
            continue
        try:
            series = [_safe(chk.value, vals(t), vals(t - 1)) for t in range(n)]
        except KeyError:
            continue  # needs a model value not known yet
        rb.checks[chk.key] = series
        fmt = _fmt_of(chk.unit)
        for word, limit, off in (
                ("below", chk.lo, [f"{lab} {fmt(v)}" for lab, v in zip(rb.labels, series)
                                   if v is not None and chk.lo is not None and v < chk.lo]),
                ("above", chk.hi, [f"{lab} {fmt(v)}" for lab, v in zip(rb.labels, series)
                                   if v is not None and chk.hi is not None and v > chk.hi])):
            if off:
                msg = (f"Revenue build check: {chk.label.strip().split(' (')[0].lower()} is {word} {fmt(limit)} "
                       f"({', '.join(off)}); {chk.text}. The build is used as supplied.")
                rb.lint.append(msg)
                if msg not in rb.warnings and margins is not None:
                    rb.warnings.append(msg)


def _hist_vals(sb: Optional[SegmentBuild], year: int) -> Vals:
    """One reported year's KPI values (KPIs without a value for the year are left out)."""
    if sb is None:
        return {}
    return {k: h[year] for k, h in sb.history.items() if year in h}


def reconciliation_lints(rb: RevenueBuild) -> List[str]:
    """Two checks of the supplied history against itself. Lint only: they never block a render or change a number.

    1. Historical KPIs vs segment revenue: for every pair of consecutive reported years the segment's growth rule
       is run on the historical KPI values and compared with the growth of its reported revenue. A gap above
       ``HISTORY_KPI_LINT`` means the KPIs do not describe the revenue they are meant to forecast (a volume series
       for a different perimeter, a mix-up of units, a typing error).
    2. Currency (templates with ``fx_revenue``, i.e. IT services): US$ revenue x average USD/INR in the base year
       against rupee revenue, per segment and in total. A gap above ``FX_REVENUE_LINT`` usually means the US$
       series and the rupee series come from different perimeters or the rate is not the year's average.
    """
    if not rb.provided:
        return []
    out: List[str] = []
    tpl = rb.tpl
    fy = lambda y: f"FY{y % 100:02d}"  # noqa: E731

    gaps: List[str] = []
    for s in rb.segments:
        st = tpl.segment(s.kind)
        rev = s.history.get("revenue_cr", {})
        for y in sorted(rev):
            if y - 1 not in rev or not rev[y - 1]:
                continue
            cur = {**_hist_vals(rb.company, y), **_hist_vals(s, y)}
            last = {**_hist_vals(rb.company, y - 1), **_hist_vals(s, y - 1)}
            try:
                implied = st.growth(cur, last)
            except (KeyError, ZeroDivisionError):
                continue  # a KPI without a value in one of the two years: nothing to compare
            actual = rev[y] / rev[y - 1] - 1
            if abs(implied - actual) > HISTORY_KPI_LINT:
                gaps.append(f"{s.name} {fy(y)} KPIs {implied:+.1%} vs revenue {actual:+.1%}")
    if gaps:
        out.append(f"Revenue build history: growth implied by the historical KPIs differs from reported segment "
                   f"revenue growth by more than {HISTORY_KPI_LINT:.0%} ({'; '.join(gaps)}). Check the KPI series "
                   "and its perimeter; the build is used as supplied.")

    if tpl.fx_revenue is not None and rb.base_year is not None:
        y = rb.base_year
        off: List[str] = []
        tot_fx = tot_inr = 0.0
        complete = True
        for s in rb.segments:
            if s.kind == "other":
                complete = False  # no US$ series for this segment: the total cannot be compared
                continue
            try:
                fx = tpl.fx_revenue({**_hist_vals(rb.company, y), **_hist_vals(s, y)})
                inr = s.history["revenue_cr"][y]
            except KeyError:
                complete = False
                continue
            tot_fx += fx
            tot_inr += inr
            if inr and abs(fx / inr - 1) > tpl.fx_tolerance:
                off.append(f"{s.name} {fx:,.0f} vs {inr:,.0f} Cr ({fx / inr - 1:+.1%})")
        total_gap = tot_fx / tot_inr - 1 if tot_inr else None
        if off or (complete and total_gap is not None and abs(total_gap) > tpl.fx_tolerance):
            detail = "; ".join(off) if off else f"total {tot_fx:,.0f} vs {tot_inr:,.0f} Cr ({total_gap:+.1%})"
            out.append(f"Revenue build {tpl.fx_title}: {tpl.fx_text} in {fy(y)} differs from rupee revenue by more "
                       f"than {tpl.fx_tolerance:.0%} ({detail}). {tpl.fx_hint}; the build is used as supplied.")

    # 3. projected KPIs with a history lint (order book): the roll-forward rule run on the reported history
    roll: List[str] = []
    for s in rb.segments:
        for spec in tpl.segment(s.kind).kpis:
            if spec.project is None or spec.history_lint is None:
                continue
            h = s.history.get(spec.key, {})
            for y in sorted(h):
                cur = {**_hist_vals(rb.company, y), **_hist_vals(s, y)}
                last = {**_hist_vals(rb.company, y - 1), **_hist_vals(s, y - 1)}
                try:
                    implied = spec.project(cur, last)
                except (KeyError, ZeroDivisionError):
                    continue
                if h[y] and abs(implied / h[y] - 1) > spec.history_lint:
                    roll.append(f"{s.name} {fy(y)} roll-forward {implied:,.0f} vs reported {h[y]:,.0f}")
    if roll:
        out.append(f"Revenue build history: the reported order book differs from opening + order inflow - revenue "
                   f"by more than {ORDER_BOOK_LINT:.0%} ({'; '.join(roll)}). Cancellations, revaluation or a "
                   "different perimeter explain a gap; the build rolls the last reported order book forward.")
    return out


def link_sotp(rb: RevenueBuild, analyst) -> None:
    """Sets ``analyst.sotp_linked`` when the SOTP segments name build segments; each build segment once."""
    entries = analyst.sotp or []
    if not any(e.get("build_segment") for e in entries):
        return
    errs: List[str] = []
    if not (rb.provided and rb.has_ebitda):
        errs.append("sotp.segments[].build_segment needs the multi-segment revenue build (segment EBITDA).")
    else:
        names = [s.name for s in rb.segments]
        used = [e["build_segment"] for e in entries]
        for u in used:
            if u not in names:
                errs.append(f"sotp: build_segment '{u}' is not a revenue_build segment ({', '.join(names)}).")
        for nm in names:
            if used.count(nm) != 1:
                errs.append(f"sotp: revenue_build segment '{nm}' must be valued exactly once (found {used.count(nm)}).")
    if errs:
        raise InputValidationError("analyst_inputs.json failed validation:\n  - " + "\n  - ".join(errs))
    analyst.sotp_linked = True


def apply_build(drivers, rb: RevenueBuild) -> None:
    """The build's base-case growth replaces the revenue-growth path in every forecast year."""
    from .drivers import Override

    drivers.revenue_build = rb
    if not rb.provided:
        return
    src = f"Revenue build ({rb.tpl.label.lower()} template, Revenue Build sheet)"
    if rb.scenario_growth:  # the bull / bear cases come from the build itself (price deck moved), not the offset
        drivers.overrides["sales_growth"] = {
            t: Override(g, src, kind="build", scenario={k: v[t] for k, v in rb.scenario_growth.items()})
            for t, g in enumerate(rb.growth)}
        drivers.notes.append(f"Revenue growth from the revenue build ({rb.tpl.label.lower()} template: "
                             f"{rb.tpl.formula_text}); bull / bear move the price deck by +/-{rb.stress:.0%} in "
                             "every forecast year instead of adding the growth offset.")
    else:
        drivers.overrides["sales_growth"] = {t: Override(g, src, kind="build") for t, g in enumerate(rb.growth)}
        drivers.notes.append(f"Revenue growth from the revenue build ({rb.tpl.label.lower()} template: "
                             f"{rb.tpl.formula_text}); bull / bear offsets apply on top.")
    # checks against the model (cement: EBITDA per tonne vs the EBITDA margin); an analyst margin override counts
    company_checks(rb, [drivers.value("ebitda_margin", "base", t) for t in range(len(rb.labels))])
    if rb.has_ebitda:
        drivers.overrides["ebitda_margin"] = {t: Override(m, src, kind="build") for t, m in enumerate(rb.margin)}
        drivers.notes.append("EBITDA margin from the segment build (segment EBITDA + eliminations); bull / bear "
                             "offsets apply on top.")
