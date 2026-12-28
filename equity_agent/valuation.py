"""Single valuation engine used by the Excel model, the PDF and the summary JSON.

Cost of capital
    Ke = Rf + beta x ERP (Rf, ERP from ``config/market.json``; beta = Blume-adjusted
    2-yr weekly regression vs Nifty 50). WACC on market-cap and book-borrowing weights.

Three-stage DCF (FCFF, mid-period discounting from the bridge balance-sheet date, rolled to the valuation date)
    The equity bridge uses the latest balance sheet reported on or before the valuation date (half-year when
    Screener has one). Cash flows are counted from that balance-sheet date, so the cash generated between it and the
    valuation date is in the value (it is in neither the reported cash nor a stub that starts at the valuation
    date): the share of FY1 counted is s = YEARFRAC(balance-sheet date, FY1 end), actual/365, at most 1; periods
    are s / 2 for FY1 and s + t - 1.5 for year t >= 2. The equity value per share at the balance-sheet date is then
    rolled forward to the valuation date at (1 + Ke - dividend yield) ^ (years between the two dates), the same
    rate as the 12-month roll-forward (``dcf_timing``). Valued at the FY0 year-end, this is the plain mid-year DCF on
    the annual balance sheet. The WACC debt weight uses the borrowings of the same balance sheet.
    1. Explicit years 1-5 from the 3-statement model:
       FCFF = EBIT x (1 - t) - net reinvestment, net reinvestment = capex + new leases
       (right-of-use additions) - D&A + change in NWC (EBIT excludes other income, because
       cash and investments are added in the equity bridge; lease liabilities are debt).
    2. Fade years 6-10: revenue growth falls linearly from the year-5 rate to g; the
       year-5 EBIT margin and tax rate are held; the reinvestment rate (net reinvestment /
       NOPAT) moves linearly from the year-5 rate to g / RONIC.
    3. Terminal value = NOPAT_10 x (1 + g) x (1 - g / RONIC) / (WACC - g), discounted with
       the year-10 mid-year factor.
    Current ROIC = NOPAT_5 / average operating invested capital (net block + CWIP +
    operating NWC) of years 4-5, capped at ``roic_cap`` and floored at g + 1%.
    RONIC = min(``ronic_cap``, max(WACC, min(ROIC, WACC + share x (ROIC - WACC)))), share
    from the ``ronic_share`` driver (scenario dependent), unless an analyst override is given.

12-month target
    * DCF rolled forward 12 months at Ke minus dividend yield.
    * P/E: current P/E + 50% of the gap to the median of the last 5 fiscal-year-end P/Es (actual traded
      prices, per-year share count, EPS excl. exceptional items; years above 2x the median dropped) x
      next-twelve-months EPS. Bear = min(current, base - 1 SD), bull = max(current, base + 1 SD).
    * EV/EBITDA: Tukey-trimmed peer median trailing EV/EBITDA x next-twelve-months EBITDA (25th / 75th
      percentile in the bear / bull case). Weight 0 for a multi-segment company without a sourced SOTP,
      unless the analyst chose the peers.
    Weights from ``target_weights``, renormalised over the methods available. A sourced
    sum-of-the-parts (analyst input) replaces the blend.
    Rating on expected total return = target / price - 1 + dividend yield.

Scenarios (full stress, ``config/market.json`` scenarios)
    Bull / bear move growth, margin, capex, the RONIC share, the P/E multiple, the peer EV/EBITDA percentile,
    WACC (+/- offset) and terminal growth (offset; a higher g stays below the risk-free rate). A sum of the parts on
    the revenue build moves through NTM EBITDA and through its segment multiples (x (1 + ``sotp_multiple_stress``),
    or the sourced ``multiple_bull`` / ``multiple_bear`` of a segment), the multiple being where a discount-rate
    or growth change shows in a multiple-based value. The active
    scenario (``forecast.scenario``) drives the whole valuation, as Drivers!C4 does in Excel.
"""
from __future__ import annotations

import copy
import statistics
import sys
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional

from .config import CONFIG_PATH, load_market_config, with_defaults  # noqa: F401  (re-exported)
from .drivers import Drivers, build_drivers
from .financials import CompanyFinancials
from .market_data import MarketData
from .model_engine import Forecast, run_forecast
from .ratios import enterprise_value

_MONTH = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}
MONTH_NUM = _MONTH
WACC_STEPS = [-0.01, -0.005, 0.0, 0.005, 0.01]
G_STEPS = [-0.01, -0.005, 0.0, 0.005, 0.01]
GROWTH_STEPS = [-0.02, -0.01, 0.0, 0.01, 0.02]
MARGIN_STEPS = [-0.02, -0.01, 0.0, 0.01, 0.02]
SHARE_BAND = (0.67, 1.5)  # P/E history share count: profit / EPS used when within this band of today's count
PE_STEPS = [-0.2, -0.1, 0.0, 0.1, 0.2]  # target grid: P/E multiple used x (1 + step)
EPS_STEPS = [-0.1, -0.05, 0.0, 0.05, 0.1]  # ... and NTM EPS x (1 + step)
METHODS = ("dcf", "pe", "ev_ebitda")
METHOD_LABELS = {"dcf": "DCF (3-stage, rolled forward 12 months)", "pe": "P/E vs own 5-yr history",
                 "ev_ebitda": "EV/EBITDA vs peer median", "sotp": "Sum of the parts (analyst input)"}


def capm(rf: float, beta: float, erp: float) -> float:
    return rf + beta * erp


def wacc_formula(ke: float, kd_post: float, e: float, d: float) -> float:
    total = e + d
    return ke * e / total + kd_post * d / total


def mid_year_factor(rate: float, t: int) -> float:
    return 1.0 / (1.0 + rate) ** (t - 0.5)


def gordon_tv(fcff_last: float, g: float, rate: float) -> float:
    return fcff_last * (1 + g) / (rate - g)


def terminal_value(nopat_last: float, g: float, wacc: float, ronic: float) -> float:
    """Value-driver terminal value: NOPAT x (1 + g) x (1 - g / RONIC) / (WACC - g)."""
    return nopat_last * (1 + g) * (1 - g / ronic) / (wacc - g)


def rating_for(etr: float, cfg: dict) -> str:
    for threshold, label in cfg["rating_thresholds"]:
        if etr >= threshold:
            return label
    return cfg.get("rating_floor", "SELL")


def verdict_for(upside: float, cfg: dict) -> str:  # backwards-compatible name
    return rating_for(upside, with_defaults(cfg))


def min_spread(cfg: dict) -> float:
    """Minimum WACC - terminal growth spread (also ROIC and RONIC >= g + spread); config ``min_wacc_g_spread``."""
    return float(cfg.get("min_wacc_g_spread", 0.01))


def scenario_rates(wacc: float, g: float, rf: float, scenario: str, cfg: dict) -> (float, float):
    """WACC and terminal growth for a scenario (Decision 4): WACC + offset; g + offset, where a higher g stays
    ``terminal_growth_rf_margin`` below the risk-free rate (never below the base g) and every g stays at least
    1 pp below the scenario WACC. The base case returns the inputs unchanged."""
    sc = cfg["scenarios"]
    ws = wacc + float(sc.get("wacc_offset", {}).get(scenario, 0.0))
    off = float(sc.get("terminal_growth_offset", {}).get(scenario, 0.0))
    gs = g + off
    if off > 0:
        gs = max(g, min(gs, rf - float(sc.get("terminal_growth_rf_margin", 0.0025))))
    return ws, min(gs, ws - min_spread(cfg))


def ronic_rule(roic: float, wacc: float, share: float) -> float:
    return max(wacc, min(roic, wacc + share * (roic - wacc)))


# --------------------------------------------------------------------------- #
# three-stage DCF
# --------------------------------------------------------------------------- #
@dataclass
class DCFInputs:
    """Everything the fade and terminal stages need from the explicit forecast."""
    fcff: List[float]
    sales_last: float
    growth_last: float
    margin_last: float  # operating EBIT / revenue, final explicit year
    tax_last: float
    nopat_last: float
    ebitda_margin_last: float
    roic_raw: Optional[float]
    roic_cap: float
    n_fade: int
    reinvestment_rate_last: float = 0.0  # final explicit year: net reinvestment / NOPAT (0 when NOPAT <= 0)
    ronic_cap: float = 1.0  # cap on the RONIC rule (not on an analyst input)
    stub: float = 1.0  # share of the first forecast year after the bridge balance sheet (1 = FY0 year-end)
    roll: float = 1.0  # value at the balance-sheet date -> valuation date: (1 + Ke - dividend yield) ^ gap years
    min_spread: float = 0.01  # ROIC and RONIC stay at least this far above g (config min_wacc_g_spread)


