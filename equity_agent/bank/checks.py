"""Credibility flags for a lender: the model family and the company family, as for industrial companies.

High severity only when a condition is persistent or severe, because every high flag needs a written answer
from the host agent. A rule that cannot be measured on the reported data raises nothing. Thresholds:
``config/market.json`` -> ``bank.checks``, ``bank.leverage``, ``bank.pb`` and the shared ``checks`` block.
"""
from __future__ import annotations

from datetime import date
from typing import List, Optional

from ..checks import COMPANY, HIGH, LOW, MEDIUM, Flag, _pledge, _promoter_stake, plural
from ..config import with_defaults
from ..market_data import trading_days_between


def leverage_bound(fin, cfg: dict) -> dict:
    """Upper bound on forecast leverage (total assets / net worth): the lower of the company's own highest
    year-end leverage of the last years + headroom and the absolute ceiling for its kind."""
    lv = cfg["bank"]["leverage"]
    L = fin.lines
    n = min(int(lv["years"]), fin.n)
    hist = [a / e for a, e in zip(L["total_assets"][-n:], L["total_equity"][-n:]) if e > 0]
    own = max(hist) * (1 + float(lv["headroom"]))
    ceiling = float(lv["ceiling"][fin.kind])
    return {"own_max": max(hist), "own_bound": own, "ceiling": ceiling, "bound": min(own, ceiling),
            "latest": hist[-1], "years": n}


def _leverage(fin, forecast, cfg: dict) -> Optional[Flag]:
    b = leverage_bound(fin, cfg)
    F = forecast.lines
    over = [(lab, lev, ta / b["bound"] - eq) for lab, lev, ta, eq in
            zip(forecast.year_labels, F["leverage"], F["total_assets"], F["total_equity"]) if lev > b["bound"]]
    if not over:
        return None
    lab, lev, short = over[-1]
    sev = HIGH if max(x[1] for x in over) > b["ceiling"] else MEDIUM
    return Flag("FORECAST_LEVERAGE", sev,
                f"Forecast leverage (total assets / net worth) rises from {b['latest']:.1f}x to {lev:.1f}x in {lab}, "
                f"above the bound of {b['bound']:.1f}x (own {b['years']}-year high {b['own_max']:.1f}x + headroom, "
                f"ceiling {b['ceiling']:.0f}x) from {over[0][0]}. The forecast issues no new equity: holding the "
                f"bound would need about Rs {short:,.0f} Cr more net worth by {lab}, so the growth assumed needs "
                "equity the company does not have, or returns that are too high on the equity it has.", lev)


def _ri_vs_multiples(val, c: dict) -> Optional[Flag]:
    rel = [v for v in (val.pb_value, val.pe_value) if v is not None]
    if not rel:
        return None
    rel_v, ri = sum(rel) / len(rel), val.ri_value_12m
    if ri <= 0:
        return Flag("RI_MULTIPLES_DIVERGENCE", HIGH,
                    f"The residual-income value is not positive (Rs {ri:,.0f}) while the multiples give Rs "
                    f"{rel_v:,.0f}: forecast returns are far below the cost of equity.", None)
    ratio = max(ri, rel_v) / min(ri, rel_v)
    if ratio <= c["ri_multiples_ratio_max"]:
        return None
    return Flag("RI_MULTIPLES_DIVERGENCE", HIGH,
                f"Residual-income value Rs {ri:,.0f} and the average of the price-to-book and P/E values Rs "
                f"{rel_v:,.0f} differ {ratio:.1f}x (limit {c['ri_multiples_ratio_max']:.1f}x): the market pays for "
                "returns above the cost of equity for longer, or at a lower cost of equity, than the model assumes "
                "(or the reverse).", ratio)


def gross_npa_series(fin):
    """(labels, values) of the latest unbroken run of quarters with a reported gross NPA %, in order."""
    vals = list(fin.quarters.get("gross_npa") or [])
    labels = list(fin.quarter_labels[:len(vals)])
    while vals and vals[-1] is None:
        vals.pop(), labels.pop()
    start = len(vals)
    while start > 0 and vals[start - 1] is not None:
        start -= 1
    return labels[start:], vals[start:]


