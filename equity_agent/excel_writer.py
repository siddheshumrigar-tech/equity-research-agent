"""Compatibility module: the workbook writer now lives in the package ``equity_agent.excel`` (one module per
sheet or group of sheets; see its docstring). Every name this module used to define is re-exported here, so
``from equity_agent.excel_writer import write_model`` and the other existing imports keep working.

New code should import from ``equity_agent.excel`` (``write_model``, ``build_workbook``) or from the module that
owns the name, for example ``equity_agent.excel.base`` for sheet names and number formats.
"""
from .excel.workbook import build_workbook, write_model  # noqa: F401  (the entry points)

from .excel.base import (  # noqa: F401
    BLACK, BLUE, BUILD_FILL, F_DATE, F_DAYS, F_EPS, F_NUM, F_NUM1, F_PCT, F_RS, F_X, F_X1, GREY, INPUT_FILL, LABEL_MAX,
    OVERRIDE_FILL, READONLY_INPUTS, S_AI, S_BS, S_CALC, S_CAP, S_CB, S_CF, S_CHK, S_COVER, S_DASH, S_DCF, S_DDM, S_DRV, S_IS,
    S_PEERS,
    S_PPE, S_Q, S_RAT, S_RB, S_SCEN, S_SCH, S_SCORES, S_VAL, S_WACC, S_WC, THIN, YEAR_COL0, Ctx, Value, _comment, _fill,
    _head_row, _label, _layout, _period_header, _put, _section, _title, _write_row, mark_input, q, split_label)
from .excel.layout import (  # noqa: F401
    BS_KEYS, CF_KEYS, IS_KEYS, PPE_KEYS, SCH_KEYS, WC_KEYS, _cb_keys, _rb_keys, build_layouts, rb_provided)
from .excel.drivers import (  # noqa: F401
    ANCHOR_KEYS, SC_KEYS, _anchor_rows, _driver_inputs, _history_formula, _link_scenario_multiples, _write_anchors,
    _write_scenario_inputs, write_drivers)
from .excel.revenue_build import write_revenue_build  # noqa: F401
from .excel.statements import (  # noqa: F401
    write_balance_sheet, write_cash_flow, write_cost_breakdown, write_income_statement, write_ppe, write_working_capital)
from .excel.quarterly import (  # noqa: F401
    Q_BLOCK, Q_BLOCK0, Q_BROWS, Q_DATA, Q_KEYS, Q_ROWS, _q_shown, q_anchored, q_cell, write_quarterly)
from .excel.schedules import write_schedules  # noqa: F401
from .excel.wacc import WACC_ROWS, write_wacc  # noqa: F401
from .excel.dcf import DCF_LINE_KEYS, DCF_ROWS, HELPER_COL0, _SUM_KEYS, _write_sensitivity, write_dcf  # noqa: F401
from .excel.ddm import DDM_ROWS, write_ddm  # noqa: F401
from .excel.peers import PEER_COLS, PEER_HISTORY_LABELS, _write_peer_history, write_peers  # noqa: F401
from .excel.valuation_summary import (  # noqa: F401
    _rating_formula, _write_linked_sotp, _write_target_sensitivity, write_valuation_summary)
from .excel.valuation_extras import write_valuation_extras  # noqa: F401
from .excel.ratios import RAT_KEYS, write_ratios  # noqa: F401
from .excel.scores import write_scores  # noqa: F401
from .excel.capital_allocation import CAP_KEYS, write_capital_allocation  # noqa: F401
from .excel.scenarios import SCEN_INDEX, SCEN_ROWS, write_scenarios  # noqa: F401
from .excel.checks import CHECK_STATUS_OK, write_checks  # noqa: F401
from .excel.analyst_inputs import write_analyst_inputs  # noqa: F401
from .excel.cover import write_cover  # noqa: F401
from .excel.finalize import (  # noqa: F401
    EMU_PER_PT, NAMED_RANGES, _drawing_end, _finalize, _split_sections, _unquoted, _zero_text, is_date_format,
    safe_format)
