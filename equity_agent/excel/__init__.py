"""Write the financial model workbook.

Actual years are typed-in reported values (blue font). Forecast years are Excel
formulas (black font) that reference the Drivers sheet, so the scenario switch
(Drivers!C4: 1 Base, 2 Bull, 3 Bear) re-runs the whole forecast and valuation.
Each driver also has one cell per forecast year (Drivers!G:K): working-capital
days glide from the last reported year, and sourced analyst overrides are typed
there (orange fill, cell comment with the source). The Python engine in
``model_engine.py`` / ``valuation.py`` computes the same numbers; tests
recalculate the workbook and compare.

The only stored (non-formula) model results are the bull / base / bear columns and
the reverse-DCF grid on the Scenarios sheet (snapshot at build); its check cells
prove the live scenario equals its stored value. The Checks sheet holds the
integrity checks and the master status shown on the Cover and the Dashboard; the
Cover is written last so its values link to the model.

Hygiene (``_finalize``): one input style (``mark_input``: yellow, or orange for a
sourced analyst input; the only unlocked cells), every sheet protected without a
password, number formats without negative zero (``safe_format``), print areas and
titles, and names for the main inputs and results. ``write_model`` stores cached
values with LibreOffice when it is installed (``recalc.cache_values``).

The package has one module per sheet or group of related sheets:

* ``base``: sheet names, number formats, colours, the build context ``Ctx`` and the cell helpers (imports no
  sheet module)
* ``layout``: row layouts of the statement sheets (``build_layouts``)
* ``drivers``, ``analyst_inputs``, ``revenue_build``, ``statements`` (Income Statement, Cost Breakdown, PP&E,
  Working Capital, Cash Flow, Balance Sheet), ``quarterly``, ``schedules``, ``wacc``, ``dcf``, ``peers``,
  ``valuation_summary``, ``valuation_extras``, ``scenarios``, ``ratios``, ``scores``, ``capital_allocation``,
  ``checks``, ``cover``: the sheets
* ``finalize``: workbook hygiene (``safe_format``, protection, print setup, names)
* ``workbook``: ``build_workbook`` (the order of the sheet writers) and ``write_model``

* ``bank_base``, ``bank_statements``, ``bank_drivers``, ``bank_residual``, ``bank_valuation``, ``bank_scenarios``,
  ``bank_checks``, ``bank_workbook``: the lender workbook (banks and NBFCs; ``write_lender_model``), built on the same helpers; it does not change the
  industrial workbook

The Dashboard and Dashboard_Calc sheets are in ``equity_agent/dashboard.py``. ``equity_agent/excel_writer.py``
re-exports the names of this package for existing imports.
"""
from .bank_workbook import build_lender_workbook, write_lender_model  # noqa: F401
from .workbook import build_workbook, write_model  # noqa: F401
