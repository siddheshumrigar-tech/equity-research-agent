"""Credibility checks on the model output, and quality checks on the company.

Each check returns a ``Flag``. High-severity flags are printed on the PDF valuation
page and in the research pack, and ``narrative.json`` must answer every one of them
in ``flag_responses`` before ``--render`` produces a final report.

Two families (``Flag.category``):

* ``model``: the flag questions the model (terminal value share, bear case above the price, ...).
* ``company``: the flag questions the company's earnings quality or governance (cash conversion, receivable
  days, promoter stake, other income, promoter pledge). Rules and thresholds: ``company_checks`` and
  ``config/market.json`` -> ``checks.company``. These are for non-financial companies. A rule that cannot be
  measured on the reported data raises nothing (never a guess). The composite financial-health scores of
  ``scores.py`` add six company flags (``score_flags``: Altman distress, Beneish manipulation, Ohlson distress,
  high accruals, Montier C-Score, weak Piotroski F-Score) on the published zone cut-offs in config ``scores``:
  medium on the latest year, high when persistent (``checks.company.score_flag_years``) or severe; industrial
  pipeline only (``run_checks(..., scores=...)``).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from typing import List, Optional

from .config import with_defaults
from .market_data import trading_days_between

HIGH, MEDIUM, LOW = "high", "medium", "low"

# reader-facing title of every flag code (PDF, workbook, research pack)
FLAG_TITLES = {
    "TV_SHARE_HIGH": "Terminal value dominates the DCF",
    "DCF_RELATIVE_DIVERGENCE": "DCF and multiples disagree",
    "EXTREME_UPSIDE": "Target far from the price",
    "NEGATIVE_FCFF": "Free cash flow turns negative",
    "ROIC_CAPPED": "Returns capped in the DCF",
    "BEAR_ABOVE_PRICE": "Bear case above the price",
    "REVERSE_DCF_UNREACHABLE": "No growth rate reaches the price",
    "DRIVER_CLAMPED": "Driver clamped to its allowed range",
    "STALE_MARKET_INPUTS": "Market inputs out of date",
    "DAMODARAN_STALE": "Damodaran risk-premium table due for check",
    "YTD_GROWTH_GAP": "Year-to-date growth differs from the forecast",
    "FY1E_BELOW_TTM": "First forecast year below trailing revenue",
    "IMPLIED_REMAINING_DECLINE": "Forecast implies a decline in the remaining quarters",
    "PRICE_DATE_LAG": "Price older than the report date",
    "MULTI_SEGMENT_NO_SOTP": "Multi-segment company without a sum of the parts",
    "BETA_DEFAULT": "Default beta used",
    "PEERS_MISSING": "No peer multiples",
    "METHOD_NOT_MEANINGFUL": "Valuation method left out: value not positive",
    "CAPEX_STEP_UP": "Forecast capex far above recent capex",
    "CONSENSUS_GAP": "Model target far from consensus",
    # company family (earnings quality and governance)
    "CASH_CONVERSION_WEAK": "Weak cash conversion",
    "RECEIVABLES_STRETCHING": "Receivable days stretching",
    "PROMOTER_STAKE_FALLING": "Promoter stake falling",
    "OTHER_INCOME_DEPENDENCE": "Profit depends on other income",
    "PROMOTER_PLEDGE": "Promoter shares pledged",
    # company family: composite financial-health scores (scores.py)
    "ALTMAN_DISTRESS": "Altman Z-Score in the distress zone",
    "BENEISH_MANIPULATION": "Beneish M-Score above the manipulation cut-off",
    "OHLSON_DISTRESS": "Ohlson O-Score: high bankruptcy probability",
    "ACCRUALS_HIGH": "High accruals (Sloan ratio)",
    "MONTIER_CSCORE_HIGH": "Montier C-Score warns of earnings manipulation",
    "PIOTROSKI_WEAK": "Weak Piotroski F-Score",
    # lenders (bank/checks.py)
    "RI_MULTIPLES_DIVERGENCE": "Residual income and multiples disagree",
    "SCENARIO_ORDER": "Scenario values out of order",
    "FORECAST_LEVERAGE": "Forecast needs equity the company does not have",
    "BANK_GROUP_NO_SOTP": "Bank group without a sum of the parts",
    "LENDER_CORE_FORECAST": "Automatic core forecast: credit costs not separated",
    "ANCHOR_VS_RECENT": "Long-run anchors differ from recent returns",
    "LENDER_PEERS_MISSING": "No peer price to book",
    "PB_PEER_DIVERGENCE": "Own price to book far from ROE-adjusted peers",
    "ROE_BELOW_COE_PREMIUM": "ROE below the cost of equity at a premium to book",
    "GROSS_NPA_RISING": "Gross NPA rising",
}

MODEL, COMPANY = "model", "company"
CATEGORY_TITLES = {MODEL: "Model credibility flags", COMPANY: "Company quality and governance flags"}
COMPANY_CODES = ("CASH_CONVERSION_WEAK", "RECEIVABLES_STRETCHING", "PROMOTER_STAKE_FALLING",
                 "OTHER_INCOME_DEPENDENCE", "PROMOTER_PLEDGE", "ROE_BELOW_COE_PREMIUM", "GROSS_NPA_RISING",
                 "ALTMAN_DISTRESS", "BENEISH_MANIPULATION", "OHLSON_DISTRESS", "ACCRUALS_HIGH",
                 "MONTIER_CSCORE_HIGH", "PIOTROSKI_WEAK")


def flag_title(code: str) -> str:
    return FLAG_TITLES.get(code, code.replace("_", " ").capitalize())


def plural(n: int, word: str, many: Optional[str] = None) -> str:
    """'1 quarter', '2 quarters'."""
    return f"{n} {word if n == 1 else (many or word + 's')}"


@dataclass
class Flag:
    code: str
    severity: str
    message: str
    metric: Optional[float] = None
    category: str = MODEL  # "model": questions the model; "company": questions the company (quality, governance)

    @property
    def title(self) -> str:
        return flag_title(self.code)

    def to_dict(self) -> dict:
        return dict(asdict(self), title=self.title, category_title=CATEGORY_TITLES.get(self.category, self.category))


_METHOD_NAMES = {"dcf": "The DCF", "pe": "The P/E value", "ev_ebitda": "The EV/EBITDA value"}


def capex_step_up(fin, drivers, cfg: dict) -> Optional[Flag]:
    """Medium: a base-case forecast year's capex is more than ``checks.capex_step_multiple`` x the average capex of
    the last 3 reported years and no sourced ``non_capex_growth`` input is given. Growth capex applies the
    sales-to-capital ratio to all revenue growth, so acquired or price-driven growth overstates it."""
    from .model_engine import run_forecast

    mult = float(cfg["checks"].get("capex_step_multiple", 3.0))
    hist = [abs(x) for x in fin.lines["capex"][-3:]]
    avg = sum(hist) / len(hist) if hist else 0.0
    if avg <= 0 or drivers.overrides.get("non_capex_growth"):
        return None
    fc = run_forecast(fin, drivers, "base", int(cfg.get("forecast_years", 5)))
    for t, capex in enumerate(fc.lines["capex"]):
        if capex > mult * avg:
            g = drivers.value("sales_growth", "base", t)
            return Flag("CAPEX_STEP_UP", MEDIUM,
                        f"{fc.year_labels[t]} capex Rs {capex:,.0f} Cr is {capex / avg:.1f}x the average of the last "
                        f"{len(hist)} reported years (Rs {avg:,.0f} Cr; limit {mult:.1f}x), on revenue growth of "
                        f"{g:.1%}: growth capex applies the sales-to-capital ratio to all of that growth. If part "
                        "of it is acquired (deal already paid for) or price-driven, give a sourced "
                        "non_capex_growth input for the year; otherwise say why capacity must grow this fast.",
                        capex / avg)
    return None


def relative_value(val) -> Optional[float]:
    vals = [v for v in (val.pe_value, val.ev_ebitda_value) if v is not None]
    return sum(vals) / len(vals) if vals else None


def run_checks(fin, drivers, val, md, cfg: Optional[dict] = None, valuation_date: Optional[date] = None,
               peers=None, snapshot=None, analyst=None, scores=None) -> List[Flag]:
    """Model flags, then the company flags (``company_checks``, then ``score_flags`` when ``scores``, a
    ``scores.HealthScores``, is given). ``analyst`` supplies the sourced promoter pledge."""
    cfg = with_defaults(cfg)
    c = cfg["checks"]
    flags: List[Flag] = []
    vdate = valuation_date or date.fromisoformat(val.valuation_date)

    if val.tv_share > c["tv_share_max"]:
        flags.append(Flag("TV_SHARE_HIGH", HIGH,
                          f"Terminal value is {val.tv_share:.0%} of enterprise value (limit {c['tv_share_max']:.0%}); "
                          "the DCF rests on long-run assumptions (g, RONIC).", val.tv_share))
    rel = relative_value(val)
    dcf = val.dcf_value_12m
    if rel is not None:
        if dcf <= 0 or rel <= 0:
            flags.append(Flag("DCF_RELATIVE_DIVERGENCE", HIGH,
                              f"DCF value ({dcf:,.0f}) and relative value ({rel:,.0f}) have different signs.", None))
        else:
            ratio = max(dcf, rel) / min(dcf, rel)
            if ratio > c["dcf_relative_ratio_max"]:
                flags.append(Flag("DCF_RELATIVE_DIVERGENCE", HIGH,
                                  f"DCF value Rs {dcf:,.0f} and relative value Rs {rel:,.0f} differ {ratio:.1f}x "
                                  f"(limit {c['dcf_relative_ratio_max']:.1f}x); the methods disagree on what the "
                                  "business is worth.", ratio))
    if abs(val.upside) > c["upside_abs_max"]:
        flags.append(Flag("EXTREME_UPSIDE", HIGH,
                          f"Target implies {val.upside:+.0%} from the current price (limit +/-{c['upside_abs_max']:.0%}); "
                          "check what the market is pricing in before publishing.", val.upside))
    if val.fcff and (val.fcff[-1] <= 0 or val.fcff[len(val.fcff) // 2 - 1] <= 0):
        flags.append(Flag("NEGATIVE_FCFF", HIGH, "Final explicit or fade-year free cash flow is negative; the DCF is "
                          "not meaningful without a view on when investment pays back.", val.fcff[-1]))
    roic_capped, ronic_capped = getattr(val, "roic_capped", False), getattr(val, "ronic_capped", False)
    if roic_capped or ronic_capped:
        parts = []
        if roic_capped:
            parts.append(f"current ROIC {val.roic_raw:.0%} is above the {cfg.get('roic_cap', 1.0):.0%} cap, so the "
                         f"DCF uses {val.roic:.0%}")
        if ronic_capped:
            parts.append(f"the terminal RONIC rule gives more than the {cfg.get('ronic_cap', 1.0):.0%} cap, so the "
                         f"terminal value uses {val.ronic:.0%}")
        flags.append(Flag("ROIC_CAPPED", MEDIUM, "Returns capped: " + "; ".join(parts) + ". The terminal value "
                          "depends on how long the returns on new capital last.", val.roic_raw))
    bear = (getattr(val, "scenarios", None) or {}).get("bear")
    if bear is not None and val.price and bear.target > val.price:
        flags.append(Flag("BEAR_ABOVE_PRICE", HIGH,
                          f"The bear-case value Rs {bear.target:,.0f} is above the current price Rs {val.price:,.0f} "
                          f"({bear.target / val.price - 1:+.0%}); the bear case shows no downside, so either the stress "
                          "is too mild or the market prices a risk the model leaves out.", bear.target / val.price - 1))
    if val.reverse_dcf_growth is None:
        flags.append(Flag("REVERSE_DCF_UNREACHABLE", MEDIUM,
                          "No 5-year revenue growth between -30% and +80% (other drivers unchanged) makes the DCF equal "
                          "the market price; the market prices margins, returns or a discount rate outside the model.",
                          None))
    for d in drivers:
        if d.clamped:
            flags.append(Flag("DRIVER_CLAMPED", MEDIUM,
                              f"{d.label}: historical value {d.raw:.4f} was outside the allowed range and clamped to "
                              f"{d.clamp_value if d.clamp_value is not None else d.base:.4f}.", d.raw))
    as_of = cfg.get("as_of")
    if as_of:
        age = (vdate - date.fromisoformat(as_of)).days
        if age > c["stale_days"]:
            flags.append(Flag("STALE_MARKET_INPUTS", MEDIUM,
                              f"config/market.json (risk-free rate, ERP) is {age} days old (limit {c['stale_days']}).",
                              float(age)))
    n_q, ytd = fin.ytd_growth("sales")
    if ytd is not None:
        g1 = drivers.value("sales_growth", "base", 0)
        gap = ytd - g1
        if abs(gap) > c["ytd_gap_pp"]:
            flags.append(Flag("YTD_GROWTH_GAP", MEDIUM,
                              f"Revenue grew {ytd:+.1%} in the {plural(n_q, 'reported quarter')} of "
                              f"FY{(fin.years[-1] + 1) % 100:02d} "
                              f"vs {g1:+.1%} forecast for the year ({gap * 100:+.1f} pp).", gap))
    flags += _fy1_flags(fin, drivers, c)
    if snapshot is not None and snapshot.price_date:
        lag = trading_days_between(date.fromisoformat(snapshot.price_date), vdate)
        if lag > c.get("price_lag_days", 3):
            flags.append(Flag("PRICE_DATE_LAG", MEDIUM,
                              f"The price ({snapshot.price_source}) is from {snapshot.price_date_text}, {lag} trading "
                              f"days before the report date {vdate:%d %b %Y} (limit {c.get('price_lag_days', 3)}); "
                              "upside, multiples and the rating are at that price.", float(lag)))
    if getattr(val, "multi_segment_open", False):
        tail = ("the peer EV/EBITDA weight is 0 until a sourced sum-of-the-parts is supplied" if val.ev_weight_zeroed
                else "the analyst-selected peer set is used, but a sourced sum-of-the-parts is still needed")
        flags.append(Flag("MULTI_SEGMENT_NO_SOTP", HIGH,
                          "The company reports segments in different industries and no sum-of-the-parts is "
                          f"supplied; a single-industry peer multiple does not value it, so {tail}.", None))
    step = capex_step_up(fin, drivers, cfg)
    if step is not None:
        flags.append(step)
    for method, why in (getattr(val, "excluded_methods", None) or {}).items():
        # the DCF is the main leg (high: the target then rests on multiples alone); a multiple leg is medium
        flags.append(Flag("METHOD_NOT_MEANINGFUL", HIGH if method == "dcf" else MEDIUM,
                          f"{_METHOD_NAMES.get(method, method)} is left out of the target because {why}; its weight "
                          "is spread over the methods that remain"
                          + (", so the target rests on multiples of near-term earnings alone." if method == "dcf"
                             else "."), None))
    if md is None or md.beta_raw is None:
        flags.append(Flag("BETA_DEFAULT", LOW, "No price history for a regression beta; default beta used.", None))
    if val.peer_ev_ebitda is None:
        flags.append(Flag("PEERS_MISSING", LOW, "No peer EV/EBITDA available; target uses the other methods.", None))
    from .market_refresh import damodaran_note

    note = damodaran_note(cfg, today=vdate)
    if note:
        flags.append(Flag("DAMODARAN_STALE", LOW, note, None))
    return (flags + company_checks(fin, cfg, analyst=analyst)
            + (score_flags(scores, cfg) if scores is not None else []))


# --------------------------------------------------------------------------- #
# Company family: earnings quality and governance
# --------------------------------------------------------------------------- #
def _pct(x: float, d: int = 0) -> str:
    """Percentage without a negative zero."""
    t = f"{x:.{d}%}"
    return t.lstrip("-") if float(t.rstrip("%")) == 0 else t


def _pp(x: float) -> str:
    """Percentage points to two decimals, without a negative zero."""
    t = f"{x:.2f}"
    return t.lstrip("-") if float(t) == 0 else t


def _cash_conversion(fin, q: dict) -> Optional[Flag]:
    """CFO / EBITDA below the floor in most of the last years. Needs every year of the window with a reported cash
    flow statement and a positive EBITDA; otherwise the ratio is not measurable and nothing is raised."""
    n = int(q["cash_conversion_years"])
    L = fin.lines
    if fin.n < n:
        return None
    cfo, ebitda = L["cfo"][-n:], L["ebitda"][-n:]
    reported = [any(L[k][i] for k in ("cfo", "cfi", "cff")) for i in range(fin.n - n, fin.n)]
    if not all(reported) or any(e is None or e <= 0 for e in ebitda) or any(c is None for c in cfo):
        return None
    ratios = [c / e for c, e in zip(cfo, ebitda)]
    floor = q["cash_conversion_min"]
    weak = [lab for lab, x in zip(fin.year_labels[-n:], ratios) if x < floor]
    if len(weak) < int(q["cash_conversion_weak_years"]):
        return None
    cum = sum(cfo) / sum(ebitda)
    sev = HIGH if len(weak) >= int(q["cash_conversion_high_weak_years"]) or cum < q["cash_conversion_high_cumulative"] \
        else MEDIUM
    return Flag("CASH_CONVERSION_WEAK", sev,
                f"Cash from operations was below {_pct(floor)} of EBITDA in {len(weak)} of the last {n} years "
                f"({', '.join(lab.rstrip('A') for lab in weak)}); over the {n} years CFO was {_pct(cum)} of EBITDA. "
                "Check where the profit went: working capital, taxes paid, or revenue recognised ahead of cash.",
                cum, COMPANY)


def _receivables(fin, q: dict) -> Optional[Flag]:
    """Receivable days (the DSO of ratios.py: receivables / revenue x 365) up over 2 years while 2-year revenue growth
    slowed against the 2 years before. Needs 5 reported years."""
    from .ratios import days

    L = fin.lines
    if fin.n < 5:
        return None
    sales = L["sales"][-5:]
    dso = days(L["receivables"][-5:], sales)
    now, base = dso[-1], dso[-3]
    if now is None or base is None or base <= 0 or now < q["receivable_days_floor"] or min(sales) <= 0:
        return None
    rise = now / base - 1
    if rise <= q["receivable_days_rise"]:
        return None
    g_now, g_before = (sales[-1] / sales[-3]) ** 0.5 - 1, (sales[-3] / sales[-5]) ** 0.5 - 1
    if g_now >= g_before:
        return None
    sev = HIGH if rise > q["receivable_days_rise_high"] and now >= q["receivable_days_floor_high"] else MEDIUM
    y = [lab.rstrip("A") for lab in fin.year_labels[-5:]]
    return Flag("RECEIVABLES_STRETCHING", sev,
                f"Receivable days rose from {base:.0f} ({y[-3]}) to {now:.0f} ({y[-1]}), {_pct(rise)} in two years "
                f"(limit {_pct(q['receivable_days_rise'])}), while revenue growth slowed from {_pct(g_before, 1)} a "
                f"year ({y[-5]}-{y[-3]}) to {_pct(g_now, 1)} ({y[-3]}-{y[-1]}). Check whether credit terms were "
                "loosened to hold sales, the customer mix changed, or collections are late.", rise, COMPANY)


def promoter_series(fin) -> Optional[List[Optional[float]]]:
    """Quarterly promoter holding (% of shares); None when Screener shows no promoter row or it is zero throughout
    (a company without a promoter)."""
    for lab, vals in (getattr(fin, "shareholding", None) or {}).items():
        if lab.strip().lower().startswith("promoter"):
            return list(vals) if any(v for v in vals) else None
    return None


def _promoter_stake(fin, q: dict) -> Optional[Flag]:
    """Promoter holding down in N or more consecutive quarters (the run ending in the latest or the previous
    quarter, and adding up to a minimum fall), or down more than a set number of points over the last 4 quarters."""
    vals = promoter_series(fin)
    labels = list(getattr(fin, "shareholding_labels", []) or [])
    if not vals or len(vals) != len(labels):
        return None
    # the run of consecutive quarterly falls that ends in the latest quarter, or else in the one before
    run, run_fall, end = 0, 0.0, None
    for last in (len(vals) - 1, len(vals) - 2):
        i, k, tot = last, 0, 0.0
        while i >= 1 and vals[i] is not None and vals[i - 1] is not None and vals[i] < vals[i - 1]:
            tot += vals[i - 1] - vals[i]
            k += 1
            i -= 1
        if k:
            run, run_fall, end = k, tot, last
            break
    persistent = run >= int(q["promoter_consecutive_quarters"]) and run_fall >= q["promoter_consecutive_min_fall_pp"]
    fall_4q = None
    if len(vals) >= 5 and vals[-1] is not None and vals[-5] is not None:
        fall_4q = vals[-5] - vals[-1]
    large = fall_4q is not None and fall_4q > q["promoter_fall_4q_pp"]
    if not (persistent or large) or not vals[-1]:
        return None
    severe = fall_4q is not None and fall_4q > q["promoter_fall_4q_high_pp"]
    sev = HIGH if severe or (persistent and large) else MEDIUM
    parts = []
    if persistent:
        parts.append(f"fell in {run} consecutive quarters to {labels[end]} (from {_pp(vals[end - run])}% to "
                     f"{_pp(vals[end])}%)")
    if large:
        parts.append(f"is down {_pp(fall_4q)} percentage points over the last four quarters (from "
                     f"{_pp(vals[-5])}% in {labels[-5]} to {_pp(vals[-1])}% in {labels[-1]}; limit "
                     f"{q['promoter_fall_4q_pp']:g} points)")
    return Flag("PROMOTER_STAKE_FALLING", sev,
                "Promoter holding " + " and ".join(parts) + ". A fall can have a benign cause: an offer for sale to "
                "meet the minimum public shareholding, or dilution from a share issue (QIP, preferential issue, "
                "merger, employee stock options). Check the cause in the exchange filings before answering; a "
                "market sale by the promoter is the case that matters.",
                fall_4q if fall_4q is not None else run_fall, COMPANY)


def _other_income(fin, q: dict) -> Optional[Flag]:
    """Other income (excluding exceptional items) above a share of profit before tax and exceptional items in each of
    the last years. A year with a non-positive profit before tax is not measurable: nothing is raised."""
    n = int(q["other_income_years"])
    L = fin.lines
    if fin.n < n:
        return None
    oi = L.get("other_income_normal", L["other_income"])[-n:]
    exc = L.get("exceptional_items", [0.0] * fin.n)[-n:]
    pbt = [p - (x or 0.0) for p, x in zip(L["pbt"][-n:], exc)]
    if any(p is None or p <= 0 for p in pbt) or any(o is None for o in oi):
        return None
    shares = [o / p for o, p in zip(oi, pbt)]
    if min(shares) <= q["other_income_share_max"]:
        return None
    sev = HIGH if min(shares) > q["other_income_share_high"] else MEDIUM
    y = [lab.rstrip("A") for lab in fin.year_labels[-n:]]
    return Flag("OTHER_INCOME_DEPENDENCE", sev,
                "Other income was " + ", ".join(f"{_pct(x)} of profit before tax in {lab}" for lab, x in zip(y, shares))
                + f" (limit {_pct(q['other_income_share_max'])} in each of the last {n} years; exceptional items "
                "excluded). Profit rests on treasury or non-operating income more than on the business; check what "
                "the other income is and whether it recurs.", min(shares), COMPANY)


def _pledge(analyst, q: dict) -> Optional[Flag]:
    """Promoter pledge, only from the sourced ``promoter_pledge`` analyst input (Screener has no pledge figure)."""
    p = getattr(analyst, "promoter_pledge", None) if analyst is not None else None
    if not p:
        return None
    now, prev = float(p["pledged_share"]), p.get("previous_share")
    rise = now - float(prev) if prev is not None else None
    rising = rise is not None and rise >= q["pledge_rise_pp"]
    med, high = q["pledge_medium"], q["pledge_high"]
    if now > high or (now > med and rising):
        sev = HIGH
    elif now > med or (rising and now > 0):
        sev = MEDIUM
    else:
        return None
    txt = f"{_pct(now, 1)} of the promoter holding is pledged as of {p['as_of']}"
    if prev is not None:
        txt += f" ({_pct(float(prev), 1)}" + (f" on {p['previous_as_of']}" if p.get("previous_as_of") else " before") + ")"
    txt += (f"; limits {_pct(med)} (medium) and {_pct(high)} (high), or a rise of {_pct(q['pledge_rise_pp'])} of the "
            "promoter holding or more. A fall in the share price can force the lender to sell pledged shares; check "
            "what the borrowing funds and the cover the lender requires.")
    src = p.get("source") or {}
    if src.get("title"):
        txt += f" Source: {src.get('title')}, {src.get('date', '')}."
    return Flag("PROMOTER_PLEDGE", sev, txt, now, COMPANY)


def company_checks(fin, cfg: Optional[dict] = None, analyst=None) -> List[Flag]:
    """Earnings-quality and governance flags (category ``company``). Thresholds: ``checks.company`` in
    ``config/market.json``. High only when the condition is persistent or severe; medium otherwise."""
    q = with_defaults(cfg)["checks"]["company"]
    out = [_cash_conversion(fin, q), _receivables(fin, q), _promoter_stake(fin, q), _other_income(fin, q),
           _pledge(analyst, q)]
    return [f for f in out if f is not None]


# --------------------------------------------------------------------------- #
# Company family: composite financial-health scores (scores.py)
# --------------------------------------------------------------------------- #
def _score_flag(code: str, scores, key: str, hit, window: int, fmt, what: str, cut: str, check: str,
                severe=None, high: bool = True) -> Optional[Flag]:
    """Medium when the latest year meets ``hit``; high when it meets it in each of the last ``window`` years, or
    the latest year meets ``severe``. A latest year that is n/a raises nothing."""
    vals = list(scores.series.get(key) or [])
    if not vals or vals[-1] is None or not hit(vals[-1]):
        return None
    last = vals[-window:]
    persistent = len(last) == window and all(v is not None and hit(v) for v in last)
    sev = HIGH if high and (persistent or (severe is not None and severe(vals[-1]))) else MEDIUM
    labs = [lab.rstrip("A") for lab in scores.labels[-len(last):]]
    by_year = ", ".join(f"{'n/a' if v is None else fmt(v)} in {lab}" for v, lab in zip(last, labs))
    return Flag(code, sev, f"{what}: {by_year} ({cut}). {check}.", vals[-1], COMPANY)


def score_flags(scores, cfg: Optional[dict] = None) -> List[Flag]:
    """Flags on the composite scores (category ``company``), cut-offs from config ``scores``; the persistence window
    is ``checks.company.score_flag_years``. Medium on the latest year, high when persistent (or, for the Sloan
    ratio, above the danger cut-off); Piotroski is never high. Graham number and Magic Formula raise nothing."""
    cfg = with_defaults(cfg)
    sc = cfg["scores"]
    w = int(cfg["checks"]["company"]["score_flag_years"])
    alt = sc["altman"]
    dist = alt["z_distress"] if scores.variant == "z" else alt["z2_distress"]
    ben, oh, slo, mon, pio = sc["beneish"], sc["ohlson"], sc["sloan"], sc["montier"], sc["piotroski"]
    yrs = plural(w, "year")
    floor = float(mon["min_rise_days"])  # Montier C2-C4 materiality (scores.py)
    out = [
        _score_flag("ALTMAN_DISTRESS", scores, "alt_z", lambda x: x < dist, w, lambda x: f"{x:.2f}",
                    scores.variant_label,
                    f"distress zone below {dist:.2f}; high when in it in each of the last {yrs}; this version "
                    f"because {scores.variant_reason}",
                    "Check leverage, losses and the working-capital position, and whether the borrowings falling "
                    "due can be refinanced"),
        _score_flag("BENEISH_MANIPULATION", scores, "ben_m", lambda x: x > ben["manipulator_above"], w,
                    lambda x: f"{x:.2f}", "Beneish M-Score",
                    f"likely manipulator above {ben['manipulator_above']:.2f}; high when above it in each of the "
                    f"last {yrs}",
                    "Check which index drives the score (receivables, margins, asset quality, accruals) and whether "
                    "revenue recognition, capitalised costs or an acquisition explain it"),
        _score_flag("OHLSON_DISTRESS", scores, "ohl_p", lambda x: x >= oh["high_p"], w, lambda x: _pct(x, 1),
                    "Ohlson O-Score probability of bankruptcy",
                    f"high at {_pct(oh['high_p'])} or more; high flag when there in each of the last {yrs}",
                    "Check leverage, liquidity (current liabilities against current assets) and recent losses"),
        _score_flag("ACCRUALS_HIGH", scores, "slo_ratio", lambda x: x > slo["safe_abs"], w,
                    lambda x: _pct(x, 1), "Sloan accruals ratio",
                    f"limit +{_pct(slo['safe_abs'])} of average total assets; high above +{_pct(slo['danger_abs'])} "
                    f"or above +{_pct(slo['safe_abs'])} in each of the last {yrs}",
                    "Profit is running ahead of cash: check receivables, inventory and other assets building up",
                    severe=lambda x: x > slo["danger_abs"]),
        _score_flag("MONTIER_CSCORE_HIGH", scores, "mon_c", lambda x: x >= mon["high_min"], w,
                    lambda x: f"{x:.0f}/6", "Montier C-Score",
                    f"high at {mon['high_min']}/6 or more; high flag when there in each of the last {yrs}; "
                    f"receivable days, inventory days and other assets count only a rise of at least "
                    f"{floor:g} day{'' if floor == 1 else 's'}",
                    "Check the warning signs triggered: profit against cash, receivable and inventory days, other "
                    "assets, the depreciation rate and asset growth"),
        _score_flag("PIOTROSKI_WEAK", scores, "pio_f", lambda x: x <= pio["weak_max"], w, lambda x: f"{x:.0f}/9",
                    "Piotroski F-Score", f"weak at {pio['weak_max']}/9 or less; a ranking signal, never high",
                    "Check which of the nine tests fail: profitability, cash flow, leverage, liquidity, dilution, "
                    "margins or asset turnover", high=False),
    ]
    return [f for f in out if f is not None]


def model_flags(flags: List[Flag]) -> List[Flag]:
    return [f for f in flags if getattr(f, "category", MODEL) != COMPANY]


def company_flags(flags: List[Flag]) -> List[Flag]:
    return [f for f in flags if getattr(f, "category", MODEL) == COMPANY]


def _fy1_flags(fin, drivers, c: dict) -> List[Flag]:
    """FY1E revenue (base case) against the trailing twelve months and against the quarters already reported."""
    out: List[Flag] = []
    fy = f"FY{(fin.years[-1] + 1) % 100:02d}E"
    fy1 = fin.lines["sales"][-1] * (1 + drivers.value("sales_growth", "base", 0))
    ttm = (fin.ttm or {}).get("sales")
    if ttm and fy1 < ttm:
        out.append(Flag("FY1E_BELOW_TTM", HIGH,
                        f"{fy} revenue Rs {fy1:,.0f} Cr is below the trailing twelve months (Rs {ttm:,.0f} Cr, "
                        f"{fy1 / ttm - 1:+.1%}); the forecast assumes revenue falls from today's run-rate.",
                        fy1 / ttm - 1))
    a = getattr(drivers, "fy1", None)
    if a is not None and a.remaining_ly_sales > 0:
        implied = (fy1 - a.ytd_sales) / a.remaining_ly_sales - 1
        if implied < 0 and implied < a.ytd_growth - c["ytd_gap_pp"]:
            out.append(Flag("IMPLIED_REMAINING_DECLINE", HIGH,
                            f"{fy} revenue implies {implied:+.1%} YoY in the {plural(len(a.remaining), 'quarter')} not "
                            f"yet reported, against {a.ytd_growth:+.1%} in the {a.n} reported; the forecast needs a "
                            "reason for the slowdown.", implied))
    return out


def high_flags(flags: List[Flag]) -> List[Flag]:
    return [f for f in flags if f.severity == HIGH]
