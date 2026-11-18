# Design: institutional-grade research report (v1)

Full design and results: `docs/superpowers/specs/2026-11-11-institutional-upgrade-design.md` and
`docs/superpowers/specs/baseline.md`.

## Architecture

```mermaid
flowchart LR
    A[Run 1: --ticker X] --> B[Screener + yfinance<br/>financials, quarters,<br/>shareholding, peers, prices]
    B --> C[Model + 3-stage DCF<br/>+ relative valuation<br/>+ scenarios + checks]
    C --> D[X_research_pack.json<br/>numbers, flags, schemas]
    C --> E[Draft PDF + Excel<br/>DRAFT watermark]
    D --> F[Host agent researches<br/>annual report, concall, news]
    F --> G[X_narrative.json]
    F --> H[X_analyst_inputs.json<br/>sourced overrides]
    G --> I[Run 2: --ticker X --render]
    H --> I
    I --> J[Final PDF + Excel + summary.json]
```

## Components

| Component | Module | Responsibility |
|---|---|---|
| Valuation | `equity_agent/valuation.py` | 3-stage DCF, roll-forward, P/E, EV/EBITDA, SOTP, blend, rating |
| Checks | `equity_agent/checks.py` | credibility flags with severity |
| Peers | `equity_agent/peers.py` | peer set and multiples |
| Technicals | `equity_agent/technicals.py` | moving averages, RSI, support / resistance |
| Analyst inputs | `equity_agent/analyst_inputs.py` | sourced overrides, SOTP, validation |
| Narrative | `equity_agent/narrative.py` | schema, tokens, citations, lint |
| Research pack | `equity_agent/research_pack.py` | JSON handed to the host agent |
| Report | `equity_agent/report/` | styles, layout, charts, sections; `pdf_report.write_pdf` wraps it |
| Excel | `equity_agent/excel_writer.py` | Peers, Valuation Summary, Scenarios sheets as live formulas |

## Key decisions

* **Fade stage** removes the jump from year-5 growth to g that pushed the terminal value to 68-76% of EV.
* **Blend 50 / 25 / 25** replaces the fixed 70 / 30 DCF / P/E blend; the multiples anchor the DCF to the market.
* **Narrative tokens** keep the host agent from typing numbers that drift from the model.
* **Scenarios sheet exception:** the two non-live cases are stored as values with a check cell proving the live case
  equals its stored value.
* **No consensus estimates** (no free source); estimates are compared with history instead.

## Result (12-Nov-2026, live data, both steps)

| Symbol | Before: target / upside / rating | After: target / upside / rating | TV % EV before / after |
|---|---|---|---|
| TCS | 3,049 / +23.3% / STRONG ACCUMULATE | 3,107 / +25.7% / BUY | 76% / 54% |
| RELIANCE | 563 / -57.8% / SELL | 794 / -40.5% / SELL | 68% / 61% |
| ASIANPAINT | 1,215 / -52.3% / SELL | 1,553 / -39.1% / SELL | 73% / 45% |
| TATATECH | 370 / -45.3% / SELL | 563 / -16.7% / SELL | 72% / 48% |
| MARUTI | 11,366 / -13.8% / REDUCE | 17,151 / +30.1% / BUY | 71% / 54% |

Final reports run to 18-19 pages with about 50 numbered, sourced exhibits.