def reinvestment_rate(reinvestment: float, nopat: float) -> float:
    return reinvestment / nopat if nopat > 0 else 0.0


def capex_share(fc: Forecast) -> float:
    """Average capex % of revenue over the explicit forecast years."""
    F = fc.lines
    vals = [c / s for c, s in zip(F["capex"], F["sales"]) if s]
    return sum(vals) / len(vals) if vals else 0.0


def dcf_inputs(forecast: Forecast, drivers: Drivers, cfg: dict, stub: float = 1.0, roll: float = 1.0) -> DCFInputs:
    F = forecast.lines
    s = F["sales"]
    growth_last = s[-1] / s[-2] - 1 if len(s) > 1 and s[-2] else drivers.value("sales_growth", forecast.scenario, len(s) - 1)
    ic = F["invested_capital"]
    avg_ic = (ic[-1] + ic[-2]) / 2 if len(ic) > 1 else ic[-1]
    roic_raw = F["nopat"][-1] / avg_ic if avg_ic > 0 else None
    return DCFInputs(fcff=list(F["fcff"]), sales_last=s[-1], growth_last=growth_last,
                     margin_last=F["ebit_operating"][-1] / s[-1] if s[-1] else 0.0,
                     tax_last=drivers.value("tax_rate", forecast.scenario, len(s) - 1), nopat_last=F["nopat"][-1],
                     ebitda_margin_last=F["ebitda"][-1] / s[-1] if s[-1] else 0.0, roic_raw=roic_raw,
                     roic_cap=cfg.get("roic_cap", 1.0), n_fade=int(cfg.get("fade_years", 5)),
                     reinvestment_rate_last=reinvestment_rate(F["reinvestment"][-1], F["nopat"][-1]),
                     ronic_cap=float(cfg.get("ronic_cap", 1.0)), stub=stub, roll=roll,
                     min_spread=min_spread(cfg))


@dataclass
class DCFResult:
    wacc: float
    g: float
    roic: float
    ronic: float
    fcff: List[float]
    revenue_fade: List[float]
    growth_fade: List[float]
    nopat_fade: List[float]
    reinvestment_rate_fade: List[float]
    reinvestment_fade: List[float]
    periods: List[float]
    dfs: List[float]
    pvs: List[float]
    sum_pv_explicit: float
    sum_pv_fade: float
    tv: float
    pv_tv: float
    ev: float
    nopat_terminal: float
    ronic_capped: bool = False  # the RONIC rule was above ``ronic_cap``
    year_fraction: List[float] = field(default_factory=list)  # share of each year after the valuation date

    @property
    def sum_pv(self) -> float:
        return self.sum_pv_explicit + self.sum_pv_fade


def effective_roic(inp: DCFInputs, g: float) -> float:
    if inp.roic_raw is None:
        return inp.roic_cap
    return min(inp.roic_cap, max(inp.roic_raw, g + inp.min_spread))


def three_stage(inp: DCFInputs, wacc: float, g: float, share: float, ronic_override: Optional[float] = None) -> DCFResult:
    roic = effective_roic(inp, g)
    capped = False
    if ronic_override is not None:
        ronic = ronic_override
    else:
        rule = ronic_rule(roic, wacc, share)
        capped = rule > inp.ronic_cap
        ronic = min(rule, inp.ronic_cap)
    ronic = max(ronic, g + inp.min_spread)
    n_exp, n_fade = len(inp.fcff), inp.n_fade
    rate0, target = inp.reinvestment_rate_last, g / ronic
    rev, rev_f, g_f, np_f, rr_f, re_f, fc_f = inp.sales_last, [], [], [], [], [], []
    for k in range(1, n_fade + 1):
        gk = inp.growth_last + (g - inp.growth_last) * k / n_fade
        rev = rev * (1 + gk)
        nopat = rev * inp.margin_last * (1 - inp.tax_last)
        rk = rate0 + (target - rate0) * k / n_fade  # year-5 reinvestment rate -> g / RONIC
        reinv = nopat * rk
        rev_f.append(rev), g_f.append(gk), np_f.append(nopat), rr_f.append(rk), re_f.append(reinv)
        fc_f.append(nopat - reinv)
    fcff = list(inp.fcff) + fc_f
    # periods from the bridge balance-sheet date: the part of FY1 after it counts, each cash flow at its midpoint
    frac = [inp.stub] + [1.0] * (len(fcff) - 1)
    periods, elapsed = [], 0.0
    for x in frac:
        periods.append(elapsed + x / 2)
        elapsed += x
    dfs = [1.0 / (1.0 + wacc) ** p for p in periods]
    pvs = [f * x * d for f, x, d in zip(fcff, frac, dfs)]
    nopat_last = np_f[-1] if np_f else inp.nopat_last
    tv = terminal_value(nopat_last, g, wacc, ronic)
    pv_tv = tv * dfs[-1]
    sum_e, sum_f = sum(pvs[:n_exp]), sum(pvs[n_exp:])
    return DCFResult(wacc=wacc, g=g, roic=roic, ronic=ronic, fcff=fcff, revenue_fade=rev_f, growth_fade=g_f,
                     nopat_fade=np_f, reinvestment_rate_fade=rr_f, reinvestment_fade=re_f, periods=periods, dfs=dfs,
                     pvs=pvs, sum_pv_explicit=sum_e, sum_pv_fade=sum_f, tv=tv, pv_tv=pv_tv, ev=sum_e + sum_f + pv_tv,
                     nopat_terminal=nopat_last * (1 + g), ronic_capped=capped, year_fraction=frac)


def dcf_per_share(inp: DCFInputs, wacc: float, g: float, share: float, bridge_net: float, shares: float,
                  ronic_override: Optional[float] = None) -> Optional[float]:
    if wacc - g < 0.005:
        return None
    r = three_stage(inp, wacc, g, share, ronic_override)
    return (r.ev + bridge_net) / shares * inp.roll


# --------------------------------------------------------------------------- #
# relative valuation inputs
# --------------------------------------------------------------------------- #
def fy_end_month(fin: CompanyFinancials) -> int:
    return _MONTH.get(fin.period_labels[-1][:3], 3)


def fy1_end_date(fin: CompanyFinancials) -> date:
    """Last day of the first forecast year."""
    import calendar

    m = fy_end_month(fin)
    y = fin.years[-1] + 1
    return date(y, m, calendar.monthrange(y, m)[1])


def ntm_weight(fin: CompanyFinancials, valuation_date: date) -> float:
    """Share of the next twelve months that falls in the first forecast year (actual days / 365, Excel
    YEARFRAC basis 3): the weight of FY1 in NTM EPS and EBITDA."""
    return min(1.0, max(0.0, (fy1_end_date(fin) - valuation_date).days / 365.0))


def bridge_end_date(fin: CompanyFinancials, valuation_date: Optional[date] = None) -> date:
    """Date of the balance sheet the equity bridge uses (``bridge_date``)."""
    end = _label_end(bridge_date(fin, valuation_date))
    if end is None:  # label not a month and year: the last fiscal year-end
        import calendar

        m, y = fy_end_month(fin), fin.years[-1]
        end = date(y, m, calendar.monthrange(y, m)[1])
    return end


def dcf_timing(fin: CompanyFinancials, valuation_date: Optional[date], ke: float = 0.0, dy: float = 0.0):
    """(stub, gap, roll) of the DCF. ``stub``: share of FY1 after the bridge balance sheet (FY1 FCFF counted from
    there, so the cash generated between the balance sheet and the valuation date is in the value). ``gap``: years
    from the balance sheet to the valuation date. ``roll``: (1 + Ke - dividend yield) ^ gap, which carries the value
    per share at the balance-sheet date to the valuation date. Without a valuation date: (1, 0, 1), the plain
    mid-year DCF at the FY0 year-end."""
    if valuation_date is None:
        return 1.0, 0.0, 1.0
    bs = bridge_end_date(fin, valuation_date)
    stub = min(1.0, max(0.0, (fy1_end_date(fin) - bs).days / 365.0))
    gap = max(0.0, (valuation_date - bs).days / 365.0)
    return stub, gap, (1.0 + ke - dy) ** gap


