"""Monte Carlo on the drivers: the distribution of the 12-month target around the base case.

Python only (numpy). It never changes the target, the rating or any other model number; the workbook shows the
result as a stored snapshot (LibreOffice and the ``formulas`` package cannot run a simulation, and a data table
per draw is not an option).

What is sampled (five standard normal shocks per draw, clipped at +/- ``z_clip``):

==================  =====================================================  ================================
Driver              Move in a draw                                          1 SD (z_at_offset = 1.3)
==================  =====================================================  ================================
Revenue growth      whole path + z x growth_offset / z_at_offset           3.0 pp / 1.3 = 2.3 pp
EBITDA margin       whole path + z x margin_offset / z_at_offset           1.5 pp / 1.3 = 1.15 pp
Capex               (maintenance + growth capex) x (1 + z x step)          10% / 1.3 = 7.7%
WACC                base WACC + z x wacc_offset / z_at_offset              1.0 pp / 1.3 = 0.77 pp
Terminal growth     base g + z x terminal_growth_offset / z_at_offset      up 0.5 pp / 1.3, down 1.0 pp / 1.3
==================  =====================================================  ================================

The dispersions are tied to the bull / bear offsets in ``config/market.json`` (``scenarios``): an offset is read as
``z_at_offset`` standard deviations (1.3 by default, so the bull or bear value of one driver sits at about its 90th
/ 10th percentile; the scenarios move all drivers together and are therefore further out than any single one).
Where bull and bear offsets differ (capex x0.9 / x1.1, terminal growth +0.5 / -1.0 pp) the favourable and the
unfavourable side each use their own offset (a two-piece normal). Revenue growth and the EBITDA margin are
correlated (``growth_margin_correlation``, 0.3: operating leverage); the other shocks are independent.

A draw moves the growth and margin paths exactly as a scenario does (``Drivers.value``): in FY1 only the part of the
year not yet reported, a sourced analyst year keeps its value plus the shift, a revenue build keeps its base case
plus the shift (a metals build scales its price-deck stress with the shock). Each draw runs the existing engine:
``model_engine.run_forecast`` and the DCF, P/E and EV/EBITDA functions of ``valuation`` (same stub, roll-forward,
bridge, leg rule and weights; a higher terminal growth stays below the risk-free rate and 1 pp below the draw's
WACC). Nothing is vectorised or simplified in the forecast or the DCF.

Held at the base case (not sampled): the P/E and EV/EBITDA multiples, the RONIC premium share, cost of equity for
the roll-forward, the bridge and every other driver. With a sum of the parts on the revenue build the draw's target
is the SOTP at the base multiples and the draw's NTM EBITDA, as in the scenarios. A static sum of the parts does
not depend on the drivers, so no simulation is run for it.

The draw with all shocks at zero reproduces the base target exactly (tested).
"""
from __future__ import annotations

import copy
import os
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .config import with_defaults
from .drivers import Drivers
from .model_engine import run_forecast
from .valuation import (_relative_values, blend, dcf_inputs, dcf_per_share, linked_sotp, min_spread, ntm, rating_for,
                        usable_values)

ENV = "EQUITY_AGENT_MONTE_CARLO"
DEFAULTS = {"enabled": False, "draws": 2000, "seed": 20261204, "z_at_offset": 1.3, "z_clip": 3.0,
            "growth_margin_correlation": 0.3, "histogram_bins": 30}
PERCENTILES = (5, 25, 50, 75, 95)
NOT_VALUED = "NOT VALUED"
SHOCKS = ("sales_growth", "ebitda_margin", "capex", "wacc", "terminal_growth")
SHOCK_LABELS = {"sales_growth": "Revenue growth (whole path)", "ebitda_margin": "EBITDA margin (whole path)",
                "capex": "Capex (multiple on maintenance + growth capex)", "wacc": "WACC",
                "terminal_growth": "Terminal growth"}
_SCEN = "bull"  # the driver slot a draw writes its shifted values into


def settings(cfg: Optional[dict]) -> dict:
    return {**DEFAULTS, **((cfg or {}).get("monte_carlo") or {})}


def enabled(cfg: Optional[dict] = None) -> bool:
    """``EQUITY_AGENT_MONTE_CARLO`` (1 / 0) decides when set, else config ``monte_carlo.enabled`` (off by default)."""
    env = os.environ.get(ENV, "").strip().lower()
    if env:
        return env not in ("0", "false", "no", "off")
    return bool(settings(cfg)["enabled"])