def _gross_npa(fin, c: dict) -> Optional[Flag]:
    """Gross NPA % rising over the last 4-8 quarters. Needs the latest quarter and the one four quarters earlier."""
    labels, vals = gross_npa_series(fin)
    k = int(c["npa_min_quarters"])
    if len(vals) < k + 1:
        return None
    now, ago = vals[-1], vals[-1 - k]
    window = vals[-int(c["npa_quarters"]) - 1:]
    low = min(window)
    low_lab = labels[len(vals) - len(window) + window.index(low)]
    run = 0
    for i in range(len(vals) - 1, 0, -1):
        if vals[i] > vals[i - 1]:
            run += 1
        else:
            break
    run_rise = vals[-1] - vals[-1 - run] if run else 0.0
    rise = now - ago
    severe = now - low >= c["npa_rise_high_pp"]
    persistent = run >= int(c["npa_rising_quarters_high"]) and run_rise >= c["npa_rise_pp"]
    if not (rise >= c["npa_rise_pp"] or severe or persistent):
        return None
    parts = [f"Gross NPA is {now:.2f}% of advances in {labels[-1]} against {ago:.2f}% in {labels[-1 - k]} "
             f"({rise:+.2f} points) and a low of {low:.2f}% in {low_lab} over the last {len(window)} quarters"]
    if run >= 2:
        parts.append(f"it has risen in {plural(run, 'consecutive quarter')}")
    return Flag("GROSS_NPA_RISING", HIGH if severe or persistent else MEDIUM,
                "; ".join(parts) + ". Check slippages, write-offs and the segments behind the rise; the automatic "
                "forecast cannot show a credit cycle except through the combined expense ratio.", rise, COMPANY)


def _roe_below_coe(fin, forecast, val, c: dict) -> Optional[Flag]:
    """ROE below the cost of equity while the share trades above book value."""
    pb = val.pb_current if val.group is None else (fin.market_cap / val.book_current_cr if val.book_current_cr
                                                   else None)
    if pb is None or pb <= 1.0:
        return None
    L, n = fin.lines, int(c["roe_below_coe_years"])
    eq, pr = L["total_equity"], L["profit_attributable"]
    hist = [pr[k] / ((eq[k] + eq[k - 1]) / 2) for k in range(max(1, fin.n - n), fin.n)]
    ke = val.ke_base
    if not hist or hist[-1] >= ke:
        return None
    ahead = forecast.lines["roe"][:2]
    persistent = len(hist) >= n and all(x < ke for x in hist) and all(x < ke for x in ahead)
    y = [lab.rstrip("A") for lab in fin.year_labels[-len(hist):]]
    return Flag("ROE_BELOW_COE_PREMIUM", HIGH if persistent else MEDIUM,
                f"Return on equity was {', '.join(f'{x:.1%} in {lab}' for lab, x in zip(y, hist))}, below the cost of "
                f"equity of {ke:.1%}, while the share trades at {pb:.2f}x book value. A premium to book needs returns "
                f"above the cost of equity; the forecast has {ahead[0]:.1%} and {ahead[1]:.1%} for the next two "
                "years. Check what the market expects to change (credit costs, margins, capital).", hist[-1], COMPANY)


_ANCHOR_RATIO_LABELS = {
    "nii_ratio": "net interest income / average assets",
    "other_income_ratio": "other income / average assets",
    "expense_ratio": "expenses incl. provisions / average assets",
}


