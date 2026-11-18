# Requirements: institutional-grade research agent, v2

Source: `docs/superpowers/specs/2026-11-16-institutional-v2-plan.md` (approved 16-Nov-2026), converted to Kiro spec
format. Status: implemented on `feature/institutional-v2` and merged to `main` through PR #2 on 17-Nov-2026.

## Introduction

Goal: make the Excel model and the PDF report good enough for an institutional investment committee to use as
decision support. Every number traces to a reported figure, a live formula or a sourced analyst input; the forecast
and valuation hold up under review; the presentation has no errors, repeats or wasted pages. The output stays
model-generated research, keeps the SEBI disclaimers and states whether a human analyst reviewed it.

The 16-Nov-2026 audit found flat 3-year-average drivers, an FY1 that ignored reported quarters (TCS FY27E below TTM),
depreciation above capex, full P/E mean reversion, scenarios that reused the same multiples (TCS bear above CMP),
rounded tax rates leaking into minority interest, untrimmed peers, a DCF dated at fiscal year-end, two different
prices, pasted values in Excel, repeated PDF exhibits and pages up to 90% blank.

## Requirement 1: Exact reported data

1. THE SYSTEM SHALL compute tax as PBT - net profit, minority from Screener "Minority share", attributable profit from
   "Profit for EPS" and adjusted PAT from "Profit excl Excep".
2. THE SYSTEM SHALL extract pre-tax and after-tax exceptional items from the Screener schedules.
3. IF an associate or rounding residual exceeds Rs 1 Cr THEN THE SYSTEM SHALL add a warning.
4. THE SYSTEM SHALL use one market snapshot (price, price date, 52-week range) in the PDF, Excel and tokens.
5. WHEN the price is more than 3 trading days older than the report date THE SYSTEM SHALL raise `PRICE_DATE_LAG`.

## Requirement 2: Forecast anchored on evidence

1. WHEN at least one FY1 quarter is reported THE SYSTEM SHALL set FY1 revenue = YTD + last year's remaining quarters
   x (1 + YTD YoY growth) and FY1 EBITDA on the YTD margin, unless an analyst override exists.
2. THE SYSTEM SHALL raise HIGH flags `FY1E_BELOW_TTM` and `IMPLIED_REMAINING_DECLINE`.
3. THE SYSTEM SHALL glide growth and EBITDA margin linearly from FY1 to long-run anchors by year 5.
4. THE SYSTEM SHALL forecast capex as maintenance + growth at the 5-year sales-to-capital ratio, cap depreciation at
   the opening net block, hold CWIP as a ratio to capex and forecast leases.
5. THE SYSTEM SHALL keep reinvestment non-negative when growth is positive and SHALL raise `ROIC_CAPPED` at the cap.
6. THE SYSTEM SHALL forecast debt, lease, minority and share-count schedules and use one EV definition for the company
   and its peers.

## Requirement 3: Valuation that survives review

1. THE SYSTEM SHALL discount cash flows from the valuation date with a stub FY1 and the latest reported balance sheet.
2. THE SYSTEM SHALL set the base P/E to current + 50% of the gap to the 5-year median, excluding years above 2x the
   median; bear = min(current, base - 1 SD), bull = max(current, base + 1 SD).
3. THE SYSTEM SHALL use the Tukey-trimmed peer median EV/EBITDA, with the 25th and 75th percentiles in bear and bull.
4. IF a multi-segment company has no SOTP THEN THE SYSTEM SHALL raise `MULTI_SEGMENT_NO_SOTP` and set the EV/EBITDA
   weight to 0.
5. THE SYSTEM SHALL stress WACC, terminal growth, multiples, growth, margin, capex and RONIC in each scenario, and
   SHALL raise `BEAR_ABOVE_PRICE` when the bear target is above the price.
6. THE SYSTEM SHALL produce a reverse DCF and target sensitivity grids as live formulas.

## Requirement 4: Revenue build

1. THE SYSTEM SHALL support five sector templates: IT services, autos, consumer, multi-segment and generic.
2. THE SYSTEM SHALL require a source per KPI, at least 3 reported years and a base year within 2% of reported revenue.
3. WHEN no build is supplied THE SYSTEM SHALL warn "Revenue build not provided; top-down growth used" in
   `summary.json` and the PDF.
4. THE SYSTEM SHALL value multi-segment companies with a SOTP that deducts minorities as (1 - stake) x segment EV and
   net debt once.

## Requirement 5: Excel integrity

1. THE SYSTEM SHALL implement every forecast and valuation item as a live formula with a parity test.
2. THE SYSTEM SHALL save cached values (LibreOffice when installed).
3. THE SYSTEM SHALL NOT use `IFERROR(..., 0)` and SHALL never show "-0.0".
4. THE SYSTEM SHALL add Quarterly, Schedules, Ratios, Checks and Revenue Build sheets, named ranges, print setup and
   sheet protection without a password.
5. THE SYSTEM SHALL let the Dashboard year selector (E6) drive every KPI card and chart.

## Requirement 6: PDF quality

1. THE SYSTEM SHALL draw each exhibit once; a repeat SHALL print "See Exhibit N".
2. THE SYSTEM SHALL fill every page except the last and the one before the statements to at least 60%, and no page
   SHALL end on a heading.
3. THE SYSTEM SHALL add a contents page, PDF bookmarks per section, a change-in-estimates table and a target / rating
   history.
4. IF a narrative framework is present but incomplete THEN THE SYSTEM SHALL stop the final render with exit 6.
5. WHEN a risk has a `shock` THE SYSTEM SHALL re-run the model and compute its impact on the target, and SHALL lint
   `RISK_IMPACT_EXCEEDS_BEAR`.
6. THE SYSTEM SHALL state in the disclosures whether a human analyst reviewed the report.

## Requirement 7: Stable interfaces

1. THE SYSTEM SHALL keep the CLI, exit codes, output file names and `write_pdf(path, res)`.
2. THE SYSTEM SHALL make no LLM calls.
3. THE SYSTEM SHALL keep tests offline with fixtures for TATATECH, ASIANPAINT, TCS and RELIANCE.
