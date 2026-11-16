"""Credibility checks on the model output.

Each check returns a ``Flag``. High-severity flags are printed on the PDF valuation
page and in the research pack, and ``narrative.json`` must answer every one of them
in ``flag_responses`` before ``--render`` produces a final report.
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
    "YTD_GROWTH_GAP": "Year-to-date growth differs from the forecast",
    "FY1E_BELOW_TTM": "First forecast year below trailing revenue",
    "IMPLIED_REMAINING_DECLINE": "Forecast implies a decline in the remaining quarters",
    "PRICE_DATE_LAG": "Price older than the report date",
    "MULTI_SEGMENT_NO_SOTP": "Multi-segment company without a sum of the parts",
    "BETA_DEFAULT": "Default beta used",
    "PEERS_MISSING": "No peer multiples",
}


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

    @property
    def title(self) -> str:
        return flag_title(self.code)

    def to_dict(self) -> dict:
        return dict(asdict(self), title=self.title)


def relative_value(val) -> Optional[float]:
    vals = [v for v in (val.pe_value, val.ev_ebitda_value) if v is not None]
    return sum(vals) / len(vals) if vals else None


def run_checks(fin, drivers, val, md, cfg: Optional[dict] = None, valuation_date: Optional[date] = None,
               peers=None, snapshot=None) -> List[Flag]:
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
    if md is None or md.beta_raw is None:
        flags.append(Flag("BETA_DEFAULT", LOW, "No price history for a regression beta; default beta used.", None))
    if val.peer_ev_ebitda is None:
        flags.append(Flag("PEERS_MISSING", LOW, "No peer EV/EBITDA available; target uses the other methods.", None))
    return flags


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
