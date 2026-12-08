"""Drivers of the automatic core forecast of a lender, from its own reported history.

Screener gives no usable history of advances and no split between operating costs and provisions, so the core
forecast is driven by the balance-sheet total (formulas: ``docs/upgrade/bank-model.md``):

* ``asset_growth``        growth in total assets
* ``nii_ratio``           net interest income / average total assets (the spread)
* ``other_income_ratio``  other income excluding exceptional items / average total assets
* ``expense_ratio``       (expenses + depreciation) / average total assets: operating costs AND provisions
* ``tax_rate``, ``minority_pct``, ``dividend_payout``
* balance-sheet shares held at the last reported year: other liabilities, investments and fixed assets as a share
  of total assets, deposits as a share of deposits + borrowings

The four path drivers start in FY1 from what is already reported (flows: year-to-date quarters + last year's
remaining quarters x (1 + year-to-date growth), as in the industrial model; assets: the half-year balance sheet,
annualised) and move in a straight line to a long-run anchor reached in forecast year 5: the median of the
company's own last 10 years (for growth in total assets the lower of the 10-year and the 3-year median, so a
balance sheet is not assumed to re-accelerate). Bull / bear (roadmap step 4): asset growth and the spread move by
an offset; the combined expense ratio moves to the 25th / 75th percentile of the company's own 10 years, because
it is the only place a credit cycle can show.
"""
from __future__ import annotations

import copy
import statistics
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from ..config import with_defaults
from ..drivers import Driver, DriverPath, Drivers
from ..quarterly import RECONCILE_TOL, prior_label
from .financials import BankFinancials

PATH_KEYS = ("asset_growth", "nii_ratio", "other_income_ratio", "expense_ratio")
BANK_DRIVER_ORDER = ["asset_growth", "nii_ratio", "other_income_ratio", "expense_ratio", "tax_rate", "minority_pct",
                     "dividend_payout", "other_liab_share", "deposit_share", "investment_share", "fixed_asset_share",
                     "cost_to_income", "credit_cost_mult", "excess_return_share"]
CLAMPS = {"asset_growth": (-0.05, 0.35), "nii_ratio": (0.0, 0.25), "other_income_ratio": (-0.02, 0.15),
          "expense_ratio": (0.0, 0.25), "tax_rate": (0.0, 0.40), "minority_pct": (-0.50, 0.50),
          "dividend_payout": (0.0, 1.0)}
FLOW_GROWTH_BOUNDS = (-0.5, 1.0)  # a year-to-date growth outside this range does not anchor FY1 (tiny or one-off base)
# quarterly rows behind each flow (Screener shows depreciation inside quarterly expenses for banks and as its own
# row for NBFCs; expenses + depreciation covers both)
FLOW_ROWS = {"nii_ratio": (("interest_earned", 1), ("interest_expended", -1)),
             "other_income_ratio": (("other_income", 1),),
             "expense_ratio": (("expenses", 1), ("depreciation", 1))}
FLOW_LINES = {"nii_ratio": "nii", "other_income_ratio": "other_income", "expense_ratio": "operating_cost"}
FLOW_LABELS = {"nii_ratio": "net interest income", "other_income_ratio": "other income",
               "expense_ratio": "expenses incl. depreciation"}


