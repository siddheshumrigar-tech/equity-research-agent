---
inclusion: always
---

# Project structure

```
generate_equity_report.py   CLI entry point (thin script over equity_agent/cli.py)
pyproject.toml              package metadata, console commands equity-agent and equity-agent-server
equity_agent/
  cli.py                    CLI: flags, exit codes, email, run digest
  screener_client.py        Screener.in fetch, parse, cache, rate limit
  financials.py             reported statements, tax, minority, exceptional items, validation
  quarterly.py              last 12 quarters, YTD, FY1 anchor
  market_data.py            one MarketSnapshot: price, price date, 52-week range, beta
  drivers.py                historical drivers and glide paths to long-run anchors
  revenue_build.py          sector templates (IT services, autos, consumer, multi-segment, pharma, cement, capital goods, metals, generic)
  model_engine.py           3-statement forecast, capex / lease / minority / share schedules
  ratios.py                 the single definition of every ratio
  scores.py                 composite financial-health scores (Altman, Piotroski, Beneish, Ohlson, Sloan, Montier,
                            Graham number, Magic Formula) on the ratios of ratios.py; industrial only
  capital_allocation.py     uses of cash from operations (exact identity on reported cash-flow lines), 5-year window,
                            window ROIIC; operating leverage itself is ratios.operating_leverage; industrial only
  valuation.py              3-stage DCF, P/E reversion, peer EV/EBITDA, SOTP, scenarios, rating; dividend_discount
                            (two-stage DDM cross-check, never in the target or the rating)
  peers.py                  peer set, Tukey trim, percentiles, multi-year history
  checks.py                 model credibility checks, company quality flags (category) and FLAG_TITLES
  technicals.py             moving averages, RSI, support / resistance, relative returns; MACD, Bollinger Bands,
                            volatility, Sharpe, maximum drawdown (extended, industrial report)
  analyst_inputs.py         sourced overrides, guidance record, promoter pledge, validation
  narrative.py              narrative schema, tokens, citations, lint, framework completeness
  research_pack.py          research_pack.json for the host agent
  documents.py              primary-source links from the Screener page's Documents section
  filings.py                results-filing XBRL: segment table parser, filing store, multi-segment detection
  draft_inputs.py           <SYMBOL>_analyst_inputs.draft.json pre-filled from filings (never read by the engine)
  market_refresh.py         explicit refresh of the 10-year G-sec yield in config/market.json (not run by a report)
  history.py                output/history/<SYMBOL>.jsonl, change in estimates, guidance log; run log (learnings.json)
  batch.py                  coverage mode: sequential, resumable batch of drafts; coverage.json; exit-code rule
  coverage.py               coverage.xlsx and the one-page coverage.pdf (ranking, changes, guidance, track record)
  retry.py                  retry policy: exponential back-off, jitter, Retry-After (used by ScreenerClient._http_get)
  guidance_score.py         recorded guidance scored against reported figures; management track record
  results_day.py            new-quarter check and the <SYMBOL>_what_changed note
  earnings_note.py          earnings preview / recap notes (quarter estimate by last year's seasonality, beat / in
                            line / miss on the guidance_scoring tolerances, consensus.quarters); JSON + one-page PDF
  sector_report.py          sector_report.json / .pdf from a coverage run (a view of the summaries; no new numbers)
  track_record.py           past reports in the history file against the share price since
  layout_check.py           the tables and rows the parser depends on (scripts/canary.py runs it live)
  brand.py                  logo and brand colour (WCAG contrast)
  bank/                     lender model (banks and NBFCs); pipeline.analyse hands a bank-layout company to it
    data.py                 both Screener views, bank / NBFC classification, rejection of insurers and holding companies
    financials.py           BankFinancials and its validation
    drivers.py, forecast.py asset-based drivers (10-year anchors, FY1 from quarters) and the forecast
    valuation.py            residual income, own price to book and P/E, weights, scenarios, sensitivity grids
    checks.py               lender flags (model and company families), leverage bound
    build.py                analyst inputs for lenders: bank_build, bank_group (sum of the parts), group detection
    peers.py                peer price to book and ROE (cross-check only)
    narrative.py            lender thesis exhibit keys, risk-shock drivers and the model re-run for a shock
    pipeline.py             analyse_lender -> LenderResult; outputs (workbook, PDF, pack, summary, history), tokens
  excel/                    workbook package: one module per sheet or group of sheets, live formulas
    base.py                 sheet names, formats, colours, Ctx (build context), cell helpers; imports no sheet module
    layout.py               row layouts of the statement sheets (build_layouts runs before any sheet is written)
    drivers.py              Drivers: scenario switch, per-year driver cells, anchors, input block, scenario offsets
    analyst_inputs.py       Analyst Inputs
    revenue_build.py        Revenue Build
    statements.py           Income Statement, Cost Breakdown, PP&E Schedule, Working Capital, Cash Flow, Balance Sheet
    quarterly.py            Quarterly and the FY1 anchor block
    schedules.py            Schedules: leases, debt, minority interest, shares, enterprise value
    wacc.py, dcf.py         CAPM & WACC; DCF Valuation and its WACC x g grid
    peers.py                Peers and peer history
    valuation_summary.py    Valuation Summary: methods, target, rating, linked SOTP, target grid
    valuation_extras.py     Valuation Summary: football field and implied multiples (after Scenarios)
    scenarios.py, ratios.py, checks.py, cover.py   the sheets of the same names
    scores.py               Scores: every score component as a live formula, zones, constants block
    capital_allocation.py   Capital Allocation (after Scores): operating leverage and the uses of CFO, live formulas
    ddm.py                  DDM Valuation (after DCF Valuation): the dividend discount cross-check, live formulas
    finalize.py             hygiene, run last: safe_format, protection, print setup, defined names
    workbook.py             build_workbook (order of the sheet writers) and write_model (the entry point)
    bank_base.py, bank_statements.py, bank_drivers.py, bank_residual.py, bank_valuation.py, bank_scenarios.py,
    bank_checks.py, bank_workbook.py   lender workbook (banks and NBFCs):
                            write_lender_model; same helpers, industrial workbook unchanged (docs/upgrade/bank-model.md)
  excel_writer.py           re-exports the names of excel/ so existing imports keep working; no code
  dashboard.py              Dashboard and Dashboard_Calc sheets
  recalc.py                 LibreOffice recalculation and cached values
  pdf_report.py             thin wrapper: write_pdf(path, res)
  pipeline.py               orchestrates draft and render runs
  report/                   PDF package: styles, layout, charts, metrics, builder, sections/;
                            sections/scorecard.py: financial health scorecard and the page-1 score line;
                            sections/capital_allocation.py: operating leverage and capital allocation (after the
                            scorecard); deck.py: the pitch deck <SYMBOL>_Pitch_Deck.pptx (python-pptx, lazy import);
                            earnings_note.py: the one-page earnings preview / recap PDF;
                            bank_builder.py and sections/bank_*.py: the lender report (same frame, lender sections)
  server/                   tool server (MCP over HTTP): security, config, jobs, service, http, app
config/market.json          market inputs with sources and as-of date
scripts/                    capture_fixture, snapshot_results, baseline_report, compare_workbooks, refresh_market_inputs,
                            trim_filing_sample, canary (live layout check; not a test)
tests/                      offline tests; fixtures/screener/<SYMBOL>/, fixtures/lenders/<SYMBOL>/ (both views),
                            fixtures/agent/, fixtures/filings/, fixtures/market/
docs/superpowers/specs/     design docs, plans, baseline and HANDOFF tracker
legacy/                     previous single-file generator (kept for the banking code)
output/                     generated files (git-ignored); output/agent/ holds host-agent JSON
.kiro/                      Kiro steering, specs and hooks
```

## Where changes go

* A new number: compute it in the engine module that owns it, add the Excel formula in the sheet's module under
  `equity_agent/excel/` or in `dashboard.py`, add a parity test, then show it in the PDF section under
  `equity_agent/report/sections/`.
* A new flag: add the check in `checks.py`, a title in `FLAG_TITLES`, and list it in `AGENT.md` if the host agent
  must answer it.
* A new narrative field: schema and validation in `narrative.py`, rendering in `report/sections/research.py`,
  documentation in `AGENT.md`.
* A new table or row the parser reads from Screener: add it to `layout_check.py` so the canary watches it.
* Lenders: engine in `bank/`, sheets in `excel/bank_*.py`, report sections in `report/sections/bank_*.py`. Shared
  frames (front-page sidebar, thesis, flags, disclosures) take a lender through a parameter; content that differs
  gets its own lender module.
* Coverage mode: `batch.py` runs tickers through the CLI's own single-ticker run; the coverage table and the sector
  report (`sector_report.py`) are views of the per-ticker summaries and compute no valuation number of their own.
* Deck and earnings notes: format the numbers of the `RunResult` / the note with the PDF's helpers; compute nothing
  in `report/deck.py` or `report/earnings_note.py`.
