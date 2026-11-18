# Design: institutional-grade research agent, v2

Full plan, audit findings with code locations and results: `docs/superpowers/specs/2026-11-16-institutional-v2-plan.md`.
Session tracker: `docs/superpowers/specs/HANDOFF.md`.

## Data flow

```mermaid
flowchart LR
    A[Screener + yfinance] --> B[Financials: exact tax, minority,<br/>exceptional items, adjusted EPS]
    B --> C[Market snapshot:<br/>one price, date, 52w range]
    B --> D[FY1 anchored on<br/>reported quarters]
    K[analyst_inputs:<br/>KPIs, segments, SOTP, shocks] --> E
    D --> E[Revenue build template<br/>or top-down path to anchors]
    E --> F[3-statement forecast +<br/>capex, lease, minority schedules]
    F --> G[DCF from valuation date]
    F --> H[Relative: partial P/E reversion,<br/>trimmed peers, SOTP]
    G --> I[Full-stress scenarios]
    H --> I
    I --> J[Checks + flags]
    J --> L[Excel: live formulas, Checks,<br/>Quarterly, Schedules, Revenue Build, Ratios]
    J --> M[PDF: contents, no repeats,<br/>change in estimates]
    N[narrative: complete frameworks,<br/>review status] --> M
    M --> O[Run history]
    O --> M
```

## Decisions agreed with the user

1. Scope: fix everything in the audit, in phases: model, then Excel, then PDF. Ratings will change.
2. P/E partial reversion (50% of the gap to the 5-year median) on EPS excluding exceptional items.
3. EV/EBITDA: Tukey-trimmed (1.5 x IQR) peer median; 25th / 75th percentile in bear / bull.
4. Scenario stress: WACC +1 / -1 pp, terminal growth -1 / +0.5 pp capped below the risk-free rate. All in
   `config/market.json`.
5. FY1 from reported quarters; analyst override wins.
6. Years 2-5 glide to anchors (10-year CAGR averaged with trimmed peer 5-year growth, bounded g to 20%; 10-year median
   margin).
7. Capex = maintenance + growth; depreciation capped; CWIP ratio; leases forecast; fade reinvestment to g / RONIC.
8. Tax = PBT - net profit; EPS on "Profit for EPS"; adjusted PAT = "Profit excl Excep".
9. DCF from the valuation date.
10. One price, price date and 52-week range; one FCF definition (CFO - capex in charts, FCFF only in the DCF).
11. Five fixed revenue-build templates, every KPI sourced, base year within 2%.
12. New Excel sheets and PDF features (contents, bookmarks, change in estimates, target history).
13. All work on `feature/institutional-v2`, one commit per task with tests green.
14. Offline fixtures for TATATECH, ASIANPAINT, TCS and RELIANCE; live two-step runs for all 5 tickers at the end.
15. CLI, exit codes, file names and `write_pdf(path, res)` unchanged; no LLM calls.

## Module changes

| Area | Modules |
|---|---|
| Reported data | `financials.py`, `market_data.py` (`MarketSnapshot`) |
| Forecast | `quarterly.py`, `drivers.py`, `model_engine.py`, `revenue_build.py` |
| Valuation | `valuation.py`, `peers.py`, `checks.py` (`FLAG_TITLES`) |
| Excel | `excel_writer.py`, `dashboard.py`, `recalc.py` (moved from `tests/`) |
| PDF | `report/layout.py`, `report/charts.py`, `report/builder.py` (`multiBuild`), `report/sections/*` |
| Narrative | `narrative.py` (framework completeness, shocks, lint, review block), `history.py` |

## Success criteria

* All tests pass; Excel matches Python for every new item.
* No exhibit appears twice; no "-0.0"; page fill at least 60%; no page ends on a heading.
* One price, price date and 52-week range across the report and workbook.
* Every high flag answered; every Checks-sheet item passes on the fixtures.
* A before / after ratings table for all 5 tickers.

## Result (17-Nov-2026, live data, both steps, sourced analyst inputs)

| Symbol | Target v1 / v2 | Rating v1 / v2 | v2 bear / bull |
|---|---|---|---|
| TCS | 3,107 / 2,986 | BUY / BUY | 1,942 / 4,197 |
| MARUTI | 17,151 / 11,311 | BUY / SELL | 7,878 / 16,539 |
| TATATECH | 563 / 510 | SELL / SELL | 315 / 723 |
| RELIANCE | 794 / 1,696 | SELL / BUY | 1,477 / 1,931 |
| ASIANPAINT | 1,553 / 1,536 | SELL / SELL | 971 / 2,289 |

Every high flag is answered, narrative lint is empty and MODEL CHECKS is OK in all five workbooks.
