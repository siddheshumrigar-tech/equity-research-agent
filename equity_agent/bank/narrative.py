"""Narrative rules for a lender: thesis exhibit keys, risk shocks on lender drivers, schema and writing rules.

``equity_agent.narrative`` validates a lender's narrative with the same checks as an industrial one; this module
supplies what differs (tokens come from ``bank.pipeline.lender_tokens``):

* the chart keys a thesis point may name (``LENDER_THESIS_EXHIBITS``)
* the drivers a risk ``shock`` may move and the largest change of each (``shock_drivers``)
* the re-run of the lender model for a shock (``lender_shocked_target``): the driver is pinned in every forecast
  year at its base-case value, the shocked years moved by ``delta``, then the forecast and the three valuation legs
  are recomputed. Every other driver and year keeps its value.
"""
from __future__ import annotations

import copy
from datetime import date
from typing import Dict, List

from ..drivers import Override

# Canonical chart keys a lender thesis point may name in ``exhibit`` (industrial keys such as rev_ebitda, fcf or
# wc_days do not exist for a lender and fail validation).
LENDER_THESIS_EXHIBITS = {
    "nii_profit": "Net interest income and attributable profit",
    "roe": "Return on equity vs the cost of equity",
    "roa_tree": "Return on assets: net interest income, other income and expenses as a share of average assets",
    "asset_growth": "Total assets and year-on-year growth",
    "asset_quality": "Gross and net NPA by quarter (when Screener reports them)",
    "pb_band": "Price to book at each fiscal year-end vs its median, today and the target multiple",
    "leverage": "Leverage (total assets / net worth) against the model's bound",
    "peers_pb_roe": "Peer price to book against return on equity",
    "price": "12-month price vs the Nifty 50",
}

# driver key -> (unit, largest |delta|, note). Units: "pct" fractions (0.002 = 0.2 pp), "x" a multiple.
CORE_SHOCKS = {
    "asset_growth": ("pct", 0.20, "growth in total assets (loan growth with a bank build)"),
    "nii_ratio": ("pct", 0.03, "net interest income / average total assets"),
    "other_income_ratio": ("pct", 0.02, "other income / average total assets"),
    "tax_rate": ("pct", 0.15, "effective tax rate"),
    "dividend_payout": ("pct", 0.50, "dividend payout"),
}
NO_BUILD_SHOCKS = {
    "expense_ratio": ("pct", 0.03, "operating costs and provisions / average total assets (the only place a "
                                   "credit shock can enter the automatic core)"),
}
BUILD_SHOCKS = {
    "cost_to_income": ("pct", 0.20, "operating costs / (net interest income + other income)"),
    "credit_cost": ("pct", 0.05, "provisions / average advances"),
}
SHOCK_LABELS = {"credit_cost": "Credit cost (provisions / average advances)"}


def shock_drivers(res) -> Dict[str, tuple]:
    """The drivers a risk shock may move for this run: key -> (unit, limit, note). With a sourced bank build the
    combined expense ratio is not used, so cost to income and credit cost take its place."""
    extra = BUILD_SHOCKS if res.build is not None else NO_BUILD_SHOCKS
    return {**CORE_SHOCKS, **extra}


def shock_units(res) -> Dict[str, str]:
    return {k: v[0] for k, v in shock_drivers(res).items()}


def shock_limits(res) -> Dict[str, float]:
    return {k: v[1] for k, v in shock_drivers(res).items()}


def shock_label(res, key: str) -> str:
    item = res.drivers.items.get(key)
    return SHOCK_LABELS.get(key) or (item.label if item is not None else key)


def lender_shocked_target(res, driver: str, delta: float, years: List[str]) -> float:
    """12-month target with ``delta`` added to ``driver`` in the given forecast years (labels like 'FY27E')."""
    from .forecast import run_bank_forecast
    from .valuation import compute_bank_valuation

    labels = list(res.forecast.year_labels)
    hit = {labels.index(y) for y in years}
    n = len(labels)
    d2 = copy.deepcopy(res.drivers)
    if driver == "credit_cost":  # a build KPI, not a driver item: moved on a copy of the build
        d2.build.credit_cost = [x + (delta if t in hit else 0.0) for t, x in enumerate(d2.build.credit_cost)]
    else:
        base = [res.drivers.value(driver, "base", t) for t in range(n)]
        old = res.drivers.overrides.get(driver, {})
        d2.overrides[driver] = {t: Override(base[t] + (delta if t in hit else 0.0),
                                            old[t].source if t in old else "risk shock",
                                            old[t].kind if t in old else "analyst") for t in range(n)}
    fc = run_bank_forecast(res.fin, d2, res.forecast.scenario, n)
    v = compute_bank_valuation(res.fin, d2, fc, res.market, res.cfg, peers=res.peers, group=res.group,
                               terminal_growth=res.analyst.terminal_growth if res.analyst else None,
                               valuation_date=date.fromisoformat(res.valuation.valuation_date),
                               compute_extras=False)
    return v.target_price


def lender_narrative_schema() -> dict:
    """``narrative.SCHEMA_EXAMPLE`` with the lender's exhibit keys and a lender risk shock."""
    from ..narrative import SCHEMA_EXAMPLE

    schema = copy.deepcopy(SCHEMA_EXAMPLE)
    schema["thesis_points"] = [
        {"title": "Short claim", "text": "Two to four sentences of evidence specific to this lender [1]. Model "
                                         "numbers as tokens: net interest income {{net_interest_income_latest}} in "
                                         "{{latest_fy}}, ROE {{roe}}.",
         "exhibit": "optional chart key: " + " | ".join(LENDER_THESIS_EXHIBITS)}]
    schema["market_share"] = [{"company": "Peer or self", "share": 0.12,
                               "metric": "Share of system advances, FY26", "source_ids": [1]}]
    schema["risks"] = [
        {"risk": "Name", "impact": "What happens [n]", "mitigant": "...",
         "shock": {"driver": "expense_ratio", "delta": 0.003, "years": ["FY27E", "FY28E"]}},
        {"risk": "Name", "impact": "What happens [n]", "mitigant": "...", "impact_on_tp_pct": -0.10}]
    return schema


LENDER_WRITING_RULES_EXTRA = [
    "Lender: the model forecasts total assets, net interest income, other income and one combined expense ratio "
    "(operating costs and provisions together), and values the lender on residual income, its own price-to-book "
    "history and P/E. There is no revenue, EBITDA, free cash flow, DCF or EV/EBITDA: the tokens and exhibit keys "
    "of an industrial report do not exist here (the lists in 'tokens' and 'narrative_rules.thesis_exhibits' are "
    "complete).",
    "Advances, deposits mix (CASA), capital adequacy, slippages, credit cost and cost to income are NOT reported "
    "by Screener in a usable form: quote them from the lender's filings with a citation marker, or supply them "
    "with sources as a bank_build in analyst_inputs.json (see 'analyst_inputs_schema').",
    "Risks for a lender: a 'shock' names one of 'narrative_rules.risk_shock_drivers' (delta as a fraction of "
    "average assets for the ratios: 0.003 = 0.3% of average total assets; the limits are listed there). Without a "
    "bank build a credit shock goes through expense_ratio; with one, through credit_cost or cost_to_income.",
]
