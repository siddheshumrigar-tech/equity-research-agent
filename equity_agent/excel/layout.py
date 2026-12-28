"""Row layouts of the statement sheets. Row numbers must be known before formulas reference other sheets, so
``build_layouts`` runs first."""
from __future__ import annotations

from typing import List

from ..financials import CompanyFinancials

from .base import S_BS, S_CB, S_CF, S_IS, S_PPE, S_RB, S_SCH, S_WC, Ctx, _layout

IS_KEYS = ["sales", "growth", "cogs", "gross_profit", "gross_margin", "opex", "ebitda", "ebitda_margin", None,
           "other_income", "exceptional_items", "depreciation", "ebit", "interest", "pbt", "pbt_margin", "tax",
           "tax_rate", "net_profit", "net_margin", "minority_share", "profit_attributable", "exceptional_items_at",
           "adjusted_pat", "profit_for_pe", None, "eps", "eps_adj", "dividend_payout", "dividends"]
PPE_KEYS = ["opening_net", "capex", "cwip_increase", "lease_additions", "depreciation", "other_movements",
            "closing_net", None, "gross_block", "retirements", "acc_dep", "cwip", None, ("h_build",), "growth",
            "lease_dep", "non_lease_dep", "capex_maint", "delta_sales", "capex_growth", None, ("h_ratios",),
            "capex_pct", "dep_rate_hist", "retire_rate_hist", "s2c_hist", "cwip_ratio_hist"]
SCH_KEYS = [("h_lease",), "lease_open", "lease_add", "lease_repaid", "lease_close", "lease_repay_rate",
            "lease_add_pct", None,
            ("h_debt",), "debt_open", "debt_net", "debt_close", "total_borrowings", "interest", "interest_rate", None,
            ("h_mi",), "mi_open", "mi_share", "mi_div", "mi_other", "mi_close", None,
            ("h_shares",), "shares", None,
            ("h_ev",), "ev_date", "ev_mcap", "ev_debt", "ev_mi", "ev_cash", "ev_inv", "ev", "ev_ebitda_ttm", "ev_ebitda"]
WC_KEYS = ["receivables", "inventory", "trade_payables", "other_ca", "other_liab", "nwc", "delta_nwc", None,
           "loans_advances", None, "dso", "dio", "dpo", "ccc"]
CF_KEYS = ["net_profit", "depreciation", "wc_other", "cfo", None, "capex", "other_investing", "cfi", None,
           "dividends", "minority_dividends", "lease_repaid", "other_financing", "cff", None, "net_cash_flow",
           "opening_cash", "closing_cash", None, "fcf", None, "cash_check", None, "memo_repayment", "memo_proceeds"]
BS_KEYS = [("h_le",), "equity_capital", "reserves", "total_equity", "minority_interest", "lt_borrowings",
           "st_borrowings", "lease_liabilities", "other_borrowings", "borrowings", "trade_payables", "other_liab",
           "total_liabilities", None, ("h_a",), "fixed_assets", "cwip", "investments", "receivables", "inventory", "cash",
           "other_ca", "loans_advances", "total_assets", None, "balance_check", None, ("h_r",), "roa", "roe", "roce",
           "debt_equity", "invested_capital", "current_assets", "current_liabilities", "current_ratio", "quick_ratio",
           "cash_ratio"]


def _cb_keys(fin: CompanyFinancials) -> List:
    items = sorted(range(len(fin.expense_items)), key=lambda k: fin.expense_items[k].kind != "COGS")
    keys: List = [("h_items",)]
    keys += [f"item_{k}" for k in items]
    keys += [None, "total_cogs", "total_opex", "total_items", "reported_expenses", "rounding", None, ("h_pct",)]
    keys += [f"pct_{k}" for k in items]
    return keys


def build_layouts(ctx: Ctx):
    ctx.rows[S_IS] = _layout(IS_KEYS)
    ctx.rows[S_PPE] = _layout(PPE_KEYS)
    ctx.rows[S_WC] = _layout(WC_KEYS)
    ctx.rows[S_CF] = _layout(CF_KEYS)
    ctx.rows[S_BS] = _layout(BS_KEYS)
    ctx.rows[S_SCH] = _layout(SCH_KEYS)
    ctx.rows[S_CB] = _layout(_cb_keys(ctx.fin))
    if rb_provided(ctx):
        ctx.rows[S_RB] = _layout(_rb_keys(ctx.drivers.revenue_build))


def rb_provided(ctx: Ctx) -> bool:
    rb = ctx.drivers.revenue_build
    return rb is not None and rb.provided


def _rb_keys(rb) -> List:
    keys: List = []
    if rb.tpl.company_kpis:
        keys += [("h_co",)] + [f"c_{k.key}" for k in rb.tpl.company_kpis] + [None]
    if rb.tpl.stress_kpi:  # bull / bear move this KPI (metals price deck) instead of adding the growth offset
        keys += [("h_stress",), "stress_bull", "stress_bear", "stress", None]
    keys += [("h_seg",)]
    for j, s in enumerate(rb.segments):
        keys += [(f"s{j}_head",), f"s{j}_rev", f"s{j}_growth"]
        for k in rb.tpl.segment(s.kind).kpis:
            if k.key != "revenue_cr":
                keys.append(f"s{j}_{k.key}")
                if s.kind is None and k.key == rb.tpl.stress_kpi:
                    keys.append(f"s{j}_{k.key}_scen")  # the KPI in the active scenario
        keys += [f"s{j}_k_{chk.key}" for chk in rb.tpl.segment(s.kind).segment_checks]
        keys += [f"s{j}_ebitda"] if rb.has_ebitda else []
        keys += [f"s{j}_share", None]
    keys += [("h_total",), "seg_total", "reported", "recon", "recon_pct", "cons", "cons_growth", None]
    if rb.has_ebitda:
        keys += [("h_ebitda",), "seg_ebitda", "reported_ebitda", "elim", "elim_pct", "cons_ebitda", "cons_margin",
                 None]
    keys += [("h_scen",), "offset", "scen_rev", "scen_growth", None, ("h_check",), "gap", "fy1_q"]
    if rb.tpl.cross_check is not None:
        keys += ["xc_implied", "xc_gap"]
    keys += [f"k_{chk.key}" for chk in rb.tpl.company_checks]
    return keys
