"""``<SYMBOL>_research_pack.json``: everything the host agent needs to write the narrative.

Contains the model numbers, the credibility flags it must answer, peers, quarterly
results, shareholding, technicals, the tokens it can use in text, and the schemas and
writing rules for ``narrative.json`` and ``analyst_inputs.json``.
"""
from __future__ import annotations

import json
from pathlib import Path

from .analyst_inputs import SCHEMA_EXAMPLE as ANALYST_SCHEMA
from .capital_allocation import capital_allocation
from .documents import research_pack_block
from .ratios import operating_leverage
from .checks import company_flags, high_flags, model_flags
from .narrative import SCHEMA_EXAMPLE as NARRATIVE_SCHEMA, THESIS_EXHIBITS
from .narrative import build_tokens

WRITING_RULES = [
    "Write about THIS company. Every claim needs company-specific evidence; generic statements that would fit any "
    "company in the sector (e.g. 'faces intense competition', 'benefits from India's growth') are not acceptable on "
    "their own.",
    "Cite every fact with a marker like [3] that refers to sources[].id. Use primary sources first: annual report, "
    "earnings-call transcript, investor presentation, exchange filings; then reputable industry and news sources. "
    "Give each source a url or document reference and a date.",
    "Never type a model number yourself. Use tokens such as {{target_price}}, {{wacc}}, {{revenue_latest}}; the list "
    "is in 'tokens'. Numbers from your sources (market share, volumes, guidance) must carry a citation marker.",
    "Answer every entry in 'flags_to_answer' in flag_responses: explain why the call stands, or change the inputs in "
    "analyst_inputs.json (with sources) and run --render again. A flag with category 'company' questions the "
    "company, not the model: answer it with the cause you found in primary sources (see 'flag_categories').",
    "Change numbers only through analyst_inputs.json, and only with a source (management guidance, disclosed segment "
    "data, regulatory changes). Each override is shown to the reader as an analyst input next to the historical value.",
    "Frameworks are optional, but one you include must be complete: all 5 Porter forces (rating low / moderate / "
    "high and evidence), all 6 PESTLE factors, at least 3 points in every SWOT quadrant, and ESG as separate "
    "environmental, social and governance texts. An incomplete framework stops the render (exit 6).",
    "Risks: prefer a 'shock' {driver, delta, years} (a model driver key from 'drivers', the change in its unit, e.g. "
    "-0.02 = 2 pp lower revenue growth, and the forecast years affected); the model re-runs and computes the impact "
    "on the target. A plain impact_on_tp_pct (a fraction, -0.10 = 10% below the target) is shown as an analyst "
    "estimate. Give one or the other, plus any mitigant. A risk larger than the bear case raises the lint "
    "RISK_IMPACT_EXCEEDS_BEAR.",
    "Leave out the 'review' block: only a human analyst who reviewed the report adds {reviewed_by, role, date}. "
    "Without it the disclosures say the report was not reviewed by a human analyst.",
    "Keep sentences short and specific. No hype words; state the mechanism and the number.",
]


def _round(x, d=4):
    if isinstance(x, float):
        return round(x, d)
    if isinstance(x, list):
        return [_round(v, d) for v in x]
    if isinstance(x, dict):
        return {k: _round(v, d) for k, v in x.items()}
    return x


def _revenue_build(res) -> dict:
    """Which revenue-build template applies and the KPIs the host agent must source for it."""
    from .revenue_build import BASE_YEAR_TOLERANCE, FY1_LINT, MIN_HISTORY, REGISTRY, template_info

    rb = res.drivers.revenue_build
    detected = rb.detected if rb is not None else "generic"
    return {"provided": bool(rb and rb.provided), "template_used": rb.template if rb is not None else "generic",
            "detected_template": detected, "required_kpis": template_info(detected)["kpis"],
            "rules": [f"Give at least {MIN_HISTORY} reported years of history (including the last reported year) and "
                      "a value for every forecast year; every KPI needs a source.",
                      f"Segment revenue must add up to reported revenue in the last reported year within "
                      f"{BASE_YEAR_TOLERANCE:.0%}; the gap is shown as a reconciling line.",
                      f"The build replaces top-down growth in every year; a lint note appears when its FY1 revenue "
                      f"differs from the quarter-based estimate by more than {FY1_LINT:.0%}."],
            "templates": [template_info(k) for k in REGISTRY],
            "status": rb.to_dict() if rb is not None else None}