def pe_share_count(fin: CompanyFinancials, k: int) -> float:
    """Share count for year ``k``: attributable profit / reported EPS when within 0.67x-1.5x of today's count."""
    eps = fin.eps[k] if k < len(fin.eps) else None
    npf = fin.lines["profit_attributable"][k]
    lo, hi = SHARE_BAND
    if eps and eps > 0 and npf > 0 and lo < (npf / eps) / fin.shares_cr < hi:
        return npf / eps
    return fin.shares_cr


def current_pe(fin: CompanyFinancials):
    """(P/E, source) on earnings excluding exceptional items: market cap / trailing-twelve-month Screener 'Profit for
    PE', else the last fiscal year's; None when those earnings are not positive."""
    ttm = fin.ttm.get("profit_for_pe")
    if ttm and ttm > 0:
        return fin.market_cap / ttm, "market cap / trailing-twelve-month profit excl. exceptional items (Screener)"
    last = fin.lines["profit_for_pe"][-1]
    if last > 0:
        return fin.market_cap / last, f"market cap / {fin.year_labels[-1]} profit excl. exceptional items"
    return None, "not meaningful (earnings not positive)"


@dataclass
class PEBand:
    """Partial reversion of today's P/E towards its own history."""
    history: Dict[str, float]
    kept: Dict[str, float]
    excluded: List[str]
    median: Optional[float]
    mean: Optional[float]
    sd: Optional[float]
    current: Optional[float]
    base: Optional[float]
    bear: Optional[float]
    bull: Optional[float]
    reversion: float
    outlier_multiple: float


def pe_band(history: Dict[str, float], current: Optional[float], reversion: float = 0.5,
            outlier_multiple: float = 2.0) -> PEBand:
    """Years above ``outlier_multiple`` x the median are dropped; base = current + reversion x (median - current);
    bear = min(current, base - 1 SD), bull = max(current, base + 1 SD). Fewer than 2 years: base = current."""
    kept, excluded = dict(history), []
    if len(history) >= 2:
        m0 = statistics.median(history.values())
        kept = {y: x for y, x in history.items() if x <= outlier_multiple * m0}
        excluded = [y for y in history if y not in kept]
    med = statistics.median(kept.values()) if len(kept) >= 2 else None
    mean = statistics.mean(kept.values()) if len(kept) >= 2 else None
    sd = statistics.stdev(kept.values()) if len(kept) >= 2 else None
    if current is not None and med is not None:
        base = current + reversion * (med - current)
    else:
        base = current if current is not None else med
    if base is None:
        return PEBand(history, kept, excluded, med, mean, sd, current, None, None, None, reversion, outlier_multiple)
    ref = current if current is not None else base
    bear = min(ref, base - sd) if sd is not None else min(ref, base)
    bull = max(ref, base + sd) if sd is not None else max(ref, base)
    return PEBand(history, kept, excluded, med, mean, sd, current, base, bear, bull, reversion, outlier_multiple)


def is_multi_segment(fin: CompanyFinancials, cfg: dict) -> bool:
    """Whether the company takes the multi-segment template and needs a sum of the parts.

    The config list ``multi_segment.symbols`` decides first. Detection from results filings supplements it only
    when ``multi_segment.auto_detect`` is on (off by default, so supplying a filing never changes a valuation
    by itself): the latest filed year reports two or more material segments, the sector has no template of its
    own (an IT company reports its verticals as segments and stays on the IT template), and the symbol is not in
    ``multi_segment.exclude``."""
    ms = cfg.get("multi_segment", {})
    sym = fin.symbol.upper()
    if sym in {s.upper() for s in ms.get("symbols", [])}:
        return True
    if not ms.get("auto_detect") or sym in {s.upper() for s in ms.get("exclude", [])}:
        return False
    det = getattr(fin, "segments_detected", None)
    if not det or not det.get("multi"):
        return False
    from .revenue_build import detect_template

    return detect_template(fin.sector, fin.industry) == "generic"


def historical_pe(fin: CompanyFinancials, md: Optional[MarketData], max_years: int = 5, notes: Optional[list] = None):
    """Fiscal-year-end P/E = actual traded price / EPS excluding exceptional items (Screener 'Profit for PE') on
    that year's share count.

    Share count per year = net profit / reported EPS when it is within 0.67x-1.5x of today's count (buybacks,
    issuance); otherwise (splits / bonus issues not restated) today's count is used.
    """
    if md is None or not (md.month_end_prices_unadj or md.month_end_prices):
        return {}
    prices = md.month_end_prices_unadj or md.month_end_prices
    if notes is not None and not md.month_end_prices_unadj:
        notes.append("Historical P/E uses dividend-adjusted prices (unadjusted prices not cached); P/E band is "
                     "slightly understated.")
    out: Dict[str, float] = {}
    shares_now = fin.shares_cr
    for k in range(fin.n - 1, -1, -1):
        lab = fin.period_labels[k]
        mon = _MONTH.get(lab[:3])
        key = f"{fin.years[k]}-{mon:02d}" if mon else None
        earn = fin.lines["profit_for_pe"][k]  # attributable profit excluding exceptional items
        if key in prices and earn > 0:
            shares = pe_share_count(fin, k)
            out[f"FY{fin.years[k] % 100:02d}"] = prices[key] / (earn / shares)
        if len(out) >= max_years:
            break
    return dict(reversed(list(out.items())))


def ntm(series_fy1: float, series_fy2: float, w: float) -> float:
    return w * series_fy1 + (1 - w) * series_fy2


_BRIDGE_KEYS = ("cash", "investments", "borrowings", "minority_interest")


def _label_end(label: str) -> Optional[date]:
    """'Sep 2026' -> 30-Sep-2026."""
    import calendar

    try:
        m, y = _MONTH[label[:3]], int(label.split()[-1])
    except (KeyError, ValueError, IndexError):
        return None
    return date(y, m, calendar.monthrange(y, m)[1])


def bridge_date(fin: CompanyFinancials, valuation_date: Optional[date] = None) -> str:
    """Balance sheet for the equity bridge: the latest reported one (half-year when Screener has it) dated on or
    before the valuation date, else the last annual balance sheet."""
    label = (fin.latest_bs or {}).get("label")
    if label and valuation_date is not None:
        end = _label_end(label)
        if end is not None and end <= valuation_date:
            return label
    return fin.period_labels[-1]


def valuation_bridge(fin: CompanyFinancials, valuation_date: Optional[date] = None) -> dict:
    """Cash, investments, borrowings (incl. leases) and minority interest on the bridge balance sheet."""
    label = bridge_date(fin, valuation_date)
    if fin.latest_bs and label == fin.latest_bs.get("label") and label != fin.period_labels[-1]:
        return {k: fin.latest_bs[k] for k in _BRIDGE_KEYS}
    return {k: fin.lines[k][-1] for k in _BRIDGE_KEYS}


def _bridge(fin: CompanyFinancials, valuation_date: Optional[date] = None) -> dict:
    return valuation_bridge(fin, valuation_date)


def ttm_ebitda(fin: CompanyFinancials) -> float:
    return fin.ttm.get("ebitda") if fin.ttm.get("ebitda") else fin.latest("ebitda")


def current_enterprise_value(fin: CompanyFinancials) -> float:
    """Market cap + borrowings incl. leases + minority interest - cash - investments on the latest reported balance
    sheet (the date the peers use too)."""
    b = fin.latest_bs or {k: fin.latest(k) for k in ("borrowings", "minority_interest", "cash", "investments")}
    return enterprise_value(fin.market_cap, b["borrowings"], b["minority_interest"], b["cash"], b["investments"])


def bridge_net(fin: CompanyFinancials, valuation_date: Optional[date] = None) -> float:
    b = _bridge(fin, valuation_date)
    return b["cash"] + b["investments"] - b["borrowings"] - b["minority_interest"]


def blend(values: Dict[str, Optional[float]], weights: Dict[str, float]) -> (float, Dict[str, float]):
    avail = {m: w for m, w in weights.items() if values.get(m) is not None and w > 0}
    tot = sum(avail.values())
    if tot <= 0:  # no weighted method has a value: the DCF alone when it has one, else nothing (0, no weights)
        return (values["dcf"], {"dcf": 1.0}) if values.get("dcf") is not None else (0.0, {})
    used = {m: w / tot for m, w in avail.items()}
    return sum(values[m] * w for m, w in used.items()), used


