"""Lender Monte Carlo simulation: distribution of the 12-month target around the base case.

Python only (numpy). It never changes the base forecast, the target price, the rating or any other model number;
the workbook shows the result as a stored snapshot when enabled (off by default unless ``--monte-carlo`` or
``EQUITY_AGENT_MONTE_CARLO=1`` is passed).

Each draw samples five normal shocks clipped at +/- ``z_clip`` standard deviations around the base lender path:

* ``asset_growth``        growth in total assets (loan growth with a bank build)
* ``nii_ratio``           net interest income / average total assets
* ``other_income_ratio``  other income / average total assets (excl. exceptional items)
* ``expense_ratio``       expenses incl. provisions / average total assets (cost to income and credit cost with a
                          sourced bank build)
* ``cost_of_equity``      CAPM cost of equity (residual-income discount rate)

The four path-driver dispersions are calibrated from each driver's own historical standard deviation over the
anchor window, clamped to sensible floors and caps (``bank.monte_carlo.sd_bounds`` in ``config/market.json``).
The cost-of-equity shock is ``cost_of_equity_offset / z_at_offset`` (1.0 pp / 1.3 = 0.77 pp). Each trial re-runs
``run_bank_forecast`` and ``compute_bank_valuation`` with P/B and P/E multiples, excess-return fade share and the
12-month roll-forward rate held at the base case. Any trial whose blended target is ``<= 0`` is discarded from the
target distribution and ``valid_trials`` records the count of valued draws.
"""
from __future__ import annotations

import copy
import os
import statistics
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional

from ..config import with_defaults
from ..valuation import rating_for
from .drivers import CLAMPS, PATH_KEYS, BankDrivers, history_ratios
from .financials import BankFinancials
from .forecast import run_bank_forecast
from .valuation import BankValuation, compute_bank_valuation

ENV = "EQUITY_AGENT_MONTE_CARLO"
DEFAULTS = {
    "enabled": False,
    "draws": 2000,
    "seed": 20261204,
    "z_at_offset": 1.3,
    "z_clip": 3.0,
    "histogram_bins": 30,
    "sd_bounds": {
        "asset_growth": [0.015, 0.05],
        "nii_ratio": [0.0015, 0.0075],
        "other_income_ratio": [0.0005, 0.0050],
        "expense_ratio": [0.0020, 0.0080],
    },
}
PERCENTILES = (5, 10, 25, 50, 75, 90, 95)
NOT_VALUED = "NOT VALUED"
SHOCKS = ("asset_growth", "nii_ratio", "other_income_ratio", "expense_ratio", "cost_of_equity")
SHOCK_LABELS = {
    "asset_growth": "Growth in total assets (whole path)",
    "nii_ratio": "Net interest income / average total assets (whole path)",
    "other_income_ratio": "Other income / average total assets (whole path)",
    "expense_ratio": "Combined expense ratio / average total assets (whole path)",
    "cost_of_equity": "Cost of equity",
}
_SCEN = "bull"  # working scenario slot a draw writes its shifted driver values into


def settings(cfg: Optional[dict]) -> dict:
    top = dict((cfg or {}).get("monte_carlo") or {})
    bk = dict(((cfg or {}).get("bank") or {}).get("monte_carlo") or {})
    sd_bounds = {**DEFAULTS["sd_bounds"], **(top.get("sd_bounds") or {}), **(bk.get("sd_bounds") or {})}
    # top-level draws/seed/enabled override bank defaults when explicitly altered by a caller
    merged = {**DEFAULTS, **bk}
    for key in ("enabled", "draws", "seed", "z_at_offset", "z_clip", "histogram_bins"):
        if key in top and top[key] != DEFAULTS.get(key):
            merged[key] = top[key]
        elif key not in bk and key in top:
            merged[key] = top[key]
    merged["sd_bounds"] = sd_bounds
    return merged


def enabled(cfg: Optional[dict] = None, flag: bool = False) -> bool:
    """True when ``flag`` is passed, ``EQUITY_AGENT_MONTE_CARLO`` is truthy, or config ``enabled`` is True."""
    if flag:
        return True
    env = os.environ.get(ENV, "").strip().lower()
    if env:
        return env not in ("0", "false", "no", "off")
    return bool(settings(cfg)["enabled"])