def _segments_reported(res) -> dict:
    """Segment table from the results filings supplied for the company, and what it says about multi-segment."""
    from .valuation import is_multi_segment

    hist = res.segment_history
    ms = res.cfg.get("multi_segment", {})
    det = getattr(res.fin, "segments_detected", None)
    in_list = res.fin.symbol.upper() in {s.upper() for s in ms.get("symbols", [])}
    block = {
        "available": bool(hist),
        "how_to_add": "Segment revenue, results, assets and liabilities are read from the XBRL file of a results "
                      "filing. The exchange listing pages refuse scripts, so the engine does not search for "
                      "filings: open the company's financial results on nseindia.com (Corporate filings > "
                      "Financial results / Integrated filing), copy the XBRL link of the consolidated "
                      "fourth-quarter filing of each of the last three years, and run the draft again with "
                      f"--fetch-filing <url> (repeatable; a downloaded .xml path also works). Files are kept in "
                      f"cache/{res.fin.symbol}/filings/.",
        "detection": ({**det, "in_config_list": in_list, "auto_detect": bool(ms.get("auto_detect")),
                       "treated_as_multi_segment": is_multi_segment(res.fin, res.cfg),
                       "note": "'multi' = two or more segments of at least min_share of gross segment revenue in "
                               "the latest filed year. It reports what the company files under Ind AS 108, not "
                               "that the businesses are in different industries. The model treats a company as "
                               "multi-segment (sum of the parts required) only when it is in config "
                               "multi_segment.symbols, or when multi_segment.auto_detect is on and the sector "
                               "has no template of its own."} if det else None),
        "history": hist.to_dict() if hist else None,
        "notes": list(res.filing_notes) + (list(hist.notes) if hist else []),
    }
    return block


def _pledge_filings(res) -> dict:
    """Shareholding-pattern XBRL filings supplied for the company, and the latest promoter pledge figure."""
    from .filings import latest_pledge

    items = [dict(p) for p in (getattr(res, "pledge_filings", None) or [])]
    items.sort(key=lambda p: (str(p.get("as_of") or ""), str(p.get("file") or "")))
    return {
        "available": bool(items),
        "count": len(items),
        "latest": latest_pledge(items),
        "filings": items,
        "how_to_add": (f"Shareholding-pattern XBRL (.xml) files supplied via --fetch-filing <url_or_path> "
                       f"into cache/{res.fin.symbol}/filings/ pre-fill promoter_pledge in "
                       f"{res.fin.symbol}_analyst_inputs.draft.json."),
    }


def _draft(res) -> dict:
    from .draft_inputs import draft_filename

    name = draft_filename(res.fin.symbol)
    if res.draft_inputs is None:
        why = ("analyst inputs with a revenue build are already supplied" if res.analyst is not None
               and res.analyst.revenue_build else "no sourced segment history (see segments_reported.how_to_add)")
        return {"file": None, "written": False, "reason": f"No draft written: {why}."}
    has_rb = "revenue_build" in res.draft_inputs
    has_pp = "promoter_pledge" in res.draft_inputs
    if has_rb and has_pp:
        what = ("a revenue build with segment revenue history and promoter_pledge copied from the filings "
                "and every forecast empty")
    elif has_rb:
        what = "a revenue build with segment revenue history copied from the filings and every forecast empty"
    else:
        what = "promoter_pledge copied from the shareholding-pattern filing(s)"
    return {"file": name, "written": True,
            "status": res.draft_inputs["_draft"]["status"],
            "how_to_use": f"{name} holds {what}. Complete it, delete 'draft' and '_draft', and save it as "
                          f"{res.fin.symbol}_analyst_inputs.json. The engine never reads the draft file.",
            "todo": res.draft_inputs["_draft"]["todo"],
            "content": res.draft_inputs}


