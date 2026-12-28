"""End-to-end run.

Run 1 (draft):  Screener -> financials -> drivers -> forecast -> valuation -> checks ->
                Excel + draft PDF + summary.json + research_pack.json
Run 2 (render): same data from cache + the host agent's analyst_inputs.json and
                narrative.json -> final Excel, PDF and summary.json
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from .analyst_inputs import AnalystInputs, load_analyst_inputs
from .annual_cover import get_annual_cover
from .brand import Palette, get_brand
from .capital_allocation import capital_allocation
from .capital_allocation import summary_block as ca_summary_block
from .checks import Flag, company_flags, high_flags, model_flags, run_checks
from .config import with_defaults
from .drivers import Drivers, build_drivers
from .errors import BankNotSupported, NetworkError
from .financials import CompanyFinancials, build_financials
from .market_data import MarketData, MarketSnapshot, apply_snapshot, build_snapshot, fetch_market_data
from .model_engine import Forecast, run_forecast
from .peers import PeerSet, get_peers
from .revenue_build import apply_build, build_revenue, link_sotp
from .screener_client import ScreenerClient
from .technicals import Technicals, compute_technicals
from .valuation import Valuation, compute_valuation, load_market_config  # noqa: F401


@dataclass
class RunResult:
    fin: CompanyFinancials
    drivers: Drivers
    forecast: Forecast
    valuation: Valuation
    palette: Palette
    market: MarketData
    cfg: dict
    peers: Optional[PeerSet] = None
    technicals: Optional[Technicals] = None
    snapshot: Optional[MarketSnapshot] = None  # the one price, price date and 52-week range every output uses
    flags: List[Flag] = field(default_factory=list)
    analyst: Optional[AnalystInputs] = None
    narrative: object = None
    xlsx_path: Optional[str] = None
    pdf_path: Optional[str] = None
    summary_path: Optional[str] = None
    pack_path: Optional[str] = None
    warnings: List[str] = field(default_factory=list)
    report_exhibits: List[str] = field(default_factory=list)
    report_layout: List[dict] = field(default_factory=list)  # per PDF page: template, fill (0-1), last flowable
    report_exhibit_keys: Dict[str, int] = field(default_factory=dict)  # canonical chart key -> exhibit number
    report_sections: List[dict] = field(default_factory=list)  # numbered sections: title, page (= PDF bookmarks)
    history: List[dict] = field(default_factory=list)  # earlier final renders (history.load), final renders only
    history_record: Optional[dict] = None  # this render's record, appended after the outputs are written
    history_previous: Optional[dict] = None  # the report the change in estimates compares with
    estimate_changes: List[dict] = field(default_factory=list)  # history.changes(previous, this record)
    history_path: Optional[str] = None
    documents: List[dict] = field(default_factory=list)  # primary-source links from the Screener page
    ar_cover: object = None  # annual_cover.AnnualCover or None: first-page artwork
    segment_history: object = None  # filings.SegmentHistory from the filings supplied for the company, or None
    pledge_filings: List[dict] = field(default_factory=list)  # parsed shareholding-pattern XBRL filings
    filing_notes: List[str] = field(default_factory=list)
    draft_inputs: Optional[dict] = None  # draft_inputs.build_draft: never read back by the engine
    draft_path: Optional[str] = None
    guidance_scoring: Optional[dict] = None  # guidance_score.for_run: recorded guidance vs reported figures
    monte_carlo: object = None  # monte_carlo.MonteCarloResult (stored snapshot; changes no number) or None
    consensus: Optional[dict] = None  # consensus.compare: model vs street (comparison only) or None
    scores: object = None  # scores.HealthScores (industrial only)
    pptx_path: Optional[str] = None  # <SYMBOL>_Pitch_Deck.pptx (--pptx; industrial only)

    @property
    def is_final(self) -> bool:
        return self.narrative is not None


def analyse(symbol: str, cache_dir: str | Path = "cache", offline: bool = False, refresh: bool = False,
            cfg: Optional[dict] = None, client: Optional[ScreenerClient] = None,
            analyst_inputs_path: Optional[str | Path] = None, frozen_cache: bool = False,
            filings_dir: Optional[str | Path] = None, discover_filings: bool = False) -> RunResult:
    """``frozen_cache`` reuses cached responses regardless of age (used by --render so numbers do not move
    between the draft and the final report); missing items are still downloaded.

    ``filings_dir`` holds results filings (XBRL) supplied for the company; default ``<cache>/<SYMBOL>/filings``.
    They are read from disk only and feed the research pack and the draft analyst inputs, not the model (unless
    config ``multi_segment.auto_detect`` is switched on)."""
    cfg = with_defaults(cfg)
    ttl = None if frozen_cache else 24 * 3600
    client = client or ScreenerClient(cache_dir=cache_dir, offline=offline, refresh=refresh, ttl_seconds=ttl)
    try:
        raw = client.fetch_company(symbol)
    except BankNotSupported as exc:
        from .bank import GATE_ENV, lenders_enabled

        if not getattr(exc, "bank_layout", False):  # an insurer or a holding company in the industrial layout
            raise
        if not lenders_enabled():  # the off switch: EQUITY_AGENT_BANKS=0
            raise BankNotSupported(f"{exc} Lender coverage is switched off ({GATE_ENV}=0).") from exc
        from .bank.pipeline import analyse_lender

        # Banks and NBFCs take the lender engine. It rejects insurers, financial holding / investment companies
        # and other non-lenders in the financial layout itself (exit 3), with its own message.
        return analyse_lender(symbol, cache_dir=cache_dir, offline=offline, refresh=refresh, cfg=cfg, client=client,
                              analyst_inputs_path=analyst_inputs_path, frozen_cache=frozen_cache)
    fin = build_financials(raw)
    from .documents import discover_filing_urls
    from .errors import DataValidationError
    from .filings import FilingStore, detect_multi_segment, segment_history

    store = (FilingStore(filings_dir, fin.symbol) if filings_dir is not None
             else FilingStore.in_cache(client.cache_dir, fin.symbol))
    discover_warn: List[str] = []
    if discover_filings:
        candidate_urls = discover_filing_urls(list(getattr(raw, "documents", []) or []))
        stored_urls = {
            meta.get("url")
            for name, meta in store._index().items()
            if isinstance(meta, dict) and meta.get("url") and (store.dir / name).is_file()
        }
        pending_urls = [u for u in candidate_urls if u not in stored_urls]
        if pending_urls and offline:
            discover_warn.append(
                f"Filing discovery skipped in offline mode ({len(pending_urls)} XBRL link(s) found)."
            )
        elif pending_urls:
            import requests

            disc_session = requests.Session()
            for idx_u, url in enumerate(pending_urls):
                try:
                    store.add_url(url, session=disc_session)
                except (NetworkError, DataValidationError) as exc:
                    discover_warn.append(f"Filing discovery skipped {url}: {exc}")
                if idx_u + 1 < len(pending_urls):
                    import time

                    time.sleep(0.5)
    filings, pledge_filings, filing_notes = store.load_all()
    seg_hist = segment_history(filings, consolidated=fin.consolidated) if filings else None
    fin.segment_history = seg_hist
    fin.documents = list(getattr(raw, "documents", []) or [])
    fin.segments_detected = detect_multi_segment(
        seg_hist, float(cfg.get("multi_segment", {}).get("min_segment_share", 0.10)))
    analyst = load_analyst_inputs(analyst_inputs_path, fin.symbol) if analyst_inputs_path else None
    peer_warn: List[str] = []
    try:  # peers first: their revenue growth feeds the long-run growth anchor
        peers = get_peers(client, raw, cfg, symbols=analyst.peer_symbols if analyst else None,
                          reason=analyst.peer_reason if analyst else "")
    except NetworkError as exc:
        peers = None
        peer_warn.append(f"Peer data not downloaded ({exc}); EV/EBITDA method left out.")
    if peers is None and not peer_warn:
        peer_warn.append("No peer snapshot available; EV/EBITDA method left out.")
    drivers = build_drivers(fin, cfg, peers=peers,
                            terminal_growth=analyst.terminal_growth if analyst is not None else None)
    n_years = int(cfg.get("forecast_years", 5))
    labels = [f"FY{(fin.years[-1] + i) % 100:02d}E" for i in range(1, n_years + 1)]
    if analyst is not None:
        analyst.apply(drivers, labels)
    from .valuation import is_multi_segment

    rb = build_revenue(fin, analyst.revenue_build if analyst is not None else None, labels, fy1_anchor=drivers.fy1,
                       multi_segment=is_multi_segment(fin, cfg))
    if analyst is not None:
        link_sotp(rb, analyst)  # sotp.segments[].build_segment must name the build's segments
    apply_build(drivers, rb)  # the build (when given) replaces the revenue-growth path
    forecast = run_forecast(fin, drivers, "base", n_years)
    md = fetch_market_data(fin.symbol, cfg, cache_dir=client.cache_dir, offline=offline, refresh=refresh,
                           ttl_seconds=ttl)
    snap = build_snapshot(fin, md)
    apply_snapshot(fin, snap)  # one price everywhere (valuation, tables, Excel)
    val = compute_valuation(fin, drivers, forecast, md, cfg, peers=peers, analyst=analyst)
    from .valuation import not_meaningful_message

    no_value = not_meaningful_message(fin, val)
    if no_value:  # never a zero or negative target with a rating (exit 4)
        from .errors import DataValidationError

        raise DataValidationError(no_value)
    from types import SimpleNamespace

    from .valuation import dividend_discount

    # DDM cross-check: never in method_values, the weights, the target or the rating
    val.ddm = dividend_discount(SimpleNamespace(fin=fin, forecast=forecast, drivers=drivers, valuation=val), cfg)
    tech = (compute_technicals(snap.dates, snap.closes, md.index_close, price=snap.price, price_date=snap.price_date,
                               high_52=snap.high_52, low_52=snap.low_52, extended=True,
                               risk_free=cfg.get("risk_free_rate")) if snap.closes else None)
    from .scores import compute_scores

    health = compute_scores(fin, forecast, drivers, val, md, cfg)
    flags = run_checks(fin, drivers, val, md, cfg, peers=peers, snapshot=snap, analyst=analyst, scores=health)
    from . import consensus as consensus_mod, monte_carlo as monte_carlo_mod

    # comparison and simulation only: neither changes the forecast, the target or the rating
    cons = consensus_mod.compare(fin, forecast, val, md.consensus, analyst.consensus if analyst is not None else None)
    gap = consensus_mod.gap_flag(cons, cfg)
    if gap is not None:
        flags.insert(len(model_flags(flags)), gap)
    mc = monte_carlo_mod.for_run(fin, drivers, val, cfg, analyst=analyst)
    palette = get_brand(fin.symbol, fin.logo_url, fin.website, client)
    ar_cover = get_annual_cover(fin.symbol, list(getattr(raw, "documents", []) or []), client)
    warnings = (list(fin.warnings) + list(rb.warnings) + list(drivers.notes) + list(md.warnings) + list(snap.warnings) + list(val.warnings)
                + peer_warn + discover_warn
                + (list(peers.warnings) if peers else []))
    from .draft_inputs import build_draft

    has_build = bool(analyst is not None and analyst.revenue_build)
    has_pledge = bool(analyst is not None and analyst.promoter_pledge)
    draft = build_draft(fin, None if has_build else seg_hist, rb.detected, labels,
                        pledge_filings=None if has_pledge else pledge_filings)
    return RunResult(fin=fin, drivers=drivers, forecast=forecast, valuation=val, palette=palette, market=md, cfg=cfg,
                     peers=peers, technicals=tech, snapshot=snap, flags=flags, analyst=analyst, warnings=warnings,
                     documents=list(getattr(raw, "documents", []) or []), ar_cover=ar_cover, segment_history=seg_hist,
                     pledge_filings=list(pledge_filings), filing_notes=filing_notes, draft_inputs=draft,
                     monte_carlo=mc, consensus=cons, scores=health)


def write_outputs(res: RunResult, output_dir: str | Path = "output", make_pdf: bool = True,
                  make_pptx: bool = False) -> RunResult:
    """``make_pptx`` also writes ``<SYMBOL>_Pitch_Deck.pptx`` (report/deck.py); a lender run writes no deck."""
    from .excel_writer import write_model

    from . import history

    if getattr(res, "is_lender", False):  # a bank or an NBFC: the lender workbook, report, pack and summary
        from .bank.pipeline import write_lender_outputs

        return write_lender_outputs(res, output_dir, make_pdf=make_pdf)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    sym = res.fin.symbol
    hist_file = history.history_path(out, sym) if res.is_final and history.enabled() else None
    if hist_file is not None:  # final renders publish estimates; the report compares with the last earlier one
        res.history = history.load(hist_file)
        res.history_record = history.record(res)
        res.history_previous = history.previous(res.history, res.history_record["date"])
        res.estimate_changes = (history.changes(res.history_previous, res.history_record)
                                if res.history_previous else [])
    from .guidance_score import for_run as score_guidance_for_run

    res.guidance_scoring = score_guidance_for_run(res, out)  # reads history only; changes no model number
    xlsx = out / f"{sym}_Financial_Model.xlsx"
    write_model(xlsx, res.fin, res.drivers, res.forecast, res.valuation, res.palette, res.cfg, res.market,
                peers=res.peers, analyst=res.analyst, flags=res.flags, snapshot=res.snapshot,
                monte_carlo=res.monte_carlo, consensus=res.consensus,
                flag_responses=(res.narrative.flag_responses if getattr(res, "narrative", None) else None))
    res.xlsx_path = str(xlsx)
    if make_pdf:
        from .pdf_report import write_pdf

        pdf = out / f"{sym}_Equity_Research_Report.pdf"
        write_pdf(pdf, res)
        res.pdf_path = str(pdf)
    if make_pptx:  # an extra view: a deck failure leaves the pack and the summary to be written, with a warning
        try:
            from .report.deck import write_deck

            res.pptx_path = write_deck(out / f"{sym}_Pitch_Deck.pptx", res)
        except Exception as exc:
            res.pptx_path = None
            res.warnings.append(f"Pitch deck not written ({exc.__class__.__name__}: {exc}).")
    from .draft_inputs import draft_filename
    from .research_pack import write_research_pack

    draft_file = out / draft_filename(sym)
    if res.draft_inputs is not None:  # sourced segment history was pre-filled: hand it to the host agent
        draft_file.write_text(json.dumps(res.draft_inputs, indent=1, ensure_ascii=False), encoding="utf-8")
        res.draft_path = str(draft_file)
    elif draft_file.exists():  # a draft from an earlier run that no longer applies
        draft_file.unlink()
    res.pack_path = str(write_research_pack(res, out))
    if hist_file is not None:
        res.history_path = str(history.append(hist_file, res.history_record))
    res.summary_path = str(write_summary(res, out))
    return res


def _r(x, d=4):
    return round(x, d) if isinstance(x, (int, float)) else x


def _consensus_summary(res) -> Optional[dict]:
    from .consensus import to_summary

    return to_summary(res.consensus)


def _ddm_summary(v) -> Optional[dict]:
    """Dividend discount cross-check (never part of the target or the rating); None when not computed."""
    d = getattr(v, "ddm", None)
    if d is None:
        return None
    return {"value": _r(d.value, 2), "value_12m": _r(d.value_12m, 2), "payout_terminal": _r(d.payout_terminal),
            "roe_terminal": _r(d.roe_last), "reason": d.reason}


def summary_dict(res: RunResult) -> dict:
    from . import history as history_mod

    if getattr(res, "is_lender", False):  # callers (the CLI's digest and email step) pass either result type
        from .bank.pipeline import lender_summary_dict

        return lender_summary_dict(res)

    f, v = res.fin, res.valuation
    t = res.technicals
    shp = {k: vals[-1] for k, vals in f.shareholding.items() if vals}
    return {
        "status": "ok",
        "report_stage": "final" if res.is_final else "draft",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "symbol": f.symbol,
        "name": f.name,
        "sector": f.sector,
        "industry": f.industry,
        "data_source": f.source_url,
        "data_fetched_at": f.fetched_at,
        "consolidated": f.consolidated,
        "fiscal_years_reported": [f.years[0], f.years[-1]],
        "forecast_years": res.forecast.years,
        "price": f.price,
        "price_date": res.snapshot.price_date if res.snapshot else None,
        "price_source": res.snapshot.price_source if res.snapshot else None,
        "high_52w": res.snapshot.high_52 if res.snapshot else None,
        "low_52w": res.snapshot.low_52 if res.snapshot else None,
        "market_cap_cr": f.market_cap,
        "latest_year": {
            "fiscal_year": f.years[-1],
            "revenue_cr": f.latest("sales"),
            "ebitda_cr": f.latest("ebitda"),
            "net_profit_cr": f.latest("net_profit"),
        },
        "valuation": {
            "valuation_date": v.valuation_date,
            "fy1_share_after_valuation_date": round(v.ntm_weight, 6),
            "bridge_balance_sheet": v.bridge_date,
            "wacc": round(v.wacc, 6),
            "cost_of_equity": round(v.ke, 6),
            "beta": round(v.beta, 4),
            "beta_raw": _r(v.beta_raw),
            "terminal_growth": v.terminal_growth,
            "roic": _r(v.roic),
            "terminal_ronic": _r(v.ronic),
            "tv_share_of_ev": _r(v.tv_share),
            "dcf_value": round(v.dcf_value, 2),
            "dcf_value_12m": round(v.dcf_value_12m, 2),
            "pe_value": _r(v.pe_value, 2),
            "mean_pe": _r(v.pe_mean, 2),
            "median_pe": _r(v.pe_median, 2),
            "current_pe": _r(v.pe_current, 2),
            "target_pe": _r(v.pe_base, 2),
            "pe_bear_bull": [_r(v.pe_band.bear, 2), _r(v.pe_band.bull, 2)] if v.pe_band else None,
            "peer_ev_ebitda_p25_p75": ([_r(v.peer_multiple.q1, 2), _r(v.peer_multiple.q3, 2)]
                                       if v.peer_multiple is not None else None),
            "peers_excluded": dict(v.peer_multiple.excluded) if v.peer_multiple is not None else {},
            "multi_segment_no_sotp": v.multi_segment_open,
            "ev_ebitda_value": _r(v.ev_ebitda_value, 2),
            "peer_median_ev_ebitda": _r(v.peer_ev_ebitda, 2),
            "sotp_value": _r(v.sotp_value, 2),
            "sotp_on_revenue_build": v.sotp_linked,
            "sotp_segments": ([{"segment": s["segment"], "ntm_ebitda_cr": _r(s["ntm_ebitda_cr"], 2),
                                "multiple": _r(s["multiple"], 4), "stake": s["stake"],
                                "attributable_ev_cr": _r(s["attributable_ev_cr"], 2)} for s in v.sotp]
                              if v.sotp_linked else None),
            "target_method": v.target_method,
            "weights": {k: round(w, 4) for k, w in v.weights.items()},
            "target_price": round(v.target_price, 2),
            "upside": round(v.upside, 4),
            "dividend_yield": round(v.dividend_yield, 4),
            "expected_total_return": round(v.expected_total_return, 4),
            "rating": v.rating,
            "verdict": v.rating,
            "reverse_dcf_growth": _r(v.reverse_dcf_growth),
            "scenarios": {s: {"target": round(sv.target, 2), "expected_total_return": round(sv.expected_total_return, 4),
                              "probability": sv.probability, "wacc": round(sv.wacc, 4),
                              "terminal_growth": round(sv.terminal_growth, 4)} for s, sv in v.scenarios.items()},
            "probability_weighted_value": _r(v.prob_weighted_value, 2),
            # context only, never part of the target or the rating (null when switched off / not available)
            "monte_carlo": res.monte_carlo.to_dict() if res.monte_carlo is not None else None,
            "consensus": _consensus_summary(res),
            "ddm": _ddm_summary(v),
        },
        "revenue_build": res.drivers.revenue_build.to_dict() if res.drivers.revenue_build is not None else None,
        # uses of cash from operations over the window and operating leverage (equity_agent/capital_allocation.py)
        "capital_allocation": ca_summary_block(capital_allocation(res)),
        "flags": [fl.to_dict() for fl in res.flags],
        "flags_by_category": {"model": [fl.code for fl in model_flags(res.flags)],
                              "company": [fl.code for fl in company_flags(res.flags)]},
        "high_flags_unanswered": [fl.code for fl in high_flags(res.flags)
                                  if not (res.narrative and fl.code in getattr(res.narrative, "flag_responses", {}))],
        "narrative_lint": list(res.narrative.lint) if res.narrative is not None else None,
        "narrative_review": getattr(res.narrative, "review", None) if res.narrative is not None else None,
        "reviewed_by_human": bool(res.narrative is not None and getattr(res.narrative, "review", None)),
        "risk_impacts": ([(imp.to_dict() if imp is not None else None)
                          for imp in getattr(res.narrative, "risk_impacts", [])] if res.narrative is not None else None),
        "shareholding_latest": {"quarter": f.shareholding_labels[-1] if f.shareholding_labels else None, **shp},
        "price_performance": ({"absolute": {k: _r(x) for k, x in t.returns.items()},
                               "relative_to_nifty": {k: _r(x) for k, x in t.relative.items()}} if t else None),
        "technicals": ({"sma50": _r(t.sma50, 2), "sma200": _r(t.sma200, 2), "rsi14": _r(t.rsi14, 1),
                        "supports": [round(x, 2) for x in t.supports], "resistances": [round(x, 2) for x in t.resistances],
                        "trend": t.trend} if t else None),
        "peers": ([p.symbol for p in res.peers.peers] if res.peers else []),
        "analyst_inputs": res.analyst.path if res.analyst else None,
        "guidance": res.analyst.guidance_record() if res.analyst else [],
        "guidance_scoring": getattr(res, "guidance_scoring", None),
        "latest_quarter": history_mod.latest_quarter(f),
        "estimates": history_mod.estimates(res),
        "promoter_pledge": res.analyst.promoter_pledge if res.analyst else None,
        "brand_colour": "#" + res.palette.primary,
        "change_in_estimates": ({"previous_date": res.history_previous["date"],
                                 "rows": [{k: (_r(x) if k == "change" else x) for k, x in row.items()}
                                          for row in res.estimate_changes]}
                                if res.history_previous else None),
        # latest reported and FY1 ratios plus the latest health scores, for the sector report (sector_report.py)
        "key_ratios": key_ratios(res),
        # every health score and component by reported year, as on the Scores sheet (None without scores)
        "scores": scores_summary(res),
        "headline": (res.narrative.text(res.narrative.get("headline"))
                     if res.narrative is not None and res.narrative.get("headline") else None),
        "files": {"excel": res.xlsx_path, "pdf": res.pdf_path, "research_pack": res.pack_path,
                  "history": res.history_path, "analyst_inputs_draft": res.draft_path, "pptx": res.pptx_path},
        "warnings": res.warnings,
    }


KEY_RATIO_KEYS = ("revenue_growth", "ebitda_margin", "net_margin", "roe", "roce", "roic", "net_debt_ebitda", "pe",
                  "ev_ebitda", "pb", "dividend_yield", "dol", "incremental_ebitda_margin")
HEALTH_KEYS = (("alt_z", "alt_zone"), ("pio_f", "pio_zone"), ("ben_m", "ben_zone"), ("ohl_p", "ohl_zone"),
               ("slo_ratio", "slo_zone"), ("mon_c", "mon_zone"))


def key_ratios(res: RunResult) -> dict:
    """``{latest, fy1, health}``: the last reported year's and the first forecast year's ratios, read from
    ``ratios.annual`` / ``extended`` / ``multiples`` (at the current price) / ``operating_leverage`` (EBITDA margin
    = EBITDA / revenue), and the latest health scores and zones from ``res.scores`` (None without scores)."""
    from .ratios import _pos_div, annual, extended, multiples, operating_leverage

    f, fc = res.fin, res.forecast
    an, ext = annual(res), extended(res)
    mul, ol = multiples(res, f.price, ext), operating_leverage(res, ext)
    sales = list(f.lines["sales"]) + list(fc.lines["sales"])
    ebitda = list(f.lines["ebitda"]) + list(fc.lines["ebitda"])
    labels = list(f.year_labels) + list(fc.year_labels)
    src = {"revenue_growth": ol["sales_growth"], "ebitda_margin": [_pos_div(e, s) for e, s in zip(ebitda, sales)],
           "net_margin": ext["net_margin"], "roe": an["roe"], "roce": an["roce"], "roic": ext["roic"],
           "net_debt_ebitda": ext["net_debt_ebitda"], "pe": mul["pe"], "ev_ebitda": mul["ev_ebitda"],
           "pb": mul["pb"], "dividend_yield": mul["div_yield"], "dol": ol["dol"],
           "incremental_ebitda_margin": ol["incremental_ebitda_margin"]}

    def year(i: int) -> Optional[dict]:
        if i >= len(labels):
            return None
        return {"label": labels[i], **{k: _r(src[k][i], 6) for k in KEY_RATIO_KEYS}}

    sc = res.scores
    health = None
    if sc is not None:
        health = {"variant_label": sc.variant_label}
        for key, zone in HEALTH_KEYS:
            health[key] = _r(sc.latest(key), 6) if key in sc.series else None
            health[zone] = sc.latest(zone) if zone in sc.zones else None
    return {"latest": year(f.n - 1), "fy1": year(f.n), "health": health}


def scores_summary(res: RunResult) -> Optional[dict]:
    """``res.scores.to_dict()`` with the numbers rounded to 6 decimals, plus ``row_labels`` (the Scores sheet label
    of every series and zone key); None without scores (lenders)."""
    sc = getattr(res, "scores", None)
    if sc is None:
        return None
    d = sc.to_dict()
    d["series"] = {k: [_r(x, 6) for x in v] for k, v in d["series"].items()}
    d["row_labels"] = sc.row_labels
    return d


def write_summary(res: RunResult, out: Path) -> Path:
    path = out / f"{res.fin.symbol}_summary.json"
    path.write_text(json.dumps(summary_dict(res), indent=2, ensure_ascii=False), encoding="utf-8")
    return path
