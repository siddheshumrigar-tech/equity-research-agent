"""Valuation of a lender: residual income, own price-to-book history and P/E (formulas: bank-model.md).

Cost of equity
    Ke = Rf + beta x ERP, the CAPM inputs of the industrial model (``config/market.json``; beta = Blume-adjusted
    2-year weekly regression against the Nifty 50). Bull / bear: Ke -/+ 1 point.

Residual income (excess return on equity), valued at the last reported year end (FY0)
    Explicit years t = 1..5:  RI_t = attributable profit_t - Ke x net worth_{t-1}
    Fade years k = 1..5:      RI_{5+k} = RI_{5+k-1} x (1 + g_k) x f_k / f_{k-1}
                              g_k = asset growth of year 5 moving in a straight line to terminal growth g
                              f_k = 1 + (share - 1) x k / 5: residual income fades to ``share`` of its year-5 level
                              (config ``ronic_premium_share``: 50% base, 75% bull, 25% bear; 0 when RI_5 < 0, i.e.
                              returns below the cost of equity converge to it)
    Terminal value            TV = RI_10 x (1 + g) / (Ke - g), discounted with the year-10 factor
    Equity value at FY0       V_0 = net worth_0 + sum RI_t / (1 + Ke)^t + TV / (1 + Ke)^10
    Today and in 12 months    value = V_0 x (1 + Ke - dividend yield)^(1 - s), s = the share of FY1 still ahead of
                              the valuation date; 12-month value = value x (1 + Ke - dividend yield)

Price to book
    Fiscal-year-end P/B of the last 5 years (traded price / book value per share on that year's share count);
    base = current P/B + 50% of the gap to the median (years above 2x the median dropped), bear / bull from 1 SD,
    exactly the industrial P/E rule (``valuation.pe_band``); x book value per share 12 months ahead. Peers' P/B
    and ROE are a cross-check (information and a flag), not a fourth leg.

P/E
    As for industrial companies: ``valuation.historical_pe`` / ``current_pe`` / ``pe_band`` x NTM EPS.

Target = weighted legs (banks 40 / 30 / 30, NBFCs 40 / 25 / 35; renormalised when a leg is unavailable).
Rating on expected total return = target / price - 1 + dividend yield, with the industrial rating bands.

Bank group with a sourced sum of the parts (``bank.build.GroupSOTP``): the legs run on standalone figures with
the investment in subsidiaries at cost C removed from net worth in every year and subsidiary dividends (after
tax) removed from profit; the P/B and P/E multiples are scaled to the bank alone; the subsidiaries are added at
stake x value x (1 - holding-company discount).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional

from ..config import with_defaults
from ..market_data import MarketData
from ..valuation import (_MONTH, PEBand, _label_end, capm, current_pe, historical_pe, min_spread, ntm, ntm_weight,
                         pe_band, pe_share_count, rating_for)
from .drivers import BankDrivers
from .financials import BankFinancials
from .forecast import BankForecast, run_bank_forecast

LEGS = ("residual_income", "pb", "pe")
LEG_LABELS = {"residual_income": "Residual income (rolled forward 12 months)", "pb": "Price to book vs own 5-yr history",
              "pe": "P/E vs own 5-yr history", "subsidiaries": "Subsidiaries (sum of the parts)"}
KE_STEPS = [-0.01, -0.005, 0.0, 0.005, 0.01]
G_STEPS = [-0.01, -0.005, 0.0, 0.005, 0.01]


@dataclass
class RIResult:
    ke: float
    g: float
    share: float  # residual income kept after the fade (0 when the year-5 residual income is negative)
    book_open: List[float]  # opening net worth of every year (explicit: reported / forecast; fade: implied)
    profit: List[float]  # attributable profit, explicit years
    capital_charge: List[float]  # Ke x opening net worth, explicit years
    ri: List[float]  # explicit + fade
    stage: List[str]
    growth_fade: List[float]
    factor_fade: List[float]
    dfs: List[float]
    pvs: List[float]
    sum_pv_explicit: float
    sum_pv_fade: float
    tv: float
    pv_tv: float
    book0: float
    equity_value: float  # at the FY0 year end

    @property
    def tv_share(self) -> float:
        return self.pv_tv / self.equity_value if self.equity_value else 0.0

    @property
    def book_share(self) -> float:
        return self.book0 / self.equity_value if self.equity_value else 0.0


def residual_income(book: List[float], profit: List[float], growth_last: float, ke: float, g: float, share: float,
                    n_fade: int = 5) -> RIResult:
    """``book``: net worth at FY0 and at the end of every explicit year (len = len(profit) + 1)."""
    n = len(profit)
    charge = [ke * book[t] for t in range(n)]
    ri = [profit[t] - charge[t] for t in range(n)]
    keep = share if ri[-1] > 0 else 0.0
    g_f, f_f, f_prev, x = [], [], 1.0, ri[-1]
    for k in range(1, n_fade + 1):
        gk = growth_last + (g - growth_last) * k / n_fade
        fk = 1 + (keep - 1) * k / n_fade
        x = x * (1 + gk) * fk / f_prev if f_prev else 0.0
        g_f.append(gk), f_f.append(fk), ri.append(x)
        f_prev = fk
    dfs = [1.0 / (1.0 + ke) ** t for t in range(1, n + n_fade + 1)]
    pvs = [a * d for a, d in zip(ri, dfs)]
    tv = ri[-1] * (1 + g) / (ke - g)
    pv_tv = tv * dfs[-1]
    sum_e, sum_f = sum(pvs[:n]), sum(pvs[n:])
    return RIResult(ke=ke, g=g, share=keep, book_open=list(book[:n]), profit=list(profit), capital_charge=charge,
                    ri=ri, stage=["explicit"] * n + ["fade"] * n_fade, growth_fade=g_f, factor_fade=f_f, dfs=dfs,
                    pvs=pvs, sum_pv_explicit=sum_e, sum_pv_fade=sum_f, tv=tv, pv_tv=pv_tv, book0=book[0],
                    equity_value=book[0] + sum_e + sum_f + pv_tv)


def book_date(fin: BankFinancials, valuation_date: Optional[date]) -> str:
    """Balance sheet for the current P/B: the latest reported one (half-year when Screener has it) dated on or
    before the valuation date, else the last annual one."""
    label = (fin.latest_bs or {}).get("label")
    if label and valuation_date is not None:
        end = _label_end(label)
        if end is not None and end <= valuation_date:
            return label
    return fin.period_labels[-1]


def current_book(fin: BankFinancials, valuation_date: Optional[date]) -> float:
    label = book_date(fin, valuation_date)
    if fin.latest_bs and label == fin.latest_bs.get("label"):
        return float(fin.latest_bs["total_equity"])
    return fin.lines["total_equity"][-1]


def historical_pb(fin: BankFinancials, md: Optional[MarketData], max_years: int = 5) -> Dict[str, float]:
    """Fiscal-year-end P/B = traded month-end price / (net worth / that year's share count)."""
    if md is None or not (md.month_end_prices_unadj or md.month_end_prices):
        return {}
    prices = md.month_end_prices_unadj or md.month_end_prices
    out: Dict[str, float] = {}
    for k in range(fin.n - 1, -1, -1):
        mon = _MONTH.get(fin.period_labels[k][:3])
        key = f"{fin.years[k]}-{mon:02d}" if mon else None
        book = fin.lines["total_equity"][k]
        if key in prices and book > 0:
            out[f"FY{fin.years[k] % 100:02d}"] = prices[key] / (book / pe_share_count(fin, k))
        if len(out) >= max_years:
            break
    return dict(reversed(list(out.items())))


def scale_band(band: PEBand, factor: float) -> PEBand:
    """A multiple band scaled by ``factor`` (bank-group sum of the parts: the multiple of the bank alone)."""
    s = lambda x: x * factor if x is not None else None
    return PEBand({y: v * factor for y, v in band.history.items()}, {y: v * factor for y, v in band.kept.items()},
                  list(band.excluded), s(band.median), s(band.mean), s(band.sd), s(band.current), s(band.base),
                  s(band.bear), s(band.bull), band.reversion, band.outlier_multiple)


def usable_values(values: Dict[str, Optional[float]]) -> Dict[str, Optional[float]]:
    """Only a positive value per share is a usable leg of the target: a non-positive one is left out (None)."""
    return {m: (x if x is not None and x > 0 else None) for m, x in values.items()}


def blend(values: Dict[str, Optional[float]], weights: Dict[str, float]):
    """(weighted value, weights used): the configured weights renormalised over the legs that have a positive value."""
    clean = usable_values(values)
    avail = {m: w for m, w in weights.items() if clean.get(m) is not None and w > 0}
    tot = sum(avail.values())
    if tot <= 0:
        return 0.0, {}
    used = {m: w / tot for m, w in avail.items()}
    return sum(clean[m] * w for m, w in used.items()), used


@dataclass
class BankScenarioValue:
    scenario: str
    asset_growth: float  # long-run driver values of the scenario
    nii_ratio: float
    expense_ratio: float
    ke: float
    terminal_growth: float
    excess_return_share: float
    ri_value: float
    ri_value_12m: float
    pb_multiple: Optional[float]
    pb_value: Optional[float]
    pe_multiple: Optional[float]
    pe_value: Optional[float]
    subsidiaries_value: float
    target: float
    expected_total_return: float
    probability: float
    eps_ntm: float
    bvps_12m: float
    roe_final: float
    leverage_final: float
    profit_final: float


@dataclass
class BankValuation:
    kind: str
    # cost of equity
    rf: float
    erp: float
    beta: float
    beta_raw: Optional[float]
    beta_source: str
    ke: float  # active scenario
    ke_base: float
    terminal_growth: float
    # residual income
    years: List[int]
    ri: RIResult
    shares_cr: float
    ntm_weight: float
    roll_rate: float  # Ke (base) - dividend yield
    ri_value_fy0: float  # per share at the FY0 year end
    ri_value: float  # per share at the valuation date
    ri_value_12m: float
    dividend_yield: float
    # price to book
    pb_history: Dict[str, float]
    pb_band: Optional[PEBand]
    pb_source: str
    book_date: str
    book_current_cr: float
    bvps_current: float
    bvps_12m: float
    pb_value: Optional[float]
    pb_low: Optional[float]
    pb_high: Optional[float]
    peer_check: Optional[dict]
    # P/E
    pe_history: Dict[str, float]
    pe_band: Optional[PEBand]
    pe_source: str
    pe_current_source: str
    ntm_eps: float
    pe_value: Optional[float]
    pe_low: Optional[float]
    pe_high: Optional[float]
    # target
    method_values: Dict[str, Optional[float]]
    weights_config: Dict[str, float]
    weights: Dict[str, float]
    core_value: float  # weighted legs (the bank alone when a sum of the parts is supplied)
    subsidiaries_value: float  # per share, after the holding-company discount (0 without a sum of the parts)
    target_method: str  # "blend" or "sotp"
    target_price: float
    price: float
    upside: float
    expected_total_return: float
    rating: str
    valuation_date: str
    scenarios: Dict[str, BankScenarioValue]
    prob_weighted_value: Optional[float]
    sensitivity_ke: List[float] = field(default_factory=list)
    sensitivity_g: List[float] = field(default_factory=list)
    sensitivity_grid: List[List[Optional[float]]] = field(default_factory=list)  # RI value today, Ke x g
    target_grid: List[List[Optional[float]]] = field(default_factory=list)  # target on the same grid
    group: Optional[dict] = None  # sum-of-the-parts detail (adjustments, multiple factors, subsidiaries)
    excluded_methods: Dict[str, str] = field(default_factory=dict)  # non-positive legs left out of the blend
    warnings: List[str] = field(default_factory=list)

    @property
    def verdict(self) -> str:
        return self.rating

    @property
    def pb_current(self) -> Optional[float]:
        return self.pb_band.current if self.pb_band else None

    @property
    def pb_base(self) -> Optional[float]:
        return self.pb_band.base if self.pb_band else None

    @property
    def pe_current(self) -> Optional[float]:
        return self.pe_band.current if self.pe_band else None

    @property
    def pe_base(self) -> Optional[float]:
        return self.pe_band.base if self.pe_band else None


def not_meaningful_lender_message(fin: BankFinancials, val: BankValuation) -> Optional[str]:
    """Why the lender cannot be valued by these methods (no positive valuation leg, or target_price <= 0), or None.
    ``bank.pipeline.analyse_lender`` stops the run on it with ``DataValidationError`` (exit 4)."""
    if val.target_price > 0 and val.weights:
        return None
    reasons = list(val.excluded_methods.values())
    if val.target_method == "sotp" and not val.weights:
        reasons.append("no valuation leg of the standalone bank is positive after the sum-of-the-parts adjustments")
    why = "; ".join(reasons) or f"the target is Rs {val.target_price:,.0f} a share"
    return (f"{fin.name} ({fin.symbol}) cannot be valued by these methods (residual income, price to book, "
            f"P/E on forward earnings): {why}. No target or rating is given; a loss-making or capital-impaired "
            "lender needs sourced analyst inputs (a bank_build path to positive returns) or a different method.")


def scenario_ke(ke_base: float, g: float, scenario: str, cfg: dict):
    """(Ke, g) of a scenario: Ke + offset; g unchanged unless it would come closer to Ke than the minimum spread."""
    ke = ke_base + float(cfg["bank"]["scenarios"]["cost_of_equity_offset"].get(scenario, 0.0))
    return ke, min(g, ke - min_spread(cfg))


def core_paths(fin: BankFinancials, drivers: BankDrivers, fc: BankForecast, group=None):
    """(net worth FY0..FY5, attributable profit FY1..FY5) used by every leg. With a sum of the parts the
    investment in subsidiaries at cost comes out of net worth in every year and the subsidiaries' dividends, after
    tax, out of profit (dividends = their FY0 share of average total assets x the year's average assets, capped
    at that year's forecast other income so the removal never exceeds what the forecast holds; review L3)."""
    F = fc.lines
    book = [fin.lines["total_equity"][-1]] + list(F["total_equity"])
    profit = list(F["profit_attributable"])
    removed = [0.0] * len(profit)
    if group is not None:
        ta = fin.lines["total_assets"]
        ratio = group.dividends_cr / ((ta[-1] + ta[-2]) / 2)
        removed = [min(ratio * F["avg_assets"][t], max(0.0, F["other_income"][t]))
                   * (1 - drivers.value("tax_rate", fc.scenario, t)) for t in range(len(profit))]
        book = [b - group.cost_cr for b in book]
        profit = [p - r for p, r in zip(profit, removed)]
    return book, profit, removed


def compute_bank_valuation(fin: BankFinancials, drivers: BankDrivers, forecast: BankForecast,
                           md: Optional[MarketData], cfg: Optional[dict] = None, peers=None, group=None,
                           terminal_growth: Optional[float] = None, valuation_date: Optional[date] = None,
                           compute_extras: bool = True, ke_offset: Optional[float] = None,
                           hold_base_multiples: bool = False, _cached_bands=None) -> BankValuation:
    cfg = with_defaults(cfg)
    bk = cfg["bank"]
    warnings: List[str] = []
    vdate = valuation_date or (date.fromisoformat(cfg["valuation_date"]) if cfg.get("valuation_date")
                               else date.today())
    scen = forecast.scenario
    rf, erp = cfg["risk_free_rate"], cfg["equity_risk_premium"]
    beta = md.beta if md is not None and md.beta is not None else cfg.get("beta_default", 1.0)
    beta_source = md.beta_source if md is not None else f"Default {beta:.2f}"
    ke_base = capm(rf, beta, erp)
    g = cfg["terminal_growth"] if terminal_growth is None else terminal_growth
    if ke_base - g < min_spread(cfg):
        new_g = ke_base - min_spread(cfg)
        warnings.append(f"Terminal growth {g:.2%} too close to the cost of equity {ke_base:.2%}; reduced to "
                        f"{new_g:.2%}.")
        g = new_g
    n_fade = int(cfg.get("fade_years", 5))
    shares = fin.shares_cr
    dy = (fin.dividend_yield or 0.0) / 100.0
    wgt = ntm_weight(fin, vdate)  # share of FY1 still ahead of the valuation date
    roll = 1 + ke_base - dy
    weights_cfg = dict(bk["target_weights"][fin.kind])

    # ---- multiples (the same bands in every scenario) ---------------------- #
    pbc = bk["pb"]
    if _cached_bands is not None:
        b_date, book_now, pb_hist, pb_raw, pb_b, pe_hist, pe_cur_src, pe_b, subs_ps, group_detail = _cached_bands
    else:
        b_date = book_date(fin, vdate)
        book_now = current_book(fin, vdate)
        pb_hist = historical_pb(fin, md, int(pbc["history_years"]))
        pb_cur = fin.market_cap / book_now if book_now > 0 else None
        pb_raw = pe_band(pb_hist, pb_cur, float(pbc["reversion"]), float(pbc["outlier_multiple"]))
        pb_b = pb_raw
        rel = cfg["relative"]
        pe_notes: List[str] = []
        pe_hist = historical_pe(fin, md, max_years=int(rel["pe_history_years"]), notes=pe_notes)
        warnings += pe_notes
        pe_cur, pe_cur_src = current_pe(fin)
        pe_b = pe_band(pe_hist, pe_cur, float(rel["pe_reversion"]), float(rel["pe_outlier_multiple"]))
        subs_ps, group_detail = 0.0, None
        if group is not None:
            # Review L1: the target is 12 months out, so the subsidiaries roll forward with the residual-income factor.
            subs_ps_today = group.value_cr / shares
            subs_ps = subs_ps_today * roll
            sigma = group.value_cr / fin.market_cap  # share of today's market value that is the subsidiaries
            # Review L2: the factors use the same denominators as the current P/B (book at the book date) and the
            # current P/E (trailing-twelve-month earnings when positive, else FY0).
            ttm_pe = fin.ttm.get("profit_for_pe")
            profit_cur = float(ttm_pe) if ttm_pe and ttm_pe > 0 else fin.lines["profit_for_pe"][-1]
            ta = fin.lines["total_assets"]
            div_at = group.dividends_cr * (1 - drivers.value("tax_rate", "base", 0))
            ok = sigma < 1 and book_now > group.cost_cr and profit_cur > div_at
            pb_factor = (1 - sigma) * book_now / (book_now - group.cost_cr) if ok else None
            pe_factor = (1 - sigma) * profit_cur / (profit_cur - div_at) if ok else None
            if not ok:
                warnings.append("Sum of the parts: the subsidiaries' value is not below the market value, or their "
                                "cost / dividends exceed standalone book / profit; the P/B and P/E legs are left out.")
                pb_b = pe_band({}, None)
                pe_b = pe_band({}, None)
            else:
                pb_b, pe_b = scale_band(pb_b, pb_factor), scale_band(pe_b, pe_factor)
            group_detail = {**group.to_dict(), "subsidiaries_value_per_share_today": subs_ps_today,
                            "subsidiaries_value_per_share": subs_ps, "book_for_factor": book_now,
                            "earnings_for_factor": profit_cur,
                            "share_of_market_value": sigma, "pb_multiple_factor": pb_factor,
                            "pe_multiple_factor": pe_factor,
                            "dividend_share_of_average_assets": group.dividends_cr / ((ta[-1] + ta[-2]) / 2)}
    if hold_base_multiples:
        pb_mults = {"base": pb_b.base, "bull": pb_b.base, "bear": pb_b.base}
        pe_mults = {"base": pe_b.base, "bull": pe_b.base, "bear": pe_b.base}
    else:
        pb_mults = {"base": pb_b.base, "bull": pb_b.bull, "bear": pb_b.bear}
        pe_mults = {"base": pe_b.base, "bull": pe_b.bull, "bear": pe_b.bear}

    def legs(fc: BankForecast, s: str):
        if ke_offset is not None and s == scen:
            ke_s = max(min_spread(cfg) + 0.005, ke_base + ke_offset)
            g_s = min(g, ke_s - min_spread(cfg))
        else:
            ke_s, g_s = scenario_ke(ke_base, g, s, cfg)
        book, profit, removed = core_paths(fin, drivers, fc, group)
        n = len(profit)
        share = drivers.value("excess_return_share", s)
        r = residual_income(book, profit, drivers.value("asset_growth", s, n - 1), ke_s, g_s, share, n_fade)
        ri_fy0 = r.equity_value / shares
        ri_now = ri_fy0 * roll ** (1 - wgt)
        ri_12m = ri_now * roll
        bvps12 = ntm(book[1], book[2], wgt) / shares
        eps = ntm(profit[0], profit[1], wgt) / shares
        pb_m, pe_m = pb_mults[s], pe_mults[s]
        pb_v = pb_m * bvps12 if pb_m is not None and pb_m > 0 and bvps12 > 0 else None
        pe_v = pe_m * eps if pe_m is not None and pe_m > 0 and eps > 0 else None
        vals = usable_values({"residual_income": ri_12m, "pb": pb_v, "pe": pe_v})
        core, used = blend(vals, weights_cfg)
        tgt = max(0.0, core + subs_ps) if used else 0.0
        return {"ke": ke_s, "g": g_s, "share": share, "ri": r, "ri_fy0": ri_fy0, "ri_now": ri_now, "ri_12m": ri_12m,
                "bvps12": bvps12, "eps": eps, "values": vals, "core": core, "used": used, "target": tgt,
                "removed": removed, "book": book, "profit": profit}

    a = legs(forecast, scen)
    r = a["ri"]
    excluded: Dict[str, str] = {}
    if a["values"]["residual_income"] is None:
        excluded["residual_income"] = (f"the residual-income value is not positive "
                                       f"(Rs {a['ri_12m']:,.0f} a share in 12 months)")
    if a["values"]["pb"] is None and (pb_mults[scen] is not None or a["bvps12"] <= 0):
        if a["bvps12"] <= 0:
            excluded["pb"] = f"book value per share in 12 months is not positive (Rs {a['bvps12']:,.2f})"
        elif pb_mults[scen] is not None and pb_mults[scen] <= 0:
            excluded["pb"] = f"the price-to-book multiple is not positive ({pb_mults[scen]:.2f}x)"
    if a["values"]["pe"] is None and (pe_mults[scen] is not None or a["eps"] <= 0):
        if a["eps"] <= 0:
            excluded["pe"] = f"next-twelve-months EPS is not positive (Rs {a['eps']:,.2f})"
        elif pe_mults[scen] is not None and pe_mults[scen] <= 0:
            excluded["pe"] = f"the P/E multiple is not positive ({pe_mults[scen]:.1f}x)"
    for m, why in excluded.items():
        warnings.append(f"{LEG_LABELS[m]} left out of the target: {why}; its weight moved to the other methods.")
    if a["values"]["pb"] is None and "pb" not in excluded:
        warnings.append("Price-to-book value unavailable (no price history or book value); weight moved to the "
                        "other methods.")
    if a["values"]["pe"] is None and "pe" not in excluded:
        warnings.append("P/E value unavailable (no P/E history or negative forward EPS); weight moved to the other "
                        "methods.")
    if r.equity_value <= 0:
        warnings.append("Residual income value is not positive: forecast returns are far below the cost of equity.")
    target = a["target"]
    upside = target / fin.price - 1
    etr = upside + dy

    # ---- sources ----------------------------------------------------------- #
    def src(band: PEBand, name: str, cur_src: str, basis: str) -> str:
        if band.median is not None and band.current is not None:
            return (f"Current {band.current:.2f}x ({cur_src}) + {band.reversion:.0%} of the gap to the median "
                    f"{band.median:.2f}x of fiscal-year-end {name} for {', '.join(band.kept)} ({basis})"
                    + (f"; {', '.join(band.excluded)} above {band.outlier_multiple:.0f}x the median excluded"
                       if band.excluded else ""))
        if band.base is not None:
            return f"Current {name} {band.base:.2f}x ({cur_src}); fewer than 2 years of history, no reversion"
        return "Not available"

    scale_note = " scaled to the bank alone (sum of the parts)" if group is not None else ""
    pb_source = src(pb_b, "P/B", f"market cap / net worth at {b_date}",
                    "month-end traded price / book value per share on that year's share count") + scale_note
    pe_source = src(pe_b, "P/E", pe_cur_src, "month-end traded price / EPS excl. exceptional items") + scale_note

    # ---- peer cross-check (information and a flag, not a leg) -------------- #
    peer_check = None
    if peers is not None:
        eq = fin.lines["total_equity"]
        roe_co = fin.lines["net_profit"][-1] / ((eq[-1] + eq[-2]) / 2)
        m_pb, m_roe = peers.median("pb"), peers.median("roe")
        implied = m_pb * roe_co / m_roe if m_pb and m_roe and roe_co > 0 else None
        own = pb_raw.base
        peer_check = {"peer_count": len(peers.usable()), "peer_median_pb": m_pb, "peer_median_roe": m_roe,
                      "company_roe": roe_co, "roe_adjusted_peer_pb": implied, "company_pb_base": own,
                      "ratio": (own / implied if own and implied else None),
                      "ratio_max": float(pbc["peer_ratio_max"]),
                      "basis": "Peer median P/B x (company ROE / peer median ROE); ROE = last fiscal year's net "
                               "profit / average net worth for the company and every peer. Unscaled multiples."}

    # ---- scenarios, sensitivity -------------------------------------------- #
    scen_vals: Dict[str, BankScenarioValue] = {}
    pw = None
    grid, tgrid, ke_list, g_list = [], [], [], []
    if compute_extras:
        probs = cfg["scenarios"].get("probabilities", {"bull": 0.25, "base": 0.5, "bear": 0.25})
        n = len(forecast.years)
        for s in ("bull", "base", "bear"):
            fc_s = forecast if s == scen else run_bank_forecast(fin, drivers, s, n)
            x = a if s == scen else legs(fc_s, s)
            scen_vals[s] = BankScenarioValue(
                scenario=s, asset_growth=drivers.value("asset_growth", s), nii_ratio=drivers.value("nii_ratio", s),
                expense_ratio=drivers.value("expense_ratio", s), ke=x["ke"], terminal_growth=x["g"],
                excess_return_share=x["ri"].share, ri_value=x["ri_now"], ri_value_12m=x["ri_12m"],
                pb_multiple=pb_mults[s], pb_value=x["values"]["pb"], pe_multiple=pe_mults[s],
                pe_value=x["values"]["pe"], subsidiaries_value=subs_ps, target=x["target"],
                expected_total_return=x["target"] / fin.price - 1 + dy, probability=probs.get(s, 0.0),
                eps_ntm=x["eps"], bvps_12m=x["bvps12"], roe_final=fc_s.lines["roe"][-1],
                leverage_final=fc_s.lines["leverage"][-1], profit_final=fc_s.lines["profit_attributable"][-1])
        pw = sum(v.target * v.probability for v in scen_vals.values())
        ke_list = [a["ke"] + s for s in KE_STEPS]
        g_list = [a["g"] + s for s in G_STEPS]
        share = a["share"]
        g5 = drivers.value("asset_growth", scen, len(forecast.years) - 1)
        for k in ke_list:
            row, trow = [], []
            for gg in g_list:
                if k - gg < 0.005:
                    row.append(None), trow.append(None)
                    continue
                rr = residual_income(a["book"], a["profit"], g5, k, gg, share, n_fade)
                v_now = rr.equity_value / shares * roll ** (1 - wgt)
                row.append(v_now)
                t, t_used = blend(dict(a["values"], residual_income=v_now * roll), weights_cfg)
                trow.append((t + subs_ps) if t_used else None)
            grid.append(row), tgrid.append(trow)

    return BankValuation(
        kind=fin.kind, rf=rf, erp=erp, beta=beta, beta_raw=md.beta_raw if md is not None else None,
        beta_source=beta_source, ke=a["ke"], ke_base=ke_base, terminal_growth=a["g"],
        years=list(forecast.years) + [forecast.years[-1] + k for k in range(1, n_fade + 1)], ri=r, shares_cr=shares,
        ntm_weight=wgt, roll_rate=ke_base - dy, ri_value_fy0=a["ri_fy0"], ri_value=a["ri_now"],
        ri_value_12m=a["ri_12m"], dividend_yield=dy, pb_history=pb_hist, pb_band=pb_b,
        pb_source=pb_source, book_date=b_date, book_current_cr=book_now, bvps_current=book_now / shares,
        bvps_12m=a["bvps12"], pb_value=a["values"]["pb"],
        pb_low=(pb_b.bear * a["bvps12"] if a["values"]["pb"] is not None and pb_b.bear is not None and pb_b.bear > 0
                else None),
        pb_high=(pb_b.bull * a["bvps12"] if a["values"]["pb"] is not None and pb_b.bull is not None and pb_b.bull > 0
                 else None), peer_check=peer_check,
        pe_history=pe_hist, pe_band=pe_b, pe_source=pe_source, pe_current_source=pe_cur_src, ntm_eps=a["eps"],
        pe_value=a["values"]["pe"],
        pe_low=(pe_b.bear * a["eps"] if a["values"]["pe"] is not None and pe_b.bear is not None and pe_b.bear > 0
                else None),
        pe_high=(pe_b.bull * a["eps"] if a["values"]["pe"] is not None and pe_b.bull is not None and pe_b.bull > 0
                 else None), method_values=a["values"],
        weights_config=weights_cfg, weights=a["used"], core_value=a["core"], subsidiaries_value=subs_ps,
        target_method="sotp" if group is not None else "blend", target_price=target, price=fin.price, upside=upside,
        expected_total_return=etr, rating=rating_for(etr, cfg), valuation_date=vdate.isoformat(),
        scenarios=scen_vals, prob_weighted_value=pw, sensitivity_ke=ke_list, sensitivity_g=g_list,
        sensitivity_grid=grid, target_grid=tgrid,
        group=(dict(group_detail, profit_removed_cr=a["removed"], net_worth_core_cr=a["book"],
                    profit_core_cr=a["profit"]) if group_detail is not None else None),
        excluded_methods=excluded, warnings=warnings)