# --------------------------------------------------------------------------- #
# result containers
# --------------------------------------------------------------------------- #
@dataclass
class ScenarioValue:
    scenario: str
    sales_growth: float
    ebitda_margin: float
    capex_pct: float
    ronic: float
    dcf_value: float
    dcf_value_12m: float
    pe_value: Optional[float]
    ev_ebitda_value: Optional[float]
    target: float
    expected_total_return: float
    probability: float
    revenue_final: float
    ebitda_final: float
    eps_ntm: float
    wacc: float = 0.0  # scenario WACC (base + offset)
    terminal_growth: float = 0.0  # scenario terminal growth (base + offset, capped)


@dataclass
class Valuation:
    # cost of capital
    rf: float
    erp: float
    beta: float
    beta_raw: Optional[float]
    beta_source: str
    ke: float
    kd_pre: float
    tax_rate: float
    kd_post: float
    market_cap: float
    debt: float
    weight_equity: float
    weight_debt: float
    wacc: float
    terminal_growth: float
    # DCF
    years: List[int]
    stage: List[str]
    fcff: List[float]
    revenue_fade: List[float]
    growth_fade: List[float]
    nopat_fade: List[float]
    reinvestment_rate_fade: List[float]
    reinvestment_fade: List[float]
    reinvestment: List[float]  # every DCF year: explicit capex + new leases - D&A + change in NWC, then the fade
    reinvestment_rate: List[float]  # reinvestment / NOPAT, every DCF year
    periods: List[float]
    discount_factors: List[float]
    pv_fcff: List[float]
    sum_pv_explicit: float
    sum_pv_fade: float
    sum_pv: float
    roic_raw: Optional[float]
    roic: float
    roic_capped: bool  # current ROIC above ``roic_cap``
    ronic: float
    ronic_capped: bool  # the RONIC rule above ``ronic_cap``
    ronic_source: str
    terminal_value: float
    pv_terminal_value: float
    enterprise_value: float
    tv_share: float
    tv_nopat_multiple: Optional[float]
    tv_ebitda_multiple: Optional[float]
    cash: float
    investments: float
    borrowings: float
    minority_interest: float
    equity_value: float
    shares_cr: float
    dcf_value: float
    dividend_yield: float
    dcf_value_12m: float
    # relative
    pe_history: Dict[str, float]
    pe_mean: Optional[float]
    pe_sd: Optional[float]
    pe_source: str
    ntm_weight: float
    ntm_eps: float
    ntm_ebitda: float
    pe_value: Optional[float]
    pe_low: Optional[float]
    pe_high: Optional[float]
    peer_ev_ebitda: Optional[float]
    peer_count: int
    ev_ebitda_value: Optional[float]
    ev_source: str
    current_ev: float
    current_ev_ebitda: Optional[float]
    current_pe: Optional[float]
    # target
    sotp_value: Optional[float]
    sotp: List[dict]
    method_values: Dict[str, Optional[float]]
    weights: Dict[str, float]
    target_method: str
    target_price: float
    price: float
    upside: float
    expected_total_return: float
    rating: str
    valuation_date: str
    # cross-checks and sensitivity
    exit_multiple: Optional[float]
    exit_value: Optional[float]
    sensitivity_wacc: List[float]
    sensitivity_g: List[float]
    sensitivity_grid: List[List[Optional[float]]]
    sens_growth: List[float]
    sens_margin: List[float]
    sens_gm_grid: List[List[Optional[float]]]
    scenarios: Dict[str, ScenarioValue]
    prob_weighted_value: Optional[float]
    reverse_dcf_growth: Optional[float]
    warnings: List[str] = field(default_factory=list)
    year_fraction: List[float] = field(default_factory=list)  # share of each DCF year after the valuation date
    bridge_date: str = ""  # balance sheet used for the equity bridge
    dcf_stub: float = 1.0  # share of FY1 after the bridge balance sheet (first DCF period)
    bridge_gap_years: float = 0.0  # years from the bridge balance sheet to the valuation date
    bridge_roll: float = 1.0  # (1 + Ke - dividend yield) ^ gap: value at the balance-sheet date -> valuation date
    pe_band: Optional["PEBand"] = None  # current, median, base / bear / bull P/E multiples
    pe_current_source: str = ""
    peer_multiple: Optional[object] = None  # peers.PeerMultiple for EV/EBITDA (kept / excluded peers, quartiles)
    multi_segment: bool = False  # config multi_segment.symbols
    multi_segment_open: bool = False  # multi-segment and no sourced SOTP
    ev_weight_zeroed: bool = False  # ... and no analyst peer set: peer EV/EBITDA weight 0
    wacc_base: Optional[float] = None  # before the scenario offset (wacc = active scenario)
    terminal_growth_base: Optional[float] = None
    reverse_dcf_grid: List[tuple] = field(default_factory=list)  # (flat 5-year growth, DCF value today) at build
    target_grid_wacc_g: List[List[Optional[float]]] = field(default_factory=list)  # target on the WACC x g grid
    sens_pe: List[float] = field(default_factory=list)  # P/E multiples (x) of the P/E x NTM EPS target grid
    sens_eps: List[float] = field(default_factory=list)  # NTM EPS (Rs) of that grid
    target_grid_pe_eps: List[List[Optional[float]]] = field(default_factory=list)
    # SOTP on the multi-segment build (sotp.segments[].build_segment): minorities as (1 - stake) x segment EV
    sotp_linked: bool = False
    sotp_net_cash: Optional[float] = None  # cash + investments - borrowings (no book minority)
    sotp_scale: Optional[float] = None  # active-scenario NTM EBITDA / base-case build NTM EBITDA
    # SOTP as the target method: target at every segment multiple x (1 + SOTP_MULT_STEPS) (rows) and NTM EBITDA x
    # (1 + SOTP_EBITDA_STEPS) (columns); the WACC x g and P/E grids are then empty
    target_grid_sotp: List[List[float]] = field(default_factory=list)
    # legs left out of the blend because their value is not positive: method -> reason (METHOD_NOT_MEANINGFUL flag)
    excluded_methods: Dict[str, str] = field(default_factory=dict)
    # dividend discount model: a cross-check only, never in the blend, the target or the rating (``dividend_discount``)
    ddm: Optional[object] = None

    @property
    def pe_median(self) -> Optional[float]:
        return self.pe_band.median if self.pe_band else None

    @property
    def pe_current(self) -> Optional[float]:
        return self.pe_band.current if self.pe_band else None

    @property
    def pe_base(self) -> Optional[float]:
        return self.pe_band.base if self.pe_band else None

    @property
    def verdict(self) -> str:  # kept for callers written against the old engine
        return self.rating


# --------------------------------------------------------------------------- #
# engine
# --------------------------------------------------------------------------- #
def _dividend_yield(fin: CompanyFinancials) -> float:
    return (fin.dividend_yield or 0.0) / 100.0


def _relative_values(fc: Forecast, w: float, shares: float, pe_mult, peer_mult, bnet):
    """NTM EPS (no exceptional items are forecast, so it is also the adjusted EPS), NTM EBITDA and the P/E and
    EV/EBITDA values per share at the given multiples."""
    F = fc.lines
    eps = ntm(F["profit_attributable"][0], F["profit_attributable"][1], w) / shares
    ebitda = ntm(F["ebitda"][0], F["ebitda"][1], w)
    pe_v = pe_mult * eps if pe_mult is not None and eps > 0 else None
    ev_v = (peer_mult * ebitda + bnet) / shares if peer_mult is not None and ebitda > 0 else None
    if ev_v is not None and ev_v <= 0:  # net debt above the EV at the peer multiple: no equity value from this leg
        ev_v = None
    return eps, ebitda, pe_v, ev_v


def usable_values(values: Dict[str, Optional[float]]) -> Dict[str, Optional[float]]:
    """Only a positive value per share is a usable leg of the target: a non-positive one (negative DCF equity value,
    P/E on negative EPS, EV/EBITDA on negative EBITDA or below net debt) is left out (None)."""
    return {m: (x if x is not None and x > 0 else None) for m, x in values.items()}


