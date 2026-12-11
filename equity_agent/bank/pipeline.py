"""End-to-end run for a lender: Screener (both views) -> classification -> financials -> drivers -> forecast ->
valuation -> flags -> Excel model, PDF report, summary.json and research_pack.json.

Run 1 (draft) and run 2 (``--render`` with the host agent's narrative and optional analyst inputs) work as for an
industrial company: ``pipeline.analyse`` hands a bank or an NBFC to ``analyse_lender`` and
``pipeline.write_outputs`` hands the ``LenderResult`` to ``write_lender_outputs``. The Excel workbook is written by
``excel.bank_workbook``, the PDF by ``report.bank_builder``. A final render appends its estimates to
``<output>/history/<SYMBOL>.jsonl``.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from ..annual_cover import get_annual_cover
from ..brand import Palette, get_brand
from ..checks import Flag, company_flags, high_flags, model_flags
from ..config import with_defaults
from ..documents import research_pack_block
from ..errors import DataValidationError, InputValidationError
from ..market_data import MarketData, MarketSnapshot, apply_snapshot, build_snapshot, fetch_market_data
from ..screener_client import ScreenerClient
from ..technicals import Technicals, compute_technicals
from .build import (INFO_KPIS, MODEL_KPIS, BankBuild, GroupDetection, GroupSOTP, LenderInputs, apply_bank_build,
                    detect_group, load_lender_inputs, make_build, make_group, parse_lender_inputs, resolve_listed_values,
                    validate_bank_group)
from .checks import gross_npa_series, leverage_bound, run_bank_checks
from .data import KIND_LABELS, Classification, LenderRaw, fetch_lender
from .drivers import BankDrivers, build_bank_drivers, history_ratios
from .financials import BankFinancials, build_bank_financials
from .forecast import BankForecast, run_bank_forecast
from .peers import LenderPeerSet, get_lender_peers
from .valuation import LEG_LABELS, BankValuation, compute_bank_valuation, not_meaningful_lender_message


@dataclass
class LenderResult:
    """What a lender run produces; the Excel workbook and the PDF report are written from this object."""
    fin: BankFinancials  # the view that is modelled (standalone when a sum of the parts is supplied)
    classification: Classification
    drivers: BankDrivers
    forecast: BankForecast
    valuation: BankValuation
    market: MarketData
    cfg: dict
    detection: GroupDetection
    palette: Optional[Palette] = None
    peers: Optional[LenderPeerSet] = None
    technicals: Optional[Technicals] = None
    snapshot: Optional[MarketSnapshot] = None
    flags: List[Flag] = field(default_factory=list)
    analyst: Optional[LenderInputs] = None
    build: Optional[BankBuild] = None
    group: Optional[GroupSOTP] = None
    scenario_forecasts: dict = field(default_factory=dict)  # "base" / "bull" / "bear" -> BankForecast
    narrative: object = None
    warnings: List[str] = field(default_factory=list)
    documents: List[dict] = field(default_factory=list)
    ar_cover: object = None  # annual_cover.AnnualCover or None: first-page artwork
    xlsx_path: Optional[str] = None
    pdf_path: Optional[str] = None
    summary_path: Optional[str] = None
    pack_path: Optional[str] = None
    guidance_scoring: Optional[dict] = None  # lender_guidance_scoring: recorded guidance vs reported figures
    monte_carlo: object = None  # bank.monte_carlo.LenderMonteCarloResult (stored snapshot; changes no number) or None
    consensus: Optional[dict] = None  # bank.consensus.compare_lender_consensus (comparison only) or None
    is_lender: bool = True
    # the PDF report (as on pipeline.RunResult)
    report_exhibits: List[str] = field(default_factory=list)
    report_layout: List[dict] = field(default_factory=list)
    report_exhibit_keys: dict = field(default_factory=dict)
    report_sections: List[dict] = field(default_factory=list)
    # estimate history (final renders only; as on pipeline.RunResult)
    history: List[dict] = field(default_factory=list)
    history_record: Optional[dict] = None
    history_previous: Optional[dict] = None
    estimate_changes: List[dict] = field(default_factory=list)
    history_path: Optional[str] = None

    @property
    def kind(self) -> str:
        return self.fin.kind

    @property
    def is_final(self) -> bool:
        return self.narrative is not None


def analyse_lender(symbol: str, cache_dir: str | Path = "cache", offline: bool = False, refresh: bool = False,
                   cfg: Optional[dict] = None, client: Optional[ScreenerClient] = None,
                   analyst_inputs_path: Optional[str | Path] = None, frozen_cache: bool = False,
                   monte_carlo: bool = False) -> LenderResult:
    """Analyse a bank or an NBFC. Insurers and financial holding / investment companies raise ``BankNotSupported``
    (exit 3) before anything is modelled; missing or inconsistent data raises ``DataValidationError`` (exit 4);
    analyst inputs that fail validation or reconciliation raise ``InputValidationError`` (exit 6)."""
    cfg = with_defaults(cfg)
    ttl = None if frozen_cache else 24 * 3600
    client = client or ScreenerClient(cache_dir=cache_dir, offline=offline, refresh=refresh, ttl_seconds=ttl)
    lr: LenderRaw = fetch_lender(client, symbol)
    sym = lr.primary.symbol
    detection = detect_group(lr, cfg)
    n_years = int(cfg.get("forecast_years", 5))

    raw_ai = None
    ai_path_str = ""
    if analyst_inputs_path:
        p_ai = Path(analyst_inputs_path)
        if p_ai.exists():
            if p_ai.name.lower().endswith(".draft.json"):
                raise InputValidationError(f"{p_ai.name} is a draft and is never read as analyst inputs.")
            try:
                raw_ai = json.loads(p_ai.read_text(encoding="utf-8"))
            except ValueError as exc:
                raise InputValidationError(f"{p_ai.name} is not valid JSON: {exc}") from exc
            if not isinstance(raw_ai, dict):
                raise InputValidationError("analyst_inputs must be a JSON object.")
            ai_path_str = str(p_ai)

    raw, npa_from = lr.primary, lr.other
    wants_group = bool(raw_ai is not None and raw_ai.get("bank_group") is not None)
    if wants_group:
        grp_errs = validate_bank_group(raw_ai["bank_group"])
        if grp_errs:
            raise InputValidationError("analyst_inputs.json failed validation:\n  - " + "\n  - ".join(grp_errs))
        # listed subsidiaries given by NSE symbol: their market cap from Screener (cache, or live when online)
        raw_ai = {**raw_ai, "bank_group": resolve_listed_values(raw_ai["bank_group"], client)}
        alone = lr.view(False)
        if alone is None:
            raise InputValidationError(f"analyst_inputs.json bank_group: Screener has no standalone figures for "
                                       f"{sym}, and a sum of the parts values the bank on standalone figures.")
        raw, npa_from = alone, lr.view(True)

    try:
        fin = build_bank_financials(raw, lr.kind, npa_from)
    except DataValidationError as exc:
        if wants_group:
            raise DataValidationError(f"{exc} (the standalone page is needed for the sum of the parts in "
                                      "bank_group; it cannot be used)") from exc
        raise

    analyst = None
    group = None
    if raw_ai is not None:
        hist_labels = [f"FY{y % 100:02d}" for y in fin.years]
        fc_plain = [f"FY{(fin.years[-1] + i) % 100:02d}" for i in range(1, n_years + 1)]
        analyst = parse_lender_inputs(raw_ai, sym, hist_labels, fc_plain,
                                      int(cfg["bank"]["build"]["min_history_years"]), ai_path_str)
        if analyst.bank_group:
            group = make_group(analyst.bank_group)
    drivers = build_bank_drivers(fin, cfg, terminal_growth=analyst.terminal_growth if analyst else None)
    labels = [f"FY{(fin.years[-1] + i) % 100:02d}E" for i in range(1, n_years + 1)]
    build = None
    if analyst is not None and analyst.bank_build:
        build = make_build(fin, analyst.bank_build, labels, cfg)
        apply_bank_build(drivers, build, cfg)
    forecast = run_bank_forecast(fin, drivers, "base", n_years)
    md = fetch_market_data(fin.symbol, cfg, cache_dir=client.cache_dir, offline=offline, refresh=refresh,
                           ttl_seconds=ttl)
    snap = build_snapshot(fin, md)
    apply_snapshot(fin, snap)  # one price everywhere
    peers = get_lender_peers(client, raw, cfg)
    peer_warn = [] if peers is not None else ["No peer price-to-book snapshot available; the peer cross-check is "
                                              "left out."]
    val = compute_bank_valuation(fin, drivers, forecast, md, cfg, peers=peers, group=group,
                                 terminal_growth=analyst.terminal_growth if analyst else None)
    no_value = not_meaningful_lender_message(fin, val)
    if no_value:
        raise DataValidationError(no_value)
    tech = (compute_technicals(snap.dates, snap.closes, md.index_close, price=snap.price, price_date=snap.price_date,
                               high_52=snap.high_52, low_52=snap.low_52) if snap.closes else None)
    from . import consensus as bank_cons, monte_carlo as bank_mc

    cons = bank_cons.compare_lender_consensus(
        fin, forecast, val, md, analyst.consensus if analyst else None, cfg=cfg
    )
    flags = run_bank_checks(fin, drivers, forecast, val, md, cfg, peers=peers, snapshot=snap, analyst=analyst,
                            detection=detection, consensus=cons)
    mc = bank_mc.for_run(fin, drivers, val, md=md, cfg=cfg, group=group,
                         terminal_growth=analyst.terminal_growth if analyst else None,
                         monte_carlo=monte_carlo)
    palette = get_brand(fin.symbol, fin.logo_url, fin.website, client)
    ar_cover = get_annual_cover(fin.symbol, list(getattr(raw, "documents", []) or []), client)
    scen = {s: (forecast if s == "base" else run_bank_forecast(fin, drivers, s, n_years))
            for s in ("base", "bull", "bear")}
    warnings = (list(lr.warnings) + list(fin.warnings) + list(drivers.notes) + list(md.warnings)
                + list(snap.warnings) + list(val.warnings) + peer_warn + (list(peers.warnings) if peers else []))
    if detection.note:
        warnings.append(f"Bank-group detection: {detection.note}")
    return LenderResult(fin=fin, classification=lr.classification, drivers=drivers, forecast=forecast, valuation=val,
                        market=md, cfg=cfg, detection=detection, palette=palette, peers=peers, technicals=tech,
                        snapshot=snap, flags=flags, analyst=analyst, build=build, group=group,
                        scenario_forecasts=scen, warnings=warnings,
                        documents=list(getattr(raw, "documents", []) or []), ar_cover=ar_cover, monte_carlo=mc,
                        consensus=cons)


# --------------------------------------------------------------------------- #
# outputs
# --------------------------------------------------------------------------- #
def _r(x, d=4):
    """Rounded, without a negative zero."""
    return round(x, d) + 0.0 if isinstance(x, (int, float)) and not isinstance(x, bool) else x


def _round(x, d=4):
    if isinstance(x, float):
        return round(x, d) + 0.0
    if isinstance(x, (list, tuple)):
        return [_round(v, d) for v in x]
    if isinstance(x, dict):
        return {k: _round(v, d) for k, v in x.items()}
    return x


def _band(b) -> Optional[dict]:
    if b is None:
        return None
    return {"history": b.history, "excluded_years": b.excluded, "median": b.median, "mean": b.mean, "sd": b.sd,
            "current": b.current, "base": b.base, "bear": b.bear, "bull": b.bull, "reversion": b.reversion}


def asset_quality(fin: BankFinancials) -> dict:
    labels, gross = gross_npa_series(fin)
    net = fin.quarters.get("net_npa") or []
    pos = {lab: i for i, lab in enumerate(fin.quarter_labels)}
    return {"source_view": fin.npa_view or None, "quarters": labels, "gross_npa_pct": gross,
            "net_npa_pct": [net[pos[lab]] if pos[lab] < len(net) else None for lab in labels]}


def lender_block(res: LenderResult) -> dict:
    """The lender-specific part of the summary and the research pack."""
    f, v, d, fc = res.fin, res.valuation, res.drivers, res.forecast
    L = f.lines
    hist = history_ratios(f)
    eq, ta = L["total_equity"], L["total_assets"]
    roe = [None] + [L["profit_attributable"][k] / ((eq[k] + eq[k - 1]) / 2) for k in range(1, f.n)]
    roa = [None] + [L["net_profit"][k] / ((ta[k] + ta[k - 1]) / 2) for k in range(1, f.n)]
    bound = leverage_bound(f, res.cfg)
    return {
        "kind": f.kind, "kind_label": KIND_LABELS[f.kind], "classification": res.classification.to_dict(),
        "view_modelled": f.view, "deposits_row_reported": f.deposits_reported,
        "forecast_basis": "bank build (sourced)" if res.build is not None else "automatic core",
        "core_forecast_note": (None if res.build is not None else
                               "Automatic core forecast: operating costs and provisions are one combined expense "
                               "ratio, which understates a credit shock. A sourced bank build replaces it."),
        "history_ratios": {"years": f.year_labels, **hist, "roe": roe, "roa": roa,
                           "leverage": [a / e if e > 0 else None for a, e in zip(ta, eq)]},
        "anchors": d.bank_anchors.to_dict() if d.bank_anchors else None,
        "fy1_anchor": {k: a.to_dict() for k, a in d.flows.items()},
        "leverage_bound": bound,
        "forecast_ratios": {"years": fc.year_labels, "roe": fc.lines["roe"], "roa": fc.lines["roa"],
                            "leverage": fc.lines["leverage"]},
        "asset_quality": asset_quality(f),
        "bank_build": res.build.to_dict() if res.build is not None else {"provided": False},
        "group": {"detection": res.detection.to_dict(),
                  "sum_of_the_parts": v.group,
                  "valued_on": ("standalone + subsidiaries (sum of the parts)" if res.group is not None
                                else f"{f.view} figures")},
    }


LENDER_ESTIMATES = (("net_interest_income", "nii"), ("profit_attributable", "profit_attributable"), ("eps", "eps"),
                    ("bvps", "bvps"))
LENDER_GUIDANCE_METRICS = ("net_profit", "tax_rate")  # the scoreable guidance metrics a lender reports


def lender_estimates(res: LenderResult) -> dict:
    """FY1 / FY2 net interest income, attributable profit, EPS and book value per share, keyed by forecast-year
    label (the lender counterpart of ``history.estimates``: a lender has no revenue or EBITDA)."""
    F = res.forecast
    return {lab: {key: round(float(F.lines[line][i]), 2) for key, line in LENDER_ESTIMATES}
            for i, lab in enumerate(F.year_labels[:2])}


def lender_guidance_scoring(res: LenderResult, output_dir=None) -> dict:
    """Recorded guidance scored against reported figures, as ``guidance_score.for_run``. For a lender only net
    profit and the tax rate are scored (annual figures; net profit also by quarter): Screener's lender layout has
    no revenue, EBITDA or capex, so guidance on those is kept and marked not scored."""
    import copy

    from .. import history
    from ..guidance_score import merge_entries, score_guidance

    recorded: List[dict] = []
    if output_dir is not None and history.enabled():
        recorded = history.guidance_log(history.load(history.history_path(output_dir, res.fin.symbol)))
    current = res.analyst.guidance_record() if res.analyst is not None else []
    entries = [dict(g) if g.get("metric") in LENDER_GUIDANCE_METRICS else dict(g, scoreable=False)
               for g in merge_entries(recorded, current)]
    fin = copy.copy(res.fin)  # the quarterly lookup finds the reported quarters through a "sales" row
    fin.quarters = dict(res.fin.quarters, sales=res.fin.quarters.get("interest_earned") or [])
    out = score_guidance(entries, fin, (res.cfg or {}).get("guidance_scoring"))
    for e in out["entries"]:
        if e["status"] == "not_scored" and e.get("metric") not in LENDER_GUIDANCE_METRICS:
            e["reason"] = ("Not a figure Screener reports for a lender (no revenue, EBITDA or capex in the lender "
                           "layout); for a lender only net profit and the tax rate are scored.")
    out["note"] += " Lenders: only net profit and the tax rate are scored."
    return out


def bank_cons_summary(res: LenderResult) -> Optional[dict]:
    from .consensus import to_summary

    return to_summary(getattr(res, "consensus", None))


def lender_summary_dict(res: LenderResult) -> dict:
    """Same top-level keys as ``pipeline.summary_dict`` where they apply, plus ``company_type`` and ``lender``."""
    from .. import history as history_mod

    f, v = res.fin, res.valuation
    L = f.lines
    t = res.technicals
    shp = {k: vals[-1] for k, vals in f.shareholding.items() if vals}
    mc_dict = res.monte_carlo.to_dict() if getattr(res, "monte_carlo", None) is not None else None
    cons_dict = bank_cons_summary(res)
    return {
        "status": "ok",
        "company_type": "lender",
        "report_stage": "final" if res.is_final else "draft",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "symbol": f.symbol, "name": f.name, "sector": f.sector, "industry": f.industry,
        "data_source": f.source_url, "data_fetched_at": f.fetched_at, "consolidated": f.consolidated,
        "fiscal_years_reported": [f.years[0], f.years[-1]],
        "forecast_years": res.forecast.years,
        "price": f.price,
        "price_date": res.snapshot.price_date if res.snapshot else None,
        "price_source": res.snapshot.price_source if res.snapshot else None,
        "high_52w": res.snapshot.high_52 if res.snapshot else None,
        "low_52w": res.snapshot.low_52 if res.snapshot else None,
        "market_cap_cr": f.market_cap,
        "latest_year": {"fiscal_year": f.years[-1], "interest_earned_cr": L["interest_earned"][-1],
                        "net_interest_income_cr": L["nii"][-1], "net_profit_cr": L["net_profit"][-1],
                        "profit_attributable_cr": L["profit_attributable"][-1], "net_worth_cr": L["total_equity"][-1],
                        "total_assets_cr": L["total_assets"][-1]},
        "valuation": {
            "valuation_date": v.valuation_date,
            "fy1_share_after_valuation_date": round(v.ntm_weight, 6),
            "cost_of_equity": round(v.ke, 6),
            "beta": round(v.beta, 4), "beta_raw": _r(v.beta_raw),
            "terminal_growth": v.terminal_growth,
            "residual_income_value": round(v.ri_value, 2),
            "residual_income_value_12m": round(v.ri_value_12m, 2),
            "residual_income_tv_share": _r(v.ri.tv_share),
            "residual_income_book_share": _r(v.ri.book_share),
            "book_value_per_share": _r(v.bvps_current, 2), "book_value_date": v.book_date,
            "book_value_per_share_12m": _r(v.bvps_12m, 2),
            "pb_value": _r(v.pb_value, 2), "current_pb": _r(v.pb_current, 3), "target_pb": _r(v.pb_base, 3),
            "median_pb": _r(v.pb_band.median if v.pb_band else None, 3),
            "pb_bear_bull": [_r(v.pb_band.bear, 3), _r(v.pb_band.bull, 3)] if v.pb_band else None,
            "pb_peer_check": _round(v.peer_check),
            "pe_value": _r(v.pe_value, 2), "current_pe": _r(v.pe_current, 2), "target_pe": _r(v.pe_base, 2),
            "median_pe": _r(v.pe_band.median if v.pe_band else None, 2),
            "pe_bear_bull": [_r(v.pe_band.bear, 2), _r(v.pe_band.bull, 2)] if v.pe_band else None,
            "ntm_eps": _r(v.ntm_eps, 2),
            "core_value": round(v.core_value, 2),
            "subsidiaries_value": round(v.subsidiaries_value, 2),
            "target_method": v.target_method,
            "weights": {k: round(w, 4) for k, w in v.weights.items()},
            "weights_config": dict(v.weights_config),
            "excluded_methods": dict(v.excluded_methods),
            "target_price": round(v.target_price, 2),
            "upside": round(v.upside, 4),
            "dividend_yield": round(v.dividend_yield, 4),
            "expected_total_return": round(v.expected_total_return, 4),
            "rating": v.rating, "verdict": v.rating,
            "scenarios": {s: {"target": round(sv.target, 2),
                              "expected_total_return": round(sv.expected_total_return, 4),
                              "probability": sv.probability, "cost_of_equity": round(sv.ke, 4),
                              "terminal_growth": round(sv.terminal_growth, 4),
                              "residual_income_value_12m": round(sv.ri_value_12m, 2), "pb_value": _r(sv.pb_value, 2),
                              "pe_value": _r(sv.pe_value, 2)} for s, sv in v.scenarios.items()},
            "probability_weighted_value": _r(v.prob_weighted_value, 2),
            "monte_carlo": mc_dict,
            "consensus": cons_dict,
        },
        "monte_carlo": mc_dict,
        "consensus": cons_dict,
        "lender": _round(lender_block(res)),
        "flags": [fl.to_dict() for fl in res.flags],
        "flags_by_category": {"model": [fl.code for fl in model_flags(res.flags)],
                              "company": [fl.code for fl in company_flags(res.flags)]},
        "high_flags_unanswered": [fl.code for fl in high_flags(res.flags)
                                  if not (res.narrative and fl.code in getattr(res.narrative, "flag_responses", {}))],
        "narrative_lint": list(res.narrative.lint) if res.narrative is not None else None,
        "narrative_review": getattr(res.narrative, "review", None) if res.narrative is not None else None,
        "reviewed_by_human": bool(res.narrative is not None and getattr(res.narrative, "review", None)),
        "risk_impacts": ([(imp.to_dict() if imp is not None else None)
                          for imp in getattr(res.narrative, "risk_impacts", [])] if res.narrative is not None
                         else None),
        "shareholding_latest": {"quarter": f.shareholding_labels[-1] if f.shareholding_labels else None, **shp},
        "price_performance": ({"absolute": {k: _r(x) for k, x in t.returns.items()},
                               "relative_to_nifty": {k: _r(x) for k, x in t.relative.items()}} if t else None),
        "technicals": ({"sma50": _r(t.sma50, 2), "sma200": _r(t.sma200, 2), "rsi14": _r(t.rsi14, 1),
                        "supports": [round(x, 2) for x in t.supports],
                        "resistances": [round(x, 2) for x in t.resistances], "trend": t.trend} if t else None),
        "peers": ([p.symbol for p in res.peers.peers] if res.peers else []),
        "analyst_inputs": res.analyst.path if res.analyst else None,
        "guidance": res.analyst.guidance_record() if res.analyst else [],
        "promoter_pledge": res.analyst.promoter_pledge if res.analyst else None,
        "guidance_scoring": res.guidance_scoring,
        "latest_quarter": history_mod.latest_quarter(f),
        "estimates": lender_estimates(res),
        "brand_colour": "#" + res.palette.primary if res.palette else None,
        "change_in_estimates": ({"previous_date": res.history_previous["date"],
                                 "rows": [{k: (_r(x) if k == "change" else x) for k, x in row.items()}
                                          for row in res.estimate_changes]}
                                if res.history_previous else None),
        "files": {"excel": res.xlsx_path, "pdf": res.pdf_path, "research_pack": res.pack_path,
                  "history": res.history_path, "analyst_inputs_draft": None},
        "warnings": res.warnings,
    }


def _rs(x) -> str:
    return "n/a" if x is None else f"₹{x:,.0f}"


def _pct(x, d=1) -> str:
    return "n/a" if x is None else f"{x:.{d}%}"


def _signed(x) -> str:
    return "n/a" if x is None else f"{x:+.1%}"


def _x(x, d=2) -> str:
    return "n/a" if x is None else f"{x:.{d}f}x"


def _cr(x) -> str:
    return "n/a" if x is None else f"₹{x:,.0f} Cr"


def lender_tokens(res: LenderResult) -> dict:
    """Tokens the host agent can use in the narrative. Shared names mean the same as for industrial companies."""
    f, v, fc, d = res.fin, res.valuation, res.forecast, res.drivers
    L = f.lines
    eq, ta = L["total_equity"], L["total_assets"]
    labels, gnpa = gross_npa_series(f)
    t = res.technicals
    tok = {
        "company": f.name, "symbol": f.symbol, "lender_type": KIND_LABELS[f.kind].lower(),
        "price": _rs(f.price), "market_cap": _cr(f.market_cap), "target_price": _rs(v.target_price),
        "upside": _signed(v.upside), "rating": v.rating, "expected_total_return": _signed(v.expected_total_return),
        "dividend_yield": _pct(v.dividend_yield), "cost_of_equity": _pct(v.ke, 1), "beta": f"{v.beta:.2f}",
        "terminal_growth": _pct(v.terminal_growth),
        "residual_income_value": _rs(v.ri_value), "residual_income_value_12m": _rs(v.ri_value_12m),
        "pb_value": _rs(v.pb_value), "pe_value": _rs(v.pe_value), "subsidiaries_value": _rs(v.subsidiaries_value),
        "current_pb": _x(v.pb_current), "median_pb": _x(v.pb_band.median if v.pb_band else None),
        "target_pb": _x(v.pb_base), "current_pe": _x(v.pe_current, 1),
        "median_pe": _x(v.pe_band.median if v.pe_band else None, 1), "target_pe": _x(v.pe_base, 1),
        "trailing_pe": _x(f.pe, 1), "book_value_per_share": _rs(v.bvps_current),
        "prob_weighted_value": _rs(v.prob_weighted_value),
        "latest_fy": f"FY{f.years[-1] % 100:02d}", "interest_earned_latest": _cr(L["interest_earned"][-1]),
        "net_interest_income_latest": _cr(L["nii"][-1]), "net_profit_latest": _cr(L["net_profit"][-1]),
        "pat_latest": _cr(L["net_profit"][-1]), "attributable_profit_latest": _cr(L["profit_attributable"][-1]),
        "eps_latest": _rs(f.eps[-1]) if f.eps[-1] is not None else "n/a",
        "net_worth_latest": _cr(eq[-1]), "total_assets_latest": _cr(ta[-1]),
        "roe": _pct(L["profit_attributable"][-1] / ((eq[-1] + eq[-2]) / 2)),
        "roa": _pct(L["net_profit"][-1] / ((ta[-1] + ta[-2]) / 2), 2),
        "leverage": _x(ta[-1] / eq[-1], 1),
        "nii_to_assets_latest": _pct(L["nii"][-1] / ((ta[-1] + ta[-2]) / 2), 2),
        "expense_ratio_latest": _pct(L["operating_cost"][-1] / ((ta[-1] + ta[-2]) / 2), 2),
        "asset_growth_fy1": _pct(d.value("asset_growth", "base", 0)),
        "asset_growth_long_run": _pct(d.value("asset_growth")),
        "nii_to_assets_long_run": _pct(d.value("nii_ratio"), 2),
        "expense_ratio_long_run": _pct(d.value("expense_ratio"), 2),
        "roe_fy1": _pct(fc.lines["roe"][0]), "roe_final": _pct(fc.lines["roe"][-1]),
        "fy1": fc.year_labels[0], "fy2": fc.year_labels[1], "fy_last": fc.year_labels[-1],
        "net_profit_fy1": _cr(fc.lines["profit_attributable"][0]),
        "net_profit_fy2": _cr(fc.lines["profit_attributable"][1]),
        "eps_ntm": _rs(v.ntm_eps) if v.ntm_eps else "n/a",
        "gross_npa_latest": f"{gnpa[-1]:.2f}%" if gnpa else "n/a",
        "gross_npa_quarter": labels[-1] if labels else "n/a",
    }
    for s, sv in v.scenarios.items():
        tok[f"{s}_value"] = _rs(sv.target)
        tok[f"{s}_return"] = _signed(sv.expected_total_return)
    if t is not None:
        tok.update({"return_1m": _signed(t.returns.get("1M")), "return_3m": _signed(t.returns.get("3M")),
                    "return_12m": _signed(t.returns.get("12M")), "relative_12m": _signed(t.relative.get("12M")),
                    "rsi": f"{t.rsi14:.0f}" if t.rsi14 is not None else "n/a", "sma200": _rs(t.sma200)})
    snap = res.snapshot
    if snap is not None:
        tok.update({"price": _rs(snap.price), "price_date": snap.price_date_text, "high_52w": _rs(snap.high_52),
                    "low_52w": _rs(snap.low_52)})
    for k, lab in (("promoter_holding", "Promoters"), ("fii_holding", "FIIs"), ("dii_holding", "DIIs")):
        vals = f.shareholding.get(lab)
        if vals and vals[-1] is not None:
            tok[k] = f"{vals[-1]:.1f}%"
    return tok


def lender_history_record(res: LenderResult) -> dict:
    """What a final render of a lender publishes to the history file: the keys of ``history.record``, with
    ``company_type`` and lender estimates (FY1 / FY2 net interest income, attributable profit, EPS and book value
    per share; ``history.changes`` reads them through ``history.LENDER_ESTIMATES``)."""
    from .. import history as history_mod

    f, v = res.fin, res.valuation
    est = lender_estimates(res)
    nar = res.narrative
    return {"date": v.valuation_date, "generated_at": datetime.now().isoformat(timespec="seconds"),
            "symbol": f.symbol, "company_type": "lender", "price": round(float(f.price), 2),
            "price_date": res.snapshot.price_date if res.snapshot else None,
            "target": round(float(v.target_price), 2), "rating": v.rating, "upside": round(float(v.upside), 4),
            "latest_quarter": history_mod.latest_quarter(f),
            "estimates": est, "analyst_inputs": res.analyst is not None,
            "guidance": res.analyst.guidance_record() if res.analyst else [],
            "promoter_pledge": dict(res.analyst.promoter_pledge) if res.analyst and res.analyst.promoter_pledge
            else None,
            "flags": {"model": [fl.code for fl in model_flags(res.flags)],
                      "company": [fl.code for fl in company_flags(res.flags)]},
            "reviewed_by_human": bool(nar is not None and getattr(nar, "review", None))}


SOURCE_EXAMPLE = {"type": "investor_presentation", "title": "...", "url": "https://...", "date": "YYYY-MM-DD"}
LENDER_INPUTS_SCHEMA = {
    "symbol": "<SYMBOL>", "prepared_by": "<agent name>", "as_of": "YYYY-MM-DD",
    "bank_build": {
        "basis": "standalone or consolidated: must be 'lender.view_modelled'",
        "rationale": "...",
        "kpis": {
            "advances": {"history": {"FY24": 0, "FY25": 0, "FY26": 0},
                         "growth": {"FY27": 0.12, "FY28": 0.12, "FY29": 0.12, "FY30": 0.12, "FY31": 0.12},
                         "source": SOURCE_EXAMPLE},
            "net_interest_margin": {"history": {"FY24": 0.035, "FY25": 0.035, "FY26": 0.035},
                                    "forecast": {"FY27": 0.035, "FY28": 0.035, "FY29": 0.035, "FY30": 0.035,
                                                 "FY31": 0.035}, "source": SOURCE_EXAMPLE},
            "cost_to_income": {"history": {"FY24": 0.40, "FY25": 0.40, "FY26": 0.40},
                               "forecast": {"FY27": 0.40, "FY28": 0.40, "FY29": 0.40, "FY30": 0.40, "FY31": 0.40},
                               "source": SOURCE_EXAMPLE},
            "credit_cost": {"history": {"FY24": 0.005, "FY25": 0.005, "FY26": 0.005},
                            "forecast": {"FY27": 0.005, "FY28": 0.005, "FY29": 0.005, "FY30": 0.005, "FY31": 0.005},
                            "source": SOURCE_EXAMPLE}},
        "info": {"casa_ratio": {"history": {"FY24": 0.38, "FY25": 0.35, "FY26": 0.34}, "source": SOURCE_EXAMPLE},
                 "capital_adequacy": {"history": {"FY24": 0.188, "FY25": 0.196, "FY26": 0.199},
                                      "source": SOURCE_EXAMPLE},
                 "slippages": {"history": {"FY24": 0.012, "FY25": 0.013, "FY26": 0.012}, "source": SOURCE_EXAMPLE}}},
    "bank_group": {
        "investment_in_subsidiaries_cost_cr": {"value": 0, "source": SOURCE_EXAMPLE},
        "subsidiary_dividends_cr": {"value": 0, "source": SOURCE_EXAMPLE},
        "holding_company_discount": {"value": 0.20, "source": SOURCE_EXAMPLE},
        "subsidiaries": [{"name": "Listed subsidiary", "stake": 0.50, "listed": True, "value_cr": 0,
                          "source": SOURCE_EXAMPLE},
                         {"name": "Listed subsidiary, market cap fetched", "stake": 0.50, "listed": True,
                          "symbol": "NSESYMBOL", "source": SOURCE_EXAMPLE},
                         {"name": "Unlisted subsidiary", "stake": 1.0, "listed": False, "value_cr": 0,
                          "method": "e.g. 2.0x FY26 book value", "source": SOURCE_EXAMPLE}]},
    "terminal": {"growth": 0.05, "rationale": "...", "source": SOURCE_EXAMPLE},
    "consensus": {
        "as_of": "YYYY-MM-DD",
        "target_price": 1950,
        "target_low": 1680,
        "target_high": 2250,
        "analyst_count": 38,
        "rating": "buy",
        "fy1_nii_cr": 135000,
        "fy2_nii_cr": 152000,
        "fy1_net_profit_cr": 78000,
        "fy2_net_profit_cr": 89000,
        "fy1_eps": 102.0,
        "fy2_eps": 116.0,
        "source": SOURCE_EXAMPLE,
    },
    "catalysts": [{"date": "YYYY-MM-DD", "event": "Q3 results", "impact": "neutral", "source": SOURCE_EXAMPLE}],
    "promoter_pledge": {"pledged_share": 0.0, "as_of": "YYYY-MM-DD", "source": SOURCE_EXAMPLE},
}
LENDER_INPUT_RULES = {
    "bank_build": "Optional. Every KPI needs a source and at least 3 reported years including the last, and a value "
                  "for every forecast year. Advances in Rs Cr at the year end; NIM, cost to income, credit cost "
                  "(provisions / average advances) and loan growth as decimals. When supplied, loan growth, NIM, "
                  "cost to income and credit cost replace the automatic core drivers, and bull / bear stress credit "
                  "cost and cost to income separately. The base year must reconcile with the reported figures "
                  "(lender.bank_build.reconciliation; limits in config/market.json bank.build) or the run stops "
                  "with exit code 6. 'info' items (CASA ratio, capital adequacy, slippages) change no number.",
    "bank_group": "For a bank with large subsidiaries. The bank is then valued on Screener's standalone figures: "
                  "the investment in subsidiaries at cost is removed from book value, subsidiary dividends from "
                  "profit, and each subsidiary is added at stake x value_cr x (1 - holding-company discount). "
                  "value_cr is the value of 100% of the subsidiary's equity: its market capitalisation on the "
                  "valuation date when listed (state the date in the source), a sourced estimate with 'method' when "
                  "unlisted. A listed subsidiary may give its NSE 'symbol' (e.g. 'HDFCLIFE') and omit value_cr: "
                  "the market cap is then read from its Screener page (offline it must be cached, else exit 5). "
                  "Every figure needs a source.",
    "consensus": "Optional comparison-only block (changes no model number). Accepts target_price (or target), "
                 "target_low, target_high, analyst_count (or analysts), rating, as_of, flat forecast figures "
                 "(fy1_nii_cr, fy2_nii_cr, fy1_net_profit_cr, fy2_net_profit_cr, fy1_eps, fy2_eps) or "
                 "estimates: {'FY27': {'nii_cr', 'net_profit_cr', 'eps'}}, and a required source. Replaces "
                 "yfinance consensus row by row; raises CONSENSUS_GAP (medium at >= 20% target gap, high at >= 35% "
                 "with >= 5 analysts).",
    "not_for_lenders": "driver_overrides, revenue_build, sotp, peers and segments are rejected for a lender.",
}


def lender_writing_rules() -> List[str]:
    """The industrial writing rules (they apply unchanged) followed by what differs for a lender."""
    from ..research_pack import WRITING_RULES
    from .narrative import LENDER_WRITING_RULES_EXTRA

    swap = (("{{wacc}}, {{revenue_latest}}", "{{cost_of_equity}}, {{net_interest_income_latest}}"),
            ("-0.02 = 2 pp lower revenue growth", "0.003 = operating costs and provisions 0.3% of average assets "
                                                  "higher"))
    rules = []
    for rule in WRITING_RULES:
        for a, b in swap:
            rule = rule.replace(a, b)
        rules.append(rule)
    return rules + list(LENDER_WRITING_RULES_EXTRA)


def build_lender_pack(res: LenderResult) -> dict:
    """``<SYMBOL>_research_pack.json`` for a lender: the same top-level layout as the industrial pack where the
    blocks apply (company, summary, flags, history, forecast, drivers, valuation_detail, quarters, shareholding,
    peers, technicals, tokens, documents), plus ``lender``."""
    from . import narrative as lender_nar

    f, v, fc, d = res.fin, res.valuation, res.forecast, res.drivers
    L = f.lines
    hist_keys = ("interest_earned", "interest_expended", "nii", "other_income", "expenses", "depreciation",
                 "operating_cost", "pbt", "tax", "net_profit", "minority_share", "profit_attributable",
                 "profit_for_pe", "equity_capital", "reserves", "total_equity", "deposits", "borrowings",
                 "other_liabilities", "investments", "total_assets")
    n = len(fc.years)
    pack = {
        "how_to_use": [
            f"1. Read this file ({f.name} is a {KIND_LABELS[f.kind]}: the lender model, not the industrial one). "
            f"2. Research the lender and write {f.symbol}_narrative.json ('narrative_schema', 'narrative_rules', "
            f"'writing_rules') in the output folder. 3. Optionally write {f.symbol}_analyst_inputs.json with a "
            "sourced bank_build and / or bank_group ('analyst_inputs_schema', 'analyst_inputs_rules'). 4. Run: "
            f"python generate_equity_report.py --ticker {f.symbol} --render",
            "Start from 'documents' (primary-source links). To replace the automatic core forecast, supply "
            "bank_build in analyst_inputs.json; for a bank with large subsidiaries supply bank_group. Every high "
            "flag in 'flags_to_answer' needs an answer in narrative.flag_responses.",
        ],
        "writing_rules": lender_writing_rules(),
        "company": {"symbol": f.symbol, "name": f.name, "sector": f.sector, "industry": f.industry,
                    "website": f.website, "bse_code": f.bse_code, "consolidated": f.consolidated,
                    "screener_url": f.source_url, "company_type": "lender", "lender_type": f.kind},
        "summary": lender_summary_dict(res),
        "flags_to_answer": [fl.to_dict() for fl in high_flags(res.flags)],
        "all_flags": [fl.to_dict() for fl in res.flags],
        "flag_categories": {
            "model": "Questions the model (residual income vs multiples, leverage the forecast needs, bear case "
                     "above the price, a bank group without a sum of the parts). Answer by defending or changing "
                     "the inputs.",
            "company": "Questions the lender (ROE below the cost of equity at a premium to book, gross NPA rising, "
                       "promoter stake, promoter pledge). Answer with the cause, from primary sources.",
            "model_flags": [fl.code for fl in model_flags(res.flags)],
            "company_flags": [fl.code for fl in company_flags(res.flags)],
        },
        "history": {"years": f.year_labels, **{k: L[k] for k in hist_keys}, "eps": f.eps},
        "forecast": {"years": fc.year_labels, **{k: list(x) for k, x in fc.lines.items()}},
        "scenario_forecasts": {s: {k: list(x.lines[k]) for k in ("total_assets", "nii", "operating_cost",
                                                                 "profit_attributable", "total_equity", "roe",
                                                                 "leverage")}
                               for s, x in res.scenario_forecasts.items()},
        "drivers": [{"key": x.key, "label": x.label, "unit": x.unit, "historical": x.historical, "base": x.base,
                     "bull": x.bull, "bear": x.bear, "basis": x.basis, "clamped": x.clamped,
                     "fy1_basis": d.paths[x.key].basis if x.key in d.paths else None,
                     "base_per_year": ([d.value(x.key, "base", t) for t in range(n)]
                                       if x.key != "excess_return_share" else None),
                     "bull_per_year": ([d.value(x.key, "bull", t) for t in range(n)]
                                       if x.key != "excess_return_share" else None),
                     "bear_per_year": ([d.value(x.key, "bear", t) for t in range(n)]
                                       if x.key != "excess_return_share" else None)} for x in d],
        "valuation_detail": {
            "rf": v.rf, "erp": v.erp, "beta": v.beta, "beta_raw": v.beta_raw, "beta_source": v.beta_source,
            "ke": v.ke, "g": v.terminal_growth, "shares_cr": v.shares_cr, "ntm_weight": v.ntm_weight,
            "roll_rate": v.roll_rate,
            "residual_income": {
                "years": v.years, "stage": v.ri.stage, "net_worth_fy0_cr": v.ri.book0,
                "opening_net_worth_cr": v.ri.book_open, "attributable_profit_cr": v.ri.profit,
                "capital_charge_cr": v.ri.capital_charge, "residual_income_cr": v.ri.ri,
                "fade_growth": v.ri.growth_fade, "fade_factor": v.ri.factor_fade,
                "excess_return_share": v.ri.share, "discount_factors": v.ri.dfs, "pv_cr": v.ri.pvs,
                "sum_pv_explicit_cr": v.ri.sum_pv_explicit, "sum_pv_fade_cr": v.ri.sum_pv_fade,
                "terminal_value_cr": v.ri.tv, "pv_terminal_value_cr": v.ri.pv_tv,
                "equity_value_fy0_cr": v.ri.equity_value, "value_per_share_fy0": v.ri_value_fy0,
                "value_per_share": v.ri_value, "value_per_share_12m": v.ri_value_12m,
                "sensitivity": {"ke": v.sensitivity_ke, "g": v.sensitivity_g, "value_per_share": v.sensitivity_grid,
                                "target": v.target_grid}},
            "price_to_book": {**(_band(v.pb_band) or {}), "source": v.pb_source, "book_date": v.book_date,
                              "net_worth_cr": v.book_current_cr, "bvps": v.bvps_current, "bvps_12m": v.bvps_12m,
                              "value": v.pb_value, "low": v.pb_low, "high": v.pb_high, "peer_check": v.peer_check},
            "pe": {**(_band(v.pe_band) or {}), "source": v.pe_source, "current_source": v.pe_current_source,
                   "ntm_eps": v.ntm_eps, "value": v.pe_value, "low": v.pe_low, "high": v.pe_high},
            "method_labels": LEG_LABELS, "method_values": v.method_values, "weights_config": v.weights_config,
            "weights": v.weights, "excluded_methods": v.excluded_methods, "core_value": v.core_value,
            "subsidiaries_value": v.subsidiaries_value,
            "target": v.target_price, "rating": v.rating,
            "scenarios": {s: sv.__dict__ for s, sv in v.scenarios.items()},
            "probability_weighted_value": v.prob_weighted_value,
        },
        "monte_carlo": res.monte_carlo.to_dict() if getattr(res, "monte_carlo", None) is not None else None,
        "consensus": bank_cons_summary(res),
        "lender": lender_block(res),
        "quarters": {"labels": f.quarter_labels, **f.quarters},
        "shareholding": {"labels": f.shareholding_labels, **f.shareholding},
        "peers": res.peers.to_dict() if res.peers else None,
        "technicals": res.technicals.to_dict() if res.technicals else None,
        "tokens": lender_tokens(res),
        "narrative_schema": lender_nar.lender_narrative_schema(),
        "narrative_rules": {
            "thesis_exhibits": dict(lender_nar.LENDER_THESIS_EXHIBITS),
            "risk_shock_drivers": {k: {"unit": "fraction (0.003 = 0.3 pp)" if u == "pct" else u,
                                       "largest_delta": lim, "what": note,
                                       "base_per_year": ([d.value(k, "base", t) for t in range(n)]
                                                         if k in d.items else list(res.build.credit_cost))}
                                   for k, (u, lim, note) in lender_nar.shock_drivers(res).items()},
            "risk_shocks": "A risk 'shock' {driver, delta, years} re-runs the lender model (forecast, residual "
                           "income, price to book and P/E) with the driver moved by delta in the named forecast "
                           "years; every other driver and year keeps its value. Only the drivers in "
                           "'risk_shock_drivers' are accepted. A plain impact_on_tp_pct is shown as an analyst "
                           "estimate.",
            "market_share": "One metric for every row (it becomes the exhibit title); shares of the whole market, "
                            "summing to 100% or less (the rest is shown as 'Rest of market').",
            "not_for_lenders": "Industrial exhibit keys (rev_ebitda, margins, fcf, wc_days, peers_pe, "
                               "quarterly_margin, revenue_build, segment_mix, cc_growth, peer_scatter) and "
                               "industrial tokens (revenue_latest, ebitda_latest, wacc, dcf_value, "
                               "ev_ebitda_value, roic ...) fail validation for a lender.",
        },
        "analyst_inputs_schema": LENDER_INPUTS_SCHEMA,
        "analyst_inputs_rules": LENDER_INPUT_RULES,
        "analyst_inputs_kpis": {"model": {k: x[0] for k, x in MODEL_KPIS.items()},
                                "information_only": {k: x[0] for k, x in INFO_KPIS.items()}},
        "analyst_inputs_applied": res.analyst.entries() if res.analyst else [],
        "guidance_recorded": res.analyst.guidance_record() if res.analyst else [],
        "guidance_scoring": res.guidance_scoring,
        "history_record": lender_history_record(res),
        "documents": research_pack_block(res.documents),
    }
    return _round(pack)


def write_lender_outputs(res: LenderResult, output_dir: str | Path = "output", make_pdf: bool = True) -> LenderResult:
    """``<SYMBOL>_Financial_Model.xlsx``, ``<SYMBOL>_Equity_Research_Report.pdf`` (the file names of the industrial
    outputs), summary.json and research_pack.json. A final render (``res.narrative`` set) also reads the estimate
    history, shows the change in estimates and appends its record, unless ``EQUITY_AGENT_NO_HISTORY`` is set."""
    from .. import history
    from ..excel.bank_workbook import write_lender_model

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    sym = res.fin.symbol
    hist_file = history.history_path(out, sym) if res.is_final and history.enabled() else None
    if hist_file is not None:  # final renders publish estimates; the report compares with the last earlier one
        res.history = history.load(hist_file)
        res.history_record = lender_history_record(res)
        res.history_previous = history.previous(res.history, res.history_record["date"])
        res.estimate_changes = (history.changes(res.history_previous, res.history_record)
                                if res.history_previous else [])
    res.guidance_scoring = lender_guidance_scoring(res, out)  # reads history only; changes no model number
    xlsx = out / f"{sym}_Financial_Model.xlsx"
    write_lender_model(xlsx, res, flag_responses=(res.narrative.flag_responses if res.narrative is not None
                                                  else None))
    res.xlsx_path = str(xlsx)
    if make_pdf:
        from ..report.bank_builder import write_lender_report

        pdf = out / f"{sym}_Equity_Research_Report.pdf"
        write_lender_report(pdf, res)
        res.pdf_path = str(pdf)
    pack = out / f"{sym}_research_pack.json"
    res.pack_path = str(pack)
    pack.write_text(json.dumps(build_lender_pack(res), indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    if hist_file is not None:
        res.history_path = str(history.append(hist_file, res.history_record))
    summ = out / f"{sym}_summary.json"
    res.summary_path = str(summ)
    summ.write_text(json.dumps(lender_summary_dict(res), indent=2, ensure_ascii=False, default=str),
                    encoding="utf-8")
    return res


def lender_digest(res: LenderResult) -> str:
    f, v = res.fin, res.valuation
    rel = lambda x: f"Rs {x:,.2f}" if x is not None else "n/a"
    lines = [
        f"{f.name} ({f.symbol}) - {KIND_LABELS[f.kind]} ({res.classification.basis})",
        f"Data: Screener.in {f.view}, FY{f.years[0] % 100:02d}-FY{f.years[-1] % 100:02d} reported; forecast: "
        f"{'bank build' if res.build is not None else 'automatic core'}",
        f"Price Rs {f.price:,.2f} | Market cap Rs {f.market_cap:,.0f} Cr | P/B {v.pb_current or 0:.2f}x",
        f"Cost of equity {v.ke:.2%} | Residual income (12m) {rel(v.ri_value_12m)} | P/B value {rel(v.pb_value)} | "
        f"P/E value {rel(v.pe_value)}" + (f" | subsidiaries {rel(v.subsidiaries_value)}" if res.group else ""),
        f"12-month target Rs {v.target_price:,.2f} ({v.upside:+.1%}; expected total return "
        f"{v.expected_total_return:+.1%}) -> {v.rating}",
        f"Report stage: {'final' if res.is_final else 'DRAFT (write the narrative, then run --render)'}",
        f"Excel: {res.xlsx_path}",
        f"PDF:   {res.pdf_path or 'not generated'}",
        f"JSON:  {res.summary_path}",
        f"Pack:  {res.pack_path}",
    ]
    hi = high_flags(res.flags)
    if hi:
        lines.append("High-severity model and company flags (answer in narrative.json flag_responses):")
        lines += [f"  - {fl.code}{' (company)' if fl.category == 'company' else ''}: {fl.message}" for fl in hi]
    if res.warnings:
        lines.append("Warnings:")
        lines += [f"  - {w}" for w in res.warnings]
    return "\n".join(lines)