def build_research_pack(res) -> dict:
    from .pipeline import summary_dict

    f, v, fc = res.fin, res.valuation, res.forecast
    L = f.lines
    hist_keys = ("sales", "ebitda", "net_profit", "cfo", "capex", "fcf", "borrowings", "cash", "total_equity",
                 "receivables", "inventory", "trade_payables")
    fc_keys = ("sales", "ebitda", "net_profit", "fcff", "capex", "nwc")
    summ = summary_dict(res)
    pack = {
        "how_to_use": [
            f"1. Read this file. 2. Research {f.name} and write {f.symbol}_narrative.json (schema below) in the output "
            f"folder. 3. Optionally write {f.symbol}_analyst_inputs.json with sourced overrides. 4. Run: python "
            f"generate_equity_report.py --ticker {f.symbol} --render",
            "Start from 'documents' (primary-source links). When 'analyst_inputs_draft.written' is true, a draft "
            "revenue build with sourced segment history is waiting to be completed; it changes nothing until you "
            "confirm it by saving it under the analyst-inputs file name without the draft markers.",
        ],
        "writing_rules": WRITING_RULES,
        "company": {"symbol": f.symbol, "name": f.name, "sector": f.sector, "industry": f.industry,
                    "website": f.website, "bse_code": f.bse_code, "consolidated": f.consolidated,
                    "screener_url": f.source_url},
        "summary": summ,
        "flags_to_answer": [fl.to_dict() for fl in high_flags(res.flags)],
        "all_flags": [fl.to_dict() for fl in res.flags],
        "flag_categories": {
            "model": "Questions the model (terminal value share, DCF vs multiples, bear case above the price). "
                     "Answer by defending or changing the inputs.",
            "company": "Questions the company's earnings quality or governance (cash conversion, receivable days, "
                       "promoter stake, other income, promoter pledge). Answer with the cause, from primary "
                       "sources; a falling promoter stake can be an offer for sale to meet the minimum public "
                       "shareholding or dilution from a share issue.",
            "model_flags": [fl.code for fl in model_flags(res.flags)],
            "company_flags": [fl.code for fl in company_flags(res.flags)],
            "promoter_pledge": "Screener has no pledge figure. Look it up in the exchange shareholding-pattern "
                               "filing and supply promoter_pledge in analyst_inputs.json (with its source); the "
                               "PROMOTER_PLEDGE flag is checked only when it is supplied.",
        },
        "history": {"years": f.year_labels, **{k: L[k] for k in hist_keys}},
        "expense_items": [{"name": it.name, "kind": it.kind, "latest_cr": it.values[-1]} for it in f.expense_items],
        "forecast": {"years": fc.year_labels, **{k: fc.lines[k] for k in fc_keys}},
        "drivers": [{"key": d.key, "label": d.label, "historical": d.historical, "base": d.base, "bull": d.bull,
                     "bear": d.bear, "basis": d.basis, "clamped": d.clamped,
                     "base_per_year": ([res.drivers.value(d.key, "base", t) for t in range(len(fc.years))]
                                       if d.key != "ronic_share" else None)} for d in res.drivers],
        "valuation_detail": {
            "wacc": v.wacc, "ke": v.ke, "beta": v.beta, "beta_raw": v.beta_raw, "g": v.terminal_growth,
            "roic": v.roic, "ronic": v.ronic, "tv_share": v.tv_share, "dcf_value": v.dcf_value,
            "dcf_value_12m": v.dcf_value_12m, "pe_history": v.pe_history, "pe_mean": v.pe_mean, "pe_sd": v.pe_sd,
            "pe_median": v.pe_median, "pe_current": v.pe_current, "pe_target": v.pe_base,
            "pe_excluded_years": v.pe_band.excluded if v.pe_band else [],
            "peers_excluded": dict(v.peer_multiple.excluded) if v.peer_multiple is not None else {},
            "multi_segment_no_sotp": v.multi_segment_open,
            "pe_value": v.pe_value, "peer_ev_ebitda": v.peer_ev_ebitda, "ev_ebitda_value": v.ev_ebitda_value,
            "weights": v.weights, "target": v.target_price, "rating": v.rating,
            "reverse_dcf_growth": v.reverse_dcf_growth,
            "scenarios": {s: sv.__dict__ for s, sv in v.scenarios.items()},
            # dividend discount cross-check (not in the target or the rating; reason set when n/a)
            "ddm": v.ddm.to_dict() if getattr(v, "ddm", None) is not None else None,
        },
        # every health score and component by reported year (Scores sheet); None for lenders
        "scores": summ.get("scores"),
        "monte_carlo": summ["valuation"].get("monte_carlo"),  # stored simulation of the target (None when switched off)
        "consensus": summ["valuation"].get("consensus"),  # model vs street, comparison only (None when no consensus)
        "quarters": {"labels": f.quarter_labels, **f.quarters},
        "shareholding": {"labels": f.shareholding_labels, **f.shareholding},
        # uses of cash from operations by reported year and over the window (engine numbers; cite as tokens)
        "capital_allocation": capital_allocation(res),
        "operating_leverage": {"years": f.year_labels + fc.year_labels, **operating_leverage(res)},
        "peers": res.peers.to_dict() if res.peers else None,
        "technicals": res.technicals.to_dict() if res.technicals else None,
        "tokens": build_tokens(res),
        "narrative_schema": NARRATIVE_SCHEMA,
        "narrative_rules": {
            "thesis_exhibits": THESIS_EXHIBITS,
            "market_share": "One metric for every row (it becomes the exhibit title); shares of the whole market, "
                            "summing to 100% or less (the rest is shown as 'Rest of market').",
            "market_sizing": "Optional. Each market row (level TAM, SAM or SOM) takes base_year / base_value and "
                             "optionally target_year / target_value from sourced industry research, with "
                             "source_ids naming sources[].id; never estimate a market size yourself. base_value > 0; "
                             "target_year after base_year (FY30 or 2030) with target_value > 0. The engine computes "
                             "only the CAGR; the first row's metric becomes the exhibit title.",
            "value_chain": "Optional. At least 2 stages, each {stage, description, company_role: present | partial "
                           "| absent, key_players?}; descriptions cite sources [n] like any other text.",
        },
        "analyst_inputs_schema": ANALYST_SCHEMA,
        "analyst_inputs_rules": {
            "guidance": "Record what management guided (metric, period, value or low / high, unit, date_given, "
                        "source). It changes no number; it is stored with each final render in the history file "
                        "and scored against reported figures later. Metrics the engine reports (revenue_growth, "
                        "ebitda_margin, tax_rate, capex, revenue, ebitda, net_profit) are scoreable; 'other' with "
                        "a label is stored and shown as not scored. 'guidance_scoring' holds the score of every recorded "
                        "entry (met / beaten / missed / not_scored with the reason) and the management track "
                        "record; it never changes the model.",
            "guidance_id": "A driver override may name guidance_id instead of repeating the source. For a "
                           "full-year point value of revenue_growth, ebitda_margin or tax_rate it may also leave "
                           "out 'years' (the guided value is used for that year); for a range, give 'years'.",
            "promoter_pledge": "pledged_share = pledged promoter shares / promoter shares (0-1), as_of, source; "
                               "optionally previous_share and previous_as_of. Changes no number; raises the "
                               "PROMOTER_PLEDGE flag above the limits in config/market.json (checks.company).",
        },
        "analyst_inputs_applied": res.analyst.entries() if res.analyst else [],
        "guidance_recorded": res.analyst.guidance_record() if res.analyst else [],
        "guidance_scoring": getattr(res, "guidance_scoring", None),
        "revenue_build": _revenue_build(res),
        "documents": research_pack_block(res.documents),
        "segments_reported": _segments_reported(res),
        "pledge_filings": _pledge_filings(res),
        "analyst_inputs_draft": _draft(res),
    }
    return _round(pack)


def write_research_pack(res, out: Path) -> Path:
    path = Path(out) / f"{res.fin.symbol}_research_pack.json"
    path.write_text(json.dumps(build_research_pack(res), indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return path