def not_meaningful_message(fin, val) -> Optional[str]:
    """Why the company cannot be valued by these methods (no usable leg, or a target that is not positive), or None.
    ``pipeline.analyse`` stops the run on it with ``DataValidationError`` (exit 4): a report whose target is zero
    or negative has no upside, no rating and no scenario range that mean anything."""
    if val.target_price > 0:
        return None
    if val.target_method == "sotp":
        why = f"the sum of the parts gives Rs {val.target_price:,.0f} a share"
    else:
        why = "; ".join(val.excluded_methods.values()) or f"the blended target is Rs {val.target_price:,.0f}"
    return (f"{fin.name} ({fin.symbol}) cannot be valued by these methods (3-stage DCF, P/E on forward earnings, "
            f"EV/EBITDA vs peers): {why}. No target or rating is given; a loss-making or pre-profit company needs "
            "sourced analyst inputs (a path to positive free cash flow) or a different method.")


ELIM_SEGMENT = "Eliminations / unallocated"
SOTP_MULTIPLE_STRESS = {"bull": 0.15, "bear": -0.15}  # default of config scenarios.sotp_multiple_stress
SOTP_MULT_STEPS = [-0.2, -0.1, 0.0, 0.1, 0.2]  # SOTP target grid: every segment multiple (or value) x (1 + step)
SOTP_EBITDA_STEPS = [-0.1, -0.05, 0.0, 0.05, 0.1]  # ... and NTM segment EBITDA (or metric) x (1 + step)


def sotp_stress(cfg: Optional[dict], scenario: str) -> float:
    """Bull / bear change in every segment multiple of a linked sum of the parts (config
    ``scenarios.sotp_multiple_stress``); 0 in the base case."""
    if scenario == "base":
        return 0.0
    sc = (cfg or {}).get("scenarios", {}).get("sotp_multiple_stress", SOTP_MULTIPLE_STRESS)
    return float(sc.get(scenario, 0.0))


def sotp_multiples(entry: dict, cfg: Optional[dict] = None) -> Dict[str, float]:
    """Base / bull / bear EV/EBITDA multiple of one linked SOTP segment: the sourced multiple; in bull / bear the
    sourced ``multiple_bull`` / ``multiple_bear`` when given, else the multiple x (1 + stress)."""
    base = float(entry["multiple"])
    out = {"base": base}
    for s in ("bull", "bear"):
        ov = entry.get(f"multiple_{s}")
        out[s] = float(ov) if ov is not None else base * (1 + sotp_stress(cfg, s))
    return out


def linked_sotp(rb, entries: List[dict], w: float, scale: float, net_cash: float, other_adj: float,
                shares: float, scenario: str = "base", cfg: Optional[dict] = None):
    """Sum of the parts on the multi-segment build. Segment EV = NTM segment EBITDA (base-case build x ``scale``,
    the active scenario's NTM EBITDA / the build's) x the scenario's multiple (``sotp_multiples``: the sourced
    multiple, moved in bull / bear because the WACC and terminal-growth offsets do not reach a multiple by
    themselves); minorities = (1 - stake) x segment EV; eliminations / unallocated EBITDA at the EBITDA-weighted
    average multiple (stake 1); net cash (no book minority) added once. Returns (rows, value per share)."""
    from .analyst_inputs import source_text

    by_name = {s.name: s for s in rb.segments}
    rows = []
    for e in entries:
        s = by_name[e["build_segment"]]
        ebitda = ntm(s.ebitda[0], s.ebitda[1], w) * scale
        ms = sotp_multiples(e, cfg)
        mult, stake = ms[scenario], float(e["stake"])
        ev = ebitda * mult
        rows.append({**e, "method": e.get("method") or "EV/EBITDA", "ntm_ebitda_cr": ebitda, "multiple": mult,
                     "multiple_base": ms["base"], "multiple_bull": ms["bull"], "multiple_bear": ms["bear"],
                     "ev_cr": ev, "stake": stake, "minority_cr": (1 - stake) * ev, "attributable_ev_cr": stake * ev,
                     "source_text": source_text(e["source"])})
    seg_e = sum(x["ntm_ebitda_cr"] for x in rows)
    avg = sum(x["ev_cr"] for x in rows) / seg_e if seg_e else 0.0
    elim = [sum(s.ebitda[t] for s in rb.segments) * rb.elim_ratio for t in (0, 1)]
    e_elim = ntm(elim[0], elim[1], w) * scale
    rows.append({"segment": ELIM_SEGMENT, "method": "EV/EBITDA (weighted average multiple)", "ntm_ebitda_cr": e_elim,
                 "multiple": avg, "ev_cr": e_elim * avg, "stake": 1.0, "minority_cr": 0.0,
                 "attributable_ev_cr": e_elim * avg,
                 "source_text": "Reported EBITDA - segment EBITDA (base-year share), at the EBITDA-weighted average "
                                "of the segment multiples"})
    total = sum(x["attributable_ev_cr"] for x in rows)
    return rows, (total + net_cash - other_adj) / shares


