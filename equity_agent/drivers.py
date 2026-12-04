"""Forecast drivers derived from the company's own reported history.

Each driver is the 3-year average (or 3-year CAGR for sales) of the actual ratio,
clamped to a sensible range. Bull / Bear move sales growth by +/- 3 pp, the
EBITDA margin by +/- 1.5 pp and capex by x0.9 / x1.1 (config
``scenarios``). Every value is written to the Drivers sheet where the user can
edit it.

Per-year values: working-capital days glide from the last reported year to the
driver value over ``wc_glide_years`` (so year 1 has no artificial jump), and a
sourced analyst override (``analyst_inputs.json``) replaces the base value for a
given forecast year while keeping the scenario offset.

Revenue growth and EBITDA margin follow a path (``DriverPath``): FY1 from the quarters already reported when there
are any (``quarterly.fy1_anchor``; a scenario offset then applies only to the unreported part of the year), else the
3-year figure, then a straight line to the long-run anchor (``long_run_anchors``, config ``anchors``) in forecast
year 5. For these two drivers base / bull / bear are the long-run anchor +/- the scenario offset.

Reinvestment drivers (decision 7, config ``reinvestment``): sales-to-capital (5-year median, bounded) for growth
capex, the share of a year's growth that needs no growth capex (``non_capex_growth``: 0 unless a sourced analyst
input marks acquired or price-driven growth), the capex scenario multiple, CWIP / capex, retirements % of opening gross block, new leases % of revenue and
lease principal repaid % of opening lease liabilities.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .config import with_defaults
from .financials import SERVICE_COGS_SHARE, CompanyFinancials
from .quarterly import fy1_anchor

SCENARIOS = ("base", "bull", "bear")
GROWTH_OFFSET = 0.03
MARGIN_OFFSET = 0.015
WINDOW = 3
GLIDE_KEYS = ("dso", "dio", "dpo")
PATH_CLAMPS = {"sales_growth": (-0.10, 0.30), "ebitda_margin": (-0.20, 0.60)}  # range of the 3-year figure


@dataclass
class Driver:
    key: str
    label: str
    unit: str  # "pct" or "days"
    historical: Optional[float]
    base: float
    bull: float
    bear: float
    basis: str
    clamped: bool = False
    raw: Optional[float] = None  # value before clamping
    clamp_value: Optional[float] = None  # the history figure after clamping (FY1 start of a path without quarters)

    def value(self, scenario: str) -> float:
        return {"base": self.base, "bull": self.bull, "bear": self.bear}[scenario]


@dataclass
class Override:
    """A sourced analyst value for one forecast year (index 0 = first forecast year)."""
    value: float
    source: str
    kind: str = "analyst"  # "analyst" (driver override) or "build" (revenue build, linked to its Excel sheet)
    # a build that makes its own bull / bear values (metals: the price deck is moved): {"bull": v, "bear": v};
    # the scenario offset of the driver is then not added
    scenario: Optional[Dict[str, float]] = None


@dataclass
class DriverPath:
    """Per-year path of a driver: a first-year (FY1) value, then a straight line to the driver value.

    In a bull / bear scenario the first-year value moves by ``scale`` x the scenario offset (the offset applies only
    to the part of FY1 not yet reported); ``ref`` is the base value the offset is measured from. The path reaches the
    driver value in forecast year index ``years``."""
    start: float
    scale: float
    ref: float
    years: int
    basis: str


@dataclass
class Drivers:
    items: Dict[str, Driver]
    dep_basis: str  # "gross" (on opening gross block) or "net" (on opening net block)
    window_years: List[int]
    notes: List[str] = field(default_factory=list)
    dpo_basis: str = "cogs"  # "cogs" or "expenses" (COGS + operating expenses)
    glide_from: Dict[str, float] = field(default_factory=dict)  # last reported days, per GLIDE_KEYS
    glide_years: int = 2
    overrides: Dict[str, Dict[int, Override]] = field(default_factory=dict)
    paths: Dict[str, DriverPath] = field(default_factory=dict)  # FY1 start + glide (revenue growth, EBITDA margin)
    fy1: object = None  # quarterly.FY1Anchor when FY1 is anchored on reported quarters
    anchors: object = None  # Anchors: long-run revenue growth and EBITDA margin
    # "payments": new leases = % of revenue, principal repaid = % of opening liabilities; "revenue": lease liabilities
    # grow with revenue (principal repaid not reported)
    lease_basis: str = "payments"
    revenue_build: object = None  # revenue_build.RevenueBuild (provided or the top-down fallback)

    def value(self, key: str, scenario: str = "base", t: Optional[int] = None) -> float:
        """Driver value; with ``t`` (forecast year index) the per-year value incl. glide and overrides."""
        item = self.items[key]
        v = item.value(scenario)
        if t is None:
            return v
        ov = self.overrides.get(key, {}).get(t)
        if ov is not None:
            if ov.scenario is not None and scenario in ov.scenario:
                return ov.scenario[scenario]
            return ov.value + (v - item.base)
        p = self.paths.get(key)
        if p is not None:
            if t == 0:
                return p.start + (v - p.ref) * p.scale
            # straight line from the latest earlier pinned year (an analyst input, else FY1) to the driver value
            t0 = max([k for k in self.overrides.get(key, {}) if k < t], default=0)
            v0 = self.value(key, scenario, t0)
            span = p.years - t0
            w = 1.0 if span <= 0 else min(1.0, (t - t0) / span)
            return v0 + (v - v0) * w
        if key in self.glide_from:
            g0 = self.glide_from[key]
            w = min(1.0, (t + 1) / max(1, self.glide_years))
            return g0 + (v - g0) * w
        return v

    def is_overridden(self, key: str, t: int) -> bool:
        return t in self.overrides.get(key, {})

    def __iter__(self):
        return iter(self.items.values())


@dataclass
class Anchors:
    """Long-run values that revenue growth and the EBITDA margin reach in forecast year ``glide_to`` (decision 6)."""
    company_cagr: Optional[float]
    company_span: int  # years in the company CAGR
    peer_cagrs: Dict[str, float]  # symbol -> revenue CAGR over peer_years (peers with every yearly growth rate)
    peer_kept: List[str]  # inside the Tukey fences
    fences: Optional[tuple]  # (lower, upper)
    peer_median: Optional[float]  # median of the kept peers (at least two), else None
    average: float
    floor: float  # terminal growth
    cap: float
    growth: float
    margin_span: int
    margin_median: float
    margin: float  # after the gross-margin cap
    glide_to: int  # forecast year (1 = FY1) in which the anchor is reached
    peer_years: int
    iqr_k: float
    notes: List[str] = field(default_factory=list)


def long_run_anchors(fin: CompanyFinancials, cfg: dict, peers=None, terminal_growth: Optional[float] = None,
                     gross_margin: float = 1.0, fallback_growth: float = 0.0) -> Anchors:
    from .peers import revenue_cagr, tukey_fences

    an = cfg["anchors"]
    L, n = fin.lines, fin.n
    s = L["sales"]
    span = min(int(an["company_years"]), n - 1)
    company = (s[-1] / s[-1 - span]) ** (1 / span) - 1 if span >= 1 and s[-1 - span] > 0 and s[-1] > 0 else None
    py, k = int(an["peer_years"]), float(an["peer_iqr_k"])
    cagrs: Dict[str, float] = {}
    for p in (peers.peers if peers is not None else []):
        v = revenue_cagr(p, py)
        if v is not None:
            cagrs[p.symbol] = v
    fences = tukey_fences(list(cagrs.values()), k)
    kept = [sym for sym, v in cagrs.items() if fences and fences[0] <= v <= fences[1]]
    peer_med = statistics.median([cagrs[x] for x in kept]) if len(kept) >= 2 else None
    notes: List[str] = []
    parts = [x for x in (company, peer_med) if x is not None]
    if parts:
        avg = sum(parts) / len(parts)
    else:
        avg = fallback_growth
        notes.append("Long-run growth anchor: no company CAGR or peer median; the 3-year figure is used.")
    if peer_med is None and company is not None:
        notes.append(f"Long-run growth anchor uses the company's {span}-year CAGR alone (fewer than two peers with "
                     f"{py} years of revenue growth).")
    floor = cfg["terminal_growth"] if terminal_growth is None else terminal_growth
    cap = float(an["growth_cap"])
    growth = min(max(avg, floor), cap)
    ms = min(int(an["margin_years"]), n)
    margins = [L["ebitda"][j] / s[j] for j in range(n - ms, n) if s[j]]
    med = statistics.median(margins) if margins else 0.0
    if med > gross_margin:
        notes.append("Long-run EBITDA margin capped at the gross margin so operating expenses stay positive.")
    return Anchors(company_cagr=company, company_span=span, peer_cagrs=cagrs, peer_kept=kept, fences=fences,
                   peer_median=peer_med, average=avg, floor=floor, cap=cap, growth=growth, margin_span=ms,
                   margin_median=med, margin=min(med, gross_margin), glide_to=int(an["glide_to_year"]),
                   peer_years=py, iqr_k=k, notes=notes)


def _clamp(v: float, lo: float, hi: float):
    c = min(max(v, lo), hi)
    return c, abs(c - v) > 1e-12


def _avg(vals: List[float]) -> Optional[float]:
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def payables_basis(fin: CompanyFinancials) -> str:
    """"cogs" when COGS averages at least SERVICE_COGS_SHARE of total expenses over the driver window, else "expenses"."""
    L = fin.lines
    n = fin.n
    idx = range(n - min(WINDOW, n - 1), n)
    share = _avg([L["cogs"][k] / L["expenses"][k] for k in idx if L["expenses"][k] > 0]) or 0.0
    return "cogs" if share >= SERVICE_COGS_SHARE else "expenses"


def base_year_days(fin: CompanyFinancials, dpo_basis: str) -> Dict[str, float]:
    """Last reported DSO / DIO / DPO, computed exactly like the Working Capital sheet."""
    L = fin.lines
    s, c, e = L["sales"][-1], L["cogs"][-1], L["expenses"][-1]
    pay_base = c if dpo_basis == "cogs" else e
    return {
        "dso": L["receivables"][-1] / s * 365 if s else 0.0,
        "dio": L["inventory"][-1] / c * 365 if c > 0 else 0.0,
        "dpo": L["trade_payables"][-1] / pay_base * 365 if pay_base > 0 else 0.0,
    }


def build_drivers(fin: CompanyFinancials, cfg: Optional[dict] = None, peers=None,
                  terminal_growth: Optional[float] = None) -> Drivers:
    """``peers`` (PeerSet) feeds the long-run growth anchor; ``terminal_growth`` (analyst input) is its floor."""
    cfg = with_defaults(cfg)
    sc = cfg["scenarios"]
    g_off, m_off = sc.get("growth_offset", GROWTH_OFFSET), sc.get("margin_offset", MARGIN_OFFSET)
    capex_mult = sc.get("capex_mult", {"bull": 1.0, "bear": 1.0})
    L = fin.lines
    n = fin.n
    w = min(WINDOW, n - 1)
    idx = list(range(n - w, n))
    notes: List[str] = []
    items: Dict[str, Driver] = {}

    def add(key, label, unit, hist, lo, hi, basis, offset=0.0, default=None):
        raw = hist if hist is not None else default
        if raw is None:
            raw = 0.0
        base, clamped = _clamp(raw, lo, hi)
        if clamped:
            notes.append(f"{label}: historical {raw:.4f} clamped to {base:.4f}.")
        if hist is None and default is not None:
            notes.append(f"{label}: no usable history, default {default:.4f} used.")
        items[key] = Driver(key, label, unit, hist, base, base + offset, base - offset, basis, clamped, raw, base)

    s = L["sales"]
    start = s[n - 1 - w]
    cagr = (s[-1] / start) ** (1.0 / w) - 1 if start > 0 and s[-1] > 0 else None
    add("sales_growth", "Revenue growth (YoY)", "pct", cagr, *PATH_CLAMPS["sales_growth"],
        f"{w}-yr revenue CAGR FY{fin.years[n-1-w] % 100:02d}-FY{fin.years[-1] % 100:02d}", g_off, default=0.0)
    cost_items = ("material + manufacturing + employee cost; service cost structure" if fin.cost_basis == "services"
                  else "material + manufacturing costs")
    add("cogs_pct", "COGS (cost of revenue) % of revenue", "pct", _avg([L["cogs"][k] / s[k] for k in idx if s[k]]),
        0.0, 0.95, f"{w}-yr average ({cost_items})")
    add("ebitda_margin", "EBITDA margin", "pct", _avg([L["ebitda"][k] / s[k] for k in idx if s[k]]),
        *PATH_CLAMPS["ebitda_margin"],
        f"{w}-yr average operating profit margin", m_off)
    gm = 1 - items["cogs_pct"].base  # gross margin: EBITDA margin above it would make operating expenses negative
    # other income excluding exceptional items, on the Income Statement lines (so the Excel history formula ties)
    add("other_income_pct", "Other income % of revenue", "pct",
        _avg([(L["other_income"][k] - L["exceptional_items"][k]) / s[k] for k in idx if s[k]]), 0.0, 0.15,
        f"{w}-yr average, excluding exceptional items")
    rates = []
    for k in idx:
        avg_b = (L["borrowings"][k] + L["borrowings"][k - 1]) / 2 if k > 0 else L["borrowings"][k]
        if avg_b > 1:
            rates.append(L["interest"][k] / avg_b)
    add("interest_rate", "Interest rate on borrowings", "pct", _avg(rates), 0.04, 0.15,
        f"{w}-yr average interest / average borrowings (incl. leases)", default=0.09)
    if fin.gross_block is not None:
        dep_basis = "gross"
        dr = [L["depreciation"][k] / fin.gross_block[k - 1] for k in idx if k > 0 and fin.gross_block[k - 1] > 0]
        label = "Depreciation % of opening gross block"
    else:
        dep_basis = "net"
        dr = [L["depreciation"][k] / L["fixed_assets"][k - 1] for k in idx if k > 0 and L["fixed_assets"][k - 1] > 0]
        label = "Depreciation % of opening net block"
    add("dep_rate", label, "pct", _avg(dr), 0.01, 0.50, f"{w}-yr average")
    # Forecast PBT has no exceptional items, so the rate is measured on PBT and tax excluding them.
    taxes = []
    for k in idx:
        adj_pbt = L["pbt"][k] - L["exceptional_items"][k]
        if adj_pbt > 0:
            taxes.append((adj_pbt - L["adjusted_pat"][k]) / adj_pbt)
    add("tax_rate", "Effective tax rate (excl. exceptional items)", "pct", _avg(taxes), 0.0, 0.40,
        f"{w}-yr average of (adjusted PBT - adjusted PAT) / adjusted PBT", default=0.2517)
    mins = [-L["minority_share"][k] / L["net_profit"][k] for k in idx if L["net_profit"][k] > 0]
    add("minority_pct", "Minority share % of PAT", "pct", _avg(mins), -0.50, 0.50,
        f"{w}-yr average of Screener minority share / PAT", default=0.0)
    # ---- reinvestment (decision 7): capex = maintenance + growth, CWIP, retirements, leases ---------------- #
    rv = cfg["reinvestment"]
    ny = min(int(rv["sales_to_capital_years"]), n)
    lo, hi = rv["sales_to_capital_bounds"]
    s2c = [s[k] / cap for k in range(n - ny, n)
           if (cap := L["fixed_assets"][k] + L["cwip"][k] - L["lease_liabilities"][k]) > 0]
    add("sales_to_capital", "Sales-to-capital (x) for growth capex", "x",
        statistics.median(s2c) if s2c else None, float(lo), float(hi),
        f"{ny}-yr median revenue / (net block + CWIP - lease liabilities); growth capex = increase in revenue / "
        f"this", default=float(hi))
    # sourced lever (analyst input only, 0 otherwise): revenue growth that needs no growth capex
    items["non_capex_growth"] = Driver(
        "non_capex_growth", "Revenue growth needing no growth capex (acquired or price-driven), points", "pct", None,
        0.0, 0.0, 0.0, "0 unless a sourced analyst input marks part of a year's growth as acquired (deal already "
        "paid for) or price-driven; that part is taken out of the growth-capex base")
    items["capex_mult"] = Driver("capex_mult", "Capex scenario multiple (x maintenance + growth capex)", "x", None,
                                 1.0, float(capex_mult.get("bull", 1.0)), float(capex_mult.get("bear", 1.0)),
                                 "config/market.json scenarios capex_mult")
    add("cwip_ratio", "Capital work in progress / capex (x)", "x",
        _avg([L["cwip"][k] / L["capex"][k] for k in idx if L["capex"][k] > 0]), 0.0, float(rv["cwip_ratio_max"]),
        f"{w}-yr average year-end CWIP / capex; forecast CWIP = this x capex", default=0.0)
    if fin.gross_block is not None:
        gb, ad = fin.gross_block, fin.acc_dep
        add("retire_rate", "Retirements % of opening gross block", "pct",
            _avg([(ad[k - 1] + L["depreciation"][k] - ad[k]) / gb[k - 1] for k in idx if k > 0 and gb[k - 1] > 0]),
            0.0, 0.30, f"{w}-yr average (opening accumulated depreciation + depreciation - closing) / opening gross "
                       "block; fully depreciated assets leave both balances", default=0.0)
    else:
        items["retire_rate"] = Driver("retire_rate", "Retirements % of opening gross block", "pct", None, 0.0, 0.0,
                                      0.0, "No gross block reported: depreciation on the net block, no retirements")
    lease, rep = L["lease_liabilities"], L["lease_repaid"]
    if any(lease[k] for k in idx) and not any(rep[k] for k in idx):
        lease_basis = "revenue"
        notes.append("Lease principal repaid not reported: lease liabilities grow with revenue.")
    else:
        lease_basis = "payments"
    add("lease_repay_rate", "Lease principal repaid % of opening lease liabilities", "pct",
        _avg([rep[k] / lease[k - 1] for k in idx if k > 0 and lease[k - 1] > 0]) if lease_basis == "payments"
        else None, 0.0, 1.0, f"{w}-yr average Screener 'Financial liabilities' (financing cash flow) / opening lease "
                             "liabilities; also the proxy for right-of-use depreciation", default=0.0)
    add("lease_add_pct", "New leases (right-of-use additions) % of revenue", "pct",
        _avg([(lease[k] - lease[k - 1] + rep[k]) / s[k] for k in idx if k > 0 and s[k]])
        if lease_basis == "payments" else None, 0.0, 0.20,
        f"{w}-yr average (change in lease liabilities + principal repaid) / revenue" if lease_basis == "payments"
        else "Not used: lease liabilities grow with revenue (principal repaid not reported)", default=0.0)
    add("dso", "Receivable days (DSO)", "days", _avg([L["receivables"][k] / s[k] * 365 for k in idx if s[k]]), 0, 365,
        f"{w}-yr average receivables / revenue x 365")
    c = L["cogs"]
    add("dio", "Inventory days (DIO)", "days", _avg([L["inventory"][k] / c[k] * 365 for k in idx if c[k] > 0]), 0, 365,
        f"{w}-yr average inventory / COGS x 365", default=0.0)
    # When COGS is still a small part of costs (no employee line to add for a service business), payables / COGS
    # explodes, so payable days are measured on total expenses instead.
    dpo_basis = payables_basis(fin)
    base_cost = c if dpo_basis == "cogs" else L["expenses"]
    add("dpo", "Payable days (DPO)" + ("" if dpo_basis == "cogs" else " on total expenses"), "days",
        _avg([L["trade_payables"][k] / base_cost[k] * 365 for k in idx if base_cost[k] > 0]), 0, 365,
        f"{w}-yr average trade payables / "
        f"{'COGS' if dpo_basis == 'cogs' else f'total expenses (COGS < {SERVICE_COGS_SHARE:.0%} of costs)'} x 365",
        default=0.0)
    add("dividend_payout", "Dividend payout", "pct", _avg([L["dividend_payout"][k] for k in idx]), 0.0, 1.0,
        f"{w}-yr average reported payout")
    oca = L["other_asset_items"][-1] / s[-1]
    add("other_ca_pct", "Other operating assets % of revenue", "pct", oca, 0.0, 1.0,
        "Last reported year (other asset items; loans & advances are held flat as non-operating)")
    ol = (L["other_liability_items"][-1] + L["advance_from_customers"][-1]) / s[-1]
    add("other_liab_pct", "Other liabilities % of revenue", "pct", ol, 0.0, 3.0,
        "Last reported year (other liability items + customer advances)")
    share = cfg["ronic_premium_share"]
    items["ronic_share"] = Driver("ronic_share", "Terminal RONIC: share of ROIC premium over WACC kept", "pct", None,
                                  share["base"], share["bull"], share["bear"],
                                  "Terminal return on new capital = WACC + share x (current ROIC - WACC)")
    glide_from = base_year_days(fin, dpo_basis)
    anchor, q_notes = fy1_anchor(fin)
    notes += q_notes
    paths: Dict[str, DriverPath] = {}
    fy1 = f"FY{(fin.years[-1] + 1) % 100:02d}E"
    anc = long_run_anchors(fin, cfg, peers, terminal_growth, gm, items["sales_growth"].base)
    notes += anc.notes
    fy_lr = f"FY{(fin.years[-1] + anc.glide_to) % 100:02d}E"
    pm = (f"peer median {anc.peer_years}-yr CAGR {anc.peer_median:.1%} ({len(anc.peer_kept)} of "
          f"{len(anc.peer_cagrs)} peers after Tukey trimming)" if anc.peer_median is not None else "no peer median")
    co = f"{anc.company_span}-yr company CAGR {anc.company_cagr:.1%}" if anc.company_cagr is not None else "no CAGR"
    long_run = {
        "sales_growth": (anc.growth, g_off, f"Long-run anchor ({fy_lr}): average of {co} and {pm}, bounded "
                                            f"{anc.floor:.1%} (terminal growth) to {anc.cap:.0%}"),
        "ebitda_margin": (anc.margin, m_off, f"Long-run anchor ({fy_lr}): {anc.margin_span}-yr median EBITDA margin"
                          + (" (capped at the gross margin)" if anc.margin_median > gm else "")),
    }
    start = {"sales_growth": (anchor.growth, anchor.growth_scale) if anchor else None,
             "ebitda_margin": (anchor.margin, anchor.margin_scale) if anchor else None}
    q_basis = {"sales_growth": "year to date + last year's remaining quarters x (1 + YTD growth)",
               "ebitda_margin": "year-to-date EBITDA + remaining revenue x YTD margin"}
    years = anc.glide_to - 1
    paths: Dict[str, DriverPath] = {}
    for key, (lr, off, basis) in long_run.items():
        it = items[key]
        three_yr = it.clamp_value if key == "sales_growth" else min(it.clamp_value, gm)
        it.base, it.bull, it.bear, it.basis = lr, lr + off, lr - off, basis
        if start[key] is not None:
            s0, scale = start[key]
            sb = f"{fy1} = {q_basis[key]}"
            it.clamped = False  # the 3-year figure is not used
        else:
            s0, scale = three_yr, 1.0
            sb = f"{fy1} = 3-yr figure (no quarter of the year reported)"
        paths[key] = DriverPath(s0, scale, lr, years, sb)
    d = items["ebitda_margin"]
    if d.bull > gm:  # keep operating expenses >= 0 in the bull case
        notes.append("Bull-case EBITDA margin capped at the gross margin so operating expenses stay positive.")
        d.bull = gm
    if anchor is not None and anchor.margin > gm:
        notes.append(f"{fy1} EBITDA margin from reported quarters ({anchor.margin:.1%}) is above the gross margin "
                     "implied by the COGS driver; operating expenses are negative that year.")
    return Drivers(items=items, dep_basis=dep_basis, window_years=[fin.years[k] for k in idx], notes=notes,
                   dpo_basis=dpo_basis, glide_from=glide_from, glide_years=int(cfg.get("wc_glide_years", 2)),
                   paths=paths, fy1=anchor, anchors=anc, lease_basis=lease_basis)


DRIVER_ORDER = [
    "sales_growth", "cogs_pct", "ebitda_margin", "other_income_pct", "interest_rate", "dep_rate", "retire_rate",
    "tax_rate", "minority_pct", "sales_to_capital", "non_capex_growth", "capex_mult", "cwip_ratio", "lease_add_pct", "lease_repay_rate",
    "dso", "dio", "dpo", "dividend_payout", "other_ca_pct", "other_liab_pct", "ronic_share",
]
# drivers with a per-forecast-year value (everything except valuation-only inputs)
YEAR_DRIVERS = [k for k in DRIVER_ORDER if k != "ronic_share"]
