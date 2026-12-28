---
inclusion: always
---

# Product: Equity Research Agent (NSE/BSE)

## What it does

Turns an NSE symbol into three outputs built from reported Screener.in financials and yfinance market data:

Non-financial companies and lenders (banks and NBFCs) are covered. A lender gets the same three outputs from the
lender model (`equity_agent/bank/`): forecast on total assets, valuation on residual income, price to book and P/E.

1. An Excel valuation model: Tesla-style Dashboard in the company's brand colour, 3-statement model (reported actuals
   plus a 5-year forecast), revenue build, schedules, 3-stage DCF, valuation summary, peers, scenarios, ratios and a
   Checks sheet. Every forecast and valuation item is a live formula.
2. A broker-style PDF research report that uses the same numbers.
3. `summary.json` and `research_pack.json` for the host AI agent.

Optional outputs for non-financial companies, each behind its own flag: a pitch deck from the same numbers as the PDF
(`--pptx`), an earnings preview before results and an earnings recap after them (`--earnings-preview`,
`--earnings-recap`; JSON + one-page PDF), and in coverage mode a sector report over the list (`--sector-report`).
The PDF and the workbook also carry operating leverage and capital allocation and a dividend discount cross-check
that never changes the target; market sizing and the value chain come only from the host agent's sourced research.

## Users

* Students, finance-cell members and retail analysts who want an institutional-style starting point.
* Host AI agents (Kiro, Claude, Codex, Cursor, Hermes) that run the CLI, research the company and write the narrative.

## Two-agent design

* The Python engine does all the number work and makes no LLM calls.
* The host agent researches primary sources and writes `<SYMBOL>_narrative.json` and, optionally,
  `<SYMBOL>_analyst_inputs.json`. It refers to model numbers by token and changes numbers only through sourced
  analyst inputs.
* Step 1 (`--ticker X`) writes a watermarked draft. Step 2 (`--ticker X --render`) reuses the cached data and writes
  the final report.
* Coverage mode (`--tickers A,B,C` or `--watchlist FILE`) runs drafts for a list and ranks them in `coverage.json`,
  `coverage.xlsx` and `coverage.pdf`. An unattended batch never produces a final report: that still needs a narrative.

## Non-negotiable product rules

* Every historical figure is a reported number or an exact sum of reported numbers. Missing or inconsistent data
  stops the run (exit 4). Never fill gaps.
* Every analyst input and narrative fact carries a source.
* Every high-severity credibility flag needs a written answer in the narrative.
* Reports state whether a human analyst reviewed them.
* Banks and NBFCs run through the lender model by default (`EQUITY_AGENT_BANKS=0` switches it off). Insurers,
  financial holding / investment companies and other non-lenders in Screener's financial layout are out of scope
  (exit 3).
* A lender report never shows a section that makes no sense for a lender (working capital, capex / free cash flow,
  EV/EBITDA, DCF), and says plainly when it runs on the automatic core (provisions not separated from operating
  costs).
* The output is educational, model-generated research. It is not investment advice or a SEBI-registered research
  report. Keep the disclaimers.

## Stable interfaces (do not break)

* CLI flags in `generate_equity_report.py` and the exit codes: 0 ok, 1 other, 2 symbol not found, 3 company type not supported (insurers, holding companies), 4 data
  validation, 5 network, 6 narrative / analyst inputs invalid.
* Output file names under `output/` and `pdf_report.write_pdf(path, res)`, including the optional
  `<SYMBOL>_Pitch_Deck.pptx`, `<SYMBOL>_earnings_preview.json` / `.pdf`, `<SYMBOL>_earnings_recap.json` / `.pdf`
  and `sector_report.json` / `sector_report.pdf` (next to `coverage.json`).
* `coverage.json` (per-ticker keys and the batch exit-code rule) and the `<SYMBOL>_what_changed.json` note.
* The host-agent contract in `AGENT.md`.