def _anchor_vs_recent(an, bc: dict) -> Optional[Flag]:
    """Check each individual ratio anchor (nii_ratio, other_income_ratio, expense_ratio) and combined pre-tax ROA
    against the recent 3-year average so offsetting regime shifts cannot hide."""
    if an is None:
        return None
    r_rel_med = float(bc.get("anchor_ratio_gap_max", 0.25))
    r_abs_med = float(bc.get("anchor_ratio_gap_abs_min", 0.0035))
    r_rel_hi = float(bc.get("anchor_ratio_gap_high", 0.40))
    r_abs_hi = float(bc.get("anchor_ratio_gap_abs_high", 0.0075))
    c_rel_med = float(bc.get("anchor_gap_max", 0.25))
    c_rel_hi = float(bc.get("anchor_gap_high", 0.50))
    c_abs_hi = float(bc.get("anchor_gap_abs_high", 0.0050))

    ratio_hits = []
    for k in ("nii_ratio", "other_income_ratio", "expense_ratio"):
        m, r = an.median[k], an.recent[k]
        if abs(r) <= 1e-9:
            continue
        rel = m / r - 1
        abs_g = abs(m - r)
        is_hi = abs(rel) >= r_rel_hi and abs_g >= r_abs_hi
        is_med = abs(rel) >= r_rel_med and abs_g >= r_abs_med
        if is_hi or is_med:
            ratio_hits.append((k, m, r, rel, abs_g, HIGH if is_hi else MEDIUM))

    m_roa, r_roa = an.roa_pre_tax_anchor, an.roa_pre_tax_recent
    roa_gap = (m_roa / r_roa - 1) if r_roa > 0 else None
    roa_abs = abs(m_roa - r_roa)
    roa_hi = roa_gap is not None and abs(roa_gap) >= c_rel_hi and roa_abs >= c_abs_hi
    roa_med = roa_gap is not None and abs(roa_gap) > c_rel_med

    if not ratio_hits and not roa_med and not roa_hi:
        return None

    sev = HIGH if (roa_hi or any(h[5] == HIGH for h in ratio_hits)) else MEDIUM
    parts = []
    if ratio_hits:
        details = [f"{_ANCHOR_RATIO_LABELS[k]} ({k}) {m:.2%} vs {r:.2%} recent ({rel:+.0%})"
                   for k, m, r, rel, _a, _s in ratio_hits]
        parts.append(f"The {an.years[0]}-{an.years[-1]} median anchors diverge from the last three years on "
                     + "; ".join(details))
    if roa_med or roa_hi or not ratio_hits:
        parts.append(f"combined pre-tax return on assets at the {an.years[0]}-{an.years[-1]} medians is "
                     f"{m_roa:.2%}, {roa_gap:+.0%} against {r_roa:.2%} over the last three years")
    if ratio_hits:
        metric = max(ratio_hits, key=lambda h: abs(h[3]))[3]
    else:
        metric = roa_gap
    msg = "; ".join(parts)
    msg = msg[0].upper() + msg[1:] + (". The anchor window mixes regimes (a merger, a change of consolidation or a "
                                      "credit cycle); the forecast glides toward those medians by year 5.")
    return Flag("ANCHOR_VS_RECENT", sev, msg, metric)


_LENDER_METHOD_NAMES = {
    "residual_income": "The residual-income value",
    "pb": "The price-to-book value",
    "pe": "The P/E value",
}


