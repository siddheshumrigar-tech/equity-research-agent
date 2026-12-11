"""Shared pieces of the lender workbook (banks and NBFCs): sheet names, the build context and the row layouts.

The lender workbook reuses the industrial conventions of ``base`` (formats, colours, the one input style, ``Ctx``
with its year columns and cell helpers). Formulas: ``docs/upgrade/bank-model.md`` (section 12 maps each formula
to its sheet and row block).
"""
from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Dict, List, Optional

from .base import S_AI, S_BS, S_CALC, S_CHK, S_COVER, S_DASH, S_DRV, S_IS, S_PEERS, S_Q, S_SCEN, S_VAL, Ctx, _layout, q

S_CAP, S_COE, S_RI, S_BB = "Capital & Returns", "Cost of Equity", "Residual Income", "Bank Build"
LENDER_SHEETS = (S_COVER, S_DASH, S_DRV, S_AI, S_BB, S_IS, S_BS, S_Q, S_CAP, S_COE, S_RI, S_VAL, S_PEERS, S_SCEN, S_CHK,
                 S_CALC)
LENDER_NAMED_RANGES = ("Scenario", "CostOfEquity", "g", "Target", "Shares")

IS_KEYS = ["interest_earned", "interest_expended", "nii", None, "other_income", "exceptional_items",
           "other_income_normal", None, "expenses", "depreciation", "operating_cost", None, "pbt", "tax", "net_profit",
           "minority_share", "profit_attributable", "exceptional_items_at", "adjusted_pat", "profit_for_pe", None,
           "eps", "dividend_payout", "dividends", "dps"]
BS_KEYS = [("h_le",), "equity_capital", "reserves", "total_equity", "deposits", "borrowings", "funding",
           "other_liabilities", "total_liabilities", None, ("h_a",), "fixed_assets", "cwip", "investments",
           "other_assets", "total_assets", None, "avg_assets", "balance_check", "asset_check"]
CAP_KEYS = [("h_drv",), "asset_growth", "nii_ratio", "other_income_ratio", "expense_ratio", "tax_rate_adj",
            "minority_pct", None, ("h_ret",), "roe", "roe_opening", "roa", None, ("h_lev",), "leverage", "lev_bound",
            "equity_shortfall", None, ("h_ps",), "eps", "dps", "bvps", "dividend_payout", None, ("h_bound",),
            "lev_years", "lev_own_max", "lev_headroom", "lev_own_bound", "lev_ceiling", "lev_limit"]
COE_ROWS = {"rf": 5, "beta": 6, "erp": 7, "ke_base": 8, "g_in": 9, "g_base": 10, "ke_off": 11, "ke": 12, "g": 13,
            "dy": 14, "roll": 15, "s": 16, "roll_stub": 17}
RI_TABLE = ["book_open", "profit", "capital_charge", "ri", "growth_fade", "factor_fade", "df", "pv"]
RI_KEYS = RI_TABLE + [None, ("h_val",), "ke", "g", "g5", "share_in", "share", "sum_e", "sum_f", "tv", "pv_tv", "book0",
                      "equity", "shares", "v_fy0", "roll_stub", "v_now", "roll", "v_12m", "tv_share", "book_share",
                      None, ("h_grp",), "g_cost", "g_ratio", "g_book", "g_profit", "g_removed"]
BB_KEYS = [("h_kpi",), "advances", "loan_growth", "adv_share", "nim", "nii_ratio", "cost_to_income", "credit_cost",
           None, ("h_fc",), "avg_advances", "operating_income", "opex", "ppop", "provisions", None, ("h_rec",),
           "calibration", "calib_lo", "calib_hi", "ppop_build", "ppop_reported", "ppop_gap", "ppop_tol", "share_lo",
           "share_hi", None, ("h_info",)]
SCEN_KEYS = ["asset_growth", "nii_ratio", "expense_ratio", "ke", "terminal_growth", "excess_return_share", "ri_value",
             "ri_value_12m", "pb_multiple", "pb_value", "pe_multiple", "pe_value", "subsidiaries_value", "target",
             "expected_total_return", "probability", None, "eps_ntm", "bvps_12m", "roe_final", "leverage_final",
             "profit_final", None, "weighted", "check", "status"]
SCEN_ROWS = _layout(SCEN_KEYS)


@dataclass
class BankCtx(Ctx):
    """``Ctx`` for a lender: ``fin`` is a ``BankFinancials``, ``drivers`` a ``BankDrivers``, ``forecast`` a
    ``BankForecast`` and ``val`` a ``BankValuation`` (they expose the attributes ``Ctx`` and the shared helpers
    read)."""
    res: object = None  # the LenderResult
    build: object = None  # bank.build.BankBuild or None
    group: object = None  # bank.build.GroupSOTP or None
    warnings: Optional[List[str]] = None

    @property
    def n_fc(self) -> int:
        return len(self.forecast.years)

    def cell(self, sheet: str, key: str, i: int) -> str:
        """Relative reference to a statement cell of year column ``i`` on another sheet."""
        return f"{q(sheet)}!{self.col(i)}{self.r(sheet, key)}"

    def rng(self, sheet: str, key: str, i0: int, i1: int) -> str:
        r = self.r(sheet, key)
        return f"{q(sheet)}!{self.col(i0)}{r}:{self.col(i1)}{r}"

    def scalar(self, sheet: str, key: str, col: str = "C") -> str:
        return f"{q(sheet)}!${col}${self.r(sheet, key)}"


def analyst_shim(analyst):
    """The attributes the shared Analyst Inputs and Cover writers read, from a ``LenderInputs``."""
    if analyst is None:
        return None
    common = analyst.common
    return SimpleNamespace(path=analyst.path, prepared_by=getattr(common, "prepared_by", None),
                           as_of=getattr(common, "as_of", None), entries=analyst.entries,
                           terminal_growth=analyst.terminal_growth,
                           _terminal_src=getattr(common, "_terminal_src", ""))


def build_lender_layouts(ctx: BankCtx) -> None:
    """Row numbers of the statement sheets (needed before formulas reference other sheets)."""
    ctx.rows[S_IS] = _layout(IS_KEYS)
    ctx.rows[S_BS] = _layout(BS_KEYS)
    ctx.rows[S_CAP] = _layout(CAP_KEYS)
    ctx.rows[S_RI] = _layout(RI_KEYS, start=6)
    ctx.rows[S_COE] = dict(COE_ROWS)
    ctx.rows[S_SCEN] = dict(SCEN_ROWS)
    if ctx.build is not None:
        rows = _layout(BB_KEYS)
        r = rows["h_info"] + 1
        for key in ctx.build.info:
            rows[f"info_{key}"] = r
            r += 1
        ctx.rows[S_BB] = rows


def idx_of(fin, label: str) -> int:
    """Column index of a fiscal-year label such as 'FY26'."""
    return [f"FY{y % 100:02d}" for y in fin.years].index(label)


def window(ctx: BankCtx) -> Dict[str, List[int]]:
    """Year-column indices of the anchor window (the last 10 yearly ratios) and of the 3-year window."""
    n = ctx.n_act
    span = len(ctx.drivers.bank_anchors.years)
    w = len(ctx.drivers.window_years)
    return {"anchor": list(range(n - span, n)), "recent": list(range(n - w, n))}