@dataclass
class LenderMonteCarloResult:
    draws: int
    valid_trials: int
    seed: int
    price: float
    base_target: float
    base_rating: str
    target_method: str
    mean: float
    median: float
    sd: float
    percentiles: Dict[str, float]  # "p5", "p10", "p25", "p50", "p75", "p90", "p95"
    prob_above_price: float
    prob_above_base: float
    prob_rating: Dict[str, float]
    not_valued_share: float
    inputs: List[dict]
    z_at_offset: float
    hist_edges: List[float]
    hist_counts: List[int]
    runtime_seconds: float
    targets: List[float] = field(default_factory=list, repr=False)  # valid (> 0) targets, not written to JSON
    note: str = (
        "Stored result of a Python simulation (not live, not part of the target or the rating). Growth in total "
        "assets, net interest income / average assets, other income / average assets, the expense ratio and the "
        "cost of equity are sampled around the base case; each draw runs the lender forecast, residual income, "
        "price to book and P/E. P/B and P/E multiples are held at the base case."
    )

    @property
    def trials(self) -> int:
        return self.draws

    @property
    def std(self) -> float:
        return self.sd

    @property
    def p5(self) -> float:
        return self.percentiles["p5"]

    @property
    def p10(self) -> float:
        return self.percentiles["p10"]

    @property
    def p25(self) -> float:
        return self.percentiles["p25"]

    @property
    def p50(self) -> float:
        return self.percentiles["p50"]

    @property
    def p75(self) -> float:
        return self.percentiles["p75"]

    @property
    def p90(self) -> float:
        return self.percentiles["p90"]

    @property
    def p95(self) -> float:
        return self.percentiles["p95"]

    def to_dict(self) -> dict:
        r2 = lambda x: round(float(x), 2) + 0.0
        r4 = lambda x: round(float(x), 4) + 0.0
        pct = {k: r2(v) for k, v in self.percentiles.items()}
        return {
            "status": "stored snapshot (Python simulation; does not change the target or the rating)",
            "draws": self.draws,
            "valid_trials": self.valid_trials,
            "seed": self.seed,
            "price": r2(self.price),
            "base_target": r2(self.base_target),
            "base_rating": self.base_rating,
            "target_method": self.target_method,
            "mean": r2(self.mean),
            "median": r2(self.median),
            "std": r2(self.sd),
            **pct,
            "prob_above_price": r4(self.prob_above_price),
            "target_distribution": {
                "mean": r2(self.mean),
                "median": r2(self.median),
                "standard_deviation": r2(self.sd),
                "std": r2(self.sd),
                **pct,
            },
            "probability_target_above_price": r4(self.prob_above_price),
            "probability_target_above_base_target": r4(self.prob_above_base),
            "probability_by_rating": {k: r4(v) for k, v in self.prob_rating.items()},
            "draws_without_a_positive_target": r4(self.not_valued_share),
            "inputs": self.inputs,
            "offset_in_standard_deviations": self.z_at_offset,
            "histogram": {"bin_edges": [r2(x) for x in self.hist_edges], "counts": list(self.hist_counts)},
            "runtime_seconds": r2(self.runtime_seconds),
            "note": self.note,
        }


MonteCarloResult = LenderMonteCarloResult


def _two_piece(z: float, up: float, down: float) -> float:
    return z * (up if z >= 0 else down)


def dispersions(fin: BankFinancials, drivers: BankDrivers, cfg: dict) -> Dict[str, dict]:
    """Per shock: 1-SD move on the positive and negative side, unit and calibration basis."""
    st = settings(cfg)
    bounds = st["sd_bounds"]
    sc = cfg["bank"]["scenarios"]
    k = float(st["z_at_offset"])
    an = drivers.bank_anchors
    full = history_ratios(fin)
    out: Dict[str, dict] = {}
    for key in PATH_KEYS:
        if key == "expense_ratio" and drivers.build is not None:
            ci_off = abs(float(sc.get("cost_to_income_offset", 0.02)))
            sd_ci = ci_off / k
            cm = sc.get("credit_cost_mult", {"bull": 0.75, "bear": 1.5})
            out[key] = {
                "up": sd_ci,
                "down": sd_ci,
                "raw_sd": sd_ci,
                "clamped": False,
                "unit": "points",
                "label": "Cost to income and credit cost (bank build, whole path)",
                "basis": (f"bank.scenarios cost_to_income_offset {ci_off:.1%} and credit_cost_mult "
                          f"x{cm.get('bull', 0.75)} / x{cm.get('bear', 1.5)} at {k:.1f} SD"),
            }
            continue
        vals = list(an.history[key]) if an is not None and len(an.history.get(key) or []) >= 2 else [
            x for x in full[key] if x is not None
        ]
        raw = statistics.stdev(vals) if len(vals) >= 2 else 0.0
        lo, hi = float(bounds[key][0]), float(bounds[key][1])
        sd = min(max(raw, lo), hi)
        clamped = abs(sd - raw) > 1e-12
        span = f"{an.years[0]}-{an.years[-1]}" if an is not None and len(an.years) >= 2 else f"{len(vals)} yrs"
        basis = f"{span} own historical SD {raw:.2%}"
        if clamped:
            basis += f", clamped to [{lo:.2%}, {hi:.2%}]"
        out[key] = {
            "up": sd,
            "down": sd,
            "raw_sd": raw,
            "clamped": clamped,
            "unit": "points",
            "label": SHOCK_LABELS[key],
            "basis": basis,
        }
    ke_off = sc.get("cost_of_equity_offset", {"bull": -0.01, "bear": 0.01})
    ke_up = abs(float(ke_off.get("bear", 0.01))) / k
    ke_dn = abs(float(ke_off.get("bull", -0.01))) / k
    out["cost_of_equity"] = {
        "up": ke_up,
        "down": ke_dn,
        "raw_sd": ke_up,
        "clamped": False,
        "unit": "points",
        "label": SHOCK_LABELS["cost_of_equity"],
        "basis": f"bank.scenarios.cost_of_equity_offset {ke_off.get('bull', -0.01):+.1%} / {ke_off.get('bear', 0.01):+.1%} at {k:.1f} SD",
    }
    return out


