"""Five-year forecast of a lender, year by year, with no iteration (formulas: ``docs/upgrade/bank-model.md``).

Automatic core, year t (opening balances are year t-1; FY0 is the last reported year):

    total assets        TA_t   = TA_{t-1} x (1 + asset growth_t)
    average assets      AA_t   = (TA_t + TA_{t-1}) / 2
    net interest income NII_t  = nii ratio_t x AA_t
    other income        OI_t   = other income ratio_t x AA_t
    costs + provisions  C_t    = expense ratio_t x AA_t
    profit before tax   PBT_t  = NII_t + OI_t - C_t
    tax                 T_t    = max(PBT_t, 0) x tax rate_t
    net profit          PAT_t  = PBT_t - T_t
    minority share      M_t    = -PAT_t x minority %_t                    (Screener sign: a deduction is negative)
    attributable profit A_t    = PAT_t + M_t
    dividends           D_t    = max(A_t, 0) x payout_t
    net worth           E_t    = E_{t-1} + A_t - D_t                      (no new equity is assumed)
    other liabilities   OL_t   = other liabilities share x TA_t
    funding             F_t    = TA_t - E_t - OL_t                        (the balancing item)
    deposits            DEP_t  = deposit share x F_t;  borrowings B_t = F_t - DEP_t
    investments, fixed assets  = their share x TA_t;  other assets (loans, cash) = TA_t - investments - fixed

Assets equal liabilities in every year by construction. Leverage TA_t / E_t is an output: when growth outruns
retained profit it rises, and ``checks`` flags a forecast that needs equity it does not have.

With a sourced bank build (``bank.build``): advances grow at the build's loan growth and total assets with them
(advances / total assets held at the base year), NII_t = NIM_t x calibration x AA_t, operating costs = cost to
income_t x (NII_t + OI_t) and provisions = credit cost_t x average advances_t replace the combined expense ratio.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List

from .drivers import BankDrivers
from .financials import BankFinancials


@dataclass
class BankForecast:
    years: List[int]
    scenario: str
    lines: Dict[str, List[float]]
    with_build: bool = False

    @property
    def year_labels(self) -> List[str]:
        return [f"FY{y % 100:02d}E" for y in self.years]

    def line(self, key: str) -> List[float]:
        return self.lines[key]


FORECAST_LINES = ("total_assets", "avg_assets", "nii", "other_income", "operating_cost", "pbt", "tax", "net_profit",
                  "minority_share", "profit_attributable", "dividends", "total_equity", "other_liabilities",
                  "funding", "deposits", "borrowings", "total_liabilities", "investments", "fixed_assets",
                  "other_assets", "eps", "dps", "bvps", "roe", "roe_opening", "roa", "leverage")
BUILD_LINES = ("advances", "avg_advances", "operating_income", "opex", "ppop", "provisions")


def run_bank_forecast(fin: BankFinancials, drivers: BankDrivers, scenario: str = "base",
                      n_years: int = 5) -> BankForecast:
    L = fin.lines
    build = drivers.build
    keys = FORECAST_LINES + (BUILD_LINES if build is not None else ())
    F: Dict[str, List[float]] = {k: [] for k in keys}
    ta_prev, eq_prev = L["total_assets"][-1], L["total_equity"][-1]
    adv_prev = build.advances_base if build is not None else None
    shares = fin.shares_cr
    v = lambda key, t: drivers.value(key, scenario, t)
    for t in range(n_years):
        ta = ta_prev * (1 + v("asset_growth", t))
        avg = (ta + ta_prev) / 2
        nii = v("nii_ratio", t) * avg
        oi = v("other_income_ratio", t) * avg
        if build is not None:
            adv = ta * build.advances_share  # = advances_{t-1} x (1 + loan growth_t)
            avg_adv = (adv + adv_prev) / 2
            income = nii + oi
            opex = v("cost_to_income", t) * income
            prov = build.credit_cost[t] * v("credit_cost_mult", t) * avg_adv
            cost = opex + prov
            for key, x in (("advances", adv), ("avg_advances", avg_adv), ("operating_income", income),
                           ("opex", opex), ("ppop", income - opex), ("provisions", prov)):
                F[key].append(x)
            adv_prev = adv
        else:
            cost = v("expense_ratio", t) * avg
        pbt = nii + oi - cost
        tax = max(pbt, 0.0) * v("tax_rate", t)
        pat = pbt - tax
        # Screener sign, as the reported years: a deduction is negative (0.0 - x: no negative zero without minorities)
        minority = 0.0 - pat * v("minority_pct", t)
        attrib = pat + minority
        div = max(attrib, 0.0) * v("dividend_payout", t)
        eq = eq_prev + attrib - div
        ol = v("other_liab_share", t) * ta
        funding = ta - eq - ol
        dep = v("deposit_share", t) * funding
        inv = v("investment_share", t) * ta
        fixed = v("fixed_asset_share", t) * ta
        row = {"total_assets": ta, "avg_assets": avg, "nii": nii, "other_income": oi, "operating_cost": cost,
               "pbt": pbt, "tax": tax, "net_profit": pat, "minority_share": minority, "profit_attributable": attrib,
               "dividends": div, "total_equity": eq, "other_liabilities": ol, "funding": funding, "deposits": dep,
               "borrowings": funding - dep, "total_liabilities": eq + ol + funding, "investments": inv,
               "fixed_assets": fixed, "other_assets": ta - inv - fixed, "eps": attrib / shares,
               "dps": div / shares, "bvps": eq / shares, "roe": attrib / ((eq + eq_prev) / 2),
               "roe_opening": attrib / eq_prev, "roa": pat / avg, "leverage": ta / eq}
        for key, x in row.items():
            F[key].append(x)
        ta_prev, eq_prev = ta, eq
    years = [fin.years[-1] + i for i in range(1, n_years + 1)]
    return BankForecast(years=years, scenario=scenario, lines=F, with_build=build is not None)
