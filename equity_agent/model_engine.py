"""Articulated 3-statement forecast (Python mirror of the Excel formulas).

The Excel workbook writes the same logic as formulas; tests check that both agree.
Balance sheet balances by construction: cash is the output of the cash-flow
statement and there is no plug line.

Treatment notes:
* Loans & advances are non-operating and held flat (they are not working capital).
* Reinvestment (plan decision 7): capex = (maintenance + growth) x the scenario multiple. Maintenance = non-lease
  depreciation x (1 + revenue growth), with lease (right-of-use) depreciation proxied by the lease principal repaid;
  growth = increase in revenue / sales-to-capital, where a sourced analyst input (``non_capex_growth``, points of
  that year's growth: acquired revenue whose price is already paid, or price-driven growth) is taken out of the
  increase first. Capex goes through CWIP: year-end CWIP = CWIP / capex ratio x
  capex (never more than opening CWIP + capex), the rest is capitalised.
* Depreciation = rate x opening gross block, capped at the opening net block; retirements (fully depreciated assets)
  leave the gross block and accumulated depreciation together.
* Leases: new leases (right-of-use additions, non-cash) enter the net block and lease liabilities; the principal
  repaid is a financing cash outflow. FCFF deducts capex and new leases (lease liabilities are debt in the bridge).
* Minority interest & associates take the historical share of profit after tax; minority interest rolls forward as
  opening + that share - dividends to minorities (share x the group dividend payout).
* Borrowings other than leases are held flat (no new borrowing or repayment); interest = rate x opening borrowings
  incl. lease liabilities.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Dict, List

from .drivers import Drivers, build_drivers
from .financials import CompanyFinancials

FORECAST_YEARS = 5


@dataclass
class Forecast:
    scenario: str
    years: List[int]
    lines: Dict[str, List[float]]

    @property
    def year_labels(self) -> List[str]:
        return [f"FY{y % 100:02d}E" for y in self.years]


def base_year_balances(fin: CompanyFinancials) -> Dict[str, float]:
    """Last reported balances, in the grouping the forecast uses."""
    L = fin.lines
    b = {k: L[k][-1] for k in (
        "sales", "cogs", "fixed_assets", "cwip", "investments", "receivables", "inventory", "cash",
        "equity_capital", "reserves", "borrowings", "lt_borrowings", "st_borrowings", "lease_liabilities",
        "other_borrowings", "trade_payables", "minority_interest", "loans_advances")}
    b["other_ca"] = L["other_asset_items"][-1]
    b["other_liab"] = L["other_liability_items"][-1] + L["advance_from_customers"][-1]
    b["gross_block"] = fin.gross_block[-1] if fin.gross_block else None
    b["acc_dep"] = fin.acc_dep[-1] if fin.acc_dep else None
    b["nwc"] = operating_nwc(b)
    return b


def operating_nwc(b: Dict[str, float]) -> float:
    return b["receivables"] + b["inventory"] + b["other_ca"] - b["trade_payables"] - b["other_liab"]


def invested_capital(b: Dict[str, float]) -> float:
    """Operating invested capital = net block + CWIP + operating working capital."""
    return b["fixed_assets"] + b["cwip"] + b["nwc"]


def run_forecast(fin: CompanyFinancials, drivers: Drivers, scenario: str = "base",
                 n_years: int = FORECAST_YEARS) -> Forecast:
    dv = lambda k, t: drivers.value(k, scenario, t)
    b = base_year_balances(fin)
    gross = drivers.dep_basis == "gross"
    years = [fin.years[-1] + i for i in range(1, n_years + 1)]
    keys = ["sales", "cogs", "gross_profit", "opex", "ebitda", "other_income", "depreciation", "ebit", "interest",
            "pbt", "exceptional_items", "tax", "net_profit", "minority_share", "profit_attributable",
            "exceptional_items_at", "adjusted_pat", "eps", "eps_adj", "dividends", "minority_dividends", "lease_repaid",
            "lease_additions",
            "lease_depreciation", "non_lease_depreciation", "capex_maintenance", "capex_growth", "capex", "capitalised",
            "retirements", "gross_block", "acc_dep", "fixed_assets", "cwip", "investments", "receivables", "inventory",
            "trade_payables", "other_ca", "loans_advances", "other_liab", "minority_interest", "borrowings",
            "lt_borrowings", "st_borrowings", "lease_liabilities", "other_borrowings", "equity_capital", "reserves",
            "total_equity", "cash", "total_assets", "total_liabilities", "balance_check", "nwc", "delta_nwc", "cfo",
            "cfi", "cff", "net_cash_flow", "nopat", "reinvestment", "fcff", "ebit_operating", "invested_capital",
            "dso", "dio", "dpo"]
    out: Dict[str, List[float]] = {k: [] for k in keys}
    prev = dict(b)
    for t in range(n_years):
        cur: Dict[str, float] = {}
        cur["sales"] = prev["sales"] * (1 + dv("sales_growth", t))
        growth = cur["sales"] / prev["sales"] - 1 if prev["sales"] else 0.0
        cur["cogs"] = cur["sales"] * dv("cogs_pct", t)
        cur["gross_profit"] = cur["sales"] - cur["cogs"]
        cur["ebitda"] = cur["sales"] * dv("ebitda_margin", t)
        cur["opex"] = cur["gross_profit"] - cur["ebitda"]
        cur["other_income"] = cur["sales"] * dv("other_income_pct", t)
        if gross:  # capped at the opening net block: an asset is never depreciated below zero
            cur["depreciation"] = min(prev["gross_block"] * dv("dep_rate", t), prev["fixed_assets"])
        else:
            cur["depreciation"] = prev["fixed_assets"] * dv("dep_rate", t)
        cur["ebit"] = cur["ebitda"] + cur["other_income"] - cur["depreciation"]
        cur["interest"] = prev["borrowings"] * dv("interest_rate", t)
        cur["pbt"] = cur["ebit"] - cur["interest"]
        cur["exceptional_items"] = cur["exceptional_items_at"] = 0.0  # none forecast
        cur["tax"] = max(cur["pbt"], 0.0) * dv("tax_rate", t)
        cur["net_profit"] = cur["pbt"] - cur["tax"]  # PAT, before the minority share
        cur["minority_share"] = -cur["net_profit"] * dv("minority_pct", t)  # Screener sign: a deduction is negative
        cur["profit_attributable"] = cur["net_profit"] + cur["minority_share"]
        cur["adjusted_pat"] = cur["net_profit"] - cur["exceptional_items_at"]
        cur["eps"] = cur["profit_attributable"] / fin.shares_cr
        cur["eps_adj"] = (cur["profit_attributable"] + cur["adjusted_pat"] - cur["net_profit"]) / fin.shares_cr
        cur["dividends"] = max(cur["profit_attributable"], 0.0) * dv("dividend_payout", t)
        # leases: principal repaid on the opening liability; new leases on revenue (or the liability grows with it)
        cur["lease_repaid"] = prev["lease_liabilities"] * dv("lease_repay_rate", t)
        if drivers.lease_basis == "revenue":
            cur["lease_additions"] = max(0.0, prev["lease_liabilities"] * growth + cur["lease_repaid"])
        else:
            cur["lease_additions"] = cur["sales"] * dv("lease_add_pct", t)
        cur["lease_liabilities"] = prev["lease_liabilities"] + cur["lease_additions"] - cur["lease_repaid"]
        # capex = (maintenance + growth) x scenario multiple; right-of-use depreciation ~ lease principal repaid
        cur["lease_depreciation"] = min(cur["depreciation"], cur["lease_repaid"])
        cur["non_lease_depreciation"] = cur["depreciation"] - cur["lease_depreciation"]
        cur["capex_maintenance"] = cur["non_lease_depreciation"] * (1 + growth)
        # growth that needs no new capacity (acquired or price-driven, sourced analyst input) is taken out
        cur["capex_growth"] = (max(0.0, cur["sales"] - prev["sales"] * (1 + dv("non_capex_growth", t)))
                               / dv("sales_to_capital", t))
        cur["capex"] = (cur["capex_maintenance"] + cur["capex_growth"]) * dv("capex_mult", t)
        cur["cwip"] = min(cur["capex"] * dv("cwip_ratio", t), prev["cwip"] + cur["capex"])
        cur["capitalised"] = prev["cwip"] + cur["capex"] - cur["cwip"]
        if gross:
            cur["retirements"] = min(prev["gross_block"] * dv("retire_rate", t), prev["acc_dep"])
            cur["gross_block"] = prev["gross_block"] + cur["capitalised"] + cur["lease_additions"] - cur["retirements"]
            cur["acc_dep"] = prev["acc_dep"] + cur["depreciation"] - cur["retirements"]
        else:
            cur["retirements"], cur["gross_block"], cur["acc_dep"] = 0.0, None, None
        cur["fixed_assets"] = (prev["fixed_assets"] + cur["capitalised"] + cur["lease_additions"]
                               - cur["depreciation"])
        for k in ("investments", "lt_borrowings", "st_borrowings", "other_borrowings", "equity_capital",
                  "loans_advances"):
            cur[k] = prev[k]
        cur["borrowings"] = (cur["lt_borrowings"] + cur["st_borrowings"] + cur["lease_liabilities"]
                             + cur["other_borrowings"])
        # minorities: + their share of profit - dividends paid to them (the group payout ratio as a proxy)
        cur["minority_dividends"] = max(-cur["minority_share"], 0.0) * dv("dividend_payout", t)
        cur["minority_interest"] = prev["minority_interest"] - cur["minority_share"] - cur["minority_dividends"]
        cur["dso"], cur["dio"], cur["dpo"] = dv("dso", t), dv("dio", t), dv("dpo", t)
        cur["receivables"] = cur["sales"] * cur["dso"] / 365
        cur["inventory"] = cur["cogs"] * cur["dio"] / 365
        pay_base = cur["cogs"] if drivers.dpo_basis == "cogs" else cur["cogs"] + cur["opex"]
        cur["trade_payables"] = pay_base * cur["dpo"] / 365
        cur["other_ca"] = cur["sales"] * dv("other_ca_pct", t)
        cur["other_liab"] = cur["sales"] * dv("other_liab_pct", t)
        cur["nwc"] = operating_nwc(cur)
        cur["delta_nwc"] = cur["nwc"] - prev["nwc"]
        cur["reserves"] = prev["reserves"] + cur["profit_attributable"] - cur["dividends"]
        cur["total_equity"] = cur["equity_capital"] + cur["reserves"]
        cur["cfo"] = cur["net_profit"] + cur["depreciation"] - cur["delta_nwc"]
        cur["cfi"] = -cur["capex"]
        cur["cff"] = -cur["dividends"] - cur["minority_dividends"] - cur["lease_repaid"]
        cur["net_cash_flow"] = cur["cfo"] + cur["cfi"] + cur["cff"]
        cur["cash"] = prev["cash"] + cur["net_cash_flow"]
        cur["total_assets"] = (cur["fixed_assets"] + cur["cwip"] + cur["investments"] + cur["receivables"]
                               + cur["inventory"] + cur["cash"] + cur["other_ca"] + cur["loans_advances"])
        cur["total_liabilities"] = (cur["equity_capital"] + cur["reserves"] + cur["borrowings"] + cur["trade_payables"]
                                    + cur["other_liab"] + cur["minority_interest"])
        cur["balance_check"] = cur["total_assets"] - cur["total_liabilities"]
        cur["ebit_operating"] = cur["ebitda"] - cur["depreciation"]
        cur["nopat"] = cur["ebit_operating"] * (1 - dv("tax_rate", t))
        cur["reinvestment"] = cur["capex"] + cur["lease_additions"] - cur["depreciation"] + cur["delta_nwc"]
        cur["fcff"] = cur["nopat"] - cur["reinvestment"]
        cur["invested_capital"] = invested_capital(cur)
        for k in keys:
            out[k].append(cur[k])
        prev = cur
    return Forecast(scenario=scenario, years=years, lines=out)


def forecast_revenue_cagr(fin: CompanyFinancials, fc: Forecast) -> Optional[float]:
    """Revenue CAGR from the last reported year to the last forecast year (the flat-rate equivalent of the path)."""
    a, b, n = fin.lines["sales"][-1], fc.lines["sales"][-1], len(fc.years)
    return (b / a) ** (1 / n) - 1 if a > 0 and b > 0 and n else None


def actual_balance_check(fin: CompanyFinancials) -> List[float]:
    L = fin.lines
    return [a - l for a, l in zip(L["total_assets"], L["total_liabilities"])]


def _main(argv):
    import argparse

    from .financials import load_financials
    from .screener_client import ScreenerClient

    ap = argparse.ArgumentParser(description="Print the 5-year forecast and balance checks.")
    ap.add_argument("symbol")
    ap.add_argument("--scenario", default="base", choices=["base", "bull", "bear"])
    ap.add_argument("--cache-dir", default="cache")
    ap.add_argument("--offline", action="store_true")
    a = ap.parse_args(argv)
    fin = load_financials(a.symbol, ScreenerClient(cache_dir=a.cache_dir, offline=a.offline))
    drv = build_drivers(fin)
    fc = run_forecast(fin, drv, a.scenario)
    print(f"{fin.name} - {a.scenario} scenario")
    for dr in drv:
        print(f"  {dr.label:<40} {dr.value(a.scenario):.4f}  ({dr.basis})")
    print("  " + " ".join(f"{lab:>10}" for lab in ["line"] + fc.year_labels))
    for k in ("sales", "ebitda", "net_profit", "cash", "total_assets", "total_liabilities", "balance_check", "fcff"):
        print(f"  {k:>10} " + " ".join(f"{v:>10,.1f}" for v in fc.lines[k]))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
