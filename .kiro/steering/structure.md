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
  revenue_build.py          sector templates (IT services, autos, consumer, multi-segment, generic)
  model_engine.py           3-statement forecast, capex / lease / minority / share schedules
  ratios.py                 the single definition of every ratio
  valuation.py              3-stage DCF, P/E reversion, peer EV/EBITDA, SOTP, scenarios, rating
  peers.py                  peer set, Tukey trim, percentiles, multi-year history
  checks.py                 model credibility checks, company quality flags (category) and FLAG_TITLES
  technicals.py             moving averages, RSI, support / resistance, relative returns
  analyst_inputs.py         sourced overrides, guidance record, promoter pledge, validation
  narrative.py              narrative schema, tokens, citations, lint, framework completeness
  research_pack.py          research_pack.json for the host agent
  history.py                output/history/<SYMBOL>.jsonl, change in estimates, guidance log; run log (learnings.json)
  brand.py                  logo and brand colour (WCAG contrast)
  excel_writer.py           workbook sheets and live formulas
  dashboard.py              Dashboard and Dashboard_Calc sheets
  recalc.py                 LibreOffice recalculation and cached values
  pdf_report.py             thin wrapper: write_pdf(path, res)
  pipeline.py               orchestrates draft and render runs
  report/                   PDF package: styles, layout, charts, metrics, builder, sections/
  server/                   tool server (MCP over HTTP): security, config, jobs, service, http, app
config/market.json          market inputs with sources and as-of date
scripts/                    capture_fixture, snapshot_results, baseline_report
tests/                      offline tests; fixtures/screener/<SYMBOL>/, fixtures/agent/
docs/superpowers/specs/     design docs, plans, baseline and HANDOFF tracker
legacy/                     previous single-file generator (kept for the banking code)
output/                     generated files (git-ignored); output/agent/ holds host-agent JSON
.kiro/                      Kiro steering, specs and hooks
```

## Where changes go

* A new number: compute it in the engine module that owns it, add the Excel formula in `excel_writer.py` or
  `dashboard.py`, add a parity test, then show it in the PDF section under `equity_agent/report/sections/`.
* A new flag: add the check in `checks.py`, a title in `FLAG_TITLES`, and list it in `AGENT.md` if the host agent
  must answer it.
* A new narrative field: schema and validation in `narrative.py`, rendering in `report/sections/research.py`,
  documentation in `AGENT.md`.
