"""``<SYMBOL>_analyst_inputs.draft.json``: analyst inputs pre-filled from exchange filings, for the host agent.

When results filings are in the company's filing store (``filings.py``) and they carry a segment table, the
engine writes a draft revenue build: the segments, their reported revenue by fiscal year with the filing as the
source, and every other KPI of the sector template left empty. The host agent completes it (KPI history,
forecasts, sources), removes the ``draft`` and ``_draft`` keys and saves it as ``<SYMBOL>_analyst_inputs.json``.

A draft never changes the model:

* the engine reads only ``<SYMBOL>_analyst_inputs.json`` and refuses a path ending in ``.draft.json``;
* ``analyst_inputs.validate_analyst_inputs`` rejects any object that still carries ``draft`` or ``_draft``.

Figures are copied, never adjusted. Reported segment revenue is gross of inter-segment sales (and, for some
filers, of taxes collected), so it may not add up to reported revenue; the draft states the gap per year and says
whether the base year is inside the tolerance the build requires (``revenue_build.BASE_YEAR_TOLERANCE``).
"""
from __future__ import annotations

import copy
from datetime import date
from typing import List, Optional

from .filings import SegmentHistory, latest_pledge
from .revenue_build import BASE_YEAR_TOLERANCE, MIN_HISTORY, OTHER, REGISTRY, UNIT_TEXT

DRAFT_SUFFIX = "_analyst_inputs.draft.json"
DRAFT_KEYS = ("draft", "_draft")  # either one marks an object as a draft


def draft_filename(symbol: str) -> str:
    return f"{symbol.upper()}{DRAFT_SUFFIX}"


def is_draft_path(path) -> bool:
    return str(path).lower().endswith(".draft.json")


def is_draft(data) -> bool:
    return isinstance(data, dict) and any(k in data for k in DRAFT_KEYS)


def _fy(year: int) -> str:
    return f"FY{year % 100:02d}"


def _source(hist: SegmentHistory, years: List[int], consolidated: bool) -> dict:
    latest = hist.sources[years[-1]]
    span = _fy(years[0]) if len(years) == 1 else f"{_fy(years[0])}-{_fy(years[-1])}"
    src = {"type": "exchange_filing",
           "title": f"Financial results filed with the exchange (XBRL segment table), {span}, "
                    f"{'consolidated' if consolidated else 'standalone'}",
           "date": latest.approved_on or hist.years[years[-1]].end,
           "filings": {_fy(y): hist.sources[y].reference for y in years}}
    if latest.url:
        src["url"] = latest.url
    else:
        src["document"] = latest.file
    return src


def reconciliation(fin, hist: SegmentHistory) -> List[dict]:
    """Per reported year with segment figures: the segment total against Screener's revenue."""
    sales = dict(zip(fin.years, fin.lines["sales"]))
    rows = []
    for y in sorted(hist.years):
        if y not in sales:
            continue
        p = hist.years[y]
        vals = [s.revenue_cr for s in p.segments]
        total = round(sum(vals), 2) if vals and all(v is not None for v in vals) else None
        reported = float(sales[y])
        gap = (reported - total) / reported if total is not None and reported else None
        rows.append({"fiscal_year": _fy(y), "segment_total_cr": total,
                     "inter_segment_revenue_cr": p.inter_segment_revenue_cr,
                     "segment_revenue_net_cr": p.segment_revenue_net_cr,
                     "filing_revenue_from_operations_cr": p.revenue_from_operations_cr,
                     "reported_revenue_cr": reported,
                     "gap_to_reported": round(gap, 6) if gap is not None else None,
                     "within_tolerance": gap is not None and abs(gap) <= BASE_YEAR_TOLERANCE})
    return rows