def compute_valuation(fin: CompanyFinancials, drivers: Drivers, forecast: Forecast, md: Optional[MarketData],
                      cfg: Optional[dict] = None, compute_reverse: bool = True, peers=None, analyst=None,
                      valuation_date: Optional[date] = None, compute_extras: bool = True) -> Valuation:
    cfg = with_defaults(cfg)
    warnings: List[str] = []
    vdate = valuation_date or (date.fromisoformat(cfg["valuation_date"]) if cfg.get("valuation_date") else date.today())
    scen = forecast.scenario
    rf, erp = cfg["risk_free_rate"], cfg["equity_risk_premium"]
    beta = md.beta if md is not None and md.beta is not None else cfg.get("beta_default", 1.0)
    beta_source = md.beta_source if md is not None else f"Default {beta:.2f}"
    beta_raw = md.beta_raw if md is not None else None
    tax = drivers.value("tax_rate", scen)
    kd_pre = drivers.value("interest_rate", scen)
    ke = capm(rf, beta, erp)
    kd_post = kd_pre * (1 - tax)
    e = fin.market_cap
    dbt = valuation_bridge(fin, vdate)["borrowings"]  # the bridge balance sheet (latest reported), as the bridge
    wacc = wacc_formula(ke, kd_post, e, dbt)
    g = cfg["terminal_growth"]
    if analyst is not None and analyst.terminal_growth is not None:
        g = analyst.terminal_growth
    if wacc - g < min_spread(cfg):
        new_g = wacc - min_spread(cfg)
        warnings.append(f"Terminal growth {g:.2%} too close to WACC {wacc:.2%}; reduced to {new_g:.2%}.")
        g = new_g
    wacc_base, g_base = wacc, g
    wacc, g = scenario_rates(wacc_base, g_base, rf, scen, cfg)  # the active scenario's discount rate and g
    ronic_override = analyst.terminal_ronic if analyst is not None else None
    share = drivers.value("ronic_share", scen)

    wgt = ntm_weight(fin, vdate)  # share of FY1 in the next twelve months (multiples)
    dy = _dividend_yield(fin)
    stub, gap, roll = dcf_timing(fin, vdate, ke, dy)  # DCF from the bridge balance sheet, rolled to the valuation date
    inp = dcf_inputs(forecast, drivers, cfg, stub=stub, roll=roll)
    r = three_stage(inp, wacc, g, share, ronic_override)
    br = _bridge(fin, vdate)
    bnet = bridge_net(fin, vdate)
    shares = fin.shares_cr
    equity = r.ev + bnet  # at the balance-sheet date
    dcf_value = equity / shares * roll
    dcf_12m = dcf_value * (1 + ke - dy)
    if forecast.lines["fcff"][-1] <= 0 or r.fcff[-1] <= 0:
        warnings.append("Final-year FCFF is negative, so the terminal value is negative; DCF value is not meaningful.")
    if inp.roic_raw is None:
        warnings.append(f"Operating invested capital is not positive; current ROIC set to the cap {inp.roic_cap:.0%}.")
    ebitda_10 = inp.ebitda_margin_last * (r.revenue_fade[-1] if r.revenue_fade else inp.sales_last)
    tv_nopat_mult = r.tv / r.nopat_terminal if r.nopat_terminal > 0 else None
    tv_ebitda_mult = r.tv / (ebitda_10 * (1 + g)) if ebitda_10 > 0 else None

    # relative valuation
    pe_notes: List[str] = []
    rel = cfg["relative"]
    pe_hist = historical_pe(fin, md, max_years=int(rel["pe_history_years"]), notes=pe_notes)
    warnings += pe_notes
    pe_cur, pe_cur_src = current_pe(fin)
    band = pe_band(pe_hist, pe_cur, float(rel["pe_reversion"]), float(rel["pe_outlier_multiple"]))
    pe_mean, pe_sd = band.mean, band.sd
    if band.median is not None and pe_cur is not None:
        pe_source = (f"Current {pe_cur:.1f}x ({pe_cur_src}) + {band.reversion:.0%} of the gap to the median "
                     f"{band.median:.1f}x of fiscal-year-end P/E for {', '.join(band.kept)} (month-end traded price / "
                     f"EPS excl. exceptional items on that year's share count)"
                     + (f"; {', '.join(band.excluded)} above {band.outlier_multiple:.0f}x the median excluded"
                        if band.excluded else ""))
    elif band.base is not None:
        pe_source = (f"Current P/E {pe_cur:.1f}x ({pe_cur_src}); fewer than 2 years of P/E history, no reversion"
                     if pe_cur is not None else f"Median historical P/E {band.median:.1f}x (current P/E not meaningful)")
    else:
        pe_source = "Not available"
    pe_mults = {"base": band.base, "bull": band.bull, "bear": band.bear}
    pm = (peers.trimmed("ev_ebitda", float(rel["peer_iqr_k"]), (fin.latest_bs or {}).get("label", ""),
                        int(rel["peer_bs_max_gap_months"])) if peers is not None else None)
    peer_mult = pm.median if pm is not None else None
    peer_mults = {"base": peer_mult, "bull": pm.q3 if pm else None, "bear": pm.q1 if pm else None}
    n_peers = pm.count if pm is not None else 0
    ev_source = (f"Median trailing EV/EBITDA of {n_peers} of {len(peers.peers)} Screener.in peers after the 0x-100x, "
                 f"balance-sheet-date and Tukey (1.5 x IQR) filters" + (f" ({peers.source})" if peers.source else "")
                 if peer_mult is not None else "Not available (fewer than 2 usable peer multiples)")
    # the active scenario's multiples (base: reverted P/E and the trimmed peer median)
    eps_ntm, ebitda_ntm, pe_value, ev_value = _relative_values(forecast, wgt, shares, pe_mults.get(scen),
                                                               peer_mults.get(scen), bnet)
    pe_low = band.bear * eps_ntm if pe_value is not None else None
    pe_high = band.bull * eps_ntm if pe_value is not None else None
    ebitda_ttm = ttm_ebitda(fin)
    cur_ev = current_enterprise_value(fin)
    cur_ev_ebitda = cur_ev / ebitda_ttm if ebitda_ttm and ebitda_ttm > 0 else None

    # target
    weights_cfg = dict(cfg["target_weights"])
    multi_seg = is_multi_segment(fin, cfg)
    seg_open = multi_seg and not (analyst is not None and analyst.sotp)
    ev_zeroed = seg_open and not (peers is not None and peers.analyst_selected)
    if ev_zeroed:
        weights_cfg["ev_ebitda"] = 0.0
        warnings.append("Multi-segment company without a sourced sum-of-the-parts: the single-industry peer "
                        "EV/EBITDA weight is set to 0 until the analyst supplies a SOTP or a peer set.")
    # a leg with a non-positive value is left out of the blend and its weight goes to the others
    values = usable_values({"dcf": dcf_12m, "pe": pe_value, "ev_ebitda": ev_value})
    excluded: Dict[str, str] = {}
    if values["dcf"] is None:
        excluded["dcf"] = f"the DCF equity value is not positive (Rs {dcf_12m:,.0f} a share in 12 months)"
    if pe_mults.get(scen) is not None and eps_ntm <= 0:
        excluded["pe"] = f"next-twelve-months EPS is not positive (Rs {eps_ntm:,.2f})"
    if peer_mults.get(scen) is not None and ev_value is None:
        excluded["ev_ebitda"] = (f"next-twelve-months EBITDA is not positive (Rs {ebitda_ntm:,.0f} Cr)"
                                 if ebitda_ntm <= 0 else "EBITDA at the peer multiple is below net debt and minorities")
    blended, used = blend(values, weights_cfg)
    blend_used = dict(used)
    for m, why in excluded.items():
        warnings.append(f"{METHOD_LABELS[m]} left out of the target: {why}; its weight moved to the other methods.")
    if pe_value is None and "pe" not in excluded:
        warnings.append("P/E value unavailable (no P/E history or negative forward EPS); weight moved to other methods.")
    if ev_value is None and "ev_ebitda" not in excluded:
        warnings.append("EV/EBITDA value unavailable (no peer multiples or negative forward EBITDA); weight moved to "
                        "other methods.")
    sotp_rows, sotp_value = [], None
    rb = getattr(drivers, "revenue_build", None)
    linked = analyst is not None and analyst.sotp_linked
    net_cash = bnet + br["minority_interest"]

    def sotp_for(fc: Forecast):
        """Linked SOTP for a forecast (the active scenario or a scenario column)."""
        base_ntm = ntm(rb.ebitda[0], rb.ebitda[1], wgt)
        k = ntm(fc.lines["ebitda"][0], fc.lines["ebitda"][1], wgt) / base_ntm if base_ntm else 1.0
        rows_, val_ = linked_sotp(rb, analyst.sotp, wgt, k, net_cash, analyst.sotp_other_adjustment_cr, shares,
                                  scenario=fc.scenario, cfg=cfg)
        return rows_, val_, k

    sotp_k = None
    if linked:
        sotp_rows, sotp_value, sotp_k = sotp_for(forecast)
    elif analyst is not None and analyst.sotp:
        sotp_rows, sotp_ev = analyst.sotp_rows()
        sotp_value = (sotp_ev + bnet - analyst.sotp_other_adjustment_cr) / shares
    if sotp_value is not None:
        target, method = sotp_value, "sotp"
        used = {"sotp": 1.0}
    else:
        target, method = blended, "blend"
    upside = target / fin.price - 1
    etr = upside + dy
    rating = rating_for(etr, cfg)

    # exit-multiple cross-check: current EV / EBITDA on final explicit EBITDA, discounted at t = 5
    exit_multiple = exit_value = None
    n_exp = len(forecast.years)
    if cur_ev_ebitda is not None:
        exit_multiple = cur_ev_ebitda
        # discounted from the end of the final explicit year (stub + 4 years after the valuation date)
        exit_ev = r.sum_pv_explicit + forecast.lines["ebitda"][-1] * exit_multiple / (1 + wacc) ** sum(
            r.year_fraction[:n_exp])
        exit_value = (exit_ev + bnet) / shares * roll

    w_list = [wacc + s for s in WACC_STEPS]
    g_list = [g + s for s in G_STEPS]
    grid = [[dcf_per_share(inp, w, gg, share, bnet, shares, ronic_override) for gg in g_list] for w in w_list]

    gm_grid: List[List[Optional[float]]] = []
    if compute_extras:
        for gs in GROWTH_STEPS:
            row = []
            for ms in MARGIN_STEPS:
                d2 = copy.deepcopy(drivers)
                for key, step in (("sales_growth", gs), ("ebitda_margin", ms)):
                    it = d2.items[key]
                    it.base, it.bull, it.bear = it.base + step, it.bull + step, it.bear + step
                fc2 = run_forecast(fin, d2, scen, len(forecast.years))
                row.append(dcf_per_share(dcf_inputs(fc2, d2, cfg, stub=stub, roll=roll), wacc, g, share, bnet, shares,
                                         ronic_override))
            gm_grid.append(row)

    scen_vals: Dict[str, ScenarioValue] = {}
    pw = None
    if compute_extras:
        probs = cfg["scenarios"].get("probabilities", {"bull": 0.25, "base": 0.5, "bear": 0.25})
        for s in ("bull", "base", "bear"):
            fc_s = forecast if s == scen else run_forecast(fin, drivers, s, len(forecast.years))
            inp_s = dcf_inputs(fc_s, drivers, cfg, stub=stub, roll=roll)
            w_s, g_s = scenario_rates(wacc_base, g_base, rf, s, cfg)
            r_s = three_stage(inp_s, w_s, g_s, drivers.value("ronic_share", s), ronic_override)
            dcf_s = (r_s.ev + bnet) / shares * roll
            dcf_s12 = dcf_s * (1 + ke - dy)
            eps_s, ebitda_s, pe_s, ev_s = _relative_values(fc_s, wgt, shares, pe_mults[s], peer_mults[s], bnet)
            # same rule as the target: non-positive legs out; no usable leg = no equity value in that scenario (0)
            tgt_s, _ = blend(usable_values({"dcf": dcf_s12, "pe": pe_s, "ev_ebitda": ev_s}), weights_cfg)
            if linked:  # the linked SOTP replaces the blend in every scenario too
                tgt_s = sotp_for(fc_s)[1]
            scen_vals[s] = ScenarioValue(
                scenario=s, sales_growth=drivers.value("sales_growth", s), ebitda_margin=drivers.value("ebitda_margin", s),
                capex_pct=capex_share(fc_s), ronic=r_s.ronic, dcf_value=dcf_s, dcf_value_12m=dcf_s12,
                pe_value=pe_s, ev_ebitda_value=ev_s, target=tgt_s, expected_total_return=tgt_s / fin.price - 1 + dy,
                probability=probs.get(s, 0.0), revenue_final=fc_s.lines["sales"][-1],
                ebitda_final=fc_s.lines["ebitda"][-1], eps_ntm=eps_s, wacc=w_s, terminal_growth=g_s)
        pw = sum(v.target * v.probability for v in scen_vals.values())

    rev, rev_grid = None, []
    if compute_reverse:
        rev, rev_grid = _reverse_dcf(fin, drivers, scen, wacc, g, fin.price, cfg, ronic_override, valuation_date=vdate,
                                     ke=ke)

    # with a sum of the parts as the target the WACC x g and P/E grids would repeat one number: the grid is the
    # SOTP at every segment multiple (static SOTP: segment value) x (1 + step) and NTM EBITDA x (1 + step)
    sotp_grid: List[List[float]] = []
    if sotp_value is not None:
        if linked:
            ev_attr, const = sum(x["attributable_ev_cr"] for x in sotp_rows), net_cash
        else:
            ev_attr, const = sotp_ev, bnet
        const -= analyst.sotp_other_adjustment_cr
        sotp_grid = [[(ev_attr * (1 + m) * (1 + e_) + const) / shares for e_ in SOTP_EBITDA_STEPS]
                     for m in SOTP_MULT_STEPS]

    # target sensitivity: only the DCF (WACC x g) or the P/E value (multiple x NTM EPS) changes
    def target_with(**changed) -> Optional[float]:
        if sotp_value is not None:
            return sotp_value
        if any(x is None for x in changed.values()):
            return None
        vals = dict(values, **changed)  # the weights used stay; a leg left out of the target has none
        return sum(vals[m] * w for m, w in blend_used.items())

    dk = (1 + ke - dy)
    tgt_wg = ([] if sotp_value is not None else
              [[target_with(dcf=(x * dk if x is not None else None)) for x in row] for row in grid])
    pe_used = pe_mults.get(scen)
    sens_pe, sens_eps, tgt_pe = [], [], []
    if pe_value is not None and pe_used is not None and sotp_value is None:
        sens_pe = [pe_used * (1 + s) for s in PE_STEPS]
        sens_eps = [eps_ntm * (1 + s) for s in EPS_STEPS]
        tgt_pe = [[target_with(pe=m * e) for e in sens_eps] for m in sens_pe]

    years10 = list(forecast.years) + [forecast.years[-1] + k for k in range(1, inp.n_fade + 1)]
    return Valuation(
        rf=rf, erp=erp, beta=beta, beta_raw=beta_raw, beta_source=beta_source, ke=ke, kd_pre=kd_pre, tax_rate=tax,
        kd_post=kd_post, market_cap=e, debt=dbt, weight_equity=e / (e + dbt), weight_debt=dbt / (e + dbt), wacc=wacc,
        terminal_growth=g, years=years10, stage=["explicit"] * n_exp + ["fade"] * inp.n_fade, fcff=r.fcff,
        revenue_fade=r.revenue_fade, growth_fade=r.growth_fade, nopat_fade=r.nopat_fade,
        reinvestment_rate_fade=r.reinvestment_rate_fade, reinvestment_fade=r.reinvestment_fade,
        reinvestment=list(forecast.lines["reinvestment"]) + r.reinvestment_fade,
        reinvestment_rate=[reinvestment_rate(x, y) for x, y in zip(forecast.lines["reinvestment"],
                                                                    forecast.lines["nopat"])] + r.reinvestment_rate_fade,
        periods=r.periods, discount_factors=r.dfs, pv_fcff=r.pvs,
        sum_pv_explicit=r.sum_pv_explicit, sum_pv_fade=r.sum_pv_fade, sum_pv=r.sum_pv, roic_raw=inp.roic_raw,
        roic=r.roic, roic_capped=inp.roic_raw is not None and inp.roic_raw > inp.roic_cap, ronic=r.ronic,
        ronic_capped=r.ronic_capped,
        ronic_source=("Analyst input" if ronic_override is not None else
                      f"WACC + {share:.0%} x (ROIC - WACC), floored at WACC, capped at ROIC and at "
                      f"{inp.ronic_cap:.0%}"),
        terminal_value=r.tv, pv_terminal_value=r.pv_tv, enterprise_value=r.ev,
        tv_share=r.pv_tv / r.ev if r.ev else 0.0, tv_nopat_multiple=tv_nopat_mult, tv_ebitda_multiple=tv_ebitda_mult,
        cash=br["cash"], investments=br["investments"], borrowings=br["borrowings"],
        minority_interest=br["minority_interest"], equity_value=equity, shares_cr=shares, dcf_value=dcf_value,
        dividend_yield=dy, dcf_value_12m=dcf_12m, pe_history=pe_hist, pe_mean=pe_mean, pe_sd=pe_sd,
        pe_source=pe_source, ntm_weight=wgt, ntm_eps=eps_ntm, ntm_ebitda=ebitda_ntm, pe_value=pe_value,
        pe_low=pe_low, pe_high=pe_high, peer_ev_ebitda=peer_mult, peer_count=n_peers, ev_ebitda_value=ev_value,
        ev_source=ev_source, current_ev=cur_ev, current_ev_ebitda=cur_ev_ebitda, current_pe=fin.pe,
        sotp_value=sotp_value, sotp=sotp_rows, method_values=values, weights=used, target_method=method,
        target_price=target, price=fin.price, upside=upside, expected_total_return=etr, rating=rating,
        valuation_date=vdate.isoformat(), exit_multiple=exit_multiple, exit_value=exit_value,
        sensitivity_wacc=w_list, sensitivity_g=g_list, sensitivity_grid=grid, sens_growth=list(GROWTH_STEPS),
        sens_margin=list(MARGIN_STEPS), sens_gm_grid=gm_grid, scenarios=scen_vals, prob_weighted_value=pw,
        reverse_dcf_growth=rev, warnings=warnings, year_fraction=list(r.year_fraction),
        bridge_date=bridge_date(fin, vdate), pe_band=band, pe_current_source=pe_cur_src, peer_multiple=pm,
        multi_segment=multi_seg, multi_segment_open=seg_open, ev_weight_zeroed=ev_zeroed,
        wacc_base=wacc_base, terminal_growth_base=g_base, reverse_dcf_grid=rev_grid, target_grid_wacc_g=tgt_wg,
        sens_pe=sens_pe, sens_eps=sens_eps, target_grid_pe_eps=tgt_pe,
        sotp_linked=linked, sotp_net_cash=net_cash if linked else None, sotp_scale=sotp_k,
        target_grid_sotp=sotp_grid, excluded_methods=excluded, dcf_stub=stub, bridge_gap_years=gap, bridge_roll=roll,
    )


