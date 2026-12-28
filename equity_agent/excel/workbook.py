"""Entry points: ``build_workbook`` runs the sheet writers in order; ``write_model`` saves the file."""
from __future__ import annotations

from typing import Optional

from openpyxl import Workbook
from openpyxl.workbook.properties import CalcProperties

from ..brand import Palette
from ..drivers import Drivers
from ..financials import CompanyFinancials
from ..market_data import MarketData
from ..model_engine import Forecast
from ..valuation import Valuation

from .analyst_inputs import write_analyst_inputs
from .base import S_COVER, S_DASH, S_DCF, S_VAL, Ctx
from .capital_allocation import write_capital_allocation
from .checks import write_checks
from .cover import write_cover
from .dcf import DCF_ROWS, write_dcf
from .ddm import write_ddm
from .drivers import _link_scenario_multiples, write_drivers
from .finalize import _finalize
from .layout import build_layouts
from .peers import write_peers
from .quarterly import write_quarterly
from .ratios import write_ratios
from .revenue_build import write_revenue_build
from .scenarios import write_scenarios
from .scores import write_scores
from .schedules import write_schedules
from .statements import (write_balance_sheet, write_cash_flow, write_cost_breakdown, write_income_statement, write_ppe,
                         write_working_capital)
from .valuation_extras import write_valuation_extras
from .valuation_summary import write_valuation_summary
from .valuation_depth import write_valuation_depth
from .wacc import write_wacc


def build_workbook(fin: CompanyFinancials, drivers: Drivers, forecast: Forecast, val: Valuation, palette: Palette,
                   cfg: dict, md: Optional[MarketData] = None, peers=None, analyst=None, flags=None,
                   snapshot=None, flag_responses=None, monte_carlo=None, consensus=None) -> Workbook:
    from ..config import with_defaults
    from ..dashboard import build_dashboard  # local import: dashboard needs the row layouts

    ctx = Ctx(fin=fin, drivers=drivers, forecast=forecast, val=val, palette=palette, cfg=with_defaults(cfg), md=md,
              peers=peers, analyst=analyst, flags=list(flags or []), snapshot=snapshot,
              flag_responses=dict(flag_responses or {}), monte_carlo=monte_carlo, consensus=consensus)
    build_layouts(ctx)
    ctx.rows[S_DCF] = DCF_ROWS
    wb = Workbook()
    wb.active.title = S_COVER  # filled last (live links to the model)
    wb.create_sheet(S_DASH)  # placeholder position; filled by build_dashboard
    write_drivers(wb, ctx)
    write_analyst_inputs(wb, ctx)
    write_cost_breakdown(wb, ctx)
    write_revenue_build(wb, ctx)
    write_income_statement(wb, ctx)
    write_quarterly(wb, ctx)
    write_ppe(wb, ctx)
    write_working_capital(wb, ctx)
    write_cash_flow(wb, ctx)
    write_balance_sheet(wb, ctx)
    write_schedules(wb, ctx)
    write_wacc(wb, ctx)
    write_dcf(wb, ctx)
    write_peers(wb, ctx)
    write_valuation_summary(wb, ctx)
    _link_scenario_multiples(wb, ctx)
    write_scenarios(wb, ctx)
    write_valuation_extras(wb, ctx)  # football field + implied multiples (needs the Scenarios rows)
    write_valuation_depth(wb, ctx)  # consensus comparison (Analyst Inputs) and the Monte Carlo snapshot sheet
    write_ratios(wb, ctx)
    write_scores(wb, ctx)
    write_capital_allocation(wb, ctx)  # after Scores: operating leverage and uses of cash from operations
    write_ddm(wb, ctx)  # after DCF Valuation: dividend discount cross-check (not in the target)
    write_checks(wb, ctx)
    write_cover(wb, ctx)
    # sheet order: Valuation Summary before Peers
    wb.move_sheet(S_VAL, offset=-1)
    build_dashboard(wb, ctx)
    _finalize(wb, ctx)
    wb.calculation = CalcProperties(fullCalcOnLoad=True)
    wb.active = wb.sheetnames.index(S_DASH)
    return wb


def write_model(path, *args, cache_values: Optional[bool] = None, **kwargs) -> str:
    """Build and save the workbook. With LibreOffice installed the saved file also gets cached values (every formula's
    result stored next to it), so viewers that do not recalculate (previews, pandas, mail clients) show numbers; Excel
    still recalculates on open. ``cache_values=None`` follows the EQUITY_AGENT_CACHE_VALUES environment variable
    (default on; "0" turns it off)."""
    from ..dashboard import add_year_spinner
    wb = build_workbook(*args, **kwargs)
    wb.save(path)
    spinner = getattr(wb, "year_spinner", None)
    if spinner:
        add_year_spinner(path, spinner)  # form control next to Dashboard!E6 (openpyxl cannot write one)
    store_cached_values(path, cache_values)
    return str(path)


def store_cached_values(path, cache_values: Optional[bool] = None) -> bool:
    """The cached-values step of a saved workbook (industrial and lender): with LibreOffice installed, store every
    formula's result next to it. ``cache_values=None`` follows EQUITY_AGENT_CACHE_VALUES (default on; "0" turns it
    off). Returns whether the values were stored (False without LibreOffice)."""
    import os

    from .. import recalc

    if cache_values is None:
        cache_values = os.environ.get("EQUITY_AGENT_CACHE_VALUES", "1") != "0"
    if cache_values and recalc.soffice_path() is not None:
        recalc.cache_values(path)
        return True
    return False