@dataclass
class MonteCarloResult:
    draws: int
    seed: int
    price: float
    base_target: float
    base_rating: str
    target_method: str
    mean: float
    median: float
    sd: float
    percentiles: Dict[str, float]  # "p5" .. "p95"
    prob_above_price: float
    prob_above_base: float
    prob_rating: Dict[str, float]  # every rating label, plus NOT VALUED when a draw has no positive target
    not_valued_share: float
    inputs: List[dict]
    correlation: float
    z_at_offset: float
    hist_edges: List[float]
    hist_counts: List[int]
    runtime_seconds: float
    targets: List[float] = field(default_factory=list, repr=False)  # every draw (not written to the JSON outputs)
    note: str = ("Stored result of a Python simulation (not live, not part of the target or the rating). Revenue "
                 "growth, EBITDA margin, capex, WACC and terminal growth are sampled around the base case; each draw "
                 "runs the forecast, the DCF and the multiples. P/E and EV/EBITDA multiples are held at the base case.")

    def to_dict(self) -> dict:
        r4 = lambda x: round(float(x), 4)
        return {
            "status": "stored snapshot (Python simulation; does not change the target or the rating)",
            "draws": self.draws, "seed": self.seed, "price": round(self.price, 2),
            "base_target": round(self.base_target, 2), "base_rating": self.base_rating,
            "target_method": self.target_method,
            "target_distribution": {"mean": round(self.mean, 2), "median": round(self.median, 2),
                                    "standard_deviation": round(self.sd, 2),
                                    **{k: round(v, 2) for k, v in self.percentiles.items()}},
            "probability_target_above_price": r4(self.prob_above_price),
            "probability_target_above_base_target": r4(self.prob_above_base),
            "probability_by_rating": {k: r4(v) for k, v in self.prob_rating.items()},
            "draws_without_a_positive_target": r4(self.not_valued_share),
            "inputs": self.inputs, "growth_margin_correlation": self.correlation,
            "offset_in_standard_deviations": self.z_at_offset,
            "histogram": {"bin_edges": [round(x, 2) for x in self.hist_edges], "counts": list(self.hist_counts)},
            "runtime_seconds": round(self.runtime_seconds, 2), "note": self.note,
        }


def _two_piece(z: float, up: float, down: float) -> float:
    """Shift for a shock: ``up`` per SD on the positive side, ``down`` (a magnitude) per SD on the negative side."""
    return z * (up if z >= 0 else down)


def dispersions(cfg: dict) -> Dict[str, dict]:
    """Per shock: the move per standard deviation on the positive and the negative side, and its basis."""
    sc, k = cfg["scenarios"], float(settings(cfg)["z_at_offset"])
    cm = sc.get("capex_mult", {"bull": 1.0, "bear": 1.0})
    wo, go = sc.get("wacc_offset", {}), sc.get("terminal_growth_offset", {})
    g, m = float(sc.get("growth_offset", 0.03)), float(sc.get("margin_offset", 0.015))
    return {
        "sales_growth": {"up": g / k, "down": g / k, "unit": "points", "basis": f"scenarios.growth_offset {g:.1%}"},
        "ebitda_margin": {"up": m / k, "down": m / k, "unit": "points", "basis": f"scenarios.margin_offset {m:.1%}"},
        # positive shock = more capex (the bear multiple), negative = less (the bull multiple)
        "capex": {"up": abs(float(cm.get("bear", 1.0)) - 1) / k, "down": abs(1 - float(cm.get("bull", 1.0))) / k,
                  "unit": "share of capex", "basis": f"scenarios.capex_mult x{cm.get('bull', 1.0)} / x{cm.get('bear', 1.0)}"},
        "wacc": {"up": abs(float(wo.get("bear", 0.0))) / k, "down": abs(float(wo.get("bull", 0.0))) / k,
                 "unit": "points", "basis": f"scenarios.wacc_offset {wo.get('bull', 0.0):+.1%} / {wo.get('bear', 0.0):+.1%}"},
        "terminal_growth": {"up": abs(float(go.get("bull", 0.0))) / k, "down": abs(float(go.get("bear", 0.0))) / k,
                            "unit": "points",
                            "basis": f"scenarios.terminal_growth_offset {go.get('bull', 0.0):+.1%} / {go.get('bear', 0.0):+.1%}"},
    }