def reverse_dcf_growth(fin: CompanyFinancials, drivers: Drivers, scenario: str, wacc: float, g: float,
                       price: float, cfg: Optional[dict] = None, ronic_override: Optional[float] = None,
                       valuation_date: Optional[date] = None, ke: Optional[float] = None) -> Optional[float]:
    """Revenue growth for the 5 explicit years (all other drivers fixed, fade and terminal stages as in the
    base case) at which the 3-stage DCF value today equals the market price. Without a valuation date the DCF is
    valued at the FY0 year-end (full FY1, annual balance sheet)."""
    return _reverse_dcf(fin, drivers, scenario, wacc, g, price, cfg, ronic_override, valuation_date, ke)[0]


REVERSE_GRID = [x / 100 for x in range(-30, 81)]  # flat 5-year revenue growth rates searched by the reverse DCF


def _reverse_dcf(fin: CompanyFinancials, drivers: Drivers, scenario: str, wacc: float, g: float, price: float,
                 cfg: Optional[dict] = None, ronic_override: Optional[float] = None,
                 valuation_date: Optional[date] = None, ke: Optional[float] = None):
    """(implied growth or None, [(growth, DCF value today) on ``REVERSE_GRID``]). ``ke``: cost of equity for the
    roll from the bridge balance sheet to the valuation date (no roll without it)."""
    cfg = with_defaults(cfg)
    bnet = bridge_net(fin, valuation_date)
    stub, _gap, roll = dcf_timing(fin, valuation_date, ke or 0.0, _dividend_yield(fin) if ke is not None else 0.0)
    share = drivers.value("ronic_share", scenario)

    def value_at(growth: float) -> Optional[float]:
        d2 = copy.deepcopy(drivers)
        it = d2.items["sales_growth"]
        it.base = it.bull = it.bear = growth
        d2.overrides.pop("sales_growth", None)
        d2.paths.pop("sales_growth", None)  # one flat rate for all five years
        fc = run_forecast(fin, d2, scenario, cfg.get("forecast_years", 5))
        return dcf_per_share(dcf_inputs(fc, d2, cfg, stub=stub, roll=roll), wacc, g, share, bnet, fin.shares_cr,
                             ronic_override)

    grid = REVERSE_GRID
    vals = [value_at(gr) for gr in grid]
    table = list(zip(grid, vals))
    bracket = None
    for k in range(len(grid) - 1):
        a, b = vals[k], vals[k + 1]
        if a is not None and b is not None and (a - price) * (b - price) <= 0:
            bracket = k
            break
    if bracket is None:
        return None, table
    lo, hi = grid[bracket], grid[bracket + 1]
    vlo = vals[bracket]
    for _ in range(40):
        mid = (lo + hi) / 2
        vm = value_at(mid)
        if vm is None:
            return None, table
        if (vlo - price) * (vm - price) <= 0:
            hi = mid
        else:
            lo, vlo = mid, vm
    return (lo + hi) / 2, table


