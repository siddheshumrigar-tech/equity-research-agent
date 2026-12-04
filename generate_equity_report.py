#!/usr/bin/env python3
"""Equity research agent CLI (NSE/BSE stocks, Screener.in data).

    python generate_equity_report.py --ticker TATATECH

Writes to ./output:
    {SYMBOL}_Financial_Model.xlsx      Tesla-style dashboard + 3-statement model
    {SYMBOL}_Equity_Research_Report.pdf
    {SYMBOL}_summary.json              machine-readable result for the calling agent

    {SYMBOL}_research_pack.json        numbers, flags and schemas for the host agent's narrative

Two-step agent workflow: run once (draft), write {SYMBOL}_narrative.json (and optionally
{SYMBOL}_analyst_inputs.json) from the research pack, then run again with --render.

Exit codes: 0 ok, 2 symbol not found, 3 company type not supported (insurers,
financial holding / investment companies; banks and NBFCs run through the lender model),
4 data validation failed, 5 network failure, 6 narrative / analyst inputs invalid, 1 other error.
On failure a summary JSON with "status": "error" is still written.
"""
from __future__ import annotations

import sys
from pathlib import Path

if sys.version_info < (3, 10):  # reportlab 4 and the engine need 3.10+; fail here with a clear message
    sys.exit(f"Equity Research Agent needs Python 3.10 or newer (this is {sys.version.split()[0]}).")

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

# The CLI lives in equity_agent/cli.py so the installed ``equity-agent`` command and this script are one program.
from equity_agent.cli import _digest, _log_run, _write_error, main, send_email  # noqa: E402,F401

if __name__ == "__main__":
    sys.exit(main())