def quartile(vals: List[float], q: float) -> float:
    """Excel QUARTILE.INC / PERCENTILE.INC: linear interpolation on the sorted values."""
    s = sorted(vals)
    if len(s) == 1:
        return s[0]
    pos = q * (len(s) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


@dataclass
class FlowAnchor:
    """FY1 of one profit-and-loss flow from the reported quarters (the industrial FY1 rule)."""
    key: str  # the driver it feeds
    reported: List[str]
    remaining: List[str]
    ytd: float
    prior: float  # the same quarters a year earlier
    remaining_ly: float  # last year's quarters not yet reported for FY1
    base: float  # FY0 annual figure
    fy0_quarters: float  # sum of FY0's four quarters (reconciliation with ``base``)

    @property
    def ytd_growth(self) -> float:
        return self.ytd / self.prior - 1

    @property
    def remaining_fy1(self) -> float:
        return self.remaining_ly * (1 + self.ytd_growth)

    @property
    def fy1(self) -> float:
        return self.ytd + self.remaining_fy1

    @property
    def scale(self) -> float:
        """Share of FY1 not yet reported: a scenario offset applies to this part only."""
        return self.remaining_fy1 / self.fy1 if self.fy1 else 1.0

    def to_dict(self) -> dict:
        return {"driver": self.key, "quarters_reported": list(self.reported), "quarters_remaining": list(self.remaining),
                "ytd_cr": self.ytd, "same_quarters_last_year_cr": self.prior, "ytd_growth": self.ytd_growth,
                "remaining_quarters_last_year_cr": self.remaining_ly, "remaining_fy1e_cr": self.remaining_fy1,
                "fy1e_cr": self.fy1, "fy0_annual_cr": self.base, "fy0_quarters_cr": self.fy0_quarters,
                "unreported_share": self.scale}


def flow_anchors(fin: BankFinancials):
    """({driver key: FlowAnchor}, notes) for net interest income, other income and expenses."""
    q, labs = fin.quarters, fin.quarter_labels
    fy0, fy1 = fin.years[-1], fin.years[-1] + 1
    label = f"FY{fy1 % 100:02d}E"
    if not q or not labs:
        return {}, [f"{label}: no quarterly results, so the year is not anchored on reported quarters."]
    pos = {lab: i for i, lab in enumerate(labs)}

    def val(key: str, lab: str) -> Optional[float]:
        tot = 0.0
        for row, sign in FLOW_ROWS[key]:
            vals = q.get(row)
            v = vals[pos[lab]] if vals is not None and lab in pos and pos[lab] < len(vals) else None
            if v is None:
                if row == "depreciation":
                    continue  # not shown separately: it is inside expenses
                return None
            tot += sign * v
        return tot

    reported = [lab for lab in labs if fin.quarter_fy(lab) == fy1 and val("nii_ratio", lab) is not None]
    if not reported:
        return {}, []
    fy0_q = [lab for lab in labs if fin.quarter_fy(lab) == fy0]
    prior = [prior_label(lab) for lab in reported]
    months = {lab[:3] for lab in reported}
    remaining = [lab for lab in fy0_q if lab[:3] not in months]
    if len(fy0_q) != 4 or any(p not in fy0_q for p in prior) or len(reported) + len(remaining) != 4:
        return {}, [f"{label}: last year's quarters are incomplete, so the year is not anchored on the "
                    f"{len(reported)} reported quarter(s)."]
    out: Dict[str, FlowAnchor] = {}
    notes: List[str] = []
    for key in FLOW_ROWS:
        vals = {lab: val(key, lab) for lab in reported + fy0_q}
        name = FLOW_LABELS[key]
        if any(v is None for v in vals.values()):
            notes.append(f"{label} {name}: a quarter is not reported; the 3-year ratio is used.")
            continue
        s = lambda ls: sum(vals[x] for x in ls)
        a = FlowAnchor(key=key, reported=reported, remaining=remaining, ytd=s(reported), prior=s(prior),
                       remaining_ly=s(remaining), base=fin.lines[FLOW_LINES[key]][-1], fy0_quarters=s(fy0_q))
        lo, hi = FLOW_GROWTH_BOUNDS
        if min(vals.values()) <= 0 or a.base <= 0 or not lo <= a.ytd_growth <= hi:
            notes.append(f"{label} {name}: the reported quarters are not a usable base (a quarter at or below zero, "
                         f"or year-to-date growth outside {lo:.0%} to {hi:+.0%}); the 3-year ratio is used.")
            continue
        gap = a.fy0_quarters / a.base - 1
        if abs(gap) > RECONCILE_TOL:
            notes.append(f"FY{fy0 % 100:02d} quarters of {name} add up to {gap:+.1%} vs the annual figure; "
                         f"{label} is built from the quarterly figures as reported.")
        out[key] = a
    return out, notes


@dataclass
class BankAnchors:
    """Long-run values (reached in forecast year ``glide_to``) and the history they come from."""
    years: List[str]  # fiscal years in the window, e.g. FY17 ... FY26
    history: Dict[str, List[float]]  # per path driver: the yearly ratios in the window
    median: Dict[str, float]
    p25: Dict[str, float]
    p75: Dict[str, float]
    recent: Dict[str, float]  # 3-year figure (median for growth, average for the ratios)
    glide_to: int
    growth_floor: float
    growth_cap: float
    half_year: Optional[dict] = None  # FY1 asset growth from the half-year balance sheet, when there is one
    regime_shift: Optional[dict] = None  # detected structural break shortening the anchor window, when present
    notes: List[str] = field(default_factory=list)

    @property
    def roa_pre_tax_anchor(self) -> float:
        m = self.median
        return m["nii_ratio"] + m["other_income_ratio"] - m["expense_ratio"]

    @property
    def roa_pre_tax_recent(self) -> float:
        r = self.recent
        return r["nii_ratio"] + r["other_income_ratio"] - r["expense_ratio"]

    def to_dict(self) -> dict:
        return {"years": list(self.years), "history": {k: list(v) for k, v in self.history.items()},
                "median": dict(self.median), "p25": dict(self.p25), "p75": dict(self.p75),
                "recent_3y": dict(self.recent), "glide_to_year": self.glide_to, "growth_floor": self.growth_floor,
                "growth_cap": self.growth_cap, "half_year_asset_growth": self.half_year,
                "regime_shift": copy.deepcopy(self.regime_shift) if self.regime_shift is not None else None,
                "pre_tax_return_on_assets": {"anchor": self.roa_pre_tax_anchor, "recent_3y": self.roa_pre_tax_recent}}


@dataclass
class BankDrivers(Drivers):
    """``Drivers`` (value(), per-year paths, sourced overrides) with the lender anchors."""
    bank_anchors: Optional[BankAnchors] = None
    flows: Dict[str, FlowAnchor] = field(default_factory=dict)
    build: object = None  # bank.build.BankBuild when a sourced bank build replaces the core drivers
    order: List[str] = field(default_factory=lambda: list(BANK_DRIVER_ORDER))

    def __iter__(self):
        return iter(self.items[k] for k in self.order if k in self.items)


def history_ratios(fin: BankFinancials) -> Dict[str, List[Optional[float]]]:
    """Yearly driver ratios for every reported year (None for the first year: no opening balance)."""
    L, n = fin.lines, fin.n
    ta = L["total_assets"]
    out: Dict[str, List[Optional[float]]] = {k: [None] for k in PATH_KEYS}
    for k in range(1, n):
        avg = (ta[k] + ta[k - 1]) / 2
        out["asset_growth"].append(ta[k] / ta[k - 1] - 1)
        out["nii_ratio"].append(L["nii"][k] / avg)
        out["other_income_ratio"].append(L["other_income_normal"][k] / avg)
        out["expense_ratio"].append(L["operating_cost"][k] / avg)
    return out


def half_year_growth(fin: BankFinancials) -> Optional[dict]:
    """FY1 asset growth from a balance sheet reported exactly six months after the year end: (1 + H1 growth)^2 - 1."""
    from ..peers import month_index

    lb = fin.latest_bs or {}
    a, b = month_index(str(lb.get("label", ""))), month_index(fin.period_labels[-1])
    ta0 = fin.lines["total_assets"][-1]
    if a is None or b is None or a - b != 6 or not lb.get("total_assets") or ta0 <= 0:
        return None
    h1 = lb["total_assets"] / ta0 - 1
    return {"label": lb["label"], "total_assets_cr": lb["total_assets"], "half_year_growth": h1,
            "annualised": (1 + h1) ** 2 - 1}


REGIME_LABELS = {
    "nii_ratio": "net interest income / average assets",
    "other_income_ratio": "other income / average assets",
    "expense_ratio": "expenses incl. depreciation / average assets",
    "pre_tax_roa": "pre-tax return on assets",
}


def detect_regime_shift(years0: List[str], win0: Dict[str, List[float]], rs_cfg: dict) -> Optional[dict]:
    """Detect a persistent structural break across candidate splits of the initial anchor window."""
    if not rs_cfg or not rs_cfg.get("enabled", True):
        return None
    span0 = len(years0)
    min_yr = int(rs_cfg.get("min_regime_years", 3))
    if span0 < 2 * min_yr:
        return None
    abs_min = float(rs_cfg.get("abs_min", 0.005))
    mad_mult = float(rs_cfg.get("mad_mult", 6.0))
    mad_floor = float(rs_cfg.get("mad_floor", 0.0005))
    series_map = {
        "nii_ratio": win0["nii_ratio"],
        "other_income_ratio": win0["other_income_ratio"],
        "expense_ratio": win0["expense_ratio"],
        "pre_tax_roa": [a + b - c for a, b, c in zip(win0["nii_ratio"], win0["other_income_ratio"],
                                                     win0["expense_ratio"])],
    }
    best: Optional[dict] = None
    for s in range(min_yr, span0 - min_yr + 1):
        hits = []
        top_hit = None
        for key, vals in series_map.items():
            v1, v2 = vals[:s], vals[s:]
            m1, m2 = statistics.median(v1), statistics.median(v2)
            diff = abs(m2 - m1)
            mad1 = statistics.median(abs(x - m1) for x in v1)
            mad2 = statistics.median(abs(x - m2) for x in v2)
            z = diff / max((mad1 + mad2) / 2, mad_floor)
            if diff >= abs_min and z >= mad_mult:
                hit = {"ratio": key, "pre_median": m1, "post_median": m2, "diff": diff, "z": z}
                hits.append(hit)
                if top_hit is None or z > top_hit["z"]:
                    top_hit = hit
        if top_hit is not None and (best is None or top_hit["z"] > best["z"]):
            best = {
                "split_index": s,
                "break_year": years0[s],
                "full_years": list(years0),
                "post_years": list(years0[s:]),
                "trigger_ratio": top_hit["ratio"],
                "pre_median": top_hit["pre_median"],
                "post_median": top_hit["post_median"],
                "diff": top_hit["diff"],
                "z": top_hit["z"],
                "triggered_ratios": [h["ratio"] for h in hits],
            }
    return best


def build_bank_drivers(fin: BankFinancials, cfg: Optional[dict] = None,
                       terminal_growth: Optional[float] = None) -> BankDrivers:
    cfg = with_defaults(cfg)
    bk = cfg["bank"]
    an, sc = bk["anchors"], bk["scenarios"]
    L, n = fin.lines, fin.n
    notes: List[str] = []
    items: Dict[str, Driver] = {}
    hist = history_ratios(fin)
    span0 = min(int(an["years"]), n - 1)
    w = min(int(an["start_years"]), n - 1)
    win0 = {k: [v for v in hist[k][n - span0:]] for k in PATH_KEYS}
    years0 = [f"FY{y % 100:02d}" for y in fin.years[n - span0:]]
    regime = detect_regime_shift(years0, win0, an.get("regime_shift", {}))
    if regime is not None:
        s = regime["split_index"]
        span = span0 - s
        win = {k: [v for v in hist[k][n - span:]] for k in PATH_KEYS}
        years = [f"FY{y % 100:02d}" for y in fin.years[n - span:]]
        trig = REGIME_LABELS.get(regime["trigger_ratio"], regime["trigger_ratio"])
        notes.append(
            f"Long-run anchor window shortened from {years0[0]}-{years0[-1]} ({span0} years) to "
            f"{years[0]}-{years[-1]} ({span} years) after a regime shift at {regime['break_year']}: "
            f"{trig} shifted from {regime['pre_median']:.2%} ({years0[0]}-{years0[s - 1]} median) to "
            f"{regime['post_median']:.2%} ({years[0]}-{years[-1]} median; z = {regime['z']:.1f})."
        )
    else:
        span = span0
        win = win0
        years = years0
    med = {k: statistics.median(v) for k, v in win.items()}
    pct = sc["expense_percentiles"]
    p25 = {k: quartile(v, float(pct["bull"])) for k, v in win.items()}
    p75 = {k: quartile(v, float(pct["bear"])) for k, v in win.items()}
    recent = {k: (statistics.median(hist[k][n - w:]) if k == "asset_growth" else sum(hist[k][n - w:]) / w)
              for k in PATH_KEYS}
    floor = cfg["terminal_growth"] if terminal_growth is None else terminal_growth
    cap = float(an["growth_cap"])
    hy = half_year_growth(fin)
    anchors = BankAnchors(years=years, history=win, median=med, p25=p25, p75=p75, recent=recent,
                          glide_to=int(an["glide_to_year"]), growth_floor=floor, growth_cap=cap, half_year=hy,
                          regime_shift=regime)
    fy1 = f"FY{(fin.years[-1] + 1) % 100:02d}E"
    fy_lr = f"FY{(fin.years[-1] + anchors.glide_to) % 100:02d}E"
    idx = list(range(n - w, n))

    def add(key, label, unit, hist_value, basis, default=None):
        raw = hist_value if hist_value is not None else (default if default is not None else 0.0)
        lo, hi = CLAMPS[key]
        base = min(max(raw, lo), hi)
        clamped = abs(base - raw) > 1e-12
        if clamped:
            notes.append(f"{label}: historical {raw:.4f} clamped to {base:.4f}.")
        if hist_value is None and default is not None:
            notes.append(f"{label}: no usable history, default {default:.4f} used.")
        items[key] = Driver(key, label, unit, hist_value, base, base, base, basis, clamped, raw, base)

    # ---- path drivers: FY1 start, straight line to the anchor ------------ #
    flows, f_notes = flow_anchors(fin)
    notes += f_notes
    paths: Dict[str, DriverPath] = {}
    # a balance sheet does not re-accelerate: the anchor is the lower of the 10-year and the 3-year median growth
    g_raw = min(med["asset_growth"], recent["asset_growth"])
    g_lr = min(max(g_raw, floor), cap)
    if g_lr != g_raw:
        notes.append(f"Long-run growth in total assets {g_raw:.1%} (lower of the {span}-year median "
                     f"{med['asset_growth']:.1%} and the {w}-year median {recent['asset_growth']:.1%}) bounded to "
                     f"{g_lr:.1%} (terminal growth {floor:.1%} to {cap:.0%}).")
    g_off = float(sc["asset_growth_offset"])
    lo, hi = CLAMPS["asset_growth"]
    if hy is not None:
        g1, g_scale = min(max(hy["annualised"], lo), hi), 0.5
        g_basis = (f"{fy1} = (1 + growth in total assets from {fin.period_labels[-1]} to {hy['label']})^2 - 1 "
                   "(half-year balance sheet, annualised)")
    else:
        g1, g_scale = min(max(recent["asset_growth"], lo), hi), 1.0
        g_basis = f"{fy1} = median growth of the last {w} years (no half-year balance sheet)"
    items["asset_growth"] = Driver(
        "asset_growth", "Growth in total assets (YoY)", "pct", recent["asset_growth"], g_lr, g_lr + g_off,
        g_lr - g_off, f"Long-run anchor ({fy_lr}): the lower of the median yearly growth in total assets of {years[0]}-"
                      f"{years[-1]} ({med['asset_growth']:.1%}) and of the last {w} years "
                      f"({recent['asset_growth']:.1%}), bounded {floor:.1%} (terminal growth) to {cap:.0%}",
        False, g_raw, g1)
    paths["asset_growth"] = DriverPath(g1, g_scale, g_lr, anchors.glide_to - 1, g_basis)
    avg_a1 = L["total_assets"][-1] * (1 + g1 / 2)  # FY1 average total assets, base case
    spread_off = float(sc["spread_offset_share"]) * med["nii_ratio"]
    offsets = {"nii_ratio": (spread_off, -spread_off), "other_income_ratio": (0.0, 0.0),
               "expense_ratio": (p25["expense_ratio"] - med["expense_ratio"],
                                 p75["expense_ratio"] - med["expense_ratio"])}
    labels = {"nii_ratio": "Net interest income / average total assets",
              "other_income_ratio": "Other income / average total assets (excl. exceptional items)",
              "expense_ratio": "Combined expense ratio: (expenses + depreciation) / average total assets"}
    basis_lr = {"nii_ratio": f"Long-run anchor ({fy_lr}): median of {years[0]}-{years[-1]}; bull / bear +/- "
                             f"{float(sc['spread_offset_share']):.0%} of the anchor",
                "other_income_ratio": f"Long-run anchor ({fy_lr}): median of {years[0]}-{years[-1]}",
                "expense_ratio": f"Long-run anchor ({fy_lr}): median of {years[0]}-{years[-1]}; operating costs and "
                                 f"provisions together (Screener does not separate them); bull = "
                                 f"{float(pct['bull']):.0%} percentile, bear = {float(pct['bear']):.0%} percentile "
                                 "of the same years"}
    for key in ("nii_ratio", "other_income_ratio", "expense_ratio"):
        lo, hi = CLAMPS[key]
        lr = min(max(med[key], lo), hi)
        up, dn = offsets[key]
        a = flows.get(key)
        if a is not None:
            start, scale = min(max(a.fy1 / avg_a1, lo), hi), a.scale
            sb = (f"{fy1} = (year to date + last year's remaining quarters x (1 + year-to-date growth)) / {fy1} "
                  "average total assets")
        else:
            start, scale = min(max(recent[key], lo), hi), 1.0
            sb = f"{fy1} = {w}-yr average ratio (not anchored on reported quarters)"
        items[key] = Driver(key, labels[key], "pct", recent[key], lr, lr + up, lr + dn, basis_lr[key],
                            abs(lr - med[key]) > 1e-12, med[key], start)
        paths[key] = DriverPath(start, scale, lr, anchors.glide_to - 1, sb)

    # ---- flat drivers ----------------------------------------------------- #
    taxes = [(p - L["exceptional_items"][k] - L["adjusted_pat"][k]) / (p - L["exceptional_items"][k])
             for k in idx if (p := L["pbt"][k]) - L["exceptional_items"][k] > 0]
    add("tax_rate", "Effective tax rate (excl. exceptional items)", "pct",
        statistics.median(taxes) if taxes else None,
        f"{w}-yr median of (adjusted PBT - adjusted PAT) / adjusted PBT (the median, so one unusual year does not "
        "set the rate)", default=0.2517)
    mins = [-L["minority_share"][k] / L["net_profit"][k] for k in idx if L["net_profit"][k] > 0]
    add("minority_pct", "Minority share % of PAT", "pct", sum(mins) / len(mins) if mins else None,
        f"{w}-yr average of Screener minority share / PAT", default=0.0)
    add("dividend_payout", "Dividend payout", "pct", sum(L["dividend_payout"][k] for k in idx) / len(idx),
        f"{w}-yr average reported payout")
    ta0 = L["total_assets"][-1]
    fund0 = L["funding"][-1]
    last = fin.year_labels[-1].rstrip("A")
    shares = {
        "other_liab_share": ("Other liabilities % of total assets", L["other_liabilities"][-1] / ta0),
        "deposit_share": ("Deposits % of deposits + borrowings", L["deposits"][-1] / fund0 if fund0 > 0 else 0.0),
        "investment_share": ("Investments % of total assets", L["investments"][-1] / ta0),
        "fixed_asset_share": ("Fixed assets incl. CWIP % of total assets",
                              (L["fixed_assets"][-1] + L["cwip"][-1]) / ta0),
    }
    for key, (label, v) in shares.items():
        items[key] = Driver(key, label, "pct", v, v, v, v, f"Last reported year ({last}), held")
    share = cfg["ronic_premium_share"]
    items["excess_return_share"] = Driver(
        "excess_return_share", "Residual income kept after the fade (share of the year-5 level)", "pct", None,
        share["base"], share["bull"], share["bear"],
        "Competition erodes returns above the cost of equity: residual income fades to this share of its year-5 "
        "level (to zero when it is negative), then grows at terminal growth (config ronic_premium_share)")
    if abs(anchors.roa_pre_tax_recent) > 1e-9:
        gap = anchors.roa_pre_tax_anchor / anchors.roa_pre_tax_recent - 1
        notes.append(f"Long-run anchors imply a pre-tax return on assets of {anchors.roa_pre_tax_anchor:.2%} against "
                     f"{anchors.roa_pre_tax_recent:.2%} over the last {w} years ({gap:+.0%}).")
    return BankDrivers(items=items, dep_basis="n/a", window_years=[fin.years[k] for k in idx], notes=notes,
                       paths=paths, bank_anchors=anchors, flows=flows)