@dataclass
class DDMResult:
    """Two-stage dividend discount model on the model's own forecast: a cross-check only (never in the blend, the
    target or the rating). Explicit: forecast DPS, timed and discounted at Ke like the DCF (FY1 stub share,
    mid-period from the bridge balance sheet). Terminal: DPS6 = EPS5 x (1 + g) x (1 - g / ROE5), TV = DPS6 / (Ke - g)
    on the year-5 factor. Value today = (PV of dividends + PV of TV) x (1 + Ke - dividend yield) ^ gap; 12 months =
    today x (1 + Ke - dividend yield). n/a (``reason`` set) when Ke - g is below the minimum spread, ROE5 <= g or
    EPS5 <= 0."""
    years: List[str]
    eps: List[float]
    dps: List[Optional[float]]
    payout: List[Optional[float]]
    frac: List[float]
    period: List[float]
    df: List[float]
    pv: List[float]
    ke: float
    g: float
    min_spread: float
    roe_last: Optional[float]
    payout_terminal: Optional[float]
    dps_terminal: Optional[float]
    tv: Optional[float]
    pv_tv: Optional[float]
    sum_pv: float
    value_bs: Optional[float]
    gap: float
    dividend_yield: float
    value: Optional[float]
    value_12m: Optional[float]
    price: float
    target: float
    vs_price: Optional[float]  # 12-month DDM value / price - 1
    vs_target: Optional[float]  # 12-month DDM value / 12-month target - 1
    reason: Optional[str] = None

    def to_dict(self) -> dict:
        from dataclasses import asdict

        return asdict(self)


def dividend_discount(res, cfg: Optional[dict] = None) -> DDMResult:
    """DDM cross-check for a pipeline result (``fin``, ``forecast``, ``drivers``, ``valuation``); see ``DDMResult``.
    EPS and DPS are the Ratios series (``ratios.extended``), ROE5 the final forecast year's ROE on average equity
    (``ratios.annual``)."""
    from .ratios import annual, extended

    cfg = with_defaults(cfg)
    v, fc, n = res.valuation, res.forecast, res.fin.n
    nf = len(fc.years)
    ext, ann = extended(res), annual(res)
    eps, dps = list(ext["eps"][n:n + nf]), list(ext["dps"][n:n + nf])
    frac, period = list(v.year_fraction[:nf]), list(v.periods[:nf])
    ke, g, spread, dy, gap = v.ke, v.terminal_growth, min_spread(cfg), v.dividend_yield, v.bridge_gap_years
    df = [1.0 / (1.0 + ke) ** p for p in period]
    pv = [(d or 0.0) * x * f for d, x, f in zip(dps, frac, df)]
    payout = [d / e if d is not None and e is not None and e > 0 else None for d, e in zip(dps, eps)]
    roe5, eps5 = ann["roe"][-1], eps[-1]
    reason = None
    if ke - g < spread:
        reason = (f"cost of equity {ke:.2%} minus terminal growth {g:.2%} is below the minimum spread "
                  f"{spread:.2%}")
    elif roe5 is None or roe5 <= g:
        reason = (f"final forecast-year ROE ({'n/a' if roe5 is None else f'{roe5:.2%}'}) is not above terminal "
                  f"growth {g:.2%}, so the terminal payout 1 - g / ROE is not meaningful")
    elif eps5 <= 0:
        reason = f"final forecast-year EPS is not positive (Rs {eps5:,.2f})"
    payout_t = 1.0 - g / roe5 if roe5 is not None and roe5 > g else None
    dps_t = eps5 * (1.0 + g) * payout_t if payout_t is not None and eps5 > 0 else None
    sum_pv = sum(pv)
    tv = pv_tv = value_bs = value = value_12m = vs_price = vs_target = None
    if reason is None:
        tv = dps_t / (ke - g)
        pv_tv = tv * df[-1]
        value_bs = sum_pv + pv_tv
        value = value_bs * (1.0 + ke - dy) ** gap
        value_12m = value * (1.0 + ke - dy)
        vs_price = value_12m / v.price - 1 if v.price else None
        vs_target = value_12m / v.target_price - 1 if v.target_price else None
    return DDMResult(years=list(fc.year_labels), eps=eps, dps=dps, payout=payout, frac=frac, period=period, df=df,
                     pv=pv, ke=ke, g=g, min_spread=spread, roe_last=roe5, payout_terminal=payout_t,
                     dps_terminal=dps_t, tv=tv, pv_tv=pv_tv, sum_pv=sum_pv, value_bs=value_bs, gap=gap,
                     dividend_yield=dy, value=value, value_12m=value_12m, price=v.price, target=v.target_price,
                     vs_price=vs_price, vs_target=vs_target, reason=reason)


def _main(argv):
    import argparse

    from .pipeline import analyse

    ap = argparse.ArgumentParser(description="Print WACC, DCF, relative values, target and rating.")
    ap.add_argument("symbol")
    ap.add_argument("--cache-dir", default="cache")
    ap.add_argument("--offline", action="store_true")
    a = ap.parse_args(argv)
    res = analyse(a.symbol, cache_dir=a.cache_dir, offline=a.offline)
    v = res.valuation
    print(f"{res.fin.name}: beta {v.beta:.2f} ({v.beta_source})")
    print(f"  Ke {v.ke:.2%}  Kd(post-tax) {v.kd_post:.2%}  WACC {v.wacc:.2%}  g {v.terminal_growth:.2%}")
    print(f"  ROIC {v.roic:.1%}  RONIC {v.ronic:.1%}  TV share {v.tv_share:.0%}")
    print(f"  EV {v.enterprise_value:,.0f} Cr  Equity {v.equity_value:,.0f} Cr  Shares {v.shares_cr:,.2f} Cr")
    print(f"  DCF Rs {v.dcf_value:,.2f} (12m {v.dcf_value_12m:,.2f})  P/E Rs {v.pe_value or 0:,.2f}  "
          f"EV/EBITDA Rs {v.ev_ebitda_value or 0:,.2f}")
    print(f"  Target Rs {v.target_price:,.2f} vs CMP Rs {v.price:,.2f} -> ETR {v.expected_total_return:+.1%} {v.rating}")
    for w in res.warnings:
        print("  warning:", w)
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
