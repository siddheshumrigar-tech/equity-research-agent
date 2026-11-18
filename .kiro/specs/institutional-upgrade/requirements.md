# Requirements: institutional-grade research report (v1)

Source: `docs/superpowers/specs/2026-11-11-institutional-upgrade-design.md` (approved 11-Nov-2026), converted to Kiro
spec format. Status: implemented and merged to `main` on 12-Nov-2026 (`19358d4` to `0f36110`).

## Introduction

Before this work the engine was mechanically sound but gave indefensible calls (RELIANCE SELL -58%, ASIANPAINT SELL
-52%, TATATECH SELL -45%) because of a 5-year DCF followed straight by a Gordon terminal value, a fixed 70/30
DCF / P/E blend and no plausibility checks. The PDF was a 7-page data dump without a thesis, peers, quarterly results
or sourced exhibits.

## Requirement 1: Defensible valuation

**User story:** As an analyst, I want a valuation that holds up under review, so that the rating is credible.

1. THE SYSTEM SHALL value the company with a 3-stage FCFF DCF: 5 explicit years, 5 fade years where growth falls
   linearly to g and reinvestment = growth / ROIC, and a value-driver terminal value NOPAT x (1 - g / RONIC).
2. THE SYSTEM SHALL default terminal RONIC to WACC + 50% of the current ROIC premium, floored at WACC and capped at
   current ROIC, and SHALL let the host agent override it with a source.
3. THE SYSTEM SHALL compute a 12-month target as 50% DCF (rolled forward 12 months) + 25% P/E against the company's
   5-year history on forward EPS + 25% peer-median EV/EBITDA on forward EBITDA.
4. WHEN the host agent supplies sourced segment values THE SYSTEM SHALL replace the blend with a sum-of-the-parts.
5. THE SYSTEM SHALL rate on 12-month expected total return: BUY > 15%, ADD 5-15%, REDUCE -5% to 5%, SELL < -5%.
6. THE SYSTEM SHALL use a Blume-adjusted beta against the Nifty 50 in CAPM.

## Requirement 2: Credibility checks

**User story:** As a reviewer, I want the model to flag its own weak spots, so that I know what to challenge.

1. THE SYSTEM SHALL flag a terminal value above 75% of EV, DCF and relative values more than 2x apart, |upside| above
   40%, an unreachable reverse DCF, a clamped driver, negative final FCFF, market inputs older than 90 days and a
   year-to-date vs FY1E growth gap above 5 pp.
2. THE SYSTEM SHALL show high-severity flags in the PDF, the Excel cover and the research pack.
3. WHEN a final render has an unanswered high flag THE SYSTEM SHALL report it in `summary.json`.

## Requirement 3: Scenarios

1. THE SYSTEM SHALL run bull, base and bear cases through forecast, DCF and relative valuation.
2. THE SYSTEM SHALL use the base case as the target and SHALL show a 25 / 50 / 25 probability-weighted value.

## Requirement 4: Host-agent research loop without LLM calls

**User story:** As a host AI agent, I want a research pack and a schema, so that I can write cited research the
engine renders.

1. THE SYSTEM SHALL make no LLM calls.
2. THE SYSTEM SHALL write `<SYMBOL>_research_pack.json` with model numbers, flags to answer, peers, quarterly results,
   shareholding, technicals, tokens and schemas.
3. WHEN `--render` is passed THE SYSTEM SHALL reuse the cached data, validate `<SYMBOL>_narrative.json`, apply
   `<SYMBOL>_analyst_inputs.json` and write the final outputs.
4. IF an analyst input has no source THEN THE SYSTEM SHALL reject it.
5. THE SYSTEM SHALL replace tokens such as `{{target_price}}` with model values and SHALL lint numbers that are neither
   tokens nor cited.
6. WHEN no narrative exists THE SYSTEM SHALL render a draft with a "DRAFT - narrative pending" watermark and omit the
   qualitative sections.

## Requirement 5: Broker-style report

1. THE SYSTEM SHALL produce a front page with rating, target, expected return, thesis, key risks and a data sidebar,
   plus a risk-reward box and a bull / base / bear page.
2. THE SYSTEM SHALL include story in charts, thesis, company overview, industry and competition (market share,
   Porter, SWOT), PESTLE and ESG, quarterly results, financial analysis, peers, forecasts, valuation, scenarios and
   reverse DCF, technical view, risks and catalysts, corporate actions, statements, methodology, sources and
   disclosures.
3. THE SYSTEM SHALL number every exhibit and give it a "Source:" line.
4. THE SYSTEM SHALL use the company brand colour, darkened until it meets WCAG 4.5:1 contrast on white.

## Requirement 6: Excel parity and stable interfaces

1. THE SYSTEM SHALL implement new valuation logic as live Excel formulas with Excel-vs-Python parity tests.
2. THE SYSTEM SHALL keep the CLI, exit codes, `write_pdf()` signature and output file names.
3. IF the company is a bank or NBFC THEN THE SYSTEM SHALL exit with code 3.
