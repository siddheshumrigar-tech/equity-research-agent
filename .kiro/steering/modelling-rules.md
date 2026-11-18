---
inclusion: fileMatch
fileMatchPattern: "equity_agent/**/*.py"
---

# Modelling rules for engine code

Apply these whenever you edit the engine.

## Data

* Historical figures come only from Screener.in (consolidated, falling back to standalone) or exact sums of them.
* Tax = PBT - net profit. Minority from Screener "Minority share". EPS on "Profit for EPS"; P/E on "Profit for PE".
* Shares = attributable profit / reported EPS.
* EV = market cap + borrowings incl. leases + minority - cash - investments, on the latest reported balance sheet.
* One market snapshot (price, price date, 52-week range) everywhere in the PDF, workbook and tokens.

## Forecast

* FY1 = reported YTD + last year's remaining quarters x (1 + YTD YoY growth); EBITDA on the YTD margin.
* Years 2-5 glide linearly to long-run anchors (growth: average of 10-year company CAGR and trimmed peer-median 5-year
  growth, bounded between g and 20%; margin: 10-year median EBITDA margin).
* Capex = non-lease depreciation x (1 + growth) + new revenue / 5-year sales-to-capital. Depreciation capped at the
  opening net block.
* A sourced analyst input or revenue build overrides the top-down path for the years it covers.

## Valuation

* 3-stage FCFF DCF from the valuation date: stub FY1, 5 explicit years, 5 fade years toward g / RONIC (RONIC capped at
  40%), value-driver terminal value, rolled forward 12 months.
* P/E: current + 50% of the gap to the 5-year median (years above 2x the median dropped), on NTM EPS.
* EV/EBITDA: Tukey-trimmed (1.5 x IQR) peer median; 25th / 75th percentile in bear / bull.
* Target weights 50 / 25 / 25 from config; a sourced SOTP replaces the blend; multi-segment companies without one get
  no EV/EBITDA weight and a high flag.
* Ratings on 12-month expected total return: BUY >= 15%, ADD >= 5%, REDUCE >= -5%, else SELL.
* Scenarios stress growth, margin, capex, WACC, terminal growth and multiples. Bear must stay below base, base below
  bull.

## Definition of done for an engine change

1. The Excel workbook has the matching live formula.
2. `python -m pytest tests/test_parity.py` passes, plus the tests for the touched module.
3. No "-0.0" in any output and no `IFERROR(..., 0)`.
4. README / AGENT.md updated if the method or the host-agent contract changed.