def run_bank_checks(fin, drivers, forecast, val, md, cfg: Optional[dict] = None, peers=None, snapshot=None,
                    analyst=None, detection=None, valuation_date: Optional[date] = None,
                    consensus: Optional[dict] = None) -> List[Flag]:
    """Model flags, then the company flags. ``detection``: ``bank.build.GroupDetection``."""
    cfg = with_defaults(cfg)
    c, bc = cfg["checks"], cfg["bank"]["checks"]
    flags: List[Flag] = []
    vdate = valuation_date or date.fromisoformat(val.valuation_date)
    add = lambda f: flags.append(f) if f is not None else None

    add(_ri_vs_multiples(val, bc))
    if abs(val.upside) > c["upside_abs_max"]:
        flags.append(Flag("EXTREME_UPSIDE", HIGH,
                          f"Target implies {val.upside:+.0%} from the current price (limit "
                          f"+/-{c['upside_abs_max']:.0%}); check what the market is pricing in before publishing.",
                          val.upside))
    sv = val.scenarios or {}
    bear, base, bull = sv.get("bear"), sv.get("base"), sv.get("bull")
    if bear is not None and base is not None and bull is not None:
        if not bear.target <= base.target <= bull.target:
            flags.append(Flag("SCENARIO_ORDER", HIGH,
                              f"Scenario values are out of order: bear Rs {bear.target:,.0f}, base Rs "
                              f"{base.target:,.0f}, bull Rs {bull.target:,.0f}. The bear case must not be above the "
                              "base case, nor the base case above the bull case; check the drivers behind it.",
                              None))
        if val.price and bear.target > val.price:
            flags.append(Flag("BEAR_ABOVE_PRICE", HIGH,
                              f"The bear-case value Rs {bear.target:,.0f} is above the current price Rs "
                              f"{val.price:,.0f} ({bear.target / val.price - 1:+.0%}); the bear case shows no "
                              "downside, so either the stress is too mild or the market prices a risk the model "
                              "leaves out.", bear.target / val.price - 1))
    add(_leverage(fin, forecast, cfg))
    if detection is not None and detection.detected and val.group is None:
        flags.append(Flag("BANK_GROUP_NO_SOTP", HIGH,
                          f"Consolidated attributable profit ({detection.year}: Rs {detection.consolidated_profit:,.0f} "
                          f"Cr) is {detection.excess:.1%} above standalone (Rs {detection.standalone_profit:,.0f} Cr; "
                          f"limit {detection.threshold:.1%}): the subsidiaries are a material part of the group. "
                          "No sourced sum-of-the-parts is supplied, so the group is valued on consolidated figures "
                          "with one set of lender multiples; supply bank_group in analyst_inputs.json (stakes, "
                          "values, holding-company discount, investment at cost, subsidiary dividends).",
                          detection.excess))
    if drivers.build is None:
        flags.append(Flag("LENDER_CORE_FORECAST", MEDIUM,
                          "Automatic core forecast: Screener does not separate provisions from operating costs, so "
                          "credit costs are inside one combined expense ratio. It understates a credit shock, "
                          "because good years for operating costs can hide bad years for provisions; the bear case "
                          "uses the 75th percentile of the company's own 10 years. A sourced bank build (advances, "
                          "NIM, cost to income, credit cost) replaces it.", None))
    add(_anchor_vs_recent(drivers.bank_anchors, bc))
    for method, why in (getattr(val, "excluded_methods", None) or {}).items():
        # residual income is the intrinsic leg (high: the target then rests on multiples alone); multiples are medium
        flags.append(Flag("METHOD_NOT_MEANINGFUL", HIGH if method == "residual_income" else MEDIUM,
                          f"{_LENDER_METHOD_NAMES.get(method, method)} is left out of the target because {why}; its "
                          "weight is spread over the methods that remain"
                          + (", so the target rests on multiples of near-term book value and earnings alone."
                             if method == "residual_income" else "."), None))
    pc = val.peer_check
    if pc is None or pc.get("roe_adjusted_peer_pb") is None:
        flags.append(Flag("LENDER_PEERS_MISSING", LOW, "No peer price-to-book and ROE available; the price-to-book "
                          "leg has no peer cross-check.", None))
    elif pc["ratio"] is not None and not 1 / pc["ratio_max"] <= pc["ratio"] <= pc["ratio_max"]:
        flags.append(Flag("PB_PEER_DIVERGENCE", MEDIUM,
                          f"The price-to-book multiple from the company's own history ({pc['company_pb_base']:.2f}x) "
                          f"is {pc['ratio']:.2f}x the peer median adjusted for ROE ({pc['roe_adjusted_peer_pb']:.2f}x "
                          f"= peer P/B {pc['peer_median_pb']:.2f}x x company ROE {pc['company_roe']:.1%} / peer ROE "
                          f"{pc['peer_median_roe']:.1%}; limit {pc['ratio_max']:.1f}x either way). The cross-check "
                          "is information only: the target does not use the peer figure.", pc["ratio"]))
    for d in drivers:
        if d.clamped:
            flags.append(Flag("DRIVER_CLAMPED", MEDIUM,
                              f"{d.label}: historical value {d.raw:.4f} was outside the allowed range and clamped "
                              f"to {d.base:.4f}.", d.raw))
    as_of = cfg.get("as_of")
    if as_of:
        age = (vdate - date.fromisoformat(as_of)).days
        if age > c["stale_days"]:
            flags.append(Flag("STALE_MARKET_INPUTS", MEDIUM,
                              f"config/market.json (risk-free rate, ERP) is {age} days old (limit {c['stale_days']}).",
                              float(age)))
    if snapshot is not None and snapshot.price_date:
        lag = trading_days_between(date.fromisoformat(snapshot.price_date), vdate)
        if lag > c.get("price_lag_days", 3):
            flags.append(Flag("PRICE_DATE_LAG", MEDIUM,
                              f"The price ({snapshot.price_source}) is from {snapshot.price_date_text}, {lag} trading "
                              f"days before the report date {vdate:%d %b %Y} (limit {c.get('price_lag_days', 3)}); "
                              "upside, multiples and the rating are at that price.", float(lag)))
    if md is None or md.beta_raw is None:
        flags.append(Flag("BETA_DEFAULT", LOW, "No price history for a regression beta; default beta used.", None))
    if consensus is not None:
        from .consensus import lender_gap_flag

        add(lender_gap_flag(consensus, cfg))
    # ---- company family ---------------------------------------------------- #
    q = c["company"]
    for f in (_roe_below_coe(fin, forecast, val, bc), _gross_npa(fin, bc), _promoter_stake(fin, q),
              _pledge(analyst, q)):
        add(f)
    return flags
