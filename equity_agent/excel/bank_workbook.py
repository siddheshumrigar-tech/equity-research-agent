"""The lender workbook (banks and NBFCs): ``build_lender_workbook`` runs the sheet writers in order;
``write_lender_model`` saves the file, with cached values when LibreOffice is installed.

Sheets: Cover Page, Dashboard (the standard dashboard of the industrial models with bank metrics), Drivers, Analyst
Inputs, Bank Build (only with a sourced build), Income Statement, Balance Sheet, Quarterly, Capital & Returns, Cost of
Equity, Residual Income, Valuation Summary, Peers, Scenarios, Monte Carlo (only when enabled), Checks and the hidden
Dashboard_Calc. Every forecast, Dashboard and valuation number is a live formula (``tests/test_bank_workbook.py``
recalculates the workbook and compares it with the Python engine); the only stored results are the bull / base /
bear snapshot and the sensitivity grids on the Scenarios sheet, as in the industrial workbook. The industrial
workbook is not changed.
"""
from __future__ import annotations

from typing import Optional

from openpyxl import Workbook
from openpyxl.workbook.properties import CalcProperties

from .analyst_inputs import write_analyst_inputs
from .bank_base import LENDER_SHEETS, BankCtx, analyst_shim, build_lender_layouts
from .bank_checks import write_bank_checks, write_bank_cover
from .bank_dashboard import write_bank_dashboard
from .bank_drivers import drivers_layout, link_scenario_multiples, write_bank_drivers
from .bank_statements import (quarterly_layout, write_bank_balance_sheet, write_bank_build,
                              write_bank_income_statement, write_bank_quarterly, write_capital_returns)
from .bank_residual import write_cost_of_equity, write_residual_income
from .bank_scenarios import write_bank_scenarios
from .bank_valuation import write_bank_peers, write_bank_valuation_summary
from .bank_valuation_depth import write_bank_valuation_depth
from .base import S_COVER, S_MC
from .finalize import _finalize


def build_lender_workbook(res, flag_responses: Optional[dict] = None) -> Workbook:
    """Workbook of a ``bank.pipeline.LenderResult``."""
    from ..config import with_defaults

    ctx = BankCtx(fin=res.fin, drivers=res.drivers, forecast=res.forecast, val=res.valuation, palette=res.palette,
                  cfg=with_defaults(res.cfg), md=res.market, peers=res.peers, analyst=analyst_shim(res.analyst),
                  flags=list(res.flags or []), snapshot=res.snapshot, flag_responses=dict(flag_responses or {}),
                  monte_carlo=getattr(res, "monte_carlo", None), consensus=getattr(res, "consensus", None),
                  res=res, build=res.build, group=res.group, warnings=list(res.warnings or []))
    build_lender_layouts(ctx)
    quarterly_layout(ctx)
    drivers_layout(ctx)
    wb = Workbook()
    wb.active.title = S_COVER  # filled last (live links to the model)
    write_bank_drivers(wb, ctx)
    write_analyst_inputs(wb, ctx)
    write_bank_build(wb, ctx)
    write_bank_income_statement(wb, ctx)
    write_bank_balance_sheet(wb, ctx)
    write_bank_quarterly(wb, ctx)
    write_capital_returns(wb, ctx)
    write_cost_of_equity(wb, ctx)
    write_bank_peers(wb, ctx)
    write_bank_valuation_summary(wb, ctx)  # before the Residual Income sheet: it holds the sum-of-the-parts rows
    write_residual_income(wb, ctx)
    link_scenario_multiples(wb, ctx)
    write_bank_scenarios(wb, ctx)
    write_bank_valuation_depth(wb, ctx)
    write_bank_checks(wb, ctx)
    write_bank_dashboard(wb, ctx)
    # sheet order (LENDER_SHEETS + optional Monte Carlo before Checks): Dashboard after Cover Page, Dashboard_Calc last
    sheet_order = (*LENDER_SHEETS[:-2], *((S_MC,) if ctx.monte_carlo is not None else ()), *LENDER_SHEETS[-2:])
    for pos, name in enumerate(s for s in sheet_order if s in wb.sheetnames):
        wb.move_sheet(name, offset=pos - wb.sheetnames.index(name))
    write_bank_cover(wb, ctx)
    _finalize(wb, ctx, names={"Scenario": "Drivers!$C$4", "CostOfEquity": ctx.refs["ke"], "g": ctx.refs["g"],
                              "Target": ctx.refs["target"], "Shares": ctx.drv["shares"]})
    wb.calculation = CalcProperties(fullCalcOnLoad=True)
    wb.active = 0
    # row and cell maps of this workbook (tests and later writers locate cells by key, not by label)
    wb.lender_map = {"rows": ctx.rows, "drow": ctx.drow, "drv": ctx.drv, "refs": ctx.refs}
    return wb


def write_lender_model(path, res, flag_responses: Optional[dict] = None, cache_values: Optional[bool] = None) -> str:
    """Build and save the lender workbook, then the cached-values step of ``workbook.write_model`` (a no-op without
    LibreOffice; ``cache_values=None`` follows EQUITY_AGENT_CACHE_VALUES)."""
    from ..dashboard import add_year_spinner
    from .workbook import store_cached_values

    wb = build_lender_workbook(res, flag_responses=flag_responses)
    wb.save(path)
    spinner = getattr(wb, "year_spinner", None)
    if spinner:
        add_year_spinner(path, spinner)  # form control next to Dashboard!E6 (openpyxl cannot write one)
    store_cached_values(path, cache_values)
    return str(path)