class _Engine:
    """One draw = shifted drivers -> forecast -> DCF and multiples -> target, on the engine's own functions."""

    def __init__(self, fin, drivers: Drivers, val, cfg: dict, analyst=None):
        self.fin, self.cfg, self.val, self.analyst = fin, cfg, val, analyst
        self.n_years = len(val.years) - int(cfg.get("fade_years", 5))
        self.disp = dispersions(cfg)
        self.k = float(settings(cfg)["z_at_offset"])
        # working copy of the drivers: every driver's "bull" slot holds the draw's value (base unless shifted)
        d = copy.copy(drivers)
        d.items = {key: copy.copy(it) for key, it in drivers.items.items()}
        for it in d.items.values():
            it.bull = it.base
        d.overrides = {key: {t: copy.copy(ov) for t, ov in ovs.items()} for key, ovs in drivers.overrides.items()}
        # a build with its own scenario values (metals price deck): the stress scales with the growth shock
        self.scenario_ovs = [(ov, dict(ov.scenario)) for ovs in d.overrides.values() for ov in ovs.values()
                             if ov.scenario is not None]
        for ov, _orig in self.scenario_ovs:
            ov.scenario = dict(ov.scenario)
        self.d = d
        self.base = {key: drivers.items[key].base for key in ("sales_growth", "ebitda_margin", "capex_mult")}
        self.gross_margin = 1 - drivers.items["cogs_pct"].base
        self.share = drivers.value("ronic_share", "base")
        self.ronic_override = analyst.terminal_ronic if analyst is not None else None
        self.bnet = val.cash + val.investments - val.borrowings - val.minority_interest
        self.shares = val.shares_cr
        self.roll12 = 1 + val.ke - val.dividend_yield
        self.pe_mult = val.pe_band.base if val.pe_band is not None else None
        self.peer_mult = val.peer_ev_ebitda
        self.weights = dict(cfg["target_weights"])
        if val.ev_weight_zeroed:
            self.weights["ev_ebitda"] = 0.0
        self.linked = bool(val.sotp_linked)
        self.rb = getattr(drivers, "revenue_build", None)
        sc = cfg["scenarios"]
        self.rf_cap = val.rf - float(sc.get("terminal_growth_rf_margin", 0.0025))
        self.spread = min_spread(cfg)

    def target(self, z) -> float:
        """Target for one vector of five shocks (order ``SHOCKS``)."""
        zg, zm, zc, zw, zt = (float(x) for x in z)
        dsp, d, v = self.disp, self.d, self.val
        d.items["sales_growth"].bull = self.base["sales_growth"] + _two_piece(zg, dsp["sales_growth"]["up"],
                                                                              dsp["sales_growth"]["down"])
        d.items["ebitda_margin"].bull = min(self.gross_margin, self.base["ebitda_margin"]
                                            + _two_piece(zm, dsp["ebitda_margin"]["up"], dsp["ebitda_margin"]["down"]))
        d.items["capex_mult"].bull = max(0.0, self.base["capex_mult"]
                                         * (1 + _two_piece(zc, dsp["capex"]["up"], dsp["capex"]["down"])))
        for ov, orig in self.scenario_ovs:  # price-deck builds: bull / bear value reached at z = +/- z_at_offset
            side = orig.get("bull" if zg >= 0 else "bear", ov.value)
            ov.scenario[_SCEN] = ov.value + (side - ov.value) * abs(zg) / self.k
        fc = run_forecast(self.fin, d, _SCEN, self.n_years)
        wacc = v.wacc_base + _two_piece(zw, dsp["wacc"]["up"], dsp["wacc"]["down"])
        shift = _two_piece(zt, dsp["terminal_growth"]["up"], dsp["terminal_growth"]["down"])
        g = v.terminal_growth_base + shift
        if shift > 0:  # as scenario_rates: a higher g stays below the risk-free rate, never below the base g
            g = max(v.terminal_growth_base, min(g, self.rf_cap))
        g = min(g, wacc - self.spread)
        if self.linked:  # the SOTP at the base multiples on the draw's NTM EBITDA (as the scenarios do)
            w = v.ntm_weight
            base_ntm = ntm(self.rb.ebitda[0], self.rb.ebitda[1], w)
            k = ntm(fc.lines["ebitda"][0], fc.lines["ebitda"][1], w) / base_ntm if base_ntm else 1.0
            return linked_sotp(self.rb, self.analyst.sotp, w, k, v.sotp_net_cash,
                               self.analyst.sotp_other_adjustment_cr, self.shares, "base", self.cfg)[1]
        inp = dcf_inputs(fc, d, self.cfg, stub=v.dcf_stub, roll=v.bridge_roll)
        dcf = dcf_per_share(inp, wacc, g, self.share, self.bnet, self.shares, self.ronic_override)
        _eps, _ebitda, pe_v, ev_v = _relative_values(fc, v.ntm_weight, self.shares, self.pe_mult, self.peer_mult,
                                                     self.bnet)
        values = usable_values({"dcf": dcf * self.roll12 if dcf is not None else None, "pe": pe_v, "ev_ebitda": ev_v})
        return blend(values, self.weights)[0]