class _Engine:
    """One draw = shifted lender drivers + cost of equity shock -> run_bank_forecast -> compute_bank_valuation."""

    def __init__(self, fin: BankFinancials, drivers: BankDrivers, val: BankValuation, md, cfg: dict,
                 group=None, terminal_growth: Optional[float] = None):
        self.fin, self.val, self.md, self.cfg = fin, val, md, cfg
        self.group = group
        self.terminal_growth = terminal_growth
        self.vdate = date.fromisoformat(val.valuation_date)
        self.n_years = int(cfg.get("forecast_years", 5))
        self.disp = dispersions(fin, drivers, cfg)
        self.k = float(settings(cfg)["z_at_offset"])
        d = copy.copy(drivers)
        d.items = {key: copy.copy(it) for key, it in drivers.items.items()}
        for it in d.items.values():
            it.bull = it.base
        d.overrides = {key: {t: copy.copy(ov) for t, ov in ovs.items()} for key, ovs in drivers.overrides.items()}
        self.d = d
        self.base = {key: drivers.items[key].base for key in PATH_KEYS}
        self.has_build = drivers.build is not None
        if self.has_build:
            sc = cfg["bank"]["scenarios"]
            self.base_ci = drivers.items["cost_to_income"].base
            self.ci_sd = abs(float(sc.get("cost_to_income_offset", 0.02))) / self.k
            cm = sc.get("credit_cost_mult", {"bull": 0.75, "bear": 1.5})
            self.cc_up = abs(float(cm.get("bear", 1.5)) - 1.0) / self.k
            self.cc_dn = abs(1.0 - float(cm.get("bull", 0.75))) / self.k
        from ..valuation import pe_band

        pbc = cfg["bank"]["pb"]
        pb_cur = fin.market_cap / val.book_current_cr if val.book_current_cr > 0 else None
        pb_raw = pe_band(val.pb_history, pb_cur, float(pbc["reversion"]), float(pbc["outlier_multiple"]))
        group_detail = None
        if val.group is not None:
            group_detail = {k: v for k, v in val.group.items()
                            if k not in ("profit_removed_cr", "net_worth_core_cr", "profit_core_cr")}
        self._cached_bands = (val.book_date, val.book_current_cr, val.pb_history, pb_raw, val.pb_band,
                              val.pe_history, val.pe_current_source, val.pe_band, val.subsidiaries_value,
                              group_detail)

    def target(self, z) -> float:
        """Blended 12-month target for one vector of five shocks (order ``SHOCKS``); ``<= 0`` when unvalued."""
        zg, zn, zo, ze, zk = (float(x) for x in z)
        dsp, d = self.disp, self.d
        for key, zv in (("asset_growth", zg), ("nii_ratio", zn), ("other_income_ratio", zo)):
            lo, hi = CLAMPS[key]
            shift = _two_piece(zv, dsp[key]["up"], dsp[key]["down"])
            d.items[key].bull = min(max(self.base[key] + shift, lo), hi)
        if self.has_build:
            d.items["cost_to_income"].bull = min(max(self.base_ci + ze * self.ci_sd, 0.05), 1.5)
            d.items["credit_cost_mult"].bull = max(0.0, 1.0 + _two_piece(ze, self.cc_up, self.cc_dn))
        else:
            lo, hi = CLAMPS["expense_ratio"]
            shift = _two_piece(ze, dsp["expense_ratio"]["up"], dsp["expense_ratio"]["down"])
            d.items["expense_ratio"].bull = min(max(self.base["expense_ratio"] + shift, lo), hi)
        ke_shock = _two_piece(zk, dsp["cost_of_equity"]["up"], dsp["cost_of_equity"]["down"])
        try:
            fc = run_bank_forecast(self.fin, d, _SCEN, self.n_years)
            if any(eq <= 0 for eq in fc.lines["total_equity"]):
                return 0.0
            v = compute_bank_valuation(
                self.fin, d, fc, self.md, self.cfg, peers=None, group=self.group,
                terminal_growth=self.terminal_growth, valuation_date=self.vdate, compute_extras=False,
                ke_offset=ke_shock, hold_base_multiples=True, _cached_bands=self._cached_bands,
            )
        except ZeroDivisionError:
            return 0.0
        return float(v.target_price) if v.weights and v.target_price > 0 else 0.0