def build_draft(fin, hist: Optional[SegmentHistory], detected_template: str, forecast_labels: List[str],
                today: Optional[str] = None, pledge_filings: Optional[list] = None,
                pledge_draft: Optional[dict] = None) -> Optional[dict]:
    """The draft analyst inputs, or None when neither sourced segment history nor shareholding pledge could be pre-filled.

    ``detected_template`` is the template the model detected for the company; a company on the generic template
    is offered the multi-segment template (segment revenue growth and EBITDA margin), the only one that needs no
    sector KPIs. ``pledge_filings`` / ``pledge_draft`` pre-fills ``promoter_pledge`` from shareholding-pattern XBRL."""
    years = [y for y in fin.years if hist and hist.years and y in hist.years]
    has_segments = bool(hist and hist.years and years)
    pledge = copy.deepcopy(pledge_draft) if pledge_draft is not None else (
        latest_pledge(pledge_filings) if pledge_filings else None)
    if not has_segments and pledge is None:
        return None
    base = fin.years[-1]
    if not has_segments:
        todo = [
            f"Check promoter_pledge ({pledge['pledged_share']:.1%} of promoter holding as of {pledge['as_of']}, "
            "from the shareholding-pattern XBRL filing).",
            f"Optional: add revenue_build ({REGISTRY[detected_template].label} template) or driver_overrides "
            "with primary sources.",
            f"When complete: delete \"draft\" and \"_draft\", set prepared_by and as_of, save as "
            f"{fin.symbol}_analyst_inputs.json and run --render. The engine does not read this draft.",
        ]
        return {
            "symbol": fin.symbol,
            "draft": True,
            "prepared_by": "equity-research-agent (pre-filled from exchange filings; not confirmed)",
            "as_of": today or date.today().isoformat(),
            "_draft": {
                "status": "DRAFT. Not read by the engine and rejected by validation until the draft markers are "
                          "removed. Promoter pledge is copied from the shareholding-pattern filing named in its source.",
                "template": detected_template,
                "base_year": _fy(base),
                "history_years": [],
                "history_complete": False,
                "base_year_reconciles": None,
                "reconciliation": [],
                "promoter_pledge_prefilled": True,
                "todo": todo,
            },
            "promoter_pledge": pledge,
        }
    tpl_key = detected_template if REGISTRY[detected_template].builds else "multi_segment"
    tpl = REGISTRY[tpl_key]
    latest = hist.years[years[-1]]
    src = _source(hist, years, bool(fin.consolidated))
    fc_years = [lab.rstrip("E") for lab in forecast_labels]

    def empty(spec) -> dict:
        e = {"history": {}, "source": None,
             "todo": f"{spec.label}: {UNIT_TEXT[spec.unit]}; at least {MIN_HISTORY} reported years including "
                     f"{_fy(base)}" + ("; a value for every forecast year" if spec.forecast else
                                      "; history only (the build forecasts it)") + "; add the source."}
        if spec.forecast:
            e["forecast"] = {y: None for y in fc_years}
        return e

    segments, incomplete = [], []
    for s in latest.segments:
        history = {_fy(y): hist.value(s.name, y) for y in years if hist.value(s.name, y) is not None}
        if len(history) < len(years):
            incomplete.append(s.name)
        kpis = {"revenue_cr": {"history": history, "source": src}}
        for spec in tpl.kpis:
            if spec.key != "revenue_cr":
                kpis[spec.key] = empty(spec)
        reported = {"note": "Reported in the same filings; not read by the build. Segment result = profit before "
                            "tax and finance costs (not EBITDA).",
                    "result_cr": {_fy(y): hist.value(s.name, y, "result_cr") for y in years
                                  if hist.value(s.name, y, "result_cr") is not None},
                    "assets_cr": {_fy(y): hist.value(s.name, y, "assets_cr") for y in years
                                  if hist.value(s.name, y, "assets_cr") is not None}}
        segments.append({"name": s.name, "kpis": kpis, "_reported": reported})

    rec = reconciliation(fin, hist)
    base_row = next((r for r in rec if r["fiscal_year"] == _fy(base)), None)
    missing_years = [_fy(y) for y in fin.years[-MIN_HISTORY:] if y not in hist.years]
    todo = []
    if missing_years:
        todo.append(f"Segment history is missing for {', '.join(missing_years)} (no annual results filing supplied "
                    f"for those years): add the filings with --fetch-filing or fill revenue_cr from the annual "
                    f"report. The build needs {MIN_HISTORY} reported years including {_fy(base)}.")
    if incomplete:
        todo.append(f"Segments not reported in every year (renamed or regrouped): {', '.join(incomplete)}. Restate "
                    "the earlier years from the annual report or merge the segments.")
    if base_row is None:
        todo.append(f"No segment figures for the base year {_fy(base)}; the build needs them.")
    elif not base_row["within_tolerance"]:
        todo.append(f"Segments add up to {base_row['segment_total_cr']:,.0f} Cr in {_fy(base)} against reported "
                    f"revenue {base_row['reported_revenue_cr']:,.0f} Cr (gap {base_row['gap_to_reported']:+.1%}; "
                    f"limit {BASE_YEAR_TOLERANCE:.0%}). Reported segment revenue is gross of inter-segment sales"
                    + (f" ({base_row['inter_segment_revenue_cr']:,.0f} Cr)"
                       if base_row["inter_segment_revenue_cr"] else "")
                    + " and may include taxes collected. Replace revenue_cr with net external segment revenue "
                      "from the annual report (with its source), or the render will reject the build.")
    todo.append(f"Fill the empty KPIs of the {tpl.label} template for every segment"
                + (" and company_kpis" if tpl.company_kpis else "") + ": history, a forecast for "
                + f"{fc_years[0]}-{fc_years[-1]} where asked, and a source each. A segment the template does not "
                  "describe may take \"kind\": \"other\" (revenue_cr and sourced revenue_growth only)."
                if tpl.allows_other else
                f"Fill the empty KPIs of the {tpl.label} template for every segment: history, a forecast "
                f"for {fc_years[0]}-{fc_years[-1]} and a source each.")
    if tpl_key != detected_template:
        todo.append(f"The model detected the {REGISTRY[detected_template].label.lower()} template (no segment "
                    "KPIs); this draft uses the multi-segment template (segment revenue growth and EBITDA "
                    "margin). Keep \"template\": \"multi_segment\" or delete revenue_build.")
    if pledge is not None:
        todo.append(f"Check promoter_pledge ({pledge['pledged_share']:.1%} of promoter holding as of "
                    f"{pledge['as_of']}, from the shareholding-pattern XBRL filing).")
    todo.append(f"When complete: delete \"draft\" and \"_draft\", set prepared_by and as_of, save as "
                f"{fin.symbol}_analyst_inputs.json and run --render. The engine does not read this draft.")

    draft = {
        "symbol": fin.symbol,
        "draft": True,
        "prepared_by": "equity-research-agent (pre-filled from exchange filings; not confirmed)",
        "as_of": today or date.today().isoformat(),
        "_draft": {
            "status": "DRAFT. Not read by the engine and rejected by validation until the draft markers are "
                      "removed. History is copied from the filings named in each source; forecasts are empty.",
            "template": tpl_key,
            "base_year": _fy(base),
            "history_years": [_fy(y) for y in years],
            "history_complete": not missing_years and not incomplete and base_row is not None,
            "base_year_reconciles": bool(base_row and base_row["within_tolerance"]),
            "reconciliation": rec,
            "todo": todo,
        },
        "revenue_build": {
            "template": tpl_key,
            "rationale": "Segments as reported in the results filings (Ind AS 108 segment table).",
            "segments": segments,
        },
    }
    if pledge is not None:
        draft["promoter_pledge"] = pledge
        draft["_draft"]["promoter_pledge_prefilled"] = True
    if tpl.company_kpis:
        draft["revenue_build"]["company_kpis"] = {spec.key: empty(spec) for spec in tpl.company_kpis}
    if tpl.allows_other:
        draft["_draft"]["other_segment_kpis"] = [k.key for k in OTHER.kpis]
    return draft