def simulate(fin, drivers: Drivers, val, cfg: Optional[dict] = None, analyst=None, draws: Optional[int] = None,
             seed: Optional[int] = None) -> Optional[MonteCarloResult]:
    """Distribution of the 12-month target. ``val`` is the base-case valuation of the same run. None when the target
    does not depend on the drivers (a static sum of the parts)."""
    import numpy as np

    cfg = with_defaults(cfg)
    st = settings(cfg)
    if val.target_method == "sotp" and not val.sotp_linked:
        return None
    n = int(draws if draws is not None else st["draws"])
    seed = int(seed if seed is not None else st["seed"])
    rho, clip = float(st["growth_margin_correlation"]), float(st["z_clip"])
    t0 = time.perf_counter()
    rng = np.random.default_rng(seed)
    z = rng.standard_normal((n, len(SHOCKS)))
    z[:, 1] = rho * z[:, 0] + (1 - rho ** 2) ** 0.5 * z[:, 1]  # EBITDA margin correlated with revenue growth
    z = np.clip(z, -clip, clip)
    eng = _Engine(fin, drivers, val, cfg, analyst)
    targets = np.array([eng.target(row) for row in z], dtype=float)
    price, dy = val.price, val.dividend_yield
    valued = targets > 0
    etr = targets / price - 1 + dy
    labels = [lab for _t, lab in cfg["rating_thresholds"]] + [cfg.get("rating_floor", "SELL")]
    counts = {lab: 0 for lab in labels}
    for x, ok in zip(etr, valued):
        if ok:
            counts[rating_for(float(x), cfg)] += 1
    prob = {lab: counts[lab] / n for lab in labels}
    not_valued = float((~valued).sum()) / n
    if not_valued > 0:
        prob[NOT_VALUED] = not_valued
    pct = np.percentile(targets, PERCENTILES)
    hist, edges = np.histogram(targets, bins=int(st["histogram_bins"]))
    disp = dispersions(cfg)
    inputs = [{"driver": key, "label": SHOCK_LABELS[key], "sd_up": round(disp[key]["up"], 6),
               "sd_down": round(disp[key]["down"], 6), "unit": disp[key]["unit"], "basis": disp[key]["basis"]}
              for key in SHOCKS]
    return MonteCarloResult(
        draws=n, seed=seed, price=price, base_target=val.target_price, base_rating=val.rating,
        target_method=val.target_method, mean=float(targets.mean()), median=float(np.median(targets)),
        sd=float(targets.std(ddof=1)) if n > 1 else 0.0,
        percentiles={f"p{p}": float(x) for p, x in zip(PERCENTILES, pct)},
        prob_above_price=float((targets > price).mean()), prob_above_base=float((targets > val.target_price).mean()),
        prob_rating=prob, not_valued_share=not_valued, inputs=inputs, correlation=rho,
        z_at_offset=float(st["z_at_offset"]), hist_edges=[float(x) for x in edges],
        hist_counts=[int(x) for x in hist], runtime_seconds=time.perf_counter() - t0,
        targets=[float(x) for x in targets])


def base_draw_target(fin, drivers: Drivers, val, cfg: Optional[dict] = None, analyst=None) -> float:
    """The target of the draw with every shock at zero (must equal the base target)."""
    return _Engine(fin, drivers, val, with_defaults(cfg), analyst).target([0.0] * len(SHOCKS))


def for_run(fin, drivers: Drivers, val, cfg: Optional[dict] = None, analyst=None) -> Optional[MonteCarloResult]:
    """The simulation for a pipeline run, or None when it is switched off (``enabled``) or does not apply."""
    if not enabled(cfg):
        return None
    return simulate(fin, drivers, val, cfg, analyst=analyst)
