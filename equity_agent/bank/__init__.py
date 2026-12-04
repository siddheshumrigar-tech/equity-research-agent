"""Lenders (banks and NBFCs): data, automatic core forecast, residual-income valuation, bank build and groups.

Reached only through the gate (``EQUITY_AGENT_BANKS=1`` or a direct call of ``bank.pipeline.analyse_lender``);
without it a lender still exits with code 3. The formulas are written out in ``docs/upgrade/bank-model.md``.
"""
import os

GATE_ENV = "EQUITY_AGENT_BANKS"


def lenders_enabled() -> bool:
    """True when the environment switches lender coverage on (``EQUITY_AGENT_BANKS=1``)."""
    return os.environ.get(GATE_ENV, "").strip().lower() in ("1", "true", "yes", "on")
