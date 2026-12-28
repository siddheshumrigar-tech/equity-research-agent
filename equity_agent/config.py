"""Market and model configuration (``config/market.json``) with defaults for keys added later."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Optional

_REPO_CONFIG = Path(__file__).resolve().parents[1] / "config" / "market.json"
# An installed wheel carries the file as a data file under <prefix>/share/equity-agent/config (see pyproject.toml);
# a source checkout or editable install uses config/market.json in the repository, as before.
_INSTALLED_CONFIG = Path(sys.prefix) / "share" / "equity-agent" / "config" / "market.json"
CONFIG_PATH = _REPO_CONFIG if _REPO_CONFIG.exists() or not _INSTALLED_CONFIG.exists() else _INSTALLED_CONFIG

DEFAULTS = {
    "beta_min": 0.5,
    "beta_max": 2.0,
    "beta_default": 1.0,
    "beta_blume": True,
    "forecast_years": 5,
    "fade_years": 5,
    "roic_cap": 1.0,
    "ronic_cap": 0.40,
    "min_wacc_g_spread": 0.01,
    "ronic_premium_share": {"base": 0.5, "bull": 0.75, "bear": 0.25},
    "wc_glide_years": 2,
    "reinvestment": {"sales_to_capital_years": 5, "sales_to_capital_bounds": [0.5, 20.0], "cwip_ratio_max": 3.0,
                     "method": "Capex = maintenance + growth (see config/market.json)."},
    "anchors": {"company_years": 10, "peer_years": 5, "peer_iqr_k": 1.5, "growth_cap": 0.20, "margin_years": 10,
                "glide_to_year": 5, "method": "Long-run anchors for revenue growth and EBITDA margin (see "
                                              "config/market.json)."},
    "relative": {"pe_history_years": 5, "pe_reversion": 0.5, "pe_outlier_multiple": 2.0, "peer_iqr_k": 1.5,
                 "peer_bs_max_gap_months": 3,
                 "method": "Partial P/E reversion and Tukey-trimmed peer EV/EBITDA (see config/market.json)."},
    "multi_segment": {"symbols": [], "source": "", "auto_detect": False, "exclude": [], "min_segment_share": 0.10},
    "target_weights": {"dcf": 0.5, "pe": 0.25, "ev_ebitda": 0.25},
    "rating_thresholds": [[0.15, "BUY"], [0.05, "ADD"], [-0.05, "REDUCE"]],
    "rating_floor": "SELL",
    "scenarios": {"growth_offset": 0.03, "margin_offset": 0.015, "capex_mult": {"bull": 0.9, "bear": 1.1},
                  "wacc_offset": {"bull": -0.01, "bear": 0.01}, "terminal_growth_offset": {"bull": 0.005, "bear": -0.01},
                  "terminal_growth_rf_margin": 0.0025,
                  "probabilities": {"bull": 0.25, "base": 0.5, "bear": 0.25}},
    "checks": {"tv_share_max": 0.75, "dcf_relative_ratio_max": 2.0, "upside_abs_max": 0.40, "stale_days": 90,
               "ytd_gap_pp": 0.05, "price_lag_days": 3,
               # company family (earnings quality, governance); rationale texts are in config/market.json
               "company": {"cash_conversion_min": 0.60, "cash_conversion_years": 5, "cash_conversion_weak_years": 3,
                           "cash_conversion_high_weak_years": 4, "cash_conversion_high_cumulative": 0.40,
                           "receivable_days_rise": 0.20, "receivable_days_rise_high": 0.40,
                           "receivable_days_floor": 15, "receivable_days_floor_high": 30,
                           "promoter_consecutive_quarters": 3, "promoter_consecutive_min_fall_pp": 0.5,
                           "promoter_fall_4q_pp": 2.0, "promoter_fall_4q_high_pp": 5.0,
                           "other_income_share_max": 0.25, "other_income_share_high": 0.50, "other_income_years": 2,
                           "pledge_medium": 0.10, "pledge_high": 0.25, "pledge_rise_pp": 0.02,
                           "score_flag_years": 2}},
    # composite financial-health scores (equity_agent/scores.py): published cut-offs; the Ohlson market inputs
    # (usd_inr, price_level_index) are market inputs and live only in config/market.json
    "scores": {"scorecard_years": 5,
               "altman": {"z_safe": 2.99, "z_distress": 1.81, "z2_safe": 2.60, "z2_distress": 1.10},
               "piotroski": {"strong_min": 8, "weak_max": 2},
               "beneish": {"manipulator_above": -1.78, "unlikely_max": -2.22},
               "ohlson": {"elevated_p": 0.038, "high_p": 0.5},
               "sloan": {"safe_abs": 0.10, "danger_abs": 0.25},
               "montier": {"moderate_min": 3, "high_min": 5, "min_rise_days": 1.0}},
    "max_peers": 6,
    # guidance scoring (equity_agent/guidance_score.py): a point value is met within 0.5 pp (% metrics) or 2% of
    # the value (₹ Cr metrics); a range is met inside it
    "guidance_scoring": {"point_tolerance_pp": 0.005, "point_tolerance_rel": 0.02},
    # lenders (banks and NBFCs); rationale and source texts are in config/market.json -> bank
    "bank": {
        "target_weights": {"bank": {"residual_income": 0.40, "pb": 0.30, "pe": 0.30},
                           "nbfc": {"residual_income": 0.40, "pb": 0.25, "pe": 0.35}},
        "anchors": {"years": 10, "start_years": 3, "growth_cap": 0.20, "glide_to_year": 5,
                    "regime_shift": {"enabled": True, "min_regime_years": 3, "abs_min": 0.005, "mad_mult": 6.0,
                                     "mad_floor": 0.0005}},
        "scenarios": {"asset_growth_offset": 0.02, "spread_offset_share": 0.06,
                      "expense_percentiles": {"bull": 0.25, "bear": 0.75},
                      "cost_of_equity_offset": {"bull": -0.01, "bear": 0.01},
                      "credit_cost_mult": {"bull": 0.75, "bear": 1.5}, "cost_to_income_offset": 0.02},
        "leverage": {"years": 10, "headroom": 0.10, "ceiling": {"bank": 20.0, "nbfc": 12.0}},
        "pb": {"history_years": 5, "reversion": 0.5, "outlier_multiple": 2.0, "peer_ratio_max": 1.5},
        "group": {"profit_excess_min": 0.015},
        "build": {"min_history_years": 3, "nim_assets_band": [0.70, 1.10], "ppop_tolerance": 0.05,
                  "advances_share_band": [0.30, 1.0]},
        "checks": {"ri_multiples_ratio_max": 2.0, "npa_min_quarters": 4, "npa_quarters": 8, "npa_rise_pp": 0.25,
                   "npa_rise_high_pp": 1.0, "npa_rising_quarters_high": 4, "roe_below_coe_years": 3,
                   "anchor_gap_max": 0.25, "anchor_gap_high": 0.50, "anchor_gap_abs_high": 0.0050,
                   "anchor_ratio_gap_max": 0.25, "anchor_ratio_gap_abs_min": 0.0035,
                   "anchor_ratio_gap_high": 0.40, "anchor_ratio_gap_abs_high": 0.0075,
                   "consensus_gap_medium": 0.20, "consensus_gap_high": 0.35, "consensus_gap_high_min_analysts": 5},
        "monte_carlo": {
            "enabled": False, "draws": 2000, "seed": 20261204, "z_at_offset": 1.3, "z_clip": 3.0,
            "histogram_bins": 30,
            "sd_bounds": {"asset_growth": [0.015, 0.05], "nii_ratio": [0.0015, 0.0075],
                          "other_income_ratio": [0.0005, 0.0050], "expense_ratio": [0.0020, 0.0080]},
        },
    },
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_market_config(path: Optional[str | Path] = None) -> dict:
    raw = json.loads(Path(path or CONFIG_PATH).read_text(encoding="utf-8"))
    return _merge(DEFAULTS, raw)


def with_defaults(cfg: Optional[dict]) -> dict:
    """Fill keys missing from a caller-supplied config dict."""
    if cfg is None:
        return load_market_config()
    return _merge(DEFAULTS, cfg)
