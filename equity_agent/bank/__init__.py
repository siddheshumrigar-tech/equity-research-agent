"""Lenders (banks and NBFCs): data, automatic core forecast, residual-income valuation, bank build and groups.

Lenders run by default: ``pipeline.analyse`` hands a company in Screener's bank / financial statement layout to
``bank.pipeline.analyse_lender``. ``EQUITY_AGENT_BANKS=0`` switches lender coverage off (a lender then exits with
code 3, as before step 4). Insurers and financial holding / investment companies are never modelled (exit 3).
The formulas are written out in ``docs/upgrade/bank-model.md``.
"""
import os

GATE_ENV = "EQUITY_AGENT_BANKS"
_OFF = ("0", "false", "no", "off")


def lenders_enabled() -> bool:
    """True unless the environment switches lender coverage off (``EQUITY_AGENT_BANKS=0``)."""
    return os.environ.get(GATE_ENV, "").strip().lower() not in _OFF