def simulate(fin: BankFinancials, drivers: BankDrivers, val: BankValuation, md=None, cfg: Optional[dict] = None,
             group=None, terminal_growth: Optional[float] = None, draws: Optional[int] = None,
             seed: Optional[int] = None) -> Optional[LenderMonteCarloResult]:
    """Simulate the 12-month lender target distribution around ``val``; None when no valid trials > 0."""
    import numpy as np

    cfg = with_defaults(cfg)
    st = settings(cfg)
    n = int(draws if draws is not None else st["draws"])
    seed = int(seed if seed is not None else st["seed"])
    clip = float(st["z_clip"])
    t0 = time.perf_counter()
    rng = np.random.default_rng(seed)
    z = np.clip(rng.standard_normal((n, len(SHOCKS))), -clip, clip)
    eng = _Engine(fin, drivers, val, md, cfg, group=group, terminal_growth=terminal_growth)
    raw_targets = np.array([eng.target(row) for row in z], dtype=float)
    valued_mask = raw_targets > 0
    valid = raw_targets[valued_mask]
    valid_trials = int(valid.size)
    if valid_trials == 0:
        return None
    price, dy = val.price, val.dividend_yield
    labels = [lab for _t, lab in cfg["rating_thresholds"]] + [cfg.get("rating_floor", "SELL")]
    counts = {lab: 0 for lab in labels}
    for x in valid:
        etr = float(x) / price - 1.0 + dy
        counts[rating_for(etr, cfg)] += 1
    prob = {lab: counts[lab] / n for lab in labels}
    not_valued = float(n - valid_trials) / n
    if not_valued > 0:
        prob[NOT_VALUED] = not_valued
    pct = np.percentile(valid, PERCENTILES)
    hist, edges = np.histogram(valid, bins=int(st["histogram_bins"]))
    disp = eng.disp
    inputs = [
        {
            "driver": key,
            "label": disp[key]["label"],
            "sd_up": round(disp[key]["up"], 6),
            "sd_down": round(disp[key]["down"], 6),
            "unit": disp[key]["unit"],
            "basis": disp[key]["basis"],
        }
        for key in SHOCKS
    ]
    return LenderMonteCarloResult(
        draws=n,
        valid_trials=valid_trials,
        seed=seed,
        price=price,
        base_target=val.target_price,
        base_rating=val.rating,
        target_method=val.target_method,
        mean=float(valid.mean()),
        median=float(np.median(valid)),
        sd=float(valid.std(ddof=1)) if valid_trials > 1 else 0.0,
        percentiles={f"p{p}": float(x) for p, x in zip(PERCENTILES, pct)},
        prob_above_price=float((valid > price).mean()),
        prob_above_base=float((valid > val.target_price).mean()),
        prob_rating=prob,
        not_valued_share=not_valued,
        inputs=inputs,
        z_at_offset=float(st["z_at_offset"]),
        hist_edges=[float(x) for x in edges],
        hist_counts=[int(x) for x in hist],
        runtime_seconds=time.perf_counter() - t0,
        targets=[float(x) for x in valid],
    )


def base_draw_target(fin: BankFinancials, drivers: BankDrivers, val: BankValuation, md=None,
                     cfg: Optional[dict] = None, group=None, terminal_growth: Optional[float] = None) -> float:
    """Target of the draw with every shock at zero (must equal ``val.target_price``)."""
    cfg = with_defaults(cfg)
    return _Engine(fin, drivers, val, md, cfg, group=group, terminal_growth=terminal_growth).target([0.0] * len(SHOCKS))


def for_run(fin: BankFinancials, drivers: BankDrivers, val: BankValuation, md=None, cfg: Optional[dict] = None,
            group=None, terminal_growth: Optional[float] = None,
            monte_carlo: bool = False) -> Optional[LenderMonteCarloResult]:
    """Run lender Monte Carlo when enabled via ``monte_carlo=True``, env var, or config; else None."""
    if not enabled(cfg, flag=monte_carlo):
        return None
    return simulate(fin, drivers, val, md=md, cfg=cfg, group=group, terminal_growth=terminal_growth)
